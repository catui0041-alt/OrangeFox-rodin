# OrangeFox Recovery Project (R12.0) for `rodin`

Official OrangeFox R12.0 (`fox_16.0`) builds, flashing guide, and the **Rodin Repacker** app for **Xiaomi POCO X7 Pro / Redmi Turbo 4 (`rodin`, MediaTek MT6899)**.

---

## Downloads

[**Releases → Latest**](https://github.com/nader295/OrangeFox-rodin/releases/latest)

| File | Use |
| :--- | :--- |
| `OrangeFox-rodin-Universal-AVB-DISABLED.img` | Direct flash (AVB disabled — most unlocked devices). |
| `OrangeFox-rodin-Universal-AVB-ENABLED.img` | Direct flash (only if AVB verification stays enabled). |
| `Rodin-Repacker.apk` | Companion app (8 languages, English default) to inject your ROM/kernel modules into the Universal base. |
| `RODIN-ORANGEFOX-SHA256SUMS.txt` | SHA-256 checksums. |

---

## Which Method?

| Situation | Use |
| :--- | :--- |
| Your ROM/kernel is in the supported list below | **Direct `.img` flash** |
| Different custom ROM or custom kernel (bootloop / no touch / decrypt issue) | **`Rodin-Repacker.apk`** |

---

## Method 1: Direct `.img` Flash

```bash
fastboot flash vendor_boot OrangeFox-rodin-Universal-AVB-DISABLED.img
fastboot reboot recovery
```

> No slot suffix needed — Fastboot automatically flashes the active slot. Keeping a copy of your ROM's stock `vendor_boot.img` is always recommended.

---

## Method 2: `Rodin-Repacker.apk` (Step-by-Step)

1. **Install & open** `Rodin-Repacker.apk` on your phone (English is default; 8 languages available).
2. **Choose your source `vendor_boot`:**
   - **Pick `vendor_boot.img`** (*No Root*) — select the original `vendor_boot.img` from your ROM ZIP.
   - **Dump from Device** (*Root*) — dumps your active `vendor_boot` and saves a rollback backup.
3. **Auto Download:** The app downloads the latest `OrangeFox-rodin-Universal-AVB-DISABLED.img` in the background with SHA-256 verification.
4. **Repack options:** Leave **both toggles OFF** *(recommended)* → tap **Build Custom Image**.
   - Turn **`Force LZ4 ramdisk`** ON only if a custom kernel fails to boot `zstd` (auto-enabled if `CONFIG_RD_ZSTD` is missing).
   - Turn **`Keep ROM's DTB & cmdline`** ON only if your custom kernel refuses the Universal DTB.
5. **Flash:** Tap **Copy** and flash `Download/RodinRepacker/OrangeFox-rodin-repacked.img` from Fastboot *(PC or Bugjaeger + OTG)*:
   ```bash
   fastboot flash vendor_boot OrangeFox-rodin-repacked.img
   fastboot reboot recovery
   ```

---

## Supported ROMs & Kernels (Universal — 1,617 Modules)

| ROM / Source | Kernel |
| :--- | :--- |
| **HyperOS 3 / 4** (Global & CN — OS3/OS4 Unified) | `6.6.118-android15-8-gb0395fa07b32-4k` (GKI 6.6) |
| **AOSP 16** (Lunaris 3.14) | `6.6.118-android15-8-gb0395fa07b32-4k` |
| **AOSP 17** (PixelOS 17.0) | Android 17 GKI 6.6 |
| **rexprjkt OSS 16.2** | `6.6.89-android15-8-g03fb7c87b0b5-4k` |
| **rexprjkt OSS 17.0** | `6.6.143-android15-8-ge6c23f621ca6-4k` |
| **LineageOS 24.0** (Unofficial) | `6.6.143-android15-8-ge73c6b29af13-4k` |
| **Halcyon** (Android 17) | `6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c` |
| **Infinity X** (Android 17) | `6.6.165-android15-8-g1a2f0b4d91f7-4k` |
| **RedPanda** (Linux **6.18**) | `6.18.68-RedPanda-g7c2409b19378-4k` |
| **Other custom ROMs / custom 6.6.x kernels** | Use **`Rodin-Repacker.apk`** |

---

## Highlights (`rodin-build-72-1`)

- **Faster Recovery Boot:** Optimized module loading and moved haptics initialization to the background for a noticeably quicker boot.
- **Smoother System Boot on HyperOS 3/4 (`6.6.118`):** Fixed module directory sorting so `6.6.118` ROMs always load their matching `6.6.118` modules on normal boot.
- **Reliable A/B ROM Flashing & ADB Sideload:** Improved Virtual A/B snapshot/COW handling, `preloader_raw_{a,b}` support, automatic workspace preparation, and improved `/sideload` stability.
- **Better Touch Compatibility on Custom 6.6 Kernels:** Improved GKI module detection for custom kernels and cleaner handoff when legacy `gt9966_rec` is present.
- **USB-OTG & Decryption:** Full USB-OTG support (`/dev/block/sdd1`) and reliable FBE decryption.

---

## Verify Checksums

```bash
sha256sum -c RODIN-ORANGEFOX-SHA256SUMS.txt
```

When reporting issues, share your **ROM/kernel (`uname -r`)**, **method used** (`.img` vs app), and **recovery logs** (`recovery.log`, `dmesg.log`, `logcat.txt`).

---

*Maintained for `rodin` by **nadermagdy**.*
