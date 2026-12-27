#!/system/bin/sh
#
# rodin-repack.sh — Universal vendor_boot Recovery Repacker for Xiaomi rodin
# Works in Termux, MT Manager, and standard Android /system/bin/sh.
#
# Preserves your ROM/kernel platform modules, DTB (usb-offload patched),
# bootconfig, and cmdline, replacing only the type-2 recovery ramdisk.
# Includes pre-flight inspection, kernel zstd initramfs detection, smart
# LZ4/zstd recovery adaptation, HyperOS platform CPIO auto-sanitization,
# and post-repack verification.
# Saves a ready-to-flash 64 MiB .img in /sdcard/Download/ for Fastboot
# (because the MT6899 bootloader write-protects vendor_boot while Android runs).
#
# Usage:
#   sh rodin-repack.sh                              # interactive menu
#   sh rodin-repack.sh --current                    # root: dump active vendor_boot
#   sh rodin-repack.sh --input /path/to/vb.img      # no root: repack from file
#   Options: --recovery <file>  --recovery-blob <file>  --vbpatch <file>
#            --out <file>  --slot _a|_b  --no-sanitize  --no-recompress
#

set -u

EXPECTED_SIZE=67108864
WARN_RAMDISK_BYTES=54525952   # 52 MiB protective LK warning threshold
OVERSIZED_LZ4_BYTES=36700160  # 35 MiB threshold for oversized LZ4 recovery
HYPEROS_PLAT_BYTES=23068672   # 22 MiB heuristic for stock HyperOS platform
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" 2>/dev/null && pwd || pwd)
OUT_DIR="/sdcard/Download"
[ -d "$OUT_DIR" ] && [ -w "$OUT_DIR" ] || OUT_DIR="$SCRIPT_DIR"

# Colors (only when stdout is a terminal)
if [ -t 1 ]; then
  C_CYAN='\033[1;36m'
  C_GREEN='\033[1;32m'
  C_YELLOW='\033[1;33m'
  C_RED='\033[1;31m'
  C_BOLD='\033[1m'
  C_RESET='\033[0m'
else
  C_CYAN='' C_GREEN='' C_YELLOW='' C_RED='' C_BOLD='' C_RESET=''
fi

say()  { printf '%b\n' "$*"; }
info() { printf '%b[INFO]%b %s\n' "$C_CYAN" "$C_RESET" "$*"; }
ok()   { printf '%b[ OK ]%b %s\n' "$C_GREEN" "$C_RESET" "$*"; }
warn() { printf '%b[WARN]%b %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
die()  { printf '%b[FAIL]%b %s\n' "$C_RED" "$C_RESET" "$*" >&2; cleanup; exit 1; }

WORK=""
cleanup() {
  if [ -n "$WORK" ] && [ -d "$WORK" ]; then
    rm -rf "$WORK" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

need_root_cmd() {
  if [ "$(id -u 2>/dev/null || echo 1)" -eq 0 ]; then
    sh -c "$1"
  elif command -v su >/dev/null 2>&1; then
    su -c "$1"
  else
    return 127
  fi
}

pick_workdir() {
  for cand in /data/local/tmp "${TMPDIR:-}" "${HOME:-}/.cache" "$OUT_DIR"; do
    [ -n "$cand" ] || continue
    if [ -d "$cand" ] && [ -w "$cand" ]; then
      WORK="${cand}/rodin-repack-$$"
      if mkdir -p "$WORK" 2>/dev/null; then
        return 0
      fi
    fi
  done
  die "Could not create a writable temp directory."
}

file_size() {
  wc -c < "$1" 2>/dev/null | tr -d ' \t\r\n'
}

format_mib() {
  awk -v b="${1:-0}" 'BEGIN { printf "%.2f MiB", b / 1048576 }' 2>/dev/null || echo "${1:-0} B"
}

file_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v busybox >/dev/null 2>&1; then
    busybox sha256sum "$1" | awk '{print $1}'
  else
    echo "unavailable"
  fi
}

detect_slot() {
  s=$(getprop ro.boot.slot_suffix 2>/dev/null | tr -d '\r\n ')
  case "$s" in
    _a|_b) echo "$s" ;;
    *) echo "_a" ;;
  esac
}

detect_blob_codec() {
  f="$1"
  if command -v od >/dev/null 2>&1; then
    h=$(od -An -tx1 -N6 "$f" 2>/dev/null | tr -d ' \t\r\n')
    case "$h" in
      28b52ffd*) echo "zstd"; return ;;
      02214c18*) echo "lz4_legacy"; return ;;
      04224d18*) echo "lz4_frame"; return ;;
      1f8b*)     echo "gzip"; return ;;
      303730373031|303730373032) echo "cpio"; return ;;
    esac
  fi
  case "$f" in
    *.zst) echo "zstd" ;;
    *.lz4) echo "lz4_legacy" ;;
    *)     echo "unknown" ;;
  esac
}

detect_kernel_zstd() {
  cfg=""
  if [ -r /proc/config.gz ]; then
    if command -v gzip >/dev/null 2>&1; then
      cfg=$(gzip -dc /proc/config.gz 2>/dev/null || true)
    elif command -v zcat >/dev/null 2>&1; then
      cfg=$(zcat /proc/config.gz 2>/dev/null || true)
    fi
  elif [ -e /proc/config.gz ]; then
    if command -v gzip >/dev/null 2>&1; then
      cfg=$(need_root_cmd "cat /proc/config.gz" 2>/dev/null | gzip -dc 2>/dev/null || true)
    elif command -v zcat >/dev/null 2>&1; then
      cfg=$(need_root_cmd "cat /proc/config.gz" 2>/dev/null | zcat 2>/dev/null || true)
    fi
  fi
  if [ -z "$cfg" ]; then
    echo "unknown"
    return
  fi
  if printf '%s\n' "$cfg" | grep -q '^CONFIG_RD_ZSTD=y'; then
    echo "yes"
  else
    echo "no"
  fi
}

kv_get() {
  # kv_get "key" < line
  k="$1"
  awk -v k="$k" '{
    for (i = 1; i <= NF; i++) {
      if (index($i, k "=") == 1) {
        print substr($i, length(k) + 2)
        exit
      }
    }
  }'
}

find_vbpatch() {
  for cand in \
    "$SCRIPT_DIR/rodin_vbpatch" \
    "$SCRIPT_DIR/tools/rodin_vbpatch" \
    "/sdcard/Download/rodin_vbpatch" \
    "/storage/emulated/0/Download/rodin_vbpatch"; do
    if [ -f "$cand" ]; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

find_recovery_img() {
  for dir in "$SCRIPT_DIR" "/sdcard/Download" "/storage/emulated/0/Download"; do
    [ -d "$dir" ] || continue
    for pat in \
      "$dir/OrangeFox-rodin-Universal-AVB-DISABLED.img" \
      "$dir/PBRP-rodin-Universal-AVB-DISABLED.img" \
      "$dir/OrangeFox-rodin-Universal-AVB-ENABLED.img" \
      "$dir/PBRP-rodin-Universal-AVB-ENABLED.img" \
      "$dir/universal.img"; do
      if [ -f "$pat" ]; then
        echo "$pat"
        return 0
      fi
    done
  done
  return 1
}

decompress_to() {
  codec="$1"
  src="$2"
  dst="$3"
  case "$codec" in
    zstd)
      command -v zstd >/dev/null 2>&1 || return 1
      zstd -d -c "$src" > "$dst" 2>/dev/null
      ;;
    lz4_legacy|lz4_frame)
      command -v lz4 >/dev/null 2>&1 || return 1
      lz4 -d -c "$src" > "$dst" 2>/dev/null
      ;;
    gzip)
      command -v gzip >/dev/null 2>&1 || return 1
      gzip -dc "$src" > "$dst" 2>/dev/null
      ;;
    cpio)
      cp -f "$src" "$dst"
      ;;
    *)
      return 1
      ;;
  esac
}

sanitize_platform_if_needed() {
  in_cpio="$1"
  out_cpio="$2"
  python3 - "$in_cpio" "$out_cpio" <<'PY'
import stat
import sys
from pathlib import Path

CPIO_MAGICS = (b"070701", b"070702")
BOOT_MANIFEST_SRC = "system/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
BOOT_MANIFEST_DST = "vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
CONFLICT_MARKERS = {
    "system/etc/init/hw/init.rc",
    "miui.factoryreset.rc",
    "system/bin/recovery",
    BOOT_MANIFEST_SRC,
}
DROP_EXACT = {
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
}

def align4(n):
    return (n + 3) & ~3

def make_dir_entry(path, ino, magic=b"070701"):
    name_bytes = path.encode("utf-8") + b"\x00"
    mode = stat.S_IFDIR | 0o755
    hdr = magic + (
        f"{ino:08x}{mode:08x}{0:08x}{0:08x}{2:08x}{0:08x}"
        f"{0:08x}{0:08x}{0:08x}{0:08x}{0:08x}{len(name_bytes):08x}{0:08x}"
    ).encode("ascii")
    out = bytearray(hdr)
    out.extend(name_bytes)
    out.extend(b"\x00" * (align4(len(out)) - len(out)))
    return bytes(out)

def rewrite_entry_name(header, new_name, payload):
    name_bytes = new_name.encode("utf-8") + b"\x00"
    magic = header[:6]
    check = (sum(payload) & 0xFFFFFFFF) if magic == b"070702" else 0
    new_header = (
        header[:54]
        + f"{len(payload):08x}".encode("ascii")
        + header[62:94]
        + f"{len(name_bytes):08x}".encode("ascii")
        + f"{check:08x}".encode("ascii")
    )
    out = bytearray(new_header)
    out.extend(name_bytes)
    out.extend(b"\x00" * (align4(len(out)) - len(out)))
    out.extend(payload)
    out.extend(b"\x00" * (align4(len(payload)) - len(payload)))
    return bytes(out)

data = Path(sys.argv[1]).read_bytes()
pos = 0
total = len(data)
entries = []
first_magic = b"070701"
max_ino = 0
trailer_blob = b""
found_conflict = False
boot_manifest = None
ko_before = 0

while pos + 110 <= total:
    magic = data[pos:pos + 6]
    if magic not in CPIO_MAGICS:
        print("CLEAN_OR_INVALID=invalid_magic")
        sys.exit(2)
    if pos == 0:
        first_magic = magic
    header = data[pos:pos + 110]
    ino = int(header[6:14], 16)
    if ino > max_ino:
        max_ino = ino
    filesize = int(header[54:62], 16)
    namesize = int(header[94:102], 16)
    name_start = pos + 110
    name_end = name_start + namesize
    name = data[name_start:name_end].rstrip(b"\x00").decode("utf-8", errors="surrogateescape")
    data_start = align4(name_end)
    data_end = data_start + filesize
    next_pos = align4(data_end)
    if data_end > total:
        print("CLEAN_OR_INVALID=truncated")
        sys.exit(2)
    if name == "TRAILER!!!":
        trailer_blob = data[pos:next_pos]
        break
    norm = name[2:] if name.startswith("./") else name
    if norm in CONFLICT_MARKERS:
        found_conflict = True
    if norm.startswith("lib/modules/") and norm.endswith(".ko"):
        ko_before += 1
    entries.append((norm, header, data[data_start:data_end], data[pos:next_pos]))
    pos = next_pos

if not trailer_blob:
    print("CLEAN_OR_INVALID=no_trailer")
    sys.exit(2)
if not found_conflict:
    print("STATUS=clean")
    sys.exit(10)

out = bytearray()
kept = set()
dropped = 0
relocated = 0
ko_after = 0

for norm, header, payload, raw_entry in entries:
    if norm == BOOT_MANIFEST_SRC:
        boot_manifest = (header, payload)
        relocated += 1
    elif norm in DROP_EXACT or norm == "res" or norm.startswith("res/"):
        dropped += 1
    else:
        out.extend(raw_entry)
        kept.add(norm)
        if norm.startswith("lib/modules/") and norm.endswith(".ko"):
            ko_after += 1

if boot_manifest is not None:
    for parent in ("vendor", "vendor/etc", "vendor/etc/vintf", "vendor/etc/vintf/manifest"):
        if parent not in kept:
            max_ino += 1
            out.extend(make_dir_entry(parent, max_ino, magic=first_magic))
            kept.add(parent)
    hdr, payload = boot_manifest
    out.extend(rewrite_entry_name(hdr, BOOT_MANIFEST_DST, payload))
    kept.add(BOOT_MANIFEST_DST)

out.extend(trailer_blob)
rem = len(out) % 512
if rem:
    out.extend(b"\x00" * (512 - rem))

if ko_after != ko_before:
    print(f"STATUS=error_ko_mismatch before={ko_before} after={ko_after}")
    sys.exit(3)
for req in ("first_stage_ramdisk/fstab.mt6899", "system/bin/init", "system/bin/linker64"):
    if req not in kept and req != "first_stage_ramdisk/fstab.mt6899":
        pass
Path(sys.argv[2]).write_bytes(bytes(out))
print(f"STATUS=sanitized dropped={dropped} relocated={relocated} modules={ko_after} saved={len(data)-len(out)}")
PY
}

banner() {
  say "${C_CYAN}================================================${C_RESET}"
  say "${C_BOLD}  Rodin Universal vendor_boot Repacker (MT6899) ${C_RESET}"
  say "${C_CYAN}================================================${C_RESET}"
}

MODE=""
INPUT_IMG=""
RECOVERY_IMG=""
RECOVERY_BLOB_MODE=0
VBPATCH_SRC=""
OUT_IMG=""
SLOT=""
DO_SANITIZE=1
DO_RECOMPRESS=1

while [ $# -gt 0 ]; do
  case "$1" in
    --current)       MODE="current"; shift ;;
    --input)         MODE="file"; INPUT_IMG="${2:-}"; shift 2 ;;
    --recovery)      RECOVERY_IMG="${2:-}"; RECOVERY_BLOB_MODE=0; shift 2 ;;
    --recovery-blob) RECOVERY_IMG="${2:-}"; RECOVERY_BLOB_MODE=1; shift 2 ;;
    --vbpatch)       VBPATCH_SRC="${2:-}"; shift 2 ;;
    --out)           OUT_IMG="${2:-}"; shift 2 ;;
    --slot)          SLOT="${2:-}"; shift 2 ;;
    --no-sanitize)   DO_SANITIZE=0; shift ;;
    --no-recompress) DO_RECOMPRESS=0; shift ;;
    -h|--help)
      sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) die "Unknown option: $1 (use --help)" ;;
  esac
done

banner

[ -n "$SLOT" ] || SLOT=$(detect_slot)
case "$SLOT" in
  _a|_b) ;;
  *) die "Invalid slot '$SLOT' (expected _a or _b)." ;;
esac

# Locate rodin_vbpatch
if [ -z "$VBPATCH_SRC" ]; then
  if ! VBPATCH_SRC=$(find_vbpatch); then
    die "rodin_vbpatch not found next to script or in /sdcard/Download/."
  fi
fi
[ -f "$VBPATCH_SRC" ] || die "Missing rodin_vbpatch: $VBPATCH_SRC"

# Locate universal recovery image (unless --recovery-blob passed)
if [ -z "$RECOVERY_IMG" ]; then
  if ! RECOVERY_IMG=$(find_recovery_img); then
    die "Universal recovery image not found (put *-Universal-AVB-DISABLED.img in the same folder or /sdcard/Download/)."
  fi
fi
[ -f "$RECOVERY_IMG" ] || die "Missing recovery file: $RECOVERY_IMG"

# Determine brand prefix for output filename
case "$(basename "$RECOVERY_IMG")" in
  PBRP-*|pbrp-*) PREFIX="PBRP" ;;
  *)             PREFIX="OrangeFox" ;;
esac
[ -n "$OUT_IMG" ] || OUT_IMG="${OUT_DIR}/${PREFIX}-rodin-repacked${SLOT}.img"

info "Slot:     $SLOT"
info "Tool:     $VBPATCH_SRC"
if [ "$RECOVERY_BLOB_MODE" -eq 1 ]; then
  info "Recovery: $RECOVERY_IMG (raw blob)"
else
  info "Recovery: $RECOVERY_IMG"
fi
info "Output:   $OUT_IMG"
say ""

# Interactive menu when no mode flag given
if [ -z "$MODE" ]; then
  say "${C_BOLD}Choose source vendor_boot:${C_RESET}"
  say "  1) Dump current device vendor_boot${SLOT} (requires root)"
  say "  2) Use a vendor_boot.img file path (no root needed)"
  say "  0) Exit"
  printf "Select [1/2/0]: "
  read -r choice
  case "$choice" in
    1) MODE="current" ;;
    2)
      MODE="file"
      printf "Enter full path to vendor_boot.img: "
      read -r INPUT_IMG
      ;;
    0) exit 0 ;;
    *) die "Invalid choice." ;;
  esac
  say ""
fi

pick_workdir

# Copy rodin_vbpatch to executable tmp dir (avoids /sdcard noexec)
VBPATCH_BIN="$WORK/rodin_vbpatch"
cp -f "$VBPATCH_SRC" "$VBPATCH_BIN" || die "Failed to copy rodin_vbpatch to $WORK."
chmod 755 "$VBPATCH_BIN" || die "Failed to chmod rodin_vbpatch."
if ! "$VBPATCH_BIN" >/dev/null 2>&1; then
  rc=$?
  if [ "$rc" -eq 126 ] || [ "$rc" -eq 127 ]; then
    die "Cannot execute $VBPATCH_BIN (filesystem may be mounted noexec)."
  fi
fi

# Detect whether rodin_vbpatch supports --inspect / --extract / --platform-blob
HAS_INSPECT=0
usage_txt=$("$VBPATCH_BIN" 2>&1 || true)
case "$usage_txt" in
  *--inspect*) HAS_INSPECT=1 ;;
esac

CUR_IMG="$WORK/cur.img"
NEW_IMG="$WORK/new.img"
BACKUP_PATH=""
TS=$(date +%Y%m%d-%H%M%S 2>/dev/null || echo "backup")

if [ "$MODE" = "current" ]; then
  BLOCK="/dev/block/by-name/vendor_boot${SLOT}"
  info "Dumping $BLOCK (root required)..."
  need_root_cmd "dd if='$BLOCK' of='$CUR_IMG' bs=4096" || die "Root dump failed on $BLOCK."
  BACKUP_PATH="${OUT_DIR}/vendor_boot_backup${SLOT}_${TS}.img"
  if cp -f "$CUR_IMG" "$BACKUP_PATH" 2>/dev/null; then
    ok "Backup saved: $BACKUP_PATH"
  else
    warn "Could not save backup to $BACKUP_PATH (continuing)."
    BACKUP_PATH=""
  fi
else
  [ -n "$INPUT_IMG" ] || die "No input vendor_boot.img path provided."
  [ -f "$INPUT_IMG" ] || die "Input file not found: $INPUT_IMG"
  cp -f "$INPUT_IMG" "$CUR_IMG" || die "Failed to copy input image."
fi

cur_sz=$(file_size "$CUR_IMG")
[ -n "$cur_sz" ] && [ "$cur_sz" -ge 4096 ] || die "Invalid input vendor_boot size: ${cur_sz:-0} bytes."

# Kernel zstd initramfs capability check
KZSTD=$(detect_kernel_zstd)
info "Kernel zstd initramfs: $KZSTD"

# Pre-flight inspection
SRC_PLAT_SZ=0
SRC_PLAT_CODEC="unknown"
REC_SRC_SZ=0
REC_SRC_CODEC="unknown"
SRC_BC=0
SRC_AVB=0

if [ "$HAS_INSPECT" -eq 1 ]; then
  CUR_INSP=$("$VBPATCH_BIN" --inspect "$CUR_IMG" 2>&1) || {
    die "Source vendor_boot failed inspection: $CUR_INSP"
  }
  cur_hdr=$(printf '%s\n' "$CUR_INSP" | head -n 1)
  SRC_BC=$(printf '%s\n' "$cur_hdr" | kv_get bootconfig_bytes)
  SRC_AVB=$(printf '%s\n' "$cur_hdr" | kv_get avb_footer)
  cur_p_line=$(printf '%s\n' "$CUR_INSP" | grep 'type=1 ' | head -n 1 || true)
  if [ -n "$cur_p_line" ]; then
    SRC_PLAT_SZ=$(printf '%s\n' "$cur_p_line" | kv_get size)
    SRC_PLAT_CODEC=$(printf '%s\n' "$cur_p_line" | kv_get codec)
  fi
  info "Source platform: $(format_mib "${SRC_PLAT_SZ:-0}") (${SRC_PLAT_CODEC}), bootconfig=${SRC_BC:-0} B, avb_footer=${SRC_AVB:-0}"

  if [ "$RECOVERY_BLOB_MODE" -eq 1 ]; then
    REC_SRC_SZ=$(file_size "$RECOVERY_IMG")
    REC_SRC_CODEC=$(detect_blob_codec "$RECOVERY_IMG")
  else
    REC_INSP=$("$VBPATCH_BIN" --inspect "$RECOVERY_IMG" 2>&1) || {
      die "Recovery image failed inspection: $REC_INSP"
    }
    rec_line=$(printf '%s\n' "$REC_INSP" | grep 'type=2 ' | head -n 1 || true)
    [ -n "$rec_line" ] || die "Recovery image has no type=2 recovery ramdisk."
    REC_SRC_SZ=$(printf '%s\n' "$rec_line" | kv_get size)
    REC_SRC_CODEC=$(printf '%s\n' "$rec_line" | kv_get codec)
  fi
  info "Source recovery: $(format_mib "${REC_SRC_SZ:-0}") (${REC_SRC_CODEC})"
fi

# Smart recovery codec adaptation
REC_ARG="$RECOVERY_IMG"
RAW_REC_FLAG=""
[ "$RECOVERY_BLOB_MODE" -eq 1 ] && RAW_REC_FLAG="--recovery-blob"

if [ "$HAS_INSPECT" -eq 1 ] && [ "$DO_RECOMPRESS" -eq 1 ]; then
  if [ "$KZSTD" = "no" ] && [ "$REC_SRC_CODEC" = "zstd" ]; then
    if command -v zstd >/dev/null 2>&1 && command -v lz4 >/dev/null 2>&1; then
      rec_in="$RECOVERY_IMG"
      if [ "$RECOVERY_BLOB_MODE" -eq 0 ]; then
        rec_in="$WORK/rec_raw.zst"
        "$VBPATCH_BIN" --extract 2 "$RECOVERY_IMG" "$rec_in" >/dev/null 2>&1 || rec_in=""
      fi
      if [ -n "$rec_in" ] && [ -s "$rec_in" ]; then
        rec_lz4="$WORK/rec_converted.lz4"
        info "Converting recovery ramdisk zstd -> lz4_legacy (kernel lacks CONFIG_RD_ZSTD=y)..."
        if zstd -d -c "$rec_in" 2>/dev/null | lz4 -l -12 -f - "$rec_lz4" >/dev/null 2>&1 && [ -s "$rec_lz4" ]; then
          REC_ARG="$rec_lz4"
          RAW_REC_FLAG="--recovery-blob"
          REC_SRC_SZ=$(file_size "$rec_lz4")
          REC_SRC_CODEC="lz4_legacy"
          ok "Converted recovery ramdisk zstd -> lz4_legacy ($(format_mib "$REC_SRC_SZ"))"
        else
          warn "Conversion zstd -> lz4_legacy failed; continuing with original recovery blob."
        fi
      fi
    else
      warn "Running kernel lacks CONFIG_RD_ZSTD=y, and recovery is zstd-compressed!"
      warn "This may bootloop recovery. Install 'pkg install zstd lz4' in Termux or use an lz4 recovery image."
    fi
  elif [ "$REC_SRC_CODEC" = "lz4_legacy" ] && [ "${REC_SRC_SZ:-0}" -gt "$OVERSIZED_LZ4_BYTES" ] && [ "$KZSTD" != "no" ]; then
    if command -v lz4 >/dev/null 2>&1 && command -v zstd >/dev/null 2>&1; then
      rec_in="$RECOVERY_IMG"
      if [ "$RECOVERY_BLOB_MODE" -eq 0 ]; then
        rec_in="$WORK/rec_raw.lz4"
        "$VBPATCH_BIN" --extract 2 "$RECOVERY_IMG" "$rec_in" >/dev/null 2>&1 || rec_in=""
      fi
      if [ -n "$rec_in" ] && [ -s "$rec_in" ]; then
        rec_zst="$WORK/rec_recomp.zst"
        old_sz="$REC_SRC_SZ"
        info "Recompressing oversized LZ4 recovery ($(format_mib "$old_sz")) -> zstd -19..."
        if lz4 -d -c "$rec_in" 2>/dev/null | zstd -19 -T1 -q -f - -o "$rec_zst" 2>/dev/null && [ -s "$rec_zst" ]; then
          new_sz=$(file_size "$rec_zst")
          if [ "$new_sz" -lt "$old_sz" ]; then
            saved=$((old_sz - new_sz))
            REC_ARG="$rec_zst"
            RAW_REC_FLAG="--recovery-blob"
            REC_SRC_SZ="$new_sz"
            REC_SRC_CODEC="zstd"
            ok "Recompressed recovery -> zstd -19 ($(format_mib "$new_sz"), saved $(format_mib "$saved"))"
          fi
        else
          warn "Recompression lz4 -> zstd failed; continuing with original recovery blob."
        fi
      fi
    else
      warn "Recovery uses an oversized LZ4 fragment ($(format_mib "$REC_SRC_SZ") > 35 MiB)."
      warn "Combined ramdisk may approach the MT6899 LK limit. Prefer the newer zstd -19 build (~26.5 MiB) or run 'pkg install zstd lz4' in Termux."
    fi
  fi
fi

# Smart HyperOS platform CPIO auto-sanitization
PLAT_BLOB_ARG=""
if [ "$HAS_INSPECT" -eq 1 ] && [ "$DO_SANITIZE" -eq 1 ] && [ "${SRC_PLAT_SZ:-0}" -gt 0 ]; then
  have_decomp=0
  case "$SRC_PLAT_CODEC" in
    zstd) command -v zstd >/dev/null 2>&1 && have_decomp=1 ;;
    lz4_legacy|lz4_frame) command -v lz4 >/dev/null 2>&1 && have_decomp=1 ;;
    gzip) command -v gzip >/dev/null 2>&1 && have_decomp=1 ;;
    cpio) have_decomp=1 ;;
  esac

  if command -v python3 >/dev/null 2>&1 && [ "$have_decomp" -eq 1 ]; then
    plat_raw="$WORK/plat_src.blob"
    plat_cpio="$WORK/plat_src.cpio"
    plat_san="$WORK/plat_san.cpio"
    if "$VBPATCH_BIN" --extract 1 "$CUR_IMG" "$plat_raw" >/dev/null 2>&1 && \
       decompress_to "$SRC_PLAT_CODEC" "$plat_raw" "$plat_cpio"; then
      san_out=$(sanitize_platform_if_needed "$plat_cpio" "$plat_san" 2>/dev/null)
      san_rc=$?
      if [ "$san_rc" -eq 0 ] && [ -s "$plat_san" ]; then
        san_blob=""
        if command -v zstd >/dev/null 2>&1 && [ "$KZSTD" != "no" ]; then
          san_blob="$WORK/plat_san.zst"
          zstd -19 -T1 -q -f "$plat_san" -o "$san_blob" 2>/dev/null || san_blob=""
        fi
        if [ -z "$san_blob" ] && command -v lz4 >/dev/null 2>&1; then
          san_blob="$WORK/plat_san.lz4"
          lz4 -l -12 -f "$plat_san" "$san_blob" >/dev/null 2>&1 || san_blob=""
        fi
        if [ -n "$san_blob" ] && [ -s "$san_blob" ]; then
          PLAT_BLOB_ARG="$san_blob"
          san_dropped=$(printf '%s\n' "$san_out" | kv_get dropped)
          san_reloc=$(printf '%s\n' "$san_out" | kv_get relocated)
          san_mods=$(printf '%s\n' "$san_out" | kv_get modules)
          ok "Auto-sanitized HyperOS platform (dropped=${san_dropped:-0}, relocated=${san_reloc:-0}, kept ${san_mods:-0} modules, $(format_mib "$(file_size "$san_blob")"))"
        fi
      fi
    fi
  elif [ "${SRC_PLAT_SZ:-0}" -gt "$HYPEROS_PLAT_BYTES" ]; then
    warn "Source platform is $(format_mib "$SRC_PLAT_SZ") (>22 MiB) — likely stock HyperOS with MIUI recovery files that can conflict with OrangeFox."
    warn "Use the published Universal .img directly on HyperOS, or install 'pkg install python zstd lz4' in Termux for auto-sanitization."
  fi
fi

info "Repacking vendor_boot with ${PREFIX} recovery..."
LOG_FILE="$WORK/vbpatch.log"
if [ -n "$RAW_REC_FLAG" ] && [ -n "$PLAT_BLOB_ARG" ]; then
  "$VBPATCH_BIN" "$CUR_IMG" "$REC_ARG" "$NEW_IMG" --recovery-blob --platform-blob "$PLAT_BLOB_ARG" >"$LOG_FILE" 2>&1
elif [ -n "$RAW_REC_FLAG" ]; then
  "$VBPATCH_BIN" "$CUR_IMG" "$REC_ARG" "$NEW_IMG" --recovery-blob >"$LOG_FILE" 2>&1
elif [ -n "$PLAT_BLOB_ARG" ]; then
  "$VBPATCH_BIN" "$CUR_IMG" "$REC_ARG" "$NEW_IMG" --platform-blob "$PLAT_BLOB_ARG" >"$LOG_FILE" 2>&1
else
  "$VBPATCH_BIN" "$CUR_IMG" "$REC_ARG" "$NEW_IMG" >"$LOG_FILE" 2>&1
fi
rc=$?
while IFS= read -r line; do
  [ -n "$line" ] && say "  $line"
done < "$LOG_FILE"

case "$rc" in
  0)
    RESULT_IMG="$NEW_IMG"
    ok "Custom repack succeeded (kept your ROM/kernel modules, DTB, bootconfig, cmdline)."
    ;;
  3)
    if [ "$RECOVERY_BLOB_MODE" -eq 0 ]; then
      RESULT_IMG="$RECOVERY_IMG"
      warn "Combined ramdisk exceeded 62 MB budget; falling back to Universal image."
    else
      die "Combined ramdisk exceeded 62 MB budget (no full Universal image available for fallback)."
    fi
    ;;
  *)
    die "rodin_vbpatch failed (exit $rc)."
    ;;
esac

out_sz=$(file_size "$RESULT_IMG")
[ "$out_sz" = "$EXPECTED_SIZE" ] || die "Unexpected output size: $out_sz bytes (expected $EXPECTED_SIZE)."

# Post-repack safety checks
patch_ok_line=$(grep '^ok' "$LOG_FILE" | head -n 1 || true)
rd_bytes=$(printf '%s\n' "$patch_ok_line" | kv_get ramdisk_bytes)
avb_dropped=$(printf '%s\n' "$patch_ok_line" | kv_get avb_footer_dropped)
if [ -n "$rd_bytes" ] && [ "$rd_bytes" -gt "$WARN_RAMDISK_BYTES" ] 2>/dev/null; then
  warn "Combined ramdisk is $(format_mib "$rd_bytes") (>52 MiB) — tight for MT6899 LK bootloader."
  warn "If recovery bootloops, use a zstd -19 recovery image or install 'pkg install zstd lz4' in Termux."
fi

cp -f "$RESULT_IMG" "$OUT_IMG" || die "Failed to write output image to $OUT_IMG."

if [ "$HAS_INSPECT" -eq 1 ]; then
  if ! OUT_INSP=$("$VBPATCH_BIN" --inspect "$OUT_IMG" 2>&1); then
    die "Post-write verification failed on $OUT_IMG: $OUT_INSP"
  fi
fi

out_sha=$(file_sha256 "$OUT_IMG")

say ""
say "${C_GREEN}================================================${C_RESET}"
ok "Ready-to-flash image saved:"
say "   ${C_BOLD}${OUT_IMG}${C_RESET}"
say "   Size:    ${out_sz} bytes"
say "   SHA-256: ${out_sha}"
say "${C_GREEN}================================================${C_RESET}"
say ""

vbmeta_state=$(getprop ro.boot.vbmeta.device_state 2>/dev/null | tr -d '\r\n ')
vboot_state=$(getprop ro.boot.verifiedbootstate 2>/dev/null | tr -d '\r\n ')
if [ "${avb_dropped:-0}" = "1" ]; then
  warn "AVB footer was dropped (vbmeta_device_state=${vbmeta_state:-unknown}, verifiedbootstate=${vboot_state:-unknown})."
  warn "Ensure vbmeta verification is disabled before flashing."
fi

say "${C_YELLOW}Note:${C_RESET} rodin's bootloader write-protects vendor_boot while Android is booted"
say "      (UFS Sense Key 0x7 / ASC 0x27), so flash it via Fastboot"
say "      (PC, or a second phone with Bugjaeger + OTG):"
say ""
say "  fastboot flash vendor_boot${SLOT} $(basename "$OUT_IMG")"
say "  fastboot reboot recovery"
if [ -n "$BACKUP_PATH" ]; then
  say ""
  say "  Rollback if needed:"
  say "  fastboot flash vendor_boot${SLOT} $(basename "$BACKUP_PATH")"
fi
say ""
