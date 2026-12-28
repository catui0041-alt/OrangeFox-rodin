#!/usr/bin/env bash
#
# make-orangefox-vendor-boot.sh — assemble an OrangeFox vendor_boot for rodin.
#
# This is the OrangeFox-shaped counterpart of make-vendor-boot.sh. It takes the
# recovery root produced by a fox_16.0 build and keeps the pieces that must not
# be regenerated for each firmware profile:
#
#   * the stock platform fragment belonging to the selected profile
#     (OS3 Global/China 244 modules, OS4 Global/China 247 modules, AOSP/Halcyon
#     platforms kept as shipped with LZ4 legacy; every normal first-stage file
#     preserved)
#   * the stock board DTB and its MediaTek wrapper from that profile's stock
#     image, copied and patched only to remove mediatek,usb-offload from xHCI so
#     recovery USB/ADB can enumerate; committed stock files are never modified
#   * an unsigned AVB hash footer carrying the selected stock image's own
#     vendor_boot fingerprint (never derived from product build properties)
#
# Profiles are declared in prebuilt/vendor_boot_profiles.json and validated by
# tools/vendor_boot_profiles.py. Each profile pins its own stock image SHA-256,
# platform CPIO SHA-256, module count/vermagic and stock AVB fingerprint, so
# Global and China, OS3 and OS4, and AOSP inputs can never be mixed.
#
# The recovery fragment is the only new payload. It is packed with LZ4 legacy,
# the same codec the stock recovery fragment uses.
#
# The script never edits the Android build's recovery root: it copies it to a
# disposable directory, removes only build-debug manifests, checks the
# essentials and forbidden first-stage names, then packs. Every output is
# verified against its profile and only published after every check passes.
# No image is hardware-approved by this script.
#
# Usage (from the root of the fox_16.0 source tree, after lunch):
#   device/xiaomi/rodin/tools/make-orangefox-vendor-boot.sh [--profile NAME|all]
#                                                           [--out-dir DIR]
#                                                           [--recovery-root DIR]
#                                                           [--no-avb]
#                                                           [--strip-avb-fstab]
#                                                           [--both-avb]
#                                                           [--keep-work]
#                                                           [--skip-elf-verify]
#
# Default profile: hos (unified HyperOS 3/4 Global & CN, GKI 6.6 baseline).
# Outputs per profile: OrangeFox-rodin-<file_tag>-AVB-{ENABLED,DISABLED}.img
# (for example OrangeFox-rodin-HyperOS-AVB-ENABLED.img),
# per-image .sha256, RODIN-ORANGEFOX-SHA256SUMS.txt,
# RODIN-ORANGEFOX-OUTPUTS.tsv and RODIN-ORANGEFOX-BUILD.md.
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
# Protective guard, not a hardware boundary. The stock platform is ~17-18 MiB
# as zstd; this leaves room for the OrangeFox fragment.
COMBINED_RAMDISK_LIMIT=62000000

OUT="${OUT_DIR:-${TOP_DIR}/out}"
PRODUCT_OUT="${ANDROID_PRODUCT_OUT:-${OUT}/target/product/rodin}"
RECOVERY_ROOT="${RECOVERY_ROOT:-${PRODUCT_OUT}/recovery/root}"
OUT_DIR_IMAGES="${PRODUCT_OUT}"
PROFILE_SELECTION="hos"
SIGN=1
STRIP_AVB_FSTAB=0
BOTH_AVB=0
KEEP_WORK=0
SKIP_ELF_VERIFY=0

usage() {
    awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --profile) PROFILE_SELECTION="$2"; shift 2 ;;
        --out-dir) OUT_DIR_IMAGES="$2"; shift 2 ;;
        --recovery-root) RECOVERY_ROOT="$2"; shift 2 ;;
        --no-avb) SIGN=0; shift ;;
        --strip-avb-fstab) STRIP_AVB_FSTAB=1; shift ;;
        --both-avb) BOTH_AVB=1; shift ;;
        --keep-work) KEEP_WORK=1; shift ;;
        --skip-elf-verify) SKIP_ELF_VERIFY=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

die() { echo "error: $*" >&2; exit 1; }

PROFILES_TOOL="${SCRIPT_DIR}/vendor_boot_profiles.py"
[[ -f "${PROFILES_TOOL}" ]] || die "missing ${PROFILES_TOOL}"
[[ -f "${DEVICE_DIR}/prebuilt/vendor_boot_profiles.json" ]] || \
    die "missing ${DEVICE_DIR}/prebuilt/vendor_boot_profiles.json"

# ---------------------------------------------------------------- preflight
[[ -d "${RECOVERY_ROOT}" ]] || die "no recovery root at ${RECOVERY_ROOT}.
  Build the OrangeFox product first:
    . build/envsetup.sh && lunch twrp_rodin-bp2a-eng && mka recoveryimage vendorbootimage
  or pass --recovery-root DIR."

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
mkdir -p "${WORK}/images" "${WORK}/profiles" "${OUT_DIR_IMAGES}"

# Resolve the selected profiles from the committed manifest. The helper checks
# that every committed input exists and skips optional profiles whose imported
# inputs are absent (with an explicit notice on stderr).
echo "== resolving profiles (${PROFILE_SELECTION})"
python3 "${PROFILES_TOOL}" list-profiles --selection "${PROFILE_SELECTION}" \
    > "${WORK}/selected-profiles.txt" \
    || die "profile selection failed for '${PROFILE_SELECTION}'"
mapfile -t SELECTED_PROFILES < "${WORK}/selected-profiles.txt"
(( ${#SELECTED_PROFILES[@]} > 0 )) || die "no profiles selected for '${PROFILE_SELECTION}'"
printf '   selected: %s\n' "${SELECTED_PROFILES[*]}"

# Never touch the build's own recovery root.
cp -a "${RECOVERY_ROOT}" "${WORK}/recovery-root"
ROOT="${WORK}/recovery-root"

# ------------------------------------------------------- recovery payload
# Only build-debug manifests are removed. No binary, font or rc is trimmed in
# this draft: if the fragment is too large, the size check below fails and the
# payload must be reviewed instead of silently shrinking it.
rm -f "${ROOT}/ramdisk-files.txt" "${ROOT}/ramdisk-files.sha256sum"

forbidden=""
for f in first_stage_ramdisk/fstab.mt6899 first_stage_ramdisk/system/etc/fstab.mt6899; do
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

# Isolate fallback recovery modules under /lib/modules/rodin-fallback/ so the
# recovery ramdisk never overwrites a ROM/kernel's own flat /lib/modules/*.ko.
if [[ -d "${ROOT}/lib/modules" ]]; then
    shopt -s nullglob
    flat_kos=( "${ROOT}/lib/modules"/*.ko )
    shopt -u nullglob
    if (( ${#flat_kos[@]} > 0 )); then
        mkdir -p "${ROOT}/lib/modules/rodin-fallback"
        mv -f "${flat_kos[@]}" "${ROOT}/lib/modules/rodin-fallback/"
    fi
fi

modules=0
if [[ -d "${ROOT}/lib/modules/rodin-fallback" ]]; then
    modules="$(find "${ROOT}/lib/modules/rodin-fallback" -maxdepth 1 -name '*.ko' -print 2>/dev/null | wc -l | tr -d ' ')"
fi
(( modules <= 7 )) || die "the recovery fragment carries ${modules} modules; expected at most 7"

if [[ -d "${ROOT}/lib/modules/rodin-fallback" && "${modules}" -gt 0 ]]; then
    echo "== guarding recovery SCP/touch kernel modules by ELF symbol"
    python3 "${SCRIPT_DIR}/prepare_recovery_modules.py" "${ROOT}/lib/modules/rodin-fallback"
fi

echo "== packing the OrangeFox recovery fragment (zstd -19)"
"${MKBOOTFS}" "${ROOT}" | zstd -19 -T1 -q -f -o "${WORK}/recovery.zst"
RECOVERY_SIZE="$(stat -c %s "${WORK}/recovery.zst")"
printf '   recovery fragment: %s bytes (zstd -19)\n' "${RECOVERY_SIZE}"

: > "${WORK}/outputs.tsv"
PUBLISHED=()

emit_variant() {
    local sign_flag="$1"
    local strip_flag="$2"
    local label="$([[ "${sign_flag}" == "1" ]] && echo ENABLED || echo DISABLED)"
    local cpio_in="${P_SANITIZED_CPIO}"
    local plat_blob
    local plat_codec
    local out_tmp="${WORK}/vendor_boot-${PID}-${label}.img"

    if [[ "${strip_flag}" == "1" ]]; then
        echo "== ${PID}: stripping first-stage AVB flags for AVB-${label}"
        cpio_in="${WORK}/platform-${PID}-${label}.cpio"
        python3 "${SCRIPT_DIR}/strip_fstab_avb.py" "${P_SANITIZED_CPIO}" "${cpio_in}" \
            || die "${PID}: failed to strip first-stage AVB flags"
    fi

    if [[ "${P_KIND}" == "aosp" ]]; then
        plat_blob="${WORK}/platform-${PID}-${label}.lz4"
        plat_codec="LZ4 legacy"
        lz4 -l -12 --favor-decSpeed -f "${cpio_in}" "${plat_blob}" >/dev/null
    else
        plat_blob="${WORK}/platform-${PID}-${label}.zst"
        plat_codec="zstd -19"
        zstd -19 -T1 -q -f "${cpio_in}" -o "${plat_blob}"
    fi
    local plat_size
    plat_size="$(stat -c %s "${plat_blob}")"
    printf '   platform fragment (AVB-%s): %s bytes (%s)\n' "${label}" "${plat_size}" "${plat_codec}"

    local combined=$((plat_size + RECOVERY_SIZE))
    printf '   combined vendor ramdisk: %s bytes (limit %s)\n' "${combined}" "${COMBINED_RAMDISK_LIMIT}"
    (( combined < COMBINED_RAMDISK_LIMIT )) || die \
        "platform + recovery ramdisks are ${combined} bytes; exceeds the protective ${COMBINED_RAMDISK_LIMIT}-byte guard. Review the payload instead of shrinking the partition budget."

    local dtb_size
    dtb_size="$(stat -c %s "${P_DTB}")"
    local budget=$((PARTITION_SIZE - plat_size - dtb_size - AVB_FOOTER_RESERVE - ALIGNMENT_RESERVE))
    (( RECOVERY_SIZE <= budget )) || die \
        "the recovery fragment is ${RECOVERY_SIZE} bytes but only ${budget} fit in vendor_boot for ${PID}"

    echo "== ${PID}: repacking vendor_boot (AVB-${label})"
    local args=(--platform "${plat_blob}" --recovery "${WORK}/recovery.zst" \
                --dtb "${P_DTB}" --size "${PARTITION_SIZE}" --strip-vbmeta)
    if [[ "${sign_flag}" == "1" ]]; then args+=(--no-pad); fi
    if [[ "${P_BOOTCONFIG_BYTES}" -gt 0 ]]; then
        args+=(--bootconfig "${P_BOOTCONFIG}")
    fi
    python3 "${SCRIPT_DIR}/vendor_boot_tool.py" rebuild "${P_STOCK}" "${out_tmp}" "${args[@]}" \
        || die "${PID}: vendor_boot rebuild failed"

    local fingerprint="${P_STOCK_FP}"
    if [[ "${sign_flag}" == "1" ]]; then
        echo "== ${PID}: adding the unsigned AVB hash footer"
        local footer_fp
        footer_fp="$(python3 "${SCRIPT_DIR}/vendor_boot_tool.py" avb-prop \
            "${P_STOCK}" com.android.build.vendor_boot.fingerprint 2>/dev/null || true)"
        [[ -n "${footer_fp}" ]] || die "${PID}: stock baseline has no readable vendor_boot fingerprint; refusing a guessed firmware identity"
        [[ "${footer_fp}" == "${P_STOCK_FP}" ]] || die "${PID}: stock footer fingerprint drifted"
        printf '   AVB fingerprint: %s\n' "${footer_fp}"
        "${AVBTOOL}" add_hash_footer \
            --image "${out_tmp}" \
            --partition_name vendor_boot \
            --partition_size "${PARTITION_SIZE}" \
            --prop "com.android.build.vendor_boot.fingerprint:${footer_fp}" \
            || die "${PID}: avbtool add_hash_footer failed"
    fi

    echo "== ${PID}: verifying the final image (AVB-${label})"
    [[ "$(stat -c %s "${out_tmp}")" -eq "${PARTITION_SIZE}" ]] ||
        die "the final image is not ${PARTITION_SIZE} bytes"

    local verify_args=(--profile "${PID}" --image "${out_tmp}" --variant "${label}")
    if [[ "${strip_flag}" == "1" ]]; then
        verify_args+=(--strip-avb-fstab)
    else
        verify_args+=(--no-strip-avb-fstab)
    fi
    python3 "${PROFILES_TOOL}" verify-image "${verify_args[@]}" >/dev/null \
        || die "${PID}: profile verification failed for AVB-${label}"

    if [[ "${sign_flag}" == "1" ]]; then
        mkdir -p "${WORK}/verify-${PID}-${label}"
        cp -f "${out_tmp}" "${WORK}/verify-${PID}-${label}/vendor_boot.img"
        ( cd "${WORK}/verify-${PID}-${label}" && "${AVBTOOL}" verify_image --image vendor_boot.img >/dev/null ) \
            || die "${PID}: avbtool verify_image failed for AVB-${label}"
        echo "   AVB footer verified"
    fi

    local image_basename="OrangeFox-rodin-${P_FILE_TAG}-AVB-${label}.img"
    local out_image="${OUT_DIR_IMAGES}/${image_basename}"
    cp -f "${out_tmp}" "${out_image}"
    ( cd "${OUT_DIR_IMAGES}" && sha256sum "${image_basename}" > "${image_basename}.sha256" )
    local out_sha
    out_sha="$(sha256sum "${out_image}" | cut -d' ' -f1)"

    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "${PID}" "${label}" "${image_basename}" "${out_sha}" \
        "${P_STOCK_SOURCE}" "${P_STOCK_SHA}" "${P_STOCK_FP}" \
        "${P_PLATFORM_SOURCE}" "${P_PLATFORM_SHA}" "${P_MODULES}" \
        "${P_VERMAGIC}" "${P_BOOTCONFIG_BYTES}" "${strip_flag}" \
        >> "${WORK}/outputs.tsv"
    PUBLISHED+=("${image_basename}")

    printf '   published: %s (%s bytes)\n' "${out_image}" "$(stat -c %s "${out_image}")"
    printf '   sha256:    %s\n' "${out_sha}"
}

# ------------------------------------------------------------ profile loop
for pid in "${SELECTED_PROFILES[@]}"; do
    PID="${pid}"
    echo
    echo "================================================================"
    echo "== profile ${PID}: validating pinned stock/profile inputs"
    echo "================================================================"
    python3 "${PROFILES_TOOL}" prepare --profile "${PID}" --work-dir "${WORK}/profiles" \
        > "${WORK}/prepared-${PID}.json" \
        || die "profile ${PID} failed input validation"

    mapfile -t pfields < <(python3 - "${WORK}/prepared-${PID}.json" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
order = (
    "id", "title", "os", "os_version", "region", "kind", "file_tag",
    "stock_path", "stock_source", "stock_source_encoding", "stock_sha256",
    "stock_fingerprint", "platform_cpio_path", "platform_source",
    "platform_cpio_sha256", "platform_encoding", "module_count",
    "module_vermagic", "dtb_patched_path", "stock_dtb_sha256",
    "bootconfig_path", "bootconfig_source", "bootconfig_bytes",
    "avb_fingerprint",
)
for key in order:
    value = data.get(key, "")
    if value is None:
        value = ""
    text = str(value).replace("\t", " ").replace("\n", " ")
    print(text)
PY
)
    (( ${#pfields[@]} == 24 )) || die "${PID}: malformed prepared profile data"

    PID="${pfields[0]}"
    P_TITLE="${pfields[1]}"
    P_OS="${pfields[2]}"
    P_OS_VERSION="${pfields[3]}"
    P_REGION="${pfields[4]}"
    P_KIND="${pfields[5]}"
    P_FILE_TAG="${pfields[6]}"
    P_STOCK="${pfields[7]}"
    P_STOCK_SOURCE="${pfields[8]}"
    P_STOCK_SOURCE_ENCODING="${pfields[9]}"
    P_STOCK_SHA="${pfields[10]}"
    P_STOCK_FP="${pfields[11]}"
    P_PLATFORM_CPIO="${pfields[12]}"
    P_PLATFORM_SOURCE="${pfields[13]}"
    P_PLATFORM_SHA="${pfields[14]}"
    P_PLATFORM_ENCODING="${pfields[15]}"
    P_MODULES="${pfields[16]}"
    P_VERMAGIC="${pfields[17]}"
    P_DTB="${pfields[18]}"
    P_STOCK_DTB_SHA="${pfields[19]}"
    P_BOOTCONFIG="${pfields[20]}"
    P_BOOTCONFIG_SOURCE="${pfields[21]}"
    P_BOOTCONFIG_BYTES="${pfields[22]}"
    P_STOCK_AVB_FP="${pfields[23]}"

    printf '   %s (%s) — %s (%s, %s, %s)\n' "${PID}" "${P_FILE_TAG}" "${P_TITLE}" "${P_OS}" "${P_REGION}" "${P_KIND}"
    printf '   stock: %s sha256 %s\n' "${P_STOCK_SOURCE}" "${P_STOCK_SHA}"
    printf '   platform: %s cpio %s (%s modules, vermagic %s)\n' \
        "${P_PLATFORM_SOURCE}" "${P_PLATFORM_SHA}" "${P_MODULES}" "${P_VERMAGIC}"
    printf '   stock AVB fingerprint: %s\n' "${P_STOCK_AVB_FP}"
    printf '   stock DTB sha256: %s\n' "${P_STOCK_DTB_SHA}"

    P_SANITIZED_CPIO="${WORK}/platform-${PID}.cpio"
    if [[ "${P_KIND}" == "hos" ]]; then
        echo "== ${PID}: sanitizing stock platform CPIO (${P_MODULES} modules)"
        python3 "${SCRIPT_DIR}/sanitize_platform_cpio.py" \
            --expected-modules "${P_MODULES}" "${P_PLATFORM_CPIO}" "${P_SANITIZED_CPIO}" \
            || die "${PID}: platform sanitization failed"
    elif [[ "${P_KIND}" == "universal" ]]; then
        echo "== ${PID}: universal multi-kernel platform ready (${P_MODULES} modules across 6.6.118 + 6.6.89 + 6.6.143 AOSP/OSS + 6.6.143 LineageOS 24 + 6.6.143 Halcyon)"
        cp -f "${P_PLATFORM_CPIO}" "${P_SANITIZED_CPIO}"
    else
        echo "== ${PID}: AOSP/Halcyon platform kept as shipped (HyperOS sanitizer not applied)"
        cp -f "${P_PLATFORM_CPIO}" "${P_SANITIZED_CPIO}"
    fi

    echo "== ${PID}: verifying merged OrangeFox payload (VINTF, fstab/flags, ELF symbol closure)"
    verify_args=(--platform-cpio "${P_SANITIZED_CPIO}" --recovery-root "${ROOT}")
    if [[ "${SKIP_ELF_VERIFY}" == "1" ]]; then
        verify_args+=(--skip-elf)
    fi
    python3 "${SCRIPT_DIR}/verify_ofox_payload.py" "${verify_args[@]}" \
        || die "${PID}: merged OrangeFox payload verification failed"

    if [[ "${BOTH_AVB}" == "1" ]]; then
        emit_variant 1 0
        emit_variant 0 1
    else
        emit_variant "${SIGN}" "${STRIP_AVB_FSTAB}"
    fi
done

# ------------------------------------------------ aggregate artifacts
{
    printf 'profile\tvariant\timage_basename\timage_sha256\tstock_source\tstock_image_sha256\tstock_avb_fingerprint\tplatform_source\tplatform_cpio_sha256\tmodule_count\tmodule_vermagic\tbootconfig_bytes\tstripped_avb_fstab\n'
    cat "${WORK}/outputs.tsv"
} > "${OUT_DIR_IMAGES}/RODIN-ORANGEFOX-OUTPUTS.tsv"

(
    cd "${OUT_DIR_IMAGES}"
    for image_basename in "${PUBLISHED[@]}"; do
        sha256sum "${image_basename}"
    done > RODIN-ORANGEFOX-SHA256SUMS.txt
)

python3 - "${OUT_DIR_IMAGES}/RODIN-ORANGEFOX-OUTPUTS.tsv" \
    "${DEVICE_DIR}/twrp_rodin.mk" \
    "${OUT_DIR_IMAGES}/RODIN-ORANGEFOX-BUILD.md" <<'PY'
import csv
import re
import sys
from pathlib import Path

tsv_path = Path(sys.argv[1])
mk_path = Path(sys.argv[2])
out_path = Path(sys.argv[3])

rows = list(csv.DictReader(tsv_path.open(encoding="utf-8"), delimiter="\t"))
fingerprint = "(not found)"
private_desc = "(not found)"
for line in mk_path.read_text(encoding="utf-8").splitlines():
    m = re.match(r"\s*BUILD_FINGERPRINT\s*:=\s*(.+?)\s*$", line)
    if m:
        fingerprint = m.group(1)
    m = re.match(r"\s*PRIVATE_BUILD_DESC\s*:=\s*(.+?)\s*$", line)
    if m:
        private_desc = m.group(1)

lines = [
    "# OrangeFox vendor_boot build info (rodin)",
    "",
    "Generated from the committed profile manifest `prebuilt/vendor_boot_profiles.json`",
    "and the verified outputs produced by `tools/make-orangefox-vendor-boot.sh`.",
    "",
    "## Recovery product identity (not AVB identity)",
    "",
    f"- `BUILD_FINGERPRINT`: `{fingerprint}`",
    f"- `PRIVATE_BUILD_DESC`: `{private_desc}`",
    "",
    "The product identity above comes from `device/xiaomi/rodin/twrp_rodin.mk` and is used",
    "only for Android recovery build properties. It is NOT used as any vendor_boot AVB",
    "fingerprint. Each image copies the AVB fingerprint from its own selected stock image.",
    "",
    "## Per-profile inputs and outputs",
    "",
    "| profile | variant | image | stock baseline (sha256) | stock AVB fingerprint | modules | vermagic | platform CPIO sha256 | bootconfig bytes | stripped fstab |",
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
]
for row in rows:
    display_row = dict(row)
    display_row["module_vermagic"] = row.get("module_vermagic") or "(mixed)"
    lines.append(
        "| {profile} | {variant} | `{image_basename}` | `{stock_image_sha256}` | "
        "`{stock_avb_fingerprint}` | {module_count} | `{module_vermagic}` | "
        "`{platform_cpio_sha256}` | {bootconfig_bytes} | {stripped_avb_fstab} |".format(**display_row)
    )
lines += [
    "",
    "Each profile must be rolled back with its own matching stock vendor_boot baseline",
    "listed above (same SHA-256); never cross-flash a baseline from another profile.",
    "AVB-DISABLED outputs remove first-stage AVB fstab flags and carry no AVB footer;",
    "AVB-ENABLED outputs keep the stock fstab flags and carry the stock fingerprint's",
    "unsigned AVB hash footer. These files are published separately (never bundled",
    "into one archive); download only the image matching your firmware. No image is",
    "flash-approved or hardware-certified by static/cloud build checks.",
    "",
]
out_path.write_text("\n".join(lines), encoding="utf-8")
PY

echo
echo "== done"
echo "   artefacts: ${OUT_DIR_IMAGES}/RODIN-ORANGEFOX-{SHA256SUMS.txt,OUTPUTS.tsv,BUILD.md}"
echo "   experimental output only; no image is hardware-approved by this script"
echo "   roll back each profile with its matching stock image listed in RODIN-ORANGEFOX-BUILD.md"
