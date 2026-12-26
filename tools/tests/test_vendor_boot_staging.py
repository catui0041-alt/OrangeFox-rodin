"""Exercise packer control flow with tiny fake fragments, not Android images."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
PACKER = REPO / "device/xiaomi/rodin/tools/make-vendor-boot.sh"


class PackagingStagingTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="rodin-packer-")
        self.addCleanup(self.work.cleanup)
        self.top = Path(self.work.name)
        self.device = self.top / "device/xiaomi/rodin"
        self.tools = self.device / "tools"
        self.tools.mkdir(parents=True)
        # Sparse/tiny fixtures: no firmware copy, Android build or image proof.
        text = PACKER.read_text().replace("PARTITION_SIZE=67108864", "PARTITION_SIZE=4096")
        text = text.replace("AVB_FOOTER_RESERVE=69632", "AVB_FOOTER_RESERVE=0")
        text = text.replace("ALIGNMENT_RESERVE=$((16 * 1024))", "ALIGNMENT_RESERVE=0")
        self.packer = self.tools / PACKER.name
        self.packer.write_text(text)
        self.root = self.top / "out/target/product/rodin/recovery/root"
        essentials = text.split('RECOVERY_ESSENTIALS="', 1)[1].split('"', 1)[0].split()
        for name in essentials + ["system/bin/bash", "twres/languages/en.xml",
                                   "twres/languages/ar.xml", "twres/ui.xml"]:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("original " + name + "\n")
        (self.root / "lib/modules").mkdir(parents=True)
        (self.root / "first_stage_ramdisk/fstab.emmc").write_text(
            "/dev/block/test /system ext4 ro wait,avb=vbmeta,avb_keys=/key\n")
        (self.root / "twres/ui.xml").write_text('<font filename="RoboNoto-Medium.ttf"/>\n')
        (self.root / "guest-link").symlink_to("/system/bin/recovery")
        for name in ("vendor_boot_stock.img", "vendor_ramdisk00", "dtb/mt6899-rodin.dtb"):
            path = self.device / "prebuilt" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"stock fixture")
        self.images = self.top / "published images"
        self.images.mkdir()
        self.bin = self.top / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "OUT_DIR": str(self.top / "out"),
                    "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
                    "TMPDIR": str(self.top)}
        self.script(self.top / "out/host/linux-x86/bin/mkbootfs", '''
import sys
from pathlib import Path
fstab = Path(sys.argv[1]) / "first_stage_ramdisk/fstab.emmc"
sys.stdout.buffer.write(fstab.read_bytes() if fstab.exists() else b"platform fixture")
''')
        self.script(self.bin / "lz4", '''
import sys
from pathlib import Path
if "-d" in sys.argv:
    Path(sys.argv[-1]).write_bytes(Path(sys.argv[-2]).read_bytes())
else:
    sys.stdout.buffer.write(sys.stdin.buffer.read())
''')
        self.script(self.bin / "zstd", '''
import sys
from pathlib import Path
args = sys.argv[1:]
i = args.index("-o")
source = args[i - 1]
data = sys.stdin.buffer.read() if source.startswith("-") else Path(source).read_bytes()
Path(args[i + 1]).write_bytes(data)
''')
        for name in ("cpio", "patchelf", "readelf"):
            self.script(self.bin / name, "import sys\nsys.stdin.buffer.read()\n")
        self.script(self.tools / "vendor_boot_tool.py", '''
import sys
from pathlib import Path
args = sys.argv[1:]
if args[0] == "rebuild":
    data = Path(args[args.index("--recovery") + 1]).read_bytes()
    size = int(args[args.index("--size") + 1])
    Path(args[2]).write_bytes(data.ljust(size, b"\\0"))
elif args[0] == "extract-ramdisk":
    Path(args[args.index("--out") + 1]).write_bytes(b"stock recovery fixture")
''')
        self.script(self.tools / "isolate-recovery-runtime.py", "pass\n")
        self.script(self.tools / "validate-recovery-runtime.py", "raise SystemExit(1)\n")

    def script(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/usr/bin/env python3\n" + text)
        path.chmod(0o755)

    def snapshot(self):
        return {p.relative_to(self.root).as_posix():
                (p.lstat().st_mode, str(p.readlink()) if p.is_symlink() else
                 p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*")}

    def run_packer(self, *args):
        return subprocess.run(["bash", str(self.packer), "--no-avb", "--out-dir",
                               str(self.images), *args], env=self.env,
                              capture_output=True, text=True, timeout=30)

    def test_success_never_trims_or_strips_the_original_build_root(self):
        before = self.snapshot()
        result = self.run_packer("--profile", "hos")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.snapshot(), before)
        enabled = (self.images / "vendor_boot-rodin-HOS-AVB-ENABLED.img").read_bytes()
        disabled = (self.images / "vendor_boot-rodin-HOS-AVB-DISABLED.img").read_bytes()
        self.assertIn(b"avb=vbmeta", enabled)
        self.assertNotIn(b"avb=vbmeta", disabled)
        self.assertEqual((self.images / "vendor_boot-rodin.img").read_bytes(), enabled)
        sums = (self.images / "RODIN-SHA256SUMS.txt").read_text()
        self.assertIn("vendor_boot-rodin-HOS-AVB-ENABLED.img", sums)
        self.assertNotIn(str(self.top), sums)
        checked = subprocess.run(["sha256sum", "--check", "--strict", "RODIN-SHA256SUMS.txt"],
                                 cwd=self.images, capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)

    def test_guest_absolute_symlink_cannot_bypass_the_firmware_fstab_guard(self):
        (self.root / "first_stage_ramdisk/fstab.mt6899").symlink_to("/system/etc/fstab.mt6899")
        before = self.snapshot()
        result = self.run_packer("--profile", "hos")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ships what the HyperOS platform owns", result.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list(self.images.iterdir()), [])

    def test_failed_diagnostics_publish_nothing_and_preserve_existing_outputs(self):
        sentinel = self.images / "vendor_boot-rodin-HOS-AVB-ENABLED.img"
        sentinel.write_bytes(b"previous user output")
        before = self.snapshot()
        result = self.run_packer("--profile", "hos", "--diagnostics")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(sentinel.read_bytes(), b"previous user output")
        self.assertEqual([p.name for p in self.images.iterdir()], [sentinel.name])
        self.assertIn("isolated recovery runtime", result.stdout)

    def test_aosp_only_does_not_publish_a_stale_hos_alias(self):
        for name in ("vendor_boot_stock.img", "vendor_ramdisk00"):
            path = self.device / "prebuilt/aosp" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"AOSP fixture")
        (self.images / "vendor_boot-rodin-HOS-AVB-ENABLED.img").write_bytes(b"previous HOS")
        result = self.run_packer("--profile", "aosp")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.images / "vendor_boot-rodin.img").exists())
        self.assertNotIn("HOS", (self.images / "RODIN-SHA256SUMS.txt").read_text())


if __name__ == "__main__":
    unittest.main()
