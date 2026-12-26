#
# OrangeFox Recovery product for rodin (POCO X7 Pro / Redmi Turbo 4).
#
# This is the OrangeFox (vendor/twrp) product. pb_rodin.mk is retained only as
# the PBRP comparison/diagnostic target; the two products never mix prebuilts
# or source trees.
#
# Order follows the TWRP/OrangeFox sample: core product files first, then the
# device, then the recovery common configuration.
#
$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/full_base.mk)
$(call inherit-product, device/xiaomi/rodin/device.mk)
$(call inherit-product, vendor/twrp/config/common.mk)

PRODUCT_DEVICE := rodin
PRODUCT_NAME := twrp_rodin
PRODUCT_BRAND := Redmi
PRODUCT_MODEL := 24129RT7CC
PRODUCT_MANUFACTURER := Xiaomi
PRODUCT_RELEASE_NAME := Redmi Turbo 4
PRODUCT_GMS_CLIENTID_BASE := android-xiaomi

# The installed Global OS3.0.302.0.WOJMIXM platform reports
# ro.product.first_api_level=35 in its own prop.default (and ro.build.version.sdk
# 35). fox_16.0 is an API 36 source tree, but the shipping/first API level
# describes the device, not the build tree. Do not copy the fox_14.1 reference's
# 34: the stock firmware is newer than that.
PRODUCT_SHIPPING_API_LEVEL := 35

# The kernel stays in boot.img and this product builds only vendor_boot, so the
# OTA kernel VINTF check cannot extract release/config metadata from this
# product. That check is for normal-boot OTA images, not a recovery payload.
PRODUCT_OTA_ENFORCE_VINTF_KERNEL_REQUIREMENTS := false

# The product must describe the Global OS3.0.302.0.WOJMIXM firmware the
# baseline prebuilts were extracted from. Never substitute another revision for
# this build product identity. This identity is used only by recovery build
# properties. It is NOT the vendor_boot AVB identity: make-orangefox-vendor-boot.sh
# copies each output's AVB footer fingerprint from that profile's selected stock
# image in prebuilt/vendor_boot_profiles.json.
BUILD_FINGERPRINT := POCO/rodin_global/rodin:15/AP3A.240905.015.A2/OS3.0.302.0.WOJMIXM:user/release-keys
PRIVATE_BUILD_DESC := rodin_global-user 15 AP3A.240905.015.A2 OS3.0.302.0.WOJMIXM release-keys

PRODUCT_BUILD_PROP_OVERRIDES += \
    TARGET_DEVICE=rodin \
    PRODUCT_NAME=rodin \
    PRIVATE_BUILD_DESC="$(PRIVATE_BUILD_DESC)"
