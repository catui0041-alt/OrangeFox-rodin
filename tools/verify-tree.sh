#!/usr/bin/env bash
#
# verify-tree.sh — checks that this device tree is internally consistent.
#
# It does NOT build PBRP (that needs the full source tree); it verifies the
# things that are cheap to get wrong and expensive to discover during a build:
#   * every file the device tree references really exists
#   * the shell/python tools parse
#   * the wildcard logic in device.mk/proprietary picks files up when present
#   * the CI workflow is valid YAML
#   * files that get executed carry the executable bit in the commit
#   * the image handed to avbtool leaves room for the AVB hash footer, and is
#     verified from a directory where avbtool resolves it to itself
#
# Run from anywhere:  tools/verify-tree.sh
#
set -uo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEVICE_DIR="${REPO_DIR}/device/xiaomi/rodin"
FAILURES=0
CHECKS=0

pass() { CHECKS=$((CHECKS + 1)); printf '  ok    %s\n' "$1"; }
fail() { CHECKS=$((CHECKS + 1)); FAILURES=$((FAILURES + 1)); printf '  FAIL  %s\n' "$1"; }
note() { printf '\n== %s\n' "$1"; }
warn() { printf '  warn  %s\n' "$1"; }

note "required files"
required=(
    "device/xiaomi/rodin/BoardConfig.mk"
    "device/xiaomi/rodin/device.mk"
    "device/xiaomi/rodin/twrp_rodin.mk"
    "device/xiaomi/rodin/fox_rodin.mk"
    "device/xiaomi/rodin/AndroidProducts.mk"
    "device/xiaomi/rodin/vendorsetup.sh"
    "device/xiaomi/rodin/recovery/root/system/etc/recovery.fstab"
    "device/xiaomi/rodin/recovery/root/system/etc/twrp.flags"
    "device/xiaomi/rodin/recovery/root/init.recovery.mt6899.rc"
    "device/xiaomi/rodin/recovery/root/init.recovery.hardware.rc"
    "device/xiaomi/rodin/tools/vendor_ramdisk.py"
    "device/xiaomi/rodin/tools/collect-blobs.sh"
    "device/xiaomi/rodin/recovery/root/first_stage_ramdisk/fstab.emmc"
    "device/xiaomi/rodin/proprietary/vendor-blobs.mk"
    "device/xiaomi/rodin/tools/extract-prebuilts.sh"
    "device/xiaomi/rodin/tools/vendor_boot_tool.py"
    "device/xiaomi/rodin/tools/make-vendor-boot.sh"
    "device/xiaomi/rodin/tools/make-orangefox-vendor-boot.sh"
    "device/xiaomi/rodin/tools/patch-vendor-boot-dtb.py"
    "device/xiaomi/rodin/tools/vendor_boot_profiles.py"
    "device/xiaomi/rodin/tools/build_universal_platform_cpio.py"
    "device/xiaomi/rodin/tools/sanitize_platform_cpio.py"
    "device/xiaomi/rodin/tools/strip_fstab_avb.py"
    "device/xiaomi/rodin/tools/verify_ofox_payload.py"
    "device/xiaomi/rodin/tools/import-aosp-vendor-boot.sh"
    "device/xiaomi/rodin/prebuilt/vendor_boot_profiles.json"
    "device/xiaomi/rodin/prebuilt/profiles/os3_cn/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/os3_cn/vendor_boot_stock.img.zst"
    "device/xiaomi/rodin/prebuilt/profiles/os4_global/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/os4_global/vendor_boot_stock.img.zst"
    "device/xiaomi/rodin/prebuilt/profiles/os4_cn/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/os4_cn/vendor_boot_stock.img.zst"
    "device/xiaomi/rodin/prebuilt/profiles/aosp16/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/aosp16/vendor_boot_stock.img.zst"
    "device/xiaomi/rodin/prebuilt/profiles/aosp16/bootconfig"
    "device/xiaomi/rodin/prebuilt/profiles/aosp17/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/aosp17/vendor_boot_stock.img.zst"
    "device/xiaomi/rodin/prebuilt/profiles/aosp17/bootconfig"
    "device/xiaomi/rodin/prebuilt/profiles/oss16/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/oss17/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/lineage24/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/infi66165/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/redpanda618/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/halcyon/platform.cpio.zst"
    "device/xiaomi/rodin/prebuilt/profiles/halcyon/vendor_boot_stock.img.zst"
    "device/xiaomi/rodin/prebuilt/profiles/halcyon/bootconfig"
    "device/xiaomi/rodin/prebuilt/branding/nader.jpg"
    "device/xiaomi/rodin/prebuilt/branding/maintainer.png"
    "device/xiaomi/rodin/prebuilt/fonts/DejaVuSans.ttf"
    "device/xiaomi/rodin/prebuilt/fonts/DejaVuSans-LICENSE.txt"
    "device/xiaomi/rodin/prebuilt/fonts/README.md"
    "device/xiaomi/rodin/recovery/root/vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
    "device/xiaomi/rodin/prebuilt/README.md"
    "device/xiaomi/rodin/prebuilt/haptics/firmware/aw8697_haptic.bin"
    "device/xiaomi/rodin/prebuilt/haptics/README.md"
    "device/xiaomi/rodin/prebuilt/boot-hal/system/bin/hw/android.hardware.boot-service.mtk_recovery"
    "device/xiaomi/rodin/prebuilt/boot-hal/system/lib64/libmtk_bsg.so"
    "device/xiaomi/rodin/prebuilt/boot-hal/README.md"
    "device/xiaomi/rodin/recovery/root/system/bin/rodin-safety-check"
    "tools/windows/rodin-flash-safety.bat"
    "tools/windows/rodin-flash-safety.ps1"
    "device/xiaomi/rodin/tools/patch-orangefox-recovery.py"
    "device/xiaomi/rodin/tools/rodin-vbpatch/rodin_vbpatch.c"
    "device/xiaomi/rodin/installer/anykernel.sh"
    "tools/tests/test_vbpatch.py"
    "tools/setup-swap.sh"
    ".github/workflows/orangefox-build.yml"
    ".github/actionlint.yaml"
    "LICENSE"
    "NOTICE"
    "README.md"
    "docs/RODIN-NOTES.md"
    "docs/BUILD-AND-FLASH.md"
)
for f in "${required[@]}"; do
    if [[ -e "${REPO_DIR}/${f}" ]]; then pass "$f"; else fail "missing $f"; fi
done

note "shell syntax"
while IFS= read -r script; do
    if bash -n "${script}" 2>/dev/null; then
        pass "bash -n ${script#${REPO_DIR}/}"
    else
        fail "bash -n $(basename "${script}")"
        bash -n "${script}" || true
    fi
done < <(find "${REPO_DIR}/device" "${REPO_DIR}/tools" \
    -type d \( -name .collect-cache -o -name .git -o -name __pycache__ \) -prune \
    -o -name '*.sh' -type f -print)

note "python syntax"
while IFS= read -r py; do
    if python3 -m py_compile "${py}" 2>/dev/null; then
        pass "py_compile ${py#${REPO_DIR}/}"
    else
        fail "py_compile ${py#${REPO_DIR}/}"
    fi
done < <(find "${REPO_DIR}/device" "${REPO_DIR}/tools" \
    -type d \( -name .collect-cache -o -name .git -o -name __pycache__ \) -prune \
    -o -name '*.py' -type f -print)

note "make logic: does device.mk reference real files?"
# device.mk sets DEVICE_PATH := device/xiaomi/rodin, a path relative to the
# source root, exactly like every AOSP device tree; a real build runs make from
# that root. Run the harness from the repo root too, otherwise this check passes
# locally (where the cwd happens to be the repo) and fails on the runner, whose
# workspace holds the checkout under device-tree/ instead. The harness prints
# the copy sources with $(abspath) for the same reason: the checks below run in
# the caller's shell, not in make's working directory.
HARNESS="$(mktemp -d)"
trap 'rm -rf "${HARNESS}"' EXIT
cat > "${HARNESS}/harness.mk" <<MAKE
DEVICE_PATH := ${DEVICE_DIR}
PRODUCT_COPY_FILES :=
PRODUCT_PACKAGES :=
PRODUCT_PACKAGES_DEBUG :=
include \$(DEVICE_PATH)/device.mk
all:
	@echo \$(foreach c,\$(PRODUCT_COPY_FILES),\$(abspath \$(firstword \$(subst :, ,\$(c)))))
dests:
	@echo \$(foreach c,\$(PRODUCT_COPY_FILES),\$(lastword \$(subst :, ,\$(c))))
MAKE

if ! command -v make >/dev/null 2>&1; then
    fail "make is not installed, cannot check device.mk copy rules"
else
    sources="$(make -s -C "${REPO_DIR}" -f "${HARNESS}/harness.mk" all 2>/dev/null)"
    if [[ -z "${sources}" ]]; then
        fail "device.mk produced no PRODUCT_COPY_FILES at all"
    else
        missing=0
        dirs=0
        count=0
        for src in ${sources}; do
            count=$((count + 1))
            if [[ ! -e "${src}" ]]; then
                fail "copy rule points at a missing file: ${src}"
                missing=1
            elif [[ -d "${src}" ]]; then
                # A directory source generates `rm -f <dest> && cp <dir> <dest>`,
                # and rm cannot unlink a directory: the build dies with
                # "rm: <dest>: Is a directory". Expand directories into one rule
                # per file instead.
                fail "copy rule points at a directory, not a file: ${src}"
                dirs=1
            fi
        done
        [[ "${missing}" -eq 0 && "${dirs}" -eq 0 ]] && pass "all ${count} PRODUCT_COPY_FILES sources are regular files"

        # The ramdisk root is not a blank slate: system/core/rootdir lays down
        # symlinks first (odm/bin -> /vendor/odm/bin, bin -> /system/bin, …) and
        # the recovery root is then produced by rsyncing that tree over it. A
        # real file at one of those destinations makes rsync refuse to replace
        # the directory with the symlink, which killed a build at 99%.
        # /vendor, /product and /system_ext are symlinks only when the tree does
        # not build those images itself, so those three depend on BoardConfig.
        symlinked="bin/ etc/ cache/ odm/ sdcard/ vendor_dlkm/ odm_dlkm/ d/"
        for img_var in BOARD_VENDORIMAGE_FILE_SYSTEM_TYPE:vendor \
                       BOARD_PRODUCTIMAGE_FILE_SYSTEM_TYPE:product \
                       BOARD_SYSTEM_EXTIMAGE_FILE_SYSTEM_TYPE:system_ext; do
            var="${img_var%%:*}"
            dir="${img_var##*:}"
            grep -qE "^[[:space:]]*${var}[[:space:]]*:=" "${DEVICE_DIR}/BoardConfig.mk" || symlinked="${symlinked} ${dir}/"
        done
        dests="$(make -s -C "${REPO_DIR}" -f "${HARNESS}/harness.mk" dests 2>/dev/null)"
        bad_dest=""
        for d in ${dests}; do
            for p in ${symlinked}; do
                case "${d}" in
                    "recovery/root/${p}"*) bad_dest="${bad_dest} ${d}" ;;
                esac
            done
        done
        if [[ -z "${bad_dest}" ]]; then
            pass "no copy rule writes under a directory the ramdisk makes a symlink"
        else
            fail "copy rule(s) write under a ramdisk symlink:${bad_dest}"
        fi

        # The .ta files are the reason the directory rule above exists: when the
        # directory is populated every file in it must be copied individually.
        ta_dir="${DEVICE_DIR}/proprietary/vendor/mitee/ta"
        ta_count=$(find "${ta_dir}" -maxdepth 1 -name '*.ta' -type f 2>/dev/null | wc -l | tr -d ' ')
        if [[ "${ta_count}" -gt 0 ]]; then
            # The harness echoes every source on a single line, so count
            # occurrences rather than lines.
            copied=$(grep -o "vendor/mitee/ta/" <<< "${sources}" | wc -l | tr -d ' ')
            if [[ "${copied}" -eq "${ta_count}" ]]; then
                pass "each of the ${ta_count} TEE trusted applications is copied individually"
            else
                fail "${ta_count} .ta files present but ${copied} copy rules reference them"
            fi
        else
            echo "  skip  no .ta files collected yet (proprietary/vendor/mitee/ta is empty)"
        fi
    fi

    # The blob/module rules are wildcard-guarded: create a dummy of each and
    # confirm it shows up, then remove it. Anything real at those paths is
    # backed up first — once the blob set is populated these are real files and
    # a test must never clobber them.
    dummy_blob="${DEVICE_DIR}/proprietary/vendor/bin/tee-supplicant"
    dummy_module="${DEVICE_DIR}/prebuilt/modules/verify-dummy.ko"
    blob_backup=""
    module_backup=""
    if [[ -e "${dummy_blob}" ]]; then blob_backup="${HARNESS}/blob.bak"; cp -p "${dummy_blob}" "${blob_backup}"; fi
    if [[ -e "${dummy_module}" ]]; then module_backup="${HARNESS}/module.bak"; cp -p "${dummy_module}" "${module_backup}"; fi
    mkdir -p "$(dirname "${dummy_blob}")" "$(dirname "${dummy_module}")"
    : > "${dummy_blob}"
    : > "${dummy_module}"
    with_dummies="$(make -s -C "${REPO_DIR}" -f "${HARNESS}/harness.mk" all 2>/dev/null)"
    if grep -q "tee-supplicant" <<< "${with_dummies}"; then
        pass "wildcard blob rule picks up a present blob"
    else
        fail "a present blob was not copied (wildcard rule broken)"
    fi
    if grep -q "verify-dummy.ko" <<< "${with_dummies}"; then
        pass "wildcard module rule picks up a present module"
    else
        fail "a present module was not packaged (wildcard rule broken)"
    fi
    if grep -q "load-touch-modules.sh" <<< "${with_dummies}"; then
        pass "module loader script is packaged with the modules"
    else
        fail "module loader script is not packaged when modules exist"
    fi
    rm -f "${dummy_blob}" "${dummy_module}"
    if [[ -n "${blob_backup}" ]]; then cp -p "${blob_backup}" "${dummy_blob}"; fi
    if [[ -n "${module_backup}" ]]; then cp -p "${module_backup}" "${dummy_module}"; fi
    without_dummies="$(make -s -C "${REPO_DIR}" -f "${HARNESS}/harness.mk" all 2>/dev/null)"
    if [[ "${without_dummies}" == "${sources}" ]]; then
        pass "removing the dummies restores the original copy list"
    else
        fail "copy list changed after removing dummy files"
    fi
fi

# Any interpreter with PyYAML will do; Termux ships it under `python` while
# `python3` may be a bare system interpreter.
YAML_PY=""
for candidate in python3 python; do
    if command -v "${candidate}" >/dev/null 2>&1 && "${candidate}" -c 'import yaml' 2>/dev/null; then
        YAML_PY="${candidate}"
        break
    fi
done

note "OrangeFox workflow"
ofox_workflow="${REPO_DIR}/.github/workflows/orangefox-build.yml"
workflow="${ofox_workflow}"
if [[ -n "${YAML_PY}" ]]; then
    if "${YAML_PY}" - "${ofox_workflow}" <<'PY'
import sys, yaml
with open(sys.argv[1]) as fh:
    data = yaml.safe_load(fh)
assert isinstance(data, dict) and "jobs" in data, "workflow has no jobs"
assert "build" in data["jobs"], "workflow has no build job"
# PyYAML parses the bare `on:` key as boolean True (YAML 1.1).
triggers = data.get("on", data.get(True))
assert isinstance(triggers, dict), "workflow has no trigger mapping"
assert set(triggers) == {"workflow_dispatch"}, \
    "the OrangeFox workflow must stay dispatch-only; a push must not publish an image"
steps = data["jobs"]["build"]["steps"]
assert any(s.get("uses", "").startswith("actions/upload-artifact") for s in steps), \
    "no artifact upload step"
PY
    then pass "OrangeFox workflow is dispatch-only and uploads an artifact"
    else fail "OrangeFox workflow YAML/trigger problem"
    fi
else
    echo "  skip  no interpreter with PyYAML found (pip install pyyaml to enable this check)"
fi

# The Avrea runner is a billed, opt-in cloud runner. The workflow must default
# to the reviewed 16-vCPU label, keep GitHub's hosted label as the escape hatch,
# and expose the persistent disk only as an explicit choice. The runner label
# list is duplicated in .github/actionlint.yaml because actionlint cannot know
# provider labels; a label added to one file and not the other fails here.
if [[ -n "${YAML_PY}" ]]; then
    if "${YAML_PY}" - "${ofox_workflow}" "${REPO_DIR}/.github/actionlint.yaml" <<'PY'
import sys
import yaml

with open(sys.argv[1]) as fh:
    data = yaml.safe_load(fh)
triggers = data.get("on", data.get(True))
inputs = triggers["workflow_dispatch"]["inputs"]

runner = inputs["runner"]
assert runner.get("type") == "choice", "runner must be a choice input"
assert runner.get("default") == "avrea-ubuntu-24.04-16-vcpu", \
    "the default runner is not the reviewed Avrea 16-vCPU label"
options = set(runner.get("options", []))
for label in ("avrea-ubuntu-24.04-8-vcpu", "avrea-ubuntu-24.04-16-vcpu",
              "avrea-ubuntu-24.04-32-vcpu", "ubuntu-24.04"):
    assert label in options, "runner option missing: %s" % label

disk = inputs["disk"]
assert disk.get("type") == "choice", "disk must be a choice input"
assert disk.get("default") == "none", "the persistent disk must be opt-in"
assert set(disk.get("options", [])) == {"none", "avrea-disk-ofox-200gb"}, \
    "unexpected persistent-disk choices"

runs_on = data["jobs"]["build"]["runs-on"]
assert isinstance(runs_on, str), "runs-on must be the dynamic label expression"
assert "fromJSON" in runs_on and "inputs.runner" in runs_on \
    and "inputs.disk" in runs_on, \
    "runs-on does not assemble the runner and optional disk labels"

with open(sys.argv[2]) as fh:
    actionlint = yaml.safe_load(fh)
labels = actionlint["self-hosted-runner"]["labels"]
for label in options:
    if label != "ubuntu-24.04":
        assert label in labels, "actionlint does not know runner label %s" % label
for label in disk["options"]:
    if label != "none":
        assert label in labels, "actionlint does not know disk label %s" % label
PY
    then pass "the OrangeFox workflow defaults to Avrea and keeps a hosted fallback"
    else fail "OrangeFox workflow runner/actionlint configuration problem"
    fi
else
    echo "  skip  no interpreter with PyYAML found (pip install pyyaml to enable this check)"
fi

# ccache must live under the build output. Soong's compile sandbox mounts the
# source tree read-only and leaves out/ writable; a cache in the workspace root
# makes every compiler invocation fail with "ccache: error: Read-only file
# system". The cache path also has to exist before actions/cache/restore runs.
ccache_bad=""
grep -qF 'CCACHE_DIR: ${{ github.workspace }}/OrangeFox/out/ccache' "${ofox_workflow}" || ccache_bad="${ccache_bad} cache-path"
grep -qF 'install -d "$CCACHE_DIR"' "${ofox_workflow}" || ccache_bad="${ccache_bad} cache-dir-step"
if [[ -z "${ccache_bad}" ]]; then
    pass "the OrangeFox ccache lives in the writable out/ tree and exists before restore"
else
    fail "the OrangeFox workflow is missing:${ccache_bad}"
fi

# The workflow must build from the reviewed source identity, not from whatever
# the branch heads happen to be when the runner starts.
ofox_missing=""
for needle in \
    "MANIFEST_COMMIT: 64cf55fbad23f7b4677fc0b9ed6bc6e2e2cd8628" \
    "RECOVERY_COMMIT: 2a59df001b3cd201f1bcb7deda1b2ac927216467" \
    "SYSTEM_CORE_COMMIT: 566bd81496cb8e99b2739d32397254153c43edd1" \
    "SYSTEM_VOLD_COMMIT: 0e8ed4048ff19a1d3d1e3bd9c9842229ba315dc9" \
    "VENDOR_RECOVERY_COMMIT: 428b7583b2a94df82d4031ebcc4729f847b684b5" \
    "lunch twrp_rodin-bp2a-eng" \
    "vendorbootimage" \
    "make-orangefox-vendor-boot.sh" \
    "patch-orangefox-recovery.py" \
    "cat-file -e" \
    "fetch --depth=1" \
    "verify_image" \
    "--no-manifest-update"
do
    grep -qF -- "${needle}" "${ofox_workflow}" || ofox_missing="${ofox_missing} ${needle}"
done
if [[ -z "${ofox_missing}" ]]; then
    pass "the OrangeFox workflow pins its sources and runs the OrangeFox packer"
else
    fail "the OrangeFox workflow is missing:${ofox_missing}"
fi

note "workflow build requirements"
# PBRP's vendor/pb/build/tools/roomservice.py reads this file while the build
# is parsed, so a blanket `rm -rf .repo` kills the build after the sync.
if grep -qE 'rm -rf "\$\{?FOX_TOP\}?/\.repo"' "${workflow}"; then
    fail "workflow deletes all of .repo; build needs .repo/manifests/default.xml"
else
    pass "workflow keeps .repo/manifests while dropping the object stores"
fi

# make-vendor-boot.sh writes the digest beside the image under a bare file name,
# so that `sha256sum -c vendor_boot-rodin.img.sha256` works in place once the
# artifact is unzipped. `sha256sum --check` resolves that name against the
# current directory, so the workflow has to read the file from the image's own
# directory: step 17 checked it from the workspace root and died with "No such
# file or directory" after step 15 and step 16 had both already succeeded, and
# the finished image was thrown away.
if grep -qE 'cd "\$\(dirname "\$\{?OUT_IMAGE\}?"\)"' \
        "${REPO_DIR}/device/xiaomi/rodin/tools/make-vendor-boot.sh"; then
    pass "make-vendor-boot.sh writes the checksum file beside the image"
else
    fail "make-vendor-boot.sh no longer writes the checksum beside the image"
fi
sha_lines=0
sha_offenders=0
while IFS= read -r line; do
    [[ "${line}" =~ ^[[:space:]]*# ]] && continue
    [[ "${line}" == *"sha256sum --check"* ]] || continue
    sha_lines=$((sha_lines + 1))
    [[ "${line}" == *'cd "$(dirname'* || "${line}" == *'cd "$images_dir"'* ]] || sha_offenders=$((sha_offenders + 1))
done < "${workflow}"
if (( sha_lines == 0 )); then
    fail "the workflow never verifies the checksum of the built image"
elif (( sha_offenders == 0 )); then
    pass "the image checksum is checked from the image's own directory"
else
    fail "${sha_offenders} sha256sum --check line(s) run outside the image directory"
fi

note "board config scope"
# AOSP marks these as readonly once board scope begins, so assigning one in
# BoardConfig.mk aborts the build with "cannot assign to readonly variable".
# This check exists because the first hosted build died exactly that way.
readonly_vars="PRODUCT_USE_DYNAMIC_PARTITIONS PRODUCT_BUILD_SUPER_PARTITION PRODUCT_BUILD_SUPER_EMPTY_IMAGE"
bad_scope=""
for v in ${readonly_vars}; do
    if grep -qE "^[[:space:]]*${v}[[:space:]]*[:+]?=[[:space:]]*" "${DEVICE_DIR}/BoardConfig.mk"; then
        bad_scope="${bad_scope} ${v}"
    fi
done
if [[ -z "${bad_scope}" ]]; then
    pass "BoardConfig.mk leaves product variables to device.mk"
else
    fail "readonly product variable(s) assigned in BoardConfig.mk:${bad_scope}"
fi
if grep -qE "^[[:space:]]*PRODUCT_USE_DYNAMIC_PARTITIONS[[:space:]]*:=" "${DEVICE_DIR}/device.mk"; then
    pass "device.mk enables dynamic partitions"
else
    fail "device.mk does not set PRODUCT_USE_DYNAMIC_PARTITIONS"
fi
# Host-only tools in the device package list abort the build in main.mk
# ("Host modules should be in PRODUCT_HOST_PACKAGES"); lpunpack did exactly
# that on the first hosted build that reached the rule parser.
host_in_device=""
for m in lpunpack lpmake lpdump_host; do
    if awk '/^PRODUCT_PACKAGES[[:space:]]*\+?=/{f=1} f && /^[[:space:]]*'"${m}"'[[:space:]]*\\?[[:space:]]*$/{found=1} /^$/{f=0} END{exit !found}' \
        "${DEVICE_DIR}/device.mk"; then
        host_in_device="${host_in_device} ${m}"
    fi
done
if [[ -z "${host_in_device}" ]]; then
    pass "device.mk lists no host-only tools in PRODUCT_PACKAGES"
else
    fail "host-only tool(s) in PRODUCT_PACKAGES:${host_in_device}"
fi

note "recovery.fstab sanity"
fstab="${DEVICE_DIR}/recovery/root/system/etc/recovery.fstab"
if grep -qE '^/dev/block/by-name/userdata[[:space:]]+/data[[:space:]]+f2fs' "${fstab}"; then
    pass "/data is mounted from the userdata partition"
else
    fail "/data entry missing from recovery.fstab"
fi
if grep -q 'logical' "${fstab}"; then
    pass "dynamic partitions are flagged logical"
else
    fail "no logical partition entries in recovery.fstab"
fi
# Dual erofs/ext4 entries for the same mount point are intentional; flag only
# an entry that repeats the same device, mount point *and* filesystem type.
dupes="$(awk '!/^#/ && NF >= 4 {key = $1" "$2" "$3; if (seen[key]++) print $2}' "${fstab}" | sort -u)"
if [[ -z "${dupes}" ]]; then
    pass "no duplicated device/mount/fstype entries"
else
    fail "duplicated entries for: ${dupes}"
fi

note "platform ramdisk"
# These assertions describe the current stock-preserving packaging profile,
# not a proven rodin boot requirement. Generic first-stage /init normally comes
# from init_boot, which is still unaudited here; /system/bin/init supplies stock
# recovery second-stage init. A redesigned profile needs its own ownership and
# retained-byte checks, rather than treating these assertions as boot evidence.
boot_script="${DEVICE_DIR}/tools/make-vendor-boot.sh"
platform_ramdisk="${DEVICE_DIR}/prebuilt/vendor_ramdisk00"
if [[ ! -s "${platform_ramdisk}" ]]; then
    echo "  skip  prebuilt/vendor_ramdisk00 is missing, cannot check the platform"
elif ! command -v python3 >/dev/null 2>&1; then
    echo "  skip  python3 is missing, cannot list the platform ramdisk"
else
    members_file="${HARNESS}/platform-members.txt"
    if ! python3 "${DEVICE_DIR}/tools/vendor_ramdisk.py" list "${platform_ramdisk}" > "${members_file}" 2>/dev/null; then
        fail "vendor_ramdisk.py cannot list ${platform_ramdisk}"
    else
        members="$(awk '{print $3}' "${members_file}")"
        # Expected support files in this stock input, not a certification that
        # the generic init or the recovery service startup is complete.
        platform_essentials="
system/bin/init
system/bin/linker64
system/lib64/libc.so
lib/modules/modules.load
first_stage_ramdisk/fstab.mt6899
"
        absent=""
        for f in ${platform_essentials}; do
            grep -qxF "${f}" <<< "${members}" || absent="${absent} ${f}"
        done
        if [[ -z "${absent}" ]]; then
            pass "the platform input carries the current profile's expected support files"
        else
            fail "the platform fragment is missing:${absent}"
        fi

        if grep -qxF 'system/etc/vintf/manifest/android.hardware.boot-service.mtk.xml' <<< "${members}" ||
           grep -qxF 'vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml' <<< "${members}"; then
            pass "the platform input contains a BootControl manifest (merged VINTF not validated)"
        else
            fail "the platform input has no expected BootControl manifest"
        fi
        if grep -qxF 'system/etc/vintf/manifest/android.hardware.boot-service.mtk.xml' <<< "${members}"; then
            warn "stock platform keeps a device BootControl fragment under /system; sanitizer relocates it to /vendor for normal VintfObject"
        fi

        if ! grep -q '^PLATFORM_PRUNE_PATHS=' "${boot_script}" &&
           ! grep -q '^PLATFORM_CORE_ESSENTIALS=' "${boot_script}"; then
            pass "the current preservation profile carries no platform prune list"
        else
            fail "platform pruning needs an explicit profile and retained-byte validation"
        fi

        if grep -q '^prepare_platform()' "${boot_script}" &&
           grep -q 'zstd -19 -T1 -q -f' "${boot_script}" &&
           grep -q 'COMBINED_RAMDISK_LIMIT=62000000' "${boot_script}"; then
            pass "the platform is recompressed with zstd -19 under the 62000000-byte limit"
        else
            fail "the packer no longer recompresses the platform with zstd -19, or lost the 62000000 limit"
        fi

        # The prebuilt is fixed: the number only changes when the blob does.
        modules="$(grep -cE '^lib/modules/[^/]+[.]ko$' <<< "${members}")"
        if [[ "${modules}" -eq 244 ]]; then
            pass "the platform fragment carries its 244 kernel modules"
        else
            fail "the platform fragment carries ${modules} kernel modules, expected 244"
        fi

            # Compare only the release-string part of vermagic. With version
            # CRCs present, kernel/module/version.c::same_magic may ignore that
            # part. Neither equality nor inequality proves full KMI, signature,
            # dependency or initialization compatibility. Never force loading.
            sample_module="$(grep -E '^lib/modules/[^/]+[.]ko$' <<< "${members}" | head -1)"
            platform_vermagic=""
            if [[ -n "${sample_module}" ]]; then
                extract_dir="${HARNESS}/platform-module"
                rm -rf "${extract_dir}"
                if python3 "${DEVICE_DIR}/tools/vendor_ramdisk.py" extract \
                        "${platform_ramdisk}" --to "${extract_dir}" \
                        --match "$(basename "${sample_module}")" >/dev/null 2>&1; then
                    platform_vermagic="$(grep -ao 'vermagic=[^[:space:]]*' \
                        "${extract_dir}/$(basename "${sample_module}")" | head -1 | cut -d= -f2)"
                fi
            fi
            if [[ -z "${platform_vermagic}" ]]; then
                echo "  skip  could not read vermagic out of ${platform_ramdisk}"
            else
                mismatched=""
                for m in "${DEVICE_DIR}"/prebuilt/modules/*.ko; do
                    [[ -e "${m}" ]] || continue
                    module_vermagic="$(grep -ao 'vermagic=[^[:space:]]*' "${m}" | head -1 | cut -d= -f2)"
                    [[ "${module_vermagic}" == "${platform_vermagic}" ]] || \
                        mismatched="${mismatched} $(basename "${m}")"
                done
                if [[ -z "${mismatched}" ]]; then
                    pass "recovery/platform module release strings match (${platform_vermagic}); ABI remains unverified"
                else
                    warn "recovery/platform module release strings differ:${mismatched}"
                    warn "  platform release string: ${platform_vermagic}"
                    warn "  MODVERSIONS with CRCs may ignore the release string; this alone proves neither acceptance nor rejection"
                    warn "  verify CRCs, build flags, signatures, dependencies and recovery prerequisites; do not force loading"
                fi
            fi

            # The platform fragment is packed exactly as archived; only the
            # recovery fragment and the AVB-disabled repack touch anything.
            if grep -q 'prepare_platform "${platform_blob}" "${codec}" "${strip}"' "${boot_script}" &&
               grep -q 'build_image "${out}" "${stock}" "${platform}"' "${boot_script}"; then
                pass "the image is assembled from the platform fragment as shipped"
            else
                fail "make-vendor-boot.sh no longer packs the platform fragment it was given"
            fi

            # The current trim keeps the payload inside a protective size
            # budget. Prior tests do not establish compressed size as the cause.
            trim_paths="$(sed -n '/^RECOVERY_TRIM_PATHS="/,/^"$/p' "${boot_script}" | sed '1d;$d')"
            recovery_essentials="$(sed -n '/^RECOVERY_ESSENTIALS="/,/^"$/p' "${boot_script}" | sed '1d;$d')"
            if [[ -z "${trim_paths}" || -z "${recovery_essentials}" ]]; then
                fail "cannot read the recovery trim out of make-vendor-boot.sh"
            elif grep -qF 'languages' <<< "${trim_paths}${recovery_essentials}" &&
                 ! grep -q 'twres/languages' "${boot_script}"; then
                fail "the recovery trim does not touch the language files"
            elif grep -qxF 'system/bin/recovery' <<< "${recovery_essentials}" &&
                 grep -qxF 'system/bin/recovery' <<< "${trim_paths}"; then
                fail "the recovery trim would delete the recovery binary"
            else
                pass "the recovery trim keeps $(wc -w <<< "${recovery_essentials}") payload files and drops $(wc -w <<< "${trim_paths}")"
            fi
            if grep -q '^RECOVERY_LANGUAGES_KEEP="en\.xml ar_SA\.xml"$' "${boot_script}" &&
               grep -qF 'TW_DEFAULT_LANGUAGE := en' "${DEVICE_DIR}/BoardConfig.mk"; then
                pass "the recovery trim keeps en.xml (the default language) alongside ar_SA.xml"
            else
                fail "make-vendor-boot.sh would delete twres/languages/en.xml or BoardConfig.mk TW_DEFAULT_LANGUAGE is not en"
            fi
        fi
    fi

note "firmware profiles"
# Every firmware generation/region is an isolated profile: its own stock
# vendor_boot image, AVB footer fingerprint, platform CPIO and rollback
# baseline. The packer must resolve these from the manifest and never mix
# files from another profile. This validates the committed inputs and the
# static wiring; it is not hardware boot evidence.
ofox_script="${DEVICE_DIR}/tools/make-orangefox-vendor-boot.sh"
if python3 "${DEVICE_DIR}/tools/vendor_boot_profiles.py" check-manifest >/dev/null 2>&1; then
    pass "all committed HyperOS, AOSP, Halcyon, OSS and LineageOS 24 profiles/module sources validate against their pinned baselines"
else
    fail "profile manifest validation failed"
    python3 "${DEVICE_DIR}/tools/vendor_boot_profiles.py" check-manifest || true
fi
if python3 - "${DEVICE_DIR}/prebuilt/vendor_boot_profiles.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
p = data["profiles"]
expected = {"universal", "hos", "aosp16", "aosp17", "halcyon"}
assert set(p) == expected, sorted(p)
tags = {
    "universal": "Universal", "hos": "HyperOS", "aosp16": "AOSP16",
    "aosp17": "AOSP17", "halcyon": "Halcyon",
}
assert p["universal"]["kind"] == "universal"
assert p["universal"]["module_count"] == 1617
assert p["universal"]["file_tag"] == tags["universal"]
assert p["universal"]["source_profiles"] == ["hos", "aosp16", "aosp17", "halcyon"]
assert p["universal"]["module_sources"] == ["oss16", "oss17", "lineage24", "infi66165", "redpanda618"]
assert p["universal"]["module_vermagic"] is None
assert p["universal"]["avb_fingerprint"]
sources = data["module_sources"]
assert set(sources) == {"oss16", "oss17", "lineage24", "infi66165", "redpanda618"}, sorted(sources)
assert sources["oss16"]["platform"].startswith("prebuilt/profiles/oss16/")
assert sources["oss17"]["platform"].startswith("prebuilt/profiles/oss17/")
assert sources["lineage24"]["platform"] == "prebuilt/profiles/lineage24/platform.cpio.zst"
assert sources["infi66165"]["platform"] == "prebuilt/profiles/infi66165/platform.cpio.zst"
assert sources["redpanda618"]["platform"] == "prebuilt/profiles/redpanda618/platform.cpio.zst"
assert sources["oss16"]["module_count"] == 248
assert sources["oss17"]["module_count"] == 225
assert sources["lineage24"]["module_count"] == 225
assert sources["infi66165"]["module_count"] == 225
assert sources["redpanda618"]["module_count"] == 221
assert sources["oss16"]["module_vermagic"] == "6.6.89-android15-8-g03fb7c87b0b5-4k"
assert sources["oss17"]["module_vermagic"] == "6.6.143-android15-8-ge6c23f621ca6-4k"
assert sources["lineage24"]["module_vermagic"] == "6.6.143-android15-8-ge73c6b29af13-4k"
assert sources["infi66165"]["module_vermagic"] == "6.6.165-android15-8-g1a2f0b4d91f7-4k"
assert sources["redpanda618"]["module_vermagic"] == "6.18.68-RedPanda-g7c2409b19378-4k"
assert sources["lineage24"]["platform_cpio_sha256"] == "a4b34cac5d148f37309defad81b007566fcb587980ccd6ea2c95f99abe34c15d"
assert len({sources[k]["platform_cpio_sha256"] for k in sources}) == 5
assert p["hos"]["kind"] == "hos"
assert p["hos"]["module_count"] == 247
assert p["hos"]["file_tag"] == tags["hos"]
assert p["hos"]["avb_fingerprint"]
assert not any(x.get("optional") for x in p.values())
for name, count in (("aosp16", 247), ("aosp17", 226)):
    a = p[name]
    assert a["kind"] == "aosp", name
    assert a["file_tag"] == tags[name], name
    assert a["bootconfig"] == f"prebuilt/profiles/{name}/bootconfig", name
    assert a["platform"].startswith(f"prebuilt/profiles/{name}/"), name
    assert a["platform"] != p["hos"]["platform"], name
    assert a["module_count"] == count, name
    assert a["avb_fingerprint"], name
assert p["aosp17"]["module_vermagic"] is None
hal = p["halcyon"]
assert hal["kind"] == "aosp"
assert hal["file_tag"] == tags["halcyon"]
assert hal["bootconfig"] == "prebuilt/profiles/halcyon/bootconfig"
assert hal["platform"] == "prebuilt/profiles/halcyon/platform.cpio.zst"
assert hal["stock_image"] == "prebuilt/profiles/halcyon/vendor_boot_stock.img.zst"
assert hal["stock_image_sha256"] == "2474dd13d56cfa5c2803852108a130fae999d4f9990ce7253eb31b226bc37c83"
assert hal["platform_cpio_sha256"] == "d3a7641a2ec517018b4e2daf4cdc629009e989a861b474dc219c02cf28d959fc"
assert hal["module_count"] == 225
assert hal["module_vermagic"] == "6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c"
assert hal["boot_kernel_vermagic"] == hal["module_vermagic"]
assert hal["boot_image_sha256"] == "31b138ee67b35991d7f28564d09f8d05c6211cb104255de7f42a0833fd897221"
assert hal["boot_image_size"] == 67108864
assert hal["avb_fingerprint"] == "POCO/halcyon_rodin/rodin:17/CP2A.260605.016/eng.buxx:userdebug/release-keys"
PY
then
    pass "the profile manifest declares universal, HyperOS, two AOSP profiles, Halcyon kana-vane-hota and pinned OSS + LineageOS 24 module sources with distinct file tags"
else
    fail "the profile manifest is missing a required profile, file tag or pinned baseline"
fi
if grep -qF 'AOSP17|Halcyon' "${DEVICE_DIR}/recovery/root/system/bin/rodin-safety-check" &&
   grep -qF "'AOSP17', 'Halcyon'" "${REPO_DIR}/tools/windows/rodin-flash-safety.ps1"; then
    pass "the recovery and Windows safety checkers recognize the Halcyon profile tag"
else
    fail "a safety checker does not recognize the Halcyon profile tag"
fi
ofox_missing=""
for needle in \
    '--profile' \
    'vendor_boot_profiles.py' \
    'sanitize_platform_cpio.py' \
    '--expected-modules' \
    'verify_ofox_payload.py' \
    'strip_fstab_avb.py' \
    'first_stage_ramdisk/system/etc/fstab.mt6899' \
    'RODIN-ORANGEFOX-OUTPUTS.tsv' \
    'RODIN-ORANGEFOX-BUILD.md' \
    'OrangeFox-rodin-${P_FILE_TAG}-AVB-${label}.img' \
    'AVB_FOOTER_RESERVE=69632' \
    'COMBINED_RAMDISK_LIMIT=62000000' \
    'zstd -19 -T1 -q -f' \
    '--bootconfig'; do
    grep -qF -- "${needle}" "${ofox_script}" || ofox_missing="${ofox_missing} ${needle}"
done
if [[ -z "${ofox_missing}" ]]; then
    pass "the OrangeFox packer is profile-aware and validates every input/output"
else
    fail "make-orangefox-vendor-boot.sh is missing:${ofox_missing}"
fi
ofox_code="$(grep -v '^[[:space:]]*#' "${ofox_script}")"
if grep -q -- '--key' <<< "${ofox_code}" ||
   grep -q -- '--algorithm SHA256_RSA' <<< "${ofox_code}" ||
   grep -q 'testkey_rsa' <<< "${ofox_code}"; then
    fail "make-orangefox-vendor-boot.sh signs with a key instead of the stock unsigned footer shape"
else
    pass "make-orangefox-vendor-boot.sh writes the same unsigned AVB footer shape as the stock images"
fi
if python3 - "${DEVICE_DIR}/twrp_rodin.mk" <<'PY'
import sys
text = open(sys.argv[1]).read().lower()
assert "not the vendor_boot avb identity" in text
PY
then
    pass "twrp_rodin.mk documents that product identity is not the vendor_boot AVB identity"
else
    fail "twrp_rodin.mk does not distinguish product identity from the vendor_boot AVB identity"
fi
ofox_wf_missing=""
for needle in \
    'profiles:' \
    '--profile "${{ inputs.profiles }}"' \
    'check-manifest' \
    '--strip-avb-fstab' \
    '--no-strip-avb-fstab' \
    'RODIN-ORANGEFOX-OUTPUTS.tsv'; do
    grep -qF -- "${needle}" "${ofox_workflow}" || ofox_wf_missing="${ofox_wf_missing} ${needle}"
done
if [[ -z "${ofox_wf_missing}" ]] && ! grep -qF "IFS=\$'\\t' read" "${ofox_workflow}"; then
    pass "the OrangeFox workflow passes the profile selection and validates each output against its profile"
elif [[ -n "${ofox_wf_missing}" ]]; then
    fail "the OrangeFox workflow is missing:${ofox_wf_missing}"
else
    fail "the OrangeFox workflow uses IFS=\$'\\t' read, which collapses empty TSV columns (like mixed vermagic)"
fi

note "old-release log fixes"
if grep -qF 'TW_DEFAULT_LANGUAGE := en' "${DEVICE_DIR}/BoardConfig.mk"; then
    pass "TW_DEFAULT_LANGUAGE is en (English default)"
else
    fail "BoardConfig.mk TW_DEFAULT_LANGUAGE is not en"
fi
if grep -qF 'prebuilt/haptics/firmware/aw8697_haptic.bin:recovery/root/vendor/firmware/aw8697_haptic.bin' "${DEVICE_DIR}/device.mk" &&
   [[ -f "${DEVICE_DIR}/prebuilt/haptics/firmware/aw8697_haptic.bin" ]] &&
   python3 - "${DEVICE_DIR}/prebuilt/haptics/firmware/aw8697_haptic.bin" <<'CHECKHASH'
import hashlib, sys
assert hashlib.sha256(open(sys.argv[1], 'rb').read()).hexdigest() == "7d331b2295fb098f521453382dab3011d442ae08f0aca1d1a680334ea92914b7"
CHECKHASH
then
    pass "SIH6887 firmware is tracked, hash-pinned and copied into the recovery ramdisk"
else
    fail "aw8697_haptic.bin is missing, has the wrong hash, or is not copied into recovery/root/vendor/firmware"
fi
if grep -qF 'SIH_ACTIVATE_FILE' "${DEVICE_DIR}/recovery/root/system/bin/load-touch-modules.sh" &&
   grep -qF 'vendor.rodin.haptics.ready 0' "${DEVICE_DIR}/recovery/root/system/bin/load-touch-modules.sh" &&
   ! grep -q '/usb_otg' "${DEVICE_DIR}/recovery/root/system/etc/twrp.flags"; then
    pass "haptics loader waits for the SIH activate sysfs node and disabled USB storage no longer probes /usb_otg"
else
    fail "haptics loader or twrp.flags still has the old-release defect"
fi
if grep -qF 'sih_haptic_688X/0-006b/activate' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'filename == "ar"' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'DATA_LOGS_DIR' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'def patch_usb_mtp_adb_fallback' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'def patch_weaver_timeout' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'patch-orangefox-recovery.py' "${ofox_workflow}"; then
    pass "the workflow applies the recovery-tree patcher for SIH haptics, legacy ar settings, full-/cache log fallback, mtp,adb ADB fallback and bounded Weaver wait"
else
    fail "the recovery source patcher or its workflow step is missing"
fi
if grep -qF 'def patch_first_stage_modules' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'Skipping release-specific kernel module dir' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'patch_first_stage_modules(root)' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py"; then
    pass "the source patcher blocks release-specific module directories from being used as major.minor fallbacks"
else
    fail "the source patcher is missing the first-stage module directory fallback guard"
fi
if sh -n "${DEVICE_DIR}/recovery/root/system/bin/load-touch-modules.sh" 2>/dev/null &&
   grep -qF "vermagic=[^[:space:]]*" "${DEVICE_DIR}/recovery/root/system/bin/load-touch-modules.sh" &&
   grep -qF '[ "${_mod_vermagic}" = "${KVER}" ]' "${DEVICE_DIR}/recovery/root/system/bin/load-touch-modules.sh"; then
    pass "the late module loader skips modules whose embedded vermagic does not match uname -r"
else
    fail "the late module loader can force-load release-mismatched modules"
fi

note "AOSP boot HAL supplement"
if grep -qF 'prebuilt/boot-hal/system/bin/hw/android.hardware.boot-service.mtk_recovery:recovery/root/system/bin/hw/android.hardware.boot-service.mtk_recovery' "${DEVICE_DIR}/device.mk" &&
   grep -qF 'prebuilt/boot-hal/system/lib64/libmtk_bsg.so:recovery/root/system/lib64/libmtk_bsg.so' "${DEVICE_DIR}/device.mk" &&
   grep -qF 'service rodin_boot_hal /system/bin/hw/android.hardware.boot-service.mtk_recovery' "${DEVICE_DIR}/recovery/root/init.recovery.mt6899.rc" &&
   python3 - "${DEVICE_DIR}/prebuilt/boot-hal" <<'CHECKBOOTHAL'
import hashlib, pathlib, sys
root = pathlib.Path(sys.argv[1])
expected = {
    "system/bin/hw/android.hardware.boot-service.mtk_recovery":
        "7849dab766646269b3860aba028552b16c88cd52ba7b4d3f1d8a10726229c78c",
    "system/lib64/libmtk_bsg.so":
        "820b7868ecb06a600427a8618ef8a7414e2020fe31757dc46ed02eef53da7a6e",
}
for rel, want in expected.items():
    got = hashlib.sha256((root / rel).read_bytes()).hexdigest()
    assert got == want, (rel, got)
CHECKBOOTHAL
then
    pass "the MediaTek BootControl HAL + libmtk_bsg supplement missing AOSP platform ramdisks and are pinned in device.mk"
else
    fail "the AOSP boot HAL supplement is missing, wrong-hash or not copied into recovery/root"
fi

note "pre-flash safety checker and Windows log helper"
safety_script="${DEVICE_DIR}/recovery/root/system/bin/rodin-safety-check"
safety_bat="${REPO_DIR}/tools/windows/rodin-flash-safety.bat"
safety_ps1="${REPO_DIR}/tools/windows/rodin-flash-safety.ps1"
if grep -qF 'prebuilt/boot-hal/system/bin/hw/android.hardware.boot-service.mtk_recovery:recovery/root/system/bin/hw/android.hardware.boot-service.mtk_recovery' "${DEVICE_DIR}/device.mk" &&
   grep -qF '$(DEVICE_PATH)/recovery/root/system/bin/rodin-safety-check:recovery/root/system/bin/rodin-safety-check' "${DEVICE_DIR}/device.mk"; then
    pass "device.mk installs the safety checker into the recovery ramdisk"
else
    fail "device.mk does not install the safety checker into the recovery ramdisk"
fi
if sh -n "${safety_script}" 2>/dev/null &&
   grep -qF 'RODIN-SAFETY:' "${safety_script}" &&
   grep -qF 'SAFE: automated checks passed; not a 100% guarantee' "${safety_script}" &&
   grep -qF 'UNSAFE: ' "${safety_script}" &&
   grep -qF 'rodin-safety-check base' "${DEVICE_DIR}/recovery/root/system/bin/load-touch-modules.sh"; then
    pass "the recovery safety checker parses, reports honest SAFE/WARNING/UNSAFE verdicts and runs at late-diagnostic startup"
else
    fail "the recovery safety checker is missing, unparsable or not wired into late diagnostics"
fi
if grep -qF 'def patch_safety_ui' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'ADD_ACTION(rodinsafety);' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'Rodin_Twinstall_Safety(path, safety_verdict)' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'function=\"rodinsafety\"' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'patch_safety_ui(root)' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py"; then
    pass "the source patcher wires the OrangeFox safety toast, confirmation-page checks and pre-install guard"
else
    fail "the source patcher is missing the safety UI or pre-install guard patches"
fi
if [[ -f "${safety_bat}" && -f "${safety_ps1}" ]] &&
   grep -qF 'rodin-flash-safety.ps1' "${safety_bat}" &&
   grep -qF 'SAFE: automated checks passed; not a 100% guarantee' "${safety_ps1}" &&
   grep -qF 'RODIN-SAFETY' "${safety_ps1}" &&
   python3 - "${safety_ps1}" <<'CHECKPS1'
import sys
src = open(sys.argv[1], encoding="ascii").read()
assert "function Show-Verdict" in src
assert "UNSAFE" in src and "WARNING" in src and "SAFE" in src
CHECKPS1
then
    pass "the Windows .bat/.ps1 helper exists, parses as ASCII and reports the same honest verdicts"
else
    fail "the Windows .bat/.ps1 safety helper is missing or incomplete"
fi
if grep -qF 'rodin-flash-safety.bat' "${ofox_workflow}" &&
   grep -qF 'rodin-flash-safety.ps1' "${ofox_workflow}" &&
   grep -qF 'pre-flash safety report is shown in OrangeFox' "${ofox_workflow}" &&
   grep -qF 'OrangeFox-rodin-Universal-KernelFlasher.zip' "${ofox_workflow}" &&
   grep -qF 'aarch64-linux-gnu-gcc -O2 -static' "${ofox_workflow}" &&
   grep -qF '41f04bdb4ee30a44e429c2c1131d5e8bb32b15f1' "${ofox_workflow}" &&
   grep -qF 'anykernel.sh' "${ofox_workflow}" &&
   grep -qF 'rodin_vbpatch' "${ofox_workflow}"; then
    pass "the workflow publishes the .bat/.ps1 helper, universal .img pair and KernelFlasher repack ZIP"
else
    fail "the workflow is missing the Windows safety helper or KernelFlasher repack ZIP build step"
fi

note "AVB footer room"
# avbtool writes its hash footer into the tail of the partition, so the image it
# signs has to stop 69632 bytes short of the partition end. That number is not
# obvious and the failure only shows after a full 50-minute build:
#   avbtool: Adding hash_footer failed: Image size of 67108864 exceeds maximum
#   image size of 67039232 in order to fit in a partition size of 67108864.
# The packer is therefore told to write just the page-aligned content
# (--no-pad) when the result will be signed, and avbtool pads it back to the
# partition size; an unsigned image keeps the full padding, because then it is
# the image that gets flashed.
boot_tool="${DEVICE_DIR}/tools/vendor_boot_tool.py"
reserve="$(sed -n 's/^AVB_FOOTER_RESERVE=\([0-9][0-9]*\).*/\1/p' "${boot_script}" | head -1)"
if [[ -n "${reserve}" ]] && (( reserve >= 69632 )); then
    pass "make-vendor-boot.sh reserves ${reserve} bytes for the AVB footer"
else
    fail "make-vendor-boot.sh no longer reserves room for the AVB footer"
fi
if grep -q 'PARTITION_SIZE - .*AVB_FOOTER_RESERVE' "${boot_script}" ||
   grep -q '^BUDGET=.*AVB_FOOTER_RESERVE' "${boot_script}"; then
    pass "the fragment budget accounts for the AVB footer"
else
    fail "the fragment budget ignores the AVB footer, so an oversized fragment would fail at signing instead"
fi

note "combined ramdisk limit and AVB shape"
# Protective packaging guard, not a measured physical-memory boundary. Prior
# tests changed contents as well as compressed size, and no live memory map or
# boot log establishes that reservation overlap caused those failures.
limit="$(sed -n 's/^COMBINED_RAMDISK_LIMIT=\([0-9][0-9]*\).*/\1/p' "${boot_script}" | head -1)"
if [[ "${limit}" == "62000000" ]] && grep -q 'combined < COMBINED_RAMDISK_LIMIT' "${boot_script}"; then
    pass "make-vendor-boot.sh enforces the protective ${limit}-byte combined-ramdisk guard"
else
    fail "make-vendor-boot.sh no longer enforces the ${limit:-configured} protective combined-ramdisk guard"
fi

# The stock image carries an unsigned AVB hash footer (algorithm NONE, 704-byte
# vbmeta). Preserve that baseline shape; acceptance of the AOSP test key has not
# been verified. This shape check is not a hardware boot or AVB-chain approval.
signed_code="$(grep -v '^[[:space:]]*#' "${boot_script}")"
if grep -q -- '--algorithm SHA256_RSA' <<< "${signed_code}" ||
   grep -q -- '--key' <<< "${signed_code}" ||
   grep -q 'testkey_rsa' <<< "${signed_code}"; then
    fail "make-vendor-boot.sh signs with a key again, which is not the shape the stock image uses"
else
    pass "the AVB footer is written unsigned, matching the stock image"
fi

note "first-stage fstab ownership"
# The recovery fragment is concatenated after the platform fragment, so any
# first_stage_ramdisk/fstab.mt6899 it carries replaces the firmware's own table.
# The tree used to install a 23-line copy there; it dropped mi_ext, the 25
# product/system overlay mounts and the avb_keys list, and the device stopped
# at the POCO logo even though every other check passed.
if grep -q 'recovery/root/first_stage_ramdisk/fstab.emmc' "${DEVICE_DIR}/device.mk" &&
   ! grep -q ':recovery/root/first_stage_ramdisk/fstab.mt6899' "${DEVICE_DIR}/device.mk"; then
    pass "device.mk installs the tree fstab only as fstab.emmc"
else
    fail "device.mk installs recovery/root/first_stage_ramdisk/fstab.mt6899, which shadows the HyperOS first-stage table"
fi
# The build copies recovery/root wholesale into the fragment, so the file may
# not exist in the tree under the platform's name at all -- a PRODUCT_COPY_FILES
# rule alone does not keep it out.
if [[ ! -e "${DEVICE_DIR}/recovery/root/first_stage_ramdisk/fstab.mt6899" ]]; then
    pass "the tree does not carry first_stage_ramdisk/fstab.mt6899"
else
    fail "recovery/root/first_stage_ramdisk/fstab.mt6899 exists; the build copies recovery/root into the fragment and it will shadow the platform table"
fi
if grep -q '^FORBIDDEN_RECOVERY_PATHS="' "${boot_script}" &&
   grep -q 'shadows' "${boot_script}" &&
   grep -q 'first_stage_ramdisk/fstab.mt6899' <<< "$(grep -A 2 '^FORBIDDEN_RECOVERY_PATHS="' "${boot_script}")"; then
    pass "make-vendor-boot.sh refuses a recovery fragment that shadows the platform fstab"
else
    fail "make-vendor-boot.sh no longer guards against a shadowed platform fstab"
fi
# And the platform input really has to be the firmware table that carries the
# HyperOS mounts, not a trimmed copy of our own.
platform_blob="${DEVICE_DIR}/prebuilt/vendor_ramdisk00"
if [[ -s "${platform_blob}" ]] && command -v python3 >/dev/null 2>&1; then
    if python3 - "${platform_blob}" "${HARNESS}/platform-fstab" "${DEVICE_DIR}/tools" <<'PY'
import sys
from pathlib import Path
blob, out, tools = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
sys.path.insert(0, tools)
import vendor_ramdisk as vr
payload = vr.read_blob(str(blob))[1]
for name, _mode, offset, size in vr.cpio_entries(payload):
    if name.removeprefix("./") == "first_stage_ramdisk/fstab.mt6899":
        out.write_bytes(payload[offset:offset + size])
        raise SystemExit(0)
raise SystemExit(1)
PY
       then
        if grep -q 'mi_ext' "${HARNESS}/platform-fstab" &&
           grep -q "lowerdir=/mnt/vendor/mi_ext" "${HARNESS}/platform-fstab"; then
            pass "prebuilt/vendor_ramdisk00 carries the HyperOS first-stage table (mi_ext + overlays)"
        else
            fail "prebuilt/vendor_ramdisk00 does not carry the HyperOS first-stage table"
        fi
    else
        fail "prebuilt/vendor_ramdisk00 does not carry the HyperOS first-stage table"
    fi
else
    echo "  skip  python3 or prebuilt/vendor_ramdisk00 missing, cannot inspect the platform fstab"
fi

note "branding and separate release assets"
if [[ -f "${DEVICE_DIR}/fox_rodin.mk" ]] &&
   grep -qF 'OF_MAINTAINER := nader' "${DEVICE_DIR}/fox_rodin.mk" &&
   grep -qF 'def install_branding' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'prebuilt/branding/maintainer.png' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   ! grep -qF 'splash_user.png' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   [[ ! -e "${DEVICE_DIR}/prebuilt/branding/splash_user.png" ]]; then
    pass "the maintainer name and About photo are wired into the OrangeFox theme (no splash photo)"
else
    fail "maintainer branding is missing from fox_rodin.mk, the patcher or prebuilt/branding, or the removed splash photo is referenced again"
fi
if grep -qF 'def install_arabic_language' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'prebuilt/fonts' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'DejaVuSans.ttf' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'type="fontoverride"' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   grep -qF 'transform_language_xml' "${DEVICE_DIR}/tools/patch-orangefox-recovery.py" &&
   [[ -s "${DEVICE_DIR}/prebuilt/fonts/DejaVuSans.ttf" ]]; then
    pass "the patcher bundles DejaVuSans, overrides the theme fonts and shapes ar_SA for the recovery renderer"
else
    fail "Arabic UI font override or ar_SA shaping is missing from the patcher or prebuilt/fonts"
fi
if grep -qF 'Publish individual release assets (no archive)' "${ofox_workflow}" &&
   grep -qF 'OrangeFox-rodin-*.img*' "${ofox_workflow}" &&
   grep -qF 'contents: write' "${ofox_workflow}" &&
   ! grep -qF 'Upload the image' "${ofox_workflow}"; then
    pass "the workflow publishes each OrangeFox-rodin image as a separate release asset (no image ZIP)"
else
    fail "workflow does not publish individual release assets without an image ZIP"
fi

note "release profiles"
# Four images: HOS/AOSP x AVB enabled/disabled. The disabled pair differs only
# in the first-stage fstab — the avb/avb_keys flags are removed and the platform
# fragment is repacked. HOS is recompressed with zstd (verbatim content, small
# enough to fit), while AOSP keeps its imported fragment and its own bootconfig.
for needle in \
    'vendor_boot-rodin-${name}-${suffix}.img' \
    'strip_fstab_avb' \
    'assert_no_fstab_avb' \
    'prepare_platform' \
    'import-aosp-vendor-boot.sh'; do
    if grep -qF "${needle}" "${boot_script}" || grep -qF "${needle}" "${DEVICE_DIR}/tools/import-aosp-vendor-boot.sh" 2>/dev/null; then
        pass "the packer carries: ${needle}"
    else
        fail "the packer lost: ${needle}"
    fi
done
if [[ -x "${DEVICE_DIR}/tools/import-aosp-vendor-boot.sh" ]] || [[ -f "${DEVICE_DIR}/tools/import-aosp-vendor-boot.sh" ]]; then
    if bash -n "${DEVICE_DIR}/tools/import-aosp-vendor-boot.sh" 2>/dev/null; then
        pass "import-aosp-vendor-boot.sh parses"
    else
        fail "import-aosp-vendor-boot.sh does not parse"
    fi
fi
# The AOSP profile must never silently reuse the HyperOS platform fragment.
if grep -q 'AOSP_PLATFORM_RAMDISK=' "${boot_script}" &&
   grep -q 'prebuilt/aosp/vendor_ramdisk00' "${boot_script}"; then
    pass "the AOSP profile reads its own platform ramdisk"
else
    fail "the AOSP profile has no separate platform input"
fi

if grep -qF '"--no-pad"' "${boot_tool}" &&
   grep -q 'pad=not args.no_pad' "${boot_tool}" &&
   grep -q 'target = limit if pad else' "${boot_tool}"; then
    pass "vendor_boot_tool.py can write an unpadded image for the signer"
else
    fail "vendor_boot_tool.py cannot write an unpadded image, so avbtool would have no room for its footer"
fi

if grep -q 'args+=(--no-pad)' "${boot_script}" &&
   grep -qF 'SIGN' <<< "$(grep -B 2 'args+=(--no-pad)' "${boot_script}")" &&
   grep -qF '"${args[@]}"' "${boot_script}"; then
    pass "the signer gets an unpadded image while an unsigned build stays padded"
else
    fail "make-vendor-boot.sh pads the image to the full partition before signing, which avbtool refuses"
fi

# An imported ROM profile may carry its own bootconfig. Check that the packer
# can preserve/write the section; AVB-disabled does not override boot state.
if grep -q 'bootconfig=None' "${boot_tool}" && grep -q -- '--bootconfig' "${boot_tool}" &&
   grep -q 'struct.pack_into("<I", header, 0x84C' "${boot_tool}"; then
    pass "vendor_boot_tool.py can write the vendor bootconfig section"
else
    fail "vendor_boot_tool.py cannot write a profile's vendor bootconfig"
fi

# Current profile choices, not a proven compression requirement: HOS uses
# Zstd PLATFORM; AOSP keeps its imported fragment or repacks its edited fstab
# with LZ4. Changing profiles requires updating these consistency assertions.
if grep -q 'build_profile HOS "${STOCK_IMAGE}" "${PLATFORM_RAMDISK}" "" "AVB-ENABLED" zstd 0' "${boot_script}" &&
   grep -q 'build_profile HOS "${STOCK_IMAGE}" "${PLATFORM_RAMDISK}" "" "AVB-DISABLED" zstd 1' "${boot_script}" &&
   grep -q '"AVB-ENABLED" keep 0' "${boot_script}" &&
   grep -q '"AVB-DISABLED" lz4 1' "${boot_script}"; then
    pass "HOS is recompressed with zstd while AOSP keeps its own platform fragment"
else
    fail "the configured per-profile platform codecs changed; review the profile and its assertions"
fi

# No boot-state override any more: the ROMs these images target simply do not
# run first-stage AVB, so stripping the fstab flags is the whole change.
if ! grep -q 'verifiedbootstate := "orange"' "${boot_script}"; then
    pass "the packer does not force the verified-boot state through a bootconfig"
else
    fail "make-vendor-boot.sh still writes a bootconfig override for the boot state"
fi

stock_image="${DEVICE_DIR}/prebuilt/vendor_boot_stock.img"
if [[ ! -s "${stock_image}" ]]; then
    echo "  skip  prebuilt/vendor_boot_stock.img is missing, cannot exercise --no-pad"
elif ! command -v python3 >/dev/null 2>&1; then
    echo "  skip  python3 is missing, cannot exercise --no-pad"
else
    padded="${HARNESS}/padded.img"
    unpadded="${HARNESS}/unpadded.img"
    if python3 "${boot_tool}" rebuild "${stock_image}" "${padded}" --strip-vbmeta >/dev/null 2>&1 &&
       python3 "${boot_tool}" rebuild "${stock_image}" "${unpadded}" --strip-vbmeta --no-pad >/dev/null 2>&1; then
        padded_size="$(stat -c %s "${padded}")"
        unpadded_size="$(stat -c %s "${unpadded}")"
        if (( padded_size == 67108864 && unpadded_size < 67108864 )) &&
           (( unpadded_size + ${reserve:-0} <= 67108864 )) &&
           python3 "${boot_tool}" info "${unpadded}" >/dev/null 2>&1; then
            pass "--no-pad leaves the footer room: ${unpadded_size} bytes unpadded, ${padded_size} padded"
        else
            fail "--no-pad did not stop the padding (${unpadded_size} vs ${padded_size} bytes)"
        fi
    else
        fail "vendor_boot_tool.py cannot rebuild the stock prebuilt image"
    fi
fi

note "AVB verification path"
# avbtool resolves the payload of a hash descriptor as
# <directory-of-the-image>/<partition_name>.img (AvbHashDescriptor.verify in
# avbtool.py). The image is assembled into out/target/product/rodin/, right next
# to the build's own vendor_boot.img, so verifying it there hashes that other
# file and fails with
#   sha256 digest of .../vendor_boot.img does not match digest in descriptor
# after a 40-minute build and a signing that worked. The validate step has to
# verify a copy that is the only vendor_boot.img in its directory.
validate_step="${HARNESS}/validate-step.txt"
if [[ -n "${YAML_PY}" ]]; then
    if "${YAML_PY}" - "${workflow}" > "${validate_step}" <<'PY'
import sys, yaml
with open(sys.argv[1]) as fh:
    data = yaml.safe_load(fh)
for step in data["jobs"]["build"]["steps"]:
    if step.get("name") == "Validate the image":
        sys.stdout.write(step["run"])
        break
else:
    sys.exit("no Validate the image step")
PY
    then
        if grep -q 'verify_dir="\$(mktemp -d)"' "${validate_step}" &&
           grep -qF 'cp -f "$image" "$verify_dir/' "${validate_step}" &&
           grep -qF 'verify_image --image "$verify_dir/' "${validate_step}"; then
            pass "the validate step verifies the image in a directory of its own"
        else
            fail "avbtool verifies the image beside the build's own vendor_boot.img, where it compares the footer against a different file"
        fi
        partition_name="$(sed -n 's/^[[:space:]]*--partition_name[[:space:]]*\([A-Za-z0-9_-]*\).*/\1/p' "${boot_script}" | head -1)"
        copy_name="$(sed -n 's/.*verify_dir\/\([A-Za-z0-9_-]*\.img\).*/\1/p' "${validate_step}" | head -1)"
        if [[ -n "${partition_name}" && "${copy_name}" == "${partition_name}.img" ]]; then
            pass "the verified copy is named after the signed partition (${copy_name})"
        else
            fail "the verified copy is ${copy_name:-nothing} but the descriptor names the ${partition_name:-unknown} partition, so avbtool would never look at the image it just signed"
        fi
    else
        echo "  skip  could not read the validate step out of the workflow"
    fi
else
    echo "  skip  no interpreter with PyYAML found, cannot read the validate step"
fi

note "exec bits"
# git keeps the executable bit in the index and nowhere else. This tree is
# edited from phones: Android's /sdcard reports every file as -rw-rw---- and the
# clone runs with core.filemode=false, so a local chmod is dropped silently and
# nothing local ever complains. On the runner that commits as mode 100644 and is
# fatal — step 16 executed tools/make-vendor-boot.sh directly and died with exit
# code 126, "Permission denied", after step 15 had already spent 50 minutes
# producing vendor_boot.img. Modes are read from the index because the index is
# what git writes into the commit.
index_modes="$(git -C "${REPO_DIR}" ls-files -s 2>/dev/null || true)"
if [[ -z "${index_modes}" ]]; then
    echo "  skip  not a git checkout, cannot read committed file modes"
else
    index_mode() { awk -v p="$1" '$4 == p { print $1; exit }' <<< "${index_modes}"; }

    # 1. Scripts the workflow runs in command position. `bash foo.sh` and
    #    `python3 foo.py` bring their own interpreter; a bare `foo.sh` needs the
    #    bit. Split each line on shell separators first so `if foo.sh; then`
    #    and `x && foo.sh` count as invocations too.
    direct_bad=""
    while IFS= read -r line; do
        [[ "${line}" =~ ^[[:space:]]*# ]] && continue
        line="${line%%#*}"
        while IFS= read -r seg; do
            seg="${seg#"${seg%%[![:space:]]*}"}"
            token="${seg%%[[:space:]]*}"
            # Only interpreted scripts: a `for f in a.img b.dtb` list also
            # starts a segment with a path, and binaries cannot carry a
            # shebang to run through.
            case "${token}" in */*.sh|*/*.py) ;; *) continue ;; esac
            mode="$(index_mode "${token}")"
            [[ -z "${mode}" ]] && continue
            [[ "${mode}" == "100755" ]] || direct_bad="${direct_bad} ${token}"
        done < <(tr ';|&(' '\n' <<< "${line}")
    done < <(cat "${REPO_DIR}/.github/workflows/orangefox-build.yml")
    if [[ -z "${direct_bad}" ]]; then
        pass "every script the workflows execute directly is committed 100755"
    else
        fail "workflow executes non-executable file(s):${direct_bad}"
    fi

    # 2. Keep executable bits as source-tree hygiene, not packed-mode proof:
    #    Android mkbootfs/fs_config can normalize bin paths to 0755. The cached
    #    six vendor entrypoints are executable despite /sdcard reporting 0660.
    #    Verify actual cpio modes/owners, directory traversal and SELinux before
    #    execution; neither this Git-index check nor source chmod covers that.
    if [[ -n "${dests:-}" && -n "${sources:-}" ]]; then
        read -r -a src_list <<< "${sources}"
        read -r -a dst_list <<< "${dests}"
        bin_bad=""
        for i in "${!dst_list[@]}"; do
            case "${dst_list[$i]}" in
                */bin/*) ;;
                *) continue ;;
            esac
            rel="${src_list[$i]#${REPO_DIR}/}"
            mode="$(index_mode "${rel}")"
            [[ -z "${mode}" ]] && continue
            [[ "${mode}" == "100755" ]] || bin_bad="${bin_bad} ${rel}"
        done
        if [[ -z "${bin_bad}" ]]; then
            pass "every file installed into a bin/ directory is committed 100755"
        else
            fail "installed into bin/ but committed non-executable:${bin_bad}"
        fi
    else
        echo "  skip  copy list unavailable, bin/ exec bits unchecked"
    fi
fi

note "AVB fingerprint and region"
# The footer property names the firmware the platform fragment came from. The
# build's own fingerprint is not the same thing. It previously named a Chinese
# revision while the baseline was Global OS3.0.302.0.WOJMIXM. Copying the stock
# footer property prevents that metadata mismatch; it does not independently
# establish the provenance of every blob/module or make region mixing safe.
if grep -q 'vendor_boot_tool.py" avb-prop' "${boot_script}" &&
   grep -q 'com.android.build.vendor_boot.fingerprint' "${boot_script}"; then
    pass "make-vendor-boot.sh copies the AVB fingerprint out of the stock footer"
else
    fail "make-vendor-boot.sh no longer reads the AVB fingerprint from the stock image"
fi
if [[ -s "${stock_image}" ]] &&
   python3 "${boot_tool}" avb-prop "${stock_image}" \
       com.android.build.vendor_boot.fingerprint > "${HARNESS}/stock-fingerprint" 2>/dev/null; then
    stock_fp="$(cat "${HARNESS}/stock-fingerprint")"
    if [[ "${stock_fp}" == *WOJMIXM* ]]; then
        pass "the stock footer names the global dump (…${stock_fp: -24})"
    else
        fail "the stock prebuilt is not the global MIXM image: ${stock_fp}"
    fi
    region_bad=""
    for product in twrp_rodin.mk; do
        if grep -vE '^[[:space:]]*#' "${DEVICE_DIR}/${product}" 2>/dev/null | grep -q 'WOJCNXM'; then
            region_bad="${region_bad} ${product}"
        fi
    done
    if [[ -z "${region_bad}" ]]; then
        pass "the product fingerprints do not name a different region than the prebuilts"
    else
        fail "${region_bad# } name the Chinese WOJCNXM revision while the prebuilts are global"
    fi
else
    echo "  skip  no stock image with an AVB footer, cannot read its fingerprint"
fi

note "OrangeFox product"
# The OrangeFox product must stay separate from the PBRP product: same board
# values, different product inheritance, API level and packer. These are
# structural checks; they do not prove the build compiles.
ofox_product="${DEVICE_DIR}/twrp_rodin.mk"
ofox_board="${DEVICE_DIR}/fox_rodin.mk"
ofox_problem=""
for needle in \
    'vendor/twrp/config/common.mk' \
    'device/xiaomi/rodin/device.mk' \
    'product/core_64_bit.mk' \
    'product/full_base.mk' \
    'PRODUCT_SHIPPING_API_LEVEL := 35' \
    'PRODUCT_OTA_ENFORCE_VINTF_KERNEL_REQUIREMENTS := false' \
    'OS3.0.302.0.WOJMIXM'
do
    grep -qF -- "${needle}" "${ofox_product}" || ofox_problem="${ofox_problem} ${needle}"
done
if [[ -z "${ofox_problem}" ]]; then
    pass "twrp_rodin.mk inherits the OrangeFox common config at measured API 35"
else
    fail "twrp_rodin.mk is missing:${ofox_problem}"
fi

ofox_problem=""
for needle in \
    'FOX_TARGET_DEVICES := rodin' \
    'OF_USE_LZ4_COMPRESSION := 1' \
    'OF_ENABLE_LPTOOLS := 1' \
    'OF_USE_LEGACY_BATTERY_SERVICES := 1' \
    'OF_SCREEN_H := 2400'
do
    grep -qF -- "${needle}" "${ofox_board}" || ofox_problem="${ofox_problem} ${needle}"
done
if [[ -z "${ofox_problem}" ]]; then
    pass "fox_rodin.mk carries the reviewed board flags"
else
    fail "fox_rodin.mk is missing:${ofox_problem}"
fi

product_problem=""
grep -qF '$(LOCAL_DIR)/twrp_rodin.mk' "${DEVICE_DIR}/AndroidProducts.mk" ||
    product_problem="${product_problem} AndroidProducts.mk"
grep -qF 'lunch twrp_rodin-bp2a-eng' "${REPO_DIR}/.github/workflows/orangefox-build.yml" ||
    product_problem="${product_problem} workflow-lunch"
grep -qF 'vendor/twrp/config/common.mk' "${DEVICE_DIR}/vendorsetup.sh" ||
    product_problem="${product_problem} vendorsetup-gate"
if [[ -z "${product_problem}" ]]; then
    pass "the OrangeFox product is registered and its env exports are gated"
else
    fail "the OrangeFox product registration is incomplete:${product_problem}"
fi

note "diagnostics keep the recovery payload"
# The platform fragment is also where the stock recovery lives, so a blind
# "remove everything the platform owns" rule would replace PBRP's recovery with
# the stock one in the two cleaned diagnostic images. The keep list has to name
# the recovery payload and must not name system/bin/init, which is the whole
# point of the cleanup.
owned_paths="$(sed -n '/^RECOVERY_OWNED_PATHS="/,/^"$/p' "${boot_script}" | sed '1d;$d')"
if [[ -z "${owned_paths}" ]]; then
    fail "cannot read RECOVERY_OWNED_PATHS out of make-vendor-boot.sh"
elif grep -qxF 'system/bin/recovery' <<< "${owned_paths}" &&
     grep -qxF 'system/bin/init' <<< "${owned_paths}"; then
    fail "the clean-image keep list keeps system/bin/init, so the cleanup would do nothing"
elif ! grep -qxF 'system/bin/recovery' <<< "${owned_paths}"; then
    fail "the clean-image keep list drops PBRP's own recovery binary"
else
    pass "the clean images keep the recovery payload but not system/bin/init"
fi

note "recovery runtime, packaging and collection regression tests"
if python3 -m unittest discover -s "${REPO_DIR}/tools/tests"; then
    pass "runtime, disposable packaging and reference-only collection tests pass"
else
    fail "recovery tool regression tests failed"
fi
if ! grep -qxF 'system/lib64/libprotobuf-cpp-lite.so' <<< "${trim_paths:-}" &&
   grep -qxF 'system/lib64/libprotobuf-cpp-lite.so' <<< "${recovery_essentials:-}"; then
    pass "the trim preserves PBRP's required protobuf library"
else
    fail "PBRP needs its own protobuf library; the trim may not replace it with stock"
fi

note "summary"
printf 'checks: %d, failures: %d\n' "${CHECKS}" "${FAILURES}"
if [[ "${FAILURES}" -gt 0 ]]; then
    exit 1
fi
echo "tree consistency only; hardware boot is not certified"
