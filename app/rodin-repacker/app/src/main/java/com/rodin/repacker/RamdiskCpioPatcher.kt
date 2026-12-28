package com.rodin.repacker

import com.github.luben.zstd.ZstdInputStream
import com.github.luben.zstd.ZstdOutputStream
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.util.zip.CRC32
import java.util.zip.GZIPInputStream
import kotlin.math.min

/**
 * Streaming ramdisk CPIO sanitizer, module isolator, ELF64 SCP/touch guard,
 * and LZ4-legacy / zstd transcoder for Xiaomi rodin (MT6899).
 *
 * Solves all four causes behind "Universal.img works, app-repacked.img fails":
 *   1. Isolates flat recovery flat .ko files in lib/modules/ into lib/modules/rodin-fallback/
 *      so entry[1] never overwrites the user's own kernel modules in entry[0].
 *   2. Sanitizes HyperOS/MIUI stock-recovery conflicts (DROP_EXACT + res/ +
 *      relocates android.hardware.boot-service.mtk.xml -> vendor/etc/vintf)
 *      and strips stale avb/avb_keys flags from first_stage_ramdisk fstab files.
 *   3. Injects ELF64-guarded copies of any platform scp.ko / goodix_core_rodin.ko
 *      / focaltech_touch_rodin.ko into recovery entry[1] without touching entry[0].
 *   4. Transcodes recovery ramdisk to lz4_legacy when kernel lacks CONFIG_RD_ZSTD=y
 *      or when the user enables "Force LZ4 ramdisk".
 */
object RamdiskCpioPatcher {
    private const val LZ4_LEGACY_MAGIC = 0x184C2102
    private const val LZ4_BLOCK_MAX = 8 * 1024 * 1024
    private const val BOOT_MANIFEST_SRC = "system/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
    private const val BOOT_MANIFEST_DST = "vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
    private const val OLD_MODULE_DIRS =
        "MODULE_DIRS=\"\${RODIN_MODULE_DIRS:-/lib/modules/\${KVER} \${VENDOR_DLKM_DIR}/lib/modules /lib/modules}\""
    private const val NEW_MODULE_DIRS =
        "MODULE_DIRS=\"\${RODIN_MODULE_DIRS:-/lib/modules/\${KVER} /lib/modules \${VENDOR_DLKM_DIR}/lib/modules /lib/modules/rodin-fallback}\""

    private val FSTAB_RE = Regex("^first_stage_ramdisk/(?:.+/)?fstab\\.[^/]+$")
    private val DROP_EXACT = setOf(
        "miui.factoryreset.rc",
        "miui.factoryreset.fstab",
        "system/etc/init/hw/init.rc",
        "system/etc/init/android.hardware.boot-service.mtk_recovery.rc",
        "system/etc/init/android.hardware.health-service.example_recovery.rc",
        "system/etc/init/logd.rc",
        "system/etc/init/recovery-persist.rc",
        "system/etc/init/recovery-refresh.rc",
        "system/etc/init/servicemanager.recovery.rc",
        "system/etc/recovery.fstab",
        "system/etc/security/otacerts.zip",
        "system/etc/vintf/manifest/android.hardware.health-service.example.xml",
        "system/bin/adbd",
        "system/bin/fastbootd",
        "system/bin/logcat",
        "system/bin/logd",
        "system/bin/recovery",
        "system/bin/servicemanager",
        "system/bin/sh",
        "system/bin/toolbox",
        "system/bin/toybox",
        "system/bin/update_engine_sideload",
        "system/bin/hw/android.hardware.health-service.example_recovery",
        "system/lib64/librecovery_ui.so",
    )

    private val MODULE_TARGETS = mapOf(
        "scp.ko" to setOf("init_module"),
        "goodix_core_rodin.ko" to setOf(
            "scp_tp_get_reserve_mem", "scp_tp_ipi_send", "scp_tp_sendparam",
            "scp_tp_init", "scp_tp_exit", "scp_tp_switch",
        ),
        "focaltech_touch_rodin.ko" to setOf(
            "scp_tp_get_reserve_mem", "scp_tp_ipi_send", "scp_tp_sendparam",
            "scp_tp_init", "scp_tp_exit", "scp_tp_switch",
        ),
    )

    data class TransformStats(
        val miuiDropped: Int = 0,
        val manifestRelocated: Int = 0,
        val fstabAvbStripped: Int = 0,
        val fallbackKosMoved: Int = 0,
        val loadScriptPatched: Int = 0,
        val scpKosGuarded: Int = 0,
        val platformModified: Boolean = false,
        val recoveryModified: Boolean = false,
        val platformCodec: String = "unknown",
        val recoveryCodec: String = "unknown",
    ) {
        fun summary(): String =
            "miui_dropped=$miuiDropped manifest_relocated=$manifestRelocated " +
                "fstab_avb_stripped=$fstabAvbStripped fallback_kos_moved=$fallbackKosMoved " +
                "load_script_patched=$loadScriptPatched scp_kos_guarded=$scpKosGuarded " +
                "plat_mod=$platformModified rec_mod=$recoveryModified " +
                "plat_codec=$platformCodec rec_codec=$recoveryCodec"
    }

    data class TransformResult(
        val platformBlob: ByteArray?,
        val recoveryBlob: ByteArray?,
        val stats: TransformStats,
    )

    // ------------------------------------------------------------------ LZ4 Legacy

    object Lz4LegacyCodec {
        private const val HASH_LOG = 15
        private const val HASH_SIZE = 1 shl HASH_LOG
        private const val MIN_MATCH = 4
        private const val LAST_LITERALS = 5
        private const val MF_LIMIT = 12
        private const val MAX_DISTANCE = 65535

        private fun readLe32(input: InputStream): Int? {
            val b0 = input.read()
            if (b0 < 0) return null
            val b1 = input.read()
            val b2 = input.read()
            val b3 = input.read()
            if (b1 < 0 || b2 < 0 || b3 < 0) return null
            return b0 or (b1 shl 8) or (b2 shl 16) or (b3 shl 24)
        }

        private fun writeLe32(out: OutputStream, v: Int) {
            out.write(v and 0xFF)
            out.write((v ushr 8) and 0xFF)
            out.write((v ushr 16) and 0xFF)
            out.write((v ushr 24) and 0xFF)
        }

        private fun readExact(input: InputStream, buf: ByteArray, len: Int): Int {
            var got = 0
            while (got < len) {
                val n = input.read(buf, got, len - got)
                if (n < 0) break
                got += n
            }
            return got
        }

        private fun hash4(src: ByteArray, pos: Int): Int {
            val v = (src[pos].toInt() and 0xFF) or
                ((src[pos + 1].toInt() and 0xFF) shl 8) or
                ((src[pos + 2].toInt() and 0xFF) shl 16) or
                ((src[pos + 3].toInt() and 0xFF) shl 24)
            return ((v * -1640531535) ushr (32 - HASH_LOG)) and (HASH_SIZE - 1)
        }

        private fun eq4(src: ByteArray, a: Int, b: Int): Boolean =
            src[a] == src[b] && src[a + 1] == src[b + 1] &&
                src[a + 2] == src[b + 2] && src[a + 3] == src[b + 3]

        fun decompressBlock(src: ByteArray, srcLen: Int, dst: ByteArray): Int {
            var ip = 0
            var op = 0
            while (ip < srcLen) {
                val token = src[ip++].toInt() and 0xFF
                var litLen = token ushr 4
                if (litLen == 15) {
                    while (true) {
                        if (ip >= srcLen) throw IllegalStateException("LZ4 truncated literal length")
                        val b = src[ip++].toInt() and 0xFF
                        litLen += b
                        if (b != 255) break
                    }
                }
                if (ip + litLen > srcLen || op + litLen > dst.size) {
                    throw IllegalStateException("LZ4 literal overflow (ip=$ip lit=$litLen src=$srcLen op=$op dst=${dst.size})")
                }
                System.arraycopy(src, ip, dst, op, litLen)
                ip += litLen
                op += litLen
                if (ip >= srcLen) break

                if (ip + 2 > srcLen) throw IllegalStateException("LZ4 truncated offset")
                val dist = (src[ip].toInt() and 0xFF) or ((src[ip + 1].toInt() and 0xFF) shl 8)
                ip += 2
                if (dist == 0 || dist > op) {
                    throw IllegalStateException("LZ4 invalid offset $dist at op=$op")
                }

                var matchLen = (token and 0x0F) + MIN_MATCH
                if ((token and 0x0F) == 15) {
                    while (true) {
                        if (ip >= srcLen) throw IllegalStateException("LZ4 truncated match length")
                        val b = src[ip++].toInt() and 0xFF
                        matchLen += b
                        if (b != 255) break
                    }
                }
                if (op + matchLen > dst.size) {
                    throw IllegalStateException("LZ4 match overflow (match=$matchLen op=$op dst=${dst.size})")
                }
                var ref = op - dist
                var remain = matchLen
                while (remain-- > 0) {
                    dst[op++] = dst[ref++]
                }
            }
            return op
        }

        fun decompress(input: InputStream, output: OutputStream) {
            val magic = readLe32(input) ?: throw IllegalStateException("LZ4 legacy stream empty")
            if (magic != LZ4_LEGACY_MAGIC) {
                throw IllegalStateException("Invalid LZ4 legacy magic: 0x${magic.toUInt().toString(16)}")
            }
            var inBuf = ByteArray(1024 * 1024)
            val outBuf = ByteArray(LZ4_BLOCK_MAX)
            while (true) {
                val csz = readLe32(input) ?: break
                if (csz == LZ4_LEGACY_MAGIC || csz == 0) continue
                if (csz < 0 || csz > LZ4_BLOCK_MAX + (LZ4_BLOCK_MAX / 255) + 64) {
                    throw IllegalStateException("LZ4 legacy invalid block size: $csz")
                }
                if (inBuf.size < csz) inBuf = ByteArray(csz)
                val got = readExact(input, inBuf, csz)
                if (got != csz) throw IllegalStateException("LZ4 legacy truncated block ($got < $csz)")
                val decLen = decompressBlock(inBuf, csz, outBuf)
                output.write(outBuf, 0, decLen)
            }
        }

        private fun writeLen(out: ByteArray, posIn: Int, value: Int): Int {
            var pos = posIn
            var v = value
            while (v >= 255) {
                out[pos++] = 255.toByte()
                v -= 255
            }
            out[pos++] = v.toByte()
            return pos
        }

        fun compressBlock(src: ByteArray, srcLen: Int, dst: ByteArray): Int {
            val table = IntArray(HASH_SIZE) { -1 }
            var ip = 0
            var anchor = 0
            var op = 0
            val matchLimit = srcLen - LAST_LITERALS
            val mfLimit = srcLen - MF_LIMIT

            if (srcLen >= MF_LIMIT) {
                while (ip <= mfLimit) {
                    val h = hash4(src, ip)
                    val ref = table[h]
                    table[h] = ip
                    if (ref < 0 || ip - ref > MAX_DISTANCE || !eq4(src, ref, ip)) {
                        ip++
                        continue
                    }

                    val litLen = ip - anchor
                    val tokenPos = op++
                    val litToken = min(litLen, 15)
                    dst[tokenPos] = (litToken shl 4).toByte()
                    if (litLen >= 15) op = writeLen(dst, op, litLen - 15)
                    System.arraycopy(src, anchor, dst, op, litLen)
                    op += litLen

                    val offset = ip - ref
                    dst[op++] = (offset and 0xFF).toByte()
                    dst[op++] = ((offset ushr 8) and 0xFF).toByte()

                    var mLen = MIN_MATCH
                    while (ip + mLen < matchLimit && src[ref + mLen] == src[ip + mLen]) {
                        mLen++
                    }
                    val mlCode = mLen - MIN_MATCH
                    if (mlCode >= 15) {
                        dst[tokenPos] = (dst[tokenPos].toInt() or 15).toByte()
                        op = writeLen(dst, op, mlCode - 15)
                    } else {
                        dst[tokenPos] = (dst[tokenPos].toInt() or mlCode).toByte()
                    }
                    ip += mLen
                    anchor = ip
                    if (ip <= mfLimit) {
                        table[hash4(src, ip - 2)] = ip - 2
                    }
                }
            }

            val lastLit = srcLen - anchor
            val tokenPos = op++
            if (lastLit >= 15) {
                dst[tokenPos] = (15 shl 4).toByte()
                op = writeLen(dst, op, lastLit - 15)
            } else {
                dst[tokenPos] = (lastLit shl 4).toByte()
            }
            System.arraycopy(src, anchor, dst, op, lastLit)
            op += lastLit
            return op
        }

        fun compress(input: InputStream, output: OutputStream) {
            writeLe32(output, LZ4_LEGACY_MAGIC)
            val srcBuf = ByteArray(LZ4_BLOCK_MAX)
            val maxDst = LZ4_BLOCK_MAX + (LZ4_BLOCK_MAX / 255) + 32
            val dstBuf = ByteArray(maxDst)
            val verifyBuf = ByteArray(LZ4_BLOCK_MAX)
            val crc = CRC32()
            while (true) {
                val n = readExact(input, srcBuf, LZ4_BLOCK_MAX)
                if (n <= 0) break
                val cLen = compressBlock(srcBuf, n, dstBuf)
                // Self-verify every emitted block before writing
                val decLen = decompressBlock(dstBuf, cLen, verifyBuf)
                if (decLen != n) {
                    throw IllegalStateException("LZ4 compress verify length mismatch ($decLen != $n)")
                }
                crc.reset()
                crc.update(srcBuf, 0, n)
                val wantCrc = crc.value
                crc.reset()
                crc.update(verifyBuf, 0, decLen)
                if (crc.value != wantCrc) {
                    throw IllegalStateException("LZ4 compress verify CRC mismatch")
                }
                writeLe32(output, cLen)
                output.write(dstBuf, 0, cLen)
            }
            writeLe32(output, 0)
        }
    }

    // ------------------------------------------------------------------ Codecs

    private fun decompressBlobToFile(raw: ByteArray, off: Int, len: Int, codec: String, outFile: File) {
        val bis = BufferedInputStream(ByteArrayInputStream(raw, off, len), 64 * 1024)
        BufferedOutputStream(FileOutputStream(outFile), 64 * 1024).use { out ->
            when (codec) {
                "zstd" -> ZstdInputStream(bis).use { it.copyTo(out, 64 * 1024) }
                "lz4_legacy" -> Lz4LegacyCodec.decompress(bis, out)
                "gzip" -> GZIPInputStream(bis, 64 * 1024).use { it.copyTo(out, 64 * 1024) }
                "cpio" -> bis.copyTo(out, 64 * 1024)
                else -> throw IllegalStateException("Unsupported ramdisk codec: $codec")
            }
        }
    }

    private fun compressFileToBytes(inFile: File, codec: String): ByteArray {
        val bos = ByteArrayOutputStream(min(inFile.length().toInt(), 16 * 1024 * 1024))
        BufferedInputStream(FileInputStream(inFile), 64 * 1024).use { inp ->
            when (codec) {
                "zstd" -> ZstdOutputStream(bos, 6).use { inp.copyTo(it, 64 * 1024) }
                "lz4_legacy" -> Lz4LegacyCodec.compress(inp, bos)
                else -> throw IllegalStateException("Unsupported output codec: $codec")
            }
        }
        return bos.toByteArray()
    }

    // ------------------------------------------------------------------ ELF64 Guard

    object Elf64ModuleGuard {
        private val ARM64_PACIASP = byteArrayOf(0x3F, 0x23, 0x03, 0xD5.toByte())
        private val ARM64_BTI_C = byteArrayOf(0x5F, 0x24, 0x03, 0xD5.toByte())
        private val ARM64_RET_ZERO = byteArrayOf(
            0x00, 0x00, 0x80.toByte(), 0x52,
            0xC0.toByte(), 0x03, 0x5F, 0xD6.toByte(),
        )

        private fun u16(b: ByteArray, o: Int): Int =
            (b[o].toInt() and 0xFF) or ((b[o + 1].toInt() and 0xFF) shl 8)

        private fun u32(b: ByteArray, o: Int): Long =
            ((b[o].toLong() and 0xFF) or
                ((b[o + 1].toLong() and 0xFF) shl 8) or
                ((b[o + 2].toLong() and 0xFF) shl 16) or
                ((b[o + 3].toLong() and 0xFF) shl 24))

        private fun u64(b: ByteArray, o: Int): Long =
            u32(b, o) or (u32(b, o + 4) shl 32)

        private class Shdr(val type: Long, val offset: Long, val size: Long, val link: Int, val entsize: Long)

        fun guard(blob: ByteArray, wanted: Set<String>): Pair<ByteArray, Int>? {
            if (blob.size < 64) return null
            if (blob[0] != 0x7F.toByte() || blob[1] != 'E'.code.toByte() ||
                blob[2] != 'L'.code.toByte() || blob[3] != 'F'.code.toByte()
            ) return null
            if (blob[4] != 2.toByte() || blob[5] != 1.toByte()) return null
            if (u16(blob, 18) != 183) return null // EM_AARCH64

            val eShoff = u64(blob, 40)
            val eShentsize = u16(blob, 58)
            val eShnum = u16(blob, 60)
            if (eShoff <= 0 || eShnum <= 0 || eShentsize < 64) return null

            val sections = ArrayList<Shdr>(eShnum)
            for (i in 0 until eShnum) {
                val off = eShoff + i.toLong() * eShentsize
                if (off < 0 || off + 64 > blob.size) return null
                val o = off.toInt()
                sections.add(
                    Shdr(
                        type = u32(blob, o + 4),
                        offset = u64(blob, o + 24),
                        size = u64(blob, o + 32),
                        link = u32(blob, o + 40).toInt(),
                        entsize = u64(blob, o + 56),
                    )
                )
            }

            val data = blob.copyOf()
            var patched = 0
            for (sh in sections) {
                if (sh.type != 2L || sh.entsize < 24 || sh.link < 0 || sh.link >= sections.size) continue
                val strSh = sections[sh.link]
                if (strSh.offset < 0 || strSh.offset + strSh.size > blob.size) continue
                val strOff = strSh.offset.toInt()
                val strEnd = strOff + strSh.size.toInt()
                val count = (sh.size / sh.entsize).toInt()
                for (idx in 0 until count) {
                    val so = (sh.offset + idx.toLong() * sh.entsize).toInt()
                    if (so < 0 || so + 24 > blob.size) break
                    val stName = u32(blob, so).toInt()
                    val stShndx = u16(blob, so + 6)
                    val stValue = u64(blob, so + 8)
                    val stSize = u64(blob, so + 16)
                    if (stName < 0 || strOff + stName >= strEnd || stShndx == 0 || stShndx >= sections.size) continue
                    if (stSize < 8L) continue
                    var nul = strOff + stName
                    while (nul < strEnd && blob[nul] != 0.toByte()) nul++
                    val name = String(blob, strOff + stName, nul - (strOff + stName), Charsets.US_ASCII)
                    if (name !in wanted) continue
                    val foffLong = sections[stShndx].offset + stValue
                    if (foffLong < 0 || foffLong + 8 > data.size) continue
                    val foff = foffLong.toInt()
                    val already = (0 until 8).all { data[foff + it] == ARM64_RET_ZERO[it] }
                    if (already) continue
                    val isPac = (0 until 4).all { data[foff + it] == ARM64_PACIASP[it] }
                    val isBti = (0 until 4).all { data[foff + it] == ARM64_BTI_C[it] }
                    if (isPac || isBti) {
                        System.arraycopy(ARM64_RET_ZERO, 0, data, foff, 8)
                        patched++
                    }
                }
            }
            return if (patched > 0) data to patched else null
        }
    }

    // ------------------------------------------------------------------ Streaming CPIO

    private fun align4(n: Long): Long = (n + 3L) and 3L.inv()

    private fun readFully(input: InputStream, buf: ByteArray, len: Int): Boolean {
        var got = 0
        while (got < len) {
            val n = input.read(buf, got, len - got)
            if (n < 0) return false
            got += n
        }
        return true
    }

    private fun skipFully(input: InputStream, count: Long) {
        var remain = count
        while (remain > 0) {
            val s = input.skip(remain)
            if (s > 0) {
                remain -= s
            } else {
                if (input.read() < 0) throw IllegalStateException("Unexpected EOF skipping CPIO padding")
                remain--
            }
        }
    }

    private fun hex8(v: Long): ByteArray = "%08x".format(v and 0xFFFFFFFFL).toByteArray(Charsets.US_ASCII)

    private fun parseHex8(hdr: ByteArray, off: Int): Long {
        var res = 0L
        for (i in 0 until 8) {
            val c = hdr[off + i].toInt() and 0xFF
            val d = when (c) {
                in '0'.code..'9'.code -> c - '0'.code
                in 'a'.code..'f'.code -> c - 'a'.code + 10
                in 'A'.code..'F'.code -> c - 'A'.code + 10
                else -> throw IllegalStateException("Invalid CPIO hex digit")
            }
            res = (res shl 4) or d.toLong()
        }
        return res
    }

    private fun crc32Sum(data: ByteArray): Long {
        var s = 0L
        for (b in data) s = (s + (b.toLong() and 0xFF)) and 0xFFFFFFFFL
        return s
    }

    private fun writeCpioEntry(
        out: OutputStream,
        baseHdr: ByteArray?,
        normName: String,
        payload: ByteArray,
        mode: Long,
        ino: Long,
        magic: ByteArray,
    ): Long {
        val nameBytes = normName.toByteArray(Charsets.UTF_8) + byteArrayOf(0)
        val isCrc = String(magic, Charsets.US_ASCII) == "070702"
        val check = if (isCrc) crc32Sum(payload) else 0L
        val hdr = if (baseHdr != null) baseHdr.copyOf() else ByteArray(110).also { h ->
            System.arraycopy(magic, 0, h, 0, 6)
            for (p in 6 until 110) h[p] = '0'.code.toByte()
            System.arraycopy(hex8(ino), 0, h, 6, 8)
            System.arraycopy(hex8(mode), 0, h, 14, 8)
            val nlink = if ((mode and 0xF000L) == 0x4000L) 2L else 1L
            System.arraycopy(hex8(nlink), 0, h, 38, 8)
        }
        System.arraycopy(hex8(payload.size.toLong()), 0, hdr, 54, 8)
        System.arraycopy(hex8(nameBytes.size.toLong()), 0, hdr, 94, 8)
        System.arraycopy(hex8(check), 0, hdr, 102, 8)

        out.write(hdr)
        out.write(nameBytes)
        val namePad = (align4(110L + nameBytes.size) - (110L + nameBytes.size)).toInt()
        if (namePad > 0) out.write(ByteArray(namePad))
        if (payload.isNotEmpty()) {
            out.write(payload)
            val dataPad = (align4(payload.size.toLong()) - payload.size).toInt()
            if (dataPad > 0) out.write(ByteArray(dataPad))
        }
        return 110L + nameBytes.size + namePad + payload.size +
            (align4(payload.size.toLong()) - payload.size)
    }

    private fun copyStreamEntry(
        inp: InputStream,
        out: OutputStream,
        hdr: ByteArray,
        nameRaw: ByteArray,
        namePad: Int,
        fileSize: Long,
        dataPad: Int,
    ): Long {
        out.write(hdr)
        out.write(nameRaw)
        if (namePad > 0) out.write(ByteArray(namePad))
        val buf = ByteArray(64 * 1024)
        var remain = fileSize
        while (remain > 0) {
            val toRead = min(remain, buf.size.toLong()).toInt()
            val n = inp.read(buf, 0, toRead)
            if (n <= 0) throw IllegalStateException("Truncated CPIO stream")
            out.write(buf, 0, n)
            remain -= n
        }
        if (dataPad > 0) {
            skipFully(inp, dataPad.toLong())
            out.write(ByteArray(dataPad))
        }
        return 110L + nameRaw.size + namePad + fileSize + dataPad
    }

    private fun stripAvbFlagsFromFstab(text: String): Pair<String, Int> {
        var removed = 0
        val sb = StringBuilder(text.length)
        var idx = 0
        while (idx < text.length) {
            val nl = text.indexOf('\n', idx)
            val rawLine = if (nl >= 0) text.substring(idx, nl + 1) else text.substring(idx)
            idx = if (nl >= 0) nl + 1 else text.length

            val stripped = rawLine.trimStart()
            if (stripped.isEmpty() || stripped.startsWith("#")) {
                sb.append(rawLine)
                continue
            }
            val newline = when {
                rawLine.endsWith("\r\n") -> "\r\n"
                rawLine.endsWith("\n") -> "\n"
                else -> ""
            }
            val body = if (newline.isNotEmpty()) rawLine.dropLast(newline.length) else rawLine
            val leadLen = body.length - body.trimStart().length
            val leadWs = body.substring(0, leadLen)
            val tokens = Regex("(\\s+)|(\\S+)").findAll(body.trim()).map { it.value }.toList()
            if (tokens.size < 9) {
                sb.append(rawLine)
                continue
            }
            val kept = ArrayList<String>()
            for (flag in tokens[8].split(",")) {
                if (flag.isEmpty()) continue
                if (flag == "avb" || flag.startsWith("avb=") || flag.startsWith("avb_keys=")) {
                    removed++
                } else {
                    kept.add(flag)
                }
            }
            sb.append(leadWs)
            for (ti in tokens.indices) {
                if (ti == 8) sb.append(if (kept.isNotEmpty()) kept.joinToString(",") else "defaults")
                else sb.append(tokens[ti])
            }
            sb.append(newline)
        }
        return sb.toString() to removed
    }

    private fun pad512(out: OutputStream, written: Long) {
        val rem = (written % 512L).toInt()
        if (rem != 0) out.write(ByteArray(512 - rem))
    }

    // ------------------------------------------------------------------ Public Pipeline

    fun transformPlatformAndRecovery(
        workDir: File,
        platRaw: ByteArray,
        platOff: Int,
        platLen: Int,
        platCodec: String,
        recRaw: ByteArray,
        recOff: Int,
        recLen: Int,
        recCodec: String,
        kernelZstd: String,
        forceLz4: Boolean,
        budgetBytes: Long = 62_000_000L,
    ): TransformResult {
        workDir.mkdirs()
        val platIn = File(workDir, "plat_in.cpio")
        val platOut = File(workDir, "plat_out.cpio")
        val recIn = File(workDir, "rec_in.cpio")
        val recOut = File(workDir, "rec_out.cpio")

        try {
            decompressBlobToFile(platRaw, platOff, platLen, platCodec, platIn)
            decompressBlobToFile(recRaw, recOff, recLen, recCodec, recIn)

            // ---- PASS 1: Platform CPIO sanitization + ELF64 SCP overlay capture
            val overlays = LinkedHashMap<String, ByteArray>()
            var miuiDropped = 0
            var manifestRelocated = 0
            var fstabAvbStripped = 0
            var scpKosGuarded = 0
            var platModified = false
            var bootManifestHdr: ByteArray? = null
            var bootManifestPayload: ByteArray? = null
            val platDirs = HashSet<String>()
            var platMaxIno = 0L
            var platMagic = "070701".toByteArray(Charsets.US_ASCII)
            var platWritten = 0L

            BufferedInputStream(FileInputStream(platIn), 64 * 1024).use { inp ->
                BufferedOutputStream(FileOutputStream(platOut), 64 * 1024).use { out ->
                    val hdr = ByteArray(110)
                    var first = true
                    while (readFully(inp, hdr, 110)) {
                        val magicStr = String(hdr, 0, 6, Charsets.US_ASCII)
                        if (magicStr != "070701" && magicStr != "070702") {
                            throw IllegalStateException("Platform CPIO invalid magic: $magicStr")
                        }
                        if (first) {
                            platMagic = hdr.copyOfRange(0, 6)
                            first = false
                        }
                        val ino = parseHex8(hdr, 6)
                        if (ino > platMaxIno) platMaxIno = ino
                        val mode = parseHex8(hdr, 14)
                        val fileSize = parseHex8(hdr, 54)
                        val nameSize = parseHex8(hdr, 94).toInt()
                        if (nameSize <= 0 || nameSize > 4096) {
                            throw IllegalStateException("Platform CPIO invalid namesize: $nameSize")
                        }
                        val nameRaw = ByteArray(nameSize)
                        if (!readFully(inp, nameRaw, nameSize)) {
                            throw IllegalStateException("Platform CPIO truncated filename")
                        }
                        val namePad = (align4(110L + nameSize) - (110L + nameSize)).toInt()
                        if (namePad > 0) skipFully(inp, namePad.toLong())
                        val dataPad = (align4(fileSize) - fileSize).toInt()

                        val rawName = String(nameRaw, 0, nameSize - 1, Charsets.UTF_8).trimEnd('\u0000')
                        if (rawName == "TRAILER!!!") {
                            if (bootManifestPayload != null) {
                                for (d in listOf("vendor", "vendor/etc", "vendor/etc/vintf", "vendor/etc/vintf/manifest")) {
                                    if (d !in platDirs) {
                                        platMaxIno++
                                        platWritten += writeCpioEntry(out, null, d, ByteArray(0), 0x41EDL, platMaxIno, platMagic)
                                        platDirs.add(d)
                                    }
                                }
                                platWritten += writeCpioEntry(
                                    out, bootManifestHdr, BOOT_MANIFEST_DST, bootManifestPayload!!, 0x81A4L, platMaxIno + 1, platMagic
                                )
                            }
                            out.write(hdr)
                            out.write(nameRaw)
                            if (namePad > 0) out.write(ByteArray(namePad))
                            platWritten += 110L + nameSize + namePad
                            break
                        }

                        val norm = if (rawName.startsWith("./")) rawName.substring(2) else rawName
                        val isReg = (mode and 0xF000L) == 0x8000L
                        val isDir = (mode and 0xF000L) == 0x4000L
                        if (isDir) platDirs.add(norm)

                        if (norm == BOOT_MANIFEST_SRC) {
                            val buf = ByteArray(fileSize.toInt())
                            if (!readFully(inp, buf, buf.size)) throw IllegalStateException("Truncated boot manifest")
                            if (dataPad > 0) skipFully(inp, dataPad.toLong())
                            bootManifestHdr = hdr.copyOf()
                            bootManifestPayload = buf
                            manifestRelocated++
                            platModified = true
                            continue
                        }

                        if (norm in DROP_EXACT || norm == "res" || norm.startsWith("res/")) {
                            skipFully(inp, fileSize + dataPad)
                            miuiDropped++
                            platModified = true
                            continue
                        }

                        if (isReg && FSTAB_RE.matches(norm) && fileSize <= 256 * 1024) {
                            val buf = ByteArray(fileSize.toInt())
                            if (!readFully(inp, buf, buf.size)) throw IllegalStateException("Truncated fstab")
                            if (dataPad > 0) skipFully(inp, dataPad.toLong())
                            val text = String(buf, Charsets.UTF_8)
                            val (newText, removed) = stripAvbFlagsFromFstab(text)
                            if (removed > 0) {
                                fstabAvbStripped += removed
                                platModified = true
                                platWritten += writeCpioEntry(
                                    out, hdr, norm, newText.toByteArray(Charsets.UTF_8), mode, ino, platMagic
                                )
                            } else {
                                platWritten += writeCpioEntry(out, hdr, norm, buf, mode, ino, platMagic)
                            }
                            continue
                        }

                        val baseName = norm.substringAfterLast('/')
                        if (isReg && norm.startsWith("lib/modules/") && baseName in MODULE_TARGETS && fileSize <= 8 * 1024 * 1024) {
                            val buf = ByteArray(fileSize.toInt())
                            if (!readFully(inp, buf, buf.size)) throw IllegalStateException("Truncated ko")
                            if (dataPad > 0) skipFully(inp, dataPad.toLong())
                            val guarded = Elf64ModuleGuard.guard(buf, MODULE_TARGETS[baseName]!!)
                            if (guarded != null) {
                                overlays[norm] = guarded.first
                                scpKosGuarded++
                            }
                            // Leave platform .ko untouched for normal Android boot
                            platWritten += writeCpioEntry(out, hdr, norm, buf, mode, ino, platMagic)
                            continue
                        }

                        platWritten += copyStreamEntry(inp, out, hdr, nameRaw, namePad, fileSize, dataPad)
                    }
                    pad512(out, platWritten)
                }
            }

            // ---- PASS 2: Recovery CPIO module isolation + guarded SCP overlay injection
            var fallbackKosMoved = 0
            var loadScriptPatched = 0
            var recModified = false
            val recDirs = HashSet<String>()
            var recMaxIno = 0L
            var recMagic = "070701".toByteArray(Charsets.US_ASCII)
            var recWritten = 0L

            BufferedInputStream(FileInputStream(recIn), 64 * 1024).use { inp ->
                BufferedOutputStream(FileOutputStream(recOut), 64 * 1024).use { out ->
                    val hdr = ByteArray(110)
                    var first = true
                    while (readFully(inp, hdr, 110)) {
                        val magicStr = String(hdr, 0, 6, Charsets.US_ASCII)
                        if (magicStr != "070701" && magicStr != "070702") {
                            throw IllegalStateException("Recovery CPIO invalid magic: $magicStr")
                        }
                        if (first) {
                            recMagic = hdr.copyOfRange(0, 6)
                            first = false
                        }
                        val ino = parseHex8(hdr, 6)
                        if (ino > recMaxIno) recMaxIno = ino
                        val mode = parseHex8(hdr, 14)
                        val fileSize = parseHex8(hdr, 54)
                        val nameSize = parseHex8(hdr, 94).toInt()
                        if (nameSize <= 0 || nameSize > 4096) {
                            throw IllegalStateException("Recovery CPIO invalid namesize: $nameSize")
                        }
                        val nameRaw = ByteArray(nameSize)
                        if (!readFully(inp, nameRaw, nameSize)) {
                            throw IllegalStateException("Recovery CPIO truncated filename")
                        }
                        val namePad = (align4(110L + nameSize) - (110L + nameSize)).toInt()
                        if (namePad > 0) skipFully(inp, namePad.toLong())
                        val dataPad = (align4(fileSize) - fileSize).toInt()

                        val rawName = String(nameRaw, 0, nameSize - 1, Charsets.UTF_8).trimEnd('\u0000')
                        if (rawName == "TRAILER!!!") {
                            for ((rel, blob) in overlays) {
                                val parts = rel.split('/')
                                for (pi in 1 until parts.size) {
                                    val dir = parts.subList(0, pi).joinToString("/")
                                    if (dir !in recDirs) {
                                        recMaxIno++
                                        recWritten += writeCpioEntry(out, null, dir, ByteArray(0), 0x41EDL, recMaxIno, recMagic)
                                        recDirs.add(dir)
                                    }
                                }
                                recMaxIno++
                                recWritten += writeCpioEntry(out, null, rel, blob, 0x81A4L, recMaxIno, recMagic)
                                recModified = true
                            }
                            out.write(hdr)
                            out.write(nameRaw)
                            if (namePad > 0) out.write(ByteArray(namePad))
                            recWritten += 110L + nameSize + namePad
                            break
                        }

                        val norm = if (rawName.startsWith("./")) rawName.substring(2) else rawName
                        val isReg = (mode and 0xF000L) == 0x8000L
                        val isDir = (mode and 0xF000L) == 0x4000L
                        if (isDir) recDirs.add(norm)

                        if (norm in overlays) {
                            skipFully(inp, fileSize + dataPad)
                            recModified = true
                            continue
                        }

                        if (isReg && norm.startsWith("lib/modules/") && norm.count { it == '/' } == 2 && norm.endsWith(".ko")) {
                            if ("lib/modules/rodin-fallback" !in recDirs) {
                                for (d in listOf("lib", "lib/modules", "lib/modules/rodin-fallback")) {
                                    if (d !in recDirs) {
                                        recMaxIno++
                                        recWritten += writeCpioEntry(out, null, d, ByteArray(0), 0x41EDL, recMaxIno, recMagic)
                                        recDirs.add(d)
                                    }
                                }
                            }
                            val dst = "lib/modules/rodin-fallback/" + norm.substringAfterLast('/')
                            val buf = ByteArray(fileSize.toInt())
                            if (!readFully(inp, buf, buf.size)) throw IllegalStateException("Truncated recovery ko")
                            if (dataPad > 0) skipFully(inp, dataPad.toLong())
                            recWritten += writeCpioEntry(out, hdr, dst, buf, mode, ino, recMagic)
                            fallbackKosMoved++
                            recModified = true
                            continue
                        }

                        if (isReg && norm == "system/bin/load-touch-modules.sh" && fileSize <= 256 * 1024) {
                            val buf = ByteArray(fileSize.toInt())
                            if (!readFully(inp, buf, buf.size)) throw IllegalStateException("Truncated load-touch-modules.sh")
                            if (dataPad > 0) skipFully(inp, dataPad.toLong())
                            val stxt = String(buf, Charsets.UTF_8)
                            if (!stxt.contains("rodin-fallback") && stxt.contains(OLD_MODULE_DIRS)) {
                                val updated = stxt.replace(OLD_MODULE_DIRS, NEW_MODULE_DIRS)
                                recWritten += writeCpioEntry(
                                    out, hdr, norm, updated.toByteArray(Charsets.UTF_8), mode, ino, recMagic
                                )
                                loadScriptPatched = 1
                                recModified = true
                            } else {
                                recWritten += writeCpioEntry(out, hdr, norm, buf, mode, ino, recMagic)
                            }
                            continue
                        }

                        recWritten += copyStreamEntry(inp, out, hdr, nameRaw, namePad, fileSize, dataPad)
                    }
                    pad512(out, recWritten)
                }
            }

            // Recompress platform only when modified (preserve source codec)
            val finalPlatCodec = if (platCodec == "zstd" || platCodec == "lz4_legacy") platCodec else "lz4_legacy"
            val platBlob = if (platModified) compressFileToBytes(platOut, finalPlatCodec) else null
            val platBytesEst = (platBlob?.size ?: platLen).toLong()

            // Choose recovery codec: forceLz4 or non-zstd kernel -> lz4_legacy
            val wantLz4 = forceLz4 || kernelZstd == "no"
            var outRecCodec = if (wantLz4) "lz4_legacy" else if (recCodec == "zstd" || recCodec == "lz4_legacy") recCodec else "zstd"
            var recBlob: ByteArray? = null
            if (recModified || (wantLz4 && recCodec != "lz4_legacy")) {
                var candidate = compressFileToBytes(recOut, outRecCodec)
                if (outRecCodec == "lz4_legacy" && platBytesEst + candidate.size.toLong() >= budgetBytes) {
                    if (forceLz4) {
                        throw IllegalStateException(
                            "LZ4 recovery (${"%.2f".format(candidate.size / 1_048_576f)} MiB) + platform " +
                                "exceeds ${budgetBytes / 1_000_000} MB budget. Disable 'Force LZ4 ramdisk' to use zstd."
                        )
                    } else {
                        outRecCodec = "zstd"
                        candidate = compressFileToBytes(recOut, outRecCodec)
                    }
                }
                recBlob = candidate
            }

            return TransformResult(
                platformBlob = platBlob,
                recoveryBlob = recBlob,
                stats = TransformStats(
                    miuiDropped = miuiDropped,
                    manifestRelocated = manifestRelocated,
                    fstabAvbStripped = fstabAvbStripped,
                    fallbackKosMoved = fallbackKosMoved,
                    loadScriptPatched = loadScriptPatched,
                    scpKosGuarded = scpKosGuarded,
                    platformModified = platModified,
                    recoveryModified = recBlob != null,
                    platformCodec = if (platBlob != null) finalPlatCodec else platCodec,
                    recoveryCodec = if (recBlob != null) outRecCodec else recCodec,
                ),
            )
        } finally {
            platIn.delete()
            platOut.delete()
            recIn.delete()
            recOut.delete()
        }
    }
}
