#!/usr/bin/env bash
#
# make-orangefox-vendor-boot.sh — assemble an OrangeFox vendor_boot for rodin.
#
# This is the OrangeFox-shaped counterpart of make-vendor-boot.sh. It takes the
# recovery root produced by a fox_16.0 build and keeps the three things that
# must not be regenerated:
#
#   * the stock Global OS3.0.302.0.WOJMIXM platform fragment
#     (prebuilt/vendor_ramdisk00, every file preserved; recompressed to zstd
#     only to fit the partition)
#   * the stock board DTB and its MediaTek wrapper
#     (prebuilt/dtb/mt6899-rodin.dtb.mtk-wrapped, copied and patched only to
#     remove mediatek,usb-offload from xHCI so recovery USB/ADB can enumerate;
#     the stock prebuilt file is never modified)
#   * an unsigned AVB hash footer with the stock vendor_boot fingerprint
#
# The recovery fragment is the only new payload. It is packed with LZ4 legacy,
# the same codec the stock recovery fragment uses.
#
# The script never edits the Android build's recovery root: it copies it to a
# disposable directory, removes only build-debug manifests, checks the
# essentials and the forbidden first-stage name, then packs. All outputs are
# verified and published only after every check passes.
#
# Usage (from the root of the fox_16.0 source tree, after lunch):
#   device/xiaomi/rodin/tools/make-orangefox-vendor-boot.sh [--out-dir DIR]
#                                                           [--recovery-root DIR]
#                                                           [--no-avb]
#                                                           [--keep-work]
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEVICE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
TOP_DIR="$(cd "${DEVICE_DIR}/../../.." && pwd)"

PARTITION_SIZE=67108864
# avbtool refuses an image that already fills the partition: for a 4096-byte
# page the largest signed image is 67039232 bytes. Keep the same measured
# reserve make-vendor-boot.sh uses.
AVB_FOOTER_RESERVE=69632
ALIGNMENT_RESERVE=$((16 * 1024))
# Protective guard, not a hardware boundary. The stock platform is 29.2 MiB as
# LZ4 and about 17 MiB as zstd; this leaves room for the OrangeFox fragment.
COMBINED_RAMDISK_LIMIT=62000000

OUT="${OUT_DIR:-${TOP_DIR}/out}"
PRODUCT_OUT="${ANDROID_PRODUCT_OUT:-${OUT}/target/product/rodin}"
RECOVERY_ROOT="${RECOVERY_ROOT:-${PRODUCT_OUT}/recovery/root}"
STOCK_IMAGE="${DEVICE_DIR}/prebuilt/vendor_boot_stock.img"
PLATFORM_RAMDISK="${DEVICE_DIR}/prebuilt/vendor_ramdisk00"
DTB="${DEVICE_DIR}/prebuilt/dtb/mt6899-rodin.dtb.mtk-wrapped"
OUT_DIR_IMAGES="${PRODUCT_OUT}"
SIGN=1
STRIP_AVB_FSTAB=0
BOTH_AVB=0
KEEP_WORK=0
SKIP_ELF_VERIFY=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --out-dir) OUT_DIR_IMAGES="$2"; shift 2 ;;
        --recovery-root) RECOVERY_ROOT="$2"; shift 2 ;;
        --no-avb) SIGN=0; shift ;;
        --strip-avb-fstab) STRIP_AVB_FSTAB=1; shift ;;
        --both-avb) BOTH_AVB=1; shift ;;
        --keep-work) KEEP_WORK=1; shift ;;
        --skip-elf-verify) SKIP_ELF_VERIFY=1; shift ;;
        -h|--help) sed -n '2,36p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

die() { echo "error: $*" >&2; exit 1; }

# ---------------------------------------------------------------- preflight
[[ -d "${RECOVERY_ROOT}" ]] || die "no recovery root at ${RECOVERY_ROOT}.
  Build the OrangeFox product first:
    . build/envsetup.sh && lunch twrp_rodin-bp2a-eng && mka recoveryimage vendorbootimage
  or pass --recovery-root DIR."

for f in "${STOCK_IMAGE}" "${PLATFORM_RAMDISK}" "${DTB}"; do
    [[ -f "${f}" ]] || die "missing ${f}. Run tools/extract-prebuilts.sh first."
done

HOST_BIN="${OUT}/host/linux-x86/bin"
MKBOOTFS="${HOST_BIN}/mkbootfs"
AVBTOOL="${HOST_BIN}/avbtool"
[[ -x "${MKBOOTFS}" ]] || die "missing ${MKBOOTFS}; build the host tools first (mka mkbootfs)"
command -v lz4 >/dev/null 2>&1 || die "lz4 is required"
command -v zstd >/dev/null 2>&1 || die "zstd is required"
command -v cpio >/dev/null 2>&1 || die "cpio is required"
if [[ "${SIGN}" == "1" || "${BOTH_AVB}" == "1" ]]; then
    [[ -x "${AVBTOOL}" ]] || die "missing ${AVBTOOL}; build avbtool first (mka avbtool)"
fi

WORK="$(mktemp -d)"
if [[ "${KEEP_WORK}" == "1" ]]; then
    echo "== work directory kept at ${WORK}"
else
    trap 'rm -rf "${WORK}"' EXIT
fi
mkdir -p "${WORK}/images"

# Patch a disposable copy of the stock wrapped DTB. The stock prebuilt stays
# untouched; vendor_boot_tool.py receives the patched wrapper verbatim.
PATCHED_DTB="${WORK}/mt6899-rodin.usb-offload-removed.dtb.mtk-wrapped"
echo "== patching disposable DTB copy (remove mediatek,usb-offload from xHCI)"
python3 "${SCRIPT_DIR}/patch-vendor-boot-dtb.py" "${DTB}" "${PATCHED_DTB}"

# Never touch the build's own recovery root.
cp -a "${RECOVERY_ROOT}" "${WORK}/recovery-root"
ROOT="${WORK}/recovery-root"

# ------------------------------------------------------- recovery payload
# Only build-debug manifests are removed. No binary, font or rc is trimmed in
# this draft: if the fragment is too large, the size check below fails and the
# payload must be reviewed instead of silently shrinking it.
rm -f "${ROOT}/ramdisk-files.txt" "${ROOT}/ramdisk-files.sha256sum"

forbidden=""
for f in first_stage_ramdisk/fstab.mt6899; do
    [[ -e "${ROOT}/${f}" || -L "${ROOT}/${f}" ]] && forbidden="${forbidden} ${f}"
done
if [[ -n "${forbidden}" ]]; then
    die "the recovery fragment carries${forbidden}.
  The recovery cpio is concatenated after the platform cpio, so this file
  replaces the firmware's own first-stage table (mi_ext, the overlay mounts and
  avb_keys) on every boot that loads the fragment. Install it as
  first_stage_ramdisk/fstab.emmc instead (see device.mk)."
fi

# Essentials are the programs the OrangeFox second stage actually executes.
# This is existence/shape checking only; it does not certify runtime behaviour.
essentials="
init
system/bin/init
system/bin/recovery
system/bin/linker64
system/bin/keystore2
system/bin/se_omapi
system/bin/fastbootd
system/lib64/libc.so
system/lib64/libm.so
system/lib64/libdl.so
system/etc/recovery.fstab
system/etc/twrp.flags
system/etc/task_profiles.json
system/etc/vintf/manifest.xml
vendor/etc/vintf/manifest.xml
twres/ui.xml
"
missing=""
for f in ${essentials}; do
    [[ -e "${ROOT}/${f}" || -L "${ROOT}/${f}" ]] || missing="${missing} ${f}"
done
if [[ -z "$(find "${ROOT}" -name 'init.recovery.*.rc' -print -quit)" ]]; then
    missing="${missing} init.recovery.*.rc"
fi
if [[ ! -e "${ROOT}/system/bin/adbd" && ! -e "${ROOT}/system/bin/minadbd" ]]; then
    missing="${missing} system/bin/adbd"
fi
[[ -z "${missing}" ]] || die "the recovery root is missing:${missing}"

modules=0
if [[ -d "${ROOT}/lib/modules" ]]; then
    modules="$(find "${ROOT}/lib/modules" -maxdepth 1 -name '*.ko' -print 2>/dev/null | wc -l | tr -d ' ')"
fi
(( modules <= 7 )) || die "the recovery fragment carries ${modules} modules; expected at most 7"

if [[ -d "${ROOT}/lib/modules" && "${modules}" -gt 0 ]]; then
    echo "== guarding recovery SCP/touch kernel modules by ELF symbol"
    python3 "${SCRIPT_DIR}/prepare_recovery_modules.py" "${ROOT}/lib/modules"
fi

# ------------------------------------------------------- platform fragment
# Verify the stock platform, sanitize duplicate stock-recovery files (including
# system/etc/init/hw/init.rc and misplaced device VINTF manifests) on a
# disposable copy, and verify the merged platform + recovery payload before
# packing. Every normal-boot component and all 244 stock kernel modules stay intact.
echo "== preparing and sanitizing the stock platform fragment"
lz4 -d -f "${PLATFORM_RAMDISK}" "${WORK}/platform-raw.cpio" >/dev/null
python3 - "${SCRIPT_DIR}" "${WORK}/platform-raw.cpio" <<'PY'
import os
import sys
sys.path.insert(0, sys.argv[1])
import vendor_ramdisk as vr

path = sys.argv[2]
data = open(path, "rb").read()
names = {n.removeprefix("./") for n, _m, _o, _s in vr.cpio_entries(data)}
fstab = "first_stage_ramdisk/fstab.mt6899"
if fstab not in names:
    raise SystemExit("error: the stock platform has no %s" % fstab)
if not any(n.startswith("lib/modules/") and n.endswith(".ko") for n in names):
    raise SystemExit("error: the stock platform carries no kernel modules")
modules = sum(1 for n in names if n.startswith("lib/modules/") and n.endswith(".ko"))
if modules != 244:
    raise SystemExit("error: expected 244 stock platform modules, found %d; "
                     "this is not the recorded Global OS3.0.302.0.WOJMIXM platform" % modules)
entry = {n.removeprefix("./"): data[o:o + s] for n, _m, o, s in vr.cpio_entries(data)}
if b"mi_ext" not in entry[fstab]:
    raise SystemExit("error: %s has no mi_ext entry" % fstab)
print("   stock platform verified: 244 modules, %s with mi_ext" % fstab)
PY
python3 "${SCRIPT_DIR}/sanitize_platform_cpio.py" "${WORK}/platform-raw.cpio" "${WORK}/platform.cpio"

echo "== verifying merged OrangeFox payload (VINTF, fstab/flags, ELF symbol closure)"
verify_args=(--platform-cpio "${WORK}/platform.cpio" --recovery-root "${ROOT}")
if [[ "${SKIP_ELF_VERIFY}" == "1" ]]; then
    verify_args+=(--skip-elf)
fi
python3 "${SCRIPT_DIR}/verify_ofox_payload.py" "${verify_args[@]}"

echo "== packing the OrangeFox recovery fragment"
"${MKBOOTFS}" "${ROOT}" | lz4 -l -12 --favor-decSpeed > "${WORK}/recovery.lz4"
RECOVERY_SIZE="$(stat -c %s "${WORK}/recovery.lz4")"
printf '   recovery fragment: %s bytes (LZ4 legacy)\n' "${RECOVERY_SIZE}"

emit_variant() {
    local sign_flag="$1"
    local strip_flag="$2"
    local label="$([[ "${sign_flag}" == "1" ]] && echo ENABLED || echo DISABLED)"
    local cpio_in="${WORK}/platform.cpio"
    local plat_zst="${WORK}/platform-${label}.zst"
    local out_tmp="${WORK}/vendor_boot-${label}.img"

    if [[ "${strip_flag}" == "1" ]]; then
        echo "== stripping first-stage AVB flags for AVB-${label}"
        cpio_in="${WORK}/platform-${label}.cpio"
        python3 "${SCRIPT_DIR}/strip_fstab_avb.py" "${WORK}/platform.cpio" "${cpio_in}"
    fi

    zstd -19 -T1 -q -f "${cpio_in}" -o "${plat_zst}"
    local plat_size
    plat_size="$(stat -c %s "${plat_zst}")"
    printf '   platform fragment (AVB-%s): %s bytes (zstd -19)\n' "${label}" "${plat_size}"

    local combined=$((plat_size + RECOVERY_SIZE))
    printf '   combined vendor ramdisk: %s bytes (limit %s)\n' "${combined}" "${COMBINED_RAMDISK_LIMIT}"
    (( combined < COMBINED_RAMDISK_LIMIT )) || die \
        "platform + recovery ramdisks are ${combined} bytes; exceeds the protective ${COMBINED_RAMDISK_LIMIT}-byte guard. Review the payload instead of shrinking the partition budget."

    local budget=$((PARTITION_SIZE - plat_size - $(stat -c %s "${PATCHED_DTB}") - AVB_FOOTER_RESERVE - ALIGNMENT_RESERVE))
    (( RECOVERY_SIZE <= budget )) || die \
        "the recovery fragment is ${RECOVERY_SIZE} bytes but only ${budget} fit in vendor_boot"

    echo "== repacking vendor_boot (AVB-${label})"
    local args=(--platform "${plat_zst}" --recovery "${WORK}/recovery.lz4" \
                --dtb "${PATCHED_DTB}" --size "${PARTITION_SIZE}" --strip-vbmeta)
    if [[ "${sign_flag}" == "1" ]]; then args+=(--no-pad); fi
    python3 "${SCRIPT_DIR}/vendor_boot_tool.py" rebuild "${STOCK_IMAGE}" "${out_tmp}" "${args[@]}"

    local fingerprint=""
    if [[ "${sign_flag}" == "1" ]]; then
        echo "== adding the unsigned AVB hash footer"
        fingerprint="$(python3 "${SCRIPT_DIR}/vendor_boot_tool.py" avb-prop \
            "${STOCK_IMAGE}" com.android.build.vendor_boot.fingerprint 2>/dev/null || true)"
        [[ -n "${fingerprint}" ]] || die "the stock baseline has no readable vendor_boot fingerprint; refusing a guessed firmware identity"
        printf '   AVB fingerprint: %s\n' "${fingerprint}"
        "${AVBTOOL}" add_hash_footer \
            --image "${out_tmp}" \
            --partition_name vendor_boot \
            --partition_size "${PARTITION_SIZE}" \
            --prop "com.android.build.vendor_boot.fingerprint:${fingerprint}"
    fi

    echo "== verifying the final image (AVB-${label})"
    [[ "$(stat -c %s "${out_tmp}")" -eq "${PARTITION_SIZE}" ]] ||
        die "the final image is not ${PARTITION_SIZE} bytes"
    python3 - "${SCRIPT_DIR}" "${STOCK_IMAGE}" "${out_tmp}" \
        "${WORK}/recovery.lz4" "${plat_zst}" "${fingerprint}" "${PATCHED_DTB}" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import vendor_boot_tool as vbt

stock = vbt.VendorBoot(sys.argv[2])
out = vbt.VendorBoot(sys.argv[3])
recovery = open(sys.argv[4], "rb").read()
platform = open(sys.argv[5], "rb").read()
fingerprint = sys.argv[6]
patched_dtb = open(sys.argv[7], "rb").read()

if out.version != 4 or out.page_size != 4096:
    raise SystemExit("error: unexpected header version/page size")
if [e["type"] for e in out.ramdisks] != [1, 2]:
    raise SystemExit("error: expected platform+recovery fragments, got %r"
                     % [(e["name"], e["type"]) for e in out.ramdisks])
if out.ramdisks[0]["data"] != platform:
    raise SystemExit("error: the packed platform fragment is not the prepared stock blob")
if out.ramdisks[1]["data"] != recovery:
    raise SystemExit("error: the packed recovery fragment is not the packed LZ4 blob")
if out.dtb_blob != patched_dtb:
    raise SystemExit("error: the final DTB/wrapper is not the patched wrapped blob")
if out.dtb_blob == stock.dtb_blob:
    raise SystemExit("error: the USB-offload DTB patch was not applied")
if len(stock.dtb_blob) - len(out.dtb_blob) != 16:
    raise SystemExit("error: unexpected DTB size delta (%d -> %d)"
                     % (len(stock.dtb_blob), len(out.dtb_blob)))
if out.dtb_blob[-64:] != stock.dtb_blob[-64:]:
    raise SystemExit("error: trailing DTB padding changed")
if out.bootconfig_size != stock.bootconfig_size:
    raise SystemExit("error: the bootconfig section changed shape")
if fingerprint:
    got = vbt.avb_property(sys.argv[3], "com.android.build.vendor_boot.fingerprint")
    if got != fingerprint:
        raise SystemExit("error: AVB fingerprint mismatch: %r" % (got,))
print("   fragments: platform=%d bytes, recovery=%d bytes"
      % (len(out.ramdisks[0]["data"]), len(out.ramdisks[1]["data"])))
print("   DTB/wrapper patched (mediatek,usb-offload removed); bootconfig unchanged")
PY

    if [[ "${sign_flag}" == "1" ]]; then
        mkdir -p "${WORK}/verify-${label}"
        cp -f "${out_tmp}" "${WORK}/verify-${label}/vendor_boot.img"
        ( cd "${WORK}/verify-${label}" && "${AVBTOOL}" verify_image --image vendor_boot.img >/dev/null )
        echo "   AVB footer verified"
    fi

    local out_image="${OUT_DIR_IMAGES}/vendor_boot-rodin-orangefox-AVB-${label}.img"
    mkdir -p "$(dirname "${out_image}")"
    cp -f "${out_tmp}" "${out_image}"
    ( cd "$(dirname "${out_image}")" && sha256sum "$(basename "${out_image}")" > "$(basename "${out_image}").sha256" )

    printf '   published: %s (%s bytes)\n' "${out_image}" "$(stat -c %s "${out_image}")"
    printf '   sha256:    %s\n' "$(sha256sum "${out_image}" | cut -d' ' -f1)"
}

if [[ "${BOTH_AVB}" == "1" ]]; then
    emit_variant 1 0
    emit_variant 0 1
    ( cd "${OUT_DIR_IMAGES}" && sha256sum vendor_boot-rodin-orangefox-AVB-ENABLED.img vendor_boot-rodin-orangefox-AVB-DISABLED.img > RODIN-ORANGEFOX-SHA256SUMS.txt )
else
    emit_variant "${SIGN}" "${STRIP_AVB_FSTAB}"
fi

echo
echo "== done"
echo "   experimental output only; no image is hardware-approved by this script"
echo "   known-working matching stock rollback: ${STOCK_IMAGE}"
