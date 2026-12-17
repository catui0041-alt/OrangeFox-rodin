# rodin MediaTek AIDL BootControl HAL (AOSP platform supplement)

`init.recovery.mt6899.rc` starts `rodin_boot_hal` from
`/system/bin/hw/android.hardware.boot-service.mtk_recovery` in `early-boot`,
before `/data` metadata decryption. VINTF declares
`android.hardware.boot.IBootControl/default` in
`recovery/root/vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml`;
without an active service provider, vold's keystore checkpoint can block.

The stock HyperOS platform ramdisks retain these MediaTek files (the HyperOS
sanitizer keeps them), but the Lunaris AOSP 16 and PixelOS AOSP 17 platform
ramdisks contain only `first_stage_ramdisk/system/etc/fstab.mt6899` and kernel
modules. The OrangeFox build provides the AIDL boot framework libraries itself
(`android.hardware.boot@1.0/1.1/1.2.so`, `android.hardware.boot-V1-ndk.so`,
`libboot_control_client.so`), so only the two MediaTek files below are supplied
by the recovery root:

- `system/bin/hw/android.hardware.boot-service.mtk_recovery` — 137,112 bytes,
  mode 0755, SHA-256
  `7849dab766646269b3860aba028552b16c88cd52ba7b4d3f1d8a10726229c78c`
- `system/lib64/libmtk_bsg.so` — 125,952 bytes, mode 0644, SHA-256
  `820b7868ecb06a600427a8618ef8a7414e2020fe31757dc46ed02eef53da7a6e`

Both files were extracted read-only from the stock HyperOS OS3 Global and OS4
Global platform ramdisks during diagnosis. Their bytes are identical in both
baselines (and in the CN baselines, verified via the shared `sanitize_platform_cpio.py`
essential list); they are device firmware binaries, not region- or
OS3/OS4-specific payloads. `device.mk` copies them into
`recovery/root/system/bin/hw/` and `recovery/root/system/lib64/`, which overlays
the platform fragment in the merged recovery ramdisk (byte-identical to the
HyperOS platform copies, so HyperOS layouts do not change).

They stay inside the recovery ramdisk only; no stock boot or vendor_boot
partition is modified by their presence.
