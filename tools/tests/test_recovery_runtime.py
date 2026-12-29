"""Regression tests for stock-init/PBRP library separation; no Android build."""

import hashlib
import importlib.util
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2] / "device/xiaomi/rodin/tools"
sys.path.insert(0, str(TOOLS))


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, TOOLS / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


isolate = load("isolate", "isolate-recovery-runtime.py")
validate = load("validate", "validate-recovery-runtime.py")


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name) / "root"
        self.libs = self.root / "system/lib64"
        self.libs.mkdir(parents=True)
        for name in isolate.REQUIRED_LIBRARIES:
            (self.libs / name).write_bytes(b"PBRP-" + name.encode())
        binaries = self.root / "system/bin"
        binaries.mkdir()
        for name in ("recovery", "adbd", "fastbootd", "init"):
            (binaries / name).write_bytes(name.encode())
        (self.root / "init.recovery.hardware.rc").write_text("# Existing recovery hook\n")

    def test_private_libraries_match_originals_without_recursive_copy(self):
        private = isolate.prepare(self.root)
        for name in isolate.REQUIRED_LIBRARIES:
            self.assertEqual((private / name).read_bytes(), (self.libs / name).read_bytes())
        self.assertFalse((private / "pbrp").exists())
        self.assertEqual((self.root / "system/bin/init").read_bytes(), b"init")

    def test_services_do_not_depend_on_stripped_linker_environment(self):
        isolate.prepare(self.root)
        runtime = (self.root / "init.recovery.pbrp-runtime.rc").read_text()
        self.assertEqual(runtime.count("    override\n"), 3)
        self.assertNotIn("LD_LIBRARY_PATH", runtime)
        self.assertNotIn("LD_CONFIG_FILE", runtime)
        self.assertNotIn("service init ", runtime)
        self.assertNotIn("service ueventd ", runtime)
        hardware = (self.root / "init.recovery.hardware.rc").read_text()
        self.assertIn("# Existing recovery hook", hardware)
        self.assertEqual(hardware.count(isolate.IMPORT), 1)

    def test_missing_trimmed_dependency_fails_before_staging(self):
        (self.libs / "libprotobuf-cpp-lite.so").unlink()
        with self.assertRaisesRegex(ValueError, "libprotobuf-cpp-lite"):
            isolate.prepare(self.root)
        self.assertFalse((self.libs / "pbrp").exists())

    def test_second_staging_is_rejected(self):
        isolate.prepare(self.root)
        with self.assertRaisesRegex(ValueError, "already exists"):
            isolate.prepare(self.root)

    def test_absolute_library_symlink_targets_private_runtime(self):
        (self.libs / "alias.so").symlink_to("/system/lib64/libfs_mgr.so")
        private = isolate.prepare(self.root)
        self.assertEqual((private / "alias.so").readlink().as_posix(),
                         "/system/lib64/pbrp/libfs_mgr.so")
        self.assertEqual((self.libs / "alias.so").readlink().as_posix(),
                         "/system/lib64/libfs_mgr.so")

    def test_patching_requires_cleanup_before_any_library_is_changed(self):
        isolate.prepare(self.root)
        with patch.object(isolate, "patch_elf_runtime") as patch_elf:
            with self.assertRaisesRegex(ValueError, "stock runtime first"):
                isolate.patch_retained_runtime(self.root)
            patch_elf.assert_not_called()

    def test_helpers_are_patched_too_not_just_service_entrypoints(self):
        isolate.prepare(self.root)
        (self.root / "system/bin/init").unlink()
        (self.root / "system/bin/sh").write_bytes(b"helper")
        with patch.object(isolate, "patch_elf_runtime", return_value=True) as patch_elf:
            isolate.patch_retained_runtime(self.root)
        patched = {call.args[0].relative_to(self.root).as_posix() for call in patch_elf.call_args_list}
        self.assertIn("system/bin/sh", patched)
        self.assertIn("system/bin/recovery", patched)
        self.assertIn("system/lib64/pbrp/libfs_mgr.so", patched)
        self.assertNotIn("system/bin/init", patched)

    def test_regular_arm64_elf_gets_embedded_runpath(self):
        header = bytearray(20)
        header[:6] = b"\x7fELF\x02\x01"
        header[18:20] = (183).to_bytes(2, "little")
        path = self.root / "system/bin/recovery"
        path.write_bytes(header)
        with patch.object(isolate.subprocess, "run") as run, \
             patch.object(isolate.subprocess, "check_output", return_value="0x0 (NULL) 0x0\n"):
            self.assertTrue(isolate.patch_elf_runtime(path))
        run.assert_called_once_with(["patchelf", "--set-rpath", isolate.RUNPATH, str(path)], check=True)

    def test_firmware_built_blobs_search_the_firmware_runtime_first(self):
        for relative in ("vendor/bin/hw/android.hardware.security.keymint@3.0-service.mitee",
                         "vendor/lib64/libmemunreachable.so",
                         "system/lib64/ese_weaver.nxp.so",
                         "system/lib64/pbrp/libjc_keymint_transport.nxp.so"):
            runpath = isolate.runpath_for(relative).split(":")
            self.assertLess(runpath.index("/system/lib64"), runpath.index("/system/lib64/pbrp"), relative)

    def test_touch_service_and_its_libraries_use_the_private_touch_directory(self):
        for relative in (isolate.TOUCH_SERVICE, "system/lib64/rodin-touch/libmisight.so"):
            runpath = isolate.runpath_for(relative).split(":")
            self.assertEqual(runpath[0], "/system/lib64/rodin-touch", relative)
            self.assertLess(runpath.index("/system/lib64"), runpath.index("/system/lib64/pbrp"), relative)

    def test_recovery_and_pbrp_libraries_keep_the_private_runtime_first(self):
        for relative in ("system/bin/recovery", "system/bin/adbd", "system/lib64/pbrp/libfs_mgr.so",
                         "system/lib64/libfs_mgr.so"):
            self.assertEqual(isolate.runpath_for(relative), isolate.RUNPATH, relative)

    def test_patching_applies_the_group_runpath_to_each_file(self):
        isolate.prepare(self.root)
        (self.root / "system/bin/init").unlink()
        (self.root / "vendor/bin").mkdir(parents=True)
        (self.root / "vendor/bin/tee-supplicant").write_bytes(b"blob")
        (self.root / isolate.TOUCH_SERVICE).write_bytes(b"touch")
        with patch.object(isolate, "patch_elf_runtime", return_value=True) as patch_elf:
            isolate.patch_retained_runtime(self.root)
        used = {call.args[0].relative_to(self.root).as_posix(): call.args[1]
                for call in patch_elf.call_args_list}
        self.assertEqual(used["system/bin/recovery"], isolate.RUNPATH)
        self.assertEqual(used["vendor/bin/tee-supplicant"], isolate.VENDOR_RUNPATH)
        self.assertEqual(used[isolate.TOUCH_SERVICE], isolate.TOUCH_RUNPATH)

    def test_unsupported_elf_architecture_fails_closed(self):
        path = self.root / "system/bin/recovery"
        path.write_bytes(b"\x7fELF\x01\x01" + b"\x00" * 14)
        with self.assertRaisesRegex(ValueError, "unsupported recovery ELF"):
            isolate.patch_elf_runtime(path)

    def test_static_helper_is_not_sent_to_patchelf(self):
        header = bytearray(20)
        header[:6] = b"\x7fELF\x02\x01"
        header[18:20] = (183).to_bytes(2, "little")
        path = self.root / "system/bin/busybox"
        path.write_bytes(header)
        with patch.object(isolate.subprocess, "run") as run, \
             patch.object(isolate.subprocess, "check_output", return_value="There is no dynamic section in this file.\n"):
            self.assertFalse(isolate.patch_elf_runtime(path))
        run.assert_not_called()

    def test_static_arm32_parted_needs_no_private_library_patch(self):
        header = bytearray(20)
        header[:6] = b"\x7fELF\x01\x01"
        header[18:20] = (40).to_bytes(2, "little")
        path = self.root / "system/bin/parted"
        path.write_bytes(header)
        with patch.object(isolate.subprocess, "run") as run, \
             patch.object(isolate.subprocess, "check_output", return_value="There is no dynamic section in this file.\n"):
            self.assertFalse(isolate.patch_elf_runtime(path))
        run.assert_not_called()

    def test_module_service_is_imported_without_starting_unverified_modules(self):
        (self.root / "init.recovery.rodin-modules.rc").write_text("service rodin_recovery_modules /system/bin/load-touch-modules.sh\n    class late_start\n")
        (self.root / "system/bin/load-touch-modules.sh").write_text("#!/system/bin/sh\n")
        isolate.prepare(self.root)
        runtime = (self.root / "init.recovery.pbrp-runtime.rc").read_text()
        self.assertIn("import /init.recovery.rodin-modules.rc", runtime)
        self.assertNotIn("start rodin_recovery_modules", runtime)
        self.assertNotIn("exec_start rodin_recovery_modules", runtime)

    def test_missing_module_loader_is_not_silently_accepted(self):
        (self.root / "init.recovery.rodin-modules.rc").write_text("# module service\n")
        with self.assertRaisesRegex(ValueError, "no load-touch-modules"):
            isolate.prepare(self.root)


class SafetyTests(unittest.TestCase):
    def test_blob_rules_install_libtrusty_and_keep_touch_libraries_on_a_search_path(self):
        blobs = (TOOLS.parent / "proprietary/vendor-blobs.mk").read_text()
        copied = blobs.split("RODIN_BLOB_PATHS :=", 1)[1].split("\n\n", 1)[0]
        self.assertIn("vendor/lib64/libtrusty.so", copied)
        # touch/lib64 is outside every RUNPATH; nothing may be installed there.
        self.assertNotIn("touch/lib64/", copied)
        remap = blobs.split("RODIN_BLOB_REMAP :=", 1)[1].split("\n\n", 1)[0]
        for line in remap.replace("\\\n", " ").split():
            source, _, dest = line.partition(":")
            if source.startswith("touch/lib64/"):
                self.assertTrue(dest.startswith("recovery/root/system/lib64/rodin-touch/"), line)

    def test_packer_does_not_trim_the_secure_element_ubsan_dependency(self):
        packer = (TOOLS / "make-vendor-boot.sh").read_text()
        trim = packer.split('RECOVERY_TRIM_PATHS="', 1)[1].split('"', 1)[0].split()
        self.assertNotIn("vendor/lib64/libclang_rt.ubsan_standalone-aarch64-android.so", trim)

    def test_device_tree_does_not_request_metadata_delete_all_keys(self):
        product = (TOOLS.parent / "device.mk").read_text()
        self.assertNotIn("ro.crypto.metadata_init_delete_all_keys.enabled=true", product)
        self.assertIn("ro.crypto.metadata_init_delete_all_keys.enabled=false", product)

    def test_module_service_cannot_be_started_by_its_class(self):
        service = (TOOLS.parent / "recovery/root/init.recovery.rodin-modules.rc").read_text()
        self.assertIn("    disabled\n", service)

    def test_smart_module_loader_orders_touch_se_and_delayed_haptics(self):
        loader = TOOLS.parent / "recovery/root/system/bin/load-touch-modules.sh"
        with tempfile.TemporaryDirectory() as work:
            work_path = Path(work)
            mod_dir = work_path / "mods"
            mod_dir.mkdir()
            kver = "6.6.142-custom"
            for mod in (
                "xiaomi_touch_rodin",
                "scp",
                "goodix_core_rodin",
                "focaltech_touch_rodin",
                "nxp_i2c",
                "p73",
                "si_haptic",
            ):
                (mod_dir / f"{mod}.ko").write_bytes(
                    b"fake-ko\0vermagic=" + kver.encode() + b" SMP preempt mod_unload\n"
                )
            proc_mods = work_path / "proc_modules"
            proc_mods.write_text("scp 1234 0 - Live 0x0\n")
            import shutil
            sh_bin = shutil.which("sh") or "/bin/sh"
            recorded = work_path / "insmod.calls"
            fake_insmod = work_path / "fake_insmod.sh"
            fake_insmod.write_text(
                f"#!{sh_bin}\necho \"$1\" >> \"{recorded}\"\n"
            )
            fake_insmod.chmod(0o755)
            props = work_path / "props.calls"
            fake_setprop = work_path / "fake_setprop.sh"
            fake_setprop.write_text(
                f"#!{sh_bin}\necho \"$1=$2\" >> \"{props}\"\n"
            )
            fake_setprop.chmod(0o755)
            log = work_path / "diag.log"
            haptic_node = work_path / "activate"
            haptic_node.write_text("0\n")
            env = {
                **os.environ,
                "RODIN_MODULE_LOG": str(log),
                "RODIN_PROC_MODULES": str(proc_mods),
                "RODIN_MODULE_DIRS": str(mod_dir),
                "RODIN_INSMOD": str(fake_insmod),
                "RODIN_SETPROP": str(fake_setprop),
                "RODIN_KVER": kver,
                "RODIN_HAPTIC_ACTIVATE": str(haptic_node),
                "RODIN_HAPTIC_WAIT_ATTEMPTS": "2",
                "RODIN_HAPTIC_WAIT_STEP": "0.01",
            }
            res_load = subprocess.run(["sh", str(loader), "load"], capture_output=True, text=True, env=env)
            self.assertEqual(res_load.returncode, 0, res_load.stderr)
            calls = [Path(line).name for line in recorded.read_text().splitlines()]
            # scp was already in /proc/modules and must be skipped; si_haptic is deferred to haptics mode.
            self.assertEqual(
                calls,
                [
                    "xiaomi_touch_rodin.ko",
                    "goodix_core_rodin.ko",
                    "focaltech_touch_rodin.ko",
                    "nxp_i2c.ko",
                    "p73.ko",
                ],
            )
            self.assertIn("vendor.rodin.modules.ready=1", props.read_text())

            res_haptics = subprocess.run(["sh", str(loader), "haptics"], capture_output=True, text=True, env=env)
            self.assertEqual(res_haptics.returncode, 0, res_haptics.stderr)
            all_calls = [Path(line).name for line in recorded.read_text().splitlines()]
            self.assertEqual(all_calls[-1], "si_haptic.ko")
            self.assertIn("vendor.rodin.haptics.ready=1", props.read_text())

            # Without the SIH6887 activate node the loader must not claim ready.
            haptic_node.unlink()
            res_haptics_missing = subprocess.run(["sh", str(loader), "haptics"], capture_output=True, text=True, env=env)
            self.assertEqual(res_haptics_missing.returncode, 0, res_haptics_missing.stderr)
            self.assertIn("vendor.rodin.haptics.ready=0", props.read_text())
            self.assertIn("missing", log.read_text())

    def test_module_loader_skips_mismatched_vermagic_even_in_earlier_dirs(self):
        loader = TOOLS.parent / "recovery/root/system/bin/load-touch-modules.sh"
        old_kver = "6.6.118-android15-8-gb0395fa07b32-4k"
        running_kver = "6.6.165-Quantum-g7896c29bfea4-4k"
        with tempfile.TemporaryDirectory() as work:
            work_path = Path(work)
            stale_dir = work_path / "stale-platform"
            vendor_dir = work_path / "vendor_dlkm"
            stale_dir.mkdir()
            vendor_dir.mkdir()
            stale_payload = (
                b"stale-ko\0vermagic=" + old_kver.encode() + b" SMP preempt mod_unload\n"
            )
            running_payload = (
                b"running-ko\0vermagic=" + running_kver.encode() + b" SMP preempt mod_unload\n"
            )
            for mod in (
                "scp",
                "xiaomi_touch_rodin",
                "goodix_core_rodin",
                "focaltech_touch_rodin",
                "nxp_i2c",
                "p73",
            ):
                (stale_dir / f"{mod}.ko").write_bytes(stale_payload)
            # The later directory has matching copies for two of the targets.
            (vendor_dir / "scp.ko").write_bytes(running_payload)
            (vendor_dir / "nxp_i2c.ko").write_bytes(running_payload)
            proc_mods = work_path / "proc_modules"
            proc_mods.write_text("")
            import shutil
            sh_bin = shutil.which("sh") or "/bin/sh"
            recorded = work_path / "insmod.calls"
            fake_insmod = work_path / "fake_insmod.sh"
            fake_insmod.write_text(f"#!{sh_bin}\necho \"$1\" >> \"{recorded}\"\n")
            fake_insmod.chmod(0o755)
            props = work_path / "props.calls"
            fake_setprop = work_path / "fake_setprop.sh"
            fake_setprop.write_text(f"#!{sh_bin}\necho \"$1=$2\" >> \"{props}\"\n")
            fake_setprop.chmod(0o755)
            log = work_path / "diag.log"
            env = {
                **os.environ,
                "RODIN_MODULE_LOG": str(log),
                "RODIN_PROC_MODULES": str(proc_mods),
                "RODIN_MODULE_DIRS": f"{stale_dir} {vendor_dir}",
                "RODIN_INSMOD": str(fake_insmod),
                "RODIN_SETPROP": str(fake_setprop),
                "RODIN_KVER": running_kver,
            }
            res = subprocess.run(
                ["sh", str(loader), "load"], capture_output=True, text=True, env=env
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            calls = [Path(line) for line in recorded.read_text().splitlines()]
            self.assertEqual(
                calls, [vendor_dir / "scp.ko", vendor_dir / "nxp_i2c.ko"]
            )
            log_text = log.read_text()
            self.assertIn(
                f"skip scp: vermagic '{old_kver}' != kernel '{running_kver}'", log_text
            )
            self.assertIn("skip goodix_core_rodin: vermagic", log_text)
            self.assertIn(f"ok   scp <- {vendor_dir / 'scp.ko'}", log_text)
            self.assertIn(f"ok   nxp_i2c <- {vendor_dir / 'nxp_i2c.ko'}", log_text)
            self.assertIn("miss xiaomi_touch_rodin", log_text)
            self.assertIn("vendor.rodin.modules.ready=1", props.read_text())

    def test_module_loader_accepts_older_gki_kmi_and_prefers_exact_match(self):
        loader = TOOLS.parent / "recovery/root/system/bin/load-touch-modules.sh"
        older_gki = "6.6.89-android15-8-g8e4be6b47e40-ab14134548-4k"
        newer_gki = "6.6.143-android15-8-ge6c23f621ca6-4k"
        running_yuki = "6.6.144-android15-8-g705f673c134b-Yuki-4k"
        import shutil
        sh_bin = shutil.which("sh") or "/bin/sh"
        with tempfile.TemporaryDirectory() as work:
            work_path = Path(work)
            dir_old = work_path / "old-gki"
            dir_exact = work_path / "exact-gki"
            dir_old.mkdir()
            dir_exact.mkdir()
            old_payload = b"old-ko\0vermagic=" + older_gki.encode() + b" SMP preempt mod_unload\n"
            new_payload = b"new-ko\0vermagic=" + newer_gki.encode() + b" SMP preempt mod_unload\n"
            exact_payload = b"exact-ko\0vermagic=" + running_yuki.encode() + b" SMP preempt mod_unload\n"
            # dir_old has older GKI for scp, exact-like absent; dir_exact has exact for nxp_i2c.
            (dir_old / "scp.ko").write_bytes(old_payload)
            (dir_old / "nxp_i2c.ko").write_bytes(old_payload)
            (dir_exact / "nxp_i2c.ko").write_bytes(exact_payload)
            (dir_old / "goodix_core_rodin.ko").write_bytes(new_payload)
            proc_mods = work_path / "proc_modules"
            proc_mods.write_text("")
            recorded = work_path / "insmod.calls"
            fake_insmod = work_path / "fake_insmod.sh"
            fake_insmod.write_text(f"#!{sh_bin}\necho \"$1\" >> \"{recorded}\"\n")
            fake_insmod.chmod(0o755)
            fake_setprop = work_path / "fake_setprop.sh"
            fake_setprop.write_text(f"#!{sh_bin}\ntrue\n")
            fake_setprop.chmod(0o755)
            log = work_path / "diag.log"
            # 1) On 6.6.144-android15-8-Yuki: scp loads from 6.6.89 fallback; nxp_i2c prefers exact match.
            env = {
                **os.environ,
                "RODIN_MODULE_LOG": str(log),
                "RODIN_PROC_MODULES": str(proc_mods),
                "RODIN_MODULE_DIRS": f"{dir_old} {dir_exact}",
                "RODIN_INSMOD": str(fake_insmod),
                "RODIN_SETPROP": str(fake_setprop),
                "RODIN_KVER": running_yuki,
            }
            res = subprocess.run(["sh", str(loader), "load"], capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            calls = [Path(line) for line in recorded.read_text().splitlines()]
            self.assertIn(dir_old / "scp.ko", calls)
            self.assertIn(dir_exact / "nxp_i2c.ko", calls)
            self.assertNotIn(dir_old / "nxp_i2c.ko", calls)
            self.assertIn("compat scp:", log.read_text())

            # 2) On older 6.6.89-android15-8: newer 6.6.143 goodix_core_rodin must be skipped.
            recorded.write_text("")
            log.write_text("")
            env["RODIN_KVER"] = older_gki
            res = subprocess.run(["sh", str(loader), "load"], capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            calls2 = [Path(line) for line in recorded.read_text().splitlines()]
            self.assertNotIn(dir_old / "goodix_core_rodin.ko", calls2)
            self.assertIn("skip goodix_core_rodin: vermagic", log.read_text())

    def test_module_loader_allows_gki_fallback_on_permissive_custom_kernel(self):
        loader = TOOLS.parent / "recovery/root/system/bin/load-touch-modules.sh"
        gki_ver = "6.6.89-android15-8-g03fb7c87b0b5-4k"
        evonix_kver = "6.6.144-EVONIX-HOS-V4.6.1"
        import shutil
        sh_bin = shutil.which("sh") or "/bin/sh"
        with tempfile.TemporaryDirectory() as work:
            work_path = Path(work)
            mod_dir = work_path / "mods"
            mod_dir.mkdir()
            gki_payload = b"gki-ko\0vermagic=" + gki_ver.encode() + b" SMP preempt mod_unload\n"
            for mod in (
                "bootprof",
                "scp",
                "xiaomi_touch_rodin",
                "goodix_core_rodin",
                "focaltech_touch_rodin",
                "nxp_i2c",
                "p73",
            ):
                (mod_dir / f"{mod}.ko").write_bytes(gki_payload)
            proc_mods = work_path / "proc_modules"
            proc_mods.write_text("bootprof 16384 0 - Live 0x0\n")
            recorded = work_path / "insmod.calls"
            fake_insmod = work_path / "fake_insmod.sh"
            fake_insmod.write_text(f"#!{sh_bin}\necho \"$1\" >> \"{recorded}\"\n")
            fake_insmod.chmod(0o755)
            fake_setprop = work_path / "fake_setprop.sh"
            fake_setprop.write_text(f"#!{sh_bin}\ntrue\n")
            fake_setprop.chmod(0o755)
            log = work_path / "diag.log"
            env = {
                **os.environ,
                "RODIN_MODULE_LOG": str(log),
                "RODIN_PROC_MODULES": str(proc_mods),
                "RODIN_MODULE_DIRS": str(mod_dir),
                "RODIN_INSMOD": str(fake_insmod),
                "RODIN_SETPROP": str(fake_setprop),
                "RODIN_KVER": evonix_kver,
            }
            res = subprocess.run(["sh", str(loader), "load"], capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 0, res.stderr)
            calls = [Path(line).name for line in recorded.read_text().splitlines()]
            self.assertEqual(
                calls,
                [
                    "scp.ko",
                    "xiaomi_touch_rodin.ko",
                    "goodix_core_rodin.ko",
                    "focaltech_touch_rodin.ko",
                    "nxp_i2c.ko",
                    "p73.ko",
                ],
            )
            log_text = log.read_text()
            self.assertIn("detected permissive/GKI-compat custom kernel", log_text)
            self.assertIn("compat xiaomi_touch_rodin:", log_text)

    def test_mitee_rc_mounts_persist_ro_and_stages_services_after_tee_supplicant(self):
        mitee = (TOOLS.parent / "recovery/root/init.recovery.mitee.rc").read_text()
        mt_rc = (TOOLS.parent / "recovery/root/init.recovery.mt6899.rc").read_text()
        self.assertIn("mount ext4 /dev/block/by-name/persist /mnt/vendor/persist ro", mitee)
        self.assertIn("start rodin_tee_supplicant", mitee)
        # Property triggers only fire after boot; required crypto services must
        # be driven deterministically from early-boot instead.
        self.assertNotIn("on property:init.svc.rodin_tee_supplicant=running", mitee)
        self.assertNotIn("on property:vendor.rodin.modules.ready", mitee)
        self.assertNotIn("on property:vendor.rodin.touch.ready=1", mt_rc)
        self.assertIn("on property:twrp.all.users.decrypted=true", mitee)
        self.assertIn("on early-boot", mt_rc)
        self.assertIn("service rodin_boot_hal /system/bin/hw/android.hardware.boot-service.mtk_recovery", mt_rc)
        self.assertIn("interface aidl android.hardware.boot.IBootControl/default", mt_rc)
        self.assertIn("service logd /system/bin/logd", mt_rc)
        self.assertIn("socket logd stream 0666 root root", mt_rc)
        self.assertIn("/vendor/odm/firmware/rodin_fts_thp_config.ini", mt_rc)
        self.assertIn("/vendor/odm/etc/touch/dynamicrate.json", mt_rc)
        ordered = [
            "start rodin_boot_hal",
            "exec_start rodin_tee_wait",
            "start rodin_keymint_mitee",
            "start rodin_gatekeeper_mitee",
            "exec_start rodin_recovery_modules",
            "exec_start rodin_se_nodes_wait",
            "start rodin_secure_element",
            "start rodin_weaver_nxp",
            "chmod 0666 /dev/xiaomi-touch",
            "start rodin_touchfeature",
            "exec_start rodin_touch_wait",
            "exec_start rodin_haptics_loader",
            "exec_start rodin_keymint_wait",
            "restart keystore2",
            "exec_start rodin_crypto_ready_wait",
        ]
        positions = [mt_rc.index(f"    {line}") for line in ordered]
        self.assertEqual(positions, sorted(positions))
        boot_section = mt_rc.split("on boot", 1)[1]
        self.assertIn("start rodin_late_diag", boot_section)
        modules_rc = (TOOLS.parent / "recovery/root/init.recovery.rodin-modules.rc").read_text()
        for service in (
            "rodin_tee_wait /system/bin/load-touch-modules.sh tee-wait",
            "rodin_se_nodes_wait /system/bin/load-touch-modules.sh se-nodes-wait",
            "rodin_keymint_wait /system/bin/load-touch-modules.sh keymint-wait",
            "rodin_crypto_ready_wait /system/bin/load-touch-modules.sh crypto-ready",
            "rodin_late_diag /system/bin/load-touch-modules.sh late",
        ):
            self.assertIn(f"service {service}", modules_rc)

    def test_loader_crypto_waits_and_late_diag_are_bounded_and_testable(self):
        loader = TOOLS.parent / "recovery/root/system/bin/load-touch-modules.sh"
        with tempfile.TemporaryDirectory() as work:
            work_path = Path(work)
            import shutil
            sh_bin = shutil.which("sh") or "/bin/sh"
            prop_file = work_path / "props"
            prop_file.write_text(
                "init.svc.rodin_tee_supplicant=running\n"
                "init.svc.rodin_keymint_mitee=running\n"
                "init.svc.rodin_gatekeeper_mitee=running\n"
                "init.svc.keystore2=running\n"
                "init.svc.adbd=running\n"
                "sys.usb.ffs.ready=1\n"
                "sys.usb.controller=11201000.usb0\n"
            )
            props_calls = work_path / "setprops"
            fake_setprop = work_path / "fake_setprop.sh"
            fake_setprop.write_text(
                f"#!{sh_bin}\n"
                f"echo \"$1=$2\" >> \"{props_calls}\"\n"
                f"grep -v \"^$1=\" \"{prop_file}\" > \"{prop_file}.tmp\" 2>/dev/null || true\n"
                f"mv \"{prop_file}.tmp\" \"{prop_file}\"\n"
                f"echo \"$1=$2\" >> \"{prop_file}\"\n"
            )
            fake_setprop.chmod(0o755)
            fake_getprop = work_path / "fake_getprop.sh"
            fake_getprop.write_text(
                f"#!{sh_bin}\ngrep \"^$1=\" \"{prop_file}\" 2>/dev/null | tail -n 1 | cut -d= -f2-\n"
            )
            fake_getprop.chmod(0o755)
            fake_logcat = work_path / "fake_logcat.sh"
            fake_logcat.write_text(
                f"#!{sh_bin}\necho 'keystore2: Successfully registered Keystore 2.0 service.'\n"
            )
            fake_logcat.chmod(0o755)
            se_dir = work_path / "dev"
            se_dir.mkdir()
            (se_dir / "nq-nci").write_text("")
            (se_dir / "p73").write_text("")
            udc_dir = work_path / "udc"
            (udc_dir / "11201000.usb0").mkdir(parents=True)
            gadget_dir = work_path / "gadget"
            (gadget_dir / "configs/b.1/strings/0x409").mkdir(parents=True)
            (gadget_dir / "functions/ffs.adb").mkdir(parents=True)
            (gadget_dir / "functions/ffs.fastboot").mkdir()
            (gadget_dir / "UDC").write_text("")
            ffs_dir = work_path / "ffs-adb"
            ffs_dir.mkdir()
            usb_role_file = work_path / "usb-role"
            usb_role_file.write_text("none")
            log = work_path / "diag.log"
            late_log = work_path / "late.log"
            env = {
                **os.environ,
                "RODIN_MODULE_LOG": str(log),
                "RODIN_SETPROP": str(fake_setprop),
                "RODIN_GETPROP": str(fake_getprop),
                "RODIN_LOGCAT": str(fake_logcat),
                "RODIN_SE_NODE_DIR": str(se_dir),
                "RODIN_UDC_DIR": str(udc_dir),
                "RODIN_USB_GADGET_DIR": str(gadget_dir),
                "RODIN_USB_FFS_ADB_DIR": str(ffs_dir),
                "RODIN_USB_ROLE_FILE": str(usb_role_file),
                "RODIN_LATE_LOG": str(late_log),
                "RODIN_USB_WAIT_ATTEMPTS": "2",
                "RODIN_USB_WAIT_STEP": "0",
                "RODIN_LATE_DIAG_DELAY": "0",
                "RODIN_TEE_WAIT_ATTEMPTS": "2",
                "RODIN_TEE_WAIT_STEP": "0",
                "RODIN_TEE_SETTLE": "0",
                "RODIN_SE_NODE_WAIT_ATTEMPTS": "2",
                "RODIN_SE_NODE_WAIT_STEP": "0",
                "RODIN_KEYMINT_WAIT_ATTEMPTS": "2",
                "RODIN_KEYMINT_WAIT_STEP": "0",
                "RODIN_KEYMINT_SETTLE": "0",
                "RODIN_CRYPTO_WAIT_ATTEMPTS": "2",
                "RODIN_CRYPTO_WAIT_STEP": "0",
            }
            for mode in ("usb-early", "tee-wait", "se-nodes-wait", "keymint-wait", "crypto-ready", "late"):
                res = subprocess.run(["sh", str(loader), mode], capture_output=True, text=True, env=env)
                self.assertEqual(res.returncode, 0, f"{mode}: {res.stderr}")
            self.assertIn("adb gadget bound to UDC 11201000.usb0", log.read_text())
            self.assertEqual((gadget_dir / "UDC").read_text(), "11201000.usb0")
            self.assertEqual(usb_role_file.read_text(), "device")
            self.assertTrue((gadget_dir / "configs/b.1/f1").is_symlink())
            self.assertEqual(os.readlink(gadget_dir / "configs/b.1/f1"),
                             str(gadget_dir / "functions/ffs.adb"))
            self.assertIn("rodin_tee_supplicant running", log.read_text())
            self.assertIn("secure element nodes ready", log.read_text())
            self.assertIn("keymint/gatekeeper running", log.read_text())
            self.assertIn("keystore2 registered", log.read_text())
            props_text = props_calls.read_text()
            for expected in (
                "vendor.rodin.usb.ready=1",
                "vendor.rodin.tee.ready=1",
                "vendor.rodin.keymint.ready=1",
                "vendor.rodin.crypto.ready=1",
            ):
                self.assertIn(expected, props_text)
            snapshot = late_log.read_text()
            self.assertIn("=== rodin recovery late diagnostic snapshot ===", snapshot)
            self.assertIn("svc keystore2=running", snapshot)
            self.assertIn("svc adbd=running", snapshot)
            self.assertIn("--- usb/adb state ---", snapshot)
            self.assertIn("vendor.rodin.usb.ready=1", snapshot)
            self.assertIn("--- vintf files ---", snapshot)
            self.assertLessEqual(late_log.stat().st_size, 65536)

    def test_strip_fstab_avb_removes_only_avb_flags_and_preserves_mi_ext(self):
        import strip_fstab_avb as sfa

        sample = (
            "# comment\n"
            "system /system erofs ro wait,slotselect,avb=vbmeta_system,logical,first_stage_mount,avb_keys=/avb/q-gsi.avbpubkey\n"
            "mi_ext /mnt/vendor/mi_ext erofs ro wait,slotselect,avb=vbmeta_vendor,logical,first_stage_mount\n"
            "/dev/block/by-name/userdata /data f2fs rw latemount,wait,check,fileencryption=aes-256-xts\n"
        )
        stripped, removed = sfa.strip_avb_flags_from_fstab(sample)
        self.assertEqual(removed, 3)
        self.assertIn("mi_ext /mnt/vendor/mi_ext erofs ro wait,slotselect,logical,first_stage_mount\n", stripped)
        self.assertNotIn("avb=", stripped)
        self.assertNotIn("avb_keys=", stripped)
        self.assertIn("fileencryption=aes-256-xts", stripped)

    def test_aosp_first_stage_fstab_is_discovered_and_stripped(self):
        import strip_fstab_avb as sfa

        def entry(name: str, data: bytes) -> bytes:
            name_b = name.encode() + b"\0"
            fields = (0, stat.S_IFREG | 0o644, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name_b), 0)
            header = b"070701" + b"".join(f"{v:08x}".encode() for v in fields)
            out = header + name_b
            out += b"\0" * ((4 - len(out) % 4) % 4)
            out += data
            out += b"\0" * ((4 - len(data) % 4) % 4)
            return out

        fstab = (
            b"system /system erofs ro wait,slotselect,avb=vbmeta_system,logical\n"
            b"mi_ext /mnt/vendor/mi_ext erofs ro wait,slotselect,avb=vbmeta_vendor,logical\n"
        )
        archive = (
            entry("first_stage_ramdisk/system/etc/fstab.mt6899", fstab)
            + entry("lib/modules/a.ko", b"module")
            + entry("TRAILER!!!", b"")
        )
        rewritten, removed = sfa.rewrite_cpio_strip_avb(archive)
        self.assertEqual(removed, 2)
        self.assertIn(b"mi_ext /mnt/vendor/mi_ext", rewritten)
        self.assertNotIn(b"avb=", rewritten)
        self.assertIn(b"lib/modules/a.ko", rewritten)

    def test_sanitize_platform_cpio_supports_os4_module_count(self):
        import sanitize_platform_cpio as spc
        import vendor_boot_profiles as vbp
        import vendor_ramdisk as vr

        zst = TOOLS.parent / "prebuilt/profiles/os4_cn/platform.cpio.zst"
        raw = subprocess.run(
            ["zstd", "-d", "-c", str(zst)],
            check=True, capture_output=True,
        ).stdout
        sanitized, _stats = spc.sanitize_platform_cpio(raw, expected_modules=247)
        modules = [
            name for name, mode, _off, _size in vr.cpio_entries(sanitized)
            if (mode & 0o170000) == 0o100000
            and name.removeprefix("./").startswith("lib/modules/")
            and name.endswith(".ko")
        ]
        self.assertEqual(len(modules), 247)
        with self.assertRaisesRegex(ValueError, "expected 244 modules"):
            spc.sanitize_platform_cpio(raw, expected_modules=244)

        import json
        manifest = json.loads(
            (TOOLS.parent / "prebuilt/vendor_boot_profiles.json").read_text()
        )
        manifest["profiles"]["aosp16"]["platform_cpio_sha256"] = (
            manifest["profiles"]["hos"]["platform_cpio_sha256"]
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(vbp.ProfileError, "must not mix"):
                vbp.load_manifest(path)

    def test_prepare_recovery_modules_guards_scp_and_touch_by_elf_symbol(self):
        import shutil
        import prepare_recovery_modules as prm

        mod_src = TOOLS.parent / "prebuilt/modules"
        with tempfile.TemporaryDirectory() as work:
            dst = Path(work) / "modules"
            shutil.copytree(mod_src, dst)
            notes = prm.prepare_directory(dst)
            self.assertEqual(len(notes), 13)
            self.assertTrue(any(n.startswith("scp.ko:init_module@") for n in notes))
            self.assertTrue(any(n.startswith("goodix_core_rodin.ko:scp_tp_init@") for n in notes))
            self.assertTrue(any(n.startswith("focaltech_touch_rodin.ko:scp_tp_init@") for n in notes))
            # Second pass must be idempotent.
            notes2 = prm.prepare_directory(dst)
            self.assertTrue(all("already guarded" in n for n in notes2))

    def test_usb_rc_uses_platform_configfs_and_starts_adb_early(self):
        usb_rc = (TOOLS.parent / "recovery/root/init.recovery.usb.rc").read_text()
        mt_rc = (TOOLS.parent / "recovery/root/init.recovery.mt6899.rc").read_text()
        modules_rc = (TOOLS.parent / "recovery/root/init.recovery.rodin-modules.rc").read_text()
        self.assertIn('setprop sys.usb.controller "11201000.usb0"', usb_rc)
        self.assertIn("    start adbd", usb_rc)
        self.assertIn("    exec_start rodin_usb_early", usb_rc)
        # The platform recovery init.rc is the unique ConfigFS/FunctionFS
        # owner. Device rc must not create a gadget or duplicate its property
        # transition actions (which caused File exists / Device busy races).
        self.assertNotIn("/config/usb_gadget", usb_rc)
        self.assertNotIn("mount functionfs", usb_rc)
        self.assertNotIn("on property:sys.usb.config", usb_rc)
        # configfs is enabled in `on init` (early-init is reset to 0 by the
        # platform action before `fs` selects the configfs gadget branch).
        self.assertIn("    setprop sys.usb.configfs 1", mt_rc)
        early_init = mt_rc.split("on init", 1)[0]
        self.assertNotIn("setprop sys.usb.configfs 1", early_init)
        self.assertIn("service rodin_usb_early /system/bin/load-touch-modules.sh usb-early", modules_rc)
        self.assertIn("write /sys/fs/selinux/enforce 0", mt_rc)
        loader = (TOOLS.parent / "recovery/root/system/bin/load-touch-modules.sh").read_text()
        self.assertNotIn('mkdir -p "${gadget}/functions/ffs.adb"', loader)
        self.assertIn('USB_ROLE_FILE=', loader)
        self.assertIn("usb role=", loader)
        # SCP must be loaded before the touch drivers that depend on it.
        load_block = loader.split("    load)", 1)[1].split("wait-touch)", 1)[0]
        self.assertLess(load_block.index("load_module scp"), load_block.index("load_module xiaomi_touch_rodin"))

    def test_vintf_and_fstab_payload_verification(self):
        import sanitize_platform_cpio as spc
        import verify_ofox_payload as vop

        root = TOOLS.parent / "recovery/root"
        prop_vintf = TOOLS.parent / "proprietary/vendor/etc/vintf/manifest"
        files: dict[str, tuple[int, bytes]] = {}
        mode = stat.S_IFREG | 0o644
        for rel in (
            "system/etc/vintf/manifest.xml",
            "vendor/etc/vintf/manifest.xml",
            "system/etc/twrp.flags",
            "system/etc/recovery.fstab",
            "system/etc/task_profiles.json",
        ):
            files[rel] = (mode, (root / rel).read_bytes())
        for frag in sorted(prop_vintf.glob("*.xml")):
            files[f"vendor/etc/vintf/manifest/{frag.name}"] = (mode, frag.read_bytes())
        # Simulate fox_16.0's generated vendor health/se_omapi device fragments
        # and framework keystore2 fragment (normal VintfObject layout).
        files["vendor/etc/vintf/manifest/android.hardware.health@2.1.xml"] = (
            mode,
            b'<manifest version="1.0" type="device"><hal format="hidl">'
            b'<name>android.hardware.health</name><transport>hwbinder</transport>'
            b'<fqname>@2.1::IHealth/default</fqname></hal></manifest>',
        )
        files["vendor/etc/vintf/manifest/se_omapi.xml"] = (
            mode,
            b'<manifest version="1.0" type="device"><hal format="aidl"><name>android.se.omapi</name>'
            b'<fqname>ISecureElementService/default</fqname></hal></manifest>',
        )
        files["system/etc/vintf/manifest/android.system.keystore2-service.xml"] = (
            mode,
            b'<manifest version="1.0" type="framework"><hal format="aidl"><name>android.system.keystore2</name>'
            b'<interface><name>IKeystoreService</name><instance>default</instance></interface></hal></manifest>',
        )
        # sanitize_platform_cpio relocates the platform AIDL boot fragment to
        # /vendor; rodin_boot_hal serves android.hardware.boot.IBootControl/default.
        files["vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"] = (
            mode,
            b'<manifest version="8.0" type="device"><hal format="aidl"><name>android.hardware.boot</name>'
            b'<fqname>IBootControl/default</fqname></hal></manifest>',
        )

        self.assertEqual(vop.verify_vintf(files), [])
        self.assertEqual(vop.verify_fstab_and_flags(files), [])
        self.assertEqual(vop.verify_task_profiles(files), [])
        self.assertIn("system/etc/init/logd.rc", spc.DROP_EXACT)

        # Missing or incomplete task_profiles.json breaks Android 16 logd.
        no_tp = dict(files)
        del no_tp["system/etc/task_profiles.json"]
        tp_errors = vop.verify_task_profiles(no_tp)
        self.assertTrue(any("task_profiles.json" in e for e in tp_errors), tp_errors)
        bad_tp = dict(files)
        bad_tp["system/etc/task_profiles.json"] = (mode, b'{"Profiles": []}')
        tp_errors = vop.verify_task_profiles(bad_tp)
        self.assertTrue(any("SCHED_SP_BACKGROUND" in e for e in tp_errors), tp_errors)

        # Both base manifests are required on their own sides.
        broken = dict(files)
        del broken["system/etc/vintf/manifest.xml"]
        vintf_errors = vop.verify_vintf(broken)
        self.assertTrue(any("system/etc/vintf/manifest.xml" in e for e in vintf_errors), vintf_errors)
        broken = dict(files)
        del broken["vendor/etc/vintf/manifest.xml"]
        vintf_errors = vop.verify_vintf(broken)
        self.assertTrue(any("vendor/etc/vintf/manifest.xml" in e for e in vintf_errors), vintf_errors)

        # Vendor AIDL BootControl and OMAPI declarations are required.
        no_boot = dict(files)
        del no_boot["vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"]
        boot_errors = vop.verify_vintf(no_boot)
        self.assertTrue(any("android.hardware.boot" in e for e in boot_errors), boot_errors)
        vendor_only = dict(files)
        del vendor_only["vendor/etc/vintf/manifest/se_omapi.xml"]
        omapi_errors = vop.verify_vintf(vendor_only)
        self.assertTrue(any("android.se.omapi" in e for e in omapi_errors), omapi_errors)

        # A framework fragment placed under /vendor is wrong for normal VintfObject.
        wrong_side = dict(files)
        del wrong_side["system/etc/vintf/manifest/android.system.keystore2-service.xml"]
        wrong_side["vendor/etc/vintf/manifest/android.system.keystore2-service.xml"] = (
            mode,
            files["system/etc/vintf/manifest/android.system.keystore2-service.xml"][1],
        )
        side_errors = vop.verify_vintf(wrong_side)
        self.assertTrue(any("expected 'device'" in e for e in side_errors), side_errors)
        self.assertTrue(any("IKeystoreService/default" in e for e in side_errors), side_errors)

        # A device fragment under /system is rejected as a framework type error.
        device_in_system = dict(files)
        device_in_system["system/etc/vintf/manifest/device-mixture.xml"] = (
            mode,
            prop_vintf.joinpath(
                "android.hardware.gatekeeper-service.mitee.xml"
            ).read_bytes(),
        )
        side_errors = vop.verify_vintf(device_in_system)
        self.assertTrue(any("expected 'framework'" in e for e in side_errors), side_errors)

        # Duplicate AIDL FqInstance across vendor fragments must fail, even if
        # another version is declared (libvintf normalizes instance version).
        dup = dict(files)
        dup["vendor/etc/vintf/manifest/dup.xml"] = (
            mode,
            b'<manifest version="8.0" type="device"><hal format="aidl">'
            b'<name>android.hardware.secure_element</name><fqname>ISecureElement/eSE1</fqname></hal></manifest>',
        )
        dup_errors = vop.verify_vintf(dup)
        self.assertTrue(any("duplicate VINTF HAL" in e for e in dup_errors), dup_errors)

        # Duplicate non-AIDL major version in a separate <hal> block fails.
        major = dict(files)
        major["vendor/etc/vintf/manifest/health-dup.xml"] = (
            mode,
            b'<manifest version="8.0" type="device"><hal format="hidl">'
            b'<name>android.hardware.health</name><transport>hwbinder</transport>'
            b'<fqname>@2.0::IHealth/default</fqname></hal></manifest>',
        )
        major_errors = vop.verify_vintf(major)
        self.assertTrue(any("conflicting VINTF major version" in e for e in major_errors), major_errors)

        # Schema errors: malformed XML, missing type/version, invalid AIDL fqname.
        schema = dict(files)
        schema["vendor/etc/vintf/manifest/bad.xml"] = (mode, b"<manifest>")
        self.assertTrue(vop.verify_vintf(schema))
        schema = dict(files)
        schema["vendor/etc/vintf/manifest/bad.xml"] = (
            mode,
            b'<manifest version="8.0" type="device"><hal format="aidl"><name>x</name>'
            b'<fqname>IFoo@1/default</fqname></hal></manifest>',
        )
        schema_errors = vop.verify_vintf(schema)
        self.assertTrue(any("must not specify a version" in e for e in schema_errors), schema_errors)

        board = (TOOLS.parent / "BoardConfig.mk").read_text()
        self.assertIn("TW_INCLUDE_OMAPI := true", board)
        self.assertIn("PLATFORM_SECURITY_PATCH := 2099-12-31", board)
        blobs = (TOOLS.parent / "proprietary/vendor-blobs.mk").read_text()
        self.assertIn("odm/firmware/rodin_fts_thp_config.ini:recovery/root/system/etc/rodin-touch/rodin_fts_thp_config.ini", blobs)

    def test_rodin_safety_checker_reports_honest_verdicts(self):
        script = TOOLS.parent / "recovery/root/system/bin/rodin-safety-check"
        with tempfile.TemporaryDirectory() as td_name:
            td = Path(td_name)
            props = {
                "ro.product.device": "rodin",
                "ro.board.platform": "mt6899",
                "ro.crypto.metadata_init_delete_all_keys.enabled": "false",
                "ro.boot.slot_suffix": "_a",
                "init.svc.rodin_boot_hal": "running",
                "vendor.rodin.touch.ready": "1",
                "vendor.rodin.haptics.ready": "1",
                "vendor.rodin.modules.ready": "1",
                "ro.boot.flash.locked": "0",
                "ro.boot.verifiedbootstate": "orange",
                "ro.build.fingerprint": "Xiaomi/rodin/rodin:16/test",
                "ro.build.version.release": "16",
            }
            fake = td / "getprop"
            lines = ["#!/bin/sh", "case \"$1\" in"]
            for key, value in props.items():
                lines.append(f"  {key}) echo '{value}' ;;")
            lines.append("  *) echo '' ;;")
            lines.append("esac")
            fake.write_text("\n".join(lines) + "\n")
            fake.chmod(0o755)
            tmp = td / "tmp"
            tmp.mkdir()
            logs = td / "logs" / "logs"
            env = os.environ.copy()
            env.update({
                "RODIN_SAFETY_TMP": str(tmp),
                "RODIN_SAFETY_LOG_DIR": str(logs),
                "RODIN_SAFETY_RECOVERY_LOG": str(td / "recovery.log"),
                "RODIN_SAFETY_GETPROP": str(fake),
                "RODIN_SAFETY_CACHE_DIR": str(td),
            })
            base = subprocess.run(["sh", str(script), "base"], env=env,
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(base.returncode, 0, base.stderr)
            verdict_file = tmp / "rodin-safety-verdict.txt"
            self.assertTrue(verdict_file.read_text().startswith(
                "SAFE: automated checks passed; not a 100% guarantee"))
            report = (tmp / "rodin-safety.txt").read_text()
            self.assertIn("[OK] device is rodin", report)
            self.assertIn("not a 100% guarantee", report)
            self.assertIn("RODIN-SAFETY: SAFE", (td / "recovery.log").read_text())
            self.assertTrue((logs / "rodin-safety.log").exists())

            image = td / "OrangeFox-rodin-HyperOS-AVB-DISABLED.img"
            with open(image, "wb") as handle:
                handle.truncate(67108864)
            digest = hashlib.sha256()
            chunk = bytes(1024 * 1024)
            for _ in range(64):
                digest.update(chunk)
            sidecar = td / (image.name + ".sha256")
            sidecar.write_text(f"{digest.hexdigest()}  {image.name}\n")
            ok = subprocess.run(["sh", str(script), "check", str(image)], env=env,
                                capture_output=True, text=True, timeout=60)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertTrue(verdict_file.read_text().startswith("SAFE:"))
            self.assertIn("[OK] known profile tag: HyperOS",
                          (tmp / "rodin-safety.txt").read_text())

            halcyon_image = td / "OrangeFox-rodin-Halcyon-AVB-DISABLED.img"
            with open(halcyon_image, "wb") as handle:
                handle.truncate(67108864)
            (td / (halcyon_image.name + ".sha256")).write_text(
                f"{digest.hexdigest()}  {halcyon_image.name}\n"
            )
            halcyon_ok = subprocess.run(
                ["sh", str(script), "check", str(halcyon_image)], env=env,
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(halcyon_ok.returncode, 0, halcyon_ok.stderr)
            self.assertIn("[OK] known profile tag: Halcyon",
                          (tmp / "rodin-safety.txt").read_text())

            sidecar.write_text("0" * 64 + f"  {image.name}\n")
            bad = subprocess.run(["sh", str(script), "check", str(image)], env=env,
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(bad.returncode, 2, bad.stderr)
            self.assertTrue(verdict_file.read_text().startswith("UNSAFE:"))
            self.assertIn("SHA-256 mismatch", (tmp / "rodin-safety.txt").read_text())

            fake.write_text(fake.read_text().replace(
                "ro.crypto.metadata_init_delete_all_keys.enabled) echo 'false' ;;",
                "ro.crypto.metadata_init_delete_all_keys.enabled) echo 'true' ;;"))
            blocked = subprocess.run(["sh", str(script), "base"], env=env,
                                     capture_output=True, text=True, timeout=30)
            self.assertEqual(blocked.returncode, 2, blocked.stderr)
            self.assertIn("ro.crypto.metadata_init_delete_all_keys.enabled=true", (tmp / "rodin-safety.txt").read_text())

    def test_tree_verifier_does_not_claim_revision_difference_proves_rejection(self):
        verifier = (TOOLS.parents[3] / "tools/verify-tree.sh").read_text()
        self.assertNotIn("every insmod of these will fail", verifier)
        self.assertNotIn("another kernel revision can never load", verifier)
        self.assertIn("this alone proves neither acceptance nor rejection", verifier)
        self.assertIn("tree consistency only; hardware boot is not certified", verifier)

    def test_tree_syntax_checks_exclude_the_ignored_reference_cache(self):
        verifier = (TOOLS.parents[3] / "tools/verify-tree.sh").read_text()
        self.assertEqual(verifier.count("-name .collect-cache"), 2)
        self.assertEqual(verifier.count("-name __pycache__"), 2)


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.mode = stat.S_IFREG | 0o755
        self.blobs = {
            b"\x7fELF-init": (["libfs_mgr.so"], set(), {"fs_mgr_mount_15"}, []),
            b"\x7fELF-recovery": (["libfs_mgr.so", "libcutils.so"], set(),
                                  {"fs_mgr_mount_14", "android_memset16"}, ["/system/lib64/pbrp"]),
            b"\x7fELF-fs15": ([], {"fs_mgr_mount_15"}, set(), []),
            b"\x7fELF-fs14": ([], {"fs_mgr_mount_14"}, set(), []),
            b"\x7fELF-cu15": ([], set(), set(), []),
            b"\x7fELF-cu14": ([], {"android_memset16"}, set(), []),
        }
        self.files = {
            path: (self.mode, blob) for path, blob in (
                ("system/bin/init", b"\x7fELF-init"),
                ("system/bin/recovery", b"\x7fELF-recovery"),
                ("system/lib64/libfs_mgr.so", b"\x7fELF-fs15"),
                ("system/lib64/libcutils.so", b"\x7fELF-cu15"),
                ("system/lib64/pbrp/libfs_mgr.so", b"\x7fELF-fs14"),
                ("system/lib64/pbrp/libcutils.so", b"\x7fELF-cu14"),
            )
        }

    def parse(self, data):
        return self.blobs[data]

    def test_mixed_library_clean_is_rejected(self):
        del self.files["system/lib64/pbrp/libfs_mgr.so"]
        del self.files["system/lib64/pbrp/libcutils.so"]
        missing, unresolved = validate.check_closure(
            self.files, "system/bin/recovery", ("system/lib64",), self.parse)
        self.assertFalse(missing)
        self.assertEqual(unresolved["system/bin/recovery"],
                         ["android_memset16", "fs_mgr_mount_14"])

    def test_private_runtime_resolves_recovery_without_changing_init(self):
        for entry, search in (
            ("system/bin/init", ("system/lib64",)),
            ("system/bin/recovery", ("system/lib64",)),
        ):
            self.assertEqual(validate.check_closure(self.files, entry, search, self.parse),
                             (set(), {}))

    def test_missing_library_is_reported(self):
        del self.files["system/lib64/libfs_mgr.so"]
        missing, _ = validate.check_closure(self.files, "system/bin/init",
                                          ("system/lib64",), self.parse)
        self.assertEqual(missing, {"libfs_mgr.so"})

    def test_private_directory_alone_cannot_fake_success_without_runpath(self):
        needed, exports, imports, _ = self.blobs[b"\x7fELF-recovery"]
        self.blobs[b"\x7fELF-recovery"] = needed, exports, imports, []
        _, unresolved = validate.check_closure(self.files, "system/bin/recovery",
                                               ("system/lib64",), self.parse)
        self.assertEqual(unresolved["system/bin/recovery"],
                         ["android_memset16", "fs_mgr_mount_14"])

    def test_relative_symlink_dependency_is_resolved_inside_guest(self):
        self.files["system/lib64/pbrp/libfs_mgr.so"] = stat.S_IFLNK | 0o777, b"../pbrp/real.so"
        self.files["system/lib64/pbrp/real.so"] = self.mode, b"\x7fELF-fs14"
        self.assertEqual(validate.check_closure(self.files, "system/bin/recovery",
                                                ("system/lib64",), self.parse), (set(), {}))

    def test_symlink_loop_is_not_accepted_as_complete_runtime(self):
        self.files["system/bin/loop"] = stat.S_IFLNK | 0o777, b"loop2"
        self.files["system/bin/loop2"] = stat.S_IFLNK | 0o777, b"loop"
        self.assertEqual(validate.check_closure(self.files, "system/bin/loop", (), self.parse),
                         ({"system/bin/loop"}, {}))

    def test_directory_symlink_is_resolved_inside_guest(self):
        self.files["sbin"] = stat.S_IFLNK | 0o777, b"/system/bin"
        self.assertEqual(validate.check_closure(self.files, "sbin/recovery",
                                                ("system/lib64",), self.parse), (set(), {}))

    def test_missing_symlink_target_is_reported(self):
        # A host file must never satisfy a link missing from the guest map.
        self.files["system/bin/missing"] = stat.S_IFLNK | 0o777, b"/etc/passwd"
        self.assertEqual(validate.check_closure(self.files, "system/bin/missing", (), self.parse),
                         ({"system/bin/missing"}, {}))

    def test_dangling_search_candidate_does_not_hide_a_valid_fallback(self):
        self.files["system/lib64/pbrp/libfs_mgr.so"] = stat.S_IFLNK | 0o777, b"missing.so"
        self.files["system/lib64/libfs_mgr.so"] = self.mode, b"\x7fELF-fs14"
        self.assertEqual(validate.check_closure(self.files, "system/bin/recovery",
                                                ("system/lib64",), self.parse), (set(), {}))

    def test_cli_checks_managers_keystore_and_packaged_vendor_services(self):
        vendor = "vendor/bin/tee-supplicant"
        self.files[vendor] = self.mode, b"\x7fELF-vendor"
        with tempfile.TemporaryDirectory() as root, \
             patch.object(sys, "argv", ["validate", "--platform-cpio", "unused", "--recovery-root", root]), \
             patch.object(validate, "platform_files", return_value=self.files), \
             patch.object(validate, "check_closure", return_value=(set(), {})) as closure, \
             redirect_stdout(io.StringIO()) as output:
            validate.main()
        checked = {call.args[1] for call in closure.call_args_list}
        self.assertTrue({"system/bin/hwservicemanager", "system/bin/vndservicemanager",
                         "system/bin/keystore2", "system/bin/logd", vendor} <= checked)
        self.assertNotIn("vendor/bin/hw/android.hardware.weaver-service.nxp", checked)
        self.assertIn("startup imports/services, VINTF, TEE and hardware remain unvalidated", output.getvalue())

    def test_cli_rejects_a_missing_core_service_even_if_primary_services_resolve(self):
        for entry in validate.CORE_ENTRYPOINTS:
            self.files.setdefault(entry, (self.mode, b"\x7fELF-init"))
        del self.files["system/bin/vndservicemanager"]
        original = validate.check_closure
        def check(files, entry, search):
            return original(files, entry, search, self.parse)
        with tempfile.TemporaryDirectory() as root, \
             patch.object(sys, "argv", ["validate", "--platform-cpio", "unused", "--recovery-root", root]), \
             patch.object(validate, "platform_files", return_value=self.files), \
             patch.object(validate, "check_closure", side_effect=check), \
             redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                validate.main()
        self.assertEqual(error.exception.code, 1)
        self.assertIn("FAIL system/bin/vndservicemanager", output.getvalue())
        self.assertIn("OK dynamic ELF dependency closure", output.getvalue())

    def test_cli_reports_static_entrypoints_without_claiming_closure(self):
        for entry in validate.CORE_ENTRYPOINTS:
            self.files.setdefault(entry, (self.mode, b"\x7fELF-static"))
        with tempfile.TemporaryDirectory() as root, \
             patch.object(sys, "argv", ["validate", "--platform-cpio", "unused", "--recovery-root", root]), \
             patch.object(validate, "platform_files", return_value=self.files), \
             patch.object(validate, "elf_is_static", return_value=True), \
             patch.object(validate, "check_closure", return_value=(set(), {})) as closure, \
             redirect_stdout(io.StringIO()) as output:
            validate.main()
        text = output.getvalue()
        self.assertIn("STATIC system/bin/init", text)
        self.assertIn("dynamic dependency closure not applicable", text)
        self.assertNotIn("dynamic ELF dependency closure (not hardware boot)", text)
        closure.assert_not_called()

    def test_elf_is_static_requires_an_elf_header(self):
        self.assertFalse(validate.elf_is_static(b"not an elf"))
        self.assertFalse(validate.elf_is_static(b"\x7fELF"))

    def test_wrong_symbol_version_does_not_satisfy_import(self):
        self.blobs[b"\x7fELF-init"] = ["libfs_mgr.so"], set(), {"mount@FS_15"}, []
        self.blobs[b"\x7fELF-fs15"] = [], {"mount", "mount@FS_14"}, set(), []
        _, unresolved = validate.check_closure(self.files, "system/bin/init",
                                               ("system/lib64",), self.parse)
        self.assertEqual(unresolved["system/bin/init"], ["mount@FS_15"])

    def test_second_library_copy_cannot_hide_a_mixed_runtime_failure(self):
        # recovery selects private fs_mgr directly. A later stock dependency
        # must not load another fs_mgr and hide its incompatible requirement.
        self.blobs[b"\x7fELF-recovery"] = ["libfs_mgr.so", "fallback.so"], set(), {"fs_mgr_mount_14"}, ["/system/lib64/pbrp"]
        self.blobs[b"\x7fELF-fallback"] = ["libfs_mgr.so"], set(), {"fs_mgr_mount_15"}, []
        self.files["system/lib64/fallback.so"] = self.mode, b"\x7fELF-fallback"
        _, unresolved = validate.check_closure(self.files, "system/bin/recovery",
                                               ("system/lib64",), self.parse)
        self.assertEqual(unresolved["system/lib64/fallback.so"], ["fs_mgr_mount_15"])

    def test_readelf_ifunc_exports_and_weak_imports(self):
        dynamic = "0x1 (NEEDED) Shared library: [libc.so]\n0x1d (RUNPATH) Library runpath: [/system/lib64/pbrp]\n"
        symbols = (
            "1059: 00000000000d3090 72 <OS specific>: 10 GLOBAL DEFAULT 15 memcpy@@LIBC\n"
            "1060: 0000000000000000 0 FUNC GLOBAL DEFAULT UND required@LIBC (2)\n"
            "1061: 0000000000000000 0 FUNC WEAK DEFAULT UND optional\n"
            "1062: 0000000000000040 4 FUNC GLOBAL HIDDEN 15 hidden\n"
        )
        validate.elf_symbols.cache_clear()
        with patch.object(validate.subprocess, "check_output", side_effect=[dynamic, symbols]):
            needed, exports, imports, runpath = validate.elf_symbols(b"test")
        self.assertEqual(needed, ["libc.so"])
        self.assertEqual(exports, {"memcpy", "memcpy@LIBC"})
        self.assertEqual(imports, {"required@LIBC"})
        self.assertEqual(runpath, ["/system/lib64/pbrp"])
        validate.elf_symbols.cache_clear()


class VendorDlkmLptoolsTests(unittest.TestCase):
    def test_load_maps_mounts_unmounts_and_unmaps_vendor_dlkm_via_lptools(self):
        script = Path(__file__).resolve().parents[2] / "device/xiaomi/rodin/recovery/root/system/bin/load-touch-modules.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = root / "trace.log"
            mapper = root / "mapper"
            mapper.mkdir()
            super_dev = root / "super"
            super_dev.write_bytes(b"")
            dlkm_dir = root / "vendor_dlkm"
            dlkm_dir.mkdir()
            diag = root / "diag.log"
            proc_mods = root / "modules"
            proc_mods.write_text("", encoding="utf-8")
            fake_bin = root / "bin"
            fake_bin.mkdir()

            def make_tool(name: str, body: str) -> Path:
                p = fake_bin / name
                p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
                p.chmod(0o755)
                return p

            lptools = make_tool(
                "lptools",
                f'echo "lptools $*" >> "{trace}"\n'
                f'if [ "$1" = "map" ]; then\n'
                f'    : > "{mapper}/$2"\n'
                f'elif [ "$1" = "unmap" ]; then\n'
                f'    rm -f "{mapper}/$2"\n'
                f'fi\n'
                f'exit 0\n',
            )
            mount = make_tool(
                "mount",
                f'echo "mount $*" >> "{trace}"\n'
                f'exit 0\n',
            )
            umount = make_tool(
                "umount",
                f'echo "umount $*" >> "{trace}"\n'
                f'exit 0\n',
            )
            getprop = make_tool(
                "getprop",
                'if [ "$1" = "ro.boot.slot_suffix" ]; then echo "_b"; fi\n'
                'exit 0\n',
            )
            setprop = make_tool("setprop", "exit 0\n")
            insmod = make_tool("insmod", "exit 0\n")

            env = os.environ.copy()
            env.pop("RODIN_MODULE_DIRS", None)
            env.update({
                "RODIN_ALLOW_DLKM_MOUNT": "1",
                "RODIN_LPTOOLS_BIN": str(lptools),
                "RODIN_MAPPER_DIR": str(mapper),
                "RODIN_SUPER_DEV": str(super_dev),
                "RODIN_VENDOR_DLKM_DIR": str(dlkm_dir),
                "RODIN_MOUNT_BIN": str(mount),
                "RODIN_UMOUNT_BIN": str(umount),
                "RODIN_GETPROP": str(getprop),
                "RODIN_SETPROP": str(setprop),
                "RODIN_INSMOD": str(insmod),
                "RODIN_MODULE_LOG": str(diag),
                "RODIN_PROC_MODULES": str(proc_mods),
                "RODIN_KVER": "6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c",
            })
            result = subprocess.run(["sh", str(script), "load"], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = trace.read_text(encoding="utf-8").splitlines()
            expected = [
                "lptools map vendor_dlkm_b",
                f"mount -t erofs -o ro {mapper}/vendor_dlkm_b {dlkm_dir}",
                f"umount {dlkm_dir}",
                "lptools unmap vendor_dlkm_b",
            ]
            self.assertEqual(lines, expected)
            self.assertFalse((mapper / "vendor_dlkm_b").exists())
            self.assertIn("mapped and mounted vendor_dlkm_b (erofs, ro)", diag.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
