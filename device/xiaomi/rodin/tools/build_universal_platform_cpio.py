#!/usr/bin/env python3
"""Build a unified multi-kernel platform CPIO for Xiaomi rodin (MT6899).

Combines the verified HyperOS (6.6.118-android15-8), rexprjkt OSS 16.2
(6.6.89-android15-8), shared AOSP 17 / rexprjkt OSS 17.0 and LineageOS 24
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
version mismatch and the combined zstd ramdisk stays under 62 MB.

For the `6.6.118` directory, the two `panel-o10` display modules are taken from
the AOSP 16 platform when supplied: they share the same 6.6.118 vermagic and
module layout with AOSP display patches. This release-specific directory is
only selected by an exact `uname -r` match: patch-orangefox-recovery.py changes
first_stage_init so it is no longer used as a major.minor fallback for another
custom kernel (such as 6.6.144-Yuki or 6.6.165-Quantum).

OSS support is explicit:
  * rexprjkt OSS 16.2 supplies its own `6.6.89` directory (248 modules, with
    the four stale 6.6.77 entries replaced by their 6.6.89 vendor_dlkm copies)
    and its two first-stage load lists. The recovery-sensitive SCP/touch copies
    are guarded in the platform image by ELF symbol, matching the recovery
    fragment's existing guards, so recovery-mode first-stage loading cannot
    enter the absent SCP path.
  * rexprjkt OSS 17.0 shares the `6.6.143` release directory with AOSP 17
    because both kernels report the same vermagic. The 225 modules common to
    AOSP 17 and OSS 17 come from OSS 17; AOSP 17's `xm_power.ko` is retained
    (its MODVERSIONS symbols/CRCs match OSS 17's exports and OSS 17's own load
    lists are subsets of the AOSP 17 lists).  Kernel module dependency metadata
    is synthesized deterministically from ELF symbol provider/consumer sets and
    `.modinfo` aliases/softdeps for both OSS-aware directories.
  * LineageOS 24.0 ships its own `6.6.143` release directory
    (`6.6.143-android15-8-ge73c6b29af13-4k`) because first_stage_init selects
    the exact `uname -r` directory and the vermagic differs from AOSP/OSS 17.
    All 225 Lineage modules are byte-preserved and its stock load lists,
    aliases and softdeps are kept; only modules.dep prefixes are rewritten to
    relative paths.  Lineage's first-stage userspace files (linker64, libc,
    fsck and its shorter fstab) are intentionally not copied into the output.

Module entries are interleaved by basename across the release directories;
this keeps the zstd-compressed platform ramdisk comfortably below the combined
platform + recovery budget.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import stat
import struct
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import prepare_recovery_modules as prm  # noqa: E402
import vendor_ramdisk as vr  # noqa: E402

CPIO_MAGIC = b"070701"
HOS_RELEASE = "6.6.118-android15-8-gb0395fa07b32-4k"
OSS16_RELEASE = "6.6.89-android15-8-g03fb7c87b0b5-4k"
# Do NOT zero-pad 89 -> 089: unpatched stock init_boot first_stage_init uses
# ASCII std::sort, where "6.6.089" sorts before "6.6.118" and causes 6.6.118
# ROMs (HyperOS 4.0.2.0 Global, etc.) to load 244 wrong 6.6.89 modules and
# bootloop on GPU/SurfaceFlinger. Keeping the real "6.6.89" name puts 6.6.118
# first for normal boot while keeping exact-match 6.6.89 intact.
OSS16_DIR = OSS16_RELEASE
AOSP17_RELEASE = "6.6.143-android15-8-ge6c23f621ca6-4k"
LINEAGE_RELEASE = "6.6.143-android15-8-ge73c6b29af13-4k"
HALCYON_RELEASE = "6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c"
INFI66165_RELEASE = "6.6.165-android15-8-g1a2f0b4d91f7-4k"
REDPANDA618_RELEASE = "6.18.68-RedPanda-g7c2409b19378-4k"
A17_XM_POWER_VERMAGIC = "6.6.162-android15-8-g824580839cbc-dirty-4k"
RELEASES = (
    HOS_RELEASE,
    OSS16_RELEASE,
    AOSP17_RELEASE,
    LINEAGE_RELEASE,
    HALCYON_RELEASE,
    INFI66165_RELEASE,
    REDPANDA618_RELEASE,
)
RELEASE_DIRS = {
    HOS_RELEASE: HOS_RELEASE,
    OSS16_RELEASE: OSS16_DIR,
    AOSP17_RELEASE: AOSP17_RELEASE,
    LINEAGE_RELEASE: LINEAGE_RELEASE,
    HALCYON_RELEASE: HALCYON_RELEASE,
    INFI66165_RELEASE: INFI66165_RELEASE,
    REDPANDA618_RELEASE: REDPANDA618_RELEASE,
}
VERMAGIC_RE = re.compile(rb"vermagic=([^\x00\n ]+)")
MODULE_META_FILES = (
    "modules.alias",
    "modules.dep",
    "modules.load",
    "modules.load.recovery",
    "modules.softdep",
)
FSTAB_HOS_PATH = "first_stage_ramdisk/fstab.mt6899"
FSTAB_AOSP_PATH = "first_stage_ramdisk/system/etc/fstab.mt6899"

ELF_MAGIC = b"\x7fELF"
ELFCLASS64 = 2
ELFDATA2LSB = 1
EM_AARCH64 = 183
SHT_SYMTAB = 2
SHT_NOBITS = 8


@dataclass(frozen=True)
class _ElfSection:
    name: str
    sh_type: int
    offset: int
    size: int
    link: int
    entsize: int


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


def _extract_modules(files: dict[str, bytes], label: str, expected: int) -> dict[str, bytes]:
    modules: dict[str, bytes] = {}
    for name, payload in files.items():
        if not (name.startswith("lib/modules/") and name.count("/") == 2 and name.endswith(".ko")):
            continue
        basename = name.rsplit("/", 1)[1]
        if basename in modules:
            raise ValueError(f"{label}: duplicate module path {name}")
        modules[basename] = payload
    if len(modules) != expected:
        raise ValueError(f"{label}: expected {expected} kernel modules, got {len(modules)}")
    canonical: dict[str, str] = {}
    for basename in modules:
        key = _canonical_module_name(basename)
        if key in canonical:
            raise ValueError(
                f"{label}: modules {canonical[key]} and {basename} share canonical name {key}"
            )
        canonical[key] = basename
    return modules


def _canonical_module_name(name: str) -> str:
    """Mirror libmodprobe MakeCanonical(): basename, strip .ko, '-' -> '_'."""
    base = name.rsplit("/", 1)[-1]
    if base.endswith(".ko"):
        base = base[: -len(".ko")]
    return base.replace("-", "_")


def _cstring(table: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(table):
        raise ValueError(f"ELF string table offset {offset} out of range")
    end = table.find(b"\x00", offset)
    if end == -1:
        end = len(table)
    return table[offset:end].decode("utf-8", "replace")


def _elf64_section_list(blob: bytes, label: str) -> list[_ElfSection]:
    if len(blob) < 64 or blob[:4] != ELF_MAGIC:
        raise ValueError(f"{label}: not an ELF file")
    if blob[4] != ELFCLASS64 or blob[5] != ELFDATA2LSB:
        raise ValueError(f"{label}: expected 64-bit little-endian ELF")
    machine = struct.unpack_from("<H", blob, 18)[0]
    if machine != EM_AARCH64:
        raise ValueError(f"{label}: expected AArch64 ELF (183), got {machine}")
    e_shoff = struct.unpack_from("<Q", blob, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", blob, 58)
    if e_shoff == 0 or e_shnum == 0 or e_shentsize < 64:
        raise ValueError(f"{label}: missing or malformed ELF section headers")
    if e_shstrndx >= e_shnum:
        raise ValueError(f"{label}: invalid ELF section-name table index {e_shstrndx}")

    raw: list[tuple[int, int, int, int, int, int]] = []
    for idx in range(e_shnum):
        off = e_shoff + idx * e_shentsize
        if off + 64 > len(blob):
            raise ValueError(f"{label}: truncated ELF section header {idx}")
        sh_name = struct.unpack_from("<I", blob, off)[0]
        sh_type = struct.unpack_from("<I", blob, off + 4)[0]
        sh_offset, sh_size = struct.unpack_from("<QQ", blob, off + 24)
        sh_link = struct.unpack_from("<I", blob, off + 40)[0]
        sh_entsize = struct.unpack_from("<Q", blob, off + 56)[0]
        raw.append((sh_name, sh_type, sh_offset, sh_size, sh_link, sh_entsize))

    str_hdr = raw[e_shstrndx]
    if str_hdr[2] + str_hdr[3] > len(blob):
        raise ValueError(f"{label}: truncated ELF section-name table")
    strtab = blob[str_hdr[2] : str_hdr[2] + str_hdr[3]]
    sections: list[_ElfSection] = []
    for sh_name, sh_type, sh_offset, sh_size, sh_link, sh_entsize in raw:
        name = _cstring(strtab, sh_name)
        # SHT_NOBITS (.bss and similar) occupies no file bytes.
        if sh_type != SHT_NOBITS and sh_offset + sh_size > len(blob):
            raise ValueError(f"{label}: ELF section {name!r} extends past end of file")
        sections.append(_ElfSection(name, sh_type, sh_offset, sh_size, sh_link, sh_entsize))
    return sections


def _elf64_sections(blob: bytes, label: str) -> dict[str, _ElfSection]:
    return {section.name: section for section in _elf64_section_list(blob, label)}


def _elf_symbols(blob: bytes, label: str) -> tuple[set[str], set[str]]:
    """Return (undefined symbols, exported ksymtab symbols) of a kernel module."""
    ordered_sections = _elf64_section_list(blob, label)
    symtab = next((s for s in ordered_sections if s.name == ".symtab"), None)
    if symtab is None or symtab.sh_type != SHT_SYMTAB:
        raise ValueError(f"{label}: ELF .symtab is missing")
    if symtab.entsize < 24 or symtab.link >= len(ordered_sections):
        raise ValueError(f"{label}: malformed ELF .symtab")
    strsec = ordered_sections[symtab.link]
    if strsec.offset + strsec.size > len(blob):
        raise ValueError(f"{label}: truncated ELF symbol string table")
    strtab = blob[strsec.offset : strsec.offset + strsec.size]

    undefined: set[str] = set()
    exported: set[str] = set()
    for off in range(symtab.offset, symtab.offset + symtab.size, symtab.entsize):
        if off + 24 > len(blob):
            raise ValueError(f"{label}: truncated ELF symbol entry")
        st_name, _st_info, _st_other, st_shndx, _st_value, _st_size = struct.unpack_from(
            "<IBBHQQ", blob, off
        )
        name = _cstring(strtab, st_name)
        if not name:
            continue
        if st_shndx == 0:
            undefined.add(name)
            continue
        if name.startswith("__ksymtab_"):
            symbol = name[len("__ksymtab_") :]
            if symbol.startswith("gpl_future_"):
                symbol = symbol[len("gpl_future_") :]
            elif symbol.startswith("gpl_"):
                symbol = symbol[len("gpl_") :]
            if symbol:
                exported.add(symbol)
    return undefined, exported


def _modinfo_entries(blob: bytes, label: str) -> list[tuple[str, str]]:
    sections = _elf64_sections(blob, label)
    modinfo = sections.get(".modinfo")
    if modinfo is None:
        raise ValueError(f"{label}: ELF .modinfo section is missing")
    entries: list[tuple[str, str]] = []
    for entry in blob[modinfo.offset : modinfo.offset + modinfo.size].split(b"\x00"):
        if b"=" not in entry:
            continue
        key, value = entry.split(b"=", 1)
        try:
            entries.append((key.decode("utf-8"), value.decode("utf-8")))
        except UnicodeDecodeError as exc:
            raise ValueError(f"{label}: invalid UTF-8 in .modinfo: {exc}") from exc
    return entries


def _module_dependency_graph(
    modules: dict[str, bytes],
) -> tuple[dict[str, set[str]], dict[str, list[tuple[str, str]]]]:
    parsed: dict[str, tuple[set[str], set[str], list[tuple[str, str]]]] = {}
    providers: dict[str, str] = {}
    for basename in sorted(modules):
        undefined, exported = _elf_symbols(modules[basename], basename)
        modinfo = _modinfo_entries(modules[basename], basename)
        parsed[basename] = (undefined, exported, modinfo)
        for symbol in exported:
            previous = providers.get(symbol)
            if previous is not None and previous != basename:
                raise ValueError(
                    f"symbol {symbol!r} is exported by both {previous} and {basename}"
                )
            providers[symbol] = basename

    direct: dict[str, set[str]] = {}
    for basename, (undefined, _exported, _modinfo) in parsed.items():
        deps = {
            providers[symbol]
            for symbol in undefined
            if symbol in providers and providers[symbol] != basename
        }
        direct[basename] = deps
    return direct, {name: parsed[name][2] for name in parsed}


def _dependency_load_order(direct: dict[str, set[str]], root: str) -> list[str]:
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(module: str) -> None:
        current = state.get(module, 0)
        if current == 1:
            raise ValueError(f"kernel module dependency cycle involving {module}")
        if current == 2:
            return
        state[module] = 1
        for dep in sorted(direct[module]):
            visit(dep)
        state[module] = 2
        order.append(module)

    for dep in sorted(direct[root]):
        visit(dep)
    return order


def synthesize_module_metadata(modules: dict[str, bytes]) -> dict[str, bytes]:
    """Generate `modules.dep`, `modules.alias` and `modules.softdep` for modules.

    Dependencies come from ELF exported/undefined symbol markers (matching the
    transitive closure AOSP's stock depmod files encode), not from `.modinfo
    depends=` (which omits providers for some upstream modules).  Alias and
    softdep entries mirror `.modinfo` exactly; module fields use libmodprobe's
    canonical names (`-` -> `_`, no `.ko`).
    """
    direct, modinfos = _module_dependency_graph(modules)
    dep_lines: list[str] = []
    for basename in sorted(modules):
        load_order = _dependency_load_order(direct, basename)
        # libmodprobe walks a modules.dep line's dependencies in reverse order.
        tokens = list(reversed(load_order))
        if tokens:
            dep_lines.append(f"{basename}: {' '.join(tokens)}")
        else:
            dep_lines.append(f"{basename}:")

    alias_lines: list[str] = []
    softdep_lines: list[str] = []
    for basename in sorted(modules):
        canonical = _canonical_module_name(basename)
        for key, value in modinfos[basename]:
            if key == "alias":
                alias_lines.append(f"alias {value} {canonical}")
            elif key == "softdep":
                softdep_lines.append(f"softdep {canonical} {value}")

    alias_lines.sort()
    softdep_lines.sort()
    alias_payload = "# Aliases extracted from modules themselves.\n"
    if alias_lines:
        alias_payload += "\n".join(alias_lines) + "\n"
    softdep_payload = "# Soft dependencies extracted from modules themselves.\n"
    if softdep_lines:
        softdep_payload += "\n".join(softdep_lines) + "\n"
    dep_payload = "\n".join(dep_lines) + "\n"
    if "/lib/modules/" in dep_payload:
        raise ValueError("generated modules.dep contains an absolute /lib/modules/ path")
    return {
        "modules.alias": alias_payload.encode("utf-8"),
        "modules.dep": dep_payload.encode("utf-8"),
        "modules.softdep": softdep_payload.encode("utf-8"),
    }


def _load_list_names(payload: bytes, label: str) -> list[str]:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{label}: invalid UTF-8 in module load list: {exc}") from exc
    names: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        names.append(line.split()[0])
    return names


def _validate_load_list(payload: bytes, label: str, modules: dict[str, bytes]) -> list[str]:
    names = _load_list_names(payload, label)
    known = {_canonical_module_name(name) for name in modules}
    missing = sorted({name for name in names if _canonical_module_name(name) not in known})
    if missing:
        raise ValueError(f"{label}: load list references missing module(s): {', '.join(missing[:8])}")
    if not names:
        raise ValueError(f"{label}: load list is empty")
    return names


def _validate_module_vermagics(
    modules: dict[str, bytes], expected: dict[str, int], label: str
) -> None:
    counts: dict[str, int] = {}
    for name, payload in modules.items():
        match = VERMAGIC_RE.search(payload)
        if not match:
            raise ValueError(f"{label}: module {name} has no vermagic")
        vermagic = match.group(1).decode("utf-8", "replace")
        counts[vermagic] = counts.get(vermagic, 0) + 1
    if counts != expected:
        raise ValueError(f"{label}: vermagic distribution {counts} != {expected}")


def _validate_metadata(modules: dict[str, bytes], metadata: dict[str, bytes], label: str) -> None:
    known = {_canonical_module_name(name) for name in modules}
    seen: set[str] = set()
    for line in metadata["modules.dep"].decode("utf-8").splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise ValueError(f"{label}: malformed modules.dep line {line!r}")
        target, rest = line.split(":", 1)
        target = target.strip()
        canonical = _canonical_module_name(target)
        if canonical in seen:
            raise ValueError(f"{label}: duplicate modules.dep target {target}")
        seen.add(canonical)
        for token in rest.split():
            if _canonical_module_name(token) not in known:
                raise ValueError(f"{label}: modules.dep references unknown module {token}")
    missing = sorted(known - seen)
    if missing:
        raise ValueError(f"{label}: modules.dep is missing entries for {missing[:8]}")
    extra = sorted(seen - known)
    if extra:
        raise ValueError(f"{label}: modules.dep has unexpected targets {extra[:8]}")


def build_universal_platform_cpio(
    hos_cpio: bytes,
    aosp17_cpio: bytes,
    aosp16_cpio: bytes | None = None,
    oss16_cpio: bytes | None = None,
    oss17_cpio: bytes | None = None,
    lineage24_cpio: bytes | None = None,
    halcyon_cpio: bytes | None = None,
    infi66165_cpio: bytes | None = None,
    redpanda618_cpio: bytes | None = None,
) -> tuple[bytes, dict[str, object]]:
    """Synthesize the deterministic universal multi-kernel platform CPIO."""
    if (
        oss16_cpio is None
        or oss17_cpio is None
        or lineage24_cpio is None
        or halcyon_cpio is None
        or infi66165_cpio is None
        or redpanda618_cpio is None
    ):
        raise ValueError(
            "universal platform requires oss16, oss17, lineage24, halcyon, "
            "infi66165 and redpanda618 module sources"
        )
    hos_files = _index_cpio(hos_cpio)
    aosp17_files = _index_cpio(aosp17_cpio)
    oss16_files = _index_cpio(oss16_cpio)
    oss17_files = _index_cpio(oss17_cpio)
    lineage24_files = _index_cpio(lineage24_cpio)
    halcyon_files = _index_cpio(halcyon_cpio)
    infi66165_files = _index_cpio(infi66165_cpio)
    redpanda618_files = _index_cpio(redpanda618_cpio)

    panel_modules_source = "hos"
    if aosp16_cpio is not None:
        # Keep the AOSP-patched panel-o10 drivers (same 6.6.118 vermagic,
        # 11-byte .text patch) in the 6.6.118 directory. Only an exact
        # uname -r match selects this directory: patch_first_stage_modules()
        # prevents first_stage_init from using it as a major.minor fallback
        # for custom kernels such as 6.6.144-Yuki or 6.6.165-Quantum.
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

    hos_modules = _extract_modules(hos_files, HOS_RELEASE, 247)
    aosp17_modules = _extract_modules(aosp17_files, AOSP17_RELEASE, 226)
    oss16_modules = _extract_modules(oss16_files, "oss16", 248)
    oss17_modules = _extract_modules(oss17_files, "oss17", 225)
    lineage24_modules = _extract_modules(lineage24_files, "lineage24", 225)
    halcyon_modules = _extract_modules(halcyon_files, "halcyon", 225)
    infi66165_modules = _extract_modules(infi66165_files, "infi66165", 225)
    redpanda618_modules = _extract_modules(redpanda618_files, "redpanda618", 221)
    _validate_module_vermagics(hos_modules, {HOS_RELEASE: 247}, "hos")
    _validate_module_vermagics(
        aosp17_modules,
        {AOSP17_RELEASE: 225, A17_XM_POWER_VERMAGIC: 1},
        "aosp17",
    )
    _validate_module_vermagics(oss16_modules, {OSS16_RELEASE: 248}, "oss16")
    _validate_module_vermagics(oss17_modules, {AOSP17_RELEASE: 225}, "oss17")
    _validate_module_vermagics(
        lineage24_modules, {LINEAGE_RELEASE: 225}, "lineage24"
    )
    _validate_module_vermagics(
        halcyon_modules, {HALCYON_RELEASE: 225}, "halcyon"
    )
    _validate_module_vermagics(
        infi66165_modules, {INFI66165_RELEASE: 225}, "infi66165"
    )
    _validate_module_vermagics(
        redpanda618_modules, {REDPANDA618_RELEASE: 221}, "redpanda618"
    )

    if not set(oss17_modules) <= set(aosp17_modules):
        extra = sorted(set(oss17_modules) - set(aosp17_modules))
        raise ValueError(f"OSS17 modules are not a subset of AOSP17: {extra[:8]}")
    a17_only = sorted(set(aosp17_modules) - set(oss17_modules))
    if a17_only != ["xm_power.ko"]:
        raise ValueError(f"unexpected AOSP17-only modules besides xm_power.ko: {a17_only}")

    # OSS 17.0 and AOSP 17 share the 6.6.143 release directory.  Use OSS 17
    # bytes for the 225 common modules and retain AOSP17's xm_power.ko, which
    # is statically MODVERSIONS-compatible with OSS 17's exported symbols.
    shared_modules = dict(aosp17_modules)
    shared_modules.update(oss17_modules)

    # --- Load lists: HOS stays stock; OSS16 ships its own lists; the shared
    # 6.6.143 directory keeps AOSP17 lists, which are a strict superset of the
    # OSS17 vendor_ramdisk/recovery lists (only xm_power.ko differs).
    for release, src_files, label in (
        (HOS_RELEASE, hos_files, "hos"),
        (AOSP17_RELEASE, aosp17_files, "aosp17"),
        (LINEAGE_RELEASE, lineage24_files, "lineage24"),
        (HALCYON_RELEASE, halcyon_files, "halcyon"),
        (INFI66165_RELEASE, infi66165_files, "infi66165"),
    ):
        for meta_name in MODULE_META_FILES:
            if f"lib/modules/{meta_name}" not in src_files:
                raise ValueError(f"{label}: missing lib/modules/{meta_name}")

    infi66165_meta: dict[str, bytes] = {}
    for meta_name in MODULE_META_FILES:
        payload = infi66165_files[f"lib/modules/{meta_name}"]
        if meta_name == "modules.dep":
            payload = rewrite_modules_dep_relative(payload)
        infi66165_meta[meta_name] = payload
    _validate_metadata(infi66165_modules, infi66165_meta, INFI66165_RELEASE)

    redpanda_load = redpanda618_files.get("lib/modules/modules.load")
    redpanda_recovery = redpanda618_files.get("lib/modules/modules.load.recovery")
    if redpanda_load is None or redpanda_recovery is None:
        raise ValueError(
            "redpanda618 module source must carry modules.load and modules.load.recovery"
        )
    _validate_load_list(redpanda_load, "redpanda618 modules.load", redpanda618_modules)
    _validate_load_list(
        redpanda_recovery, "redpanda618 modules.load.recovery", redpanda618_modules
    )

    oss16_load = oss16_files.get("lib/modules/modules.load")
    oss16_recovery = oss16_files.get("lib/modules/modules.load.recovery")
    if oss16_load is None or oss16_recovery is None:
        raise ValueError("oss16 module source must carry modules.load and modules.load.recovery")
    _validate_load_list(oss16_load, "oss16 modules.load", oss16_modules)
    _validate_load_list(oss16_recovery, "oss16 modules.load.recovery", oss16_modules)

    oss17_load = oss17_files.get("lib/modules/modules.load")
    oss17_recovery = oss17_files.get("lib/modules/modules.load.recovery")
    if oss17_load is None or oss17_recovery is None:
        raise ValueError("oss17 module source must carry modules.load and modules.load.recovery")
    oss17_load_names = _validate_load_list(oss17_load, "oss17 modules.load", shared_modules)
    oss17_recovery_names = _validate_load_list(
        oss17_recovery, "oss17 modules.load.recovery", shared_modules
    )

    shared_load = aosp17_files["lib/modules/modules.load"]
    shared_recovery = aosp17_files["lib/modules/modules.load.recovery"]
    shared_load_names = _validate_load_list(shared_load, "shared modules.load", shared_modules)
    shared_recovery_names = _validate_load_list(
        shared_recovery, "shared modules.load.recovery", shared_modules
    )

    lineage_load = lineage24_files.get("lib/modules/modules.load")
    lineage_recovery = lineage24_files.get("lib/modules/modules.load.recovery")
    if lineage_load is None or lineage_recovery is None:
        raise ValueError(
            "lineage24 module source must carry modules.load and modules.load.recovery"
        )
    lineage_load_names = _validate_load_list(
        lineage_load, "lineage24 modules.load", lineage24_modules
    )
    lineage_recovery_names = _validate_load_list(
        lineage_recovery, "lineage24 modules.load.recovery", lineage24_modules
    )
    for label, oss_names, shared_names in (
        ("modules.load", oss17_load_names, shared_load_names),
        ("modules.load.recovery", oss17_recovery_names, shared_recovery_names),
    ):
        missing = sorted(
            {_canonical_module_name(n) for n in oss_names}
            - {_canonical_module_name(n) for n in shared_names}
        )
        if missing:
            raise ValueError(f"shared {label} does not cover OSS17 modules: {missing[:8]}")

    # --- Guard the recovery-sensitive OSS16 SCP/touch copies in the platform
    # directory: recovery-mode first_stage_init loads modules.load.recovery
    # before OrangeFox starts, and the unmodified SCP/touch init path panics or
    # depends on the absent SCP coprocessor.
    oss16_guarded = dict(oss16_modules)
    missing_guard = [name for name in prm.MODULE_TARGETS if name not in oss16_modules]
    if missing_guard:
        raise ValueError(f"oss16 source missing guard targets: {', '.join(missing_guard)}")
    guard_notes: list[str] = []
    for filename, symbols in prm.MODULE_TARGETS.items():
        guarded, notes = prm.guard_module_bytes(oss16_guarded[filename], filename, symbols)
        oss16_guarded[filename] = guarded
        guard_notes.extend(notes)

    # --- Synthesize per-release metadata.
    oss16_meta = synthesize_module_metadata(oss16_guarded)
    oss16_meta["modules.load"] = oss16_load
    oss16_meta["modules.load.recovery"] = oss16_recovery
    _validate_metadata(oss16_guarded, oss16_meta, OSS16_RELEASE)

    shared_meta = synthesize_module_metadata(shared_modules)
    shared_meta["modules.load"] = shared_load
    shared_meta["modules.load.recovery"] = shared_recovery
    _validate_metadata(shared_modules, shared_meta, AOSP17_RELEASE)

    # LineageOS 24 does not ship scp.ko and its touch modules contain none of
    # the SCP symbols guarded in OSS16, so its bytes can be preserved verbatim.
    if "scp.ko" in lineage24_modules:
        raise ValueError(
            "lineage24 source unexpectedly contains scp.ko; review recovery guards"
        )
    for lineage_guard_target, lineage_guard_symbols in prm.MODULE_TARGETS.items():
        if lineage_guard_target not in lineage24_modules:
            continue
        offsets = prm.find_elf64_symbol_file_offsets(
            lineage24_modules[lineage_guard_target], set(lineage_guard_symbols)
        )
        if offsets:
            raise ValueError(
                f"lineage24 {lineage_guard_target} contains guarded SCP symbol(s): "
                f"{', '.join(sorted(offsets))}"
            )

    hos_meta: dict[str, bytes] = {}
    for meta_name in MODULE_META_FILES:
        payload = hos_files[f"lib/modules/{meta_name}"]
        if meta_name == "modules.dep":
            payload = rewrite_modules_dep_relative(payload)
        hos_meta[meta_name] = payload
    _validate_metadata(hos_modules, hos_meta, HOS_RELEASE)

    lineage_meta: dict[str, bytes] = {}
    for meta_name in MODULE_META_FILES:
        payload = lineage24_files[f"lib/modules/{meta_name}"]
        if meta_name == "modules.dep":
            payload = rewrite_modules_dep_relative(payload)
        lineage_meta[meta_name] = payload
    _validate_metadata(lineage24_modules, lineage_meta, LINEAGE_RELEASE)

    # Halcyon (kana-vane-hota) has no scp.ko and none of its touch modules
    # carry the guarded SCP symbols, so its bytes are preserved verbatim.
    if "scp.ko" in halcyon_modules:
        raise ValueError(
            "halcyon source unexpectedly contains scp.ko; review recovery guards"
        )
    for halcyon_guard_target, halcyon_guard_symbols in prm.MODULE_TARGETS.items():
        if halcyon_guard_target not in halcyon_modules:
            continue
        offsets = prm.find_elf64_symbol_file_offsets(
            halcyon_modules[halcyon_guard_target], set(halcyon_guard_symbols)
        )
        if offsets:
            raise ValueError(
                f"halcyon {halcyon_guard_target} contains guarded SCP symbol(s): "
                f"{', '.join(sorted(offsets))}"
            )
    halcyon_meta: dict[str, bytes] = {}
    for meta_name in MODULE_META_FILES:
        payload = halcyon_files[f"lib/modules/{meta_name}"]
        if meta_name == "modules.dep":
            payload = rewrite_modules_dep_relative(payload)
        halcyon_meta[meta_name] = payload
    _validate_metadata(halcyon_modules, halcyon_meta, HALCYON_RELEASE)

    # Infinity X 6.6.165 has no scp.ko or guarded SCP symbols.
    if "scp.ko" in infi66165_modules:
        raise ValueError(
            "infi66165 source unexpectedly contains scp.ko; review recovery guards"
        )

    # Guard recovery-sensitive SCP/goodix symbols in RedPanda 6.18.68.
    redpanda618_guarded = dict(redpanda618_modules)
    for filename, symbols in prm.MODULE_TARGETS.items():
        if filename not in redpanda618_guarded:
            continue
        offsets = prm.find_elf64_symbol_file_offsets(
            redpanda618_guarded[filename], set(symbols)
        )
        if not offsets:
            continue
        guarded, notes = prm.guard_module_bytes(
            redpanda618_guarded[filename], filename, tuple(sorted(offsets))
        )
        redpanda618_guarded[filename] = guarded
        guard_notes.extend(notes)

    redpanda618_meta = synthesize_module_metadata(redpanda618_guarded)
    redpanda618_meta["modules.load"] = redpanda_load
    redpanda618_meta["modules.load.recovery"] = redpanda_recovery
    _validate_metadata(redpanda618_guarded, redpanda618_meta, REDPANDA618_RELEASE)

    module_sets = {
        HOS_RELEASE: hos_modules,
        OSS16_RELEASE: oss16_guarded,
        AOSP17_RELEASE: shared_modules,
        LINEAGE_RELEASE: lineage24_modules,
        HALCYON_RELEASE: halcyon_modules,
        INFI66165_RELEASE: infi66165_modules,
        REDPANDA618_RELEASE: redpanda618_guarded,
    }
    meta_sets = {
        HOS_RELEASE: hos_meta,
        OSS16_RELEASE: oss16_meta,
        AOSP17_RELEASE: shared_meta,
        LINEAGE_RELEASE: lineage_meta,
        HALCYON_RELEASE: halcyon_meta,
        INFI66165_RELEASE: infi66165_meta,
        REDPANDA618_RELEASE: redpanda618_meta,
    }

    out = bytearray()
    ino = 1

    dirs = (
        "first_stage_ramdisk",
        "first_stage_ramdisk/system",
        "first_stage_ramdisk/system/etc",
        "lib",
        "lib/modules",
        *(f"lib/modules/{RELEASE_DIRS[release]}" for release in RELEASES),
    )
    for d in dirs:
        out.extend(_make_cpio_entry(d, stat.S_IFDIR | 0o755, ino))
        ino += 1

    for fstab_path in (FSTAB_HOS_PATH, FSTAB_AOSP_PATH):
        out.extend(_make_cpio_entry(fstab_path, stat.S_IFREG | 0o644, ino, fstab))
        ino += 1

    counts: dict[str, int] = {}
    all_basenames = sorted(set().union(*(set(m) for m in module_sets.values())))
    for basename in all_basenames:
        for release in RELEASES:
            payload = module_sets[release].get(basename)
            if payload is None:
                continue
            dst_name = f"lib/modules/{RELEASE_DIRS[release]}/{basename}"
            out.extend(_make_cpio_entry(dst_name, stat.S_IFREG | 0o644, ino, payload))
            ino += 1
    for release in RELEASES:
        counts[release] = len(module_sets[release])
        for meta_name in MODULE_META_FILES:
            payload = meta_sets[release][meta_name]
            if meta_name == "modules.dep":
                payload = rewrite_modules_dep_relative(payload)
            dst_meta = f"lib/modules/{RELEASE_DIRS[release]}/{meta_name}"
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
    expected_counts = {
        HOS_RELEASE: 247,
        OSS16_RELEASE: 248,
        AOSP17_RELEASE: 226,
        LINEAGE_RELEASE: 225,
        HALCYON_RELEASE: 225,
        INFI66165_RELEASE: 225,
        REDPANDA618_RELEASE: 221,
    }
    if counts != expected_counts:
        raise ValueError(f"universal module counts {counts} != {expected_counts}")
    for release, expected_ko in expected_counts.items():
        prefix = f"lib/modules/{RELEASE_DIRS[release]}/"
        got_ko = sum(1 for p in built if p.startswith(prefix) and p.endswith(".ko"))
        if got_ko != expected_ko:
            raise ValueError(f"universal output {release}: expected {expected_ko} .ko, got {got_ko}")
        dep_key = f"{prefix}modules.dep"
        if b"/lib/modules/" in built.get(dep_key, b""):
            raise ValueError(f"{dep_key} still contains absolute /lib/modules/ prefix")

    # Verify the guarded recovery-module copies really carry the return-zero
    # entry points in the emitted archive.
    for filename, symbols in prm.MODULE_TARGETS.items():
        path = f"lib/modules/{RELEASE_DIRS[OSS16_RELEASE]}/{filename}"
        blob = built[path]
        offsets = prm.find_elf64_symbol_file_offsets(blob, set(symbols))
        for symbol in symbols:
            off = offsets[symbol]
            if blob[off : off + len(prm.ARM64_RET_ZERO)] != prm.ARM64_RET_ZERO:
                raise ValueError(f"universal output {path}:{symbol} is not guarded")

    return result, {
        "modules": sum(counts.values()),
        "counts": counts,
        "bytes": len(result),
        "entries": len(built),
        "panel_modules_source": panel_modules_source,
        "oss16_modules": len(oss16_modules),
        "oss17_modules_replaced": len(oss17_modules),
        "oss17_shared_modules": len(shared_modules),
        "oss17_load_coverage": {
            "modules.load": len(oss17_load_names),
            "modules.load.recovery": len(oss17_recovery_names),
        },
        "lineage24_modules": len(lineage24_modules),
        "lineage24_load_coverage": {
            "modules.load": len(lineage_load_names),
            "modules.load.recovery": len(lineage_recovery_names),
        },
        "guarded_modules": sorted(prm.MODULE_TARGETS),
        "guard_notes": len(guard_notes),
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
    ap.add_argument(
        "--oss16",
        dest="oss16_cpio",
        required=True,
        metavar="CPIO",
        help="Uncompressed rexprjkt OSS 16.2 module-source CPIO (248 modules + load lists)",
    )
    ap.add_argument(
        "--oss17",
        dest="oss17_cpio",
        required=True,
        metavar="CPIO",
        help="Uncompressed rexprjkt OSS 17.0 module-source CPIO (225 shared modules + load lists)",
    )
    ap.add_argument(
        "--lineage24",
        dest="lineage24_cpio",
        required=True,
        metavar="CPIO",
        help="Uncompressed LineageOS 24.0 module-source CPIO (225 modules + metadata)",
    )
    ap.add_argument(
        "--halcyon",
        dest="halcyon_cpio",
        required=True,
        metavar="CPIO",
        help="Uncompressed Halcyon kana-vane-hota module-source CPIO (225 modules + metadata)",
    )
    ap.add_argument("output_cpio", help="Output universal platform CPIO path")
    args = ap.parse_args(argv)

    hos_bytes = Path(args.hos_cpio).read_bytes()
    aosp17_bytes = Path(args.aosp17_cpio).read_bytes()
    aosp16_bytes = Path(args.aosp16_cpio).read_bytes() if args.aosp16_cpio else None
    oss16_bytes = Path(args.oss16_cpio).read_bytes()
    oss17_bytes = Path(args.oss17_cpio).read_bytes()
    lineage24_bytes = Path(args.lineage24_cpio).read_bytes()
    halcyon_bytes = Path(args.halcyon_cpio).read_bytes()
    result, stats = build_universal_platform_cpio(
        hos_bytes, aosp17_bytes, aosp16_bytes,
        oss16_cpio=oss16_bytes, oss17_cpio=oss17_bytes,
        lineage24_cpio=lineage24_bytes, halcyon_cpio=halcyon_bytes,
    )
    Path(args.output_cpio).write_bytes(result)
    print(
        f"built universal platform CPIO: {stats['modules']} modules "
        f"({stats['counts']}), panel modules from {stats['panel_modules_source']}, "
        f"guarded OSS16 modules {stats['guarded_modules']}, "
        f"{stats['bytes']} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
