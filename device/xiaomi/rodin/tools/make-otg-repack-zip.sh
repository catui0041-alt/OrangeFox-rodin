#!/usr/bin/env bash
# make-otg-repack-zip.sh — Build a slim (~27 MiB) recovery-flashable ZIP
# (OTG / ADB sideload) with NO bundled vendor_boot.img inside.
#
# It bundles only:
#   - META-INF/com/google/android/update-binary  (POSIX /sbin/sh installer)
#   - META-INF/com/google/android/updater-script
#   - tools/rodin_vbpatch                        (static aarch64 binary with --recovery-blob)
#   - recovery.zst (or recovery.lz4)             (OrangeFox/PBRP type-2 ramdisk only)
#
# When flashed from recovery, it dumps the device's current vendor_boot,
# preserves its ROM/kernel platform modules, DTB, bootconfig, and cmdline,
# injects the recovery fragment, verifies SHA-256, and flashes vendor_boot_a/b.
#
# Usage:
#   bash make-otg-repack-zip.sh <recovery.zst|recovery.lz4> <rodin_vbpatch> <output.zip>
set -euo pipefail

if [[ $# -ne 3 ]]; then
    echo "usage: $0 <recovery_blob> <rodin_vbpatch> <output.zip>" >&2
    exit 2
fi

REC_BLOB="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
VBPATCH_BIN="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
ZIP_OUT="$3"

[[ -s "${REC_BLOB}" ]] || { echo "error: missing recovery blob: ${REC_BLOB}" >&2; exit 1; }
[[ -s "${VBPATCH_BIN}" ]] || { echo "error: missing rodin_vbpatch: ${VBPATCH_BIN}" >&2; exit 1; }

REC_NAME="$(basename "${REC_BLOB}")"
case "${REC_NAME}" in
    *.zst|*.lz4) ;;
    *) REC_NAME="recovery.bin" ;;
esac

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

mkdir -p "${WORK}/META-INF/com/google/android" "${WORK}/tools"
cp -f "${REC_BLOB}" "${WORK}/${REC_NAME}"
cp -f "${VBPATCH_BIN}" "${WORK}/tools/rodin_vbpatch"
chmod 755 "${WORK}/tools/rodin_vbpatch"

cat > "${WORK}/META-INF/com/google/android/update-binary" <<EOF
#!/sbin/sh
# On-device custom vendor_boot repack & flash installer for Xiaomi rodin (MT6899)
# No vendor_boot.img is bundled inside this ZIP: it preserves the device's
# installed ROM/kernel platform modules, DTB, bootconfig, and cmdline.

OUTFD="\$2"
ZIPFILE="\$3"
EXPECTED_SIZE=67108864
REC_ENTRY="${REC_NAME}"
WORK="/tmp/rodin_otg_repack"
VBPATCH="\${WORK}/rodin_vbpatch"
REC_FILE="\${WORK}/\${REC_ENTRY}"
CUR_IMG="\${WORK}/cur.img"
NEW_IMG="\${WORK}/new.img"
ACTIVE_IMG="\${WORK}/active_repacked.img"
PATCH_LOG="\${WORK}/vbpatch.log"

ui_print() {
    while [ \$# -gt 0 ]; do
        echo "ui_print \$1" >> "/proc/self/fd/\${OUTFD}"
        echo "ui_print" >> "/proc/self/fd/\${OUTFD}"
        shift
    done
}

abort() {
    ui_print "ERROR: \$1"
    rm -rf "\${WORK}" 2>/dev/null || true
    exit 1
}

DEV="\$(getprop ro.product.device 2>/dev/null)"
[ -n "\${DEV}" ] || DEV="\$(getprop ro.product.vendor.device 2>/dev/null)"
ui_print "Your device: \${DEV:-unknown}"
case "\${DEV}" in
    rodin|rodin_global|rodin_in|rodin_cn) ;;
    *) abort "Compatible devices: rodin (got '\${DEV:-unknown}')" ;;
esac

SLOT="\$(getprop ro.boot.slot_suffix 2>/dev/null | tr -d '\r\n ')"
case "\${SLOT}" in
    _a) OTHER_SLOT="_b" ;;
    _b) OTHER_SLOT="_a" ;;
    *)  SLOT="_a"; OTHER_SLOT="_b" ;;
esac

rm -rf "\${WORK}" 2>/dev/null || true
mkdir -p "\${WORK}" || abort "Failed to create \${WORK}"

ui_print "Extracting repacker and recovery fragment..."
unzip -p "\${ZIPFILE}" "tools/rodin_vbpatch" > "\${VBPATCH}" || abort "Failed to extract tools/rodin_vbpatch"
unzip -p "\${ZIPFILE}" "\${REC_ENTRY}" > "\${REC_FILE}" || abort "Failed to extract \${REC_ENTRY}"
chmod 755 "\${VBPATCH}" || abort "Failed to chmod rodin_vbpatch"

# Warn early if running kernel lacks CONFIG_RD_ZSTD=y and payload is .zst
case "\${REC_ENTRY}" in
    *.zst)
        if [ -r /proc/config.gz ] && command -v gzip >/dev/null 2>&1; then
            if ! gzip -dc /proc/config.gz 2>/dev/null | grep -q '^CONFIG_RD_ZSTD=y'; then
                ui_print "WARN: running kernel config does not show CONFIG_RD_ZSTD=y"
            fi
        fi
        ;;
esac

repack_and_flash_slot() {
    TARGET_SUFFIX="\$1"
    IS_ACTIVE="\$2"
    SLOT_DEV="/dev/block/by-name/vendor_boot\${TARGET_SUFFIX}"
    [ -e "\${SLOT_DEV}" ] || {
        if [ "\${IS_ACTIVE}" = "1" ]; then
            abort "Active partition not found: \${SLOT_DEV}"
        fi
        ui_print "WARN: inactive partition not found: \${SLOT_DEV} (skipped)"
        return 0
    }
    REAL_DEV="\$(readlink -f "\${SLOT_DEV}" 2>/dev/null || echo "\${SLOT_DEV}")"
    SRC_READY=0
    ui_print "Dumping \${SLOT_DEV}..."
    if dd if="\${REAL_DEV}" of="\${CUR_IMG}" bs=4096 2>/dev/null; then
        ui_print "Repacking custom vendor_boot\${TARGET_SUFFIX}..."
        "\${VBPATCH}" "\${CUR_IMG}" "\${REC_FILE}" "\${NEW_IMG}" --recovery-blob > "\${PATCH_LOG}" 2>&1
        RC=\$?
        if [ -f "\${PATCH_LOG}" ]; then
            while IFS= read -r line; do
                [ -n "\${line}" ] && ui_print "  \${line}"
            done < "\${PATCH_LOG}"
        fi
        if [ "\${RC}" -eq 0 ]; then
            OUT_SZ="\$(wc -c < "\${NEW_IMG}" 2>/dev/null | tr -d ' \t\r\n')"
            if [ "\${OUT_SZ}" = "\${EXPECTED_SIZE}" ]; then
                SRC_READY=1
            fi
        fi
    fi

    if [ "\${SRC_READY}" -eq 0 ]; then
        if [ "\${IS_ACTIVE}" = "1" ]; then
            abort "Failed to dump/repack active slot \${SLOT_DEV}; vendor_boot was NOT modified."
        fi
        if [ -s "\${ACTIVE_IMG}" ]; then
            ui_print "WARN: could not repack \${SLOT_DEV} independently; reusing active slot image"
            cp -f "\${ACTIVE_IMG}" "\${NEW_IMG}" || abort "Failed copying active slot fallback image"
        else
            abort "No image available for \${SLOT_DEV}"
        fi
    elif [ "\${IS_ACTIVE}" = "1" ]; then
        cp -f "\${NEW_IMG}" "\${ACTIVE_IMG}" || abort "Failed saving active repacked image"
    fi

    WANT_SHA="\$(sha256sum "\${NEW_IMG}" | awk '{print \$1}')"
    blockdev --setrw "\${REAL_DEV}" 2>/dev/null || true
    ui_print "Flashing \${SLOT_DEV} (\${REAL_DEV})..."
    if ! dd if="\${NEW_IMG}" of="\${REAL_DEV}" bs=4096 conv=fsync 2>/dev/null; then
        dd if="\${NEW_IMG}" of="\${REAL_DEV}" bs=4096 || abort "Failed writing \${REAL_DEV}"
    fi
    sync
    blockdev --flushbufs "\${REAL_DEV}" 2>/dev/null || true
    GOT_SHA="\$(dd if="\${REAL_DEV}" bs=4096 count=16384 2>/dev/null | sha256sum | awk '{print \$1}')"
    if [ -n "\${WANT_SHA}" ] && [ "\${GOT_SHA}" != "\${WANT_SHA}" ]; then
        SAVE_DIR="/sdcard/Download"
        if [ -d "\${SAVE_DIR}" ] && [ -w "\${SAVE_DIR}" ]; then
            cp -f "\${NEW_IMG}" "\${SAVE_DIR}/OrangeFox-rodin-repacked\${TARGET_SUFFIX}.img" 2>/dev/null || true
            ui_print "Saved custom image to \${SAVE_DIR}/OrangeFox-rodin-repacked\${TARGET_SUFFIX}.img"
        fi
        abort "SHA-256 mismatch on \${SLOT_DEV} (UFS write-protect may be active). expected=\${WANT_SHA} got=\${GOT_SHA}"
    fi
    ui_print "  OK: \${SLOT_DEV} verified"
}

ui_print "Repacking and flashing active slot \${SLOT}, then \${OTHER_SLOT}..."
repack_and_flash_slot "\${SLOT}" "1"
repack_and_flash_slot "\${OTHER_SLOT}" "0"

rm -rf "\${WORK}" 2>/dev/null || true
ui_print "Done! Reboot to recovery."
exit 0
EOF
chmod 755 "${WORK}/META-INF/com/google/android/update-binary"

cat > "${WORK}/META-INF/com/google/android/updater-script" <<'EOF'
#MAGISK
# On-device custom vendor_boot repacker & flasher (no bundled vendor_boot.img).
EOF

rm -f "${ZIP_OUT}"
mkdir -p "$(dirname "${ZIP_OUT}")"
python3 - "${WORK}" "${REC_NAME}" "${ZIP_OUT}" <<'PY'
import sys, zipfile
from pathlib import Path

work = Path(sys.argv[1])
rec_name = sys.argv[2]
zip_out = Path(sys.argv[3])
entries = [
    ("META-INF/com/google/android/update-binary", work / "META-INF/com/google/android/update-binary", 0o100755, zipfile.ZIP_DEFLATED),
    ("META-INF/com/google/android/updater-script", work / "META-INF/com/google/android/updater-script", 0o100644, zipfile.ZIP_DEFLATED),
    ("tools/rodin_vbpatch", work / "tools/rodin_vbpatch", 0o100755, zipfile.ZIP_DEFLATED),
    (rec_name, work / rec_name, 0o100644, zipfile.ZIP_STORED),
]
with zipfile.ZipFile(zip_out, "w") as zf:
    for arcname, src, mode, comp in entries:
        info = zipfile.ZipInfo(arcname)
        info.compress_type = comp
        info.create_system = 3
        info.external_attr = mode << 16
        zf.writestr(info, src.read_bytes())
PY

unzip -t "${ZIP_OUT}" >/dev/null
echo "OK: built slim OTG repack ZIP ${ZIP_OUT} ($(stat -c %s "${ZIP_OUT}") bytes)"
sha256sum "${ZIP_OUT}"
