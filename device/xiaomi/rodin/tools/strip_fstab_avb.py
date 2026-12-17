#!/usr/bin/env python3
"""Strip first-stage AVB mount flags from a platform ramdisk CPIO archive.

Used exclusively when assembling the AVB-DISABLED vendor_boot variants.
The committed stock platform ramdisk stays immutable; this helper rewrites
only first-stage fstab file(s) in a disposable CPIO copy so all kernel modules
(244 on OS3, 247 on OS4), mi_ext, overlay mounts, and file permissions remain
byte-for-byte intact.

HyperOS stores the first-stage table at `first_stage_ramdisk/fstab.mt6899`;
AOSP stores it at `first_stage_ramdisk/system/etc/fstab.mt6899`. With no
--target the helper discovers every `first_stage_ramdisk/.../fstab.*` regular
file in the archive.
"""

from __future__ import annotations

import argparse
import re
import sys

CPIO_MAGICS = (b"070701", b"070702")
FSTAB_TARGET = "first_stage_ramdisk/fstab.mt6899"
AOSP_FSTAB_TARGET = "first_stage_ramdisk/system/etc/fstab.mt6899"
FSTAB_RE = re.compile(r"^first_stage_ramdisk/(?:.+/)?fstab\.[^/]+$")


def align4(n: int) -> int:
    return (n + 3) & ~3


def strip_avb_flags_from_fstab(text: str) -> tuple[str, int]:
    """Remove only avb / avb=* / avb_keys=* tokens from fs_mgr_flags column."""
    removed = 0
    out_lines: list[str] = []
    for raw_line in text.splitlines(keepends=True):
        stripped = raw_line.lstrip()
        if not stripped or stripped.startswith("#"):
            out_lines.append(raw_line)
            continue
        newline = ""
        body = raw_line
        if body.endswith("\r\n"):
            newline, body = "\r\n", body[:-2]
        elif body.endswith("\n"):
            newline, body = "\n", body[:-1]

        # Split preserving leading whitespace and separators between the 5 fields.
        parts = re.split(r"(\s+)", body.strip())
        # Non-whitespace tokens are at even indices: 0=src, 2=mnt, 4=type, 6=mnt_flags, 8=fsmgr_flags
        if len(parts) < 9:
            out_lines.append(raw_line)
            continue

        fsmgr = parts[8]
        flags = [f for f in fsmgr.split(",") if f]
        kept: list[str] = []
        for flag in flags:
            if flag == "avb" or flag.startswith("avb=") or flag.startswith("avb_keys="):
                removed += 1
            else:
                kept.append(flag)
        parts[8] = ",".join(kept) if kept else "defaults"
        lead_ws = body[: len(body) - len(body.lstrip())]
        out_lines.append(lead_ws + "".join(parts) + newline)
    return "".join(out_lines), removed


def rewrite_cpio_strip_avb(
    cpio_data: bytes, target: str | None = None
) -> tuple[bytes, int]:
    """Return a rewritten newc/crc CPIO archive with AVB flags removed.

    When target is None, every first_stage_ramdisk fstab file is rewritten.
    """
    out = bytearray()
    pos = 0
    total = len(cpio_data)
    matched: list[str] = []
    removed_total = 0

    while pos + 110 <= total:
        magic = cpio_data[pos : pos + 6]
        if magic not in CPIO_MAGICS:
            raise ValueError(f"invalid CPIO magic at offset {pos}: {magic!r}")
        header = cpio_data[pos : pos + 110]
        mode = int(header[14:22], 16)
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
            out.extend(cpio_data[pos:next_pos])
            # Preserve any trailing 512-byte NUL padding after trailer.
            if next_pos < total:
                out.extend(cpio_data[next_pos:])
            break

        norm = name.removeprefix("./")
        is_regular = (mode & 0o170000) == 0o100000
        if target is None:
            is_target = is_regular and bool(FSTAB_RE.match(norm))
        else:
            is_target = norm == target
        if is_target:
            matched.append(norm)
            new_text, removed = strip_avb_flags_from_fstab(payload.decode("utf-8"))
            removed_total += removed
            new_payload = new_text.encode("utf-8")
            new_check = (sum(new_payload) & 0xFFFFFFFF) if magic == b"070702" else 0
            new_header = (
                header[:54]
                + f"{len(new_payload):08x}".encode("ascii")
                + header[62:102]
                + f"{new_check:08x}".encode("ascii")
            )
            assert len(new_header) == 110
            out.extend(new_header)
            out.extend(raw_name)
            out.extend(b"\x00" * (align4(110 + namesize) - (110 + namesize)))
            out.extend(new_payload)
            out.extend(b"\x00" * (align4(len(new_payload)) - len(new_payload)))
        else:
            out.extend(cpio_data[pos:next_pos])

        pos = next_pos

    if not matched:
        wanted = target or "any first_stage_ramdisk fstab.* file"
        raise ValueError(f"CPIO archive does not contain {wanted!r}")
    if removed_total <= 0:
        raise ValueError(f"no avb/avb_keys flags found in {', '.join(matched)}")
    return bytes(out), removed_total


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input_cpio", help="Path to uncompressed platform CPIO")
    ap.add_argument("output_cpio", help="Path to write AVB-stripped platform CPIO")
    ap.add_argument("--target", default=None,
                    help="Explicit fstab path inside CPIO (default: auto-discover "
                         "first_stage_ramdisk fstab files)")
    args = ap.parse_args(argv)

    data = open(args.input_cpio, "rb").read()
    rewritten, removed = rewrite_cpio_strip_avb(data, target=args.target)
    with open(args.output_cpio, "wb") as fh:
        fh.write(rewritten)
    print(f"stripped {removed} first-stage AVB flag(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
