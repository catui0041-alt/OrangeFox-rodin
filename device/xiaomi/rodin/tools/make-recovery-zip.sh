#!/usr/bin/env bash
# make-recovery-zip.sh — Build an unsigned recovery-flashable ZIP (OTG / sideload)
# for OrangeFox or PBRP on Xiaomi rodin (POCO X7 Pro / Redmi Turbo 4).
#
# Usage:
#   bash make-recovery-zip.sh <vendor_boot.img> <output.zip>
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "usage: $0 <vendor_boot.img> <output.zip>" >&2
    exit 2
fi

IMG_IN="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
ZIP_OUT="$2"
EXPECTED_SIZE=67108864

[[ -f "${IMG_IN}" ]] || { echo "error: missing image: ${IMG_IN}" >&2; exit 1; }
IMG_SIZE="$(stat -c %s "${IMG_IN}")"
[[ "${IMG_SIZE}" -eq "${EXPECTED_SIZE}" ]] || {
    echo "error: image size is ${IMG_SIZE}, expected ${EXPECTED_SIZE}" >&2
    exit 1
}

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

mkdir -p "${WORK}/META-INF/com/google/android" "${WORK}/images"

cat > "${WORK}/META-INF/com/google/android/update-binary" <<'EOF'
#!/sbin/sh
# Recovery-flashable vendor_boot installer for Xiaomi rodin (MT6899)
# Flashes images/vendor_boot.img to both vendor_boot_a and vendor_boot_b.

OUTFD="$2"
ZIPFILE="$3"
EXPECTED_SIZE=67108864
TMP_IMG="/tmp/rodin_vendor_boot.img"

ui_print() {
    while [ $# -gt 0 ]; do
        echo "ui_print $1" >> "/proc/self/fd/${OUTFD}"
        echo "ui_print" >> "/proc/self/fd/${OUTFD}"
        shift
    done
}

abort() {
    ui_print "ERROR: $1"
    rm -f "${TMP_IMG}" 2>/dev/null || true
    exit 1
}

DEV="$(getprop ro.product.device 2>/dev/null)"
[ -n "${DEV}" ] || DEV="$(getprop ro.product.vendor.device 2>/dev/null)"
ui_print "Your device: ${DEV:-unknown}"
case "${DEV}" in
    rodin|rodin_global|rodin_in|rodin_cn) ;;
    *) abort "Compatible devices: rodin (got '${DEV:-unknown}')" ;;
esac

ui_print "Extracting vendor_boot.img..."
rm -f "${TMP_IMG}" 2>/dev/null || true
unzip -p "${ZIPFILE}" "images/vendor_boot.img" > "${TMP_IMG}" || abort "Failed to extract images/vendor_boot.img"

SZ="$(wc -c < "${TMP_IMG}" 2>/dev/null | tr -d ' \t\r\n')"
[ "${SZ}" = "${EXPECTED_SIZE}" ] || abort "Unexpected image size: ${SZ} bytes (expected ${EXPECTED_SIZE})"

WANT_SHA="$(sha256sum "${TMP_IMG}" | awk '{print $1}')"

flash_slot() {
    SLOT_DEV="$1"
    [ -e "${SLOT_DEV}" ] || abort "Partition not found: ${SLOT_DEV}"
    REAL_DEV="$(readlink -f "${SLOT_DEV}" 2>/dev/null || echo "${SLOT_DEV}")"
    blockdev --setrw "${REAL_DEV}" 2>/dev/null || true
    ui_print "Flashing ${SLOT_DEV} (${REAL_DEV})..."
    if ! dd if="${TMP_IMG}" of="${REAL_DEV}" bs=4096 conv=fsync 2>/dev/null; then
        dd if="${TMP_IMG}" of="${REAL_DEV}" bs=4096 || abort "Failed writing ${REAL_DEV}"
    fi
    sync
    blockdev --flushbufs "${REAL_DEV}" 2>/dev/null || true
    GOT_SHA="$(dd if="${REAL_DEV}" bs=4096 count=16384 2>/dev/null | sha256sum | awk '{print $1}')"
    if [ -n "${WANT_SHA}" ] && [ "${GOT_SHA}" != "${WANT_SHA}" ]; then
        abort "SHA-256 mismatch on ${SLOT_DEV}! expected=${WANT_SHA} got=${GOT_SHA}"
    fi
    ui_print "  OK: ${SLOT_DEV} verified"
}

ui_print "Flashing vendor_boot to slots A and B..."
flash_slot "/dev/block/by-name/vendor_boot_a"
flash_slot "/dev/block/by-name/vendor_boot_b"

rm -f "${TMP_IMG}" 2>/dev/null || true
ui_print "Done! Reboot to recovery to enter OrangeFox."
exit 0
EOF

chmod 755 "${WORK}/META-INF/com/google/android/update-binary"

cat > "${WORK}/META-INF/com/google/android/updater-script" <<'EOF'
#MAGISK
# Flashed via META-INF/com/google/android/update-binary (shell installer).
EOF

cp -f "${IMG_IN}" "${WORK}/images/vendor_boot.img"

rm -f "${ZIP_OUT}"
mkdir -p "$(dirname "${ZIP_OUT}")"
python3 - "${WORK}" "${ZIP_OUT}" <<'PY'
import sys, zipfile
from pathlib import Path

work = Path(sys.argv[1])
zip_out = Path(sys.argv[2])
entries = [
    ("META-INF/com/google/android/update-binary", work / "META-INF/com/google/android/update-binary", 0o100755),
    ("META-INF/com/google/android/updater-script", work / "META-INF/com/google/android/updater-script", 0o100644),
    ("images/vendor_boot.img", work / "images/vendor_boot.img", 0o100644),
]
with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
    for arcname, src, mode in entries:
        info = zipfile.ZipInfo(arcname)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.create_system = 3  # Unix
        info.external_attr = mode << 16
        zf.writestr(info, src.read_bytes())
PY

unzip -t "${ZIP_OUT}" >/dev/null
echo "OK: built ${ZIP_OUT} ($(stat -c %s "${ZIP_OUT}") bytes)"
sha256sum "${ZIP_OUT}"
