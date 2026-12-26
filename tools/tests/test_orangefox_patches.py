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


class UsbMtpFallbackAndWeaverTimeoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="rodin-usb-weaver-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_usb_mtp_adb_fallback_patch_is_idempotent(self) -> None:
        init_rc = self.root / "bootable/recovery/etc/init.rc"
        init_rc.parent.mkdir(parents=True)
        init_rc.write_text(
            "on property:sys.usb.config=adb && property:sys.usb.ffs.ready=1 && property:sys.usb.configfs=1\n"
            "    write /config/usb_gadget/g1/idProduct 0x${ro.recovery.usb.adb.pid}\n"
            '    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration "adb"\n'
            "    symlink /config/usb_gadget/g1/functions/ffs.adb /config/usb_gadget/g1/configs/b.1/f1\n"
            "    write /config/usb_gadget/g1/UDC ${sys.usb.controller}\n"
            "    setprop sys.usb.state ${sys.usb.config}\n",
            encoding="utf-8",
        )
        patcher.patch_usb_mtp_adb_fallback(self.root)
        first = init_rc.read_text(encoding="utf-8")
        self.assertIn("on property:sys.usb.config=mtp,adb\n    start adbd\n", first)
        self.assertIn(
            "on property:sys.usb.config=mtp,adb && property:sys.usb.ffs.ready=1 && property:sys.usb.configfs=1\n",
            first,
        )
        self.assertIn("setprop sys.usb.state adb\n", first)
        patcher.patch_usb_mtp_adb_fallback(self.root)
        self.assertEqual(init_rc.read_text(encoding="utf-8"), first)

    def test_weaver_timeout_patch_replaces_infinite_wait_idempotently(self) -> None:
        weaver = self.root / "system/vold/Weaver1.cpp"
        weaver.parent.mkdir(parents=True)
        weaver.write_text(
            "#include <android/binder_manager.h>\n"
            "Weaver::Weaver() {\n"
            "    const std::string instance = \"weaver\";\n"
            "    AIBinder* binder = AServiceManager_waitForService(instance.c_str());\n"
            "}\n"
            "bool Weaver::GetConfig() {\n"
            "\tif (mAidlDevice != nullptr) return true;\n"
            "\tWeaverStatus status;\n"
            "\treturn true;\n"
            "}\n",
            encoding="utf-8",
        )
        patcher.patch_weaver_timeout(self.root)
        first = weaver.read_text(encoding="utf-8")
        self.assertIn("#include <unistd.h>", first)
        self.assertIn('access("/dev/p73", F_OK) == 0', first)
        self.assertIn("AServiceManager_checkService(instance.c_str())", first)
        self.assertIn("if (mDevice == nullptr)", first)
        self.assertNotIn("AServiceManager_waitForService(", first)
        patcher.patch_weaver_timeout(self.root)
        self.assertEqual(weaver.read_text(encoding="utf-8"), first)


if __name__ == "__main__":
    unittest.main()
