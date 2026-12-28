package com.rodin.repacker

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.zip.GZIPInputStream

object RepackEngine {
    const val GITHUB_REPO = "catui0041-alt/OrangeFox-rodin"
    const val OFOX_ASSET_NAME = "OrangeFox-rodin-Universal-AVB-DISABLED.img"
    const val SUMS_ASSET_NAME = "RODIN-ORANGEFOX-SHA256SUMS.txt"
    const val OUTPUT_DIR_NAME = "RodinRepacker"
    const val OUTPUT_FILE_NAME = "OrangeFox-rodin-repacked.img"
    const val BACKUP_FILE_NAME = "vendor_boot_backup.img"
    const val EXPECTED_SIZE = 67_108_864L

    data class ImageInfo(
        val sizeBytes: Long,
        val ramdiskBytes: Long,
        val platformBytes: Long,
        val platformCodec: String,
        val recoveryBytes: Long,
        val recoveryCodec: String,
        val bootconfigBytes: Long,
        val avbFooter: Boolean,
        val rawInspect: String,
    )

    data class ReleaseInfo(
        val tagName: String,
        val downloadUrl: String,
        val assetSize: Long,
        val expectedSha256: String?,
    )

    data class DownloadProgress(
        val percent: Int,
        val downloadedMb: Float,
        val totalMb: Float,
        val speedMbps: Float,
    )

    data class RepackResult(
        val savedDisplayPath: String,
        val sizeBytes: Long,
        val sha256: String,
        val readiness: String,
        val readinessDetail: String,
        val lz4EofPadded: Int,
        val dtbPropsRemoved: Int,
        val ramdiskBytes: Long,
        val platformCodec: String,
        val recoveryCodec: String,
        val kernelZstd: String,
        val log: String,
        val hasBackup: Boolean,
    )

    fun vbpatchFile(context: Context): File =
        File(context.applicationInfo.nativeLibraryDir, "librodin_vbpatch.so")

    fun workDir(context: Context): File =
        File(context.cacheDir, "rodin_work").apply { mkdirs() }

    fun cachedOfoxFile(context: Context): File =
        File(context.filesDir, OFOX_ASSET_NAME)

    fun sha256(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        FileInputStream(file).use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    suspend fun copyUriToFile(context: Context, uri: Uri, dest: File): Long =
        withContext(Dispatchers.IO) {
            var total = 0L
            context.contentResolver.openInputStream(uri)?.use { input ->
                FileOutputStream(dest).use { output ->
                    val buf = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n <= 0) break
                        output.write(buf, 0, n)
                        total += n
                    }
                }
            } ?: error("Cannot open selected file")
            total
        }

    fun checkMagic(file: File): String {
        if (!file.exists() || file.length() < 16) return "EMPTY"
        val head = ByteArray(8)
        FileInputStream(file).use { it.read(head) }
        val ascii = String(head, Charsets.US_ASCII)
        return when {
            ascii == "VNDRBOOT" -> "VNDRBOOT"
            ascii == "ANDROID!" -> "ANDROID!"
            else -> "UNKNOWN"
        }
    }

    private fun runProcess(cmd: List<String>): Pair<Int, String> {
        val pb = ProcessBuilder(cmd).redirectErrorStream(true)
        val proc = pb.start()
        val out = BufferedReader(InputStreamReader(proc.inputStream)).use { it.readText() }
        val rc = proc.waitFor()
        return rc to out.trim()
    }

    suspend fun inspectImage(context: Context, file: File): ImageInfo =
        withContext(Dispatchers.IO) {
            val info = VendorBootPatcher.inspect(file)
            val plat = info.entries.firstOrNull { it.type == 1 }
            val rec = info.entries.firstOrNull { it.type == 2 }
            ImageInfo(
                sizeBytes = info.sizeBytes,
                ramdiskBytes = info.ramdiskBytes,
                platformBytes = plat?.size?.toLong() ?: 0L,
                platformCodec = plat?.codec ?: "unknown",
                recoveryBytes = rec?.size?.toLong() ?: 0L,
                recoveryCodec = rec?.codec ?: "unknown",
                bootconfigBytes = info.bootconfigBytes,
                avbFooter = info.avbFooter,
                rawInspect = info.rawSummary,
            )
        }

    suspend fun dumpCurrentVendorBoot(context: Context, dest: File): Pair<String, String> =
        withContext(Dispatchers.IO) {
            val (_, slotRaw) = runProcess(listOf("getprop", "ro.boot.slot_suffix"))
            val slot = when (slotRaw.trim()) {
                "_a", "_b" -> slotRaw.trim()
                else -> "_a"
            }
            val block = "/dev/block/by-name/vendor_boot$slot"
            val cmd = "dd if='$block' of='${dest.absolutePath}' bs=4096 && chmod 644 '${dest.absolutePath}'"
            val (rc, out) = runProcess(listOf("su", "-c", cmd))
            if (rc != 0 || !dest.exists() || dest.length() < 4096) {
                throw IllegalStateException(out.ifBlank { "su dump failed ($rc)" })
            }
            val backupDisplay = saveToDownloads(context, dest, BACKUP_FILE_NAME)
            slot to backupDisplay
        }

    suspend fun checkKernelZstd(allowRoot: Boolean = false): String = withContext(Dispatchers.IO) {
        try {
            val cfgFile = File("/proc/config.gz")
            val stream = if (cfgFile.canRead()) {
                GZIPInputStream(FileInputStream(cfgFile))
            } else if (allowRoot) {
                val p = ProcessBuilder("su", "-c", "cat /proc/config.gz").start()
                GZIPInputStream(p.inputStream)
            } else {
                return@withContext "unknown"
            }
            stream.bufferedReader().useLines { lines ->
                for (ln in lines) {
                    if (ln == "CONFIG_RD_ZSTD=y") return@withContext "yes"
                    if (ln.contains("CONFIG_RD_ZSTD is not set")) return@withContext "no"
                }
            }
            "unknown"
        } catch (_: Exception) {
            "unknown"
        }
    }

    suspend fun fetchLatestRelease(repo: String = GITHUB_REPO): ReleaseInfo =
        withContext(Dispatchers.IO) {
            fun openUrl(urlStr: String, acceptHeader: String? = null): String {
                val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 15_000
                    readTimeout = 20_000
                    instanceFollowRedirects = true
                    if (acceptHeader != null) setRequestProperty("Accept", acceptHeader)
                    setRequestProperty("User-Agent", "RodinRepacker/2.0")
                }
                val code = conn.responseCode
                if (code !in 200..299) {
                    throw IllegalStateException("GitHub HTTP $code")
                }
                return conn.inputStream.bufferedReader().use { it.readText() }
            }

            fun parseRelease(rel: JSONObject): ReleaseInfo? {
                val tag = rel.optString("tag_name")
                val assets = rel.optJSONArray("assets") ?: return null
                var imgUrl: String? = null
                var imgSize = 0L
                var sumsUrl: String? = null
                for (i in 0 until assets.length()) {
                    val a = assets.getJSONObject(i)
                    when (a.optString("name")) {
                        OFOX_ASSET_NAME -> {
                            imgUrl = a.optString("browser_download_url")
                            imgSize = a.optLong("size", 0L)
                        }
                        SUMS_ASSET_NAME -> sumsUrl = a.optString("browser_download_url")
                    }
                }
                if (imgUrl.isNullOrBlank()) return null
                var expectedSha: String? = null
                if (!sumsUrl.isNullOrBlank()) {
                    runCatching {
                        val txt = openUrl(sumsUrl)
                        txt.lines().forEach { line ->
                            if (line.trim().endsWith(OFOX_ASSET_NAME)) {
                                expectedSha = line.trim().split(Regex("\\s+")).firstOrNull()
                            }
                        }
                    }
                }
                return ReleaseInfo(tag, imgUrl, imgSize, expectedSha)
            }

            // Prefer releases/latest, fallback to latest 8 releases containing the asset
            runCatching {
                val obj = JSONObject(openUrl("https://api.github.com/repos/$repo/releases/latest", "application/vnd.github+json"))
                parseRelease(obj)
            }.getOrNull()?.let { return@withContext it }

            val arr = JSONArray(openUrl("https://api.github.com/repos/$repo/releases?per_page=8", "application/vnd.github+json"))
            for (i in 0 until arr.length()) {
                parseRelease(arr.getJSONObject(i))?.let { return@withContext it }
            }
            error("No release with $OFOX_ASSET_NAME found")
        }

    suspend fun downloadWithProgress(
        release: ReleaseInfo,
        destFile: File,
        isCancelled: () -> Boolean,
        onProgress: (DownloadProgress) -> Unit,
    ): Boolean = withContext(Dispatchers.IO) {
        if (destFile.exists() && release.expectedSha256 != null) {
            if (sha256(destFile).equals(release.expectedSha256, ignoreCase = true)) {
                val mb = destFile.length() / 1_048_576f
                onProgress(DownloadProgress(100, mb, mb, 0f))
                return@withContext true
            }
        }

        val tmpFile = File(destFile.parentFile, destFile.name + ".part")
        tmpFile.delete()
        val conn = (URL(release.downloadUrl).openConnection() as HttpURLConnection).apply {
            connectTimeout = 20_000
            readTimeout = 30_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "RodinRepacker/2.0")
        }
        val code = conn.responseCode
        if (code !in 200..299) throw IllegalStateException("Download HTTP $code")
        val total = if (conn.contentLengthLong > 0) conn.contentLengthLong else release.assetSize
        val startNs = System.nanoTime()
        var downloaded = 0L
        var lastEmit = 0L

        conn.inputStream.use { input ->
            FileOutputStream(tmpFile).use { output ->
                val buf = ByteArray(64 * 1024)
                while (true) {
                    if (isCancelled()) {
                        tmpFile.delete()
                        error("Cancelled")
                    }
                    val n = input.read(buf)
                    if (n <= 0) break
                    output.write(buf, 0, n)
                    downloaded += n
                    val now = System.nanoTime()
                    if (now - lastEmit > 120_000_000L || downloaded == total) {
                        val elapsedSec = ((now - startNs) / 1e9f).coerceAtLeast(0.05f)
                        val dlMb = downloaded / 1_048_576f
                        val totMb = if (total > 0) total / 1_048_576f else 64f
                        val pct = if (total > 0) ((downloaded * 100L) / total).toInt().coerceIn(0, 100) else 0
                        onProgress(DownloadProgress(pct, dlMb, totMb, dlMb / elapsedSec))
                        lastEmit = now
                    }
                }
            }
        }

        if (release.expectedSha256 != null) {
            val got = sha256(tmpFile)
            if (!got.equals(release.expectedSha256, ignoreCase = true)) {
                tmpFile.delete()
                throw IllegalStateException("SHA_MISMATCH")
            }
        }

        if (destFile.exists()) destFile.delete()
        if (!tmpFile.renameTo(destFile)) {
            tmpFile.copyTo(destFile, overwrite = true)
            tmpFile.delete()
        }
        false
    }

    suspend fun runRepack(
        context: Context,
        curImg: File,
        recImg: File,
        hasBackup: Boolean,
        forceLz4: Boolean = false,
        useRomDtbCmdline: Boolean = false,
        onStatus: (String) -> Unit,
    ): RepackResult = withContext(Dispatchers.IO) {
        val wd = workDir(context)
        val outTmp = File(wd, OUTPUT_FILE_NAME)
        outTmp.delete()
        val kzstd = checkKernelZstd(allowRoot = hasBackup)

        onStatus("repack")
        val pOut = VendorBootPatcher.buildUniversalWithUserModules(
            userFile = curImg,
            uniFile = recImg,
            outFile = outTmp,
            workDir = wd,
            kernelZstd = kzstd,
            forceLz4 = forceLz4,
            useRomDtbCmdline = useRomDtbCmdline,
        )
        if (!outTmp.exists() || outTmp.length() != EXPECTED_SIZE) {
            throw IllegalStateException("Unexpected output size: ${outTmp.length()} bytes")
        }

        onStatus("verify")
        val postInspect = VendorBootPatcher.inspect(outTmp)
        val rdBytes = pOut.ramdiskBytes
        val platCodec = pOut.platformCodec
        val recCodec = pOut.recoveryCodec
        val lz4Eof = pOut.lz4EofPadded
        val dtbRemoved = pOut.dtbPropsRemoved

        val lowReasons = mutableListOf<String>()
        val medReasons = mutableListOf<String>()
        if (kzstd == "no" && (recCodec == "zstd" || platCodec == "zstd")) {
            lowReasons += "Kernel lacks CONFIG_RD_ZSTD=y"
        }
        if (rdBytes > 54_525_952L) {
            lowReasons += "Combined ramdisk > 52 MiB"
        } else if (rdBytes > 50_331_648L) {
            medReasons += "Combined ramdisk 48–52 MiB"
        }
        if (kzstd == "unknown" && (recCodec == "zstd" || platCodec == "zstd")) {
            medReasons += "CONFIG_RD_ZSTD unknown"
        }

        val (readiness, detail) = when {
            lowReasons.isNotEmpty() -> "LOW" to lowReasons.joinToString("; ")
            medReasons.isNotEmpty() -> "MEDIUM" to medReasons.joinToString("; ")
            else -> "HIGH" to "All checks passed"
        }

        val savedPath = saveToDownloads(context, outTmp, OUTPUT_FILE_NAME)
        val digest = sha256(outTmp)
        val outLen = outTmp.length()
        outTmp.delete()
        val fullLog = buildString {
            appendLine("=== VendorBootPatcher (pure Kotlin) ===")
            appendLine(pOut.summaryLine)
            pOut.universalStats?.let {
                appendLine("=== Universal Base Build (v2.0.0) ===")
                appendLine(it.summary())
            }
            pOut.cpioStats?.let {
                appendLine("=== CPIO Protection ===")
                appendLine(it.summary())
            }
            appendLine("=== post-write inspect ===")
            appendLine(postInspect.rawSummary)
            appendLine("kernel_zstd=$kzstd")
        }

        RepackResult(
            savedDisplayPath = savedPath,
            sizeBytes = outLen,
            sha256 = digest,
            readiness = readiness,
            readinessDetail = detail,
            lz4EofPadded = lz4Eof,
            dtbPropsRemoved = dtbRemoved,
            ramdiskBytes = rdBytes,
            platformCodec = platCodec,
            recoveryCodec = recCodec,
            kernelZstd = kzstd,
            log = fullLog,
            hasBackup = hasBackup,
        )
    }

    private fun saveToDownloads(context: Context, src: File, displayName: String): String {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val resolver = context.contentResolver
            val relPath = "${Environment.DIRECTORY_DOWNLOADS}/$OUTPUT_DIR_NAME/"
            // Remove existing matching entry (by exact URI) so HyperOS/Android 10+
            // overwrites cleanly instead of creating "OrangeFox-rodin-repacked (1).img".
            runCatching {
                val sel = "${MediaStore.MediaColumns.DISPLAY_NAME}=? AND ${MediaStore.MediaColumns.RELATIVE_PATH}=?"
                resolver.query(
                    MediaStore.Downloads.EXTERNAL_CONTENT_URI,
                    arrayOf(MediaStore.MediaColumns._ID),
                    sel,
                    arrayOf(displayName, relPath),
                    null,
                )?.use { cursor ->
                    while (cursor.moveToNext()) {
                        val id = cursor.getLong(0)
                        val oldUri = android.content.ContentUris.withAppendedId(
                            MediaStore.Downloads.EXTERNAL_CONTENT_URI,
                            id,
                        )
                        resolver.delete(oldUri, null, null)
                    }
                }
            }
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, displayName)
                put(MediaStore.MediaColumns.MIME_TYPE, "application/octet-stream")
                put(MediaStore.MediaColumns.RELATIVE_PATH, relPath)
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            }
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: error("Failed to create Downloads entry")
            resolver.openOutputStream(uri)?.use { out ->
                FileInputStream(src).use { inp -> inp.copyTo(out) }
            } ?: error("Failed to write output file")
            values.clear()
            values.put(MediaStore.MediaColumns.IS_PENDING, 0)
            resolver.update(uri, values, null, null)
            return "Download/$OUTPUT_DIR_NAME/$displayName"
        } else {
            @Suppress("DEPRECATION")
            val dir = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                OUTPUT_DIR_NAME,
            ).apply { mkdirs() }
            val dst = File(dir, displayName)
            src.copyTo(dst, overwrite = true)
            return dst.absolutePath
        }
    }
}
