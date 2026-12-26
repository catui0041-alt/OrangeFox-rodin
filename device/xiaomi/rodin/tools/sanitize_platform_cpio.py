#!/usr/bin/env python3
"""Sanitize a disposable stock platform CPIO for OrangeFox recovery on rodin.

The stock HyperOS 3 and 4 platform ramdisks (Global and China) ship both the
first-stage normal-boot environment (244 OS3 / 247 OS4 kernel modules,
fstab.mt6899, first-stage init, linker, firmware, BootControl) AND a complete
stock MIUI recovery userspace (`system/etc/init/hw/init.rc`,
`miui.factoryreset.rc`, duplicate recovery binaries, and misplaced
`type="device"` VINTF manifests under `/system`).

Because Android's second-stage `init` prefers `/system/etc/init/hw/init.rc` over
OrangeFox's `/init.rc`, and because `type="device"` VINTF fragments under
`/system/etc/vintf/manifest/` break `hwservicemanager` / `keystore2`, this helper:
  1. Relocates `system/etc/vintf/manifest/android.hardware.boot-service.mtk.xml`
     to `vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml`.
  2. Drops only the verified duplicate stock-recovery payload while preserving
     every normal-boot component, every kernel module (count pinned per
     profile: 244 for OS3, 247 for OS4), `fstab.mt6899`, `mi_ext`, and
     MediaTek's AIDL BootControl binary (`libmtk_bsg.so`).
  3. Verifies all invariants on the output CPIO before writing it.

The committed stock `prebuilt/vendor_ramdisk00` and profile inputs are never
modified.
"""

from __future__ import annotations

import argparse
import stat
from pathlib import Path

CPIO_MAGICS = (b"070701", b"070702")

BOOT_MANIFEST_SRC = "system/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"
BOOT_MANIFEST_DST = "vendor/etc/vintf/manifest/android.hardware.boot-service.mtk.xml"

DROP_EXACT = {
    "miui.factoryreset.rc",
    "miui.factoryreset.fstab",
    "system/etc/init/hw/init.rc",
    "system/etc/init/android.hardware.boot-service.mtk_recovery.rc",
    "system/etc/init/android.hardware.health-service.example_recovery.rc",
    "system/etc/init/logd.rc",
    "system/etc/init/recovery-persist.rc",
    "system/etc/init/recovery-refresh.rc",
    "system/etc/init/servicemanager.recovery.rc",
    "system/etc/recovery.fstab",
    "system/etc/security/otacerts.zip",
    "system/etc/vintf/manifest/android.hardware.health-service.example.xml",
    "system/bin/adbd",
    "system/bin/fastbootd",
    "system/bin/logcat",
    "system/bin/logd",
    "system/bin/recovery",
    "system/bin/servicemanager",
    "system/bin/sh",
    "system/bin/toolbox",
    "system/bin/toybox",
    "system/bin/update_engine_sideload",
    "system/bin/hw/android.hardware.health-service.example_recovery",
    "system/lib64/librecovery_ui.so",
}

DROP_PREFIXES = ("res/",)

REQUIRED_PRESERVED = (
    "system/bin/init",
    "system/bin/linker64",
    "system/lib64/libc.so",
    "system/lib64/libmtk_bsg.so",
    "system/bin/hw/android.hardware.boot-service.mtk_recovery",
    "first_stage_ramdisk/fstab.mt6899",
    "lib/modules/modules.load",
)


def align4(n: int) -> int:
    return (n + 3) & ~3


def make_dir_entry(path: str, ino: int, magic: bytes = b"070701") -> bytes:
    name_bytes = path.encode("utf-8") + b"\x00"
    mode = stat.S_IFDIR | 0o755
    hdr = (
        magic
        + f"{ino:08x}"
        + f"{mode:08x}"
        + f"{0:08x}"  # uid
        + f"{0:08x}"  # gid
        + f"{2:08x}"  # nlink
        + f"{0:08x}"  # mtime
        + f"{0:08x}"  # filesize
        + f"{0:08x}"  # devmajor
        + f"{0:08x}"  # devminor
        + f"{0:08x}"  # rdevmajor
        + f"{0:08x}"  # rdevminor
        + f"{len(name_bytes):08x}"
        + f"{0:08x}"  # check
    ).encode("ascii") if isinstance(magic, str) else (
        magic
        + (
            f"{ino:08x}{mode:08x}{0:08x}{0:08x}{2:08x}{0:08x}"
            f"{0:08x}{0:08x}{0:08x}{0:08x}{0:08x}{len(name_bytes):08x}{0:08x}"
        ).encode("ascii")
    )
    out = bytearray(hdr)
    out.extend(name_bytes)
    out.extend(b"\x00" * (align4(len(out)) - len(out)))
    return bytes(out)


def rewrite_entry_name(header: bytes, new_name: str, payload: bytes) -> bytes:
    name_bytes = new_name.encode("utf-8") + b"\x00"
    magic = header[:6]
    check = (sum(payload) & 0xFFFFFFFF) if magic == b"070702" else 0
    new_header = (
        header[:54]
        + f"{len(payload):08x}".encode("ascii")
        + header[62:94]
        + f"{len(name_bytes):08x}".encode("ascii")
        + f"{check:08x}".encode("ascii")
    )
    out = bytearray(new_header)
    out.extend(name_bytes)
    out.extend(b"\x00" * (align4(len(out)) - len(out)))
    out.extend(payload)
    out.extend(b"\x00" * (align4(len(payload)) - len(payload)))
    return bytes(out)


def sanitize_platform_cpio(
    cpio_data: bytes, expected_modules: int = 244
) -> tuple[bytes, dict[str, int]]:
    if expected_modules <= 0:
        raise ValueError("expected module count must be positive")
    out = bytearray()
    pos = 0
    total = len(cpio_data)
    kept_names: set[str] = set()
    kept_payloads: dict[str, bytes] = {}
    dropped = 0
    relocated = 0
    max_ino = 0
    boot_manifest_entry: tuple[bytes, bytes] | None = None
    first_magic = b"070701"
    trailer_blob = b""

    while pos + 110 <= total:
        magic = cpio_data[pos : pos + 6]
        if magic not in CPIO_MAGICS:
            raise ValueError(f"invalid CPIO magic at offset {pos}: {magic!r}")
        if pos == 0:
            first_magic = magic
        header = cpio_data[pos : pos + 110]
        ino = int(header[6:14], 16)
        if ino > max_ino:
            max_ino = ino
        filesize = int(header[54:62], 16)
        namesize = int(header[94:102], 16)
        name_start = pos + 110
        name_end = name_start + namesize
        raw_name = cpio_data[name_start:name_end]
        name = raw_name.rstrip(b"\x00").decode("utf-8", errors="surrogateescape")
        data_start = align4(name_end)
        data_end = data_start + filesize
        next_pos = align4(data_end)
        if data_end > total:
            raise ValueError(f"truncated CPIO entry {name!r}")

        payload = cpio_data[data_start:data_end]
        if name == "TRAILER!!!":
            trailer_blob = cpio_data[pos:next_pos]
            break

        norm = name.removeprefix("./")
        if norm == BOOT_MANIFEST_SRC:
            boot_manifest_entry = (header, payload)
            relocated += 1
        elif norm in DROP_EXACT or norm == "res" or any(norm.startswith(p) for p in DROP_PREFIXES):
            dropped += 1
        else:
            out.extend(cpio_data[pos:next_pos])
            kept_names.add(norm)
            if norm.startswith("system/etc/vintf/manifest/") or norm == "first_stage_ramdisk/fstab.mt6899":
                kept_payloads[norm] = payload

        pos = next_pos

    if not trailer_blob:
        raise ValueError("CPIO archive missing TRAILER!!!")
    if boot_manifest_entry is None:
        raise ValueError(f"stock platform CPIO missing {BOOT_MANIFEST_SRC}")

    # Emit any missing parent directories for the relocated vendor VINTF manifest.
    for parent in ("vendor", "vendor/etc", "vendor/etc/vintf", "vendor/etc/vintf/manifest"):
        if parent not in kept_names:
            max_ino += 1
            out.extend(make_dir_entry(parent, max_ino, magic=first_magic))
            kept_names.add(parent)

    hdr, payload = boot_manifest_entry
    if b"<fqname>IBootControl/default</fqname>" not in payload:
        raise ValueError("relocated BootControl VINTF manifest missing IBootControl/default")
    out.extend(rewrite_entry_name(hdr, BOOT_MANIFEST_DST, payload))
    kept_names.add(BOOT_MANIFEST_DST)

    out.extend(trailer_blob)
    # Pad archive length to a 512-byte boundary (standard initramfs convention).
    rem = len(out) % 512
    if rem:
        out.extend(b"\x00" * (512 - rem))

    # Post-sanitation invariants.
    for req in REQUIRED_PRESERVED:
        if req not in kept_names:
            raise ValueError(f"sanitized platform lost required entry: {req}")
    if b"mi_ext" not in kept_payloads.get("first_stage_ramdisk/fstab.mt6899", b""):
        raise ValueError("sanitized platform fstab.mt6899 lost mi_ext")
    ko_count = sum(1 for n in kept_names if n.startswith("lib/modules/") and n.endswith(".ko"))
    if ko_count != expected_modules:
        raise ValueError(
            f"sanitized platform expected {expected_modules} modules, got {ko_count}"
        )
    for name, body in kept_payloads.items():
        if name.startswith("system/etc/vintf/manifest/") and b'type="device"' in body:
            raise ValueError(f"device VINTF fragment remains under /system: {name}")

    return bytes(out), {
        "dropped": dropped,
        "relocated": relocated,
        "modules": ko_count,
        "bytes_before": len(cpio_data),
        "bytes_after": len(out),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input_cpio", help="Uncompressed stock platform CPIO")
    ap.add_argument("output_cpio", help="Sanitized platform CPIO output path")
    ap.add_argument("--expected-modules", type=int, default=244,
                    help="Exact kernel module count the profile must preserve (244 OS3, 247 OS4)")
    args = ap.parse_args(argv)

    raw = Path(args.input_cpio).read_bytes()
    sanitized, stats = sanitize_platform_cpio(raw, expected_modules=args.expected_modules)
    Path(args.output_cpio).write_bytes(sanitized)
    saved_kib = (stats["bytes_before"] - stats["bytes_after"]) // 1024
    print(
        f"   sanitized platform: dropped {stats['dropped']} stock-recovery entries, "
        f"relocated {stats['relocated']} VINTF manifest, kept {stats['modules']} modules "
        f"(saved {saved_kib} KiB uncompressed)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
