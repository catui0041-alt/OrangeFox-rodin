#!/usr/bin/env bash
#
# collect-blobs.sh — fill proprietary/ with the vendor binaries recovery needs.
#
# The blob list is read straight out of proprietary/vendor-blobs.mk, so there is
# one source of truth: add a path there and this script knows about it.
#
# Modes
# -----
#   --check                     report which blobs are present and which are missing
#
#   --from-dump <dir>           copy them from a firmware dump already extracted
#                               from the matching region/revision only
#                               (dir mirrors the ROM: dir/vendor, dir/odm, ...)
#   --modules                   extract recovery kernel modules from
#                               prebuilt/vendor_ramdisk00 into prebuilt/modules
#                               (only the ones recovery needs; ALL_MODULES=1 for all)
#
# Notes
# -----
# * The current Global PLATFORM contains 244 modules. Availability there does
#   not establish recovery compatibility; recovery module loading stays blocked.
# * Community trees are design references only. No cloning, copying patched
#   modules or importing unified-region payloads is permitted by this helper.
# * Counts cover the copy list, not complete ELF/dlopen, TA authentication,
#   service startup, permissions, VINTF or hardware compatibility.
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEVICE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BLOBS_MK="${DEVICE_DIR}/proprietary/vendor-blobs.mk"
PROPRIETARY="${DEVICE_DIR}/proprietary"
MODULE_DIR="${DEVICE_DIR}/prebuilt/modules"

MODE=""
DUMP_DIR=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check) MODE=check; shift ;;
        --from-orangefox|--ref)
            echo "error: community payload import is disabled; use references for design only and a matching firmware dump for inputs" >&2
            exit 2 ;;
        --from-dump) MODE=dump; DUMP_DIR="${2:-}"; [[ -n "${DUMP_DIR}" ]] || { echo "error: --from-dump needs a directory" >&2; exit 2; }; shift 2 ;;
        --modules) MODE=modules; shift ;;
        -h|--help) sed -n '3,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

[[ -n "${MODE}" ]] || { echo "error: choose a mode (--check, --from-dump, --modules)" >&2; exit 2; }
[[ -f "${BLOBS_MK}" ]] || { echo "error: ${BLOBS_MK} not found" >&2; exit 1; }

# Read one "VAR := \ ... " block out of vendor-blobs.mk.
extract_var() {
    awk -v var="$1" '
        index($0, var " :=") > 0 {
            block = 1
            line = $0
            sub(/^.*:=/, "", line)
            gsub(/\\$/, "", line)
            if ($0 !~ /\\$/) block = 0
            print line
            next
        }
        block {
            line = $0
            gsub(/\\$/, "", line)
            if ($0 !~ /\\$/) block = 0
            print line
        }
    ' "${BLOBS_MK}" | awk 'NF' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//'
}
# Note: the lists in vendor-blobs.mk are indented, so leading whitespace has to
# go as well — a path that keeps it silently matches nothing on disk.

mapfile -t BLOB_PATHS < <(extract_var RODIN_BLOB_PATHS)
# The remap list is "source:destination"; only the source matters here.
mapfile -t BLOB_REMAP < <(extract_var RODIN_BLOB_REMAP | cut -d: -f1)

if [[ "${#BLOB_PATHS[@]}" -eq 0 ]]; then
    echo "error: could not parse RODIN_BLOB_PATHS from ${BLOBS_MK}" >&2
    exit 1
fi

all_blobs=("${BLOB_PATHS[@]}" "${BLOB_REMAP[@]}")

report() {
    local label="$1"
    shift
    local present=0 missing=0
    for rel in "$@"; do
        if [[ -s "${PROPRIETARY}/${rel}" ]]; then
            present=$((present + 1))
            [[ "${VERBOSE:-0}" == "1" ]] && printf '  ok      %s\n' "${rel}"
        else
            missing=$((missing + 1))
            printf '  MISSING %s\n' "${rel}"
        fi
    done
    printf '%s: %d present, %d missing (of %d)\n' "${label}" "${present}" "${missing}" "$((present + missing))"
    return 0
}

copy_into_proprietary() {
    local src_root="$1"
    local copied=0
    for rel in "${all_blobs[@]}"; do
        local src="${src_root}/${rel}"
        local dst="${PROPRIETARY}/${rel}"
        if [[ -s "${src}" ]]; then
            mkdir -p "$(dirname "${dst}")"
            cp -fp "${src}" "${dst}"
            copied=$((copied + 1))
        fi
    done
    echo "copied ${copied} file(s) from ${src_root}"
}

case "${MODE}" in
    check)
        echo "== blob status (looked up inside ${PROPRIETARY})"
        [[ "${VERBOSE:-0}" == "1" ]] || echo "   (set VERBOSE=1 to list the present ones too)"
        report "listed blobs (not full runtime coverage)" "${all_blobs[@]}"
        ta_count=$(find "${PROPRIETARY}/vendor/mitee/ta" -maxdepth 1 -type f -name '*.ta' 2>/dev/null | wc -l) || ta_count=0
        echo "MiTEE TA files: ${ta_count} (count only, authentication/coverage not validated)"
        echo
        if compgen -G "${MODULE_DIR}/*.ko" > /dev/null; then
            echo "== recovery modules: $(ls -1 "${MODULE_DIR}"/*.ko | wc -l) in prebuilt/modules"
        else
            echo "== recovery modules: none packaged; verify matching firmware inputs"
        fi
        echo "   recovery module loading remains blocked; file presence is not permission to load"
        ;;

    dump)
        [[ -d "${DUMP_DIR}" ]] || { echo "error: ${DUMP_DIR} is not a directory" >&2; exit 1; }
        echo "== looking for blobs under ${DUMP_DIR}"
        echo "   caller must verify the exact firmware region/revision; this helper cannot authenticate a dump"
        copy_into_proprietary "${DUMP_DIR}"
        # The makefile packages *.ta separately from the path/remap lists.
        # Copy regular TA files explicitly; do not follow dump symlinks.
        ta_copied=0
        for ta in "${DUMP_DIR}/vendor/mitee/ta/"*.ta; do
            [[ -f "${ta}" && ! -L "${ta}" ]] || continue
            mkdir -p "${PROPRIETARY}/vendor/mitee/ta"
            cp -fp "${ta}" "${PROPRIETARY}/vendor/mitee/ta/$(basename "${ta}")"
            ta_copied=$((ta_copied + 1))
        done
        echo "copied ${ta_copied} MiTEE TA file(s); completeness/authentication remains unverified"
        # Search extracted partitions; PLATFORM is a separate possible source.
        for candidate in \
            "${DUMP_DIR}/vendor_dlkm/lib/modules" \
            "${DUMP_DIR}/vendor/lib/modules" \
            "${DUMP_DIR}/lib/modules"; do
            if compgen -G "${candidate}/*.ko" > /dev/null; then
                mkdir -p "${MODULE_DIR}"
                for mod in xiaomi_touch_rodin.ko focaltech_touch_rodin.ko \
                           goodix_core_rodin.ko nxp_i2c.ko p73.ko scp.ko si_haptic.ko; do
                    [[ -f "${candidate}/${mod}" ]] && cp -fp "${candidate}/${mod}" "${MODULE_DIR}/"
                done
                echo "== recovery modules found in ${candidate}"
                break
            fi
        done
        report "listed blobs (not full runtime coverage)" "${all_blobs[@]}"
        ;;

    modules)
        [[ -f "${DEVICE_DIR}/prebuilt/vendor_ramdisk00" ]] || {
            echo "error: prebuilt/vendor_ramdisk00 is missing; run extract-prebuilts.sh first" >&2
            exit 1
        }
        # Extract only the listed subset by default; the packer allows at most
        # seven recovery modules. Actual compressed budgets vary by profile.
        # ALL_MODULES is an inventory option, not a supported recovery payload.
        echo "== extracting recovery-relevant kernel modules from the stock platform ramdisk"
        if [[ "${ALL_MODULES:-0}" == "1" ]]; then
            echo "   (ALL_MODULES=1: extracting every module)"
            match='*.ko'
        else
            match='xiaomi_touch_rodin.ko,focaltech_touch_rodin.ko,goodix_core_rodin.ko,nxp_i2c.ko,p73.ko,scp.ko,si_haptic.ko'
        fi
        python3 "${SCRIPT_DIR}/vendor_ramdisk.py" extract \
            "${DEVICE_DIR}/prebuilt/vendor_ramdisk00" \
            --to "${MODULE_DIR}" --match "${match}" --report missing
        if ! compgen -G "${MODULE_DIR}/*.ko" > /dev/null; then
            echo
            echo "No matching modules were extracted. This does not prove that the"
            echo "PLATFORM contains no modules. Check its member list and matching"
            echo "vendor_dlkm inputs on a PC, then rerun if needed:"
            echo "  tools/collect-blobs.sh --from-dump <extracted-super-dir>"
        fi
        echo "   extraction does not enable or certify recovery module loading"
        ;;
esac
