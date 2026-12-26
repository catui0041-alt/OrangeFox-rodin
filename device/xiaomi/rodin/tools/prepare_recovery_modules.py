#!/usr/bin/env python3
"""Symbol-driven recovery-safe guard for rodin SCP/Goodix/FocalTech kernel modules.

In recovery mode on Xiaomi rodin (MT6899), the MediaTek SCP coprocessor firmware
and its `mediatek,reserve-memory-scp_share` reserved-memory region are not
initialized. Loading unmodified `scp.ko` causes an immediate NULL-pointer kernel
panic inside `scp_region_info_init()` before OrangeFox or adbd can start, and
the Goodix/FocalTech drivers invoke SCP offload helpers (`scp_tp_*`) that rely
on that absent coprocessor path.

Rather than relying on fragile hardcoded file offsets tied to a single firmware
revision, this tool parses each ELF64 relocatable module's `.symtab` section,
resolves the exact file offset of each target symbol dynamically, verifies an
expected ARM64 function prologue (`PACIASP`), and replaces only the entry with
`mov w0, #0; ret` (`00 00 80 52 c0 03 5f d6`). All exported symbols, GKI 6.6
MODVERSIONS CRCs, and AP-side SPI/TouchReport paths remain intact.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path

ELF_MAGIC = b"\x7fELF"
ELFCLASS64 = 2
ELFDATA2LSB = 1
EM_AARCH64 = 183
SHT_SYMTAB = 2

ARM64_PACIASP = bytes.fromhex("3f2303d5")
ARM64_RET_ZERO = bytes.fromhex("00008052c0035fd6")  # mov w0, #0 ; ret

MODULE_TARGETS: dict[str, tuple[str, ...]] = {
    "scp.ko": ("init_module",),
    "goodix_core_rodin.ko": (
        "scp_tp_get_reserve_mem",
        "scp_tp_ipi_send",
        "scp_tp_sendparam",
        "scp_tp_init",
        "scp_tp_exit",
        "scp_tp_switch",
    ),
    "focaltech_touch_rodin.ko": (
        "scp_tp_get_reserve_mem",
        "scp_tp_ipi_send",
        "scp_tp_sendparam",
        "scp_tp_init",
        "scp_tp_exit",
        "scp_tp_switch",
    ),
}


def find_elf64_symbol_file_offsets(blob: bytes, wanted: set[str]) -> dict[str, int]:
    """Resolve ELF64 symbol names to file offsets using SHT_SYMTAB."""
    if len(blob) < 64 or blob[:4] != ELF_MAGIC:
        raise ValueError("not an ELF binary")
    if blob[4] != ELFCLASS64 or blob[5] != ELFDATA2LSB:
        raise ValueError("expected 64-bit little-endian ELF")
    e_machine = struct.unpack_from("<H", blob, 18)[0]
    if e_machine != EM_AARCH64:
        raise ValueError(f"expected AArch64 ELF (183), got {e_machine}")

    e_shoff = struct.unpack_from("<Q", blob, 40)[0]
    e_shentsize, e_shnum = struct.unpack_from("<HH", blob, 58)
    if e_shoff == 0 or e_shnum == 0:
        raise ValueError("ELF has no section header table")

    sections: list[tuple[int, int, int, int, int]] = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_type = struct.unpack_from("<I", blob, off + 4)[0]
        sh_offset, sh_size = struct.unpack_from("<QQ", blob, off + 24)
        sh_link = struct.unpack_from("<I", blob, off + 40)[0]
        sh_entsize = struct.unpack_from("<Q", blob, off + 56)[0]
        sections.append((sh_type, sh_offset, sh_size, sh_link, sh_entsize))

    resolved: dict[str, int] = {}
    for sh_type, sh_offset, sh_size, sh_link, sh_entsize in sections:
        if sh_type != SHT_SYMTAB or sh_entsize < 24:
            continue
        str_off, str_size = sections[sh_link][1], sections[sh_link][2]
        strtab = blob[str_off : str_off + str_size]
        count = sh_size // sh_entsize
        for idx in range(count):
            sym_off = sh_offset + idx * sh_entsize
            st_name, st_info, _st_other, st_shndx, st_value, st_size = struct.unpack_from(
                "<IBBHQQ", blob, sym_off
            )
            if st_name >= len(strtab):
                continue
            nul = strtab.find(b"\x00", st_name)
            name = strtab[st_name : nul if nul != -1 else len(strtab)].decode("ascii", errors="ignore")
            if name not in wanted:
                continue
            if st_shndx == 0 or st_shndx >= len(sections):
                raise ValueError(f"symbol {name!r} has invalid section index {st_shndx}")
            if st_size < len(ARM64_RET_ZERO):
                raise ValueError(f"symbol {name!r} is too small ({st_size} bytes)")
            sec_file_off = sections[st_shndx][1]
            resolved[name] = sec_file_off + st_value
    return resolved


def guard_module_bytes(
    blob: bytes, filename: str, symbols: tuple[str, ...]
) -> tuple[bytes, list[str]]:
    """Return a guarded copy of a relocatable module payload plus notes."""
    data = bytearray(blob)
    offsets = find_elf64_symbol_file_offsets(bytes(data), set(symbols))
    missing = [s for s in symbols if s not in offsets]
    if missing:
        raise ValueError(f"{filename}: missing expected ELF symbol(s): {', '.join(missing)}")

    notes: list[str] = []
    for sym in symbols:
        foff = offsets[sym]
        cur = bytes(data[foff : foff + len(ARM64_RET_ZERO)])
        if cur == ARM64_RET_ZERO:
            notes.append(f"{filename}:{sym}@0x{foff:x} (already guarded)")
            continue
        if cur[:4] != ARM64_PACIASP:
            raise ValueError(
                f"{filename}:{sym}@0x{foff:x}: unexpected prologue {cur.hex()} "
                f"(expected ARM64 PACIASP {ARM64_PACIASP.hex()})"
            )
        data[foff : foff + len(ARM64_RET_ZERO)] = ARM64_RET_ZERO
        notes.append(f"{filename}:{sym}@0x{foff:x} -> mov w0,#0; ret")

    return bytes(data), notes


def guard_module(path: Path, symbols: tuple[str, ...]) -> list[str]:
    """Patch target functions in a disposable .ko copy to safely return 0."""
    data, notes = guard_module_bytes(path.read_bytes(), path.name, symbols)
    path.write_bytes(data)
    return notes


def prepare_directory(module_dir: Path) -> list[str]:
    summary: list[str] = []
    for filename, symbols in MODULE_TARGETS.items():
        mod_path = module_dir / filename
        if not mod_path.is_file():
            continue
        summary.extend(guard_module(mod_path, symbols))
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("module_dir", help="Disposable recovery lib/modules directory to prepare")
    args = ap.parse_args(argv)

    mod_dir = Path(args.module_dir)
    if not mod_dir.is_dir():
        raise SystemExit(f"error: module directory does not exist: {mod_dir}")
    notes = prepare_directory(mod_dir)
    for line in notes:
        print(f"   guarded {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
