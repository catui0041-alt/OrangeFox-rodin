"""Regression tests for the OrangeFox-shaped vendor_boot repack path.

The script is exercised end-to-end against the real stock platform fragment and
DTB, with a synthetic recovery root. The recovery fragment itself is packed by
a tiny cpio-based stand-in for mkbootfs; the test does not need an Android
build tree or a device.
"""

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
    (root / "system/bin/recovery").chmod(0o755)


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

    def test_no_avb_repack_preserves_stock_platform_and_dtb(self) -> None:
        result = self.run_script("--no-avb")
        self.assertEqual(result.returncode, 0, result.stderr)
        image = self.images / "vendor_boot-rodin-orangefox-AVB-DISABLED.img"
        self.assertTrue(image.is_file())

        stock = vbt.VendorBoot(str(DEVICE / "prebuilt/vendor_boot_stock.img"))
        out = vbt.VendorBoot(str(image))
        self.assertEqual([e["type"] for e in out.ramdisks], [1, 2])
        self.assertEqual(out.dtb_blob, stock.dtb_blob)
        self.assertEqual(out.bootconfig_size, stock.bootconfig_size)
        self.assertEqual(out.size, 67108864)
        # The platform fragment is the stock platform, recompressed as zstd; the
        # script verifies the same thing internally. Cross-check the payload is
        # not the stock LZ4 here.
        self.assertNotEqual(out.ramdisks[0]["data"], stock.ramdisks[0]["data"])
        self.assertEqual(out.ramdisks[0]["data"][:4], b"\x28\xb5\x2f\xfd")
        # The recovery fragment is LZ4 legacy, like the stock one.
        self.assertEqual(out.ramdisks[1]["data"][:4], b"\x02\x21\x4c\x18")

    def test_refuses_to_shadow_the_firmware_first_stage_fstab(self) -> None:
        write(self.root / "first_stage_ramdisk/fstab.mt6899", "system /system erofs ro\n")
        result = self.run_script("--no-avb")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("carries", result.stderr)
        self.assertIn("first_stage_ramdisk/fstab.mt6899", result.stderr)
        self.assertFalse((self.images / "vendor_boot-rodin-orangefox-AVB-DISABLED.img").exists())

    def test_refuses_a_recovery_root_without_essentials(self) -> None:
        (self.root / "system/bin/adbd").unlink()
        result = self.run_script("--no-avb")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing", result.stderr)
        self.assertIn("system/bin/adbd", result.stderr)
        self.assertFalse((self.images / "vendor_boot-rodin-orangefox-AVB-DISABLED.img").exists())


if __name__ == "__main__":
    unittest.main()
