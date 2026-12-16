# prebuilt/ — binaries taken from the stock firmware

Stock image/PLATFORM/DTB inputs are extracted from a firmware dump. Recovery
modules and the historical kernel below have separate, older provenance; do not
assume every prebuilt was extracted together. Use **the exact firmware revision
installed on the device**. Do not
reuse a dump from another revision and expect video/touch/storage to behave;
regenerate it after every firmware update.

## Which region *and revision* are these from? (measured, not assumed)

The recorded 2026-10-09 baseline was cross-checked against the committed copy.
The tester's **current** installed revision/active slot still needs confirmation:

* `sha256(vendor_boot_stock.img)` = `d6921924...9aa85f60`; the AVB footer and
  PLATFORM `prop.default` declare
  `alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/AP3A.240905.015.A2/OS3.0.302.0.WOJMIXM:user/release-keys`.
  Earlier documentation incorrectly attributed the POCO fingerprint to this
  footer; the supplied sibling root vbmeta carries POCO fingerprints for dtbo
  and odm separately.
  Android 15, recorded security patch 2026-08-01 — **global (MIXM)**; there is no
  `WOJCNXM` token anywhere in the image.
* The platform ramdisk here is 29,241,054 bytes: 749 entries and **244 kernel
  modules, every one of them built for kernel `6.6.118-android15-8-g461cf67b3067`**.

The baseline before this one was `f3e58747...e25177` (`OS3.0.8.0.WOJMIXM`,
kernel `6.6.89-android15-8-g03fb7c87b0b5`, platform 29,231,353 bytes). A build
made from it reportedly looped on OS3.0.302.0. That does not prove a live module
rejection or first-stage panic: logs were not available, and release-string
differences alone are inconclusive under MODVERSIONS. Matching region/revision
is still required; external unified-region claims do not permit substitutions.

Consequence: this build keeps the platform ramdisk, stock DTB and cmdline the
device was recorded using. The OrangeFox packer patches only a disposable copy
of the wrapped DTB to remove `mediatek,usb-offload` from the xHCI node (so
recovery USB/ADB can register without Android's USB-audio offload provider);
these stock files remain untouched. This is an experimental preservation profile, **not** proof
that normal boot is unchanged: generic `/init` normally comes from `init_boot`,
and actual bootloader fragment selection is still unaudited. On another revision, extract
again first: `tools/extract-prebuilts.sh`, or pull the type-1 fragment out of
that revision's `vendor_boot.img` with
`tools/vendor_boot_tool.py extract-ramdisk --type 1 --out prebuilt/vendor_ramdisk00`.
`tools/verify-tree.sh` now compares the vermagic of the modules in
`prebuilt/modules/` with the modules inside the platform ramdisk and warns when
they belong to different kernels.

| File | Size (global MIXM package dump) | What it is |
|---|---|---|
| `kernel` | 17,184,688 | Kernel from `boot.img` of the *previous* revision (lz4 legacy, kernel 6.6.89). Nothing in the build packs it — treat it as historical, and refresh it from a dump if you need it for tooling. |
| `vendor_ramdisk00` | 29,241,054 | Stock **PLATFORM** support, recovery second-stage userspace and 244 MediaTek modules with a 6.6.118 release string. The current AVB-enabled preservation profile only recompresses the cpio; AVB-disabled variants rewrite fstabs. Full preservation is experimental, not a proven requirement. |
| `dtb/mt6899-rodin.dtb` | 444,841 | Bare device tree (FDT) for this board. `BOARD_PREBUILT_DTBIMAGE_DIR` points here. |
| `dtb/mt6899-rodin.dtb.mtk-wrapped` | 444,905 | Same stock DTB with MediaTek's wrapper (plus trailing padding), used as the input to `tools/patch-vendor-boot-dtb.py`; the stock file itself is never modified. |
| `vendor_boot_stock.img` | 67,108,864 | Untouched stock `vendor_boot`. **This is the rollback image** — never delete it. |
| `modules/*.ko` | — | Seven unmodified recovery inputs with a `6.6.89` release string. Compatibility/initialization is unverified; recovery loading is disabled. See below. |
| `init_boot.img` | not committed | Supplied externally and inspected read-only; Android 16 generic payload conflicts with Android 15 AVB properties. Matching installed/stock identity and LK order remain blocked; no replacement is approved. |

The supplied `/storage/emulated/0/HyperOS4_Rodin/images/vendor_boot.img` exactly
matches this committed image. This does **not** make its sibling init_boot an
untouched matching stock input: generic build.prop and ELF note identify
Android 16/API 36, and sibling vbmeta headers have verification disabled with
stale signatures. See `.planning/reviews/rodin-init-boot-REVIEW.md` from the
repository root. No supplied file was copied into this directory.

## Which PROFILE are these from? (HOS vs AOSP)

`prebuilt/vendor_ramdisk00` and `prebuilt/vendor_boot_stock.img` are the **HOS**
(HyperOS/OEM) platform. The AOSP release pair never reuses them: an AOSP ROM
ships its own platform ramdisk and bootconfig, imported into `prebuilt/aosp/`
with `tools/import-aosp-vendor-boot.sh <rom vendor_boot.img>`. That directory is
deliberately not committed — it only exists once a real ROM image has been
imported, and `make-vendor-boot.sh` skips the AOSP pair (loudly) when it is
missing instead of building it from the wrong bytes.

## Regenerating

```bash
bash tools/extract-prebuilts.sh /path/to/firmware/images
```

The script only slices bytes, so it runs on the phone itself. It also verifies
what it produces: lz4/cpio magic on the ramdisks, `d0 0d fe ed` on the DTB, and
that `vendor_boot.img` is exactly 67,108,864 bytes.

Verify a checked-out copy without a dump:

```bash
python3 tools/vendor_boot_tool.py info prebuilt/vendor_boot_stock.img
```

## Adding recovery-only modules (touch, haptics)

The matching stock PLATFORM contains **244 modules**. Some recovery-relevant
names can also exist in PLATFORM or extracted `vendor_dlkm`; inspect the actual
member lists rather than claiming that vendor_boot contains no modules.

**Do not enable the loader based on vermagic alone.** The modules here say:

```
vermagic=6.6.89-android15-8-g03fb7c87b0b5-4k
```

while `prebuilt/vendor_ramdisk00` (OS3.0.302.0) carries
`vermagic=6.6.118-android15-8-g461cf67b3067-4k`. Offline comparison found matching
`module_layout=4e276f37` for all seven inputs and 650 matching shared per-module
import CRCs out of 766 versioned imports, with no shared-subset disagreement.
This is **not** a live exported-CRC, dependency, signature or initialization test.
The unmodified SCP/touch path still has unresolved firmware/reserved-memory
prerequisites. No forced loading or external recovery patches are authorized.

```bash
# what is in the platform ramdisk (pure python, works on the phone)
python3 tools/vendor_ramdisk.py info prebuilt/vendor_ramdisk00

# Extract matching names only after verifying firmware inputs (changes files)
bash tools/collect-blobs.sh --modules

# From your own independently verified matching dump, never a community payload:
bash tools/collect-blobs.sh --from-dump <super-extract-dir>   # from your own ROM
```

`device.mk` packages every `prebuilt/modules/*.ko`; the packer permits at most
seven. Compressed size guards are protective, not measured hardware limits.

`device.mk` packages anything matching `prebuilt/modules/*.ko` plus the loader
script and a **disabled** diagnostic init service. The helper fails closed even
when invoked manually; it performs no `insmod`. Stock first-stage loading is
untouched. Successful extraction never certifies recovery module loading.

## Git and size

`vendor_boot_stock.img` is 64 MiB and `vendor_ramdisk00` is ~28 MiB, so the repo
carries ~95 MiB of binaries. Keep them in the repo if your host allows it
(GitHub warns above 50 MiB per file, hard limit 100 MiB) — that is what makes
the CI build reproducible without downloading firmware. If you prefer not to
commit them, add them to `.gitignore` and have the workflow fetch a dump and run
`extract-prebuilts.sh` before building.
