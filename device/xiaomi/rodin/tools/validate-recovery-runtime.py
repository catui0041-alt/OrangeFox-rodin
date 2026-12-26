#!/usr/bin/env python3
"""Reject missing ELF dependencies in the merged stock + recovery runtime.

Static validation only: embedded search paths and versioned symbols do not
prove successful relocation, SELinux access, constructors, runtime dlopen,
or hardware boot. Do not treat this check as a boot certification.
"""

import argparse
from collections import deque
from functools import lru_cache
from pathlib import Path
import posixpath
import re
import stat
import struct
import subprocess
import tempfile

from vendor_ramdisk import cpio_entries

# Core executables for the current stock-init/private-runtime experiment.
# Checking their ELF closure does NOT validate imports, service definitions,
# binder nodes, TEE authentication, VINTF, startup ordering or decryption.
CORE_ENTRYPOINTS = (
    "system/bin/init", "system/bin/recovery", "system/bin/adbd",
    "system/bin/fastbootd", "system/bin/servicemanager",
    "system/bin/hwservicemanager", "system/bin/vndservicemanager",
    "system/bin/keystore2", "system/bin/logd",
)
PACKAGED_SERVICE_ENTRYPOINTS = (
    "vendor/bin/tee-supplicant",
    "vendor/bin/hw/android.hardware.security.keymint@3.0-service.mitee",
    "vendor/bin/hw/android.hardware.gatekeeper-service.mitee",
    "vendor/bin/hw/android.hardware.weaver-service.nxp",
    "vendor/bin/hw/vendor.xiaomi.hardware.secure_element-service",
    "system/bin/vendor.xiaomi.hw.touchfeature-service-recovery",
)


def platform_files(archive):
    data = Path(archive).read_bytes()
    return {name.removeprefix("./"): (mode, data[offset:offset + size])
            for name, mode, offset, size in cpio_entries(data)}


def overlay_files(files, root):
    root = Path(root)
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            data = path.readlink().as_posix().encode()
        elif stat.S_ISREG(mode):
            data = path.read_bytes()
        else:
            continue
        files[path.relative_to(root).as_posix()] = mode, data


@lru_cache(maxsize=512)
def elf_symbols(data):
    with tempfile.NamedTemporaryFile(prefix="rodin-elf-") as file:
        file.write(data)
        file.flush()
        dynamic = subprocess.check_output(["readelf", "-dW", file.name], text=True)
        symbols = subprocess.check_output(["readelf", "--dyn-syms", "-W", file.name], text=True)
    needed = re.findall(r"\(NEEDED\).*?\[(.*?)\]", dynamic)
    paths = re.findall(r"\(RUNPATH\).*?\[(.*?)\]", dynamic)
    runpath = paths[0].split(":") if paths else []
    exports, imports = set(), set()
    for line in symbols.splitlines():
        # Some readelf builds print GNU_IFUNC as three tokens instead of one.
        fields = line.replace("<OS specific>: 10", "IFUNC").split()
        if len(fields) < 8 or not fields[0].endswith(":") or not fields[0][:-1].isdigit():
            continue
        symbol = fields[7]
        if fields[6] != "UND" and fields[4] in ("GLOBAL", "WEAK") and fields[5] in ("DEFAULT", "PROTECTED"):
            exports.add(symbol.replace("@@", "@"))
            # Only the default version can satisfy an unversioned reference.
            if "@@" in symbol:
                exports.add(symbol.split("@@", 1)[0])
        elif fields[6] == "UND" and fields[4] == "GLOBAL":
            imports.add(symbol)
    return needed, exports, imports, runpath


def elf_is_static(data):
    """True when an ELF has no interpreter and no DT_NEEDED.

    Static binaries legitimately produce an empty dependency closure. Reporting
    that as a resolved graph would hide the fact that runtime behavior was never
    checked. Malformed or unsupported input returns False so the normal closure
    check still fails closed.
    """
    if not data.startswith(b"\x7fELF") or len(data) < 0x34:
        return False
    elf_class, elf_data = data[4], data[5]
    if elf_class not in (1, 2) or elf_data not in (1, 2):
        return False
    endian = "<" if elf_data == 1 else ">"
    try:
        if elf_class == 2:
            if len(data) < 0x40:
                return False
            phoff = struct.unpack_from(endian + "Q", data, 0x20)[0]
            phentsize = struct.unpack_from(endian + "H", data, 0x36)[0]
            phnum = struct.unpack_from(endian + "H", data, 0x38)[0]
            minimum_phdr = 56
        else:
            phoff = struct.unpack_from(endian + "I", data, 0x1C)[0]
            phentsize = struct.unpack_from(endian + "H", data, 0x2A)[0]
            phnum = struct.unpack_from(endian + "H", data, 0x2C)[0]
            minimum_phdr = 32
        if phentsize < minimum_phdr:
            return False
        for index in range(phnum):
            header = phoff + index * phentsize
            if header + phentsize > len(data):
                return False
            program_type = struct.unpack_from(endian + "I", data, header)[0]
            if program_type == 3:  # PT_INTERP: requires a dynamic loader.
                return False
            if program_type != 2:  # PT_DYNAMIC
                continue
            if elf_class == 2:
                offset, size = struct.unpack_from(endian + "QQ", data, header + 8)
                entry_size = 16
            else:
                offset, size = struct.unpack_from(endian + "II", data, header + 4)
                entry_size = 8
            end = min(offset + size, len(data))
            for dynamic in range(offset, end - entry_size + 1, entry_size):
                tag = struct.unpack_from(endian + ("Q" if elf_class == 2 else "I"),
                                         data, dynamic)[0]
                if tag == 1:  # DT_NEEDED: a shared library must be resolved.
                    return False
    except struct.error:
        return False
    return True


def normalize(path):
    return posixpath.normpath("/" + path.lstrip("/")).lstrip("/")


def resolve_file(files, path):
    """Resolve file/directory symlinks in the guest map, never on the host.

    A loop or a missing target must not turn into a successful empty closure.
    """
    path, seen = normalize(path), set()
    for _ in range(40):
        if path in seen:
            return None
        seen.add(path)
        parts = path.split("/")
        for index in range(len(parts)):
            prefix = "/".join(parts[:index + 1])
            mode, data = files.get(prefix, (0, b""))
            if stat.S_ISLNK(mode):
                target = data.decode()
                if not target.startswith("/"):
                    target = posixpath.join(posixpath.dirname(prefix), target)
                path = normalize(posixpath.join(target, *parts[index + 1:]))
                break
        else:
            return path if path in files else None
    return None


def check_closure(files, entry, search, parse=elf_symbols):
    pending, seen, selected = deque([entry]), set(), {}
    missing, exported, imported = set(), set(), {}
    while pending:
        requested = normalize(pending.popleft())
        path = resolve_file(files, requested)
        if path is None:
            missing.add(requested)
            continue
        if path in seen:
            continue
        seen.add(path)
        mode, data = files.get(path, (0, b""))
        if not data.startswith(b"\x7fELF"):
            missing.add(path)
            continue
        needed, exports, imports, runpath = parse(data)
        exported |= exports
        imported[path] = imports
        origin = posixpath.dirname(path)
        # No assumed LD_LIBRARY_PATH. Search the requesting ELF's embedded
        # RUNPATH, then the firmware's default namespace search directories.
        directories = [normalize(p.replace("${ORIGIN}", origin).replace("$ORIGIN", origin))
                       for p in runpath] + list(search)
        for name in needed:
            # A process does not get a second libc++/libc just because a later
            # dependency has another RUNPATH. Reuse the first DT_NEEDED name
            # selected by the breadth-first load; otherwise a union of two
            # incompatible library copies can falsely satisfy missing symbols.
            if name in selected:
                continue
            candidates = [normalize(name)] if "/" in name else [directory + "/" + name for directory in directories]
            found = next((resolved for candidate in candidates
                          if (resolved := resolve_file(files, candidate)) is not None), None)
            if found is None:
                missing.add(name)
            else:
                selected[name] = found
                pending.append(found)
    unresolved = {path: sorted(symbols - exported) for path, symbols in imported.items()
                  if symbols - exported}
    return missing, unresolved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform-cpio", required=True)
    parser.add_argument("--recovery-root", required=True)
    args = parser.parse_args()
    files = platform_files(args.platform_cpio)
    # Protect the stock runtime in this architecture, including recovery
    # second-stage init. The generic first-stage /init still needs its own audit.
    protected = ("init", "system/bin/init", "system/bin/linker64", "sepolicy",
                 "prop.default", "system/etc/init/hw/init.rc",
                 "first_stage_ramdisk/fstab.mt6899")
    root = Path(args.recovery_root)
    for name in protected:
        path = root / name
        if path.exists() or path.is_symlink():
            parser.exit(1, "error: isolated recovery still shadows " + name + "\n")
    overlay_files(files, root)
    failed = False
    entries = list(CORE_ENTRYPOINTS)
    entries += [entry for entry in PACKAGED_SERVICE_ENTRYPOINTS
                if entry in files or resolve_file(files, entry) is not None]
    for entry in entries:
        resolved = resolve_file(files, entry)
        if resolved is not None and elf_is_static(files[resolved][1]):
            print("STATIC " + entry + ": no PT_INTERP or DT_NEEDED; "
                  "dynamic dependency closure not applicable (runtime unvalidated)")
            continue
        search = (("system/lib64", "system/lib64/bootstrap", "vendor/lib64")
                  if entry == "system/bin/init" else
                  ("system/lib64",))
        missing, unresolved = check_closure(files, entry, search)
        if missing or unresolved:
            failed = True
            print("FAIL " + entry)
            for name in sorted(missing):
                print("  missing library/file: " + name)
            for name, symbols in unresolved.items():
                print("  " + name + ": missing symbols " + ", ".join(symbols))
        else:
            print("OK dynamic ELF dependency closure (not hardware boot): " + entry)
    if failed:
        parser.exit(1, "error: unresolved merged recovery runtime; do not flash\n")
    print("Static subset only: startup imports/services, VINTF, TEE and hardware remain unvalidated; do not flash")


if __name__ == "__main__":
    main()
