### AnyKernel3 Ramdisk Mod Script
## OrangeFox Recovery (Universal Repack) for Xiaomi rodin (POCO X7 Pro / Redmi Turbo 4)
##
## Preserves the device's currently installed vendor_boot platform ramdisk
## (ROM/kernel modules), DTB (patching out mediatek,usb-offload), bootconfig,
## and cmdline, replacing only the type-2 recovery ramdisk fragment with
## OrangeFox. Falls back to the bundled Universal AVB-DISABLED image if the
## combined ramdisk exceeds the 62,000,000-byte rodin initramfs budget.

## AnyKernel setup
# begin properties
properties() { '
kernel.string=OrangeFox Recovery (Universal Repack) for Xiaomi rodin
do.devicecheck=1
do.modules=0
do.systemless=0
do.cleanup=1
do.cleanuponabort=0
device.name1=rodin
device.name2=rodin_global
device.name3=rodin_in
device.name4=rodin_cn
supported.versions=
supported.patchlevels=
supported.vendorpatchlevels=
'; } # end properties

# shell variables
BLOCK=vendor_boot;
IS_SLOT_DEVICE=1;
RAMDISK_COMPRESSION=auto;
PATCH_VBMETA_FLAG=0;

## AnyKernel methods (DO NOT CHANGE)
. tools/ak3-core.sh;

## OrangeFox vendor_boot repack & flash
EXPECTED_SIZE=67108864
VBPATCH="$AKHOME/tools/rodin_vbpatch"
UNIVERSAL="$AKHOME/universal.img"
CUR="$AKHOME/cur.img"
NEW="$AKHOME/new.img"
PATCH_LOG="$AKHOME/vbpatch.log"

[ -e "$BLOCK" ] || abort "vendor_boot block device not found ($BLOCK)."
[ -f "$VBPATCH" ] || abort "Missing tools/rodin_vbpatch in installer ZIP."
[ -f "$UNIVERSAL" ] || abort "Missing universal.img in installer ZIP."
chmod 755 "$VBPATCH" || abort "Failed to chmod tools/rodin_vbpatch."

# Check target partition size before reading or writing
if command -v blockdev >/dev/null 2>&1; then
  part_bytes=$(blockdev --getsize64 "$BLOCK" 2>/dev/null || true)
  case "$part_bytes" in
    ''|*[!0-9]*) ;;
    *)
      if [ "$part_bytes" -lt "$EXPECTED_SIZE" ]; then
        abort "Target partition $BLOCK is too small ($part_bytes bytes < $EXPECTED_SIZE)."
      elif [ "$part_bytes" -gt "$EXPECTED_SIZE" ]; then
        ui_print "- Note: $BLOCK size is $part_bytes bytes (flashing $EXPECTED_SIZE bytes)."
      fi
      ;;
  esac
fi

ui_print "- Dumping current vendor_boot ($BLOCK)..."
dd if="$BLOCK" of="$CUR" bs=4096 || abort "Failed to dump current vendor_boot."
cur_size=$(wc -c < "$CUR" | tr -d ' \t\r\n')
[ -n "$cur_size" ] && [ "$cur_size" -ge 4096 ] || abort "Dumped vendor_boot is unexpectedly small ($cur_size bytes)."
if [ "$cur_size" -ne "$EXPECTED_SIZE" ]; then
  ui_print "- Note: dumped vendor_boot size is $cur_size bytes (expected $EXPECTED_SIZE)."
fi

# Best-effort backup to internal storage (works in both KernelFlasher and recovery)
ts=$(date +%Y%m%d-%H%M%S 2>/dev/null || echo "backup")
backup_dir=""
for cand in /sdcard/Download /storage/emulated/0/Download /data/media/0/Download; do
  if [ -d "$cand" ] && [ -w "$cand" ]; then
    backup_dir="$cand"
    break
  fi
done
if [ -n "$backup_dir" ]; then
  backup_path="${backup_dir}/vendor_boot_backup${SLOT}_${ts}.img"
  avail_kb=""
  if command -v df >/dev/null 2>&1; then
    avail_kb=$(df -k "$backup_dir" 2>/dev/null | awk 'NR==2 {print $4}' | tr -d ' ')
  fi
  case "$avail_kb" in
    ''|*[!0-9]*) ok_space=1 ;;
    *) [ "$avail_kb" -ge 71680 ] && ok_space=1 || ok_space=0 ;;
  esac
  if [ "$ok_space" = "1" ] && cp -f "$CUR" "$backup_path" 2>/dev/null; then
    ui_print "- Backup saved: $backup_path"
  else
    ui_print "- Warning: could not write backup to $backup_path (continuing)."
    backup_path=""
  fi
else
  ui_print "- Warning: Download folder not writable; skipping backup."
  backup_path=""
fi

ui_print "- Repacking vendor_boot with OrangeFox recovery..."
"$VBPATCH" "$CUR" "$UNIVERSAL" "$NEW" >"$PATCH_LOG" 2>&1
rc=$?
if [ -f "$PATCH_LOG" ]; then
  while IFS= read -r line; do
    [ -n "$line" ] && ui_print "  $line"
  done < "$PATCH_LOG"
  [ -n "$backup_dir" ] && cp -f "$PATCH_LOG" "${backup_dir}/rodin-vbpatch-${ts}.log" 2>/dev/null || true
fi

case "$rc" in
  0)
    FLASH_IMG="$NEW"
    MODE_LABEL="REPACK (preserved current ROM/kernel platform)"
    ui_print "- Repack succeeded: kept your current ROM/kernel platform modules, DTB (usb-offload patched), bootconfig, and cmdline."
    ;;
  3)
    FLASH_IMG="$UNIVERSAL"
    MODE_LABEL="FALLBACK (bundled universal.img)"
    ui_print "- Current platform + OrangeFox recovery exceeds 62 MB budget (typical on stock HyperOS)."
    ui_print "- Falling back to bundled Universal AVB-DISABLED image."
    ;;
  *)
    abort "rodin_vbpatch failed (exit $rc); vendor_boot was NOT modified."
    ;;
esac

flash_size=$(wc -c < "$FLASH_IMG" | tr -d ' \t\r\n')
[ "$flash_size" = "$EXPECTED_SIZE" ] || abort "Unexpected image size: $flash_size bytes (expected $EXPECTED_SIZE). Aborting without flashing."

REAL_BLOCK=$(readlink -f "$BLOCK" 2>/dev/null || echo "$BLOCK")
blockdev --setrw "$REAL_BLOCK" 2>/dev/null || true
ro_flag=$(blockdev --getro "$REAL_BLOCK" 2>/dev/null || true)
if [ "$ro_flag" = "1" ]; then
  ui_print "- Warning: $REAL_BLOCK reports read-only (getro=1)."
fi

flash_err=0
ui_print "- Flashing $REAL_BLOCK ($MODE_LABEL)..."
if ! dd if="$FLASH_IMG" of="$REAL_BLOCK" bs=4096 conv=fsync; then
  ui_print "- Warning: dd conv=fsync failed, retrying standard dd..."
  dd if="$FLASH_IMG" of="$REAL_BLOCK" bs=4096 || flash_err=1
fi
sync
blockdev --flushbufs "$REAL_BLOCK" 2>/dev/null || true

ui_print "- Verifying flashed vendor_boot..."
want_sha=$(sha256sum "$FLASH_IMG" | awk '{print $1}')
got_sha=$(dd if="$REAL_BLOCK" bs=4096 count=16384 2>/dev/null | sha256sum | awk '{print $1}')
if [ "$flash_err" != "0" ] || [ -z "$want_sha" ] || [ "$want_sha" != "$got_sha" ]; then
  out_img=""
  if [ -n "$backup_dir" ]; then
    out_img="${backup_dir}/OrangeFox-rodin-repacked${SLOT}.img"
    if cp -f "$FLASH_IMG" "$out_img" 2>/dev/null; then
      ui_print "- Direct block write to $REAL_BLOCK did not persist."
      ui_print "- Ready-to-flash repacked image saved to:"
      ui_print "  $out_img"
      ui_print "- Flash it via Kernel Flasher -> Flash Partition Image -> vendor_boot"
      ui_print "  (or fastboot flash vendor_boot OrangeFox-rodin-repacked${SLOT}.img)."
    else
      out_img=""
    fi
  fi
  abort "Readback SHA-256 mismatch! expected=$want_sha got=$got_sha"
fi

rm -f "$CUR" "$NEW" 2>/dev/null || true
ui_print "- Verified OK (SHA-256: $want_sha)"
ui_print "- Mode: $MODE_LABEL"
[ -n "$backup_path" ] && ui_print "- Rollback backup: $backup_path"
ui_print " " "Done! OrangeFox Recovery installed to $REAL_BLOCK."
ui_print "NOTE: vbmeta verification must already be disabled on this device."
