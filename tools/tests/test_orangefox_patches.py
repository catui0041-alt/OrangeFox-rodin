"""Regression tests for patch-orangefox-recovery.py source patches."""

import importlib.util
from pathlib import Path
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
PATCHER_PATH = REPO / "device/xiaomi/rodin/tools/patch-orangefox-recovery.py"

spec = importlib.util.spec_from_file_location(
    "patch_orangefox_recovery", PATCHER_PATH
)
patcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patcher)

UPSTREAM_FIRST_STAGE_LOOP = (
    "        int dir_major = 0, dir_minor = 0;\n"
    '        if (sscanf(entry->d_name, "%d.%d", &dir_major, &dir_minor) != 2 || dir_major != major ||\n'
    "            dir_minor != minor) {\n"
    "            continue;\n"
    "        }\n"
    "        module_dirs.emplace_back(entry->d_name);\n"
)


class FirstStageModuleFallbackPatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="rodin-patch-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "system/core/init/first_stage_init.cpp"
        self.source.parent.mkdir(parents=True)
        self.source.write_text(
            "// synthetic OrangeFox first_stage_init.cpp excerpt\n"
            "while ((entry = readdir(base_dir.get()))) {\n"
            + UPSTREAM_FIRST_STAGE_LOOP
            + "    }\n"
            "    std::sort(module_dirs.begin(), module_dirs.end());\n",
            encoding="utf-8",
        )

    def test_release_directories_are_never_major_minor_fallbacks(self) -> None:
        patcher.patch_first_stage_modules(self.root)
        first = self.source.read_text(encoding="utf-8")
        self.assertIn('sscanf(entry->d_name, "%d.%d%n"', first)
        self.assertIn("const char next = entry->d_name[version_end];", first)
        self.assertIn(
            "if (next == '.' || (next >= '0' && next <= '9')) {", first
        )
        self.assertIn('strstr(uts.release, "-android15-8-") != nullptr', first)
        self.assertIn("dir_patch >= 0 && dir_patch <= run_patch", first)
        self.assertIn("Accepting GKI KMI fallback dir", first)
        self.assertIn("Skipping release-specific kernel module dir", first)
        self.assertIn("rodin: a full release name such as 6.6.118-android15-8", first)
        self.assertIn("rodin: prefer the highest compatible patchlevel", first)
        self.assertIn("if (ap != bp) return ap > bp;", first)

        # The patch is idempotent when the workflow tree is patched twice.
        patcher.patch_first_stage_modules(self.root)
        self.assertEqual(self.source.read_text(encoding="utf-8"), first)

    def test_refuses_to_patch_unreviewed_first_stage_source(self) -> None:
        self.source.write_text(
            "// upstream changed the module directory scan\n"
            "load every directory that starts with major.minor\n",
            encoding="utf-8",
        )
        with self.assertRaises(patcher.PatchError):
            patcher.patch_first_stage_modules(self.root)


if __name__ == "__main__":
    unittest.main()
