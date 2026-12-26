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

The rexprjkt OSS 16.2 and 17.0 module-source archives under `profiles/oss16/`
and `profiles/oss17/`, and the LineageOS 24 module-source archive under
`profiles/lineage24/`, are separate, explicitly pinned inputs consumed only by
the `universal` profile. They are not stock firmware baselines and carry no
stock image, DTB, bootconfig or AVB identity.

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
| `universal` | Universal All-in-One (HyperOS 3/4 + AOSP 16/17 + rexprjkt OSS + LineageOS 24, GKI 6.6) | `f751a3fd8907de860ecb0921f534b7f01fd99ec1e7c99a050a323e2e8c6f03bd` | synthesized from `hos` + `aosp16` + `aosp17` + `oss16` + `oss17` + `lineage24` | 946 / mixed (`6.6.118`: 247, `6.6.89`: 248, `6.6.143` AOSP/OSS: 226, `6.6.143` LineageOS 24: 225) |
| `hos` | HyperOS Unified (OS3/OS4 Global & CN, backed by `OS4.0.2.0.XOJMIXM`) | `f751a3fd8907de860ecb0921f534b7f01fd99ec1e7c99a050a323e2e8c6f03bd` | `4d4269ce018c1da12d082453c0fe52391d70ccb05326ad88cddf5eda9baf3a69` | 247 / `6.6.118-android15-8-gb0395fa07b32-4k` |
| `aosp16` | AOSP 16 Lunaris 3.14 (`Lunaris-AOSP-3.14-20261209`) | `034e82bac386d20236956d31f3bbde13dc119590b0f75bf1f42a7d5395c8bb0f` | `e059d749c2aa71b42c1ce3ea852ee80ef521859f572fdf53c7cec6ffd15c8240` | 247 / `6.6.118-android15-8-gb0395fa07b32-4k` |
| `aosp17` | AOSP 17 PixelOS 17.0 (`PixelOS_rodin-17.0-20261123`) | `157ff359628faaa85b40bbea7d3a636bcb6464fe503d275c4d526e42ec48dd65` | `85edbb110949851d1c8127dc88657ca65c948a3cf7325ba14098c99c9aec8670` | 226 / mixed (`6.6.143-android15-8-ge6c23f621ca6-4k`: 225, `6.6.162-android15-8-g824580839cbc-dirty-4k`: 1) |
| `halcyon` | Halcyon Android 17 (`CP2A.260605.016`, POCO/halcyon_rodin, kana-vane-hota 6.6.143) | `2474dd13d56cfa5c2803852108a130fae999d4f9990ce7253eb31b226bc37c83` | `d3a7641a2ec517018b4e2daf4cdc629009e989a861b474dc219c02cf28d959fc` | 225 / `6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c` |

The `halcyon` profile is built from the supplied `boot (1).img` (SHA-256
`31b138ee67b35991d7f28564d09f8d05c6211cb104255de7f42a0833fd897221`, 64 MiB,
kernel `6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c`, zero ramdisk size) and
`vendor_boot (1).img` pair (`vendor_boot` SHA-256 `2474dd13…` above). The
vendor_boot platform CPIO has 225 flat `/lib/modules/*.ko` modules, all with
vermagic `6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c`; its first-stage
`first_stage_ramdisk/system/etc/fstab.mt6899`, bootconfig
(`androidboot.serialconsole=0\n`, 28 bytes) and raw FDT (`d00dfeed`, 447,811
bytes) are kept from that exact stock image. It is a dedicated profile rather
than part of `universal`: the universal image already carries 946 modules and
adding this separate 225-module release would exceed the 62 MB combined
ramdisk guard. The `boot` image is recorded as kernel provenance in the
manifest; only the `vendor_boot` baseline is repacked into the OrangeFox image.

The `module_sources` object in the manifest pins the two rexprjkt OSS inputs
and the LineageOS 24 input:

| Source | Upstream branch / commit or baseline | CPIO SHA-256 | Modules / vermagic | Stored file |
|---|---|---|---|---|
| `oss16` | `rexprjkt/android_device_xiaomi_rodin-kernel` `16.2` (`17d7bffe…`) | `31740002cc6bc0d5eccebef6515038437ca9db1e0daf5ee02e5655045ff58b1e` | 248 / `6.6.89-android15-8-g03fb7c87b0b5-4k` | `profiles/oss16/platform.cpio.zst` |
| `oss17` | `rexprjkt/android_device_xiaomi_rodin-kernel` `17.0` (`d9a2b6ed…`) | `18e847a147ce8a864bb2040d8a4713f58c926651cb26bc2448eb8b01c76e7f19` | 225 / `6.6.143-android15-8-ge6c23f621ca6-4k` | `profiles/oss17/platform.cpio.zst` |
| `lineage24` | Unofficial LineageOS 24.0 `rodin` vendor_boot (2026-12-19 build, source vendor_boot SHA-256 `628f682b…`) | `a4b34cac5d148f37309defad81b007566fcb587980ccd6ea2c95f99abe34c15d` | 225 / `6.6.143-android15-8-ge73c6b29af13-4k` | `profiles/lineage24/platform.cpio.zst` |

Each OSS source archive contains its compiled `.ko` files plus its two
first-stage load lists (`modules.load` from upstream `modules.load.vendor_ramdisk`
and `modules.load.recovery`); dependency metadata is synthesized
deterministically during universal platform generation. The OSS16 source uses
the 6.6.89 copies of `scp.ko`, `xiaomi_touch_rodin.ko`,
`goodix_core_rodin.ko` and `focaltech_touch_rodin.ko` in place of upstream
`vendor_ramdisk`'s stale 6.6.77 entries (byte-identical to the local 6.6.89
`prebuilt/modules/` copies). The OSS17 source is the 225-module intersection
with AOSP 17; AOSP 17's `xm_power.ko` is retained in the shared release
directory.

The LineageOS 24 source is extracted from that ROM's vendor_boot platform
ramdisk. It carries the 225 `.ko` files plus Lineage's stock `modules.load`,
`modules.load.recovery`, `modules.dep`, `modules.alias` and `modules.softdep`.
Lineage's first-stage userspace files (`linker64`, `libc`, `fsck` and its
shorter fstab) are deliberately excluded from the source archive. LineageOS 24
does not ship `scp.ko`, and its touch modules contain none of the guarded SCP
symbols, so its module bytes are preserved verbatim without ELF guards. Its
exact `uname -r` release directory is required because AOSP `first_stage_init`
selects `/lib/modules/<uname -r>/` with no fallback when that directory exists.

The unified `hos` profile uses the 247-module `os4_global` baseline (a strict
superset of OS3's 244 modules, sharing identical `fstab.mt6899` and wrapped DTB
across all four HyperOS dumps) so a single HyperOS recovery image serves Global
and China across compatible Android 15 6.6 GKI kernels. Legacy `os3_global`,
`os3_cn` and `os4_cn` inputs remain archived on disk for rollback and historical
checks.

Exact stock AVB footer fingerprints (raw footer bytes, checked against each
profile's baseline image):

* `hos` — `alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/AP3A.240905.015.A2/OS4.0.2.0.XOJMI:user/release-keys` (the stock footer literally says `XOJMI`, not `XOJMIXM`)
* `aosp16` — `Xiaomi/lineage_rodin/rodin:16/BP4A.251205.006/eng.androi:user/release-keys`
* `aosp17` — `POCO/custom_rodin/rodin:17/CP2A.260605.016/eng.naokos:userdebug/release-keys`
* `halcyon` — `POCO/halcyon_rodin/rodin:17/CP2A.260605.016/eng.buxx:userdebug/release-keys`

All seven stock images have header v4, a 64 MiB (67,108,864 bytes) partition
size and page size 4096. The four HyperOS stock images also share header size
2128, zero-length stock bootconfig, cmdline
`bootopt=64S3,32N2,64N2 erofs.reserved_pages=64`, and the identical 444,905-byte
MediaTek-wrapped DTB
(`prebuilt/dtb/mt6899-rodin.dtb.mtk-wrapped`, SHA-256
`3417cb52607069aa942da6d7d323886cd753d2ea181783d0c05f1f12861d9cc6`). Their
platform ramdisks, recovery fragments, AVB footers and fingerprints differ:
OS4 platforms carry 247 modules, adding `dynamic_readahead.ko`,
`mi_wq_dynamic_priority.ko` and `node_cache.ko`; OS4 `prop.default`, sepolicy,
contexts and e2fs/erofs tools are not OS3 bytes. The three AOSP-style baselines
(`aosp16`, `aosp17` and `halcyon`) carry their own platform ramdisks,
bootconfigs and unwrapped FDTs (documents carry `d00dfeed`); the packer leaves
an AOSP raw FDT byte-for-byte unchanged instead of applying the HyperOS
wrapped-DTB patch. **No merged firmware image is built or claimed.**

### Storage layout

`os3_global` keeps its original raw/LZ4 prebuilts:

* `vendor_boot_stock.img` — untouched 64 MiB Global OS3 baseline (rollback image).
* `vendor_ramdisk00` — LZ4 stock platform, 29,241,054 bytes (244 modules).

The other profiles are stored compressed to avoid committing six more 64 MiB
images and are decompressed to disposable work directories during checks:

| Profile directory | Files | Uncompressed | Compressed size |
|---|---|---|---|
| `profiles/os3_cn/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst` | 64 MiB + 72,104,192 B | 33,662,843 B + 17,377,120 B |
| `profiles/os4_global/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst` | 64 MiB + 72,265,216 B | 33,715,891 B + 17,412,158 B |
| `profiles/os4_cn/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst` | 64 MiB + 72,265,472 B | 33,715,860 B + 17,410,541 B |
| `profiles/aosp16/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst`, `bootconfig` | 64 MiB + 35,011,328 B + 149 B | 23,354,029 B + 7,726,670 B + 149 B |
| `profiles/aosp17/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst`, `bootconfig` | 64 MiB + 43,010,048 B + 28 B | 29,307,301 B + 8,887,684 B + 28 B |
| `profiles/halcyon/` | `vendor_boot_stock.img.zst`, `platform.cpio.zst`, `bootconfig` | 64 MiB + 46,579,712 B + 28 B | 30,156,703 B + 9,474,027 B + 28 B |
| `profiles/oss16/` | `platform.cpio.zst` | 36,615,168 B | 8,055,546 B |
| `profiles/oss17/` | `platform.cpio.zst` | 35,621,376 B | 6,747,227 B |
| `profiles/lineage24/` | `platform.cpio.zst` | 42,985,728 B | 8,880,549 B |

`platform.cpio.zst` is the uncompressed stock type-1 CPIO from that profile's
vendor_boot, compressed with zstd so its SHA-256 can be checked directly against
`platform_cpio_sha256` in the manifest. `vendor_boot_stock.img.zst` must
decompress to exactly 67,108,864 bytes with `stock_image_sha256`. The manifest
also pins module counts/vermagics, bootconfig expectations and DTB SHA-256. For
the three module sources (`oss16`, `oss17` and `lineage24`),
`platform_cpio_sha256` pins the uncompressed module-source CPIO archive and the
manifest also pins module count and single vermagic.

Validate all committed profile inputs without building:

```bash
python3 device/xiaomi/rodin/tools/vendor_boot_profiles.py check-manifest
```

### Building and outputs

`tools/make-orangefox-vendor-boot.sh` defaults to `--profile hos` and accepts
`--profile <name>` or `--profile all`. With AVB enabled and disabled variants,
`--profile all` publishes **10 images**:

```
OrangeFox-rodin-Universal-AVB-ENABLED.img
OrangeFox-rodin-Universal-AVB-DISABLED.img
OrangeFox-rodin-HyperOS-AVB-ENABLED.img
OrangeFox-rodin-HyperOS-AVB-DISABLED.img
OrangeFox-rodin-AOSP16-AVB-ENABLED.img
OrangeFox-rodin-AOSP16-AVB-DISABLED.img
OrangeFox-rodin-AOSP17-AVB-ENABLED.img
OrangeFox-rodin-AOSP17-AVB-DISABLED.img
OrangeFox-rodin-Halcyon-AVB-ENABLED.img
OrangeFox-rodin-Halcyon-AVB-DISABLED.img
```

The `halcyon` profile keeps the supplied 225-module stock platform CPIO
verbatim (except the optional first-stage AVB fstab strip), recompresses it
with LZ4 legacy, preserves the raw FDT and 28-byte bootconfig, and carries the
stock `POCO/halcyon_rodin` AVB fingerprint. With the ~43.7 MB recovery fragment
from the reference build, the platform + recovery ramdisks total about
60,366,000 bytes, leaving roughly 1.63 MB under the 62 MB protective guard;
static/local checks only, no hardware boot validation is claimed.

The `universal` profile synthesizes one platform CPIO from `hos` + `aosp16` +
`aosp17` + `oss16` + `oss17` + `lineage24` and emits four exact-vermagic
release directories under `/lib/modules/<uname -r>/` (946 modules total):

* `6.6.118-android15-8-gb0395fa07b32-4k` — 247 HyperOS modules; the AOSP 16
  `panel-o10-36-02-0b-dsc-vdo.ko` and `panel-o10-42-02-0a-dsc-vdo.ko` bytes
  replace the HyperOS copies so custom AOSP kernels that fall back to that
  alphabetically-first directory do not load unpatched display modules and
  flicker.
* `6.6.89-android15-8-g03fb7c87b0b5-4k` — 248 rexprjkt OSS 16.2 modules with
  OSS 16.2's own `modules.load`/`modules.load.recovery` lists. The emitted
  `scp.ko`, `goodix_core_rodin.ko` and `focaltech_touch_rodin.ko` copies are
  symbol-guarded (`mov w0,#0; ret` at the 13 target entry points) so recovery
  first-stage strict loading cannot enter the absent SCP path or panic before
  OrangeFox starts; all exported symbols and MODVERSIONS CRCs are unchanged.
* `6.6.143-android15-8-ge6c23f621ca6-4k` — shared by AOSP 17 and OSS 17.0: 225
  common modules use OSS 17.0 bytes and AOSP 17's `xm_power.ko` is retained
  (226 total). AOSP 17's load lists are kept because they are strict supersets
  of OSS 17's two lists minus only `xm_power.ko`; `xm_power.ko` is statically
  MODVERSIONS-compatible with OSS 17's exported symbol set (all 36 undefined
  symbols and 37 CRCs covered, zero mismatches, all kernel-provided).
* `6.6.143-android15-8-ge73c6b29af13-4k` — 225 LineageOS 24.0 modules with
  Lineage's stock `modules.load`, `modules.load.recovery`, `modules.alias` and
  `modules.softdep`; only `modules.dep` prefixes are rewritten to relative
  paths. Because AOSP `first_stage_init` selects the exact `uname -r` directory
  and does not fall back once that directory exists, this keeps the modules
  matching LineageOS 24's kernel release. The downloaded LineageOS vendor_boot
  is the 2026-12-19 build; the 2026-12-23 build reported in the field carries
  the same kernel vermagic, but exact platform byte identity across those two
  builds was not independently confirmed.

For both OSS-aware directories the builder generates relative `modules.dep` from
ELF undefined-symbol consumers and `__ksymtab_*` exports in reverse topological
order, and generates `modules.alias`/`modules.softdep` from each module's
`.modinfo` using libmodprobe canonical names; this was validated against stock
AOSP 17 metadata (identical dependency sets, alias and softdep multiset). The
LineageOS 24 directory keeps its stock metadata (only `modules.dep` prefixes
are rewritten to relative paths), and the HyperOS directory keeps its stock
metadata with `/lib/modules/` prefixes rewritten to relative paths. Module CPIO
entries are interleaved by basename across release directories to improve zstd
compression; the synthesized CPIO is deterministically 143,287,808 bytes raw
(SHA-256 `eef6bfc5884ddca1d7794664bf99ccee87353f1e9882304aa1ec2c4b8f215289`),
compresses with `zstd -19` to about 12.85 MB, and leaves about 5.4 MB of
headroom under the 62 MB combined-ramdisk guard with the ~43.7 MB recovery
fragment. All OSS and LineageOS 24 compatibility conclusions are
static/local-only; no OSS or LineageOS 24 kernel or image has been
hardware-tested.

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

The three AOSP-style profiles (`aosp16` from Lunaris AOSP 3.14, `aosp17` from
PixelOS 17.0 and `halcyon` from the supplied POCO/halcyon_rodin Android 17
pair) are separate from HyperOS and from each other. An AOSP ROM ships its own
platform ramdisk, bootconfig, unwrapped FDT and AVB fingerprint; it must never
reuse a HyperOS platform, stock image, AVB fingerprint or bootconfig. All three
are committed and included in `--profile all`. Their platform CPIOs are kept
verbatim (the HyperOS sanitizer is not applied), their raw FDTs are preserved
byte-for-byte, and each keeps its own bootconfig and stock AVB fingerprint.
`halcyon` additionally pins the matching `boot (1).img` SHA-256 and the exact
`6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c` kernel/module vermagic; its stock
platform modules are flat under `/lib/modules/*.ko`, so no release-directory
rewrite is needed, and its module bytes are kept unchanged without recovery
symbol guards because it ships no `scp.ko` and its touch modules lack the
guarded SCP entry points.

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

Matching stock platforms contain 244 (OS3), 247 (OS4) or 225 (Halcyon)
modules; some recovery-relevant names can also exist in platform or extracted
`vendor_dlkm`. `device.mk` packages `prebuilt/modules/*.ko` plus a **disabled**
diagnostic init service; the packer permits at most seven recovery modules and
never enables the loader. Compressed size guards are protective, not measured
hardware limits.

The baseline raw binaries are about 95 MiB (`vendor_boot_stock.img` 64 MiB plus
`vendor_ramdisk00` ~28 MiB); the six compressed profile directories add about
250 MiB. All individual files are below GitHub's 100 MiB hard limit. The
repository intentionally commits these profile inputs so cloud builds are
reproducible without downloading firmware; the legacy import path
`prebuilt/aosp/` stays local/untracked.
