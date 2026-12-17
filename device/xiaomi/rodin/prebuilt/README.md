# prebuilt/ — firmware-profile inputs for rodin

These inputs are tied to exact firmware revisions. Do not mix Global (`WOJMI*` /
`XOJMI*`) and China (`WOJCN*` / `XOJCN*`) baselines, OS3 and OS4 platform
ramdisks, bootconfigs, AVB fingerprints or rollback images. Use the exact stock
firmware installed on the device; on another revision or region, re-extract and
review the manifest pins instead of substituting files.

Recovery modules and the historical `kernel` below have separate, older
provenance; do not assume every prebuilt was extracted together. Compatible
cross-revision module loading is not proven and the loader stays disabled unless
explicitly authorized.

## Firmware profiles (authoritative manifest: `vendor_boot_profiles.json`)

Every OrangeFox profile is pinned to the SHA-256 of the stock `vendor_boot.img`
it was extracted from, the SHA-256 of the uncompressed stock platform CPIO, the
kernel module count and vermagic, and the stock AVB footer fingerprint. The
packer validates all of them before building and copies the selected stock
image's footer fingerprint into signed outputs. **The build product identity in
`twrp_rodin.mk` (Global OS3.0.302.0.WOJMIXM) is not a vendor_boot AVB
identity** and must never be used to guess a profile's footer.

| Profile | Firmware | Stock `vendor_boot` SHA-256 | Platform CPIO SHA-256 | Modules / vermagic |
|---|---|---|---|---|
| `os3_global` | HyperOS 3 Global `OS3.0.302.0.WOJMIXM` | `d69219243c3a779b4d8520326bf5ca9548aced2b8b2005d6f45d873c9aa85f60` | `f10037083cb6fa3ee76c795a3dff33b6fcd64bb61cc293c4e8b9aad887f2403b` | 244 / `6.6.118-android15-8-g461cf67b3067-4k` |
| `os3_cn` | HyperOS 3 China `OS3.0.305.0.WOJCNXM` | `2a1c2e0cd5b734a0b91b5cf6f5c931f2e0072d11f26e63894e790d41b1c8b984` | `bc247f6d0699bd59238b51264d24872278eaa4bdfe65ed924a273245984e3ed2` | 244 / `6.6.118-android15-8-gafee0dfc1c72-4k` |
| `os4_global` | HyperOS 4 Global `OS4.0.2.0.XOJMIXM` | `f751a3fd8907de860ecb0921f534b7f01fd99ec1e7c99a050a323e2e8c6f03bd` | `4d4269ce018c1da12d082453c0fe52391d70ccb05326ad88cddf5eda9baf3a69` | 247 / `6.6.118-android15-8-gb0395fa07b32-4k` |
| `os4_cn` | HyperOS 4 China `OS4.0.5.0.XOJCNXM` | `206e4f72208af36f37f8f456b5083537cbed7057d574fee22f33bb9fc2ab28a7` | `e5d7d281a71894aac05eb9a724371e717552064b3dd9a805f87577b1c3d59e2c` | 247 / `6.6.118-android15-8-g54a15cf3acba-4k` |
| `aosp16` | AOSP 16 Lunaris 3.14 (`Lunaris-AOSP-3.14-20261209`) | `034e82bac386d20236956d31f3bbde13dc119590b0f75bf1f42a7d5395c8bb0f` | `e059d749c2aa71b42c1ce3ea852ee80ef521859f572fdf53c7cec6ffd15c8240` | 247 / `6.6.118-android15-8-gb0395fa07b32-4k` |
| `aosp17` | AOSP 17 PixelOS 17.0 (`PixelOS_rodin-17.0-20261123`) | `157ff359628faaa85b40bbea7d3a636bcb6464fe503d275c4d526e42ec48dd65` | `85edbb110949851d1c8127dc88657ca65c948a3cf7325ba14098c99c9aec8670` | 226 / mixed (`6.6.143-android15-8-ge6c23f621ca6-4k`: 225, `6.6.162-android15-8-g824580839cbc-dirty-4k`: 1) |

Exact stock AVB footer fingerprints (raw footer bytes, checked against each
stock image):

* `os3_global` — `alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/AP3A.240905.015.A2/OS3.0.302.0.WOJMIXM:user/release-keys`
* `os3_cn` — `alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/AP3A.240905.015.A2/OS3.0.305.0.WOJCNXM:user/release-keys`
* `os4_global` — `alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/AP3A.240905.015.A2/OS4.0.2.0.XOJMI:user/release-keys` (the stock footer literally says `XOJMI`, not `XOJMIXM`)
* `os4_cn` — `alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/AP3A.240905.015.A2/OS4.0.5.0.XOJCN:user/release-keys` (the stock footer literally says `XOJCN`, not `XOJCNXM`)
* `aosp16` — `Xiaomi/lineage_rodin/rodin:16/BP4A.251205.006/eng.androi:user/release-keys`
* `aosp17` — `POCO/custom_rodin/rodin:17/CP2A.260605.016/eng.naokos:userdebug/release-keys`

All six stock images have header v4, a 64 MiB (67,108,864 bytes) partition
size and page size 4096. The four HyperOS stock images also share header size
2128, zero-length stock bootconfig, cmdline
`bootopt=64S3,32N2,64N2 erofs.reserved_pages=64`, and the identical 444,905-byte
MediaTek-wrapped DTB
(`prebuilt/dtb/mt6899-rodin.dtb.mtk-wrapped`, SHA-256
`3417cb52607069aa942da6d7d323886cd753d2ea181783d0c05f1f12861d9cc6`). Their
platform ramdisks, recovery fragments, AVB footers and fingerprints differ:
OS4 platforms carry 247 modules, adding `dynamic_readahead.ko`,
`mi_wq_dynamic_priority.ko` and `node_cache.ko`; OS4 `prop.default`, sepolicy,
contexts and e2fs/erofs tools are not OS3 bytes. The two AOSP baselines carry
their own platform ramdisks, bootconfigs and unwrapped FDTs (documents carry
`d00dfeed`); the packer leaves an AOSP raw FDT byte-for-byte unchanged instead
of applying the HyperOS wrapped-DTB patch. **No merged firmware image is built
or claimed.**

### Storage layout

`os3_global` keeps its original raw/LZ4 prebuilts:

* `vendor_boot_stock.img` — untouched 64 MiB Global OS3 baseline (rollback image).
* `vendor_ramdisk00` — LZ4 stock platform, 29,241,054 bytes (244 modules).

The other profiles are stored compressed to avoid committing five more 64 MiB
images and are decompressed to disposable work directories during checks:

| Profile directory | Files | Uncompressed | Compressed size |
|---|---|---|---|
| `profiles/os3_cn/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst` | 64 MiB + 72,104,192 B | 33,662,843 B + 17,377,120 B |
| `profiles/os4_global/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst` | 64 MiB + 72,265,216 B | 33,715,891 B + 17,412,158 B |
| `profiles/os4_cn/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst` | 64 MiB + 72,265,472 B | 33,715,860 B + 17,410,541 B |
| `profiles/aosp16/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst`, `bootconfig` | 64 MiB + 35,011,328 B + 149 B | 23,354,029 B + 7,726,670 B + 149 B |
| `profiles/aosp17/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst`, `bootconfig` | 64 MiB + 43,010,048 B + 28 B | 29,307,301 B + 8,887,684 B + 28 B |

`platform.cpio.zst` is the uncompressed stock type-1 CPIO from that profile's
vendor_boot, compressed with zstd so its SHA-256 can be checked directly against
`platform_cpio_sha256` in the manifest. `vendor_boot_stock.img.zst` must
decompress to exactly 67,108,864 bytes with `stock_image_sha256`. The manifest
also pins module counts/vermagics, bootconfig expectations and DTB SHA-256.

Validate all committed profile inputs without building:

```bash
python3 device/xiaomi/rodin/tools/vendor_boot_profiles.py check-manifest
```

### Building and outputs

`tools/make-orangefox-vendor-boot.sh` defaults to `--profile os3_global` for
backward compatibility and accepts `--profile <name>` or `--profile all`. Each
output name carries `rodin` and its short `file_tag` so files can never be
mistaken for another device, region or OS:

```
OrangeFox-rodin-HyperOS3-Global-AVB-ENABLED.img
OrangeFox-rodin-HyperOS3-Global-AVB-DISABLED.img
OrangeFox-rodin-HyperOS3-CN-AVB-ENABLED.img
OrangeFox-rodin-HyperOS4-Global-AVB-ENABLED.img
OrangeFox-rodin-HyperOS4-CN-AVB-ENABLED.img
OrangeFox-rodin-AOSP16-AVB-ENABLED.img
OrangeFox-rodin-AOSP17-AVB-ENABLED.img
```
(each profile has both `AVB-ENABLED` and `AVB-DISABLED` variants)

* `AVB-ENABLED` keeps that profile's stock platform CPIO, stock bootconfig, the
  disposable patched stock DTB and an unsigned AVB hash footer carrying that
  stock image's footer fingerprint.
* `AVB-DISABLED` uses the same profile inputs with first-stage AVB mount flags
  stripped from that profile's fstab path (`first_stage_ramdisk/fstab.mt6899` for
  HyperOS, `first_stage_ramdisk/system/etc/fstab.mt6899` for AOSP) and no AVB
  footer.
* Only the recovery fragment is new; every platform file, module, stock DTB
  (except the documented disposable `mediatek,usb-offload` removal) and
  bootconfig byte is checked against the profile baseline before publishing.
* `RODIN-ORANGEFOX-OUTPUTS.tsv`, `RODIN-ORANGEFOX-SHA256SUMS.txt` and
  `RODIN-ORANGEFOX-BUILD.md` record the actual profile inputs, hashes,
  fingerprints, module counts and the separately-labelled product identity.
* Before flashing any profile, retain **that profile's exact stock
  `vendor_boot.img`** as rollback. Never flash a Global image on a China basis,
  or an OS3 image on an OS4 basis, or an AOSP image built from another platform.
  Static checks and CI do not prove hardware boot, FBE, touch, display, USB,
  Fastbootd or normal Android boot; no image here is flash-approved.

### AOSP profiles

The two AOSP profiles (`aosp16` from Lunaris AOSP 3.14 and `aosp17` from
PixelOS 17.0) are separate from HyperOS and from each other. An AOSP ROM ships
its own platform ramdisk, bootconfig, unwrapped FDT and AVB fingerprint; it must
never reuse a HyperOS platform, stock image, AVB fingerprint or bootconfig. Both
are committed and included in `--profile all`. Their platform CPIOs are kept
verbatim (the HyperOS sanitizer is not applied), their raw FDTs are preserved
byte-for-byte, and each keeps its own bootconfig and stock AVB fingerprint.

To add a future AOSP ROM, the importer rejects any source matching a pinned
HyperOS stock image, platform CPIO or AVB fingerprint; its legacy output path
`prebuilt/aosp/` is not wired into the committed manifest:

```bash
bash device/xiaomi/rodin/tools/import-aosp-vendor-boot.sh <aosp vendor_boot.img>
```

For a committed profile, record the measured hashes, module count/vermagic,
bootconfig and fingerprint in `prebuilt/vendor_boot_profiles.json` and store the
compressed inputs under `prebuilt/profiles/<profile>/`.

### BootControl HAL supplement for AOSP platforms

The stock HyperOS platform ramdisks contain MediaTek's AIDL BootControl
service `system/bin/hw/android.hardware.boot-service.mtk_recovery` and its
`system/lib64/libmtk_bsg.so` dependency. The AOSP16/17 platform ramdisks carry
only `first_stage_ramdisk/system/etc/fstab.mt6899` and kernel modules, while
`init.recovery.mt6899.rc` starts `rodin_boot_hal` early because vold metadata
decryption waits on `IBootControl/default`. The two MediaTek files are therefore
tracked in `prebuilt/boot-hal/` (extracted read-only from stock HyperOS; the
OS3/OS4 Global and CN platforms all carry byte-identical copies) and copied by
`device.mk` into `recovery/root/system/bin/hw/` and
`recovery/root/system/lib64/`. The OrangeFox build supplies the AIDL boot
framework libraries itself, so no other platform libraries are overlaid. See
`prebuilt/boot-hal/README.md` for hashes, provenance and the recovery-only
scope.

## Recorded `os3_global` baseline provenance (measured, not assumed)

The recorded 2026-10-09 baseline was cross-checked against the committed copy.
The tester's current installed revision/active slot still needs confirmation:

* `sha256(vendor_boot_stock.img)` = `d69219243c3a779b4d8520326bf5ca9548aced2b8b2005d6f45d873c9aa85f60`;
  the AVB footer and platform `prop.default` declare
  `alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/AP3A.240905.015.A2/OS3.0.302.0.WOJMIXM:user/release-keys`.
  Earlier documentation incorrectly attributed the POCO fingerprint to this
  footer; the supplied sibling root vbmeta carries POCO fingerprints for dtbo
  and odm separately. Android 15, recorded security patch 2026-08-01 — **global
  (MIXM)**; there is no `WOJCNXM` token anywhere in the image.
* The `os3_global` platform ramdisk is 29,241,054 bytes: 749 entries and 244
  kernel modules, every one built for kernel
  `6.6.118-android15-8-g461cf67b3067`. OS4 platforms have 752 entries and 247
  modules for their own kernels.
* The previous baseline was `f3e58747...e25177` (`OS3.0.8.0.WOJMIXM`, kernel
  `6.6.89-android15-8-g03fb7c87b0b5`, platform 29,231,353 bytes). A build made
  from it reportedly looped on OS3.0.302.0. That does not prove a live module
  rejection or first-stage panic: logs were not available, and release-string
  differences alone are inconclusive under MODVERSIONS. Matching
  region/revision/profile is still required; external unified-region claims do
  not permit substitutions.
* The OrangeFox packer patches only a disposable copy of the stock wrapped DTB
  to remove `mediatek,usb-offload` from the xHCI node (so recovery USB/ADB can
  register without Android's USB-audio offload provider); stock files remain
  untouched. This is an experimental preservation profile, **not** proof that
  normal boot is unchanged: generic `/init` normally comes from `init_boot`, and
  actual bootloader fragment selection is still unaudited.

Sibling-file notes for the historical baseline:

* `kernel` (17,184,688 B) — kernel from `boot.img` of the previous revision
  (lz4 legacy, kernel 6.6.89). Nothing in the build packs it; treat it as
  historical and refresh from a dump if needed.
* `dtb/mt6899-rodin.dtb` (444,841 B) — bare device tree (FDT);
  `BOARD_PREBUILT_DTBIMAGE_DIR` points here.
* `dtb/mt6899-rodin.dtb.mtk-wrapped` (444,905 B) — same stock DTB with
  MediaTek's wrapper/padding, input to `tools/patch-vendor-boot-dtb.py`.
* `vendor_boot_stock.img` (67,108,864 B) — untouched `os3_global` stock
  `vendor_boot`; **this is the rollback image**, never delete or substitute it.
* `modules/*.ko` — seven unmodified historical recovery inputs with a 6.6.89
  release string. Compatibility/initialization is unverified; loading is
  disabled. Do not enable based on vermagic alone: `vendor_ramdisk00` (OS3)
  carries `6.6.118-android15-8-g461cf67b3067-4k`. Offline comparison found
  matching `module_layout=4e276f37` for all seven and no shared-subset
  disagreement, but this is not a live exported-CRC, dependency, signature or
  initialization test. The unmodified SCP/touch path still has unresolved
  firmware/reserved-memory prerequisites.
* `init_boot.img` is not committed. The supplied sibling from the HyperOS4
  folder (despite the path name) shows Android 16/API 36 generic properties and
  verification-disabled vbmeta headers; matching stock identity and LK order
  remain blocked, and no replacement is approved.

## Regenerating from an exact firmware dump

```bash
bash device/xiaomi/rodin/tools/extract-prebuilts.sh /path/to/firmware/images
```

The script slices bytes (lz4/cpio magic checks, `d0 0d fe ed` DTB magic, and
`vendor_boot.img` exactly 67,108,864 bytes). For another profile, re-extract
both its stock `vendor_boot.img` and platform CPIO, record the measured hashes
and AVB fingerprint in `prebuilt/vendor_boot_profiles.json`, and update the
profile files atomically; do not edit a profile to borrow another region's or
OS generation's bytes. Verify any checked-out copy with:

```bash
python3 device/xiaomi/rodin/tools/vendor_boot_tool.py info prebuilt/vendor_boot_stock.img
python3 device/xiaomi/rodin/tools/vendor_ramdisk.py info prebuilt/vendor_ramdisk00
```

## Recovery-only modules and Git size

Matching stock platforms contain 244 (OS3) or 247 (OS4) modules; some
recovery-relevant names can also exist in platform or extracted `vendor_dlkm`.
`device.mk` packages `prebuilt/modules/*.ko` plus a **disabled** diagnostic init
service; the packer permits at most seven recovery modules and never enables the
loader. Compressed size guards are protective, not measured hardware limits.

The baseline raw binaries are about 95 MiB (`vendor_boot_stock.img` 64 MiB plus
`vendor_ramdisk00` ~28 MiB); the five compressed profile directories add about
207 MiB. All individual files are below GitHub's 100 MiB hard limit. The
repository intentionally commits these profile inputs so cloud builds are
reproducible without downloading firmware; the legacy import path
`prebuilt/aosp/` stays local/untracked.
