#
# OrangeFox board-scope configuration for rodin.
#
# Included by BoardConfig.mk. This file is board scope, not product scope, and
# must only contain flags that are actually implemented in the pinned
# `fox_16.0` revisions. Unimplemented reference-tree flags stay out:
#
#   TW_DRM_BLANK_KEEP_PIPELINE   not in fox_16.0 build/soong or graphics_drm.cpp
#   OF_SKIP_POST_DECRYPT_THEME_RELOAD
#   OF_LOAD_DEFAULT_LANGUAGE_BEFORE_DECRYPT
#   Virtual-A/B mapper-alias guard
#   libprocessgroup_setup.so source-path fix
#
# Each of those needs an independent implementation and a measured symptom
# before it is enabled.
#

# Identify the device for OrangeFox. This is the source of the device string in
# the recovery props and the output zip name.
FOX_TARGET_DEVICES := rodin

# Maintainer shown in the OrangeFox About page. The patcher installs the
# matching maintainer photo and splash background into the pinned theme.
OF_MAINTAINER := nader

# Keep LZ4 for the recovery fragment, matching the stock vendor_boot
# compression. BoardConfig.mk already sets BOARD_RAMDISK_USE_LZ4.
OF_USE_LZ4_COMPRESSION := 1

# lptools is in the official fox_16.0 manifest
# (external/lptools, remote phhusson/vendor_lptools).
OF_ENABLE_LPTOOLS := 1

# The stock platform's health HAL is not reliable in recovery on this board;
# read the kernel power-supply node directly instead (the measured reason is
# recorded in docs/RODIN-NOTES.md).
OF_USE_LEGACY_BATTERY_SERVICES := 1

# The panel is 1220x2712. The OrangeFox/TWRP portrait theme is authored in a
# 1080x2400 coordinate space; keep the aspect ratio instead of stretching the
# 1080x1920 default vertically.
OF_SCREEN_H := 2400
OF_STATUS_H := 96
OF_STATUS_INDENT_LEFT := 48
OF_STATUS_INDENT_RIGHT := 48
