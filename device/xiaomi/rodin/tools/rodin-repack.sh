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
MED_RAMDISK_BYTES=50331648    # 48 MiB medium-confidence threshold
WARN_RAMDISK_BYTES=54525952   # 52 MiB protective LK warning threshold
WARN_LK_TOTAL_BYTES=58720256  # 56 MiB combined vendor_boot + init_boot threshold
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
  z_out=""
  if [ -r /proc/config.gz ]; then
    if command -v gzip >/dev/null 2>&1; then
      z_out=$(gzip -dc /proc/config.gz 2>/dev/null | grep -m1 -E '^(CONFIG_RD_ZSTD=y|# CONFIG_RD_ZSTD is not set)$' || true)
    elif command -v zcat >/dev/null 2>&1; then
      z_out=$(zcat /proc/config.gz 2>/dev/null | grep -m1 -E '^(CONFIG_RD_ZSTD=y|# CONFIG_RD_ZSTD is not set)$' || true)
    fi
  elif [ -e /proc/config.gz ]; then
    if command -v gzip >/dev/null 2>&1; then
      z_out=$(need_root_cmd "cat /proc/config.gz" 2>/dev/null | gzip -dc 2>/dev/null | grep -m1 -E '^(CONFIG_RD_ZSTD=y|# CONFIG_RD_ZSTD is not set)$' || true)
    elif command -v zcat >/dev/null 2>&1; then
      z_out=$(need_root_cmd "cat /proc/config.gz" 2>/dev/null | zcat 2>/dev/null | grep -m1 -E '^(CONFIG_RD_ZSTD=y|# CONFIG_RD_ZSTD is not set)$' || true)
    fi
  fi
  case "$z_out" in
    CONFIG_RD_ZSTD=y) echo "yes" ;;
    *"CONFIG_RD_ZSTD is not set"*) echo "no" ;;
    *) echo "unknown" ;;
  esac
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

test_blob_integrity() {
  codec="$1"
  src="$2"
  case "$codec" in
    zstd)
      command -v zstd >/dev/null 2>&1 || return 10
      zstd -t "$src" >/dev/null 2>&1
      ;;
    lz4_legacy|lz4_frame)
      command -v lz4 >/dev/null 2>&1 || return 10
      if lz4 -t "$src" >/dev/null 2>&1; then
        return 0
      fi
      # Older lz4 1.9.x (e.g. Ubuntu 24.04) rejects Linux 6.6's trailing 4-byte
      # 0x00000000 EOF marker (Error 54). Retry after stripping those 4 bytes.
      if [ "$codec" = "lz4_legacy" ] && command -v python3 >/dev/null 2>&1; then
        tmp_lz4="$WORK/chk_strip_eof.lz4"
        if python3 - "$src" "$tmp_lz4" <<'PY'
import sys
from pathlib import Path
b = Path(sys.argv[1]).read_bytes()
if len(b) > 8 and b[-4:] == b"\x00\x00\x00\x00":
    Path(sys.argv[2]).write_bytes(b[:-4])
    sys.exit(0)
sys.exit(1)
PY
        then
          lz4 -t "$tmp_lz4" >/dev/null 2>&1
          return $?
        fi
      fi
      return 1
      ;;
    gzip)
      command -v gzip >/dev/null 2>&1 || return 10
      gzip -t "$src" >/dev/null 2>&1
      ;;
    cpio)
      return 0
      ;;
    *)
      return 10
      ;;
  esac
}

detect_init_boot_ramdisk_bytes() {
  hdr_file="$WORK/init_boot_hdr.bin"
  rm -f "$hdr_file" 2>/dev/null || true
  for cand in "$SCRIPT_DIR/init_boot.img" "/sdcard/Download/init_boot.img" "/storage/emulated/0/Download/init_boot.img"; do
    if [ -f "$cand" ] && [ -r "$cand" ]; then
      dd if="$cand" of="$hdr_file" bs=4096 count=1 2>/dev/null || true
      break
    fi
  done
  if [ ! -s "$hdr_file" ] && [ "$MODE" = "current" ]; then
    ib_blk="/dev/block/by-name/init_boot${SLOT}"
    need_root_cmd "dd if='$ib_blk' of='$hdr_file' bs=4096 count=1" >/dev/null 2>&1 || true
  fi
  [ -s "$hdr_file" ] || { echo 0; return; }
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$hdr_file" <<'PY'
import struct, sys
from pathlib import Path
b = Path(sys.argv[1]).read_bytes()
if len(b) >= 20 and b[:8] == b"ANDROID!":
    print(struct.unpack_from("<I", b, 0x0C)[0])
else:
    print(0)
PY
    return
  fi
  if command -v od >/dev/null 2>&1; then
    magic=$(od -An -tx1 -N8 "$hdr_file" 2>/dev/null | tr -d ' \t\r\n')
    if [ "$magic" = "414e44524f494421" ]; then
      od -An -tu4 -j12 -N4 "$hdr_file" 2>/dev/null | tr -d ' \t\r\n'
      return
    fi
  fi
  echo 0
}

audit_repacked_cpios() {
  plat_cpio="$1"
  rec_cpio="$2"
  python3 - "$plat_cpio" "$rec_cpio" <<'PY'
import re
import sys
from pathlib import Path

CPIO_MAGICS = (b"070701", b"070702")
CONFLICTS = {
    "system/etc/init/hw/init.rc",
    "miui.factoryreset.rc",
    "system/bin/recovery",
}

def align4(n):
    return (n + 3) & ~3

def scan_cpio(path, want_load=False, want_vermagic=False):
    data = Path(path).read_bytes()
    pos = 0
    total = len(data)
    names = set()
    ko_names = set()
    load_text = ""
    vermagic = "unknown"
    saw_trailer = False

    while pos + 110 <= total:
        magic = data[pos:pos + 6]
        if magic not in CPIO_MAGICS:
            return False, names, ko_names, load_text, vermagic
        header = data[pos:pos + 110]
        filesize = int(header[54:62], 16)
        namesize = int(header[94:102], 16)
        name_start = pos + 110
        name_end = name_start + namesize
        data_start = align4(name_end)
        data_end = data_start + filesize
        next_pos = align4(data_end)
        if name_end > total or data_end > total:
            return False, names, ko_names, load_text, vermagic
        name = data[name_start:name_end].rstrip(b"\x00").decode("utf-8", errors="surrogateescape")
        if name == "TRAILER!!!":
            saw_trailer = True
            break
        norm = name[2:] if name.startswith("./") else name
        names.add(norm)
        if norm.startswith("lib/modules/") and norm.endswith(".ko"):
            ko_names.add(norm.rsplit("/", 1)[-1])
            if want_vermagic and vermagic == "unknown":
                m = re.search(rb"vermagic=([^\s\x00]+)", data[data_start:data_end])
                if m:
                    vermagic = m.group(1).decode("ascii", errors="replace")
        elif want_load and norm == "lib/modules/modules.load.recovery":
            load_text = data[data_start:data_end].decode("utf-8", errors="replace")
        pos = next_pos

    return saw_trailer, names, ko_names, load_text, vermagic

p_ok, p_names, p_kos, load_txt, vermagic = scan_cpio(sys.argv[1], want_load=True, want_vermagic=True)
r_ok, r_names, _, _, _ = scan_cpio(sys.argv[2])

fstab_ok = 1 if (
    "first_stage_ramdisk/fstab.mt6899" in p_names
    or "first_stage_ramdisk/system/etc/fstab.mt6899" in p_names
) else 0
miui_conflict = 1 if any(c in p_names for c in CONFLICTS) else 0
rec_has_init = 1 if (
    "init" in r_names
    or "system/bin/recovery" in r_names
    or "sbin/recovery" in r_names
) else 0
missing_mods = 0
if load_txt:
    for line in load_txt.splitlines():
        mod = line.strip()
        if not mod or mod.startswith("#"):
            continue
        mod_base = mod.rsplit("/", 1)[-1]
        if mod_base not in p_kos:
            missing_mods += 1

print(
    f"plat_cpio_ok={1 if p_ok else 0} "
    f"rec_cpio_ok={1 if r_ok else 0} "
    f"fstab_ok={fstab_ok} "
    f"miui_conflict={miui_conflict} "
    f"rec_has_init={rec_has_init} "
    f"ko_count={len(p_kos)} "
    f"missing_load_mods={missing_mods} "
    f"vermagic={vermagic}"
)
PY
}

sanitize_platform_if_needed() {
  in_cpio="$1"
  out_cpio="$2"
  overlay_dir="${3:-}"
  python3 - "$in_cpio" "$out_cpio" "$overlay_dir" <<'PY'
import re
import stat
import struct
import sys
from pathlib import Path

CPIO_MAGICS = (b"070701", b"070702")
BOOT_MANIFEST_SRC = "system/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
BOOT_MANIFEST_DST = "vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
FSTAB_RE = re.compile(r"^first_stage_ramdisk/(?:.+/)?fstab\.[^/]+$")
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

ARM64_PACIASP = bytes.fromhex("3f2303d5")
ARM64_BTI_C = bytes.fromhex("5f2403d5")
ARM64_RET_ZERO = bytes.fromhex("00008052c0035fd6")
MODULE_TARGETS = {
    "scp.ko": ("init_module",),
    "goodix_core_rodin.ko": (
        "scp_tp_get_reserve_mem", "scp_tp_ipi_send", "scp_tp_sendparam",
        "scp_tp_init", "scp_tp_exit", "scp_tp_switch",
    ),
    "focaltech_touch_rodin.ko": (
        "scp_tp_get_reserve_mem", "scp_tp_ipi_send", "scp_tp_sendparam",
        "scp_tp_init", "scp_tp_exit", "scp_tp_switch",
    ),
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

def rewrite_entry_payload(header, norm_name, payload):
    name_bytes = norm_name.encode("utf-8") + b"\x00"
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

def strip_avb_flags_from_fstab(text):
    removed = 0
    out_lines = []
    for raw_line in text.splitlines(keepends=True):
        stripped = raw_line.lstrip()
        if not stripped or stripped.startswith("#"):
            out_lines.append(raw_line)
            continue
        newline = ""
        body = raw_line
        if body.endswith("\r\n"):
            newline, body = "\r\n", body[:-2]
        elif body.endswith("\n"):
            newline, body = "\n", body[:-1]
        parts = re.split(r"(\s+)", body.strip())
        if len(parts) < 9:
            out_lines.append(raw_line)
            continue
        flags = [f for f in parts[8].split(",") if f]
        kept = []
        for f in flags:
            if f == "avb" or f.startswith("avb=") or f.startswith("avb_keys="):
                removed += 1
            else:
                kept.append(f)
        parts[8] = ",".join(kept) if kept else "defaults"
        lead_ws = body[: len(body) - len(body.lstrip())]
        out_lines.append(lead_ws + "".join(parts) + newline)
    return "".join(out_lines), removed

def guard_elf64_module(blob, wanted):
    if len(blob) < 64 or blob[:4] != b"\x7fELF" or blob[4] != 2 or blob[5] != 1:
        return None, 0
    if struct.unpack_from("<H", blob, 18)[0] != 183:
        return None, 0
    e_shoff = struct.unpack_from("<Q", blob, 40)[0]
    e_shentsize, e_shnum = struct.unpack_from("<HH", blob, 58)
    if e_shoff == 0 or e_shnum == 0 or e_shentsize < 64:
        return None, 0
    sections = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        if off + 64 > len(blob):
            return None, 0
        sh_type = struct.unpack_from("<I", blob, off + 4)[0]
        sh_offset, sh_size = struct.unpack_from("<QQ", blob, off + 24)
        sh_link = struct.unpack_from("<I", blob, off + 40)[0]
        sh_entsize = struct.unpack_from("<Q", blob, off + 56)[0]
        sections.append((sh_type, sh_offset, sh_size, sh_link, sh_entsize))
    data = bytearray(blob)
    patched = 0
    for sh_type, sh_offset, sh_size, sh_link, sh_entsize in sections:
        if sh_type != 2 or sh_entsize < 24 or sh_link >= len(sections):
            continue
        str_off, str_size = sections[sh_link][1], sections[sh_link][2]
        strtab = blob[str_off:str_off + str_size]
        for idx in range(sh_size // sh_entsize):
            so = sh_offset + idx * sh_entsize
            st_name, _st_info, _st_other, st_shndx, st_value, st_size = struct.unpack_from("<IBBHQQ", blob, so)
            if st_name >= len(strtab) or st_shndx == 0 or st_shndx >= len(sections):
                continue
            nul = strtab.find(b"\x00", st_name)
            name = strtab[st_name:nul if nul != -1 else len(strtab)].decode("ascii", "ignore")
            if name not in wanted or st_size < 8:
                continue
            foff = sections[st_shndx][1] + st_value
            if foff + 8 > len(data):
                continue
            cur = bytes(data[foff:foff + 8])
            if cur == ARM64_RET_ZERO:
                continue
            if cur[:4] in (ARM64_PACIASP, ARM64_BTI_C):
                data[foff:foff + 8] = ARM64_RET_ZERO
                patched += 1
    return (bytes(data), patched) if patched > 0 else (None, 0)

data = Path(sys.argv[1]).read_bytes()
overlay_dir = Path(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] else None
pos = 0
total = len(data)
entries = []
first_magic = b"070701"
max_ino = 0
trailer_blob = b""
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
    mode = int(header[14:22], 16)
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
    if norm.startswith("lib/modules/") and norm.endswith(".ko"):
        ko_before += 1
    entries.append((norm, mode, header, data[data_start:data_end], data[pos:next_pos]))
    pos = next_pos

if not trailer_blob:
    print("CLEAN_OR_INVALID=no_trailer")
    sys.exit(2)

out = bytearray()
kept = set()
dropped = 0
relocated = 0
avb_stripped = 0
guarded_kos = 0
ko_after = 0
boot_manifest = None
modified = False

for norm, mode, header, payload, raw_entry in entries:
    is_reg = (mode & 0o170000) == 0o100000
    if norm == BOOT_MANIFEST_SRC:
        boot_manifest = (header, payload)
        relocated += 1
        modified = True
        continue
    if norm in DROP_EXACT or norm == "res" or norm.startswith("res/"):
        dropped += 1
        modified = True
        continue
    if is_reg and FSTAB_RE.match(norm):
        try:
            new_text, removed = strip_avb_flags_from_fstab(payload.decode("utf-8"))
        except UnicodeDecodeError:
            removed = 0
        if removed > 0:
            avb_stripped += removed
            modified = True
            out.extend(rewrite_entry_payload(header, norm, new_text.encode("utf-8")))
            kept.add(norm)
            continue
    if is_reg and norm.startswith("lib/modules/") and norm.endswith(".ko"):
        ko_after += 1
        base_ko = norm.rsplit("/", 1)[-1]
        if overlay_dir and base_ko in MODULE_TARGETS:
            guarded, n_patch = guard_elf64_module(payload, set(MODULE_TARGETS[base_ko]))
            if guarded is not None and n_patch > 0:
                dst = overlay_dir / norm
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(guarded)
                guarded_kos += 1
    out.extend(raw_entry)
    kept.add(norm)

if boot_manifest is not None:
    for parent in ("vendor", "vendor/etc", "vendor/etc/vintf", "vendor/etc/vintf/manifest"):
        if parent not in kept:
            max_ino += 1
            out.extend(make_dir_entry(parent, max_ino, magic=first_magic))
            kept.add(parent)
    hdr, payload = boot_manifest
    out.extend(rewrite_entry_payload(hdr, BOOT_MANIFEST_DST, payload))
    kept.add(BOOT_MANIFEST_DST)

out.extend(trailer_blob)
rem = len(out) % 512
if rem:
    out.extend(b"\x00" * (512 - rem))

if ko_after != ko_before:
    print(f"STATUS=error_ko_mismatch before={ko_before} after={ko_after}")
    sys.exit(3)

if not modified:
    print(f"STATUS=clean guarded={guarded_kos} modules={ko_after}")
    sys.exit(10)

Path(sys.argv[2]).write_bytes(bytes(out))
print(f"STATUS=sanitized dropped={dropped} relocated={relocated} avb_stripped={avb_stripped} guarded={guarded_kos} modules={ko_after} saved={len(data)-len(out)}")
PY
}

patch_recovery_cpio() {
  in_cpio="$1"
  out_cpio="$2"
  overlay_dir="${3:-}"
  python3 - "$in_cpio" "$out_cpio" "$overlay_dir" <<'PY'
import os
import stat
import sys
from pathlib import Path

CPIO_MAGICS = (b"070701", b"070702")
OLD_DIRS = 'MODULE_DIRS="${RODIN_MODULE_DIRS:-/lib/modules/${KVER} ${VENDOR_DLKM_DIR}/lib/modules /lib/modules}"'
NEW_DIRS = 'MODULE_DIRS="${RODIN_MODULE_DIRS:-/lib/modules/${KVER} /lib/modules ${VENDOR_DLKM_DIR}/lib/modules /lib/modules/rodin-fallback}"'

def align4(n):
    return (n + 3) & ~3

def make_entry(path, mode, ino, payload=b"", magic=b"070701"):
    name_bytes = path.encode("utf-8") + b"\x00"
    nlink = 2 if stat.S_ISDIR(mode) else 1
    check = (sum(payload) & 0xFFFFFFFF) if magic == b"070702" else 0
    hdr = magic + (
        f"{ino:08x}{mode:08x}{0:08x}{0:08x}{nlink:08x}{0:08x}"
        f"{len(payload):08x}{0:08x}{0:08x}{0:08x}{0:08x}{len(name_bytes):08x}{check:08x}"
    ).encode("ascii")
    out = bytearray(hdr)
    out.extend(name_bytes)
    out.extend(b"\x00" * (align4(len(out)) - len(out)))
    if payload:
        out.extend(payload)
        out.extend(b"\x00" * (align4(len(payload)) - len(payload)))
    return bytes(out)

def rewrite_entry(header, norm_name, payload):
    name_bytes = norm_name.encode("utf-8") + b"\x00"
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
overlay_dir = Path(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] else None
overlays = {}
if overlay_dir and overlay_dir.is_dir():
    for root, _, files in os.walk(overlay_dir):
        for f in files:
            fp = Path(root) / f
            rel = fp.relative_to(overlay_dir).as_posix()
            overlays[rel] = fp.read_bytes()

pos = 0
total = len(data)
out = bytearray()
first_magic = b"070701"
max_ino = 0
trailer_blob = b""
dirs_seen = set()
moved_kos = 0
script_patched = 0
injected = 0
modified = False

while pos + 110 <= total:
    magic = data[pos:pos + 6]
    if magic not in CPIO_MAGICS:
        sys.exit(2)
    if pos == 0:
        first_magic = magic
    header = data[pos:pos + 110]
    ino = int(header[6:14], 16)
    mode = int(header[14:22], 16)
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
        sys.exit(2)
    if name == "TRAILER!!!":
        trailer_blob = data[pos:next_pos]
        break
    norm = name[2:] if name.startswith("./") else name
    if stat.S_ISDIR(mode):
        dirs_seen.add(norm)
    is_reg = (mode & 0o170000) == 0o100000
    payload = data[data_start:data_end]

    if norm in overlays:
        pos = next_pos
        modified = True
        continue

    if is_reg and norm.startswith("lib/modules/") and norm.count("/") == 2 and norm.endswith(".ko"):
        if "lib/modules/rodin-fallback" not in dirs_seen:
            for d in ("lib", "lib/modules", "lib/modules/rodin-fallback"):
                if d not in dirs_seen:
                    max_ino += 1
                    out.extend(make_entry(d, stat.S_IFDIR | 0o755, max_ino, magic=first_magic))
                    dirs_seen.add(d)
        dst = "lib/modules/rodin-fallback/" + norm.rsplit("/", 1)[-1]
        out.extend(rewrite_entry(header, dst, payload))
        moved_kos += 1
        modified = True
        pos = next_pos
        continue

    if is_reg and norm == "system/bin/load-touch-modules.sh":
        try:
            stxt = payload.decode("utf-8")
            if "rodin-fallback" not in stxt and OLD_DIRS in stxt:
                stxt = stxt.replace(OLD_DIRS, NEW_DIRS, 1)
                out.extend(rewrite_entry(header, norm, stxt.encode("utf-8")))
                script_patched = 1
                modified = True
                pos = next_pos
                continue
        except UnicodeDecodeError:
            pass

    out.extend(data[pos:next_pos])
    pos = next_pos

if not trailer_blob:
    sys.exit(2)

for rel, blob in sorted(overlays.items()):
    parts = rel.split("/")[:-1]
    for i in range(1, len(parts) + 1):
        d = "/".join(parts[:i])
        if d not in dirs_seen:
            max_ino += 1
            out.extend(make_entry(d, stat.S_IFDIR | 0o755, max_ino, magic=first_magic))
            dirs_seen.add(d)
    max_ino += 1
    out.extend(make_entry(rel, stat.S_IFREG | 0o644, max_ino, blob, magic=first_magic))
    injected += 1
    modified = True

if not modified:
    print("STATUS=clean")
    sys.exit(10)

out.extend(trailer_blob)
rem = len(out) % 512
if rem:
    out.extend(b"\x00" * (512 - rem))
Path(sys.argv[2]).write_bytes(bytes(out))
print(f"STATUS=patched moved_kos={moved_kos} script_patched={script_patched} injected={injected}")
PY
}

build_universal_base_cpio() {
  uni_plat_cpio="$1"
  user_plat_cpio="$2"
  out_plat_cpio="$3"
  overlay_dir="${4:-}"
  python3 - "$uni_plat_cpio" "$user_plat_cpio" "$out_plat_cpio" "$overlay_dir" <<'PY'
import re, stat, struct, sys
from pathlib import Path

CPIO_MAGICS = (b"070701", b"070702")
FSTAB_RE = re.compile(r"^first_stage_ramdisk/(?:.+/)?fstab\.[^/]+$")
WANT_HOS = "first_stage_ramdisk/fstab.mt6899"
WANT_AOSP = "first_stage_ramdisk/system/etc/fstab.mt6899"
ARM64_PACIASP = bytes.fromhex("3f2303d5")
ARM64_BTI_C = bytes.fromhex("5f2403d5")
ARM64_RET_ZERO = bytes.fromhex("00008052c0035fd6")
MODULE_TARGETS = {
    "scp.ko": ("init_module",),
    "goodix_core_rodin.ko": ("scp_tp_get_reserve_mem", "scp_tp_ipi_send", "scp_tp_sendparam", "scp_tp_init", "scp_tp_exit", "scp_tp_switch"),
    "focaltech_touch_rodin.ko": ("scp_tp_get_reserve_mem", "scp_tp_ipi_send", "scp_tp_sendparam", "scp_tp_init", "scp_tp_exit", "scp_tp_switch"),
}

def align4(n): return (n + 3) & ~3

def iter_cpio(data):
    pos = 0
    total = len(data)
    while pos + 110 <= total:
        magic = data[pos:pos + 6]
        if magic not in CPIO_MAGICS:
            break
        hdr = data[pos:pos + 110]
        mode = int(hdr[14:22], 16)
        filesize = int(hdr[54:62], 16)
        namesize = int(hdr[94:102], 16)
        ns = pos + 110
        ne = ns + namesize
        name = data[ns:ne].rstrip(b"\x00").decode("utf-8", "surrogateescape")
        ds = align4(ne)
        de = ds + filesize
        if de > total:
            break
        if name == "TRAILER!!!":
            break
        yield name.removeprefix("./"), mode, data[ds:de]
        pos = align4(de)

def mk_entry(name, mode, ino, payload=b""):
    nb = name.encode("utf-8") + b"\x00"
    nlink = 2 if stat.S_ISDIR(mode) else 1
    hdr = b"070701" + (
        f"{ino:08x}{mode:08x}{0:08x}{0:08x}{nlink:08x}{0:08x}"
        f"{len(payload):08x}{0:08x}{0:08x}{0:08x}{0:08x}{len(nb):08x}{0:08x}"
    ).encode("ascii")
    b = bytearray(hdr + nb)
    b.extend(b"\x00" * (align4(len(b)) - len(b)))
    if payload:
        b.extend(payload)
        b.extend(b"\x00" * (align4(len(payload)) - len(payload)))
    return bytes(b)

def strip_avb(text):
    out_lines = []
    for raw in text.splitlines(keepends=True):
        s = raw.lstrip()
        if not s or s.startswith("#"):
            out_lines.append(raw); continue
        nl = "\r\n" if raw.endswith("\r\n") else ("\n" if raw.endswith("\n") else "")
        body = raw[:-len(nl)] if nl else raw
        parts = re.split(r"(\s+)", body.strip())
        if len(parts) < 9:
            out_lines.append(raw); continue
        kept = [f for f in parts[8].split(",") if f and f != "avb" and not f.startswith("avb=") and not f.startswith("avb_keys=")]
        parts[8] = ",".join(kept) if kept else "defaults"
        out_lines.append(body[:len(body)-len(body.lstrip())] + "".join(parts) + nl)
    return "".join(out_lines)

def detect_meta(text):
    for raw in text.splitlines():
        t = raw.strip()
        if not t or t.startswith("#"): continue
        cols = t.split()
        if len(cols) >= 5 and cols[1] == "/metadata":
            return cols[2], t
    return None, None

def rewrite_dep_rel(dep_bytes):
    out = []
    for line in dep_bytes.decode("utf-8", "replace").splitlines(keepends=True):
        if ":" not in line:
            out.append(line); continue
        t, rest = line.split(":", 1)
        nl = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
        t = t.strip().removeprefix("/lib/modules/")
        deps = [x.removeprefix("/lib/modules/") for x in rest.split()]
        out.append(f"{t}: {' '.join(deps)}{nl}" if deps else f"{t}:{nl}")
    return "".join(out).encode("utf-8")

def guard_elf(blob, wanted):
    if len(blob) < 64 or blob[:4] != b"\x7fELF" or blob[4] != 2 or blob[5] != 1: return None
    if struct.unpack_from("<H", blob, 18)[0] != 183: return None
    e_shoff = struct.unpack_from("<Q", blob, 40)[0]
    e_shentsize, e_shnum = struct.unpack_from("<HH", blob, 58)
    secs = []
    for i in range(e_shnum):
        o = e_shoff + i * e_shentsize
        if o + 64 > len(blob): return None
        secs.append((struct.unpack_from("<I", blob, o+4)[0], *struct.unpack_from("<QQ", blob, o+24), struct.unpack_from("<I", blob, o+40)[0], struct.unpack_from("<Q", blob, o+56)[0]))
    data = bytearray(blob)
    patched = 0
    for stype, soff, ssz, slink, sentsz in secs:
        if stype != 2 or sentsz < 24 or slink >= len(secs): continue
        strtab = blob[secs[slink][1]:secs[slink][1]+secs[slink][2]]
        for idx in range(ssz // sentsz):
            so = soff + idx * sentsz
            st_name, _, _, st_shndx, st_val, st_sz = struct.unpack_from("<IBBHQQ", blob, so)
            if st_name >= len(strtab) or st_shndx == 0 or st_shndx >= len(secs) or st_sz < 8: continue
            nul = strtab.find(b"\x00", st_name)
            nm = strtab[st_name:nul if nul != -1 else len(strtab)].decode("ascii", "ignore")
            if nm not in wanted: continue
            foff = secs[st_shndx][1] + st_val
            if foff + 8 > len(data): continue
            cur = bytes(data[foff:foff+8])
            if cur == ARM64_RET_ZERO: continue
            if cur[:4] in (ARM64_PACIASP, ARM64_BTI_C):
                data[foff:foff+8] = ARM64_RET_ZERO
                patched += 1
    return bytes(data) if patched else None

uni_data = Path(sys.argv[1]).read_bytes()
user_data = Path(sys.argv[2]).read_bytes()
overlay_dir = Path(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else None

uni_hos = uni_aosp = None
for norm, mode, payload in iter_cpio(uni_data):
    if (mode & 0o170000) == 0o100000:
        if norm == WANT_HOS: uni_hos = payload
        elif norm == WANT_AOSP: uni_aosp = payload
        if uni_hos and uni_aosp: break

base_fstab = uni_hos or uni_aosp
if not base_fstab:
    sys.exit(11)

user_mods = []
user_meta_fs = user_meta_line = None
has_subdir = False
ko_count = 0
for norm, mode, payload in iter_cpio(user_data):
    is_reg = (mode & 0o170000) == 0o100000
    if not is_reg: continue
    if norm.startswith("lib/modules/"):
        user_mods.append((norm, payload))
        if norm.endswith(".ko"):
            ko_count += 1
            if norm.count("/") >= 3: has_subdir = True
    elif FSTAB_RE.match(norm) and user_meta_fs is None:
        user_meta_fs, user_meta_line = detect_meta(payload.decode("utf-8", "replace"))

if ko_count == 0:
    sys.exit(12)

fstab_txt = strip_avb(base_fstab.decode("utf-8", "replace"))
if user_meta_fs and user_meta_line:
    has_fs = any(
        len(l.split()) >= 3 and l.split()[1] == "/metadata" and l.split()[2] == user_meta_fs
        for l in fstab_txt.splitlines() if l.strip() and not l.strip().startswith("#")
    )
    if not has_fs:
        lines = fstab_txt.splitlines()
        ins = next((i for i, l in enumerate(lines) if l.strip() and not l.strip().startswith("#") and len(l.split()) >= 2 and l.split()[1] == "/metadata"), -1)
        clean_ln = strip_avb(user_meta_line).strip()
        if ins >= 0: lines.insert(ins, clean_ln)
        else: lines.append(clean_ln)
        fstab_txt = "\n".join(lines) + "\n"
fstab_bytes = fstab_txt.encode("utf-8")

out = bytearray()
dirs = set()
ino = 1
for d in ("first_stage_ramdisk", "first_stage_ramdisk/system", "first_stage_ramdisk/system/etc", "lib", "lib/modules"):
    out.extend(mk_entry(d, stat.S_IFDIR | 0o755, ino)); ino += 1; dirs.add(d)
out.extend(mk_entry(WANT_HOS, stat.S_IFREG | 0o644, ino, fstab_bytes)); ino += 1
out.extend(mk_entry(WANT_AOSP, stat.S_IFREG | 0o644, ino, fstab_bytes)); ino += 1

guarded = 0
vermagic = "unknown"
for norm, payload in user_mods:
    parts = norm.split("/")[:-1]
    for i in range(1, len(parts) + 1):
        d = "/".join(parts[:i])
        if d not in dirs:
            out.extend(mk_entry(d, stat.S_IFDIR | 0o755, ino)); ino += 1; dirs.add(d)
    base_nm = norm.rsplit("/", 1)[-1]
    if norm.endswith(".ko"):
        if vermagic == "unknown":
            m = re.search(rb"vermagic=([^\x00\n ]+)", payload)
            if m: vermagic = m.group(1).decode("ascii", "replace")
        if overlay_dir and base_nm in MODULE_TARGETS:
            g = guard_elf(payload, set(MODULE_TARGETS[base_nm]))
            if g is not None:
                dst = overlay_dir / norm
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(g)
                guarded += 1
        out.extend(mk_entry(norm, stat.S_IFREG | 0o644, ino, payload)); ino += 1
    elif base_nm == "modules.dep" and has_subdir:
        out.extend(mk_entry(norm, stat.S_IFREG | 0o644, ino, rewrite_dep_rel(payload))); ino += 1
    else:
        out.extend(mk_entry(norm, stat.S_IFREG | 0o644, ino, payload)); ino += 1

out.extend(mk_entry("TRAILER!!!", 0, 0))
rem = len(out) % 512
if rem: out.extend(b"\x00" * (512 - rem))
Path(sys.argv[3]).write_bytes(bytes(out))
print(f"STATUS=universal_base modules={ko_count} vermagic={vermagic} layout={'versioned' if has_subdir else 'flat'} metadata_fs={user_meta_fs or 'f2fs'} guarded={guarded}")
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
KEEP_ROM_BASE=0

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
    --keep-rom-base) KEEP_ROM_BASE=1; shift ;;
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

# Universal platform CPIO sanitization (MIUI conflict cleanup, fstab AVB strip,
# ELF64 SCP/touch recovery-overlay generation) + recovery module isolation
PLAT_BLOB_ARG=""
OVERLAY_DIR="$WORK/guarded_overlays"
mkdir -p "$OVERLAY_DIR"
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
      san_out=$(sanitize_platform_if_needed "$plat_cpio" "$plat_san" "$OVERLAY_DIR" 2>/dev/null)
      san_rc=$?
      if [ "$san_rc" -eq 0 ] && [ -s "$plat_san" ]; then
        san_blob=""
        if [ "$SRC_PLAT_CODEC" = "zstd" ] && command -v zstd >/dev/null 2>&1 && [ "$KZSTD" != "no" ]; then
          san_blob="$WORK/plat_san.zst"
          zstd -19 -T1 -q -f "$plat_san" -o "$san_blob" 2>/dev/null || san_blob=""
        fi
        if [ -z "$san_blob" ] && command -v lz4 >/dev/null 2>&1; then
          san_blob="$WORK/plat_san.lz4"
          lz4 -l -12 -f "$plat_san" "$san_blob" >/dev/null 2>&1 || san_blob=""
        fi
        if [ -z "$san_blob" ] && command -v zstd >/dev/null 2>&1 && [ "$KZSTD" != "no" ]; then
          san_blob="$WORK/plat_san.zst"
          zstd -19 -T1 -q -f "$plat_san" -o "$san_blob" 2>/dev/null || san_blob=""
        fi
        if [ -n "$san_blob" ] && [ -s "$san_blob" ]; then
          PLAT_BLOB_ARG="$san_blob"
          san_dropped=$(printf '%s\n' "$san_out" | kv_get dropped)
          san_reloc=$(printf '%s\n' "$san_out" | kv_get relocated)
          san_avb=$(printf '%s\n' "$san_out" | kv_get avb_stripped)
          san_grd=$(printf '%s\n' "$san_out" | kv_get guarded)
          san_mods=$(printf '%s\n' "$san_out" | kv_get modules)
          ok "Auto-sanitized HyperOS platform (dropped=${san_dropped:-0}, relocated=${san_reloc:-0}, avb_stripped=${san_avb:-0}, guarded_kos=${san_grd:-0}, kept ${san_mods:-0} modules, $(format_mib "$(file_size "$san_blob")"))"
        fi
      fi
    fi

    # Isolate legacy flat /lib/modules/*.ko in recovery CPIO -> /lib/modules/rodin-fallback/
    # and inject any ELF64-guarded SCP/touch overlays without modifying platform .ko files.
    rec_have_decomp=0
    case "$REC_SRC_CODEC" in
      zstd) command -v zstd >/dev/null 2>&1 && rec_have_decomp=1 ;;
      lz4_legacy|lz4_frame) command -v lz4 >/dev/null 2>&1 && rec_have_decomp=1 ;;
      gzip) command -v gzip >/dev/null 2>&1 && rec_have_decomp=1 ;;
      cpio) rec_have_decomp=1 ;;
    esac
    if [ "$rec_have_decomp" -eq 1 ]; then
      rec_in_blob="$REC_ARG"
      if [ -z "$RAW_REC_FLAG" ]; then
        rec_in_blob="$WORK/rec_src.blob"
        "$VBPATCH_BIN" --extract 2 "$REC_ARG" "$rec_in_blob" >/dev/null 2>&1 || rec_in_blob=""
      fi
      rec_cpio="$WORK/rec_src.cpio"
      rec_patched="$WORK/rec_patched.cpio"
      if [ -n "$rec_in_blob" ] && [ -s "$rec_in_blob" ] && \
         decompress_to "$REC_SRC_CODEC" "$rec_in_blob" "$rec_cpio"; then
        rec_out=$(patch_recovery_cpio "$rec_cpio" "$rec_patched" "$OVERLAY_DIR" 2>/dev/null)
        rec_rc=$?
        if [ "$rec_rc" -eq 0 ] && [ -s "$rec_patched" ]; then
          rec_new_blob=""
          if [ "$KZSTD" = "no" ] && command -v lz4 >/dev/null 2>&1; then
            rec_new_blob="$WORK/rec_patched.lz4"
            lz4 -l -12 -f "$rec_patched" "$rec_new_blob" >/dev/null 2>&1 || rec_new_blob=""
          elif command -v zstd >/dev/null 2>&1; then
            rec_new_blob="$WORK/rec_patched.zst"
            zstd -15 -T0 -q -f "$rec_patched" -o "$rec_new_blob" 2>/dev/null || rec_new_blob=""
          elif command -v lz4 >/dev/null 2>&1; then
            rec_new_blob="$WORK/rec_patched.lz4"
            lz4 -l -12 -f "$rec_patched" "$rec_new_blob" >/dev/null 2>&1 || rec_new_blob=""
          fi
          if [ -n "$rec_new_blob" ] && [ -s "$rec_new_blob" ]; then
            REC_ARG="$rec_new_blob"
            RAW_REC_FLAG="--recovery-blob"
            REC_SRC_SZ=$(file_size "$rec_new_blob")
            REC_SRC_CODEC=$(detect_blob_codec "$rec_new_blob")
            r_moved=$(printf '%s\n' "$rec_out" | kv_get moved_kos)
            r_inj=$(printf '%s\n' "$rec_out" | kv_get injected)
            ok "Isolated recovery modules (moved_to_fallback=${r_moved:-0}, injected_guarded=${r_inj:-0}, codec=${REC_SRC_CODEC})"
          fi
        fi
      fi
    fi
  elif [ "${SRC_PLAT_SZ:-0}" -gt "$HYPEROS_PLAT_BYTES" ]; then
    warn "Source platform is $(format_mib "$SRC_PLAT_SZ") (>22 MiB) — likely stock HyperOS with MIUI recovery files that can conflict with recovery."
    warn "Use the published Universal .img directly on HyperOS, or install 'pkg install python zstd lz4' in Termux for auto-sanitization."
  fi
fi

# Universal Base mode (exact same strategy as our official Universal.img builds):
# When --recovery is a full Universal .img (different from --input) and --keep-rom-base
# is not set, build ON TOP OF Universal.img (proven header, cmdline, MTK-wrapped DTB,
# dual-path fstab.mt6899, untouched entry[1] recovery) and inject ONLY the user's
# kernel modules from --input into entry[0].
USED_UNIVERSAL_BASE=0
if [ "$KEEP_ROM_BASE" -eq 0 ] && [ "$RECOVERY_BLOB_MODE" -eq 0 ] && [ "$HAS_INSPECT" -eq 1 ] && [ "$DO_SANITIZE" -eq 1 ] && command -v python3 >/dev/null 2>&1; then
  cur_cmp=$(file_sha256 "$CUR_IMG")
  rec_cmp=$(file_sha256 "$RECOVERY_IMG")
  if [ "$cur_cmp" != "$rec_cmp" ] && [ -n "$cur_cmp" ] && [ -n "$rec_cmp" ]; then
    uni_plat_raw="$WORK/uni_plat.blob"
    uni_plat_cpio="$WORK/uni_plat.cpio"
    user_plat_raw="$WORK/user_plat_ub.blob"
    user_plat_cpio="$WORK/user_plat_ub.cpio"
    ub_out_cpio="$WORK/ub_plat.cpio"
    ub_ov="$WORK/ub_overlays"
    mkdir -p "$ub_ov"
    uni_p_codec=$("$VBPATCH_BIN" --inspect "$RECOVERY_IMG" 2>/dev/null | grep 'type=1 ' | head -n 1 | kv_get codec)
    if "$VBPATCH_BIN" --extract 1 "$RECOVERY_IMG" "$uni_plat_raw" >/dev/null 2>&1 && \
       decompress_to "${uni_p_codec:-zstd}" "$uni_plat_raw" "$uni_plat_cpio" && \
       "$VBPATCH_BIN" --extract 1 "$CUR_IMG" "$user_plat_raw" >/dev/null 2>&1 && \
       decompress_to "$SRC_PLAT_CODEC" "$user_plat_raw" "$user_plat_cpio"; then
      ub_out=$(build_universal_base_cpio "$uni_plat_cpio" "$user_plat_cpio" "$ub_out_cpio" "$ub_ov" 2>/dev/null)
      ub_rc=$?
      if [ "$ub_rc" -eq 0 ] && [ -s "$ub_out_cpio" ]; then
        ub_blob=""
        if [ "$KZSTD" = "no" ] && command -v lz4 >/dev/null 2>&1; then
          ub_blob="$WORK/ub_plat.lz4"
          lz4 -l -12 -f "$ub_out_cpio" "$ub_blob" >/dev/null 2>&1 || ub_blob=""
        elif command -v zstd >/dev/null 2>&1; then
          ub_blob="$WORK/ub_plat.zst"
          zstd -15 -T0 -q -f "$ub_out_cpio" -o "$ub_blob" 2>/dev/null || ub_blob=""
        elif command -v lz4 >/dev/null 2>&1; then
          ub_blob="$WORK/ub_plat.lz4"
          lz4 -l -12 -f "$ub_out_cpio" "$ub_blob" >/dev/null 2>&1 || ub_blob=""
        fi
        if [ -n "$ub_blob" ] && [ -s "$ub_blob" ]; then
          # Swap base to Universal.img, inject user modules into entry[0], keep entry[1] UNTOUCHED
          ub_base_img="$RECOVERY_IMG"
          ub_rec_arg="$RECOVERY_IMG"
          ub_rec_flag=""
          if [ -n "$(find "$ub_ov" -name '*.ko' -print -quit 2>/dev/null)" ]; then
            rec_ub_raw="$WORK/rec_ub_src.blob"
            rec_ub_cpio="$WORK/rec_ub_src.cpio"
            rec_ub_out="$WORK/rec_ub_out.cpio"
            if "$VBPATCH_BIN" --extract 2 "$RECOVERY_IMG" "$rec_ub_raw" >/dev/null 2>&1 && \
               decompress_to "$REC_SRC_CODEC" "$rec_ub_raw" "$rec_ub_cpio" && \
               patch_recovery_cpio "$rec_ub_cpio" "$rec_ub_out" "$ub_ov" >/dev/null 2>&1; then
              if [ "$KZSTD" = "no" ] && command -v lz4 >/dev/null 2>&1; then
                lz4 -l -12 -f "$rec_ub_out" "$WORK/rec_ub_out.lz4" >/dev/null 2>&1 && ub_rec_arg="$WORK/rec_ub_out.lz4" && ub_rec_flag="--recovery-blob"
              elif command -v zstd >/dev/null 2>&1; then
                zstd -15 -T0 -q -f "$rec_ub_out" -o "$WORK/rec_ub_out.zst" 2>/dev/null && ub_rec_arg="$WORK/rec_ub_out.zst" && ub_rec_flag="--recovery-blob"
              fi
            fi
          fi
          CUR_IMG="$ub_base_img"
          REC_ARG="$ub_rec_arg"
          RAW_REC_FLAG="$ub_rec_flag"
          PLAT_BLOB_ARG="$ub_blob"
          USED_UNIVERSAL_BASE=1
          ok "Universal Base mode: $ub_out ($(format_mib "$(file_size "$ub_blob")"))"
        fi
      fi
    fi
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
final_plat_codec=$(printf '%s\n' "$patch_ok_line" | kv_get platform_codec)
final_rec_codec=$(printf '%s\n' "$patch_ok_line" | kv_get recovery_codec)
if [ -n "$rd_bytes" ] && [ "$rd_bytes" -gt "$WARN_RAMDISK_BYTES" ] 2>/dev/null; then
  warn "Combined ramdisk is $(format_mib "$rd_bytes") (>52 MiB) — tight for MT6899 LK bootloader."
  warn "If recovery bootloops, use a zstd -19 recovery image or install 'pkg install zstd lz4' in Termux."
fi

cp -f "$RESULT_IMG" "$OUT_IMG" || die "Failed to write output image to $OUT_IMG."

# Silent post-write deep integrity audit
AUDIT_DONE=0
KO_COUNT=""
VERMAGIC="unknown"
MISSING_LOAD_MODS=0
MIUI_CONFLICT=0
FSTAB_OK=1
REC_HAS_INIT=1
INIT_BOOT_RD=$(detect_init_boot_ramdisk_bytes)
[ -n "$INIT_BOOT_RD" ] || INIT_BOOT_RD=0
LK_TOTAL_BYTES=0
if [ -n "$rd_bytes" ] && [ "$INIT_BOOT_RD" -gt 0 ] 2>/dev/null; then
  LK_TOTAL_BYTES=$((rd_bytes + INIT_BOOT_RD))
fi

if [ "$HAS_INSPECT" -eq 1 ]; then
  if ! OUT_INSP=$("$VBPATCH_BIN" --inspect "$OUT_IMG" 2>&1); then
    die "Post-write verification failed on $OUT_IMG: $OUT_INSP"
  fi
  if [ -z "$final_plat_codec" ]; then
    final_plat_codec=$(printf '%s\n' "$OUT_INSP" | grep 'type=1 ' | head -n 1 | kv_get codec)
  fi
  if [ -z "$final_rec_codec" ]; then
    final_rec_codec=$(printf '%s\n' "$OUT_INSP" | grep 'type=2 ' | head -n 1 | kv_get codec)
  fi

  chk_p_blob="$WORK/chk_plat.blob"
  chk_r_blob="$WORK/chk_rec.blob"
  if "$VBPATCH_BIN" --extract 1 "$OUT_IMG" "$chk_p_blob" >/dev/null 2>&1 && \
     "$VBPATCH_BIN" --extract 2 "$OUT_IMG" "$chk_r_blob" >/dev/null 2>&1; then
    test_blob_integrity "${final_plat_codec:-unknown}" "$chk_p_blob"
    t_rc=$?
    [ "$t_rc" -eq 0 ] || [ "$t_rc" -eq 10 ] || die "Integrity check failed: repacked platform blob is corrupt (${final_plat_codec})."

    test_blob_integrity "${final_rec_codec:-unknown}" "$chk_r_blob"
    t_rc=$?
    [ "$t_rc" -eq 0 ] || [ "$t_rc" -eq 10 ] || die "Integrity check failed: repacked recovery blob is corrupt (${final_rec_codec})."

    if command -v python3 >/dev/null 2>&1; then
      chk_p_cpio="$WORK/chk_plat.cpio"
      chk_r_cpio="$WORK/chk_rec.cpio"
      if decompress_to "${final_plat_codec:-unknown}" "$chk_p_blob" "$chk_p_cpio" && \
         decompress_to "${final_rec_codec:-unknown}" "$chk_r_blob" "$chk_r_cpio"; then
        audit_line=$(audit_repacked_cpios "$chk_p_cpio" "$chk_r_cpio" 2>/dev/null || true)
        if [ -n "$audit_line" ]; then
          AUDIT_DONE=1
          p_ok=$(printf '%s\n' "$audit_line" | kv_get plat_cpio_ok)
          r_ok=$(printf '%s\n' "$audit_line" | kv_get rec_cpio_ok)
          [ "${p_ok:-0}" = "1" ] || die "Repacked platform CPIO archive is truncated or corrupt."
          [ "${r_ok:-0}" = "1" ] || die "Repacked recovery CPIO archive is truncated or corrupt."
          FSTAB_OK=$(printf '%s\n' "$audit_line" | kv_get fstab_ok)
          MIUI_CONFLICT=$(printf '%s\n' "$audit_line" | kv_get miui_conflict)
          REC_HAS_INIT=$(printf '%s\n' "$audit_line" | kv_get rec_has_init)
          KO_COUNT=$(printf '%s\n' "$audit_line" | kv_get ko_count)
          MISSING_LOAD_MODS=$(printf '%s\n' "$audit_line" | kv_get missing_load_mods)
          VERMAGIC=$(printf '%s\n' "$audit_line" | kv_get vermagic)
          [ -n "$VERMAGIC" ] || VERMAGIC="unknown"
        fi
      fi
    fi
  fi
fi

# Honest boot readiness verdict (HIGH / MEDIUM / LOW)
LOW_REASONS=""
MED_REASONS=""
add_low() { if [ -z "$LOW_REASONS" ]; then LOW_REASONS="$1"; else LOW_REASONS="${LOW_REASONS}; $1"; fi; }
add_med() { if [ -z "$MED_REASONS" ]; then MED_REASONS="$1"; else MED_REASONS="${MED_REASONS}; $1"; fi; }

if [ "$KZSTD" = "no" ] && { [ "${final_rec_codec:-}" = "zstd" ] || [ "${final_plat_codec:-}" = "zstd" ]; }; then
  add_low "kernel lacks CONFIG_RD_ZSTD=y for zstd ramdisk"
fi
if [ "$AUDIT_DONE" -eq 1 ]; then
  [ "${MIUI_CONFLICT:-0}" = "1" ] && add_low "conflicting HyperOS recovery files remain in platform"
  [ "${FSTAB_OK:-1}" = "0" ] && add_low "fstab.mt6899 missing from platform"
  [ "${REC_HAS_INIT:-1}" = "0" ] && add_low "recovery fragment missing init/recovery binary"
  [ "${MISSING_LOAD_MODS:-0}" -gt 0 ] 2>/dev/null && add_med "${MISSING_LOAD_MODS} module(s) listed in modules.load.recovery missing"
  dev_prop=$(getprop ro.product.device 2>/dev/null | tr -d '\r\n ')
  case "$dev_prop" in
    rodin*)
      if [ "$VERMAGIC" != "unknown" ]; then
        uname_r=$(uname -r 2>/dev/null | tr -d '\r\n ')
        if [ -n "$uname_r" ] && [ "$VERMAGIC" != "$uname_r" ]; then
          add_low "vermagic mismatch (image=${VERMAGIC}, device=${uname_r})"
        fi
      fi
      ;;
  esac
else
  add_med "deep CPIO audit skipped (install python3 + zstd + lz4)"
fi

if [ -n "$rd_bytes" ] && [ "$rd_bytes" -gt "$WARN_RAMDISK_BYTES" ] 2>/dev/null; then
  add_low "ramdisk $(format_mib "$rd_bytes") > 52 MiB"
elif [ -n "$rd_bytes" ] && [ "$rd_bytes" -gt "$MED_RAMDISK_BYTES" ] 2>/dev/null; then
  add_med "ramdisk $(format_mib "$rd_bytes") (48-52 MiB)"
fi
if [ "$LK_TOTAL_BYTES" -gt "$WARN_LK_TOTAL_BYTES" ] 2>/dev/null; then
  add_low "combined LK ramdisk $(format_mib "$LK_TOTAL_BYTES") > 56 MiB"
fi
if [ "$KZSTD" = "unknown" ] && { [ "${final_rec_codec:-}" = "zstd" ] || [ "${final_plat_codec:-}" = "zstd" ]; }; then
  add_med "kernel CONFIG_RD_ZSTD could not be verified"
fi

if [ -n "$LOW_REASONS" ]; then
  READINESS="LOW"
  READINESS_COLOR="$C_RED"
  READINESS_DETAIL="$LOW_REASONS"
elif [ -n "$MED_REASONS" ]; then
  READINESS="MEDIUM"
  READINESS_COLOR="$C_YELLOW"
  READINESS_DETAIL="$MED_REASONS"
else
  READINESS="HIGH"
  READINESS_COLOR="$C_GREEN"
  READINESS_DETAIL="all silent integrity checks passed"
fi

out_sha=$(file_sha256 "$OUT_IMG")

say ""
say "${C_GREEN}================================================${C_RESET}"
ok "Ready-to-flash image saved:"
say "   ${C_BOLD}${OUT_IMG}${C_RESET}"
say "   Size:      ${out_sz} bytes"
say "   SHA-256:   ${out_sha}"
say "   Readiness: ${READINESS_COLOR}${READINESS}${C_RESET} (${READINESS_DETAIL})"
if [ "$AUDIT_DONE" -eq 1 ]; then
  say "   Audited:   modules=${KO_COUNT:-0}, vermagic=${VERMAGIC}, fstab=ok"
fi
if [ "$LK_TOTAL_BYTES" -gt 0 ]; then
  say "   LK total:  $(format_mib "$LK_TOTAL_BYTES") (vendor_boot ramdisk + init_boot ramdisk)"
fi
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
