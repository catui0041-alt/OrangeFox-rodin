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

    def test_ab_ota_super_unmap_and_stderr_capture_idempotent(self) -> None:
        hpp = self.root / "bootable/recovery/partitions.hpp"
        hpp.parent.mkdir(parents=True, exist_ok=True)
        hpp.write_text(
            "class TWPartitionManager {\npublic:\n\tbool Unmap_Super_Devices();\n};\n",
            encoding="utf-8",
        )
        pm = self.root / "bootable/recovery/partitionmanager.cpp"
        pm.write_text(
            "bool TWPartitionManager::Unmap_Super_Devices() {\n"
            "\tif (strcmp(partition.c_str(),\"userdata\") != 0){\n"
            "\t\treturn false;\n"
            "\t}\n"
            "\treturn true;\n"
            "}\n",
            encoding="utf-8",
        )
        ti = self.root / "bootable/recovery/twrpinstall/twinstall.cpp"
        ti.parent.mkdir(parents=True, exist_ok=True)
        ti.write_text(
            "#include <unistd.h>\n"
            "static int Run_Update_Binary(const char *path, int* wipe_cache, zip_type ztype) {\n"
            "\t\tret_val = abupdate_binary_command(path, 0, pipe_fd[1], &args);\n"
            "\tpid_t pid = fork();\n"
            "\tif (pid == 0) {\n"
            "\t\tclose(pipe_fd[0]);\n"
            "\t\texecve(chr_args[0], const_cast<char**>(chr_args), environ);\n"
            "\t\t_exit(-1);\n"
            "\t}\n"
            "\tint waitrc = TWFunc::Wait_For_Child(pid, &status, \"Updater\");\n"
            "\treturn INSTALL_SUCCESS;\n"
            "}\n"
            "int TWinstall_zip(const char* path, int* wipe_cache, bool check_for_digest) {\n"
            "\tauto package = Package::CreateMemoryPackage(path);\n"
            "\t\tif (FindEntry(Zip, ab_binary_name, &ab_binary_entry) == 0) {\n"
            "\t\t\t// We need this so backuptool can do its magic\n"
            "\t\t\tbool system_mount_state = PartitionManager.Is_Mounted_By_Path(PartitionManager.Get_Android_Root_Path());\n"
            "\t\t\tbool vendor_mount_state = PartitionManager.Is_Mounted_By_Path(\"/vendor\");\n"
            "\t\t\tPartitionManager.Mount_By_Path(PartitionManager.Get_Android_Root_Path(), false);\n"
            "\t\t\tPartitionManager.Mount_By_Path(\"/vendor\", false);\n"
            "\t\t\tret_val = Run_Update_Binary(path, wipe_cache, AB_OTA_ZIP_TYPE);\n"
            "\t\t\tif (!vendor_mount_state)\n"
            "\t\t\t\tPartitionManager.UnMount_By_Path(\"/vendor\", false);\n"
            "\t\t\tif (!system_mount_state)\n"
            "\t\t\t\tPartitionManager.UnMount_By_Path(PartitionManager.Get_Android_Root_Path(), false);\n"
            "\t\t}\n"
            "\treturn ret_val;\n"
            "}\n",
            encoding="utf-8",
        )
        pkg = self.root / "bootable/recovery/twrpinstall/package.cpp"
        pkg.write_text(
            "  if (auto err = OpenArchiveFd(fd_.get(), path_.c_str(), &zip_handle_); err != 0) {\n",
            encoding="utf-8",
        )
        patcher.patch_ab_ota_super_unmap(self.root)
        hpp_first = hpp.read_text(encoding="utf-8")
        pm_first = pm.read_text(encoding="utf-8")
        ti_first = ti.read_text(encoding="utf-8")
        pkg_first = pkg.read_text(encoding="utf-8")
        self.assertIn("bool Unmap_Super_Devices_For_Ota();", hpp_first)
        self.assertIn("bool TWPartitionManager::Unmap_Super_Devices_For_Ota()", pm_first)
        self.assertIn('strncmp(partition.c_str(),"preloader_raw",13) != 0', pm_first)
        self.assertIn('strncmp(partition.c_str(),"pl_",3) != 0', pm_first)
        self.assertIn("#include <fstream>", ti_first)
        self.assertIn("rodin: unmap super before A/B OTA", ti_first)
        self.assertIn("PartitionManager.Unmap_Super_Devices_For_Ota();", ti_first)
        self.assertIn("rodin: capture update_engine_sideload stderr", ti_first)
        self.assertIn("rodin: file-backed package for /sideload", ti_first)
        self.assertIn("Package::CreateFilePackage(", ti_first)
        self.assertIn("rodin: prepare Virtual A/B workspace", ti_first)
        self.assertIn("mkdir -p /metadata/ota/snapshots /metadata/gsi/ota", ti_first)
        self.assertIn("mkdir -p /data/gsi/ota", ti_first)
        self.assertNotIn('PartitionManager.Mount_By_Path("/vendor", false);', ti_first)
        self.assertIn("OpenArchiveFd(fd_.get(), path_.c_str(), &zip_handle_, false);", pkg_first)

        patcher.patch_ab_ota_super_unmap(self.root)
        self.assertEqual(hpp.read_text(encoding="utf-8"), hpp_first)
        self.assertEqual(pm.read_text(encoding="utf-8"), pm_first)
        self.assertEqual(ti.read_text(encoding="utf-8"), ti_first)
        self.assertEqual(pkg.read_text(encoding="utf-8"), pkg_first)

    def test_fs_mgr_vab_recovery_idempotent(self) -> None:
        im = self.root / "system/core/fs_mgr/libfiemap/image_manager.cpp"
        im.parent.mkdir(parents=True, exist_ok=True)
        im.write_text(
            "bool ImageManager::MapImageDevice() {\n"
            "#ifndef __ANDROID_RAMDISK__\n"
            "    if (!can_use_devicemapper) return false;\n"
            "#endif\n\n"
            "    if (!MapWithDmLinear(*partition_opener_.get(), name, timeout_ms, path)) {\n"
            "        return false;\n"
            "    }\n"
            "    return true;\n"
            "}\n"
            "bool ImageManager::RemoveDisabledImages() {\n"
            "    return true;\n"
            "}\n",
            encoding="utf-8",
        )
        snap = self.root / "system/core/fs_mgr/libsnapshot/snapshot.cpp"
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_text(
            "    if (device_->IsRecovery() || device_->IsFirstStageInit()) {\n"
            "        ok = images_->MapImageWithDeviceMapper(opener, cow_image_name, &cow_dev);\n"
            "    }\n",
            encoding="utf-8",
        )
        patcher.patch_fs_mgr_vab_recovery(self.root)
        im_first = im.read_text(encoding="utf-8")
        snap_first = snap.read_text(encoding="utf-8")
        self.assertIn("Deferring disabled image cleanup until normal boot", im_first)
        self.assertIn("rodin: loop-map recovery backing image", im_first)
        self.assertIn("MapWithLoopDevice(name, timeout_ms, path)", im_first)
        self.assertIn("rodin: let recovery MapImageDevice choose loop", snap_first)
        self.assertIn("if (device_->IsFirstStageInit()) {", snap_first)
        self.assertNotIn("device_->IsRecovery() || device_->IsFirstStageInit()", snap_first)

        patcher.patch_fs_mgr_vab_recovery(self.root)
        self.assertEqual(im.read_text(encoding="utf-8"), im_first)
        self.assertEqual(snap.read_text(encoding="utf-8"), snap_first)


if __name__ == "__main__":
    unittest.main()
