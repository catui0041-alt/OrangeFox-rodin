#!/system/bin/sh
#
# Smart Multi-GKI Kernel Module Loader & Diagnostics for Xiaomi rodin (MT6899).
#
# Modes:
#   load (default) — load touch (Xiaomi Touch + SCP + Goodix + FocalTech) and
#                    Secure Element (nxp_i2c + p73) modules in dependency order.
#   wait-touch     — wait briefly for touch input registration and log devices.
#   haptics        — load si_haptic.ko after touch initialization completes so
#                    haptics probing never races with panel/touch setup.
#   usb-early      — wait (bounded) for adbd FunctionFS readiness, arm the UDC
#                    peripheral role, and bind the platform-created ConfigFS
#                    ADB gadget before boot. Never creates a second gadget.
#   tee-wait       — bounded wait for tee-supplicant, then settle it.
#   se-nodes-wait  — bounded wait for /dev/nq-nci and /dev/p73.
#   keymint-wait   — bounded wait for stable KeyMint + Gatekeeper startup.
#   crypto-ready   — bounded wait for keystore2's registration log marker.
#   late           — delayed, size-bounded recovery diagnostic snapshot.
#
# Kernel compatibility:
#   Searches /lib/modules/<uname -r>, mounted /vendor_dlkm/lib/modules and flat
#   /lib/modules in that order. Exact vermagic match wins first; otherwise an
#   older module sharing the Android 15 GKI KMI contract (-android15-8-, same
#   major.minor, patch <= running patch) is accepted. Non-GKI custom kernels
#   still require an exact match; mismatched copies are logged and skipped.

MODE="${1:-load}"
LOG="${RODIN_MODULE_LOG:-/tmp/rodin-recovery-diag.log}"
PROC_MODULES="${RODIN_PROC_MODULES:-/proc/modules}"
SYS_INPUT="${RODIN_SYS_INPUT:-/sys/class/input}"
INSMOD_BIN="${RODIN_INSMOD:-insmod}"
RMMOD_BIN="${RODIN_RMMOD:-rmmod}"
SETPROP_BIN="${RODIN_SETPROP:-setprop}"
GETPROP_BIN="${RODIN_GETPROP:-getprop}"
LOGCAT_BIN="${RODIN_LOGCAT:-logcat}"
LPTOOLS_BIN="${RODIN_LPTOOLS_BIN:-}"
MAPPER_DIR="${RODIN_MAPPER_DIR:-/dev/block/mapper}"
SUPER_DEV="${RODIN_SUPER_DEV:-/dev/block/by-name/super}"
VENDOR_DLKM_DIR="${RODIN_VENDOR_DLKM_DIR:-/vendor_dlkm}"
MOUNT_BIN="${RODIN_MOUNT_BIN:-mount}"
UMOUNT_BIN="${RODIN_UMOUNT_BIN:-umount}"
LATE_LOG="${RODIN_LATE_LOG:-/tmp/rodin-recovery-late.log}"
TEE_WAIT_ATTEMPTS="${RODIN_TEE_WAIT_ATTEMPTS:-20}"
TEE_WAIT_STEP="${RODIN_TEE_WAIT_STEP:-0.2}"
TEE_SETTLE="${RODIN_TEE_SETTLE:-0.5}"
SE_NODE_DIR="${RODIN_SE_NODE_DIR:-/dev}"
SE_NODE_WAIT_ATTEMPTS="${RODIN_SE_NODE_WAIT_ATTEMPTS:-20}"
SE_NODE_WAIT_STEP="${RODIN_SE_NODE_WAIT_STEP:-0.2}"
KEYMINT_WAIT_ATTEMPTS="${RODIN_KEYMINT_WAIT_ATTEMPTS:-50}"
KEYMINT_WAIT_STEP="${RODIN_KEYMINT_WAIT_STEP:-0.2}"
KEYMINT_SETTLE="${RODIN_KEYMINT_SETTLE:-0.3}"
CRYPTO_WAIT_ATTEMPTS="${RODIN_CRYPTO_WAIT_ATTEMPTS:-16}"
CRYPTO_WAIT_STEP="${RODIN_CRYPTO_WAIT_STEP:-0.5}"
LATE_DIAG_DELAY="${RODIN_LATE_DIAG_DELAY:-8}"
UDC_DIR="${RODIN_UDC_DIR:-/sys/class/udc}"
USB_GADGET_DIR="${RODIN_USB_GADGET_DIR:-/config/usb_gadget/g1}"
USB_FFS_ADB_DIR="${RODIN_USB_FFS_ADB_DIR:-/dev/usb-ffs/adb}"
USB_ROLE_FILE="${RODIN_USB_ROLE_FILE:-/sys/class/usb_role/11201000.usb0-role-switch/role}"
USB_WAIT_ATTEMPTS="${RODIN_USB_WAIT_ATTEMPTS:-25}"
USB_WAIT_STEP="${RODIN_USB_WAIT_STEP:-0.2}"
SIH_ACTIVATE_FILE="${RODIN_HAPTIC_ACTIVATE:-/sys/bus/i2c/drivers/sih_haptic_688X/0-006b/activate}"
HAPTIC_WAIT_ATTEMPTS="${RODIN_HAPTIC_WAIT_ATTEMPTS:-20}"
HAPTIC_WAIT_STEP="${RODIN_HAPTIC_WAIT_STEP:-0.1}"
KVER="${RODIN_KVER:-$(uname -r)}"
MODULE_DIRS="${RODIN_MODULE_DIRS:-/lib/modules/${KVER} /lib/modules ${VENDOR_DLKM_DIR}/lib/modules /lib/modules/rodin-fallback}"

mkdir -p "$(dirname "${LOG}")" 2>/dev/null || true

log() {
    printf '[rodin-mod:%s] %s\n' "${MODE}" "$*" >> "${LOG}" 2>/dev/null || true
}

set_prop_safe() {
    if command -v "${SETPROP_BIN}" >/dev/null 2>&1; then
        "${SETPROP_BIN}" "$1" "$2" >/dev/null 2>&1 || true
    fi
}

get_prop() {
    if command -v "${GETPROP_BIN}" >/dev/null 2>&1; then
        "${GETPROP_BIN}" "$1" 2>/dev/null || true
    fi
}

service_running() {
    [ "$(get_prop "init.svc.$1")" = "running" ]
}

log_service_snapshot() {
    if ! command -v "${GETPROP_BIN}" >/dev/null 2>&1; then
        return 0
    fi
    for svc in servicemanager logd rodin_boot_hal keystore2 se_omapi adbd rodin_tee_supplicant rodin_keymint_mitee rodin_gatekeeper_mitee rodin_secure_element rodin_weaver_nxp rodin_touchfeature; do
        val="$(get_prop "init.svc.${svc}")"
        log "svc ${svc}=${val:-unset}"
    done
}

log_node_snapshot() {
    for node in /dev/tee0 /dev/teepriv0 /dev/rpmb0 /dev/p73 /dev/nq-nci /system/etc/vintf/manifest.xml /vendor/etc/vintf/manifest.xml; do
        if [ -e "${node}" ]; then
            log "present ${node}"
        else
            log "absent  ${node}"
        fi
    done
}

norm_name() {
    _nn="$1"
    case "${_nn}" in
        *-*)
            while [ "${_nn}" != "${_nn#*-}" ]; do
                _nn="${_nn%%-*}_${_nn#*-}"
            done
            ;;
    esac
    printf '%s' "${_nn}"
}

is_loaded() {
    want="$(norm_name "$1")"
    [ -r "${PROC_MODULES}" ] || return 1
    while read -r _il_mod _il_rest; do
        [ "${_il_mod}" = "${want}" ] && return 0
        case "${_il_mod}" in
            *-*)
                _il_n="${_il_mod}"
                while [ "${_il_n}" != "${_il_n#*-}" ]; do
                    _il_n="${_il_n%%-*}_${_il_n#*-}"
                done
                [ "${_il_n}" = "${want}" ] && return 0
                ;;
        esac
    done < "${PROC_MODULES}"
    return 1
}

module_vermagic() {
    _mod_vm_line="$(grep -a -o 'vermagic=[^[:space:]]*' "$1" 2>/dev/null | head -n 1)"
    printf '%s' "${_mod_vm_line#vermagic=}"
}

_RODIN_KERNEL_ACCEPTS_GKI=""

kernel_accepts_gki_modules() {
    if [ -n "${_RODIN_KERNEL_ACCEPTS_GKI}" ]; then
        [ "${_RODIN_KERNEL_ACCEPTS_GKI}" = "1" ]
        return $?
    fi
    _RODIN_KERNEL_ACCEPTS_GKI=0
    [ -r "${PROC_MODULES}" ] || return 1
    _gki_rv="${KVER%%-*}"
    _gki_rm="${_gki_rv%.*}"
    _gki_rp="${_gki_rv##*.}"
    case "${_gki_rp}" in ''|*[!0-9]*) return 1 ;; esac
    _lm_count=0
    while read -r _lm_name _lm_rest; do
        [ -n "${_lm_name}" ] || continue
        _lm_count=$((_lm_count + 1))
        [ "${_lm_count}" -le 40 ] || break
        _lm_dash="${_lm_name}"
        while [ "${_lm_dash}" != "${_lm_dash#*_}" ]; do
            _lm_dash="${_lm_dash%%_*}-${_lm_dash#*_}"
        done
        for _lm_dir in ${MODULE_DIRS}; do
            for _lm_base in "${_lm_name}" "${_lm_dash}"; do
                _lm_ko="${_lm_dir}/${_lm_base}.ko"
                [ -f "${_lm_ko}" ] || continue
                _lm_vm="$(module_vermagic "${_lm_ko}")"
                [ -n "${_lm_vm}" ] || continue
                [ "${_lm_vm}" != "${KVER}" ] || continue
                case "${_lm_vm}" in *-android15-8-*) ;; *) continue ;; esac
                _lm_mv="${_lm_vm%%-*}"
                _lm_mm="${_lm_mv%.*}"
                _lm_mp="${_lm_mv##*.}"
                [ "${_lm_mm}" = "${_gki_rm}" ] || continue
                case "${_lm_mp}" in ''|*[!0-9]*) continue ;; esac
                if [ "${_lm_mp}" -le "${_gki_rp}" ]; then
                    _RODIN_KERNEL_ACCEPTS_GKI=1
                    log "detected permissive/GKI-compat custom kernel (${KVER}) via loaded module ${_lm_name} (${_lm_vm})"
                    return 0
                fi
            done
        done
    done < "${PROC_MODULES}"
    return 1
}

is_gki_kmi_compatible() {
    _gki_mod="$1"
    _gki_run="$2"
    case "${_gki_mod}" in *-android15-8-*) ;; *) return 1 ;; esac
    case "${_gki_run}" in
        *-android15-8-*) ;;
        *)
            kernel_accepts_gki_modules || return 1
            ;;
    esac
    _gki_mv="${_gki_mod%%-*}"
    _gki_rv="${_gki_run%%-*}"
    _gki_mm="${_gki_mv%.*}"
    _gki_rm="${_gki_rv%.*}"
    [ "${_gki_mm}" = "${_gki_rm}" ] || return 1
    _gki_mp="${_gki_mv##*.}"
    _gki_rp="${_gki_rv##*.}"
    case "${_gki_mp}" in ''|*[!0-9]*) return 1 ;; esac
    case "${_gki_rp}" in ''|*[!0-9]*) return 1 ;; esac
    [ "${_gki_mp}" -le "${_gki_rp}" ]
}

find_module_file() {
    base="$1"
    _compat_ko=""
    _compat_vm=""
    # Single pass: return exact vermagic match immediately; remember first GKI KMI fallback.
    for dir in ${MODULE_DIRS}; do
        _mod_candidate="${dir}/${base}.ko"
        [ -f "${_mod_candidate}" ] || continue
        _mod_vermagic="$(module_vermagic "${_mod_candidate}")"
        if [ "${_mod_vermagic}" = "${KVER}" ]; then
            printf '%s\n' "${_mod_candidate}"
            return 0
        fi
        if is_gki_kmi_compatible "${_mod_vermagic}" "${KVER}"; then
            if [ -z "${_compat_ko}" ]; then
                _compat_ko="${_mod_candidate}"
                _compat_vm="${_mod_vermagic}"
            fi
        else
            log "skip ${base}: vermagic '${_mod_vermagic:-missing}' != kernel '${KVER}' (${_mod_candidate})"
        fi
    done
    if [ -n "${_compat_ko}" ]; then
        log "compat ${base}: vermagic '${_compat_vm}' -> kernel '${KVER}' (${_compat_ko})"
        printf '%s\n' "${_compat_ko}"
        return 0
    fi
    return 1
}

load_module() {
    name="$1"
    if is_loaded "${name}"; then
        log "skip ${name}: already loaded"
        return 0
    fi
    ko="$(find_module_file "${name}" || true)"
    if [ -z "${ko}" ]; then
        log "miss ${name}: not found in (${MODULE_DIRS})"
        return 1
    fi
    if "${INSMOD_BIN}" "${ko}" >> "${LOG}" 2>&1; then
        log "ok   ${name} <- ${ko}"
        return 0
    else
        rc=$?
        log "fail ${name} <- ${ko} (rc=${rc})"
        return "${rc}"
    fi
}

MOUNTED_VENDOR_DLKM=0
MAPPED_VENDOR_DLKM=""

resolve_lptools() {
    if [ -n "${LPTOOLS_BIN}" ]; then
        if [ -x "${LPTOOLS_BIN}" ]; then
            printf '%s\n' "${LPTOOLS_BIN}"
            return 0
        fi
        if command -v "${LPTOOLS_BIN}" >/dev/null 2>&1; then
            command -v "${LPTOOLS_BIN}"
            return 0
        fi
        return 1
    fi
    for _cand in lptools lptools_static /system/bin/lptools /system/bin/lptools_static; do
        if [ -x "${_cand}" ]; then
            printf '%s\n' "${_cand}"
            return 0
        fi
        if command -v "${_cand}" >/dev/null 2>&1; then
            command -v "${_cand}"
            return 0
        fi
    done
    return 1
}

vendor_dlkm_has_kos() {
    for _vk in "${VENDOR_DLKM_DIR}"/lib/modules/*.ko; do
        [ -f "${_vk}" ] && return 0
    done
    return 1
}

try_mount_vendor_dlkm_ro() {
    # Skip automatic mounting when tests override MODULE_DIRS or when disabled.
    [ -z "${RODIN_MODULE_DIRS:-}" ] || return 1
    [ "${RODIN_ALLOW_DLKM_MOUNT:-1}" = "1" ] || return 1
    vendor_dlkm_has_kos && return 0
    command -v "${MOUNT_BIN}" >/dev/null 2>&1 || return 1
    _dlkm_slot="$(get_prop ro.boot.slot_suffix)"
    mkdir -p "${VENDOR_DLKM_DIR}" 2>/dev/null || true
    for _dlkm_dev in \
        "/dev/block/by-name/vendor_dlkm" \
        "${MAPPER_DIR}/vendor_dlkm${_dlkm_slot}" \
        "${MAPPER_DIR}/vendor_dlkm"
    do
        [ -e "${_dlkm_dev}" ] || continue
        for _dlkm_fs in erofs ext4; do
            if "${MOUNT_BIN}" -t "${_dlkm_fs}" -o ro "${_dlkm_dev}" "${VENDOR_DLKM_DIR}" >> "${LOG}" 2>&1; then
                MOUNTED_VENDOR_DLKM=1
                log "mounted ${_dlkm_dev} (${_dlkm_fs}, ro) -> ${VENDOR_DLKM_DIR} for running-kernel modules"
                return 0
            fi
        done
    done
    _lptools="$(resolve_lptools || true)"
    if [ -n "${_lptools}" ] && [ -e "${SUPER_DEV}" ]; then
        for _part in "vendor_dlkm${_dlkm_slot}" "vendor_dlkm"; do
            [ -n "${_part}" ] || continue
            if [ "${_part}" = "vendor_dlkm" ] && [ -z "${_dlkm_slot}" ]; then
                continue
            fi
            [ ! -e "${MAPPER_DIR}/${_part}" ] || continue
            if "${_lptools}" map "${_part}" >> "${LOG}" 2>&1 && [ -e "${MAPPER_DIR}/${_part}" ]; then
                for _dlkm_fs in erofs ext4; do
                    if "${MOUNT_BIN}" -t "${_dlkm_fs}" -o ro "${MAPPER_DIR}/${_part}" "${VENDOR_DLKM_DIR}" >> "${LOG}" 2>&1; then
                        MOUNTED_VENDOR_DLKM=1
                        MAPPED_VENDOR_DLKM="${_part}"
                        log "mapped and mounted ${_part} (${_dlkm_fs}, ro) -> ${VENDOR_DLKM_DIR} for running-kernel modules"
                        return 0
                    fi
                done
                "${_lptools}" unmap "${_part}" >> "${LOG}" 2>&1 || true
            fi
        done
    fi
    log "warn: could not mount vendor_dlkm ro for running-kernel modules"
    return 1
}

cleanup_vendor_dlkm_ro() {
    if [ "${MOUNTED_VENDOR_DLKM}" = "1" ]; then
        "${UMOUNT_BIN}" "${VENDOR_DLKM_DIR}" >> "${LOG}" 2>&1 || log "warn: failed to unmount ${VENDOR_DLKM_DIR}"
        MOUNTED_VENDOR_DLKM=0
    fi
    if [ -n "${MAPPED_VENDOR_DLKM}" ]; then
        _lptools="$(resolve_lptools || true)"
        if [ -n "${_lptools}" ]; then
            "${_lptools}" unmap "${MAPPED_VENDOR_DLKM}" >> "${LOG}" 2>&1 || log "warn: failed to unmap ${MAPPED_VENDOR_DLKM}"
        fi
        MAPPED_VENDOR_DLKM=""
    fi
}

has_exact_module_or_loaded() {
    is_loaded "$1" && return 0
    for _hd in ${MODULE_DIRS}; do
        _hc="${_hd}/$1.ko"
        [ -f "${_hc}" ] || continue
        [ "$(module_vermagic "${_hc}")" = "${KVER}" ] && return 0
    done
    return 1
}

case "${MODE}" in
    load)
        log "=== start kernel=${KVER} ==="
        # SCP first: the touch drivers depend on SCP symbols/state and the
        # reference recovery load list orders scp.ko before touch modules.
        # Keep this before mounting /vendor_dlkm: on custom kernels (e.g.
        # Halcyon 6.6.143-kana-vane-hota) insmod'ing /vendor_dlkm/lib/modules/scp.ko
        # panics inside scp_region_info_init() during recovery boot.
        load_module scp || true
        # Core touch framework, then probe both supported rodin display touch
        # controllers (Goodix & FocalTech). The absent panel's driver exits
        # harmlessly while the active one binds.
        load_module xiaomi_touch_rodin || true
        # Legacy recovery THP touch driver (gt9966_rec.ko -> module name "gt9966")
        # carried in some custom-kernel vendor_boot images (e.g. Yuki 6.6.144)
        # registers "goodix_ts" during first-stage init without its config bin,
        # blocking goodix_core_rodin with "Driver 'goodix_ts' is already registered".
        # Replace it ONLY when a compatible goodix_core_rodin.ko is available.
        if (is_loaded gt9966 || is_loaded gt9966_rec) && [ -n "$(find_module_file goodix_core_rodin || true)" ]; then
            for _legacy_gt in gt9966 gt9966_rec; do
                if is_loaded "${_legacy_gt}"; then
                    if "${RMMOD_BIN}" "${_legacy_gt}" >> "${LOG}" 2>&1; then
                        log "unloaded legacy ${_legacy_gt} so goodix_core_rodin can bind"
                    else
                        log "warn: failed to unload legacy ${_legacy_gt}"
                    fi
                fi
            done
        fi
        load_module goodix_core_rodin || true
        load_module focaltech_touch_rodin || true

        # On custom non-GKI kernels (e.g. Halcyon kana-vane-hota whose
        # module_layout CRC differs from Android 15 GKI), the prebuilt
        # nxp_i2c.ko/p73.ko cannot load; temporarily mount the ROM's own
        # /vendor_dlkm read-only to load ONLY exact-kernel SE/Weaver copies,
        # then unmount and unmap it.
        if ! has_exact_module_or_loaded nxp_i2c || ! has_exact_module_or_loaded p73; then
            try_mount_vendor_dlkm_ro || true
        fi

        # Secure Element / Weaver kernel drivers (nxp_i2c must precede p73).
        load_module nxp_i2c || true
        load_module p73 || true

        cleanup_vendor_dlkm_ro
        set_prop_safe vendor.rodin.modules.ready 1
        log "=== load complete ==="
        exit 0
        ;;

    wait-touch)
        log "waiting for touch input device registration"
        found=0
        attempt=0
        max_attempts="${RODIN_TOUCH_WAIT_ATTEMPTS:-20}"
        sleep_step="${RODIN_TOUCH_WAIT_STEP:-0.2}"
        while [ "${attempt}" -lt "${max_attempts}" ]; do
            for name_file in "${SYS_INPUT}"/input*/name; do
                [ -r "${name_file}" ] || continue
                dev_name="$(cat "${name_file}" 2>/dev/null || true)"
                case "${dev_name}" in
                    *[Gg]oodix*|*[Ff]ocal*|*fts*|*xiaomi_touch*|*[Tt]ouch*|*gt9*|*nt36*)
                        log "touch input ready: ${dev_name} (${name_file})"
                        found=1
                        break
                        ;;
                esac
            done
            [ "${found}" -eq 1 ] && break
            attempt=$((attempt + 1))
            sleep "${sleep_step}" 2>/dev/null || sleep 1
        done

        if [ "${found}" -eq 0 ]; then
            log "warn: no matching touch input name seen within wait window; listing inputs"
            for name_file in "${SYS_INPUT}"/input*/name; do
                [ -r "${name_file}" ] || continue
                log "input: $(cat "${name_file}" 2>/dev/null || true)"
            done
        fi
        log_service_snapshot
        log_node_snapshot
        set_prop_safe vendor.rodin.touch.ready 1
        exit 0
        ;;

    haptics)
        log "loading haptics module after touch ready"
        if ! has_exact_module_or_loaded si_haptic; then
            try_mount_vendor_dlkm_ro || true
        fi
        if load_module si_haptic; then
            cleanup_vendor_dlkm_ro
            attempt=0
            bound=0
            while [ "${attempt}" -lt "${HAPTIC_WAIT_ATTEMPTS}" ]; do
                if [ -e "${SIH_ACTIVATE_FILE}" ]; then
                    bound=1
                    break
                fi
                sleep "${HAPTIC_WAIT_STEP}"
                attempt=$((attempt + 1))
            done
            if [ "${bound}" = "1" ]; then
                log "haptics bound at ${SIH_ACTIVATE_FILE} (attempt=$((attempt + 1)))"
                set_prop_safe vendor.rodin.haptics.ready 1
            else
                log "haptics driver loaded but ${SIH_ACTIVATE_FILE} is missing"
                set_prop_safe vendor.rodin.haptics.ready 0
            fi
        else
            cleanup_vendor_dlkm_ro
            log "haptics module failed to load"
            set_prop_safe vendor.rodin.haptics.ready 0
        fi
        exit 0
        ;;

    usb-early)
        log "waiting for adbd FunctionFS readiness"
        attempt=0
        ffs_ready=0
        while [ "${attempt}" -lt "${USB_WAIT_ATTEMPTS}" ]; do
            if [ "$(get_prop sys.usb.ffs.ready)" = "1" ]; then
                ffs_ready=1
                log "adbd set sys.usb.ffs.ready=1 (attempt=$((attempt + 1)))"
                break
            fi
            attempt=$((attempt + 1))
            sleep "${USB_WAIT_STEP}" 2>/dev/null || sleep 1
        done

        if [ "${ffs_ready}" -ne 1 ]; then
            log "warn: sys.usb.ffs.ready not set within wait window"
            log_service_snapshot
            if [ -d "${USB_FFS_ADB_DIR}" ]; then
                ls -l "${USB_FFS_ADB_DIR}" >> "${LOG}" 2>&1 || true
            else
                log "absent ${USB_FFS_ADB_DIR}"
            fi
            set_prop_safe vendor.rodin.usb.ready 0
            exit 0
        fi

        controller="$(get_prop sys.usb.controller)"
        if [ -z "${controller}" ]; then
            controller="11201000.usb0"
        fi
        if [ ! -d "${UDC_DIR}/${controller}" ]; then
            # With the DTB USB-offload node property removed, mtu3/xHCI should
            # register this UDC in recovery. Log enough state to tell a missing
            # module/driver from a gadget bug if it still does not appear.
            log "warn: configured UDC missing: ${UDC_DIR}/${controller}"
            log "dmesg/usb module state (filtered):"
            for mod in mtu3 xhci_mtk_hcd_v2 extcon_mtk_usb usb_boost mux_switch usb_meta usb_dp_selector; do
                if [ -r "${PROC_MODULES}" ] && grep -q "^${mod} " "${PROC_MODULES}" 2>/dev/null; then
                    grep "^${mod} " "${PROC_MODULES}" >> "${LOG}" 2>&1 || true
                else
                    log "module ${mod}: not loaded"
                fi
            done
            if command -v dmesg >/dev/null 2>&1; then
                dmesg 2>/dev/null | grep -i -E 'mtu3|xhci|extcon|usb|offload|vermagic|disagrees' | tail -n 40 >> "${LOG}" 2>&1 || true
            fi
            for cand in "${UDC_DIR}"/*; do
                [ -d "${cand}" ] || continue
                controller="${cand##*/}"
                log "warn: configured UDC missing; selected ${controller}"
                break
            done
        fi
        if [ ! -d "${UDC_DIR}/${controller}" ]; then
            log "warn: no UDC found under ${UDC_DIR} (controller=${controller})"
            set_prop_safe vendor.rodin.usb.ready 0
            exit 0
        fi

        # Put the MTK Type-C port in peripheral (device) role through the
        # usb_role class exposed by mtu3. This is a role switch, not a second
        # gadget/FunctionFS owner.
        if [ -e "${USB_ROLE_FILE}" ]; then
            printf '%s' 'device' > "${USB_ROLE_FILE}" 2>/dev/null || \
                log "warn: could not write peripheral role to ${USB_ROLE_FILE}"
            log "usb role=$(cat "${USB_ROLE_FILE}" 2>/dev/null || true)"
        else
            log "warn: usb role file missing: ${USB_ROLE_FILE}"
        fi

        # The platform init.rc creates /config/usb_gadget/g1, functions/ffs.adb
        # and configs/b.1 during `on fs`; never mkdir/overwrite a second gadget.
        gadget="${USB_GADGET_DIR}"
        if [ ! -d "${gadget}" ]; then
            log "warn: platform usb gadget directory missing: ${gadget}"
            set_prop_safe vendor.rodin.usb.ready 0
            exit 0
        fi
        if [ ! -d "${gadget}/functions/ffs.adb" ]; then
            log "warn: platform gadget has no ffs.adb function: ${gadget}/functions/ffs.adb"
            ls -l "${gadget}" "${gadget}/functions" 2>&1 | head -n 40 >> "${LOG}" 2>&1 || true
            set_prop_safe vendor.rodin.usb.ready 0
            exit 0
        fi

        vid="$(get_prop ro.recovery.usb.vid)"
        [ -n "${vid}" ] || vid="18D1"
        case "${vid}" in
            0x*|0X*) ;;
            *) vid="0x${vid}" ;;
        esac
        adb_pid="$(get_prop ro.recovery.usb.adb.pid)"
        [ -n "${adb_pid}" ] || adb_pid="D001"
        case "${adb_pid}" in
            0x*|0X*) ;;
            *) adb_pid="0x${adb_pid}" ;;
        esac

        # Bind only the ADB function on the existing platform gadget so ADB is
        # reachable before boot's property triggers. The platform property
        # triggers later write the same id/configuration/UDC idempotently.
        printf '%s' 'none' > "${gadget}/UDC" 2>/dev/null || true
        rm -f "${gadget}/configs/b.1/f1" 2>/dev/null || true
        printf '%s' "${vid}" > "${gadget}/idVendor" 2>/dev/null || true
        printf '%s' "${adb_pid}" > "${gadget}/idProduct" 2>/dev/null || true
        printf '%s' 'adb' > "${gadget}/configs/b.1/strings/0x409/configuration" 2>/dev/null || true
        ln -s "${gadget}/functions/ffs.adb" "${gadget}/configs/b.1/f1" 2>/dev/null || true
        printf '%s' "${controller}" > "${gadget}/UDC" 2>/dev/null || true
        set_prop_safe sys.usb.config adb
        set_prop_safe sys.usb.state adb

        bound="$(cat "${gadget}/UDC" 2>/dev/null || true)"
        bound="$(printf '%s' "${bound}" | tr -d '\r\n')"
        if [ "${bound}" = "${controller}" ]; then
            log "adb gadget bound to UDC ${controller} (role=$(cat "${USB_ROLE_FILE}" 2>/dev/null || true))"
            set_prop_safe vendor.rodin.usb.ready 1
        else
            log "warn: UDC bind did not stick (controller=${controller} readback=${bound:-empty})"
            ls -l "${gadget}" "${gadget}/configs/b.1" "${gadget}/configs/b.1/strings/0x409" 2>&1 | head -n 60 >> "${LOG}" 2>&1 || true
            set_prop_safe vendor.rodin.usb.ready 0
        fi
        exit 0
        ;;

    tee-wait)
        log "waiting for rodin_tee_supplicant"
        attempt=0
        while [ "${attempt}" -lt "${TEE_WAIT_ATTEMPTS}" ]; do
            if service_running rodin_tee_supplicant; then
                log "rodin_tee_supplicant running (attempt=$((attempt + 1)))"
                sleep "${TEE_SETTLE}" 2>/dev/null || true
                if service_running rodin_tee_supplicant; then
                    set_prop_safe vendor.rodin.tee.ready 1
                    exit 0
                fi
                log "warn: rodin_tee_supplicant left running state during settle"
            fi
            attempt=$((attempt + 1))
            sleep "${TEE_WAIT_STEP}" 2>/dev/null || sleep 1
        done
        log "warn: rodin_tee_supplicant not stable-running within wait window"
        log_service_snapshot
        set_prop_safe vendor.rodin.tee.ready 0
        exit 0
        ;;

    se-nodes-wait)
        log "waiting for secure element nodes"
        attempt=0
        while [ "${attempt}" -lt "${SE_NODE_WAIT_ATTEMPTS}" ]; do
            if [ -e "${SE_NODE_DIR}/nq-nci" ] && [ -e "${SE_NODE_DIR}/p73" ]; then
                log "secure element nodes ready (attempt=$((attempt + 1)))"
                exit 0
            fi
            attempt=$((attempt + 1))
            sleep "${SE_NODE_WAIT_STEP}" 2>/dev/null || sleep 1
        done
        log "warn: secure element nodes missing after wait window"
        for node in "${SE_NODE_DIR}/nq-nci" "${SE_NODE_DIR}/p73"; do
            if [ -e "${node}" ]; then
                log "present ${node}"
            else
                log "absent  ${node}"
            fi
        done
        exit 0
        ;;

    keymint-wait)
        log "waiting for keymint/gatekeeper startup"
        attempt=0
        while [ "${attempt}" -lt "${KEYMINT_WAIT_ATTEMPTS}" ]; do
            if service_running rodin_keymint_mitee && service_running rodin_gatekeeper_mitee; then
                log "keymint/gatekeeper running (attempt=$((attempt + 1)))"
                sleep "${KEYMINT_SETTLE}" 2>/dev/null || true
                if service_running rodin_keymint_mitee && service_running rodin_gatekeeper_mitee; then
                    set_prop_safe vendor.rodin.keymint.ready 1
                    exit 0
                fi
                log "warn: keymint/gatekeeper left running state during settle"
            fi
            attempt=$((attempt + 1))
            sleep "${KEYMINT_WAIT_STEP}" 2>/dev/null || sleep 1
        done
        log "warn: keymint/gatekeeper not stable-running within wait window"
        log_service_snapshot
        set_prop_safe vendor.rodin.keymint.ready 0
        exit 0
        ;;

    crypto-ready)
        log "waiting for keystore2 registration marker"
        attempt=0
        marker="Successfully registered Keystore 2.0 service."
        while [ "${attempt}" -lt "${CRYPTO_WAIT_ATTEMPTS}" ]; do
            logd_state="$(get_prop init.svc.logd)"
            if [ "${logd_state}" = "restarting" ] || [ "${logd_state}" = "stopped" ]; then
                if service_running keystore2 && [ "${attempt}" -ge 2 ]; then
                    log "warn: logd=${logd_state}; skipping remaining logcat wait while keystore2 is running"
                    log_service_snapshot
                    set_prop_safe vendor.rodin.crypto.ready 0
                    exit 0
                fi
            elif service_running keystore2 && command -v "${LOGCAT_BIN}" >/dev/null 2>&1; then
                if "${LOGCAT_BIN}" -b system -d 2>/dev/null | grep -q -F "${marker}"; then
                    log "keystore2 registered (attempt=$((attempt + 1)))"
                    set_prop_safe vendor.rodin.crypto.ready 1
                    exit 0
                fi
            fi
            attempt=$((attempt + 1))
            sleep "${CRYPTO_WAIT_STEP}" 2>/dev/null || sleep 1
        done
        log "warn: keystore2 registration marker not observed within wait window"
        log_service_snapshot
        logd_state="$(get_prop init.svc.logd)"
        if [ "${logd_state}" != "restarting" ] && [ "${logd_state}" != "stopped" ] && command -v "${LOGCAT_BIN}" >/dev/null 2>&1; then
            "${LOGCAT_BIN}" -b system -d 2>/dev/null | grep -i -E 'keystore|keymint|gatekeeper|tee|vold|boot' | tail -n 40 >> "${LOG}" 2>/dev/null || true
        fi
        set_prop_safe vendor.rodin.crypto.ready 0
        exit 0
        ;;

    late)
        log "late diagnostics snapshot scheduled in ${LATE_DIAG_DELAY}s -> ${LATE_LOG}"
        sleep "${LATE_DIAG_DELAY}" 2>/dev/null || true
        mkdir -p "$(dirname "${LATE_LOG}")" 2>/dev/null || true
        {
            echo "=== rodin recovery late diagnostic snapshot ==="
            echo "kernel=${KVER}"
            echo "--- service states ---"
            for svc in servicemanager logd rodin_boot_hal keystore2 se_omapi adbd rodin_tee_supplicant rodin_keymint_mitee rodin_gatekeeper_mitee rodin_secure_element rodin_weaver_nxp rodin_touchfeature; do
                val="$(get_prop "init.svc.${svc}")"
                echo "svc ${svc}=${val:-unset}"
            done
            echo "--- crypto/system props ---"
            for prop in logd.ready vendor.rodin.modules.ready vendor.rodin.tee.ready vendor.rodin.keymint.ready vendor.rodin.crypto.ready vendor.rodin.touch.ready vendor.rodin.haptics.ready vendor.teefs_state ro.hardware.gatekeeper ro.crypto.fs_crypto_blkdev twrp.all.users.decrypted sys.boot_completed; do
                val="$(get_prop "${prop}")"
                echo "${prop}=${val:-unset}"
            done
            echo "--- vintf files ---"
            ls -l /vendor/etc/vintf /vendor/etc/vintf/manifest /system/etc/vintf /system/etc/vintf/manifest 2>&1
            for manifest in /vendor/etc/vintf/manifest.xml /system/etc/vintf/manifest.xml /vendor/etc/vintf/manifest/*.xml /system/etc/vintf/manifest/*.xml; do
                [ -r "${manifest}" ] || continue
                case "${manifest}" in
                    */vintf/manifest.xml) ;;
                    *boot*|*keymint*|*gatekeeper*|*secureclock*|*sharedsecret*|*weaver*|*secure_element*|*omapi*|*keystore2*|*health*) ;;
                    *) continue ;;
                esac
                echo "--- manifest ${manifest} ---"
                head -c 2048 "${manifest}" 2>&1
                echo
            done
            echo "--- usb/adb state ---"
            for prop in sys.usb.config sys.usb.configfs sys.usb.ffs.ready sys.usb.state sys.usb.controller service.adb.root vendor.rodin.usb.ready; do
                val="$(get_prop "${prop}")"
                echo "${prop}=${val:-unset}"
            done
            ls -l /sys/class/udc 2>&1
            for state in /sys/class/udc/*/state; do
                [ -r "${state}" ] || continue
                echo "${state}=$(cat "${state}" 2>/dev/null || true)"
            done
            if [ -r /config/usb_gadget/g1/UDC ]; then
                echo "gadget UDC=$(cat /config/usb_gadget/g1/UDC 2>/dev/null || true)"
            else
                echo "absent /config/usb_gadget/g1/UDC"
            fi
            ls -l /config/usb_gadget/g1/configs/b.1 2>&1
            ls -l /dev/usb-ffs/adb 2>&1
            echo "--- device nodes ---"
            for node in /dev/tee0 /dev/teepriv0 /dev/rpmb0 /dev/mmcblk0rpmb /dev/p73 /dev/nq-nci /dev/kmsg /mnt/vendor/persist; do
                if [ -e "${node}" ]; then
                    ls -ld "${node}" 2>&1
                else
                    echo "absent ${node}"
                fi
            done
            echo "--- ps ---"
            ps -A 2>&1 | head -n 80
            echo "--- logcat tail ---"
            if command -v "${LOGCAT_BIN}" >/dev/null 2>&1; then
                "${LOGCAT_BIN}" -b all -d 2>&1 | tail -n 200 | head -c 16384
            else
                echo "logcat unavailable"
            fi
            echo "--- logcat crypto/keystore tail ---"
            if command -v "${LOGCAT_BIN}" >/dev/null 2>&1; then
                "${LOGCAT_BIN}" -b all -d 2>&1 | grep -i -E 'keystore|keymint|gatekeeper|secure_element|weaver|omapi|tee|vold|rodin|adbd|usb|ffs|udc|gadget' | tail -n 100 | head -c 12288
            fi
            echo "--- dmesg tail ---"
            dmesg 2>&1 | tail -n 100 | head -c 12288
            echo "--- /tmp/recovery.log tail ---"
            tail -n 150 /tmp/recovery.log 2>&1 | head -c 16384
            echo "--- module diag log tail ---"
            tail -n 80 "${LOG}" 2>&1 | head -c 8192
        } > "${LATE_LOG}.tmp" 2>&1
        if [ -f "${LATE_LOG}.tmp" ]; then
            # Keep the snapshot bounded while preserving the header, service
            # states and VINTF section at the front so a hung boot still leaves
            # usable triage data and cannot fill /tmp.
            head -c 65536 "${LATE_LOG}.tmp" > "${LATE_LOG}" 2>/dev/null || mv "${LATE_LOG}.tmp" "${LATE_LOG}"
            rm -f "${LATE_LOG}.tmp" 2>/dev/null || true
        fi
        log "late diagnostics snapshot written -> ${LATE_LOG}"
        if [ -x /system/bin/rodin-safety-check ]; then
            /system/bin/rodin-safety-check base >/dev/null 2>&1 || true
            log "startup safety report -> /tmp/rodin-safety.txt"
        fi
        exit 0
        ;;

    *)
        log "error: unknown mode '${MODE}'"
        echo "usage: $0 [load|wait-touch|haptics|usb-early|tee-wait|se-nodes-wait|keymint-wait|crypto-ready|late]" >&2
        exit 2
        ;;
esac
