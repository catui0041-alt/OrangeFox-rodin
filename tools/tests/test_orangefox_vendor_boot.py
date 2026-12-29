"""Regression tests for the OrangeFox-shaped vendor_boot repack path.

The script is exercised end-to-end against the real stock platform fragment and
DTB, with a synthetic recovery root. The recovery fragment itself is packed by
a tiny cpio-based stand-in for mkbootfs; the test does not need an Android
build tree or a device.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEVICE = REPO / "device" / "xiaomi" / "rodin"
SCRIPT = DEVICE / "tools" / "make-orangefox-vendor-boot.sh"
TOOL = DEVICE / "tools" / "vendor_boot_tool.py"

sys.path.insert(0, str(DEVICE / "tools"))
import vendor_boot_profiles as vbp  # noqa: E402
import vendor_boot_tool as vbt  # noqa: E402


def write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def make_recovery_root(root: Path) -> None:
    write(root / "init.recovery.mt6899.rc", "on boot\n")
    (root / "system/etc").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        DEVICE / "recovery/root/system/etc/recovery.fstab",
        root / "system/etc/recovery.fstab",
    )
    shutil.copyfile(
        DEVICE / "recovery/root/system/etc/twrp.flags",
        root / "system/etc/twrp.flags",
    )
    shutil.copyfile(
        DEVICE / "recovery/root/system/etc/task_profiles.json",
        root / "system/etc/task_profiles.json",
    )
    (root / "system/etc/vintf/manifest").mkdir(parents=True, exist_ok=True)
    (root / "vendor/etc/vintf/manifest").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(
        DEVICE / "recovery/root/system/etc/vintf/manifest.xml",
        root / "system/etc/vintf/manifest.xml",
    )
    shutil.copyfile(
        DEVICE / "recovery/root/vendor/etc/vintf/manifest.xml",
        root / "vendor/etc/vintf/manifest.xml",
    )
    boot_manifest = "vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
    shutil.copyfile(
        DEVICE / "recovery/root" / boot_manifest,
        root / boot_manifest,
    )
    for frag in (DEVICE / "proprietary/vendor/etc/vintf/manifest").glob("*.xml"):
        shutil.copyfile(frag, root / "vendor/etc/vintf/manifest" / frag.name)
    # The build installs these two vendor device fragments separately; the
    # synthetic packer root provides them explicitly.
    write(
        root / "vendor/etc/vintf/manifest/android.hardware.health@2.1.xml",
        '<manifest version="1.0" type="device"><hal format="hidl">'
        '<name>android.hardware.health</name><transport>hwbinder</transport>'
        '<fqname>@2.1::IHealth/default</fqname></hal></manifest>\n',
    )
    write(
        root / "vendor/etc/vintf/manifest/se_omapi.xml",
        '<manifest version="1.0" type="device"><hal format="aidl">'
        '<name>android.se.omapi</name><fqname>ISecureElementService/default</fqname>'
        '</hal></manifest>\n',
    )
    write(
        root / "system/etc/vintf/manifest/android.system.keystore2-service.xml",
        '<manifest version="1.0" type="framework"><hal format="aidl">'
        '<name>android.system.keystore2</name><interface><name>IKeystoreService</name>'
        '<instance>default</instance></interface></hal></manifest>\n',
    )
    write(root / "twres/ui.xml", "<recovery>\n")
    for name in (
        "recovery",
        "keystore2",
        "se_omapi",
        "fastbootd",
        "adbd",
        "linker64",
    ):
        write(root / "system/bin" / name)
    (root / "system/bin/init").symlink_to("/system/bin/recovery")
    (root / "init").symlink_to("/system/bin/init")
    for name in ("libc.so", "libm.so", "libdl.so"):
        write(root / "system/lib64" / name)
    # The AOSP platform ramdisks do not carry the MediaTek BootControl HAL;
    # device.mk copies these two prebuilts into the built recovery root.
    boot_hal = DEVICE / "prebuilt/boot-hal/system/bin/hw/android.hardware.boot-service.mtk_recovery"
    (root / boot_hal.relative_to(DEVICE / "prebuilt/boot-hal")).parent.mkdir(
        parents=True, exist_ok=True
    )
    shutil.copyfile(
        boot_hal,
        root / boot_hal.relative_to(DEVICE / "prebuilt/boot-hal"),
    )
    mtk_bsg = DEVICE / "prebuilt/boot-hal/system/lib64/libmtk_bsg.so"
    shutil.copyfile(
        mtk_bsg,
        root / mtk_bsg.relative_to(DEVICE / "prebuilt/boot-hal"),
    )
    (root / "system/bin/recovery").chmod(0o755)


def stock_sha() -> str:
    import hashlib
    return hashlib.sha256(
        (DEVICE / "prebuilt/vendor_boot_stock.img").read_bytes()
    ).hexdigest()


class OrangeFoxPackerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="rodin-ofox-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.out = self.tmp / "out"
        self.bin = self.out / "host" / "linux-x86" / "bin"
        self.bin.mkdir(parents=True)
        # A real mkbootfs is not available outside an Android tree. This stand-in
        # only has to produce a deterministic cpio blob; the packer never parses
        # the recovery fragment.
        mkbootfs = self.bin / "mkbootfs"
        mkbootfs.write_text(
            "#!/bin/sh\n"
            "cd \"$1\" && find . -print | cpio -o -H newc --quiet\n"
        )
        mkbootfs.chmod(0o755)
        self.root = self.tmp / "recovery-root"
        make_recovery_root(self.root)
        self.images = self.tmp / "images"
        self.env = os.environ.copy()
        self.env["OUT_DIR"] = str(self.out)
        # The script only uses avbtool when signing; these tests run --no-avb.

    def run_script(self, *extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                "bash",
                str(SCRIPT),
                "--recovery-root",
                str(self.root),
                "--out-dir",
                str(self.images),
                "--skip-elf-verify",
                *extra,
            ],
            cwd=REPO,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def test_no_avb_repack_preserves_stock_platform_and_patches_dtb(self) -> None:
        result = self.run_script("--no-avb")
        self.assertEqual(result.returncode, 0, result.stderr)
        image = self.images / "OrangeFox-rodin-HyperOS-AVB-DISABLED.img"
        self.assertTrue(image.is_file())

        stock = vbt.VendorBoot(str(DEVICE / "prebuilt/vendor_boot_stock.img"))
        out = vbt.VendorBoot(str(image))
        self.assertEqual([e["type"] for e in out.ramdisks], [1, 2])
        self.assertEqual(out.bootconfig_size, stock.bootconfig_size)
        self.assertEqual(out.size, 67108864)
        # The DTB is a patched disposable copy: xHCI mediatek,usb-offload is
        # removed (16 bytes shorter), wrapper lengths follow, stock bytes and
        # trailing padding stay otherwise intact.
        spec = importlib.util.spec_from_file_location(
            "patch_vendor_boot_dtb", DEVICE / "tools/patch-vendor-boot-dtb.py"
        )
        patch_dtb = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(patch_dtb)
        expected, info = patch_dtb.patch_wrapped_dtb(stock.dtb_blob)
        self.assertEqual(out.dtb_blob, expected)
        self.assertNotEqual(out.dtb_blob, stock.dtb_blob)
        self.assertEqual(info["removed_property_bytes"], 16)
        self.assertEqual(len(stock.dtb_blob) - len(out.dtb_blob), 16)
        self.assertEqual(out.dtb_blob[-64:], stock.dtb_blob[-64:])
        inner_offset = int.from_bytes(out.dtb_blob[36:40], "big")
        inner_size = int.from_bytes(out.dtb_blob[32:36], "big")
        self.assertEqual(int.from_bytes(out.dtb_blob[4:8], "big"), inner_offset + inner_size)
        patch_dtb._validate_patched_inner(out.dtb_blob[inner_offset:inner_offset + inner_size])
        # The platform fragment is the unified HyperOS baseline, recompressed as
        # zstd; cross-check the payload is zstd here.
        self.assertNotEqual(out.ramdisks[0]["data"], stock.ramdisks[0]["data"])
        self.assertEqual(out.ramdisks[0]["data"][:4], b"\x28\xb5\x2f\xfd")
        # The recovery fragment is zstd-19 (or LZ4 legacy for older builds).
        self.assertIn(out.ramdisks[1]["data"][:4], (b"\x28\xb5\x2f\xfd", b"\x02\x21\x4c\x18"))
        # The profile verifier accepts only the matching baseline and the
        # actual fstab state (this run did not strip the platform fstab).
        verified = vbp.verify_image(
            "hos", str(image), "DISABLED", strip_avb=False
        )
        self.assertEqual(
            verified["stock_sha256"],
            "f751a3fd8907de860ecb0921f534b7f01fd99ec1e7c99a050a323e2e8c6f03bd",
        )
        with self.assertRaises(vbp.ProfileError):
            vbp.verify_image("hos", str(image), "DISABLED", strip_avb=True)
        with self.assertRaises(vbp.ProfileError):
            vbp.verify_image("aosp16", str(image), "DISABLED", strip_avb=False)

    def test_dtb_patch_cli_writes_disposable_copy_without_touching_stock(self) -> None:
        source = DEVICE / "prebuilt/dtb/mt6899-rodin.dtb.mtk-wrapped"
        before = source.read_bytes()
        with tempfile.TemporaryDirectory(prefix="rodin-dtb-test-") as tmp:
            output = Path(tmp) / "patched.dtb.mtk-wrapped"
            result = subprocess.run(
                [sys.executable, str(DEVICE / "tools/patch-vendor-boot-dtb.py"),
                 str(source), str(output)],
                text=True, capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("removed mediatek,usb-offload", result.stdout)
            patched = output.read_bytes()
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(len(before) - len(patched), 16)
        self.assertEqual(patched[:4], b"\xd7\xb7\xab\x1e")
        self.assertEqual(patched[-64:], before[-64:])

    def test_refuses_to_shadow_the_firmware_first_stage_fstab(self) -> None:
        write(self.root / "first_stage_ramdisk/fstab.mt6899", "system /system erofs ro\n")
        result = self.run_script("--no-avb")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("carries", result.stderr)
        self.assertIn("first_stage_ramdisk/fstab.mt6899", result.stderr)
        self.assertFalse((self.images / "OrangeFox-rodin-HyperOS-AVB-DISABLED.img").exists())

    def test_refuses_aosp_named_first_stage_fstab(self) -> None:
        write(self.root / "first_stage_ramdisk/system/etc/fstab.mt6899", "system /system erofs ro\n")
        result = self.run_script("--no-avb")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("carries", result.stderr)
        self.assertIn("first_stage_ramdisk/system/etc/fstab.mt6899", result.stderr)

    def test_profile_outputs_are_isolated_and_record_own_baseline(self) -> None:
        result = self.run_script(
            "--profile", "hos", "--no-avb", "--strip-avb-fstab"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        image = self.images / "OrangeFox-rodin-HyperOS-AVB-DISABLED.img"
        self.assertTrue(image.is_file())
        self.assertFalse((self.images / "OrangeFox-rodin-AOSP16-AVB-DISABLED.img").exists())
        out = vbt.VendorBoot(str(image))
        self.assertEqual(out.size, 67108864)
        self.assertEqual([e["type"] for e in out.ramdisks], [1, 2])
        tsv = (self.images / "RODIN-ORANGEFOX-OUTPUTS.tsv").read_text()
        row = dict(zip(tsv.splitlines()[0].split("\t"), tsv.splitlines()[1].split("\t")))
        self.assertEqual(row["profile"], "hos")
        self.assertEqual(row["stock_image_sha256"],
                         "f751a3fd8907de860ecb0921f534b7f01fd99ec1e7c99a050a323e2e8c6f03bd")
        self.assertEqual(row["module_count"], "247")
        self.assertEqual(row["stripped_avb_fstab"], "1")
        self.assertIn("OS4.0.2.0.XOJMI:user/release-keys", row["stock_avb_fingerprint"])

    def test_metadata_tsv_lists_profile_fingerprint_without_mixing(self) -> None:
        result = self.run_script("--no-avb")
        self.assertEqual(result.returncode, 0, result.stderr)
        tsv = (self.images / "RODIN-ORANGEFOX-OUTPUTS.tsv").read_text()
        lines = tsv.strip().splitlines()
        self.assertEqual(len(lines), 2)
        row = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
        self.assertEqual(row["profile"], "hos")
        self.assertEqual(
            row["stock_avb_fingerprint"],
            "alps/hal_mgvi_64_64only_armv82/mgvi_64_64only_armv82:15/"
            "AP3A.240905.015.A2/OS4.0.2.0.XOJMI:user/release-keys",
        )
        self.assertEqual(row["module_count"], "247")
        self.assertEqual(row["stripped_avb_fstab"], "0")
        md = (self.images / "RODIN-ORANGEFOX-BUILD.md").read_text()
        self.assertIn("Recovery product identity (not AVB identity)", md)
        self.assertIn("hos", md)
        sums = (self.images / "RODIN-ORANGEFOX-SHA256SUMS.txt").read_text()
        self.assertIn("OrangeFox-rodin-HyperOS-AVB-DISABLED.img", sums)

    def test_aosp16_profile_keeps_raw_fdt_and_bootconfig(self) -> None:
        result = self.run_script("--profile", "aosp16", "--no-avb", "--strip-avb-fstab")
        self.assertEqual(result.returncode, 0, result.stderr)
        image = self.images / "OrangeFox-rodin-AOSP16-AVB-DISABLED.img"
        self.assertTrue(image.is_file())
        verified = vbp.verify_image("aosp16", str(image), "DISABLED", strip_avb=True)
        self.assertEqual(verified["module_count"], 247)
        with tempfile.TemporaryDirectory(prefix="rodin-aosp16-") as tmp:
            prepared = vbp.prepare_profile("aosp16", tmp)
            stock = vbt.VendorBoot(prepared["stock_path"])
            out = vbt.VendorBoot(str(image))
            self.assertEqual(out.ramdisks[0]["data"][:4], b"\x02\x21\x4c\x18")
            self.assertEqual(out.dtb_blob[:4], b"\xd0\x0d\xfe\xed")
            self.assertEqual(len(stock.dtb_blob) - len(out.dtb_blob), 16)
            self.assertEqual(out.bootconfig_size, 149)
            self.assertIn(b"androidboot.hypervisor.version=GenieZone",
                          out.raw[out.bootconfig_start:out.bootconfig_start + out.bootconfig_size])
        with tempfile.TemporaryDirectory(prefix="rodin-aosp17-") as tmp:
            prepared17 = vbp.prepare_profile("aosp17", tmp)
            self.assertEqual(prepared17["module_count"], 226)
            self.assertEqual(prepared17["module_vermagic"], "")
            self.assertEqual(sorted(prepared17["observed_vermagics"].values()), [1, 225])
            self.assertEqual(prepared17["bootconfig_bytes"], 28)
            stock17 = vbt.VendorBoot(prepared17["stock_path"])
            patched17_dtb = Path(prepared17["dtb_patched_path"]).read_bytes()
            self.assertEqual(patched17_dtb, stock17.dtb_blob)
            self.assertEqual(len(patched17_dtb), 447811)

    def test_halcyon_profile_uses_exact_kana_release_and_raw_fdt(self) -> None:
        result = self.run_script(
            "--profile", "halcyon", "--no-avb", "--strip-avb-fstab"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        image = self.images / "OrangeFox-rodin-Halcyon-AVB-DISABLED.img"
        self.assertTrue(image.is_file())
        self.assertFalse((self.images / "OrangeFox-rodin-AOSP17-AVB-DISABLED.img").exists())
        verified = vbp.verify_image("halcyon", str(image), "DISABLED", strip_avb=True)
        self.assertEqual(verified["module_count"], 225)
        self.assertEqual(
            verified["stock_sha256"],
            "2474dd13d56cfa5c2803852108a130fae999d4f9990ce7253eb31b226bc37c83",
        )
        self.assertEqual(
            verified["platform_cpio_sha256"],
            "d3a7641a2ec517018b4e2daf4cdc629009e989a861b474dc219c02cf28d959fc",
        )
        self.assertIn("halcyon_rodin", verified["avb_fingerprint"])

        out = vbt.VendorBoot(str(image))
        self.assertEqual(out.size, 67108864)
        self.assertEqual([e["type"] for e in out.ramdisks], [1, 2])
        self.assertEqual(out.ramdisks[0]["data"][:4], b"\x02\x21\x4c\x18")
        self.assertEqual(out.dtb_blob[:4], b"\xd0\x0d\xfe\xed")
        self.assertEqual(len(out.dtb_blob), 447811)
        self.assertEqual(out.bootconfig_size, 28)
        self.assertEqual(
            out.raw[out.bootconfig_start:out.bootconfig_start + out.bootconfig_size],
            b"androidboot.serialconsole=0\n",
        )
        with tempfile.TemporaryDirectory(prefix="rodin-halcyon-") as tmp:
            prepared = vbp.prepare_profile("halcyon", tmp)
            self.assertEqual(prepared["module_count"], 225)
            self.assertEqual(
                prepared["module_vermagic"],
                "6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c",
            )
            self.assertEqual(
                prepared["observed_vermagics"],
                {"6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c": 225},
            )
            self.assertEqual(prepared["bootconfig_bytes"], 28)
            stock = vbt.VendorBoot(prepared["stock_path"])
            self.assertEqual(out.dtb_blob, stock.dtb_blob)

        plat_cpio = subprocess.check_output(
            ["lz4", "-d", "-c", "-"], input=out.ramdisks[0]["data"]
        )
        import vendor_ramdisk as vr
        files = {
            n.removeprefix("./"): plat_cpio[o:o + s]
            for n, m, o, s in vr.cpio_entries(plat_cpio)
            if (m & 0o170000) == 0o100000
        }
        kos = [
            k for k in files
            if k.startswith("lib/modules/") and k.endswith(".ko")
        ]
        self.assertEqual(len(kos), 225)
        # Halcyon's stock platform keeps its flat /lib/modules/*.ko layout.
        self.assertTrue(all("/" not in k[len("lib/modules/"):] for k in kos))
        self.assertNotIn("lib/modules/scp.ko", files)
        self.assertIn("first_stage_ramdisk/system/etc/fstab.mt6899", files)
        self.assertNotIn(
            b"avb", files["first_stage_ramdisk/system/etc/fstab.mt6899"]
        )

        tsv = (self.images / "RODIN-ORANGEFOX-OUTPUTS.tsv").read_text()
        lines = tsv.strip().splitlines()
        self.assertEqual(len(lines), 2)
        row = dict(zip(lines[0].split("\t"), lines[1].split("\t")))
        self.assertEqual(row["profile"], "halcyon")
        self.assertEqual(
            row["stock_image_sha256"],
            "2474dd13d56cfa5c2803852108a130fae999d4f9990ce7253eb31b226bc37c83",
        )
        self.assertEqual(
            row["platform_cpio_sha256"],
            "d3a7641a2ec517018b4e2daf4cdc629009e989a861b474dc219c02cf28d959fc",
        )
        self.assertEqual(row["module_count"], "225")
        self.assertEqual(
            row["module_vermagic"],
            "6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c",
        )
        self.assertEqual(row["bootconfig_bytes"], "28")
        self.assertEqual(row["stripped_avb_fstab"], "1")
        self.assertIn("halcyon_rodin", row["stock_avb_fingerprint"])

    def test_halcyon_profile_pins_and_kernel_provenance_are_enforced(self) -> None:
        raw_manifest = json.loads(
            (DEVICE / "prebuilt/vendor_boot_profiles.json").read_text()
        )
        halcyon = raw_manifest["profiles"]["halcyon"]
        self.assertEqual(
            halcyon["boot_image_sha256"],
            "31b138ee67b35991d7f28564d09f8d05c6211cb104255de7f42a0833fd897221",
        )
        self.assertEqual(halcyon["boot_image_size"], 67108864)
        self.assertEqual(
            halcyon["boot_kernel_vermagic"],
            "6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c",
        )
        with tempfile.TemporaryDirectory(prefix="rodin-halcyon-pins-") as tmp:
            tmp_path = Path(tmp)
            for label, field, value, message in (
                ("bad-boot-sha", "boot_image_sha256", "not-a-sha",
                 "invalid boot_image_sha256"),
                ("bad-boot-size", "boot_image_size", 0,
                 "invalid boot_image_size"),
                ("bad-boot-vermagic", "boot_kernel_vermagic",
                 "6.6.143-android15-8-test", "must match module_vermagic"),
            ):
                bad = json.loads(json.dumps(raw_manifest))
                bad["profiles"]["halcyon"][field] = value
                manifest_path = tmp_path / f"{label}.json"
                manifest_path.write_text(json.dumps(bad))
                with self.assertRaisesRegex(vbp.ProfileError, message):
                    vbp.load_manifest(manifest_path)

            bad = json.loads(json.dumps(raw_manifest))
            bad["profiles"]["halcyon"]["stock_image_sha256"] = "0" * 64
            with self.assertRaisesRegex(vbp.ProfileError, "stock image SHA-256"):
                vbp.prepare_profile(
                    "halcyon", tmp_path / "stock", DEVICE, bad
                )
            bad = json.loads(json.dumps(raw_manifest))
            bad["profiles"]["halcyon"]["platform_cpio_sha256"] = "0" * 64
            with self.assertRaisesRegex(vbp.ProfileError, "platform CPIO SHA-256"):
                vbp.prepare_profile(
                    "halcyon", tmp_path / "platform", DEVICE, bad
                )

    def test_universal_profile_combines_all_sources_and_dual_fstabs(self) -> None:
        result = self.run_script("--profile", "universal", "--no-avb", "--strip-avb-fstab")
        self.assertEqual(result.returncode, 0, result.stderr)
        image = self.images / "OrangeFox-rodin-Universal-AVB-DISABLED.img"
        self.assertTrue(image.is_file())
        verified = vbp.verify_image("universal", str(image), "DISABLED", strip_avb=True)
        self.assertEqual(verified["module_count"], 1617)
        out = vbt.VendorBoot(str(image))
        self.assertEqual(out.size, 67108864)
        self.assertEqual(out.ramdisks[0]["data"][:4], b"\x28\xb5\x2f\xfd")
        self.assertEqual(out.dtb_blob[:4], b"\xd7\xb7\xab\x1e")
        with tempfile.TemporaryDirectory(prefix="rodin-univ-") as tmp:
            prepared = vbp.prepare_profile("universal", tmp)
            stock = vbt.VendorBoot(prepared["stock_path"])
            self.assertEqual(len(stock.dtb_blob) - len(out.dtb_blob), 16)
        plat_cpio = subprocess.check_output(
            ["zstd", "-d", "-c"], input=out.ramdisks[0]["data"]
        )
        import vendor_ramdisk as vr
        files = {
            n.removeprefix("./"): plat_cpio[o:o + s]
            for n, m, o, s in vr.cpio_entries(plat_cpio)
            if (m & 0o170000) == 0o100000
        }
        fstab_hos = files["first_stage_ramdisk/fstab.mt6899"]
        fstab_aosp = files["first_stage_ramdisk/system/etc/fstab.mt6899"]
        self.assertEqual(fstab_hos, fstab_aosp)
        self.assertIn(b"mi_ext", fstab_hos)
        self.assertIn(b"nofail", fstab_hos)
        self.assertNotIn(b"avb", fstab_hos)
        self.assertEqual(
            {k for k in files if not k.startswith("lib/modules/")},
            {
                "first_stage_ramdisk/fstab.mt6899",
                "first_stage_ramdisk/system/etc/fstab.mt6899",
            },
        )
        hos_dir = "lib/modules/6.6.118-android15-8-gb0395fa07b32-4k/"
        oss16_dir = "lib/modules/6.6.89-android15-8-g03fb7c87b0b5-4k/"
        a17_dir = "lib/modules/6.6.143-android15-8-ge6c23f621ca6-4k/"
        lineage_dir = "lib/modules/6.6.143-android15-8-ge73c6b29af13-4k/"
        halcyon_dir = "lib/modules/6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c/"
        # Ensure unpatched init_boot ASCII std::sort picks 6.6.118 before 6.6.89
        # so HyperOS 3/4 / AOSP 16 kernels do not load wrong 6.6.89 modules on normal boot.
        self.assertEqual(min(hos_dir, oss16_dir, a17_dir, lineage_dir, halcyon_dir), hos_dir)
        self.assertEqual(
            sum(1 for k in files if k.startswith(hos_dir) and k.endswith(".ko")), 247
        )
        self.assertEqual(
            sum(1 for k in files if k.startswith(oss16_dir) and k.endswith(".ko")), 248
        )
        self.assertEqual(
            sum(1 for k in files if k.startswith(a17_dir) and k.endswith(".ko")), 226
        )
        self.assertEqual(
            sum(1 for k in files if k.startswith(lineage_dir) and k.endswith(".ko")), 225
        )
        self.assertEqual(
            sum(1 for k in files if k.startswith(halcyon_dir) and k.endswith(".ko")), 225
        )
        for release_dir in (hos_dir, oss16_dir, a17_dir, lineage_dir, halcyon_dir):
            self.assertNotIn(b"/lib/modules/", files[release_dir + "modules.dep"])

        def modules_of(profile: str) -> dict[str, bytes]:
            raw = subprocess.check_output(
                ["zstd", "-d", "-q", "-c",
                 str(DEVICE / f"prebuilt/profiles/{profile}/platform.cpio.zst")]
            )
            return {
                n.removeprefix("./"): raw[o:o + s]
                for n, m, o, s in vr.cpio_entries(raw)
                if (m & 0o170000) == 0o100000
            }

        hos_modules = modules_of("os4_global")
        aosp16_modules = modules_of("aosp16")
        aosp17_modules = modules_of("aosp17")
        oss16_modules = modules_of("oss16")
        oss17_modules = modules_of("oss17")
        lineage24_modules = modules_of("lineage24")
        for panel_name in (
            "panel-o10-36-02-0b-dsc-vdo.ko",
            "panel-o10-42-02-0a-dsc-vdo.ko",
        ):
            src_name = f"lib/modules/{panel_name}"
            output_module = files[hos_dir + panel_name]
            self.assertEqual(output_module, aosp16_modules[src_name])
            self.assertNotEqual(output_module, hos_modules[src_name])

        # OSS 16.2 owns its own release directory and load lists; the
        # recovery-sensitive SCP/touch copies are guarded by ELF symbol.
        self.assertEqual(
            files[oss16_dir + "modules.load"],
            oss16_modules["lib/modules/modules.load"],
        )
        self.assertEqual(
            files[oss16_dir + "modules.load.recovery"],
            oss16_modules["lib/modules/modules.load.recovery"],
        )
        import prepare_recovery_modules as prm
        for name, symbols in prm.MODULE_TARGETS.items():
            source_blob = oss16_modules[f"lib/modules/{name}"]
            expected, _notes = prm.guard_module_bytes(source_blob, name, symbols)
            out_blob = files[oss16_dir + name]
            self.assertEqual(out_blob, expected)
            self.assertNotEqual(out_blob, source_blob)
            offsets = prm.find_elf64_symbol_file_offsets(out_blob, set(symbols))
            for symbol in symbols:
                offset = offsets[symbol]
                self.assertEqual(
                    out_blob[offset:offset + len(prm.ARM64_RET_ZERO)],
                    prm.ARM64_RET_ZERO,
                )

        # OSS 17.0 replaces the 225 common AOSP 17 modules in the shared
        # 6.6.143 directory; AOSP 17's xm_power.ko is retained and the AOSP 17
        # lists (supersets of OSS 17's lists) drive first-stage loading.
        common17 = [
            n for n in oss17_modules
            if n.startswith("lib/modules/") and n.endswith(".ko")
        ]
        self.assertEqual(len(common17), 225)
        for source_path in common17:
            basename = source_path.rsplit("/", 1)[1]
            self.assertEqual(
                files[a17_dir + basename], oss17_modules[source_path]
            )
        self.assertEqual(
            files[a17_dir + "xm_power.ko"],
            aosp17_modules["lib/modules/xm_power.ko"],
        )
        self.assertEqual(
            files[a17_dir + "modules.load"],
            aosp17_modules["lib/modules/modules.load"],
        )
        self.assertEqual(
            files[a17_dir + "modules.load.recovery"],
            aosp17_modules["lib/modules/modules.load.recovery"],
        )
        shared_load_lines = files[a17_dir + "modules.load"].decode().splitlines()
        for load_list in ("modules.load", "modules.load.recovery"):
            source_lines = (
                oss17_modules[f"lib/modules/{load_list}"].decode().splitlines()
            )
            output_lines = files[a17_dir + load_list].decode().splitlines()
            for name in source_lines:
                if name.strip():
                    self.assertIn(name, output_lines)

        # LineageOS 24 uses its own exact 6.6.143 release directory with its
        # module bytes and stock metadata preserved verbatim (only modules.dep
        # prefixes become relative). It has no scp.ko and none of its touch
        # modules carry the OSS16 guarded SCP symbols, so no guard is applied.
        import build_universal_platform_cpio as bupc
        self.assertEqual(files[lineage_dir + "modules.load"],
                         lineage24_modules["lib/modules/modules.load"])
        self.assertEqual(files[lineage_dir + "modules.load.recovery"],
                         lineage24_modules["lib/modules/modules.load.recovery"])
        self.assertEqual(files[lineage_dir + "modules.alias"],
                         lineage24_modules["lib/modules/modules.alias"])
        self.assertEqual(files[lineage_dir + "modules.softdep"],
                         lineage24_modules["lib/modules/modules.softdep"])
        self.assertEqual(
            files[lineage_dir + "modules.dep"],
            bupc.rewrite_modules_dep_relative(
                lineage24_modules["lib/modules/modules.dep"]
            ),
        )
        lineage_kos = [
            n for n in lineage24_modules
            if n.startswith("lib/modules/") and n.endswith(".ko")
        ]
        self.assertEqual(len(lineage_kos), 225)
        self.assertNotIn("lib/modules/scp.ko", lineage24_modules)
        for source_path in lineage_kos:
            basename = source_path.rsplit("/", 1)[1]
            self.assertEqual(files[lineage_dir + basename],
                             lineage24_modules[source_path])
        for name, symbols in prm.MODULE_TARGETS.items():
            if name not in lineage24_modules:
                continue
            offsets = prm.find_elf64_symbol_file_offsets(
                lineage24_modules[f"lib/modules/{name}"], set(symbols)
            )
            self.assertEqual(offsets, {}, name)

    def test_module_source_archive_pins_are_enforced(self) -> None:
        manifest = vbp.load_manifest()
        for source_id in ("oss16", "oss17", "lineage24"):
            base = dict(manifest["module_sources"][source_id])
            with tempfile.TemporaryDirectory(prefix=f"rodin-{source_id}-source-") as tmp:
                bad_sha = dict(base, platform_cpio_sha256="0" * 64)
                with self.assertRaisesRegex(vbp.ProfileError, "CPIO SHA-256"):
                    vbp._materialize_module_source(
                        DEVICE, bad_sha, Path(tmp), source_id
                    )
                bad_count = dict(base, module_count=base["module_count"] - 1)
                with self.assertRaisesRegex(
                    vbp.ProfileError, f"expected {base['module_count'] - 1}"
                ):
                    vbp._materialize_module_source(
                        DEVICE, bad_count, Path(tmp), source_id
                    )
                bad_vermagic = dict(base, module_vermagic="6.6.77-android15-8-test")
                with self.assertRaisesRegex(vbp.ProfileError, "vermagics"):
                    vbp._materialize_module_source(
                        DEVICE, bad_vermagic, Path(tmp), source_id
                    )

    def _assert_stock_metadata_matches_synthesized(
        self, profile: str, label: str, expected_modules: int
    ) -> None:
        import collections
        import build_universal_platform_cpio as bupc

        raw = subprocess.check_output(
            ["zstd", "-d", "-q", "-c",
             str(DEVICE / f"prebuilt/profiles/{profile}/platform.cpio.zst")]
        )
        files = bupc._index_cpio(raw)
        modules = bupc._extract_modules(files, label, expected_modules)
        synth = bupc.synthesize_module_metadata(modules)
        stock_dep = bupc.rewrite_modules_dep_relative(
            files["lib/modules/modules.dep"]
        ).decode()
        gen_dep = synth["modules.dep"].decode()

        def parse_dep(text: str) -> dict[str, set[str]]:
            result: dict[str, set[str]] = {}
            for line in text.splitlines():
                if ":" not in line:
                    continue
                target, rest = line.split(":", 1)
                result[target.strip()] = set(rest.split())
            return result

        stock_parsed = parse_dep(stock_dep)
        gen_parsed = parse_dep(gen_dep)
        self.assertEqual(set(gen_parsed), set(stock_parsed))
        for target in stock_parsed:
            self.assertEqual(gen_parsed[target], stock_parsed[target], target)
        self.assertNotIn("/lib/modules/", gen_dep)

        def lines_without_header(payload: bytes) -> list[str]:
            return [
                line for line in payload.decode().splitlines()
                if line.strip() and not line.startswith("#")
            ]

        self.assertEqual(
            collections.Counter(lines_without_header(
                files["lib/modules/modules.alias"]
            )),
            collections.Counter(lines_without_header(synth["modules.alias"])),
        )
        self.assertEqual(
            collections.Counter(lines_without_header(
                files["lib/modules/modules.softdep"]
            )),
            collections.Counter(lines_without_header(synth["modules.softdep"])),
        )

    def test_metadata_synthesis_matches_stock_aosp17_semantics(self) -> None:
        self._assert_stock_metadata_matches_synthesized("aosp17", "aosp17", 226)

    def test_metadata_synthesis_matches_stock_lineage24_semantics(self) -> None:
        self._assert_stock_metadata_matches_synthesized("lineage24", "lineage24", 225)

    def test_refuses_a_recovery_root_without_essentials(self) -> None:
        (self.root / "system/bin/adbd").unlink()
        result = self.run_script("--no-avb")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing", result.stderr)
        self.assertIn("system/bin/adbd", result.stderr)
        self.assertFalse((self.images / "OrangeFox-rodin-HyperOS-AVB-DISABLED.img").exists())

    def test_import_aosp_rejects_hyperos_stock_image(self) -> None:
        aosp_dir = DEVICE / "prebuilt/aosp"
        existed = aosp_dir.exists()
        result = subprocess.run(
            ["bash", str(DEVICE / "tools/import-aosp-vendor-boot.sh"),
             str(DEVICE / "prebuilt/vendor_boot_stock.img")],
            cwd=REPO, text=True, capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("os3_global HyperOS stock image", result.stderr)
        self.assertEqual(aosp_dir.exists(), existed)


    def test_workflow_validate_step_handles_empty_vermagic_tsv_column(self) -> None:
        wf = (REPO / ".github/workflows/orangefox-build.yml").read_text(encoding="utf-8")
        self.assertNotIn("IFS=$'\\t' read", wf)
        self.assertIn("IFS=$'\\x1f' read -r profile variant", wf)
        self.assertIn("csv.DictReader", wf)

        tsv = (
            "profile\tvariant\timage_basename\timage_sha256\tstock_source\t"
            "stock_image_sha256\tstock_avb_fingerprint\tplatform_source\t"
            "platform_cpio_sha256\tmodule_count\tmodule_vermagic\t"
            "bootconfig_bytes\tstripped_avb_fstab\n"
            "aosp17\tENABLED\tOrangeFox-rodin-AOSP17-AVB-ENABLED.img\taaa\t"
            "stk\tbbb\tfp\tplt\tccc\t226\t\t28\t0\n"
            "aosp17\tDISABLED\tOrangeFox-rodin-AOSP17-AVB-DISABLED.img\tddd\t"
            "stk\tbbb\tfp\tplt\tccc\t226\t\t28\t1\n"
        )
        tsv_path = self.tmp / "outputs.tsv"
        tsv_path.write_text(tsv, encoding="utf-8")
        script = (
            'tsv="$1"\n'
            'while IFS=$\'\\x1f\' read -r profile variant basename sha stock_source '
            'stock_sha fingerprint platform_source platform_cpio_sha modules vermagic '
            'bootconfig_bytes stripped_avb_fstab; do\n'
            '  echo "$profile|$variant|$modules|$vermagic|$bootconfig_bytes|$stripped_avb_fstab"\n'
            'done < <(python3 -c \'\n'
            'import csv, sys\n'
            'cols = ("profile","variant","image_basename","image_sha256","stock_source","stock_image_sha256","stock_avb_fingerprint","platform_source","platform_cpio_sha256","module_count","module_vermagic","bootconfig_bytes","stripped_avb_fstab")\n'
            'with open(sys.argv[1], newline="", encoding="utf-8") as fh:\n'
            '    for row in csv.DictReader(fh, delimiter="\\t"):\n'
            '        sys.stdout.write("\\x1f".join(row[c] for c in cols) + "\\n")\n'
            '\' "$tsv")\n'
        )
        res = subprocess.run(
            ["bash", "-c", script, "_", str(tsv_path)],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(
            res.stdout.splitlines(),
            [
                "aosp17|ENABLED|226||28|0",
                "aosp17|DISABLED|226||28|1",
            ],
        )


if __name__ == "__main__":
    unittest.main()
