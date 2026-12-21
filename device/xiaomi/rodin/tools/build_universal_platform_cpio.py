#!/usr/bin/env python3
"""Build a unified multi-kernel platform CPIO for Xiaomi rodin (MT6899).

Combines the verified HyperOS (6.6.118-android15-8) and AOSP 17
(6.6.143-android15-8) kernel module sets under versioned subdirectories in
`/lib/modules/<uname -r>/`, with relative `modules.dep` paths so AOSP's
`first_stage_init` + `libmodprobe` can resolve dependencies inside whichever
directory matches the running kernel.

First-stage fstab:
  HyperOS's `first_stage_ramdisk/fstab.mt6899` is a superset of AOSP 16/17
  (erofs + ext4 for every logical partition, plus `nofail` on `mi_ext` and all
  Xiaomi overlay mounts). It is emitted at BOTH:
    - `first_stage_ramdisk/fstab.mt6899` (HyperOS lookup path)
    - `first_stage_ramdisk/system/etc/fstab.mt6899` (AOSP / OSS lookup path)

Android 17's `first_stage_ramdisk/system/{bin,lib64}` (linker64/libc/fsck.f2fs)
is intentionally omitted so HyperOS/AOSP 16 `init_boot` never hits a bionic
version mismatch and the combined zstd ramdisk stays well under 62 MB.

For the `6.6.118` directory, the two `panel-o10` display modules are taken from
the AOSP 16 platform when supplied: they share the same 6.6.118 vermagic and
module layout with AOSP display patches, preventing display flicker on custom
AOSP kernels (e.g. 6.6.144-Yuki) that fall back to the alphabetically first
`/lib/modules/6.6*` directory.
"""

from __future__ import annotations

import argparse
import stat
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import vendor_ramdisk as vr  # noqa: E402

CPIO_MAGIC = b"070701"
HOS_RELEASE = "6.6.118-android15-8-gb0395fa07b32-4k"
AOSP17_RELEASE = "6.6.143-android15-8-ge6c23f621ca6-4k"
MODULE_META_FILES = (
    "modules.alias",
    "modules.dep",
    "modules.load",
    "modules.load.recovery",
    "modules.softdep",
)
FSTAB_HOS_PATH = "first_stage_ramdisk/fstab.mt6899"
FSTAB_AOSP_PATH = "first_stage_ramdisk/system/etc/fstab.mt6899"


def _align4(n: int) -> int:
    return (n + 3) & ~3


def _make_cpio_entry(name: str, mode: int, ino: int, payload: bytes = b"") -> bytes:
    name_bytes = name.encode("utf-8") + b"\x00"
    nlink = 2 if stat.S_ISDIR(mode) else 1
    header = (
        CPIO_MAGIC
        + (
            f"{ino:08x}{mode:08x}{0:08x}{0:08x}{nlink:08x}{0:08x}"
            f"{len(payload):08x}{0:08x}{0:08x}{0:08x}{0:08x}"
            f"{len(name_bytes):08x}{0:08x}"
        ).encode("ascii")
    )
    out = bytearray(header)
    out.extend(name_bytes)
    out.extend(b"\x00" * (_align4(len(out)) - len(out)))
    if payload:
        out.extend(payload)
        out.extend(b"\x00" * (_align4(len(payload)) - len(payload)))
    return bytes(out)


def rewrite_modules_dep_relative(dep_bytes: bytes) -> bytes:
    """Strip leading `/lib/modules/` prefixes so libmodprobe prepends base_path."""
    text = dep_bytes.decode("utf-8")
    out_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        if ":" not in line:
            out_lines.append(line)
            continue
        target, rest = line.split(":", 1)
        target = target.strip().removeprefix("/lib/modules/")
        deps = [tok.removeprefix("/lib/modules/") for tok in rest.split()]
        newline = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
        if deps:
            out_lines.append(f"{target}: {' '.join(deps)}{newline}")
        else:
            out_lines.append(f"{target}:{newline}")
    result = "".join(out_lines).encode("utf-8")
    if b"/lib/modules/" in result:
        raise ValueError("modules.dep still contains /lib/modules/ prefix after rewrite")
    return result


def _index_cpio(cpio_bytes: bytes) -> dict[str, bytes]:
    indexed: dict[str, bytes] = {}
    for name, mode, offset, size in vr.cpio_entries(cpio_bytes):
        if (mode & 0o170000) == 0o100000:
            indexed[name.removeprefix("./")] = cpio_bytes[offset : offset + size]
    return indexed


AOSP16_PANEL_MODULES = (
    "lib/modules/panel-o10-36-02-0b-dsc-vdo.ko",
    "lib/modules/panel-o10-42-02-0a-dsc-vdo.ko",
)


def build_universal_platform_cpio(
    hos_cpio: bytes, aosp17_cpio: bytes, aosp16_cpio: bytes | None = None
) -> tuple[bytes, dict[str, object]]:
    """Synthesize the deterministic universal multi-kernel platform CPIO."""
    hos_files = _index_cpio(hos_cpio)
    aosp17_files = _index_cpio(aosp17_cpio)
    panel_modules_source = "hos"
    if aosp16_cpio is not None:
        # Custom Android 15/16/17 kernels (e.g. 6.6.144-Yuki) do not match an
        # exact directory name, so first_stage_init sorts /lib/modules/6.6*
        # alphabetically and picks 6.6.118. Use the AOSP-patched panel-o10
        # drivers (same 6.6.118 vermagic, 11-byte .text patch) so custom AOSP
        # kernels do not load unpatched HyperOS panel modules and flicker.
        aosp16_files = _index_cpio(aosp16_cpio)
        for panel_mod in AOSP16_PANEL_MODULES:
            if panel_mod not in aosp16_files:
                raise ValueError(f"AOSP16 platform CPIO missing {panel_mod}")
            hos_files[panel_mod] = aosp16_files[panel_mod]
        panel_modules_source = "aosp16"

    if FSTAB_HOS_PATH not in hos_files:
        raise ValueError(f"HyperOS platform CPIO missing {FSTAB_HOS_PATH}")
    fstab = hos_files[FSTAB_HOS_PATH]
    for marker in (b"mi_ext", b"nofail", b"first_stage_mount"):
        if marker not in fstab:
            raise ValueError(f"superset fstab missing expected marker {marker!r}")

    out = bytearray()
    ino = 1

    dirs = (
        "first_stage_ramdisk",
        "first_stage_ramdisk/system",
        "first_stage_ramdisk/system/etc",
        "lib",
        "lib/modules",
        f"lib/modules/{HOS_RELEASE}",
        f"lib/modules/{AOSP17_RELEASE}",
    )
    for d in dirs:
        out.extend(_make_cpio_entry(d, stat.S_IFDIR | 0o755, ino))
        ino += 1

    for fstab_path in (FSTAB_HOS_PATH, FSTAB_AOSP_PATH):
        out.extend(_make_cpio_entry(fstab_path, stat.S_IFREG | 0o644, ino, fstab))
        ino += 1

    counts: dict[str, int] = {}
    for release, src_files, expected_ko in (
        (HOS_RELEASE, hos_files, 247),
        (AOSP17_RELEASE, aosp17_files, 226),
    ):
        ko_names = sorted(
            name
            for name in src_files
            if name.startswith("lib/modules/")
            and name.count("/") == 2
            and name.endswith(".ko")
        )
        if len(ko_names) != expected_ko:
            raise ValueError(
                f"{release}: expected {expected_ko} kernel modules, got {len(ko_names)}"
            )
        for src_name in ko_names:
            basename = src_name.rsplit("/", 1)[1]
            dst_name = f"lib/modules/{release}/{basename}"
            out.extend(_make_cpio_entry(dst_name, stat.S_IFREG | 0o644, ino, src_files[src_name]))
            ino += 1
        counts[release] = len(ko_names)

        for meta_name in MODULE_META_FILES:
            src_meta = f"lib/modules/{meta_name}"
            if src_meta not in src_files:
                raise ValueError(f"{release}: missing {src_meta}")
            payload = src_files[src_meta]
            if meta_name == "modules.dep":
                payload = rewrite_modules_dep_relative(payload)
            dst_meta = f"lib/modules/{release}/{meta_name}"
            out.extend(_make_cpio_entry(dst_meta, stat.S_IFREG | 0o644, ino, payload))
            ino += 1

    out.extend(_make_cpio_entry("TRAILER!!!", 0, 0))
    rem = len(out) % 512
    if rem:
        out.extend(b"\x00" * (512 - rem))
    result = bytes(out)

    # Post-build invariants on the emitted CPIO bytes.
    built = _index_cpio(result)
    if built.get(FSTAB_HOS_PATH) != built.get(FSTAB_AOSP_PATH):
        raise ValueError("dual-path fstab.mt6899 entries do not match")
    for path in built:
        if path.startswith(("first_stage_ramdisk/system/bin", "first_stage_ramdisk/system/lib64", "system/")):
            raise ValueError(f"unexpected userspace ELF entry in universal platform: {path}")
    top_level_kos = [
        p for p in built if p.startswith("lib/modules/") and p.count("/") == 2 and p.endswith(".ko")
    ]
    if top_level_kos:
        raise ValueError(f"universal platform has top-level .ko entries: {top_level_kos[:5]}")
    for release, expected_ko in ((HOS_RELEASE, 247), (AOSP17_RELEASE, 226)):
        prefix = f"lib/modules/{release}/"
        got_ko = sum(1 for p in built if p.startswith(prefix) and p.endswith(".ko"))
        if got_ko != expected_ko:
            raise ValueError(f"universal output {release}: expected {expected_ko} .ko, got {got_ko}")
        dep_key = f"{prefix}modules.dep"
        if b"/lib/modules/" in built.get(dep_key, b""):
            raise ValueError(f"{dep_key} still contains absolute /lib/modules/ prefix")

    return result, {
        "modules": sum(counts.values()),
        "counts": counts,
        "bytes": len(result),
        "entries": len(built),
        "panel_modules_source": panel_modules_source,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("hos_cpio", help="Uncompressed HyperOS platform CPIO")
    ap.add_argument("aosp17_cpio", help="Uncompressed AOSP 17 platform CPIO")
    ap.add_argument(
        "--aosp16",
        dest="aosp16_cpio",
        metavar="CPIO",
        help="Optional uncompressed AOSP 16 platform CPIO; supplies the patched panel-o10 modules",
    )
    ap.add_argument("output_cpio", help="Output universal platform CPIO path")
    args = ap.parse_args(argv)

    hos_bytes = Path(args.hos_cpio).read_bytes()
    aosp17_bytes = Path(args.aosp17_cpio).read_bytes()
    aosp16_bytes = Path(args.aosp16_cpio).read_bytes() if args.aosp16_cpio else None
    result, stats = build_universal_platform_cpio(hos_bytes, aosp17_bytes, aosp16_bytes)
    Path(args.output_cpio).write_bytes(result)
    print(
        f"built universal platform CPIO: {stats['modules']} modules "
        f"({stats['counts']}), panel modules from {stats['panel_modules_source']}, "
        f"{stats['bytes']} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
