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
#
# Kernel compatibility:
#   Prefers modules matching the running kernel release (/lib/modules/<uname -r>)
#   or mounted /vendor_dlkm/lib/modules, falling back to the bundled Android 15
#   GKI 6.6 MODVERSIONS modules in /lib/modules.

MODE="${1:-load}"
LOG="${RODIN_MODULE_LOG:-/tmp/rodin-recovery-diag.log}"
PROC_MODULES="${RODIN_PROC_MODULES:-/proc/modules}"
SYS_INPUT="${RODIN_SYS_INPUT:-/sys/class/input}"
INSMOD_BIN="${RODIN_INSMOD:-insmod}"
SETPROP_BIN="${RODIN_SETPROP:-setprop}"
KVER="${RODIN_KVER:-$(uname -r)}"
MODULE_DIRS="${RODIN_MODULE_DIRS:-/lib/modules/${KVER} /vendor_dlkm/lib/modules /lib/modules}"

mkdir -p "$(dirname "${LOG}")" 2>/dev/null || true

log() {
    printf '[rodin-mod:%s] %s\n' "${MODE}" "$*" >> "${LOG}" 2>/dev/null || true
}

set_prop_safe() {
    if command -v "${SETPROP_BIN}" >/dev/null 2>&1; then
        "${SETPROP_BIN}" "$1" "$2" >/dev/null 2>&1 || true
    fi
}

norm_name() {
    printf '%s' "$1" | tr '-' '_'
}

is_loaded() {
    want="$(norm_name "$1")"
    [ -r "${PROC_MODULES}" ] || return 1
    while read -r mod _rest; do
        [ "$(norm_name "${mod}")" = "${want}" ] && return 0
    done < "${PROC_MODULES}"
    return 1
}

find_module_file() {
    base="$1"
    for dir in ${MODULE_DIRS}; do
        if [ -f "${dir}/${base}.ko" ]; then
            printf '%s\n' "${dir}/${base}.ko"
            return 0
        fi
    done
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

case "${MODE}" in
    load)
        log "=== start kernel=${KVER} ==="
        # Core touch framework & SCP coprocessor (dependencies first).
        load_module xiaomi_touch_rodin || true
        load_module scp || true

        # Probe both supported rodin display touch controllers (Goodix & FocalTech).
        # The absent panel's driver exits harmlessly while the active one binds.
        load_module goodix_core_rodin || true
        load_module focaltech_touch_rodin || true

        # Secure Element / Weaver kernel drivers (nxp_i2c must precede p73).
        load_module nxp_i2c || true
        load_module p73 || true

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
        if command -v getprop >/dev/null 2>&1; then
            for svc in servicemanager keystore2 se_omapi rodin_tee_supplicant rodin_keymint_mitee rodin_gatekeeper_mitee rodin_secure_element rodin_weaver_nxp; do
                log "svc ${svc}=$(getprop init.svc.${svc} 2>/dev/null || echo unset)"
            done
        fi
        for node in /dev/tee0 /dev/teepriv0 /dev/rpmb0 /dev/p73 /dev/nq-nci /system/etc/vintf/manifest.xml /vendor/etc/vintf/manifest.xml; do
            if [ -e "${node}" ]; then
                log "present ${node}"
            else
                log "absent  ${node}"
            fi
        done
        set_prop_safe vendor.rodin.touch.ready 1
        exit 0
        ;;

    haptics)
        log "loading haptics module after touch ready"
        if load_module si_haptic; then
            set_prop_safe vendor.rodin.haptics.ready 1
        else
            set_prop_safe vendor.rodin.haptics.ready 0
        fi
        exit 0
        ;;

    *)
        log "error: unknown mode '${MODE}'"
        echo "usage: $0 [load|wait-touch|haptics]" >&2
        exit 2
        ;;
esac
