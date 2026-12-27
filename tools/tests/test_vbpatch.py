"""Tests for the on-device vendor_boot repacker (rodin_vbpatch.c).

The C tool is compiled natively and compared against the Python reference
implementation (vendor_boot_tool.py / patch-vendor-boot-dtb.py) using the real
committed stock images.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEVICE = REPO / "device" / "xiaomi" / "rodin"
SOURCE = DEVICE / "tools" / "rodin-vbpatch" / "rodin_vbpatch.c"
PART = 67108864

sys.path.insert(0, str(DEVICE / "tools"))
import vendor_boot_tool as vbt  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "patch_vendor_boot_dtb", DEVICE / "tools" / "patch-vendor-boot-dtb.py"
)
pdtb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pdtb)


def _compiler() -> str:
    for name in ("cc", "gcc", "clang"):
        found = shutil.which(name)
        if found:
            return found
    raise unittest.SkipTest("no C compiler available")


class VbPatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="rodin-vbpatch-"))
        cls.tool = cls.tmp / "rodin_vbpatch"
        res = subprocess.run(
            [_compiler(), "-O2", "-Wall", "-Wextra", "-Werror", "-o",
             str(cls.tool), str(SOURCE)],
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            raise AssertionError(res.stderr)
        cls.stock = {}
        for name, profile in (("hos", "os4_global"), ("aosp16", "aosp16"),
                              ("aosp17", "aosp17"), ("halcyon", "halcyon")):
            dst = cls.tmp / f"{name}.img"
            subprocess.check_call([
                "zstd", "-d", "-q", "-f",
                str(DEVICE / f"prebuilt/profiles/{profile}/vendor_boot_stock.img.zst"),
                "-o", str(dst),
            ])
            cls.stock[name] = dst

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def make_universal(self, recovery: bytes, base: str = "aosp16") -> Path:
        vb = vbt.VendorBoot(str(self.stock[base]))
        rds = [dict(r) for r in vb.ramdisks]
        for r in rds:
            if r["type"] == 2:
                r["data"] = recovery
        img = vb.pack(
            rds, vb.dtb_blob, PART, tail=b"",
            bootconfig=vb.raw[vb.bootconfig_start:vb.bootconfig_start + vb.bootconfig_size],
        )
        path = self.tmp / f"universal-{len(recovery)}.img"
        path.write_bytes(img)
        return path

    def run_tool(self, cur: Path, uni: Path, *extra: str):
        out = self.tmp / "out.img"
        out.unlink(missing_ok=True)
        res = subprocess.run(
            [str(self.tool), str(cur), str(uni), str(out), *extra],
            capture_output=True, text=True,
        )
        return res, out

    def test_replaces_recovery_and_keeps_everything_else(self) -> None:
        recovery = b"\x02\x21\x4c\x18" + bytes(range(256)) * 4096
        uni = self.make_universal(recovery)
        for name in ("aosp16", "aosp17"):
            res, out = self.run_tool(self.stock[name], uni)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(out.stat().st_size, PART)
            cur = vbt.VendorBoot(str(self.stock[name]))
            new = vbt.VendorBoot(str(out))
            self.assertEqual([e["type"] for e in new.ramdisks], [1, 2])
            self.assertEqual(new.ramdisks[0]["data"], cur.ramdisks[0]["data"])
            self.assertEqual(new.ramdisks[1]["data"], recovery)
            self.assertEqual(new.raw[0x1C:0x81C], cur.raw[0x1C:0x81C])
            self.assertEqual(
                new.raw[new.bootconfig_start:new.bootconfig_start + new.bootconfig_size],
                cur.raw[cur.bootconfig_start:cur.bootconfig_start + cur.bootconfig_size],
            )
            expected_dtb, _ = pdtb.patch_raw_fdt_if_present(cur.dtb_blob)
            self.assertEqual(new.dtb_blob, expected_dtb)
        # aosp16 carries the usb-offload property (-16 B), aosp17 does not.
        a16 = vbt.VendorBoot(str(self.stock["aosp16"]))
        a17 = vbt.VendorBoot(str(self.stock["aosp17"]))
        res, out16 = self.run_tool(self.stock["aosp16"], uni)
        self.assertEqual(len(vbt.VendorBoot(str(out16)).dtb_blob), len(a16.dtb_blob) - 16)
        res, out17 = self.run_tool(self.stock["aosp17"], uni)
        self.assertEqual(len(vbt.VendorBoot(str(out17)).dtb_blob), len(a17.dtb_blob))

    def test_wrapped_mtk_dtb_matches_python_patch(self) -> None:
        uni = self.make_universal(b"\x02\x21\x4c\x18" + b"R" * 65536)
        res, out = self.run_tool(self.stock["hos"], uni)
        self.assertEqual(res.returncode, 0, res.stderr)
        cur = vbt.VendorBoot(str(self.stock["hos"]))
        new = vbt.VendorBoot(str(out))
        expected, _ = pdtb.patch_wrapped_dtb(cur.dtb_blob)
        self.assertEqual(new.dtb_blob, expected)
        self.assertEqual(len(cur.dtb_blob) - len(new.dtb_blob), 16)
        self.assertEqual(new.ramdisks[0]["data"], cur.ramdisks[0]["data"])
        self.assertEqual(new.ramdisks[1]["data"], b"\x02\x21\x4c\x18" + b"R" * 65536)

    def test_exit_3_when_stock_hyperos_platform_cannot_fit(self) -> None:
        big = b"\x02\x21\x4c\x18" + b"\x00" * 43_700_000
        uni = self.make_universal(big)
        res, out = self.run_tool(self.stock["hos"], uni)
        self.assertEqual(res.returncode, 3, res.stderr)
        self.assertFalse(out.exists())
        self.assertIn("does not fit", res.stderr)

    def test_exit_2_on_garbage_input(self) -> None:
        bad = self.tmp / "garbage.img"
        bad.write_bytes(os.urandom(100000))
        uni = self.make_universal(b"\x02\x21\x4c\x18" + b"x" * 4096)
        res, out = self.run_tool(bad, uni)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertFalse(out.exists())

    def test_appends_recovery_entry_when_absent(self) -> None:
        vb = vbt.VendorBoot(str(self.stock["aosp16"]))
        only_platform = vb.pack(
            [dict(vb.ramdisks[0])], vb.dtb_blob, PART, tail=b"",
            bootconfig=vb.raw[vb.bootconfig_start:vb.bootconfig_start + vb.bootconfig_size],
        )
        cur = self.tmp / "platform-only.img"
        cur.write_bytes(only_platform)
        recovery = b"\x02\x21\x4c\x18" + b"Z" * 8192
        uni = self.make_universal(recovery)
        res, out = self.run_tool(cur, uni)
        self.assertEqual(res.returncode, 0, res.stderr)
        new = vbt.VendorBoot(str(out))
        self.assertEqual([e["type"] for e in new.ramdisks], [1, 2])
        self.assertEqual(new.ramdisks[1]["name"], "recovery")
        self.assertEqual(new.ramdisks[1]["data"], recovery)

    def test_check_mode_writes_nothing_and_reports_margin(self) -> None:
        uni = self.make_universal(b"\x02\x21\x4c\x18" + b"C" * 8192)
        res, out = self.run_tool(self.stock["aosp16"], uni, "--check")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(out.exists())
        self.assertIn("ok (check)", res.stdout)
        self.assertIn("budget_margin=", res.stdout)
        self.assertIn("avb_footer_dropped=1", res.stdout)
        self.assertIn("bootconfig_bytes=", res.stdout)

    def test_idempotent_double_repack_simulates_upgrade(self) -> None:
        uni = self.make_universal(b"\x02\x21\x4c\x18" + b"U" * 16384)
        res1, out1 = self.run_tool(self.stock["halcyon"], uni)
        self.assertEqual(res1.returncode, 0, res1.stderr)
        self.assertIn("avb_footer_dropped=1", res1.stdout)
        first = self.tmp / "first.img"
        first.write_bytes(out1.read_bytes())
        res2, out2 = self.run_tool(first, uni)
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertIn("dtb_props_removed=0", res2.stdout)
        self.assertIn("avb_footer_dropped=0", res2.stdout)
        self.assertEqual(out2.read_bytes(), first.read_bytes())

    def test_invalid_cli_options_exit_2(self) -> None:
        uni = self.make_universal(b"\x02\x21\x4c\x18" + b"x" * 4096)
        for flags in (
            ("--budget", "-1"),
            ("--budget", "0"),
            ("--budget", "abc"),
            ("--size", "1234"),
            ("--unknown",),
        ):
            res, out = self.run_tool(self.stock["aosp16"], uni, *flags)
            self.assertEqual(res.returncode, 2, f"flags={flags} rc={res.returncode}")
            self.assertFalse(out.exists())

    def test_inspect_stock_images(self) -> None:
        res_hos = subprocess.run(
            [str(self.tool), "--inspect", str(self.stock["hos"])],
            capture_output=True, text=True,
        )
        self.assertEqual(res_hos.returncode, 0, res_hos.stderr)
        self.assertIn("entries=2", res_hos.stdout)
        self.assertIn("dtb_delta=64", res_hos.stdout)
        self.assertIn("avb_footer=1", res_hos.stdout)
        self.assertIn("codec=lz4_legacy", res_hos.stdout)

        res_a16 = subprocess.run(
            [str(self.tool), "--inspect", str(self.stock["aosp16"])],
            capture_output=True, text=True,
        )
        self.assertEqual(res_a16.returncode, 0, res_a16.stderr)
        self.assertIn("entries=2", res_a16.stdout)
        self.assertIn("dtb_delta=0", res_a16.stdout)
        self.assertIn("avb_footer=1", res_a16.stdout)
        self.assertIn("codec=lz4_legacy", res_a16.stdout)

    def test_extract_ramdisk_entries(self) -> None:
        vb = vbt.VendorBoot(str(self.stock["aosp16"]))
        for rtype, idx in (("1", 0), ("2", 1)):
            blob = self.tmp / f"extracted-{rtype}.bin"
            res = subprocess.run(
                [str(self.tool), "--extract", rtype, str(self.stock["aosp16"]), str(blob)],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn(f"type={rtype}", res.stdout)
            self.assertEqual(blob.read_bytes(), vb.ramdisks[idx]["data"])

    def test_recovery_and_platform_blob_repack(self) -> None:
        plat = b"\x28\xb5\x2f\xfd" + b"P" * 4096
        rec = b"\x28\xb5\x2f\xfd" + b"R" * 8192
        plat_path = self.tmp / "plat.zst"
        rec_path = self.tmp / "rec.zst"
        plat_path.write_bytes(plat)
        rec_path.write_bytes(rec)
        res, out = self.run_tool(
            self.stock["aosp16"], rec_path,
            "--recovery-blob", "--platform-blob", str(plat_path),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("platform_codec=zstd", res.stdout)
        self.assertIn("recovery_codec=zstd", res.stdout)
        new = vbt.VendorBoot(str(out))
        self.assertEqual(new.ramdisks[0]["data"], plat)
        self.assertEqual(new.ramdisks[1]["data"], rec)

    def test_broadened_xhci_node_path_strips_offload(self) -> None:
        import struct
        # Minimal synthetic FDT with /xhci0@11200000 containing mediatek,usb-offload
        strings = b"mediatek,usb-offload\x00"
        struct_blk = bytearray()
        struct_blk += struct.pack(">I", 1) + b"\x00\x00\x00\x00"          # begin ""
        struct_blk += struct.pack(">I", 1) + b"xhci0@11200000\x00\x00"    # begin "xhci0@11200000"
        struct_blk += struct.pack(">III", 3, 4, 0) + struct.pack(">I", 1) # prop offload=<1>
        struct_blk += struct.pack(">I", 2)                                # end xhci0
        struct_blk += struct.pack(">I", 2)                                # end ""
        struct_blk += struct.pack(">I", 9)                                # FDT_END
        off_struct = 40
        off_strings = off_struct + len(struct_blk)
        totalsize = off_strings + len(strings)
        fdt = struct.pack(
            ">10I", 0xD00DFEED, totalsize, off_struct, off_strings,
            0, 17, 16, 0, len(strings), len(struct_blk),
        ) + bytes(struct_blk) + strings

        vb = vbt.VendorBoot(str(self.stock["aosp17"]))
        cur_bytes = vb.pack(
            [dict(r) for r in vb.ramdisks], fdt, PART, tail=b"",
            bootconfig=vb.raw[vb.bootconfig_start:vb.bootconfig_start + vb.bootconfig_size],
        )
        cur_path = self.tmp / "synth-xhci.img"
        cur_path.write_bytes(cur_bytes)
        uni = self.make_universal(b"\x02\x21\x4c\x18" + b"X" * 4096)
        res, out = self.run_tool(cur_path, uni)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("dtb_props_removed=1", res.stdout)
        patched_dtb = vbt.VendorBoot(str(out)).dtb_blob
        self.assertEqual(len(patched_dtb), len(fdt) - 16)

    def test_repack_script_end_to_end_profiles(self) -> None:
        script = DEVICE / "tools" / "rodin-repack.sh"
        for name in ("aosp16", "hos"):
            out = self.tmp / f"repacked-{name}.img"
            out.unlink(missing_ok=True)
            res = subprocess.run(
                [
                    "sh", str(script),
                    "--input", str(self.stock[name]),
                    "--recovery", str(self.stock[name]),
                    "--vbpatch", str(self.tool),
                    "--out", str(out),
                    "--slot", "_a",
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)
            self.assertEqual(out.stat().st_size, PART)
            self.assertIn("Readiness:", res.stdout)
            self.assertIn("Audited:", res.stdout)
            if name == "hos":
                self.assertIn("Auto-sanitized HyperOS platform", res.stdout)
            self.assertNotIn("conflicting HyperOS recovery files remain", res.stdout)

    def test_lz4_legacy_platform_padded_before_zstd_recovery(self) -> None:
        cur = vbt.VendorBoot(str(self.stock["aosp16"]))
        zst_rec = self.tmp / "rec_zstd.bin"
        zst_rec.write_bytes(b"\x28\xb5\x2f\xfd" + b"Z" * 8192)
        res1, out1 = self.run_tool(self.stock["aosp16"], zst_rec, "--recovery-blob")
        self.assertEqual(res1.returncode, 0, res1.stderr)
        self.assertIn("lz4_eof_padded=1", res1.stdout)
        first_bytes = out1.read_bytes()
        new1 = vbt.VendorBoot(str(out1))
        self.assertEqual(new1.ramdisks[0]["data"], cur.ramdisks[0]["data"] + b"\x00\x00\x00\x00")
        plat_file = self.tmp / "padded_plat.lz4"
        # Verify the unpadded stream decodes cleanly on both lz4 1.9.x and 1.10.x;
        # the trailing 4 zero bytes are Linux 6.6's decompress_unlz4 EOF marker.
        plat_file.write_bytes(new1.ramdisks[0]["data"][:-4])
        if shutil.which("lz4"):
            t_res = subprocess.run(["lz4", "-t", str(plat_file)], capture_output=True, text=True)
            self.assertEqual(t_res.returncode, 0, t_res.stderr)

        first_img = self.tmp / "first_zstd.img"
        first_img.write_bytes(first_bytes)
        res2, out2 = self.run_tool(first_img, zst_rec, "--recovery-blob")
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertIn("lz4_eof_padded=0", res2.stdout)
        self.assertEqual(out2.read_bytes(), first_bytes)


if __name__ == "__main__":
    unittest.main()
