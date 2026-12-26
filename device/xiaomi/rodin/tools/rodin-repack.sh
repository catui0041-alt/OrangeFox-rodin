#!/system/bin/sh
#
# rodin-repack.sh — Universal vendor_boot Recovery Repacker for Xiaomi rodin
# Works in Termux, MT Manager, and standard Android /system/bin/sh.
#
# Preserves your ROM/kernel platform modules, DTB (usb-offload patched),
# bootconfig, and cmdline, replacing only the type-2 recovery ramdisk.
# Saves a ready-to-flash 64 MiB .img in /sdcard/Download/ for Fastboot
# (because the MT6899 bootloader write-protects vendor_boot while Android runs).
#
# Usage:
#   sh rodin-repack.sh                              # interactive menu
#   sh rodin-repack.sh --current                    # root: dump active vendor_boot
#   sh rodin-repack.sh --input /path/to/vb.img      # no root: repack from file
#   Options: --recovery <file>  --vbpatch <file>  --out <file>  --slot _a|_b
#

set -u

EXPECTED_SIZE=67108864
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
  for cand in /data/local/tmp "${TMPDIR:-}" "$HOME/.cache" "$OUT_DIR"; do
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

banner() {
  say "${C_CYAN}================================================${C_RESET}"
  say "${C_BOLD}  Rodin Universal vendor_boot Repacker (MT6899) ${C_RESET}"
  say "${C_CYAN}================================================${C_RESET}"
}

MODE=""
INPUT_IMG=""
RECOVERY_IMG=""
VBPATCH_SRC=""
OUT_IMG=""
SLOT=""

while [ $# -gt 0 ]; do
  case "$1" in
    --current)   MODE="current"; shift ;;
    --input)     MODE="file"; INPUT_IMG="${2:-}"; shift 2 ;;
    --recovery)  RECOVERY_IMG="${2:-}"; shift 2 ;;
    --vbpatch)   VBPATCH_SRC="${2:-}"; shift 2 ;;
    --out)       OUT_IMG="${2:-}"; shift 2 ;;
    --slot)      SLOT="${2:-}"; shift 2 ;;
    -h|--help)
      sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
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

# Locate universal recovery image
if [ -z "$RECOVERY_IMG" ]; then
  if ! RECOVERY_IMG=$(find_recovery_img); then
    die "Universal recovery image not found (put *-Universal-AVB-DISABLED.img in the same folder or /sdcard/Download/)."
  fi
fi
[ -f "$RECOVERY_IMG" ] || die "Missing recovery image: $RECOVERY_IMG"

# Determine brand prefix for output filename
case "$(basename "$RECOVERY_IMG")" in
  PBRP-*|pbrp-*) PREFIX="PBRP" ;;
  *)             PREFIX="OrangeFox" ;;
esac
[ -n "$OUT_IMG" ] || OUT_IMG="${OUT_DIR}/${PREFIX}-rodin-repacked${SLOT}.img"

info "Slot:     $SLOT"
info "Tool:     $VBPATCH_SRC"
info "Recovery: $RECOVERY_IMG"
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
  # rodin_vbpatch prints usage and exits non-zero when called with no args;
  # only treat exit 126/127 as non-executable.
  rc=$?
  if [ "$rc" -eq 126 ] || [ "$rc" -eq 127 ]; then
    die "Cannot execute $VBPATCH_BIN (filesystem may be mounted noexec)."
  fi
fi

CUR_IMG="$WORK/cur.img"
NEW_IMG="$WORK/new.img"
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
  fi
else
  [ -n "$INPUT_IMG" ] || die "No input vendor_boot.img path provided."
  [ -f "$INPUT_IMG" ] || die "Input file not found: $INPUT_IMG"
  cp -f "$INPUT_IMG" "$CUR_IMG" || die "Failed to copy input image."
fi

cur_sz=$(file_size "$CUR_IMG")
[ -n "$cur_sz" ] && [ "$cur_sz" -ge 4096 ] || die "Invalid input vendor_boot size: ${cur_sz:-0} bytes."

info "Repacking vendor_boot with ${PREFIX} recovery..."
LOG_FILE="$WORK/vbpatch.log"
"$VBPATCH_BIN" "$CUR_IMG" "$RECOVERY_IMG" "$NEW_IMG" >"$LOG_FILE" 2>&1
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
    RESULT_IMG="$RECOVERY_IMG"
    warn "Combined ramdisk exceeded 62 MB budget; falling back to Universal image."
    ;;
  *)
    die "rodin_vbpatch failed (exit $rc)."
    ;;
esac

out_sz=$(file_size "$RESULT_IMG")
[ "$out_sz" = "$EXPECTED_SIZE" ] || die "Unexpected output size: $out_sz bytes (expected $EXPECTED_SIZE)."

cp -f "$RESULT_IMG" "$OUT_IMG" || die "Failed to write output image to $OUT_IMG."
out_sha=$(file_sha256 "$OUT_IMG")

say ""
say "${C_GREEN}================================================${C_RESET}"
ok "Ready-to-flash image saved:"
say "   ${C_BOLD}${OUT_IMG}${C_RESET}"
say "   Size:    ${out_sz} bytes"
say "   SHA-256: ${out_sha}"
say "${C_GREEN}================================================${C_RESET}"
say ""
say "${C_YELLOW}Note:${C_RESET} rodin's bootloader write-protects vendor_boot while Android is booted"
say "      (UFS Sense Key 0x7 / ASC 0x27), so flash it via Fastboot"
say "      (PC, or a second phone with Bugjaeger + OTG):"
say ""
say "  fastboot flash vendor_boot $(basename "$OUT_IMG")"
say "  fastboot reboot recovery"
say ""
