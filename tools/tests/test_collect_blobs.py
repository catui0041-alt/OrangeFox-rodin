"""Collection safety and TA-copy tests using a disposable synthetic dump."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[2] / "device/xiaomi/rodin/tools"


class BlobCollectionTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="rodin-collection-")
        self.addCleanup(self.work.cleanup)
        self.device = Path(self.work.name) / "rodin"
        (self.device / "tools").mkdir(parents=True)
        self.proprietary = self.device / "proprietary"
        self.proprietary.mkdir()
        (self.proprietary / "vendor-blobs.mk").write_text(
            "RODIN_BLOB_PATHS := vendor/bin/example\n"
            "RODIN_BLOB_REMAP := odm/lib64/example.so:recovery/root/system/lib64/example.so\n")
        self.collector = self.device / "tools/collect-blobs.sh"
        shutil.copyfile(TOOLS / "collect-blobs.sh", self.collector)
        self.cache = self.device / ".collect-cache"
        self.cache.mkdir()
        (self.cache / "user-reference").write_bytes(b"do not delete or import")

    def run_collector(self, *args):
        return subprocess.run(["bash", str(self.collector), *args],
                              capture_output=True, text=True, timeout=10)

    def test_community_import_is_rejected_without_touching_reference_cache(self):
        result = self.run_collector("--from-orangefox")
        self.assertEqual(result.returncode, 2)
        self.assertIn("community payload import is disabled", result.stderr)
        self.assertEqual((self.cache / "user-reference").read_bytes(), b"do not delete or import")
        self.assertEqual([p.name for p in self.proprietary.iterdir()], ["vendor-blobs.mk"])

    def test_reference_flag_cannot_bypass_import_rejection(self):
        result = self.run_collector("--check", "--ref", "main")
        self.assertEqual(result.returncode, 2)
        self.assertIn("design only", result.stderr)

    def test_dump_copies_regular_tas_but_not_symlinks(self):
        dump = Path(self.work.name) / "synthetic dump"
        ta = dump / "vendor/mitee/ta/example.ta"
        ta.parent.mkdir(parents=True)
        ta.write_bytes(b"synthetic TA")
        (ta.parent / "linked.ta").symlink_to(ta)
        result = self.run_collector("--from-dump", str(dump))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.proprietary / "vendor/mitee/ta/example.ta").read_bytes(), b"synthetic TA")
        self.assertFalse((self.proprietary / "vendor/mitee/ta/linked.ta").exists())
        self.assertIn("copied 1 MiTEE TA file(s)", result.stdout)
        self.assertIn("cannot authenticate a dump", result.stdout)

    def test_check_reports_ta_count_without_claiming_runtime_completeness(self):
        ta = self.proprietary / "vendor/mitee/ta/example.ta"
        ta.parent.mkdir(parents=True)
        ta.write_bytes(b"synthetic TA")
        result = self.run_collector("--check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("MiTEE TA files: 1", result.stdout)
        self.assertIn("not full runtime coverage", result.stdout)
        self.assertIn("recovery module loading remains blocked", result.stdout)


if __name__ == "__main__":
    unittest.main()
