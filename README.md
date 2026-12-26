# OrangeFox Recovery for POCO X7 Pro / Redmi Turbo 4 (`rodin`)

Unofficial OrangeFox R12.0 (`fox_16.0`) recovery device tree for Xiaomi POCO X7 Pro / Redmi Turbo 4 (MediaTek MT6899).

## Device Specifications

| Component | Specification |
| :--- | :--- |
| SoC | MediaTek Dimensity 8400-Ultra (`mt6899`) |
| Architecture | ARM64 (`arm64-v8a`) |
| Display | 1220 x 2712 |
| Recovery partition | Ramdisk inside `vendor_boot` (A/B, dynamic partitions, header v4) |
| Encryption | FBE v2 + metadata encryption (KeyMint 3.0 / MiTEE / NXP Weaver) |
| Touch drivers | Goodix + FocalTech |
| Haptics | `si_haptic.ko` |

## Deliverables

Builds produce:

- `OrangeFox-rodin-Universal-AVB-ENABLED.img` — universal `vendor_boot` image with unsigned AVB hash footer.
- `OrangeFox-rodin-Universal-AVB-DISABLED.img` — universal `vendor_boot` image with AVB fstab flags stripped.
- `OrangeFox-rodin-Universal-KernelFlasher.zip` — AnyKernel3-style repack ZIP that preserves your current ROM/kernel platform modules, DTB, bootconfig, and cmdline while injecting OrangeFox.

Checksums for both the latest release images and all prebuilt baselines are listed in [`SHA256S.txt`](SHA256S.txt).

## Flashing

Make sure your bootloader is unlocked and keep a backup of your stock `vendor_boot.img` before flashing.

```bash
fastboot flash vendor_boot OrangeFox-rodin-Universal-AVB-DISABLED.img
fastboot reboot recovery
```

If you use a kernel/ROM with different platform modules, flash `OrangeFox-rodin-Universal-KernelFlasher.zip` from a kernel flasher app instead of overwriting `vendor_boot` directly.

## Building

Builds run via GitHub Actions (`.github/workflows/orangefox-build.yml`, manual dispatch):

- `runner`: `ubuntu-24.04` (or an Avrea 16-vCPU runner if installed)
- `profiles`: `universal`
- `repack_only`: `false` for a full compile (also saves the `recovery/root` cache), `true` for fast script/module repacks (~5–6 min)

Or locally inside an initialized `fox_16.0` tree:

```bash
python3 device/xiaomi/rodin/tools/patch-orangefox-recovery.py .
source build/envsetup.sh
export ALLOW_MISSING_DEPENDENCIES=true
lunch twrp_rodin-bp2a-eng
mka vendorbootimage avbtool
bash device/xiaomi/rodin/tools/make-orangefox-vendor-boot.sh --both-avb --profile universal --out-dir out/target/product/rodin
```

## Layout

```text
.github/workflows/orangefox-build.yml   CI build workflow
device/xiaomi/rodin/                    OrangeFox device tree, prebuilts, init scripts, patcher
tools/                                  Verification script, swap helper, Windows safety helper, tests
SHA256S.txt                             Release and prebuilt SHA-256 checksums
```

## Credits

- **OrangeFox Recovery Team** for the recovery source.
- **Team Win Recovery Project (TWRP)** for the base recovery framework.
- **osm0sis** for AnyKernel3.
- **nader295** for maintaining this tree.

## License

Licensed under the Apache License, Version 2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
