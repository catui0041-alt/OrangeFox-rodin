#
# Product configuration for PBRP on rodin.
#
# The recovery ramdisk contents are listed explicitly (the same approach the
# working community port for this board uses) instead of relying on implicit
# copying, because every file here has to end up inside vendor_boot.img.
#
DEVICE_PATH := device/xiaomi/rodin

# Virtual A/B with a vendor ramdisk — identical scheme to the stock ROM.
$(call inherit-product, $(SRC_TARGET_DIR)/product/virtual_ab_ota/launch_with_vendor_ramdisk.mk)

PRODUCT_USE_VIRTUAL_AB := true
PRODUCT_VIRTUAL_AB_OTA := true
PRODUCT_VIRTUAL_AB_COMPRESSION := true

# The device ships dynamic partitions (super). This is a product variable and
# must not appear in BoardConfig.mk, which is board scope.
PRODUCT_USE_DYNAMIC_PARTITIONS := true

PRODUCT_PROPERTY_OVERRIDES += \
    ro.product.device=rodin \
    ro.product.model=24129RT7CC \
    ro.product.brand=Redmi \
    ro.product.vendor.marketname=REDMI Turbo 4 \
    ro.board.platform=mt6899 \
    ro.boot.dynamic_partitions=true \
    ro.build.ab_update=true \
    ro.virtual_ab.enabled=true \
    ro.virtual_ab.userspace.snapshots.enabled=true \
    ro.virtual_ab.compression.enabled=true \
    ro.virtual_ab.io_uring.enabled=true \
    ro.crypto.metadata_init_delete_all_keys.enabled=false \
    ro.crypto.volume.filenames_mode=aes-256-cts \
    ro.recovery.usb.vid=18D1 \
    ro.recovery.usb.adb.pid=D001 \
    ro.recovery.usb.fastboot.pid=4EE0

# Packages that exist in a plain OrangeFox/Android tree and are needed by a
# dynamic-partition, virtual-A/B recovery.
PRODUCT_PACKAGES += \
    bootctl \
    create_pl_dev_rodin \
    fastbootd \
    fsck.erofs \
    fsck.f2fs \
    lpdump \
    make_f2fs

# lpunpack is a host-only tool. Listing it here makes main.mk fail the build
# with "Host modules should be in PRODUCT_HOST_PACKAGES, not PRODUCT_PACKAGES",
# and recovery reads super through liblp, not through that binary.

PRODUCT_PACKAGES_DEBUG += \
    bootctrl \
    logcat

# Vendor-specific helpers. Uncomment only after confirming the module exists
# in the branch you build (they come from MediaTek/AOSP HAL repos, not from
# this device tree):
#
#   android.hardware.boot@1.2-mtkimpl
#   android.hardware.boot@1.2-mtkimpl.recovery
#   android.hardware.health@2.1-impl.recovery
#   snapuserd
#   snapuserd_ramdisk

# ------------------------------------------------------------------ ramdisk rc
RODIN_RECOVERY_ETC := $(DEVICE_PATH)/recovery/root/system/etc

PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/recovery/root/init.recovery.mt6899.rc:recovery/root/init.recovery.mt6899.rc \
    $(DEVICE_PATH)/recovery/root/init.recovery.usb.rc:recovery/root/init.recovery.usb.rc \
    $(DEVICE_PATH)/recovery/root/init.recovery.mitee.rc:recovery/root/init.recovery.mitee.rc \
    $(RODIN_RECOVERY_ETC)/recovery.fstab:recovery/root/system/etc/recovery.fstab \
    $(RODIN_RECOVERY_ETC)/twrp.flags:recovery/root/system/etc/twrp.flags \
    $(RODIN_RECOVERY_ETC)/task_profiles.json:recovery/root/system/etc/task_profiles.json \
    $(RODIN_RECOVERY_ETC)/vintf/manifest.xml:recovery/root/system/etc/vintf/manifest.xml \
    $(DEVICE_PATH)/recovery/root/vendor/etc/vintf/manifest.xml:recovery/root/vendor/etc/vintf/manifest.xml

# first_stage_ramdisk fstab (used while the vendor ramdisk mounts partitions
# before the recovery UI starts).
#
# The file in the tree is named fstab.emmc, exactly like the one the stock
# recovery fragment ships. It must NOT exist as fstab.mt6899: the recovery
# fragment is concatenated after the platform fragment, so a copy there would
# replace the firmware's own first-stage table for ro.hardware=mt6899. That
# table is what carries mi_ext, the 25 product/system overlay mounts and the
# avb_keys list for this HyperOS build; the trimmed tree copy dropped all of it
# and the device sat on the POCO logo instead of booting. The platform fragment
# already ships the real fstab.mt6899, and make-vendor-boot.sh refuses to pack a
# recovery fragment that shadows it.
#
# The whole recovery/root directory is copied into the fragment by the build,
# so the rename in the tree is what keeps the name out; this rule only pins the
# destination explicitly.
ifneq ($(wildcard $(DEVICE_PATH)/recovery/root/first_stage_ramdisk/fstab.emmc),)
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/recovery/root/first_stage_ramdisk/fstab.emmc:recovery/root/first_stage_ramdisk/fstab.emmc
endif

# Empty on the stock ramdisk (0 bytes) but init expects the file to exist.
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/recovery/root/init.recovery.hardware.rc:recovery/root/init.recovery.hardware.rc

# ----------------------------------------------------- kernel modules (touch)
# Drop the recovery-only modules you extract from the ROM into
# prebuilt/modules/ and they are packaged automatically.
RODIN_MODULE_DIR := $(DEVICE_PATH)/prebuilt/modules
RODIN_MODULES := $(wildcard $(RODIN_MODULE_DIR)/*.ko)

ifneq ($(RODIN_MODULES),)
PRODUCT_COPY_FILES += $(foreach m,$(RODIN_MODULES),$(m):recovery/root/lib/modules/$(notdir $(m)))
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/recovery/root/system/bin/load-touch-modules.sh:recovery/root/system/bin/load-touch-modules.sh \
    $(DEVICE_PATH)/recovery/root/init.recovery.rodin-modules.rc:recovery/root/init.recovery.rodin-modules.rc
endif

# SIH6887 haptic firmware (the module itself is in prebuilt/modules and is
# packaged by RODIN_MODULES above). Without this firmware the driver probe
# fails with error -2 and TWRP cannot vibrate.
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/prebuilt/haptics/firmware/aw8697_haptic.bin:recovery/root/vendor/firmware/aw8697_haptic.bin

# MediaTek AIDL BootControl HAL binary and its libmtk_bsg dependency.
# The stock HyperOS platform ramdisks already carry byte-identical copies; the
# AOSP16/17 platform ramdisks carry only fstab + modules, so the merged recovery
# root must provide them for init.recovery.mt6899.rc's rodin_boot_hal service.
# The stock AOSP platform has no boot-service binary or libraries, and the
# OrangeFox build only installs its own AIDL boot framework libs, not these two
# MediaTek files. Provenance and hashes: prebuilt/boot-hal/README.md.
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/prebuilt/boot-hal/system/bin/hw/android.hardware.boot-service.mtk_recovery:recovery/root/system/bin/hw/android.hardware.boot-service.mtk_recovery \
    $(DEVICE_PATH)/prebuilt/boot-hal/system/lib64/libmtk_bsg.so:recovery/root/system/lib64/libmtk_bsg.so

# Pre-flash safety checker: used by the OrangeFox install/image confirmation
# UI, by the central installer hook before flashing, and by late diagnostics.
PRODUCT_COPY_FILES += \
    $(DEVICE_PATH)/recovery/root/system/bin/rodin-safety-check:recovery/root/system/bin/rodin-safety-check

# ----------------------------------------------------- vendor blobs (TEE/FBE)
# The blob list lives in proprietary/vendor-blobs.mk and is only included when
# the files are actually present, so an incomplete tree still configures.
-include $(DEVICE_PATH)/proprietary/vendor-blobs.mk
