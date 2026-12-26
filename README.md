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

## Supported ROMs & Kernels

The universal `vendor_boot` image bundles **1,171 kernel modules** across the following baselines, with automatic GKI KMI patch-level fallback for compatible Android 15 GKI 6.6 (`-android15-8-`) kernels:

| ROM / Source | Android | Kernel Release (`uname -r`) | Modules |
| :--- | :--- | :--- | :---: |
| **HyperOS 3 / 4** (Global & CN) | 15 / 16 | `6.6.89-android15-8-g8e4be6b47e40-ab14134548-4k` / `6.6.118-android15-8-gb0395fa07b32-4k` | 247 |
| **AOSP 16** (Lunaris 3.14) | 16 | `6.6.118-android15-8-gb0395fa07b32-4k` | 247 |
| **rexprjkt OSS 16.2** | 16 | `6.6.89-android15-8-g03fb7c87b0b5-4k` | 248 |
| **AOSP 17** (PixelOS 17.0) | 17 | `6.6.143-android15-8-ge6c23f621ca6-4k` | 226 |
| **rexprjkt OSS 17.0** | 17 | `6.6.143-android15-8-ge6c23f621ca6-4k` | 225 |
| **LineageOS 24.0** (unofficial) | 17 | `6.6.143-android15-8-ge73c6b29af13-4k` | 225 |
| **Halcyon** (`halcyon_rodin`) | 17 | `6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c` | 225 |

> The OSS 16.2 module directory is stored as `6.6.089-...` so unpatched `init_boot` picks it before `6.6.118` during normal Android boot on `6.6.89` kernels.

## Deliverables

Builds produce:

- `OrangeFox-rodin-Universal-AVB-ENABLED.img` — universal `vendor_boot` image with unsigned AVB hash footer.
- `OrangeFox-rodin-Universal-AVB-DISABLED.img` — universal `vendor_boot` image with AVB fstab flags stripped.
- `OrangeFox-rodin-Universal-KernelFlasher.zip` — on-device repack ZIP that backs up your stock `vendor_boot`, preserves your current ROM/kernel platform modules, DTB, bootconfig, and cmdline, and saves a custom image to `/sdcard/Download/OrangeFox-rodin-repacked_<slot>.img` for Fastboot flashing.

Checksums for both the latest release images and all prebuilt baselines are listed in [`SHA256S.txt`](SHA256S.txt).

## Flashing

Make sure your bootloader is unlocked and keep a backup of your stock `vendor_boot.img` before flashing.

### Method 1 — Fastboot (Direct)

```bash
fastboot flash vendor_boot OrangeFox-rodin-Universal-AVB-DISABLED.img
```

```bash
fastboot reboot recovery
```

### Method 2 — Custom Repack via [Kernel Flasher (Root)](https://github.com/fatalcoder524/KernelFlasher/releases) + Fastboot

> **Why Fastboot is still required:** On `rodin` (MT6899), the bootloader enables UFS hardware write protection on `vendor_boot` (`Sense Key 0x7 / ASC 0x27`) while Android is booted, so no root app can overwrite `vendor_boot` directly from inside booted Android.

1. Flash `OrangeFox-rodin-Universal-KernelFlasher.zip` in Kernel Flasher. It automatically backs up your stock `vendor_boot`, repacks OrangeFox with your exact ROM/kernel modules, DTB, and bootconfig, and saves the custom image to:

   ```text
   /sdcard/Download/OrangeFox-rodin-repacked_a.img
   ```

   *(or `OrangeFox-rodin-repacked_b.img` on Slot B)*

2. Flash the generated image via **Fastboot** (from PC, or from another Android phone using **Bugjaeger + OTG**):

   ```bash
   fastboot flash vendor_boot OrangeFox-rodin-repacked_a.img
   ```

   ```bash
   fastboot reboot recovery
   ```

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

- **OrangeFox Recovery Team** — recovery source (`R12.0` / `fox_16.0`).
- **Team Win Recovery Project (TWRP)** — base recovery framework.
- **osm0sis** — AnyKernel3 installer framework.
- **rexprjkt** — OSS 16.2 (`6.6.89`) and 17.0 (`6.6.143`) kernel modules for `rodin` ([android_device_xiaomi_rodin-kernel](https://github.com/rexprjkt/android_device_xiaomi_rodin-kernel)).
- **Lunaris AOSP, PixelOS, LineageOS & Halcyon** maintainers — ROM `vendor_boot` baselines for `rodin`.
- **Xiaomi / MediaTek** — stock firmware, DTBs, vendor libraries, and kernel modules.
- **nader295** — device tree maintainer.

## License

Licensed under the Apache License, Version 2.0. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
