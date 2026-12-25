param([Parameter(Position=0)][string]$Path)
$ErrorActionPreference = "Stop"
$script:unsafe = 0
$script:warn = 0
function Ok([string]$m) { Write-Host "[OK] $m" -ForegroundColor Green }
function Warn([string]$m) { $script:warn++; Write-Host "[WARN] $m" -ForegroundColor Yellow }
function Bad([string]$m) { $script:unsafe++; Write-Host "[UNSAFE] $m" -ForegroundColor Red }
function Info([string]$m) { Write-Host "[INFO] $m" }

function Test-Sidecar([string]$target, [long]$len) {
    $side = "$target.sha256"
    if (-not (Test-Path -LiteralPath $side)) {
        Warn "no adjacent .sha256 checksum; the download was not verified"
        return
    }
    if ($len -gt 268435456) {
        Warn "file is larger than 256 MiB; skipped the sidecar checksum to avoid a long block"
        return
    }
    $line = Get-Content -LiteralPath $side -TotalCount 1 -ErrorAction SilentlyContinue
    if (-not $line) { Bad "the adjacent .sha256 file is empty"; return }
    $expected = (($line.Trim() -split '\s+')[0]).ToLowerInvariant()
    if ($expected -notmatch '^[0-9a-f]{64}$') {
        Bad "the adjacent .sha256 file has no readable SHA-256 value"
        return
    }
    $actual = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -eq $expected) {
        Ok "SHA-256 matches $side"
    } else {
        Bad "SHA-256 mismatch: file=$actual sidecar=$expected"
    }
}

function Show-Verdict {
    if ($script:unsafe -gt 0) {
        Write-Host "UNSAFE: $($script:unsafe) blocking issue(s), $($script:warn) warning(s); do not flash until resolved" -ForegroundColor Red
        exit 2
    } elseif ($script:warn -gt 0) {
        Write-Host "WARNING: $($script:warn) warning(s), 0 blocking issues; review before flashing (not a 100% guarantee)" -ForegroundColor Yellow
        exit 1
    } else {
        Write-Host "SAFE: automated checks passed; not a 100% guarantee" -ForegroundColor Green
        exit 0
    }
}

if ([string]::IsNullOrWhiteSpace($Path)) {
    Write-Host "Usage: drag an OrangeFox-rodin image, a .zip, or a recovery log folder onto this file." -ForegroundColor Yellow
    exit 2
}
if (-not (Test-Path -LiteralPath $Path)) {
    Bad "path not found: $Path"
    Show-Verdict
}
$item = Get-Item -LiteralPath $Path
if ($item.PSIsContainer) {
    $candidates = @("rodin-safety.log", "rodin-safety.txt", "recovery.log") |
        ForEach-Object { Join-Path $item.FullName $_ } |
        Where-Object { Test-Path -LiteralPath $_ }
    if (-not $candidates -or $candidates.Count -eq 0) {
        Bad "no rodin-safety.log, rodin-safety.txt or recovery.log found in $($item.FullName)"
        Show-Verdict
    }
    $logPath = $candidates[0]
    $content = Get-Content -LiteralPath $logPath -Raw -ErrorAction SilentlyContinue
    Info "reading $logPath"
    if ($content -match 'RODIN-SAFETY:\s*([^\r\n]+)') {
        $v = $Matches[1].Trim()
        Write-Host $v
        if ($v.StartsWith("UNSAFE")) { exit 2 }
        elseif ($v.StartsWith("WARNING")) { exit 1 }
        else { exit 0 }
    } elseif ($content -match '(?m)^(UNSAFE|WARNING|SAFE):[^\r\n]*') {
        $v = $Matches[0].Trim()
        Write-Host $v
        if ($v.StartsWith("UNSAFE")) { exit 2 }
        elseif ($v.StartsWith("WARNING")) { exit 1 }
        else { exit 0 }
    } else {
        Warn "the log has no readable RODIN-SAFETY verdict"
        Show-Verdict
    }
}

$full = $item.FullName
$name = $item.Name
$size = $item.Length
$lower = $name.ToLowerInvariant()
Info "target=$full size=$size"
if ($lower -like '*rodin*') { Ok "filename contains rodin" } else { Warn "filename does not contain 'rodin'; verify it is for this device" }

if ($lower.EndsWith('.img')) {
    if ($name -like 'OrangeFox-rodin-*') {
        if ($size -eq 67108864) { Ok "OrangeFox image size is 67108864 bytes" } else { Bad "OrangeFox image size is $size, expected 67108864" }
        if ($name -match '^OrangeFox-rodin-(.+)-AVB-(ENABLED|DISABLED)\.img$') {
            $tag = $Matches[1]
            $avbMode = $Matches[2]
            if ($tag -in @('Universal', 'HyperOS', 'HyperOS3-Global', 'HyperOS3-CN', 'HyperOS4-Global', 'HyperOS4-CN', 'AOSP16', 'AOSP17', 'Halcyon')) {
                Ok "known profile tag: $tag"
            } else {
                Warn "unknown profile tag: $tag; verify the target ROM/OS"
            }
            $expectFooter = ($avbMode -eq 'ENABLED')
            $fs = [IO.File]::OpenRead($full)
            try {
                [void]$fs.Seek(-64, [IO.SeekOrigin]::End)
                $buf = New-Object byte[] 64
                [void]$fs.Read($buf, 0, 64)
            } finally {
                $fs.Close()
            }
            $magic = [Text.Encoding]::ASCII.GetString($buf, 0, 4)
            if ($expectFooter -and $magic -ne 'AVBf') {
                Bad "filename says AVB-ENABLED but the AVB footer magic is missing"
            } elseif (-not $expectFooter -and $magic -eq 'AVBf') {
                Bad "filename says AVB-DISABLED but an AVB footer is present"
            } else {
                Ok "AVB footer state matches the filename"
            }
        } else {
            Warn "filename does not match OrangeFox-rodin-<profile>-AVB-<ENABLED|DISABLED>.img"
        }
    } else {
        Warn "image filename is not an OrangeFox-rodin-*.img; it was not validated as a rodin build"
    }
    Test-Sidecar $full $size
} elseif ($lower.EndsWith('.zip')) {
    try {
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
        $zip = [IO.Compression.ZipFile]::OpenRead($full)
        try {
            $names = @($zip.Entries | ForEach-Object { $_.FullName })
            Ok "zip archive is readable"
            if ($names -contains 'payload_properties.txt') {
                Warn "A/B OTA payload zip: it must match the exact installed build and slot"
            } elseif ($names -contains 'META-INF/com/google/android/update-binary') {
                Ok "zip contains an update-binary installer"
                if ($name -like 'OrangeFox-rodin-*-KernelFlasher.zip') {
                    $missing = @('anykernel.sh', 'tools/ak3-core.sh', 'tools/rodin_vbpatch', 'universal.img') |
                        Where-Object { $names -notcontains $_ }
                    if ($missing.Count -gt 0) {
                        Bad "KernelFlasher zip is missing: $($missing -join ', ')"
                    } else {
                        Ok "KernelFlasher zip contains anykernel.sh, ak3-core.sh, rodin_vbpatch and universal.img"
                    }
                    $uni = $zip.GetEntry('universal.img')
                    if ($null -ne $uni) {
                        if ($uni.Length -eq 67108864) {
                            Ok "bundled universal.img size is 67108864 bytes"
                        } else {
                            Bad "bundled universal.img size is $($uni.Length), expected 67108864"
                        }
                    }
                }
            } else {
                Warn "zip type is unknown (no update-binary or payload_properties.txt)"
            }
        } finally {
            $zip.Dispose()
        }
    } catch {
        Bad "zip archive is corrupt or unreadable: $($_.Exception.Message)"
    }
    Test-Sidecar $full $size
} else {
    Warn "unsupported extension; only generic checks were applied"
}

Write-Host "This tool checks files and logs; it cannot prove ROM/kernel/firmware compatibility. Match the OS, region and slot; keep a working backup."
Show-Verdict
