package com.rodin.repacker

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CloudDownload
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import java.io.File
import java.util.Locale

private val BgDark = Color(0xFF0E1117)
private val CardDark = Color(0xFF171C26)
private val CardBorder = Color(0xFF283040)
private val OrangePrimary = Color(0xFFFF6D00)
private val OrangeLight = Color(0xFFFF9E40)
private val TextMuted = Color(0xFF9AA5B8)
private val GreenOk = Color(0xFF2ECC71)
private val YellowWarn = Color(0xFFF39C12)
private val RedErr = Color(0xFFE74C3C)

private val RodinColorScheme = darkColorScheme(
    primary = OrangePrimary,
    secondary = OrangeLight,
    background = BgDark,
    surface = CardDark,
    onPrimary = Color.White,
    onBackground = Color.White,
    onSurface = Color.White,
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            MaterialTheme(colorScheme = RodinColorScheme) {
                Surface(modifier = Modifier.fillMaxSize(), color = BgDark) {
                    RodinRepackerApp()
                }
            }
        }
    }
}

@Composable
fun RodinRepackerApp() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    val prefs = remember { context.getSharedPreferences("rodin_prefs", Context.MODE_PRIVATE) }
    var appLang by remember {
        val saved = prefs.getString("lang", "en") ?: "en"
        mutableStateOf(AppLang.entries.firstOrNull { it.code == saved } ?: AppLang.EN)
    }
    var showLangDialog by remember { mutableStateOf(false) }
    val s = stringsFor(appLang)
    val dir = if (appLang.isRtl) LayoutDirection.Rtl else LayoutDirection.Ltr

    var step by remember { mutableIntStateOf(1) }
    var busy by remember { mutableStateOf(false) }
    var errorMsg by remember { mutableStateOf<String?>(null) }

    // Step 1 state
    var sourceFile by remember { mutableStateOf<File?>(null) }
    var sourceInfo by remember { mutableStateOf<RepackEngine.ImageInfo?>(null) }
    var hasBackup by remember { mutableStateOf(false) }
    var backupNote by remember { mutableStateOf<String?>(null) }

    // Step 2 state
    var releaseInfo by remember { mutableStateOf<RepackEngine.ReleaseInfo?>(null) }
    var releaseLoading by remember { mutableStateOf(false) }
    var dlProgress by remember { mutableStateOf<RepackEngine.DownloadProgress?>(null) }
    var dlCancelled by remember { mutableStateOf(false) }
    var ofoxFile by remember { mutableStateOf<File?>(null) }
    var ofoxFromCache by remember { mutableStateOf(false) }

    // Step 3/4 state
    var repackPhase by remember { mutableStateOf("") }
    var forceLz4 by remember { mutableStateOf(false) }
    var useRomDtbCmdline by remember { mutableStateOf(false) }
    LaunchedEffect(step) {
        if (step == 3) {
            val kz = RepackEngine.checkKernelZstd(allowRoot = hasBackup)
            if (kz == "no") forceLz4 = true
        }
    }
    var result by remember { mutableStateOf<RepackEngine.RepackResult?>(null) }

    // File pickers
    val sourcePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            busy = true
            errorMsg = null
            backupNote = null
            hasBackup = false
            try {
                val dest = File(RepackEngine.workDir(context), "source_vendor_boot.img")
                RepackEngine.copyUriToFile(context, uri, dest)
                when (RepackEngine.checkMagic(dest)) {
                    "ANDROID!" -> throw IllegalArgumentException(s.wrongBootImg)
                    "VNDRBOOT" -> {
                        val info = RepackEngine.inspectImage(context, dest)
                        sourceFile = dest
                        sourceInfo = info
                    }
                    else -> throw IllegalArgumentException(s.invalidImg)
                }
            } catch (e: Exception) {
                errorMsg = e.message ?: s.invalidImg
            } finally {
                busy = false
            }
        }
    }

    val ofoxPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            busy = true
            errorMsg = null
            try {
                val dest = File(RepackEngine.workDir(context), "local_ofox.img")
                RepackEngine.copyUriToFile(context, uri, dest)
                if (RepackEngine.checkMagic(dest) != "VNDRBOOT") {
                    throw IllegalArgumentException(s.invalidImg)
                }
                RepackEngine.inspectImage(context, dest)
                ofoxFile = dest
                ofoxFromCache = true
                step = 3
            } catch (e: Exception) {
                errorMsg = e.message ?: s.invalidImg
            } finally {
                busy = false
            }
        }
    }

    // Fetch latest GitHub release automatically when entering step 2
    LaunchedEffect(step) {
        if (step == 2 && releaseInfo == null && !releaseLoading) {
            releaseLoading = true
            errorMsg = null
            try {
                releaseInfo = RepackEngine.fetchLatestRelease()
            } catch (e: Exception) {
                errorMsg = "${s.downloadFailed} (${e.message})"
            } finally {
                releaseLoading = false
            }
        }
    }

    CompositionLocalProvider(LocalLayoutDirection provides dir) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .background(Brush.verticalGradient(listOf(Color(0xFF141822), BgDark, BgDark)))
                .padding(horizontal = 20.dp)
                .padding(top = 48.dp, bottom = 24.dp)
                .verticalScroll(rememberScrollState()),
        ) {
            // Top bar
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = s.appTitle,
                        fontSize = 24.sp,
                        fontWeight = FontWeight.Bold,
                        color = Color.White,
                    )
                    Text(
                        text = s.appSubtitle,
                        fontSize = 13.sp,
                        color = TextMuted,
                    )
                }
                Surface(
                    modifier = Modifier
                        .clip(RoundedCornerShape(12.dp))
                        .border(1.dp, CardBorder, RoundedCornerShape(12.dp))
                        .clickable { showLangDialog = true },
                    color = CardDark,
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Rounded.Language, null, tint = OrangeLight, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = appLang.code.uppercase(Locale.ROOT),
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                            color = OrangeLight,
                        )
                    }
                }
            }

            if (showLangDialog) {
                AlertDialog(
                    onDismissRequest = { showLangDialog = false },
                    containerColor = CardDark,
                    title = { Text(s.chooseLanguage, color = Color.White, fontWeight = FontWeight.Bold) },
                    text = {
                        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            AppLang.entries.forEach { lang ->
                                val selected = lang == appLang
                                Surface(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clip(RoundedCornerShape(10.dp))
                                        .border(
                                            1.dp,
                                            if (selected) OrangePrimary else CardBorder,
                                            RoundedCornerShape(10.dp),
                                        )
                                        .clickable {
                                            appLang = lang
                                            prefs.edit().putString("lang", lang.code).apply()
                                            showLangDialog = false
                                        },
                                    color = if (selected) OrangePrimary.copy(alpha = 0.18f) else BgDark,
                                    shape = RoundedCornerShape(10.dp),
                                ) {
                                    Row(
                                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 11.dp),
                                        horizontalArrangement = Arrangement.SpaceBetween,
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Text(lang.label, color = Color.White, fontSize = 14.sp, fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal)
                                        Text(lang.code.uppercase(Locale.ROOT), color = if (selected) OrangeLight else TextMuted, fontSize = 11.sp)
                                    }
                                }
                            }
                        }
                    },
                    confirmButton = {},
                )
            }

            Spacer(Modifier.height(24.dp))
            StepIndicator(
                currentStep = step,
                labels = listOf(s.step1, s.step2, s.step3, s.step4),
            )
            Spacer(Modifier.height(24.dp))

            AnimatedVisibility(visible = errorMsg != null) {
                ErrorBanner(errorMsg.orEmpty())
                Spacer(Modifier.height(14.dp))
            }

            AnimatedContent(targetState = step, label = "wizard") { curStep ->
                when (curStep) {
                    1 -> Step1Source(
                        s = s,
                        busy = busy,
                        sourceInfo = sourceInfo,
                        backupNote = backupNote,
                        onPickFile = { sourcePicker.launch(arrayOf("*/*")) },
                        onDumpRoot = {
                            scope.launch {
                                busy = true
                                errorMsg = null
                                backupNote = null
                                try {
                                    val dest = File(RepackEngine.workDir(context), "dumped_vendor_boot.img")
                                    RepackEngine.dumpCurrentVendorBoot(context, dest)
                                    val info = RepackEngine.inspectImage(context, dest)
                                    sourceFile = dest
                                    sourceInfo = info
                                    hasBackup = true
                                    backupNote = s.backupSaved
                                } catch (e: Exception) {
                                    errorMsg = "${s.rootFailed}\n(${e.message})"
                                } finally {
                                    busy = false
                                }
                            }
                        },
                        onNext = {
                            errorMsg = null
                            step = 2
                        },
                    )

                    2 -> Step2Download(
                        s = s,
                        busy = busy,
                        releaseLoading = releaseLoading,
                        releaseInfo = releaseInfo,
                        dlProgress = dlProgress,
                        ofoxFromCache = ofoxFromCache,
                        onStartDownload = {
                            val rel = releaseInfo ?: return@Step2Download
                            scope.launch {
                                busy = true
                                dlCancelled = false
                                errorMsg = null
                                try {
                                    val cached = RepackEngine.cachedOfoxFile(context)
                                    val fromCache = RepackEngine.downloadWithProgress(
                                        release = rel,
                                        destFile = cached,
                                        isCancelled = { dlCancelled },
                                        onProgress = { dlProgress = it },
                                    )
                                    ofoxFile = cached
                                    ofoxFromCache = fromCache
                                    step = 3
                                } catch (e: Exception) {
                                    if (!dlCancelled) {
                                        errorMsg = if (e.message == "SHA_MISMATCH") s.shaMismatch else "${s.downloadFailed} (${e.message})"
                                    }
                                } finally {
                                    busy = false
                                }
                            }
                        },
                        onCancel = { dlCancelled = true },
                        onRetryFetch = {
                            releaseInfo = null
                            errorMsg = null
                            scope.launch {
                                releaseLoading = true
                                try {
                                    releaseInfo = RepackEngine.fetchLatestRelease()
                                } catch (e: Exception) {
                                    errorMsg = "${s.downloadFailed} (${e.message})"
                                } finally {
                                    releaseLoading = false
                                }
                            }
                        },
                        onPickLocal = { ofoxPicker.launch(arrayOf("*/*")) },
                        onBack = { step = 1 },
                    )

                    3 -> Step3Repack(
                        s = s,
                        busy = busy,
                        phase = repackPhase,
                        sourceInfo = sourceInfo,
                        ofoxName = ofoxFile?.name ?: RepackEngine.OFOX_ASSET_NAME,
                        forceLz4 = forceLz4,
                        onToggleForceLz4 = { forceLz4 = it },
                        useRomDtbCmdline = useRomDtbCmdline,
                        onToggleUseRomDtb = { useRomDtbCmdline = it },
                        onStart = {
                            val cur = sourceFile ?: return@Step3Repack
                            val rec = ofoxFile ?: return@Step3Repack
                            scope.launch {
                                busy = true
                                errorMsg = null
                                try {
                                    val res = RepackEngine.runRepack(
                                        context = context,
                                        curImg = cur,
                                        recImg = rec,
                                        hasBackup = hasBackup,
                                        forceLz4 = forceLz4,
                                        useRomDtbCmdline = useRomDtbCmdline,
                                        onStatus = { p -> repackPhase = p },
                                    )
                                    result = res
                                    step = 4
                                } catch (e: Exception) {
                                    errorMsg = "${s.repackFailed}\n${e.message}"
                                } finally {
                                    busy = false
                                    repackPhase = ""
                                }
                            }
                        },
                        onBack = { step = 2 },
                    )

                    4 -> Step4Done(
                        s = s,
                        result = result,
                        onCopy = { txt -> copyText(context, txt, s.copiedToast) },
                        onReset = {
                            sourceFile = null
                            sourceInfo = null
                            ofoxFile = null
                            dlProgress = null
                            result = null
                            hasBackup = false
                            backupNote = null
                            errorMsg = null
                            step = 1
                        },
                    )
                }
            }

            Spacer(Modifier.height(24.dp))
        }
    }
}

@Composable
private fun StepIndicator(currentStep: Int, labels: List<String>) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        labels.forEachIndexed { idx, label ->
            val num = idx + 1
            val active = num == currentStep
            val done = num < currentStep
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier.weight(1f),
            ) {
                Box(
                    modifier = Modifier
                        .size(34.dp)
                        .clip(CircleShape)
                        .background(
                            when {
                                active -> OrangePrimary
                                done -> GreenOk.copy(alpha = 0.2f)
                                else -> CardDark
                            }
                        )
                        .border(
                            width = 1.5.dp,
                            color = when {
                                active -> OrangeLight
                                done -> GreenOk
                                else -> CardBorder
                            },
                            shape = CircleShape,
                        ),
                    contentAlignment = Alignment.Center,
                ) {
                    if (done) {
                        Icon(Icons.Rounded.CheckCircle, null, tint = GreenOk, modifier = Modifier.size(20.dp))
                    } else {
                        Text(
                            text = "$num",
                            color = if (active) Color.White else TextMuted,
                            fontWeight = FontWeight.Bold,
                            fontSize = 14.sp,
                        )
                    }
                }
                Spacer(Modifier.height(6.dp))
                Text(
                    text = label,
                    fontSize = 11.sp,
                    color = if (active) Color.White else TextMuted,
                    fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                    maxLines = 1,
                )
            }
        }
    }
}

@Composable
private fun ActionCard(
    title: String,
    desc: String,
    badge: String,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    enabled: Boolean,
    accent: Color = OrangePrimary,
    onClick: () -> Unit,
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(18.dp))
            .border(1.dp, CardBorder, RoundedCornerShape(18.dp))
            .clickable(enabled = enabled, onClick = onClick),
        color = CardDark,
        shape = RoundedCornerShape(18.dp),
    ) {
        Row(
            modifier = Modifier.padding(18.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(48.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(accent.copy(alpha = 0.16f)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(icon, null, tint = accent, modifier = Modifier.size(26.dp))
            }
            Spacer(Modifier.width(14.dp))
            Column(modifier = Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(title, fontWeight = FontWeight.Bold, fontSize = 15.sp, color = Color.White)
                    Spacer(Modifier.width(8.dp))
                    Surface(
                        color = accent.copy(alpha = 0.18f),
                        shape = RoundedCornerShape(6.dp),
                    ) {
                        Text(
                            badge,
                            modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp),
                            fontSize = 10.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = accent,
                        )
                    }
                }
                Spacer(Modifier.height(4.dp))
                Text(desc, fontSize = 12.5.sp, color = TextMuted, lineHeight = 17.sp)
            }
        }
    }
}

@Composable
private fun Step1Source(
    s: AppStrings,
    busy: Boolean,
    sourceInfo: RepackEngine.ImageInfo?,
    backupNote: String?,
    onPickFile: () -> Unit,
    onDumpRoot: () -> Unit,
    onNext: () -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(s.step1Title, fontSize = 19.sp, fontWeight = FontWeight.Bold, color = Color.White)
        Text(s.step1Desc, fontSize = 13.5.sp, color = TextMuted, lineHeight = 19.sp)

        ActionCard(
            title = s.pickFileTitle,
            desc = s.pickFileDesc,
            badge = s.noRootBadge,
            icon = Icons.Rounded.FolderOpen,
            enabled = !busy,
            accent = OrangeLight,
            onClick = onPickFile,
        )

        ActionCard(
            title = s.dumpRootTitle,
            desc = s.dumpRootDesc,
            badge = s.rootBadge,
            icon = Icons.Rounded.Memory,
            enabled = !busy,
            accent = Color(0xFF4FC3F7),
            onClick = onDumpRoot,
        )

        if (busy) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                CircularProgressIndicator(color = OrangePrimary, modifier = Modifier.size(22.dp), strokeWidth = 2.5.dp)
            }
        }

        sourceInfo?.let { info ->
            InfoBox(accent = GreenOk) {
                Text("✓ ${s.sourceReady}", color = GreenOk, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                Spacer(Modifier.height(4.dp))
                Text(
                    "Platform: ${"%.2f".format(info.platformBytes / 1_048_576f)} MiB (${info.platformCodec}) • bootconfig: ${info.bootconfigBytes} B",
                    color = TextMuted,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                )
                backupNote?.let {
                    Spacer(Modifier.height(4.dp))
                    Text(it, color = OrangeLight, fontSize = 12.sp)
                }
            }
            Button(
                onClick = onNext,
                modifier = Modifier.fillMaxWidth().height(52.dp),
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = OrangePrimary),
            ) {
                Text(s.continueBtn, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            }
        }
    }
}

@Composable
private fun Step2Download(
    s: AppStrings,
    busy: Boolean,
    releaseLoading: Boolean,
    releaseInfo: RepackEngine.ReleaseInfo?,
    dlProgress: RepackEngine.DownloadProgress?,
    ofoxFromCache: Boolean,
    onStartDownload: () -> Unit,
    onCancel: () -> Unit,
    onRetryFetch: () -> Unit,
    onPickLocal: () -> Unit,
    onBack: () -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(s.step2Title, fontSize = 19.sp, fontWeight = FontWeight.Bold, color = Color.White)
        Text(s.step2Desc, fontSize = 13.5.sp, color = TextMuted, lineHeight = 19.sp)

        InfoBox(accent = OrangePrimary) {
            if (releaseLoading) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(color = OrangePrimary, modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(10.dp))
                    Text(s.checkingRelease, color = TextMuted, fontSize = 13.sp)
                }
            } else if (releaseInfo != null) {
                Text("${s.latestReleaseLabel}: ${releaseInfo.tagName}", fontWeight = FontWeight.Bold, color = Color.White, fontSize = 14.sp)
                Spacer(Modifier.height(4.dp))
                Text(
                    "${RepackEngine.OFOX_ASSET_NAME} • ${"%.1f".format(releaseInfo.assetSize / 1_048_576f)} MiB",
                    color = TextMuted,
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                )
                if (ofoxFromCache) {
                    Spacer(Modifier.height(4.dp))
                    Text("✓ ${s.cachedReady}", color = GreenOk, fontSize = 12.sp)
                }
            } else {
                TextButton(onClick = onRetryFetch) {
                    Icon(Icons.Rounded.Refresh, null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(s.retryBtn)
                }
            }
        }

        dlProgress?.let { p ->
            Column(modifier = Modifier.fillMaxWidth()) {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(s.downloading, fontSize = 13.sp, color = Color.White, fontWeight = FontWeight.SemiBold)
                    Text("${p.percent}%", fontSize = 14.sp, color = OrangeLight, fontWeight = FontWeight.Bold)
                }
                Spacer(Modifier.height(8.dp))
                LinearProgressIndicator(
                    progress = { p.percent / 100f },
                    modifier = Modifier.fillMaxWidth().height(10.dp).clip(RoundedCornerShape(6.dp)),
                    color = OrangePrimary,
                    trackColor = CardBorder,
                    strokeCap = StrokeCap.Round,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    "${"%.1f".format(p.downloadedMb)} / ${"%.1f".format(p.totalMb)} MiB  •  ${"%.2f".format(p.speedMbps)} MB/s",
                    fontSize = 12.sp,
                    color = TextMuted,
                    fontFamily = FontFamily.Monospace,
                )
            }
        }

        if (busy) {
            OutlinedButton(
                onClick = onCancel,
                modifier = Modifier.fillMaxWidth().height(48.dp),
                shape = RoundedCornerShape(14.dp),
            ) {
                Text(s.cancelBtn, color = OrangeLight)
            }
        } else {
            Button(
                onClick = onStartDownload,
                enabled = releaseInfo != null,
                modifier = Modifier.fillMaxWidth().height(52.dp),
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = OrangePrimary),
            ) {
                Icon(Icons.Rounded.CloudDownload, null, modifier = Modifier.size(20.dp))
                Spacer(Modifier.width(8.dp))
                Text(s.downloadBtn, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            }
            OutlinedButton(
                onClick = onPickLocal,
                modifier = Modifier.fillMaxWidth().height(48.dp),
                shape = RoundedCornerShape(14.dp),
            ) {
                Icon(Icons.Rounded.FolderOpen, null, tint = OrangeLight, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(s.pickLocalOfox, color = Color.White, fontSize = 13.5.sp)
            }
        }

        TextButton(onClick = onBack, enabled = !busy) {
            Text(s.backBtn, color = TextMuted)
        }
    }
}

@Composable
private fun Step3Repack(
    s: AppStrings,
    busy: Boolean,
    phase: String,
    sourceInfo: RepackEngine.ImageInfo?,
    ofoxName: String,
    forceLz4: Boolean,
    onToggleForceLz4: (Boolean) -> Unit,
    useRomDtbCmdline: Boolean,
    onToggleUseRomDtb: (Boolean) -> Unit,
    onStart: () -> Unit,
    onBack: () -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(s.step3Title, fontSize = 19.sp, fontWeight = FontWeight.Bold, color = Color.White)
        Text(s.step3Desc, fontSize = 13.5.sp, color = TextMuted, lineHeight = 19.sp)

        InfoBox(accent = CardBorder) {
            Text(
                "• Source: ${"%.2f".format((sourceInfo?.platformBytes ?: 0L) / 1_048_576f)} MiB (${sourceInfo?.platformCodec ?: "?"})",
                color = Color.White,
                fontSize = 13.sp,
            )
            Spacer(Modifier.height(4.dp))
            Text("• Recovery: $ofoxName", color = TextMuted, fontSize = 12.sp, fontFamily = FontFamily.Monospace)
            Spacer(Modifier.height(4.dp))
            Text("• Output: Download/${RepackEngine.OUTPUT_DIR_NAME}/${RepackEngine.OUTPUT_FILE_NAME}", color = OrangeLight, fontSize = 12.sp)
        }

        InfoBox(accent = if (forceLz4) YellowWarn else CardBorder) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
                    Text(s.forceLz4Title, color = Color.White, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.height(2.dp))
                    Text(s.forceLz4Desc, color = TextMuted, fontSize = 11.5.sp, lineHeight = 15.sp)
                }
                Switch(
                    checked = forceLz4,
                    onCheckedChange = onToggleForceLz4,
                    enabled = !busy,
                )
            }
        }

        InfoBox(accent = if (useRomDtbCmdline) YellowWarn else CardBorder) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
                    Text(s.useRomDtbTitle, color = Color.White, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.height(2.dp))
                    Text(s.useRomDtbDesc, color = TextMuted, fontSize = 11.5.sp, lineHeight = 15.sp)
                }
                Switch(
                    checked = useRomDtbCmdline,
                    onCheckedChange = onToggleUseRomDtb,
                    enabled = !busy,
                )
            }
        }

        if (busy) {
            InfoBox(accent = OrangePrimary) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(color = OrangePrimary, modifier = Modifier.size(22.dp), strokeWidth = 2.5.dp)
                    Spacer(Modifier.width(12.dp))
                    Text(
                        if (phase == "verify") s.verifyingNow else s.repackingNow,
                        color = Color.White,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 14.sp,
                    )
                }
            }
        } else {
            Button(
                onClick = onStart,
                modifier = Modifier.fillMaxWidth().height(54.dp),
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = OrangePrimary),
            ) {
                Icon(Icons.Rounded.Shield, null, modifier = Modifier.size(20.dp))
                Spacer(Modifier.width(8.dp))
                Text(s.startRepackBtn, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            }
            TextButton(onClick = onBack) {
                Text(s.backBtn, color = TextMuted)
            }
        }
    }
}

@Composable
private fun Step4Done(
    s: AppStrings,
    result: RepackEngine.RepackResult?,
    onCopy: (String) -> Unit,
    onReset: () -> Unit,
) {
    val res = result ?: return
    var showNoPc by remember { mutableStateOf(false) }
    var showLog by remember { mutableStateOf(false) }

    val badgeColor = when (res.readiness) {
        "HIGH" -> GreenOk
        "MEDIUM" -> YellowWarn
        else -> RedErr
    }
    val fastbootCmd = "fastboot flash vendor_boot ${RepackEngine.OUTPUT_FILE_NAME}\nfastboot reboot recovery"
    val rollbackCmd = "fastboot flash vendor_boot ${RepackEngine.BACKUP_FILE_NAME}"

    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Icon(Icons.Rounded.CheckCircle, null, tint = GreenOk, modifier = Modifier.size(56.dp))
            Spacer(Modifier.height(8.dp))
            Text(s.step4Title, fontSize = 21.sp, fontWeight = FontWeight.Bold, color = Color.White)
            Spacer(Modifier.height(4.dp))
            Text(s.step4Desc, fontSize = 13.sp, color = TextMuted, textAlign = TextAlign.Center)
        }

        InfoBox(accent = badgeColor) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(s.readinessLabel, color = Color.White, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
                Surface(color = badgeColor.copy(alpha = 0.2f), shape = RoundedCornerShape(8.dp)) {
                    Text(
                        res.readiness,
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                        color = badgeColor,
                        fontWeight = FontWeight.Bold,
                        fontSize = 13.sp,
                    )
                }
            }
            Spacer(Modifier.height(6.dp))
            Text(res.readinessDetail, color = TextMuted, fontSize = 12.sp)
            Spacer(Modifier.height(8.dp))
            Text("${s.savedAt}: ${res.savedDisplayPath}", color = OrangeLight, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold)
            Text("${s.fileSizeLabel}: ${"%.2f".format(res.sizeBytes / 1_048_576f)} MiB  •  ${s.kernelZstdLabel}: ${res.kernelZstd}", color = TextMuted, fontSize = 12.sp)
            Text("${s.sha256Label}: ${res.sha256.take(24)}...", color = TextMuted, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
        }

        // Fastboot card (NO slot suffix!)
        InfoBox(accent = OrangePrimary) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Terminal, null, tint = OrangeLight, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(s.fastbootTitle, color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp)
            }
            Spacer(Modifier.height(8.dp))
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(10.dp))
                    .background(Color(0xFF0A0D12))
                    .padding(12.dp),
            ) {
                Text(fastbootCmd, color = OrangeLight, fontSize = 12.sp, fontFamily = FontFamily.Monospace)
            }
            Spacer(Modifier.height(8.dp))
            Button(
                onClick = { onCopy(fastbootCmd) },
                modifier = Modifier.fillMaxWidth().height(44.dp),
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = OrangePrimary),
            ) {
                Icon(Icons.Rounded.ContentCopy, null, modifier = Modifier.size(16.dp))
                Spacer(Modifier.width(6.dp))
                Text(s.copyCmd, fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
            }
        }

        if (res.hasBackup) {
            InfoBox(accent = CardBorder) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(s.rollbackTitle, color = Color.White, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                    TextButton(onClick = { onCopy(rollbackCmd) }) { Text(s.copyCmd, color = OrangeLight, fontSize = 12.sp) }
                }
                Text(rollbackCmd, color = TextMuted, fontSize = 11.5.sp, fontFamily = FontFamily.Monospace)
            }
        }

        // Expandable No-PC guide
        ExpandableCard(
            title = s.noPcTitle,
            expanded = showNoPc,
            onToggle = { showNoPc = !showNoPc },
        ) {
            Text(s.noPcBody, color = TextMuted, fontSize = 12.5.sp, lineHeight = 19.sp)
            Spacer(Modifier.height(6.dp))
            Text(s.hwProtectNote, color = YellowWarn, fontSize = 12.sp, lineHeight = 17.sp)
        }

        // Expandable technical log
        ExpandableCard(
            title = s.technicalLog,
            expanded = showLog,
            onToggle = { showLog = !showLog },
        ) {
            Text(res.log, color = TextMuted, fontSize = 10.5.sp, fontFamily = FontFamily.Monospace)
        }

        OutlinedButton(
            onClick = onReset,
            modifier = Modifier.fillMaxWidth().height(50.dp),
            shape = RoundedCornerShape(14.dp),
        ) {
            Icon(Icons.Rounded.Refresh, null, tint = OrangeLight, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(8.dp))
            Text(s.newRepackBtn, color = Color.White, fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
private fun ExpandableCard(
    title: String,
    expanded: Boolean,
    onToggle: () -> Unit,
    content: @Composable () -> Unit,
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .border(1.dp, CardBorder, RoundedCornerShape(14.dp))
            .clickable(onClick = onToggle),
        color = CardDark,
        shape = RoundedCornerShape(14.dp),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(title, color = Color.White, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                Icon(
                    if (expanded) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                    null,
                    tint = TextMuted,
                )
            }
            AnimatedVisibility(visible = expanded) {
                Column(modifier = Modifier.padding(top = 10.dp)) { content() }
            }
        }
    }
}

@Composable
private fun InfoBox(accent: Color, content: @Composable () -> Unit) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, accent.copy(alpha = 0.45f), RoundedCornerShape(16.dp)),
        color = CardDark,
        shape = RoundedCornerShape(16.dp),
    ) {
        Column(modifier = Modifier.padding(16.dp)) { content() }
    }
}

@Composable
private fun ErrorBanner(message: String) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, RedErr.copy(alpha = 0.55f), RoundedCornerShape(14.dp)),
        color = RedErr.copy(alpha = 0.14f),
        shape = RoundedCornerShape(14.dp),
    ) {
        Row(modifier = Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Warning, null, tint = RedErr, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(10.dp))
            Text(message, color = Color.White, fontSize = 12.5.sp, lineHeight = 18.sp)
        }
    }
}

private fun copyText(context: Context, text: String, toast: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
    cm.setPrimaryClip(ClipData.newPlainText("fastboot", text))
    Toast.makeText(context, toast, Toast.LENGTH_SHORT).show()
}
