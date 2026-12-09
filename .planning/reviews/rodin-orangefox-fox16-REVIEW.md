# rodin: OrangeFox `fox_16.0` deep review

Date: 2026-11-03. **Read-only review; no build, flash, import or tree migration.**
**Verdict: `fox_16.0` is the correct source branch for this device, but a rodin
OrangeFox candidate is not flash-ready and none exists yet.**

This review reads the official OrangeFox `fox_16.0` sources and the pinned
reference device tree, then maps them onto our own Global
`OS3.0.302.0.WOJMIXM` inputs. It copies no external source, patch, binary,
firmware or prebuilt. It performs no partition operation.

## 1. Why `fox_16.0`

| Fact | Evidence |
|---|---|
| The installed generic first stage is Android 16 / API 36 | Tester-confirmed bundle, `system/etc/ramdisk/build.prop` and the `/init` ELF note; see `rodin-init-boot-REVIEW.md` |
| `fox_16.0` pins AOSP `android-16.0.0_r1` | `manifest` `fox_16.0` `default.xml` |
| `fox_16.0` is the newest official OrangeFox branch | `git ls-remote` on `bootable/recovery`: `fox_10.0`, `fox_11.0`, `fox_12.1`, `fox_14.1`, `fox_16.0`, `fox_16.0_wifidev` |
| PBRP cannot build an API 36 init | `manifest_pb` has no Android 15/16 branch; `android-14.0` is AOSP `android-14.0.0_r17` |

Building on `fox_16.0` removes the forced API 36 → 34 init handoff that a
PBRP-native second stage would require. That handoff is *statically plausible*
but unproven; `fox_16.0` avoids needing to prove it. The recovery runtime then
belongs to one API 36 source tree instead of mixing a stock API 35/36 platform
with an API 34 PBRP init.

`fox_16.0` still does not make the device tree. It supplies the recovery source,
the build integration and OrangeFox's own files; the rodin board, kernel inputs,
modules, TEE/touch blobs and product layout remain ours.

## 2. Pinned evidence

| Repository | Revision | Role |
|---|---|---|
| `gitlab.com/OrangeFox/manifest` | `fox_16.0` = `64cf55fbad23f7b4677fc0b9ed6bc6e2e2cd8628` | AOSP `android-16.0.0_r1` plus OrangeFox layers |
| `gitlab.com/OrangeFox/bootable/recovery` | `fox_16.0` = `0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2` | OrangeFox recovery source |
| `gitlab.com/OrangeFox/build/make` | `fox_16.0` = `1bffc0092f671d6fc2bd3604c56ccc30856ce4a6` | Vendor-boot build hooks |
| `gitlab.com/OrangeFox/build/soong` | `fox_16.0` = `6dc77879464584ef3f178cae622134ed0bf19e1e` | Soong configuration |
| `gitlab.com/OrangeFox/vendor/twrp` | `fox_16.0` = `3e0b71f4d1f624f7ea462507a1b974d80cc65627` | TWRP/OrangeFox build config |
| `gitlab.com/OrangeFox/vendor/recovery` | `main` = `428b7583b2a94df82d4031ebcc4729f847b684b5` (resolved 2026-11-03) | `OrangeFox_A16.sh` forwarder and `OrangeFox_vendor.sh` |
| `gitlab.com/OrangeFox/device/mondrian` | `fox_16.0` = `c09654508af5839c78e97e309dcffc65a735454a` | **Reference only**: official fox_16.0 device-tree structure |
| `woshimaniubi8/orangefox_twrp_device_xiaomi_rodin` | `90b75c7a640e6012dfafd2a9b084547d5483e174` | **Reference only**: `fox_14.1` rodin device tree |

Two supply-chain facts matter:

1. The `fox_16.0` manifest includes `vendor/recovery` at **`main`, a moving
   branch**, not at `fox_16.0`. The effective build script is
   `vendor/recovery/OrangeFox_vendor.sh`; `OrangeFox_A16.sh` on `main` is a
   19-byte forwarder. A reproducible build must pin the resolved commit
   `428b7583...` in a local manifest and record it in the artifact metadata.
2. `device/mondrian` is the only official `fox_16.0` device tree in `fox.xml`.
   It is a Qualcomm reference, not a rodin board, and must not be included in a
   rodin build.

## 3. What `fox_16.0` already provides (verified in the pinned sources)

| Capability | Where | Consequence for rodin |
|---|---|---|
| Vendor-boot build hooks | `build/make/core/Makefile` calls `Fox_Before_Recovery_Image` / `Fox_After_Recovery_Image` with `FOX_MANIFEST_VER="16.0"` | The older `fox_14.1` `orangefox-build-make.patch` is already upstream; do not apply it |
| Automatic vendor-boot recovery detection | `OrangeFox_vendor.sh`: `BOARD_INCLUDE_RECOVERY_RAMDISK_IN_VENDOR_BOOT=true` or `INSTALLED_VENDOR_BOOTIMAGE_TARGET` sets `IS_VENDOR_BOOT_RECOVERY=1` | Our existing `BOARD_INCLUDE_RECOVERY_RAMDISK_IN_VENDOR_BOOT := true` is understood |
| A/B and virtual-A/B detection | `AB_OTA_UPDATER`, `PRODUCT_VIRTUAL_AB_OTA`, `BOARD_BOOT_HEADER_VERSION` | Our board values already trigger the right path |
| `OF_USE_DMCTL` | `bootable/recovery/orangefox.mk` and `partition.cpp` | Available for Format Data on the FBE mapping |
| Generic `/usb_otg` handling | `partitionmanager.cpp`, `partition.cpp` | A base exists, but rodin's Type-C host role switch and VBUS are still device work |
| Fake OMAPI | `external/se_omapi` in the manifest | The build can link an OMAPI shim; it does not supply the MiTEE services |
| `TARGET_RECOVERY_DEVICE_DIRS` layout | `build/make/core/Makefile` expands `$(d)/recovery/root` | Our existing `device/xiaomi/rodin/recovery/root` is directly compatible |
| API 36 UPX exception | `OrangeFox_vendor.sh` skips `init` and `keystore2` compression when `FOX_MANIFEST_VER=16.0` | Do not add a device workaround for this |
| OrangeFox flags | `OF_SCREEN_H`, `OF_STATUS_H`, `OF_QUICK_BACKUP_LIST`, `OF_NO_TREBLE_COMPATIBILITY_CHECK`, etc. | The `fox_rodin.mk` surface exists |
| MiSans fonts | `vendor/recovery` has `FOX_USE_MISANS_FONTS` | No device font blob is required just for CJK |

## 4. What `fox_16.0` does **not** provide (verified absent at the pinned revisions)

| Gap | Evidence | Required action |
|---|---|---|
| A rodin device tree | Only `device/mondrian` is in `fox.xml` | Write our own `device/xiaomi/rodin` product/board files |
| Stock MTK platform ramdisk preservation | The standard `vendorbootimage` builds the platform fragment from `TARGET_VENDOR_RAMDISK_OUT`; there is no `BOARD_PREBUILT_VENDOR_RAMDISK` in this Makefile | Repack after the build with stock `prebuilt/vendor_ramdisk00` and stock DTB (our `vendor_boot_tool.py rebuild` / `make-vendor-boot.sh` already does this shape) |
| `TW_DRM_BLANK_KEEP_PIPELINE` | Not in `build/soong/Android.bp`, `vendor/twrp/config/BoardConfigSoong.mk`, or `minuitwrp/graphics_drm.cpp` | The `fox_14.1` reference patch is **not** upstream; reimplement if blanking breaks the panel |
| Virtual-A/B mapper-alias guard | `Unmap_Super_Devices()` still deletes every `/dev/block/mapper` link except `userdata`; no `Super_Partition_List` check | Reimplement independently if Format Data fails on pending merges |
| `libprocessgroup_setup.so` self-copy fix | `bootable/recovery/prebuilt/Android.mk` still uses `$(TARGET_RECOVERY_ROOT_OUT)/system/lib64/libprocessgroup_setup.so` | Reimplement or verify an incremental build cannot zero the file |
| `OF_SKIP_POST_DECRYPT_THEME_RELOAD` | Not in `fox_16.0` `orangefox.mk` or source | Reference-patch addition; reimplement only if the SIGSEGV reproduces |
| `OF_LOAD_DEFAULT_LANGUAGE_BEFORE_DECRYPT` | Same | Reference-patch addition |
| MiTEE KeyMint/Gatekeeper/Weaver service graph | No rodin rc files in the source | Write independently from our own blobs and measured service names |
| TouchReport readiness barrier | No rodin service in the source | Write independently; shipping the daemon is not enough |
| Global 302 module/ABI handling | Device-specific | Use only our measured modules; do not import CN 303 or Global 301 payloads |
| xHCI `mediatek,usb-offload` removal | Device-specific DTB work | Decide only after a scoped normal-boot regression plan |

## 5. Reference `fox_14.1` fixes: upstream status

| Reference fix | Already in `fox_16.0`? | Note |
|---|---|---|
| `build/make` vendor-boot bridge (`Fox_*_Recovery_Image`) | **Yes** | `FOX_MANIFEST_VER="16.0"`; do not apply the old patch |
| `vendor/twrp` `tw_drm_blank_keep_pipeline` soong var | **No** | Reimplement if needed |
| DRM pipeline retention (`graphics_drm.cpp`) | **No** | Reimplement if needed |
| `libprocessgroup_setup.so` source path | **No** | Reimplement/verify |
| Virtual-A/B alias preservation | **No** | Reimplement/verify |
| FBE post-decrypt theme-reload avoidance | **No** | Reimplement only with evidence |
| Default-language-before-decrypt | **No** | Reimplement only with evidence |
| OMAPI bridge / Weaver readiness | Partially (`external/se_omapi` exists) | Device services still ours |
| SCP/Goodix/FocalTech recovery module patching | **No** | Do not import; decide whether to avoid the second-pass loader instead |
| Global/CN firmware profiles | **No** | Our own Global 302 profile only |
| MiSans/theme/language trims | Partial (`FOX_USE_MISANS_FONTS`) | Device choice |
| USB OTG host state machine | Generic `/usb_otg` only | Rodin Type-C/VBUS work remains |

The reference's `orangefox-*` patches are written against `fox_14.1` revisions.
Even where the concept still applies, the hunks do not. Applying them to
`fox_16.0` would be a blind import.

## 6. Device-tree mapping (draft implemented 2026-11-03)

The existing PBRP tree is reused at the board/partition/blob level, while the
product and OrangeFox configuration are separate files. What was implemented:

| File | State |
|---|---|
| `BoardConfig.mk` | Keeps every measured platform/partition/AVB value. Header is now product-neutral. Adds `TARGET_OTA_ASSERT_DEVICE := rodin` and `-include $(DEVICE_PATH)/fox_rodin.mk`. `TW_DRM_BLANK_KEEP_PIPELINE` stays commented out and the comment now says the flag does not exist in the pinned `fox_16.0` `build/soong`/`graphics_drm.cpp`; it is not a switch that can be flipped. |
| `device.mk` | Unchanged in shape: blob/module copy rules and properties remain. No PBRP-only package was added or removed by this draft. |
| `pb_rodin.mk` | Left in place as the PBRP comparison target. It is **not** a source of OrangeFox inputs. |
| `twrp_rodin.mk` (new) | Inherits `core_64_bit.mk`, `full_base.mk`, `device/xiaomi/rodin/device.mk`, then `vendor/twrp/config/common.mk`. `PRODUCT_NAME := twrp_rodin`, `PRODUCT_DEVICE := rodin`, `PRODUCT_SHIPPING_API_LEVEL := 35` (measured, see below), `PRODUCT_OTA_ENFORCE_VINTF_KERNEL_REQUIREMENTS := false`, Global 302 fingerprint and build description. |
| `fox_rodin.mk` (new) | Board scope. `FOX_TARGET_DEVICES := rodin`, `OF_USE_LZ4_COMPRESSION := 1`, `OF_ENABLE_LPTOOLS := 1` (`external/lptools` is in the official `fox_16.0` manifest), `OF_USE_LEGACY_BATTERY_SERVICES := 1`, `OF_SCREEN_H := 2400`, status bar height/indents. Each flag was checked against `bootable/recovery/orangefox.mk`; unimplemented reference flags stay out. |
| `AndroidProducts.mk` | Lists both products; lunch choices are `twrp_rodin-bp2a-eng`/`-userdebug` and `pb_rodin-eng`/`-userdebug`. The release token `bp2a` is the value `vendor/twrp/vars/aosp_target_release` resolves for this tree; confirm it against the pinned AOSP tag at build time. |
| `vendorsetup.sh` | Side-effect-free; `FOX_*`/`OF_*` exports are gated on `vendor/twrp/config/common.mk`, so a PBRP-only checkout does not inherit values it never consumes. |
| `tools/make-orangefox-vendor-boot.sh` (new) | End-to-end OrangeFox repack: copies the build's recovery root, removes only debug manifests, refuses `first_stage_ramdisk/fstab.mt6899`, checks the OrangeFox essentials and the 7-module ceiling, proves the stock platform is the 244-module Global 302 table with `mi_ext`, packs recovery as LZ4 legacy, platform as zstd -19, rebuilds with the stock DTB/wrapper, strips the build vbmeta, adds an unsigned AVB hash footer with the stock fingerprint, verifies the result, and publishes atomically. |
| `recovery/root/` | Layout unchanged. No FBE/TEE/touch rc was invented; those still wait on measured services. |
| `fox_callback.sh` | Not created. A callback is only worth adding once there is a measured post-processing need. |

The AOSP recovery root is assembled into
`$OUT/target/product/rodin/recovery/root` and that is the packer's input.
`TARGET_RECOVERY_DEVICE_DIRS += $(DEVICE_PATH)` was deliberately **not** added:
the board already points recovery at `recovery/root` through the existing
TWRP common configuration, and adding a second owner would copy the same tree
twice. Files therefore do not move to `twrp/recovery`.

Status: draft source only. Nothing here has been compiled, and no build output,
image or flash is implied.

### Product/API caution

`fox_16.0` is an API 36 **source tree**, but `PRODUCT_SHIPPING_API_LEVEL`
describes the device, not the tree. The stock Global 302 `prop.default` reports
`ro.build.version.sdk=35` and ends with `ro.product.first_api_level=35` (after
an earlier `34` line in `sysprop.txt`, which `proprop.txt` overrides). Set
`PRODUCT_SHIPPING_API_LEVEL := 35`. Do **not** copy the reference's 34, and do
not assume 36 merely because the generic first-stage `/init` is API 36.

`BUILD_FINGERPRINT` must name Global `OS3.0.302.0.WOJMIXM`, not the reference's
CN `OS3.0.303.0.WOJCNXM` or Global `OS3.0.301.0.WOJMIXM`. The installed
vendor_boot footer is Global 302, and no region substitution is authorized.

### Partition caution

Our `BOARD_MEDIATEK_DYNAMIC_PARTITIONS_PARTITION_LIST` omits `mi_ext`, while the
stock first-stage fstab and our own fstabs mount `mi_ext` as a logical
partition in the same super group. This does not block a recovery-only build,
but it is an inconsistency to resolve from the measured super metadata before
building any super image. Do not copy the reference's 11.8 GB CN-303 super
size or its `main` group.

## 7. Build pipeline (cloud)

The standard OrangeFox flow is necessary but **not sufficient**:

1. `repo init` the official `fox_16.0` manifest, plus a local manifest that pins
   `device/xiaomi/rodin` and the resolved `vendor/recovery` commit.
2. `lunch twrp_rodin-<release>-eng` (the release token comes from
   `vendor/twrp/vars/aosp_target_release`; verify it for the pinned AOSP tag).
3. `mka vendorbootimage` (or `recoveryimage`), which invokes
   `OrangeFox_vendor.sh` and produces a recovery root plus an AOSP-generated
   vendor_boot.
4. **Replace the generated platform fragment and DTB** with our stock Global
   302 inputs. The built recovery fragment is retained.
5. Add the AVB hash footer in the same shape as stock (algorithm NONE), keeping
   the 64 MiB partition size and the 69,632-byte footer reserve.
6. Verify fragment count/types, DTB bytes, bootconfig, recovery size and the
   final SHA-256 before publishing.

`make-vendor-boot.sh` implements steps 4–5 for the PBRP product. The
OrangeFox-shaped counterpart is `tools/make-orangefox-vendor-boot.sh`: it uses
the same `vendor_boot_tool.py rebuild … --strip-vbmeta` path followed by
`avbtool add_hash_footer`, but with an OrangeFox payload policy. It copies the
build's recovery root instead of editing it, removes only
`ramdisk-files.txt`/`ramdisk-files.sha256sum`, refuses a recovery-side
`first_stage_ramdisk/fstab.mt6899`, verifies the OrangeFox essentials
(`init`, `system/bin/recovery`, linker64, keystore2, fastbootd, adbd,
`recovery.fstab`, `twres/ui.xml`), caps recovery modules at 7, and fails instead
of trimming the fragment when it does not fit. The PBRP trim lists
(`libprotobuf-cpp-lite.so`, `magiskboot`/`bash`/`nano`) are not reused.

The stock platform fragment is 29,241,054 bytes of LZ4 and the recovery fragment
is the variable part. The existing combined-ramdisk guard is 62,000,000 bytes.
That guard is protective, not a measured hardware boundary. `fox_16.0`'s
standard build does not know about the stock fragment, so a size check must run
on the **repacked** image, not on the build-tree output.

`workflow_dispatch` is implemented in `.github/workflows/orangefox-build.yml`.
It is dispatch-only, so a push cannot publish an image. It pins the manifest,
`bootable/recovery`, `build/make`, `build/soong`, `vendor/twrp` and the resolved
`vendor/recovery` `main` commit, then asserts the R12.0 identity before building
`vendorbootimage` and running the OrangeFox packer. The default runner is the
Avrea 16-vCPU label, with 8/32-vCPU choices and `ubuntu-24.04` as a hosted
fallback; Avrea requires its GitHub App to be installed or the job stays queued.
A 200 GB Avrea persistent disk is an explicit, billed opt-in because the
provider does not document its scratch-disk size. The workflow was dispatched on
2026-11-30; run **46431159944** on commit `cf8e499` completed successfully and
produced `vendor_boot-rodin-orangefox-AVB-ENABLED.img` (67,108,864 bytes,
SHA-256 `75385bad…784c2e`). The image passed local SHA, AVB `NONE`, DTB/wrapper
byte-identity and recovery-content checks. Those are container/build checks,
not hardware boot evidence.

### Reproducibility

Record at build time:

- manifest commit `64cf55fb...`;
- `bootable/recovery`, `build/make`, `build/soong`, `vendor/twrp` commits;
- resolved `vendor/recovery` `main` commit (`428b7583...` at review time);
- device-tree commit;
- SHA-256 of `prebuilt/vendor_boot_stock.img`, `prebuilt/vendor_ramdisk00`,
  `prebuilt/dtb/mt6899-rodin.dtb`, every packaged blob and the final image.

A moving `main` pin that is not recorded makes the artifact unreproducible even
if the manifest branch is correct.

## 8. Runtime contracts and gates

These are unchanged by the branch choice; they must be re-verified on the
OrangeFox payload.

### FBE / TEE

- The installed system uses MiTEE KeyMint, Gatekeeper, Weaver and the Xiaomi
  secure-element service. Our tree ships 40 listed blobs and three `.ta` files,
  but **no service rc** for them. The stock platform fragment also has no TEE
  rc; its `/system/etc/init` contains only recovery/logd/boot/health fragments.
- A present binary and a closed ELF dependency graph do not start a service.
  Each service needs an imported rc, the right executable path, the right
  library path and a VINTF fragment visible to the chosen manager.
- The reference used `librodin_libcxx_compat.so` and `LD_PRELOAD`. We have not
  proven that our blobs need it, and a global libc++ substitution is not
  authorized. Decide per binary from our own ELF imports.
- `OF_USE_DMCTL` is available, but Format Data on an FBE mapping is still a
  hardware operation with no local test.

### Touch / haptics

- The reference runs TouchReport with matching algorithms, HAL, config paths and
  a readiness barrier. Our tree has no TouchReport service and no barrier.
- Our seven recovery modules are from kernel `6.6.89`, while the stock platform
  is `6.6.118`. The shared `module_layout` and shared CRCs agree, but the full
  exported-CRC, dependency, signature and SCP firmware initialization checks
  are not done. Recovery loading stays disabled.
- Do not enable the loader merely because the modules are present.

### USB / Fastbootd

- `fox_16.0` has generic `/usb_otg` handling, but rodin's Type-C host role,
  VBUS regulator and ADB/MTP detachment are device work.
- The stock DTB still contains `mediatek,usb-offload`. Removing it affects
  normal boot too, so it needs a scoped regression, not a blind edit.
- Fastbootd enumeration is still unverified on this device.

### Display blanking

- `fox_16.0` still tears down and rebuilds the atomic pipeline on blank/wake.
  If the MTK panel fails to recover, the `fox_14.1` keep-pipeline patch is the
  known reference concept, but it is not upstream and must be reimplemented and
  tested. Keep `TW_NO_SCREEN_BLANK` undefined.

### VINTF / service managers

- Recovery's `VintfObjectRecovery` scans `/system` fragments and accepts
  fragment-only layouts. Do not blindly relocate or delete the stock device
  fragments.
- The stock platform's `system/bin/init` and `servicemanager.recovery.rc` belong
  to the stock environment. `fox_16.0` builds its own API 36 init, so the
  earlier PBRP duplicate-ownership problem does not automatically carry over,
  but the merged path ownership still has to be audited on the actual artifact.

### Modules / normal boot

- Preserve the stock platform ramdisk, DTB wrapper, cmdline and fstab. The
  recovery fragment must not shadow `first_stage_ramdisk/fstab.mt6899`.
- Do not apply the reference's SCP/Goodix/FocalTech binary patches. If the
  second-pass loader is the problem, the safer first experiment is to not run
  it, not to patch a vendor module.

## 9. What is still missing before a hardware test

1. Active slot and exact installed ROM build revision.
2. Exact filename/SHA-256 of the last failing image and any bootloader/kernel/
   init logs.
3. A complete Global 302 vendor/vendor_dlkm dump (or a verified statement of
   which packaged blobs already come from it).
4. Independent TEE/touch service definitions and their measured library paths.
5. A decision on the device-specific patches that are not upstream (DRM
   keep-pipeline, VAB alias, `libprocessgroup_setup`, post-decrypt theme).
6. A decision on the recovery module path (disabled, or a measured safe subset).
7. ~~A pinned, recorded `vendor/recovery` commit in the build manifest.~~ The
   workflow pins `428b7583...` and asserts it before building.

The product and packer drafts do not close any of these. The successful build
makes the candidate attributable; it does not resolve these gates.

## 10. Deliberate next actions

1. ~~Create the OrangeFox product/board files as a draft.~~ Done 2026-11-03:
   `twrp_rodin.mk`, `fox_rodin.mk`, `AndroidProducts.mk` and `vendorsetup.sh`
   are in the tree, with no unverified runtime feature enabled. They compiled
   in run 46431159944.
2. ~~Add an OrangeFox-shaped repack path.~~ Done: `tools/make-orangefox-vendor-boot.sh`
   keeps the stock platform fragment, DTB/wrapper and AVB footer and verifies
   the final image. Regression tests cover the no-AVB repack, the fstab-shadow
   refusal and the missing-essentials refusal.
3. ~~Add a cloud workflow for `fox_16.0` that pins every repository and
   publishes only after the static repack checks pass.~~ Done:
   `.github/workflows/orangefox-build.yml` is dispatch-only, pins the six
   reviewed revisions, defaults to the Avrea 16-vCPU runner with a hosted
   fallback, and runs the OrangeFox packer before uploading. Run 46431159944
   completed on commit `cf8e499` and produced the 64 MiB image; it has not been
   tested on hardware.
4. Do not flash or treat the artifact as approved until the drift above is
   resolved or the candidate is explicitly labelled a static-only experiment.
   The next action is one agreed rollback-capable hardware test.

## 11. Statement of limits

This review began as a source/evidence comparison. It did not run a device and
did not modify any partition. The packer regression test repacks the stock
baseline with a synthetic recovery fragment and checks the container, DTB,
bootconfig and footer; that proves the container logic, not an OrangeFox
runtime. The cloud workflow compiled a real OrangeFox recovery and the
resulting image passed local SHA, AVB, DTB and content checks, but the image
has not run on the device. `fox_16.0` being the right branch does not make a
rodin image boot. The static validator, tree checks and ELF closure checks
certify only the static subset they inspect; they do not certify hardware
boot, FBE, touch, display, USB or normal Android boot.
