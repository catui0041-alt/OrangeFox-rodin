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
supported.versions=
supported.patchlevels=
supported.vendorpatchlevels=
'; } # end properties

# shell variables
BLOCK=vendor_boot;
IS_SLOT_DEVICE=1;
RAMDISK_COMPRESSION=auto;
PATCH_VBMETA_FLAG=auto;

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

ui_print "- Dumping current vendor_boot ($BLOCK)..."
dd if="$BLOCK" of="$CUR" bs=4096 || abort "Failed to dump current vendor_boot."
cur_size=$(wc -c < "$CUR" | tr -d ' \t\r\n')
[ -n "$cur_size" ] && [ "$cur_size" -ge 4096 ] || abort "Dumped vendor_boot is unexpectedly small ($cur_size bytes)."

# Best-effort backup to internal storage
ts=$(date +%Y%m%d-%H%M%S 2>/dev/null || echo "backup")
backup_path="/sdcard/Download/vendor_boot_backup${SLOT}_${ts}.img"
if [ -d /sdcard/Download ] && [ -w /sdcard/Download ]; then
  if cp -f "$CUR" "$backup_path" 2>/dev/null; then
    ui_print "- Backup saved: $backup_path"
  else
    ui_print "- Warning: could not write backup to $backup_path (continuing)."
  fi
else
  ui_print "- Warning: /sdcard/Download not writable; skipping backup."
fi

ui_print "- Repacking vendor_boot with OrangeFox recovery..."
"$VBPATCH" "$CUR" "$UNIVERSAL" "$NEW" >"$PATCH_LOG" 2>&1
rc=$?
if [ -f "$PATCH_LOG" ]; then
  while IFS= read -r line; do
    [ -n "$line" ] && ui_print "  $line"
  done < "$PATCH_LOG"
fi

case "$rc" in
  0)
    FLASH_IMG="$NEW"
    ui_print "- Repack succeeded: kept your current ROM/kernel platform modules, DTB (usb-offload patched), bootconfig, and cmdline."
    ;;
  3)
    FLASH_IMG="$UNIVERSAL"
    ui_print "- Current platform + OrangeFox recovery exceeds 62 MB budget (typical on stock HyperOS)."
    ui_print "- Falling back to bundled Universal AVB-DISABLED image."
    ;;
  *)
    abort "rodin_vbpatch failed (exit $rc); vendor_boot was NOT modified."
    ;;
esac

flash_size=$(wc -c < "$FLASH_IMG" | tr -d ' \t\r\n')
[ "$flash_size" = "$EXPECTED_SIZE" ] || abort "Unexpected image size: $flash_size bytes (expected $EXPECTED_SIZE). Aborting without flashing."

blockdev --setrw "$BLOCK" 2>/dev/null || true
ui_print "- Flashing $BLOCK..."
dd if="$FLASH_IMG" of="$BLOCK" bs=4096 conv=fsync || abort "Failed to write $BLOCK."
sync

ui_print "- Verifying flashed vendor_boot..."
want_sha=$(sha256sum "$FLASH_IMG" | awk '{print $1}')
got_sha=$(dd if="$BLOCK" bs=4096 count=16384 2>/dev/null | sha256sum | awk '{print $1}')
if [ -z "$want_sha" ] || [ "$want_sha" != "$got_sha" ]; then
  abort "Readback SHA-256 mismatch! expected=$want_sha got=$got_sha"
fi

ui_print "- Verified OK (SHA-256: $want_sha)"
ui_print " " "Done! OrangeFox Recovery installed to $BLOCK."
ui_print "NOTE: vbmeta verification must already be disabled on this device."
