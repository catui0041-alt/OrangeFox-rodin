package com.rodin.repacker

import java.io.File
import java.io.FileOutputStream
import kotlin.math.min

/**
 * Pure-Kotlin implementation of rodin_vbpatch for Android vendor_boot v4.
 *
 * Replaces spawning the static glibc binary inside untrusted_app (which
 * Android's seccomp filter kills with SIGSYS / exit 159). Produces the exact
 * same output as device/xiaomi/rodin/tools/rodin-vbpatch/rodin_vbpatch.c:
 *   - Keeps platform ramdisk, other fragments, header/cmdline, and bootconfig
 *   - Replaces the first type-2 (recovery) fragment (or appends "recovery")
 *   - Strips `mediatek,usb-offload` from xhci0@11200000 (MTK wrapper or raw FDT)
 *   - Appends 4 zero EOF bytes after an unterminated lz4_legacy fragment when
 *     followed by a non-lz4_legacy fragment (fixes Linux 6.6 decompress_unlz4)
 *   - Drops the stale AVB footer and verifies the repacked image before writing
 */
object VendorBootPatcher {
    const val PAGE = 4096
    const val DEFAULT_SIZE = 67_108_864
    const val DEFAULT_BUDGET = 62_000_000

    private const val HDR_RAMDISK_SIZE = 0x18
    private const val HDR_DTB_SIZE = 0x834
    private const val HDR_TABLE_SIZE = 0x840
    private const val HDR_ENTRY_NUM = 0x844
    private const val HDR_ENTRY_SIZE = 0x848
    private const val HDR_BOOTCONFIG_SIZE = 0x84C
    private const val HDR_MIN_SIZE = 0x860

    private const val ENTRY_MIN_SIZE = 44
    private const val ENTRY_NAME_OFF = 12
    private const val MAX_ENTRIES = 16
    private const val TYPE_PLATFORM = 1
    private const val TYPE_RECOVERY = 2

    private const val WRAPPER_MAGIC = 0xD7B7AB1Eu
    private const val FDT_MAGIC_U = 0xD00DFEEDu
    private const val LZ4_LEGACY_MAGIC_U = 0x184C2102u
    private const val MAX_DEPTH = 64
    private const val TARGET_PROP = "mediatek,usb-offload"

    data class EntryInfo(
        val type: Int,
        val name: String,
        val size: Int,
        val offset: Int,
        val codec: String,
    )

    data class ParsedInfo(
        val sizeBytes: Long,
        val ramdiskBytes: Long,
        val dtbBytes: Int,
        val dtbDelta: Int,
        val bootconfigBytes: Long,
        val avbFooter: Boolean,
        val entries: List<EntryInfo>,
        val rawSummary: String,
    )

    data class PatchOutput(
        val replacedRecovery: Boolean,
        val platformBytes: Int,
        val recoveryBytes: Int,
        val bootconfigBytes: Int,
        val dtbPropsRemoved: Int,
        val avbFooterDropped: Boolean,
        val lz4EofPadded: Int,
        val ramdiskBytes: Long,
        val budgetMargin: Long,
        val platformCodec: String,
        val recoveryCodec: String,
        val summaryLine: String,
        val cpioStats: RamdiskCpioPatcher.TransformStats? = null,
        val universalStats: RamdiskCpioPatcher.UniversalBaseStats? = null,
    )

    private fun le32(b: ByteArray, off: Int): UInt =
        ((b[off].toInt() and 0xFF) or
            ((b[off + 1].toInt() and 0xFF) shl 8) or
            ((b[off + 2].toInt() and 0xFF) shl 16) or
            ((b[off + 3].toInt() and 0xFF) shl 24)).toUInt()

    private fun putLe32(b: ByteArray, off: Int, v: UInt) {
        b[off] = (v and 0xFFu).toByte()
        b[off + 1] = ((v shr 8) and 0xFFu).toByte()
        b[off + 2] = ((v shr 16) and 0xFFu).toByte()
        b[off + 3] = ((v shr 24) and 0xFFu).toByte()
    }

    private fun be32(b: ByteArray, off: Int): UInt =
        (((b[off].toInt() and 0xFF) shl 24) or
            ((b[off + 1].toInt() and 0xFF) shl 16) or
            ((b[off + 2].toInt() and 0xFF) shl 8) or
            (b[off + 3].toInt() and 0xFF)).toUInt()

    private fun putBe32(b: ByteArray, off: Int, v: UInt) {
        b[off] = ((v shr 24) and 0xFFu).toByte()
        b[off + 1] = ((v shr 16) and 0xFFu).toByte()
        b[off + 2] = ((v shr 8) and 0xFFu).toByte()
        b[off + 3] = (v and 0xFFu).toByte()
    }

    private fun alignUp(v: Int): Int = (v + PAGE - 1) / PAGE * PAGE

    private fun hasAvbFooter(raw: ByteArray): Boolean =
        raw.size >= 64 &&
            raw[raw.size - 64] == 'A'.code.toByte() &&
            raw[raw.size - 63] == 'V'.code.toByte() &&
            raw[raw.size - 62] == 'B'.code.toByte() &&
            raw[raw.size - 61] == 'f'.code.toByte()

    fun detectCodec(data: ByteArray, off: Int = 0, len: Int = data.size - off): String {
        if (len >= 4 &&
            data[off] == 0x28.toByte() &&
            data[off + 1] == 0xB5.toByte() &&
            data[off + 2] == 0x2F.toByte() &&
            data[off + 3] == 0xFD.toByte()
        ) return "zstd"
        if (len >= 4 &&
            data[off] == 0x02.toByte() &&
            data[off + 1] == 0x21.toByte() &&
            data[off + 2] == 0x4C.toByte() &&
            data[off + 3] == 0x18.toByte()
        ) return "lz4_legacy"
        if (len >= 4 &&
            data[off] == 0x04.toByte() &&
            data[off + 1] == 0x22.toByte() &&
            data[off + 2] == 0x4D.toByte() &&
            data[off + 3] == 0x18.toByte()
        ) return "lz4_frame"
        if (len >= 2 && data[off] == 0x1F.toByte() && data[off + 1] == 0x8B.toByte()) {
            return "gzip"
        }
        if (len >= 6) {
            val s = String(data, off, 6, Charsets.US_ASCII)
            if (s == "070701" || s == "070702") return "cpio"
        }
        return "unknown"
    }

    private fun lz4LegacyNeedsEof(p: ByteArray, off: Int, len: Int): Boolean {
        if (len < 4 || detectCodec(p, off, len) != "lz4_legacy") return false
        var pos = 4
        while (pos + 4 <= len) {
            val csz = le32(p, off + pos)
            pos += 4
            if (csz == LZ4_LEGACY_MAGIC_U) continue
            if (csz == 0u) return false
            if (csz.toLong() > (len - pos).toLong()) return false
            pos += csz.toInt()
        }
        return pos == len
    }

    private class ParsedVb(
        val raw: ByteArray,
        val ramdiskSize: Int,
        val dtbSize: Int,
        val tableSize: Int,
        val entryNum: Int,
        val entrySize: Int,
        val bootconfigSize: Int,
        val dtbStart: Int,
        val dtbDelta: Int,
        val tableStart: Int,
        val bootconfigStart: Int,
    ) {
        fun rowOffset(i: Int): Int = tableStart + i * entrySize
        fun entrySizeOf(i: Int): Int = le32(raw, rowOffset(i)).toInt()
        fun entryDataOffset(i: Int): Int = PAGE + le32(raw, rowOffset(i) + 4).toInt()
        fun entryRelOffset(i: Int): Int = le32(raw, rowOffset(i) + 4).toInt()
        fun entryType(i: Int): Int = le32(raw, rowOffset(i) + 8).toInt()
        fun entryName(i: Int): String {
            val start = rowOffset(i) + ENTRY_NAME_OFF
            var end = start
            while (end < start + 32 && raw[end] != 0.toByte()) end++
            return String(raw, start, end - start, Charsets.UTF_8)
        }
    }

    private fun findDtbMagic(raw: ByteArray, start: Int, win: Int): Int {
        val end = min(raw.size - 4, start + win - 4)
        for (i in start..end) {
            if (raw[i] == 0xD0.toByte() &&
                raw[i + 1] == 0x0D.toByte() &&
                raw[i + 2] == 0xFE.toByte() &&
                raw[i + 3] == 0xED.toByte()
            ) return i - start
        }
        return -1
    }

    private fun parseVb(raw: ByteArray, label: String): ParsedVb {
        if (raw.size < HDR_MIN_SIZE + PAGE || String(raw, 0, 8, Charsets.US_ASCII) != "VNDRBOOT") {
            throw IllegalArgumentException("$label: not a vendor_boot image")
        }
        val ver = le32(raw, 8).toInt()
        val pageSize = le32(raw, 0xC).toInt()
        if (ver != 4 || pageSize != PAGE) {
            throw IllegalArgumentException("$label: only vendor_boot header v4 (4096B pages) is supported (got v$ver, page=$pageSize)")
        }
        val ramdiskSize = le32(raw, HDR_RAMDISK_SIZE).toInt()
        val dtbSize = le32(raw, HDR_DTB_SIZE).toInt()
        val tableSize = le32(raw, HDR_TABLE_SIZE).toInt()
        val entryNum = le32(raw, HDR_ENTRY_NUM).toInt()
        val entrySize = le32(raw, HDR_ENTRY_SIZE).toInt()
        val bootconfigSize = le32(raw, HDR_BOOTCONFIG_SIZE).toInt()

        if (entryNum <= 0 || entryNum > MAX_ENTRIES ||
            entrySize < ENTRY_MIN_SIZE || entrySize > PAGE ||
            tableSize.toLong() < entryNum.toLong() * entrySize.toLong()
        ) {
            throw IllegalArgumentException("$label: invalid ramdisk table")
        }
        if (ramdiskSize < 0 || ramdiskSize.toLong() > raw.size.toLong() - PAGE) {
            throw IllegalArgumentException("$label: ramdisk section is truncated")
        }
        val dtbStart = alignUp(PAGE + ramdiskSize)
        if (dtbStart >= raw.size) {
            throw IllegalArgumentException("$label: missing DTB section")
        }
        val win = min(PAGE, raw.size - dtbStart)
        val dtbDelta = findDtbMagic(raw, dtbStart, win)
        if (dtbDelta < 0) {
            throw IllegalArgumentException("$label: no device tree found in DTB section")
        }
        if (dtbSize < 0 || dtbSize.toLong() > raw.size.toLong() - dtbStart - dtbDelta) {
            throw IllegalArgumentException("$label: DTB section is truncated")
        }
        val tableStart = alignUp(dtbStart + dtbDelta + dtbSize)
        if (tableStart > raw.size || tableSize.toLong() > raw.size.toLong() - tableStart) {
            throw IllegalArgumentException("$label: ramdisk table is truncated")
        }
        val bootconfigStart = alignUp(tableStart + tableSize)
        if (bootconfigSize > 0 &&
            (bootconfigStart > raw.size || bootconfigSize.toLong() > raw.size.toLong() - bootconfigStart)
        ) {
            throw IllegalArgumentException("$label: bootconfig is truncated")
        }
        val vb = ParsedVb(
            raw, ramdiskSize, dtbSize, tableSize, entryNum, entrySize,
            bootconfigSize, dtbStart, dtbDelta, tableStart, bootconfigStart,
        )
        for (i in 0 until entryNum) {
            val esz = vb.entrySizeOf(i).toLong()
            val eoff = vb.entryRelOffset(i).toLong()
            if (esz < 0 || eoff < 0 || eoff + esz > ramdiskSize.toLong()) {
                throw IllegalArgumentException("$label: ramdisk entry[$i] out of range")
            }
        }
        return vb
    }

    private fun pathIsXhci(names: Array<String?>, depth: Int): Boolean {
        if (depth == 4 && names[0] == "" && names[1] == "soc" &&
            names[2] == "usb0@11201000" && names[3] == "xhci0@11200000"
        ) return true
        return depth >= 2 && names[0] == "" && names[depth - 1] == "xhci0@11200000"
    }

    private fun fdtScan(f: ByteArray, total: Int): List<Pair<Int, Int>>? {
        if (total < 40 || be32(f, 0) != FDT_MAGIC_U) return null
        val offStruct = be32(f, 8).toInt()
        val offStr = be32(f, 12).toInt()
        val sizeStr = be32(f, 32).toInt()
        val sizeStruct = be32(f, 36).toInt()
        if (offStruct < 40 || offStruct > total || sizeStruct < 4 ||
            sizeStruct > total - offStruct || offStr < 0 || offStr > total ||
            sizeStr < 0 || sizeStr > total - offStr
        ) return null

        val names = arrayOfNulls<String>(MAX_DEPTH)
        val spans = mutableListOf<Pair<Int, Int>>()
        var pos = offStruct
        val end = offStruct + sizeStruct
        var depth = 0
        var sawEnd = false

        while (pos + 4 <= end) {
            val tok = be32(f, pos).toInt()
            val tstart = pos
            pos += 4
            when (tok) {
                1 -> {
                    var nul = pos
                    while (nul < end && f[nul] != 0.toByte()) nul++
                    if (nul >= end || depth >= MAX_DEPTH) return null
                    names[depth++] = String(f, pos, nul - pos, Charsets.UTF_8)
                    pos = (nul + 1 + 3) and 3.inv()
                }
                2 -> {
                    if (depth == 0) return null
                    depth--
                }
                3 -> {
                    if (pos + 8 > end) return null
                    val len = be32(f, pos).toInt()
                    val noff = be32(f, pos + 4).toInt()
                    pos += 8
                    if (len < 0 || len > end - pos) return null
                    val vend = (pos + len + 3) and 3.inv()
                    if (vend > end || noff < 0 || noff >= sizeStr) return null
                    var pnEnd = offStr + noff
                    while (pnEnd < offStr + sizeStr && f[pnEnd] != 0.toByte()) pnEnd++
                    if (pnEnd >= offStr + sizeStr) return null
                    val pn = String(f, offStr + noff, pnEnd - (offStr + noff), Charsets.UTF_8)
                    if (pn == TARGET_PROP && pathIsXhci(names, depth)) {
                        spans.add(tstart to (vend - tstart))
                    }
                    pos = vend
                }
                4 -> Unit // FDT_NOP
                9 -> {
                    sawEnd = true
                    break
                }
                else -> return null
            }
        }
        return if (sawEnd && depth == 0) spans else null
    }

    private fun fdtPatch(fdt: ByteArray, start: Int, avail: Int): Pair<ByteArray, Int>? {
        if (avail < 40 || be32(fdt, start) != FDT_MAGIC_U) return null
        val total = be32(fdt, start + 4).toInt()
        if (total < 40 || total > avail) return null
        val buf = fdt.copyOfRange(start, start + total)
        val spans = fdtScan(buf, total) ?: return null
        if (spans.isEmpty()) return buf to 0

        var curTotal = total
        var totField = be32(buf, 4).toInt()
        var sizeStruct = be32(buf, 36).toInt()
        var offStr = be32(buf, 12).toInt()
        var offRsv = be32(buf, 16).toInt()

        var out = buf
        for (i in spans.indices.reversed()) {
            val (s, l) = spans[i]
            val next = ByteArray(curTotal - l)
            System.arraycopy(out, 0, next, 0, s)
            System.arraycopy(out, s + l, next, s, curTotal - s - l)
            out = next
            curTotal -= l
            totField -= l
            sizeStruct -= l
            if (offStr > s) offStr -= l
            if (offRsv > s) offRsv -= l
        }
        putBe32(out, 4, totField.toUInt())
        putBe32(out, 36, sizeStruct.toUInt())
        putBe32(out, 12, offStr.toUInt())
        putBe32(out, 16, offRsv.toUInt())
        val check = fdtScan(out, curTotal) ?: return null
        if (check.isNotEmpty()) return null
        return out to spans.size
    }

    private fun dtbPatch(raw: ByteArray, start: Int, len: Int): Pair<ByteArray, Int> {
        if (len >= 40 && be32(raw, start) == WRAPPER_MAGIC) {
            val innerSize = be32(raw, start + 32).toInt()
            val innerOff = be32(raw, start + 36).toInt()
            if (innerOff >= 40 && innerOff <= len && innerSize >= 40 &&
                innerSize <= len - innerOff &&
                be32(raw, start + innerOff) == FDT_MAGIC_U &&
                be32(raw, start + innerOff + 4).toInt() == innerSize
            ) {
                val (inner, removed) = fdtPatch(raw, start + innerOff, innerSize)
                    ?: throw IllegalStateException("Malformed wrapped DTB")
                val tailLen = len - innerOff - innerSize
                val res = ByteArray(innerOff + inner.size + tailLen)
                System.arraycopy(raw, start, res, 0, innerOff)
                putBe32(res, 4, (innerOff + inner.size).toUInt())
                putBe32(res, 32, inner.size.toUInt())
                System.arraycopy(inner, 0, res, innerOff, inner.size)
                if (tailLen > 0) {
                    System.arraycopy(raw, start + innerOff + innerSize, res, innerOff + inner.size, tailLen)
                }
                return res to removed
            }
        }
        if (len >= 40 && be32(raw, start) == FDT_MAGIC_U) {
            val total = be32(raw, start + 4).toInt()
            if (total in 40..len) {
                val (inner, removed) = fdtPatch(raw, start, total)
                    ?: throw IllegalStateException("Malformed raw DTB")
                val tailLen = len - total
                val res = ByteArray(inner.size + tailLen)
                System.arraycopy(inner, 0, res, 0, inner.size)
                if (tailLen > 0) {
                    System.arraycopy(raw, start + total, res, inner.size, tailLen)
                }
                return res to removed
            }
        }
        return raw.copyOfRange(start, start + len) to 0
    }

    fun inspect(file: File): ParsedInfo {
        val raw = file.readBytes()
        val vb = parseVb(raw, file.name)
        val entries = mutableListOf<EntryInfo>()
        val sb = StringBuilder()
        val avb = hasAvbFooter(raw)
        sb.append(
            "ok size=${raw.size} header_version=4 page_size=4096 " +
                "ramdisk_bytes=${vb.ramdiskSize} entries=${vb.entryNum} " +
                "dtb_bytes=${vb.dtbSize} dtb_delta=${vb.dtbDelta} " +
                "bootconfig_bytes=${vb.bootconfigSize} avb_footer=${if (avb) 1 else 0}"
        )
        for (i in 0 until vb.entryNum) {
            val esz = vb.entrySizeOf(i)
            val eoff = vb.entryRelOffset(i)
            val etype = vb.entryType(i)
            val ename = vb.entryName(i).ifBlank { "-" }
            val codec = detectCodec(raw, PAGE + eoff, esz)
            entries.add(EntryInfo(etype, ename, esz, eoff, codec))
            sb.append("\nentry[$i] type=$etype name=$ename size=$esz offset=$eoff codec=$codec")
        }
        return ParsedInfo(
            sizeBytes = raw.size.toLong(),
            ramdiskBytes = vb.ramdiskSize.toLong(),
            dtbBytes = vb.dtbSize,
            dtbDelta = vb.dtbDelta,
            bootconfigBytes = vb.bootconfigSize.toLong(),
            avbFooter = avb,
            entries = entries,
            rawSummary = sb.toString(),
        )
    }

    private class OutEntry(
        val data: ByteArray,
        val off: Int,
        val size: Int,
        val type: Int,
        val rowSrc: ByteArray?,
        val rowOff: Int,
        var padEof: Int = 0,
    )

    fun repack(
        curFile: File,
        recFile: File,
        outFile: File,
        budget: Int = DEFAULT_BUDGET,
        outSize: Int = DEFAULT_SIZE,
        workDir: File? = null,
        kernelZstd: String = "unknown",
        forceLz4: Boolean = false,
    ): PatchOutput {
        val curRaw = curFile.readBytes()
        val uniRaw = recFile.readBytes()
        val cur = parseVb(curRaw, "current vendor_boot")
        val uni = parseVb(uniRaw, "OrangeFox vendor_boot")
        val avbDropped = hasAvbFooter(curRaw)

        var recOff = -1
        var recSize = 0
        for (i in 0 until uni.entryNum) {
            if (uni.entryType(i) == TYPE_RECOVERY && uni.entrySizeOf(i) > 0) {
                recOff = uni.entryDataOffset(i)
                recSize = uni.entrySizeOf(i)
                break
            }
        }
        if (recOff < 0) {
            throw IllegalArgumentException("OrangeFox image has no recovery ramdisk fragment")
        }
        var recCodec = detectCodec(uniRaw, recOff, recSize)

        var srcPlatOff = -1
        var srcPlatSize = 0
        var srcPlatCodec = "none"
        for (i in 0 until cur.entryNum) {
            if (cur.entryType(i) == TYPE_PLATFORM && cur.entrySizeOf(i) > 0) {
                srcPlatOff = cur.entryDataOffset(i)
                srcPlatSize = cur.entrySizeOf(i)
                srcPlatCodec = detectCodec(curRaw, srcPlatOff, srcPlatSize)
                break
            }
        }

        val cpioResult = if (workDir != null && srcPlatOff >= 0) {
            RamdiskCpioPatcher.transformPlatformAndRecovery(
                workDir = workDir,
                platRaw = curRaw,
                platOff = srcPlatOff,
                platLen = srcPlatSize,
                platCodec = srcPlatCodec,
                recRaw = uniRaw,
                recOff = recOff,
                recLen = recSize,
                recCodec = recCodec,
                kernelZstd = kernelZstd,
                forceLz4 = forceLz4,
                budgetBytes = budget.toLong(),
            )
        } else {
            null
        }
        val platOverride = cpioResult?.platformBlob
        val recOverride = cpioResult?.recoveryBlob
        val finalRecData = recOverride ?: uniRaw
        val finalRecOff = if (recOverride != null) 0 else recOff
        val finalRecSize = recOverride?.size ?: recSize
        if (cpioResult != null) {
            recCodec = cpioResult.stats.recoveryCodec
        }

        val ents = mutableListOf<OutEntry>()
        var replaced = false
        var platReplaced = false
        var platSize = 0
        var platCodec = "none"
        for (i in 0 until cur.entryNum) {
            val type = cur.entryType(i)
            val rowOff = cur.rowOffset(i)
            if (type == TYPE_RECOVERY && !replaced) {
                ents.add(OutEntry(finalRecData, finalRecOff, finalRecSize, type, curRaw, rowOff))
                replaced = true
            } else if (type == TYPE_PLATFORM && !platReplaced && platOverride != null) {
                ents.add(OutEntry(platOverride, 0, platOverride.size, type, curRaw, rowOff))
                platReplaced = true
                platSize = platOverride.size
                platCodec = cpioResult!!.stats.platformCodec
            } else {
                val eoff = cur.entryDataOffset(i)
                val esz = cur.entrySizeOf(i)
                ents.add(OutEntry(curRaw, eoff, esz, type, curRaw, rowOff))
                if (type == TYPE_PLATFORM && platSize == 0) {
                    platSize = esz
                    platCodec = detectCodec(curRaw, eoff, esz)
                }
            }
        }
        if (!replaced) {
            if (ents.size >= MAX_ENTRIES) {
                throw IllegalStateException("Too many ramdisk entries")
            }
            ents.add(OutEntry(finalRecData, finalRecOff, finalRecSize, TYPE_RECOVERY, null, 0))
        }

        // Pad unterminated lz4_legacy entry with 4 zero bytes when followed by non-lz4_legacy
        var lz4EofPadded = 0
        for (i in 0 until ents.size - 1) {
            val curE = ents[i]
            val nextE = ents[i + 1]
            if (detectCodec(curE.data, curE.off, curE.size) == "lz4_legacy" &&
                detectCodec(nextE.data, nextE.off, nextE.size) != "lz4_legacy" &&
                lz4LegacyNeedsEof(curE.data, curE.off, curE.size)
            ) {
                curE.padEof = 4
                lz4EofPadded++
                if (curE.type == TYPE_PLATFORM) platSize += 4
            }
        }

        var totalRd = 0L
        for (e in ents) totalRd += e.size.toLong() + e.padEof.toLong()
        if (totalRd >= budget.toLong()) {
            throw IllegalStateException(
                "Combined ramdisks (${"%.2f".format(totalRd / 1_048_576f)} MiB) exceed ${budget / 1_000_000} MB budget"
            )
        }

        val (dtb, dtbRemoved) = dtbPatch(curRaw, cur.dtbStart, cur.dtbDelta + cur.dtbSize)
        val dtbStart = alignUp(PAGE + totalRd.toInt())
        val tableStart = alignUp(dtbStart + dtb.size)
        val tableSize = ents.size * cur.entrySize
        val bcStart = alignUp(tableStart + tableSize)
        val end = alignUp(bcStart + cur.bootconfigSize)
        if (end > outSize) {
            throw IllegalStateException("Repacked image ($end B) exceeds partition limit ($outSize B)")
        }

        val out = ByteArray(outSize)
        System.arraycopy(curRaw, 0, out, 0, PAGE)
        putLe32(out, HDR_RAMDISK_SIZE, totalRd.toUInt())
        putLe32(out, HDR_DTB_SIZE, (dtb.size - cur.dtbDelta).toUInt())
        putLe32(out, HDR_TABLE_SIZE, tableSize.toUInt())
        putLe32(out, HDR_ENTRY_NUM, ents.size.toUInt())
        putLe32(out, HDR_ENTRY_SIZE, cur.entrySize.toUInt())
        putLe32(out, HDR_BOOTCONFIG_SIZE, cur.bootconfigSize.toUInt())

        var pos = PAGE
        for (i in ents.indices) {
            val e = ents[i]
            val rowPos = tableStart + i * cur.entrySize
            System.arraycopy(e.data, e.off, out, pos, e.size)
            if (e.rowSrc != null) {
                System.arraycopy(e.rowSrc, e.rowOff, out, rowPos, cur.entrySize)
            } else {
                val nm = "recovery".toByteArray(Charsets.US_ASCII)
                System.arraycopy(nm, 0, out, rowPos + ENTRY_NAME_OFF, nm.size)
                putLe32(out, rowPos + 8, TYPE_RECOVERY.toUInt())
            }
            putLe32(out, rowPos, (e.size + e.padEof).toUInt())
            putLe32(out, rowPos + 4, (pos - PAGE).toUInt())
            pos += e.size + e.padEof
        }

        System.arraycopy(dtb, 0, out, dtbStart, dtb.size)
        if (cur.bootconfigSize > 0) {
            System.arraycopy(curRaw, cur.bootconfigStart, out, bcStart, cur.bootconfigSize)
        }

        // Self-verify output before writing
        val chk = parseVb(out, "repacked output")
        if (chk.ramdiskSize != totalRd.toInt() || chk.entryNum != ents.size || chk.bootconfigSize != cur.bootconfigSize) {
            throw IllegalStateException("Self-verification of repacked output failed")
        }

        FileOutputStream(outFile).use { it.write(out) }

        val summary = "ok replaced_recovery=${if (replaced) 1 else 0} " +
            "platform_bytes=$platSize recovery_bytes=$finalRecSize " +
            "bootconfig_bytes=${cur.bootconfigSize} dtb_props_removed=$dtbRemoved " +
            "avb_footer_dropped=${if (avbDropped) 1 else 0} ramdisk_bytes=$totalRd " +
            "budget_margin=${budget.toLong() - totalRd} platform_codec=$platCodec " +
            "recovery_codec=$recCodec lz4_eof_padded=$lz4EofPadded"

        return PatchOutput(
            replacedRecovery = replaced,
            platformBytes = platSize,
            recoveryBytes = finalRecSize,
            bootconfigBytes = cur.bootconfigSize,
            dtbPropsRemoved = dtbRemoved,
            avbFooterDropped = avbDropped,
            lz4EofPadded = lz4EofPadded,
            ramdiskBytes = totalRd,
            budgetMargin = budget.toLong() - totalRd,
            platformCodec = platCodec,
            recoveryCodec = recCodec,
            summaryLine = summary,
            cpioStats = cpioResult?.stats,
        )
    }

    /**
     * Builds the custom image using OUR proven Universal.img as the base container
     * (header, cmdline, bootconfig, MTK-wrapped usb-offload-patched DTB, dual-path
     * fstab.mt6899, and untouched zstd -19 recovery entry[1]), injecting ONLY the
     * user's kernel modules from their ROM's vendor_boot.img into entry[0].
     *
     * Set useRomDtbCmdline = true only for exotic custom kernels requiring their own
     * DTB/cmdline/bootconfig (still keeps clean dual-path fstab + user modules + untouched recovery).
     */
    fun buildUniversalWithUserModules(
        userFile: File,
        uniFile: File,
        outFile: File,
        workDir: File,
        kernelZstd: String = "unknown",
        forceLz4: Boolean = false,
        useRomDtbCmdline: Boolean = false,
        budget: Int = DEFAULT_BUDGET,
        outSize: Int = DEFAULT_SIZE,
    ): PatchOutput {
        val userRaw = userFile.readBytes()
        val uniRaw = uniFile.readBytes()
        val user = parseVb(userRaw, "ROM vendor_boot")
        val uni = parseVb(uniRaw, "Universal recovery image")
        val base = if (useRomDtbCmdline) user else uni
        val baseRaw = if (useRomDtbCmdline) userRaw else uniRaw
        val avbDropped = hasAvbFooter(baseRaw)

        var uniPlatOff = -1; var uniPlatSize = 0
        var uniRecOff = -1; var uniRecSize = 0
        for (i in 0 until uni.entryNum) {
            val t = uni.entryType(i)
            if (t == TYPE_PLATFORM && uniPlatOff < 0 && uni.entrySizeOf(i) > 0) {
                uniPlatOff = uni.entryDataOffset(i)
                uniPlatSize = uni.entrySizeOf(i)
            } else if (t == TYPE_RECOVERY && uniRecOff < 0 && uni.entrySizeOf(i) > 0) {
                uniRecOff = uni.entryDataOffset(i)
                uniRecSize = uni.entrySizeOf(i)
            }
        }
        if (uniPlatOff < 0 || uniRecOff < 0) {
            throw IllegalArgumentException("Universal image must contain both platform (type 1) and recovery (type 2) ramdisks")
        }

        var userPlatOff = -1; var userPlatSize = 0
        for (i in 0 until user.entryNum) {
            if (user.entryType(i) == TYPE_PLATFORM && user.entrySizeOf(i) > 0) {
                userPlatOff = user.entryDataOffset(i)
                userPlatSize = user.entrySizeOf(i)
                break
            }
        }
        if (userPlatOff < 0) {
            throw IllegalArgumentException("Selected vendor_boot.img has no platform (type 1) ramdisk")
        }

        val uniPlatCodec = detectCodec(uniRaw, uniPlatOff, uniPlatSize)
        val uniRecCodec = detectCodec(uniRaw, uniRecOff, uniRecSize)
        val userPlatCodec = detectCodec(userRaw, userPlatOff, userPlatSize)

        val uRes = RamdiskCpioPatcher.buildFromUniversalBase(
            workDir = workDir,
            uniPlatRaw = uniRaw,
            uniPlatOff = uniPlatOff,
            uniPlatLen = uniPlatSize,
            uniPlatCodec = uniPlatCodec,
            uniRecRaw = uniRaw,
            uniRecOff = uniRecOff,
            uniRecLen = uniRecSize,
            uniRecCodec = uniRecCodec,
            userPlatRaw = userRaw,
            userPlatOff = userPlatOff,
            userPlatLen = userPlatSize,
            userPlatCodec = userPlatCodec,
            kernelZstd = kernelZstd,
            forceLz4 = forceLz4,
            useRomDtbCmdline = useRomDtbCmdline,
            budgetBytes = budget.toLong(),
        )

        val finalRecData = uRes.recoveryBlob ?: uniRaw
        val finalRecOff = if (uRes.recoveryBlob != null) 0 else uniRecOff
        val finalRecSize = uRes.recoveryBlob?.size ?: uniRecSize

        val ents = mutableListOf<OutEntry>()
        ents.add(OutEntry(uRes.platformBlob, 0, uRes.platformBlob.size, TYPE_PLATFORM, null, 0))
        ents.add(OutEntry(finalRecData, finalRecOff, finalRecSize, TYPE_RECOVERY, null, 0))

        var lz4EofPadded = 0
        if (detectCodec(ents[0].data, ents[0].off, ents[0].size) == "lz4_legacy" &&
            detectCodec(ents[1].data, ents[1].off, ents[1].size) != "lz4_legacy" &&
            lz4LegacyNeedsEof(ents[0].data, ents[0].off, ents[0].size)
        ) {
            ents[0].padEof = 4
            lz4EofPadded = 1
        }

        val platTotalSize = ents[0].size + ents[0].padEof
        val totalRd = platTotalSize.toLong() + ents[1].size.toLong()
        if (totalRd >= budget.toLong()) {
            throw IllegalStateException(
                "Combined ramdisks (${"%.2f".format(totalRd / 1_048_576f)} MiB) exceed ${budget / 1_000_000} MB budget"
            )
        }

        val (dtb, dtbRemoved) = dtbPatch(baseRaw, base.dtbStart, base.dtbDelta + base.dtbSize)
        val entrySize = base.entrySize
        val dtbStart = alignUp(PAGE + totalRd.toInt())
        val tableStart = alignUp(dtbStart + dtb.size)
        val tableSize = ents.size * entrySize
        val bcStart = alignUp(tableStart + tableSize)
        val end = alignUp(bcStart + base.bootconfigSize)
        if (end > outSize) {
            throw IllegalStateException("Repacked image ($end B) exceeds partition limit ($outSize B)")
        }

        val out = ByteArray(outSize)
        System.arraycopy(baseRaw, 0, out, 0, PAGE)
        putLe32(out, HDR_RAMDISK_SIZE, totalRd.toUInt())
        putLe32(out, HDR_DTB_SIZE, (dtb.size - base.dtbDelta).toUInt())
        putLe32(out, HDR_TABLE_SIZE, tableSize.toUInt())
        putLe32(out, HDR_ENTRY_NUM, ents.size.toUInt())
        putLe32(out, HDR_ENTRY_SIZE, entrySize.toUInt())
        putLe32(out, HDR_BOOTCONFIG_SIZE, base.bootconfigSize.toUInt())

        var pos = PAGE
        for (i in ents.indices) {
            val e = ents[i]
            val rowPos = tableStart + i * entrySize
            System.arraycopy(e.data, e.off, out, pos, e.size)
            if (e.type == TYPE_RECOVERY) {
                val nm = "recovery".toByteArray(Charsets.US_ASCII)
                System.arraycopy(nm, 0, out, rowPos + ENTRY_NAME_OFF, nm.size)
            }
            putLe32(out, rowPos + 8, e.type.toUInt())
            putLe32(out, rowPos, (e.size + e.padEof).toUInt())
            putLe32(out, rowPos + 4, (pos - PAGE).toUInt())
            pos += e.size + e.padEof
        }

        System.arraycopy(dtb, 0, out, dtbStart, dtb.size)
        if (base.bootconfigSize > 0) {
            System.arraycopy(baseRaw, base.bootconfigStart, out, bcStart, base.bootconfigSize)
        }

        val chk = parseVb(out, "repacked output")
        if (chk.ramdiskSize != totalRd.toInt() || chk.entryNum != 2 || chk.bootconfigSize != base.bootconfigSize) {
            throw IllegalStateException("Self-verification of Universal-base repacked output failed")
        }

        FileOutputStream(outFile).use { it.write(out) }

        val summary = "ok mode=${uRes.stats.baseMode} modules=${uRes.stats.modulesExtracted} " +
            "vermagic=${uRes.stats.vermagic.ifBlank { "unknown" }} " +
            "platform_bytes=$platTotalSize recovery_bytes=$finalRecSize " +
            "bootconfig_bytes=${base.bootconfigSize} dtb_props_removed=$dtbRemoved " +
            "avb_footer_dropped=${if (avbDropped) 1 else 0} ramdisk_bytes=$totalRd " +
            "budget_margin=${budget.toLong() - totalRd} platform_codec=${uRes.stats.platformCodec} " +
            "recovery_codec=${uRes.stats.recoveryCodec} rec_untouched=${uRes.stats.recoveryUntouched} " +
            "lz4_eof_padded=$lz4EofPadded"

        return PatchOutput(
            replacedRecovery = true,
            platformBytes = platTotalSize,
            recoveryBytes = finalRecSize,
            bootconfigBytes = base.bootconfigSize,
            dtbPropsRemoved = dtbRemoved,
            avbFooterDropped = avbDropped,
            lz4EofPadded = lz4EofPadded,
            ramdiskBytes = totalRd,
            budgetMargin = budget.toLong() - totalRd,
            platformCodec = uRes.stats.platformCodec,
            recoveryCodec = uRes.stats.recoveryCodec,
            summaryLine = summary,
            universalStats = uRes.stats,
        )
    }
}
