#!/usr/bin/env python3
"""Stage a private PBRP library runtime before removing platform-owned paths.

The stock Android 15 init still uses /system/lib64. Recovery ELF files receive
an embedded DT_RUNPATH, not an environment variable: stock SELinux transitions
set AT_SECURE, which makes bionic discard LD_LIBRARY_PATH. This is experimental.
"""

import argparse
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

RUNPATH = "/system/lib64/pbrp:/system/lib64:/vendor/lib64/hw:/vendor/lib64"
# Firmware-built blobs: the firmware's own libraries first, PBRP's only as a
# fallback for names the firmware does not carry.
VENDOR_RUNPATH = "/system/lib64:/vendor/lib64/hw:/vendor/lib64:/system/lib64/pbrp"
# The touch service also owns a private directory for its dependency libraries.
TOUCH_RUNPATH = "/system/lib64/rodin-touch:" + VENDOR_RUNPATH
TOUCH_SERVICE = "system/bin/vendor.xiaomi.hw.touchfeature-service-recovery"
# Vendor libraries that the copy rules install under system/lib64.
VENDOR_LIBRARIES = ("ese_weaver.nxp.so", "libjc_keymint_transport.nxp.so", "libteecli.so")
REQUIRED_LIBRARIES = (
    "libc.so", "libc++.so", "libcutils.so", "libfs_mgr.so",
    "libprotobuf-cpp-lite.so",
)
IMPORT = "import /init.recovery.pbrp-runtime.rc"


def patch_elf_runtime(path, runpath=RUNPATH):
    """Patch only regular AArch64 ELF files in a disposable staging root."""
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as file:
        header = file.read(20)
    if not header.startswith(b"\x7fELF"):
        return False
    machine = struct.unpack_from("<H", header, 18)[0] if len(header) >= 20 else 0
    if len(header) < 20 or header[5] != 1 or machine not in (40, 183):
        raise ValueError("unsupported recovery ELF architecture: " + str(path))
    dynamic = subprocess.check_output(["readelf", "-dW", str(path)], text=True)
    if "There is no dynamic section" in dynamic:
        # Statically linked helpers (e.g. busybox) need no library path, and
        # patchelf cannot add RUNPATH to an ELF without a dynamic section.
        return False
    if header[4] != 2 or machine != 183:
        raise ValueError("unsupported recovery ELF architecture: " + str(path))
    if "(NULL)" not in dynamic:
        raise ValueError("cannot inspect recovery ELF dynamic section: " + str(path))
    subprocess.run(["patchelf", "--set-rpath", runpath, str(path)], check=True)
    return True


def runpath_for(relative):
    """Pick the search order for one file, by its path inside the recovery root.

    The firmware-built vendor blobs and the touch service import Android 15
    runtime symbols, so they look in the firmware's /system/lib64 first and
    fall back to the private PBRP libraries only for names the firmware does
    not ship. Everything else, including recovery itself, keeps RUNPATH.
    """
    relative = Path(relative).as_posix()
    name = relative.rsplit("/", 1)[-1]
    if (relative == TOUCH_SERVICE
            or relative.startswith("system/lib64/rodin-touch/")):
        return TOUCH_RUNPATH
    if (relative.startswith(("vendor/bin/", "vendor/lib64/"))
            or (relative.startswith("system/lib64/") and name in VENDOR_LIBRARIES)):
        return VENDOR_RUNPATH
    return RUNPATH


def patch_retained_runtime(root):
    """Run AFTER cleanup so no firmware-owned executable/library is changed."""
    root = Path(root)
    for name in ("init", "system/bin/init", "system/bin/linker64", "system/bin/ueventd"):
        path = root / name
        if path.exists() or path.is_symlink():
            raise ValueError("cleanup must remove the stock runtime first: " + name)
    count = 0
    for directory in ("system/bin", "system/lib64", "vendor/bin", "vendor/lib64", "sbin"):
        path = root / directory
        if path.exists():
            for file in sorted(path.rglob("*")):
                relative = file.relative_to(root).as_posix()
                count += patch_elf_runtime(file, runpath_for(relative))
    return count


def prepare(root):
    root = Path(root)
    libraries = root / "system/lib64"
    private = libraries / "pbrp"
    hardware = root / "init.recovery.hardware.rc"
    runtime = root / "init.recovery.pbrp-runtime.rc"
    if private.exists() or runtime.exists():
        raise ValueError("private PBRP runtime already exists; use a fresh staged root")
    for name in REQUIRED_LIBRARIES:
        path = libraries / name
        if not path.is_file() or path.is_symlink():
            raise ValueError("missing regular PBRP library: system/lib64/" + name)
    if not hardware.is_file() or hardware.is_symlink():
        raise ValueError("missing regular init.recovery.hardware.rc")
    for name in ("recovery", "adbd", "fastbootd"):
        path = root / "system/bin" / name
        if not path.is_file() or path.is_symlink():
            raise ValueError("missing regular recovery service: system/bin/" + name)
    modules = root / "init.recovery.rodin-modules.rc"
    if modules.exists() and not (root / "system/bin/load-touch-modules.sh").is_file():
        raise ValueError("module service has no load-touch-modules.sh")

    # Snapshot before creating pbrp/ inside the source directory; copying the
    # source straight into its own child would recursively copy that child.
    with tempfile.TemporaryDirectory(prefix="rodin-runtime-") as work:
        snapshot = Path(work) / "lib64"
        shutil.copytree(libraries, snapshot, symlinks=True)
        for path in snapshot.rglob("*"):
            if not path.is_symlink():
                continue
            target = path.readlink().as_posix()
            if target.startswith("/system/lib64/"):
                path.unlink()
                path.symlink_to("/system/lib64/pbrp/" + target[len("/system/lib64/"):])
        shutil.copytree(snapshot, private, symlinks=True)

    # No linker environment overrides: SELinux may strip them at exec. The
    # embedded RUNPATH is applied after cleanup, including helper executables.
    lines = ["# Generated private recovery runtime; stock init stays untouched.", ""]
    if modules.is_file():
        lines += ["import /init.recovery.rodin-modules.rc", ""]
    for name, command, label in (
        ("recovery", "/system/bin/recovery", "recovery"),
        ("adbd", "/system/bin/adbd --root_seclabel=u:r:su:s0 --device_banner=recovery", "adbd"),
        ("fastbootd", "/system/bin/fastbootd", "fastbootd"),
    ):
        lines += ["service " + name + " " + command, "    override", "    user root",
                  "    seclabel u:r:" + label + ":s0"]
        if name == "recovery":
            lines.append("    socket recovery stream 422 system system")
        elif name == "adbd":
            lines += ["    disabled", "    socket adbd stream 660 system system"]
        else:
            lines += ["    disabled", "    group system"]
        lines.append("")
    lines += ["on boot", "    setprop sys.usb.config adb"]
    # Do not start the unverified module service. The retained Global SCP and
    # touch modules still use the firmware-dependent SCP path; logging an
    # insmod error would not prevent a kernel panic inside module initialization.
    lines.append("")
    runtime.write_text("\n".join(lines))
    with hardware.open("a") as file:
        file.write("\n" + IMPORT + "\n")
    return private


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--patch-retained", action="store_true",
                        help="embed RUNPATH after platform-owned paths are removed")
    parser.add_argument("root", help="fresh staging copy of recovery/root")
    args = parser.parse_args()
    try:
        if args.patch_retained:
            count = patch_retained_runtime(args.root)
            print("embedded private RUNPATH in " + str(count) + " recovery ELF files")
            return
        private = prepare(args.root)
    except ValueError as error:
        parser.exit(1, "error: " + str(error) + "\n")
    print("private PBRP libraries staged at " + str(private))


if __name__ == "__main__":
    main()
