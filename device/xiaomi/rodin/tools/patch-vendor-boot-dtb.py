#!/usr/bin/env python3
"""Patch the disposable rodin vendor_boot DTB used by OrangeFox images.

The stock MediaTek DTB describes xHCI at
/soc/usb0@11201000/xhci0@11200000 with `mediatek,usb-offload = <0x15b>`.
That property makes MTU3 wait for MediaTek's Android USB-audio offload
provider before registering the USB host bus.  Recovery has no such provider,
so the property is removed from the *output* wrapper before packing; the stock
prebuilt files remain untouched.

Design ported independently from the woshimaniubi8/orangefox_twrp_device_xiaomi_rodin
reference tree (its tools/patch-vendor-boot-dtb.py).  This implementation is
pure Python so the same check runs in local tests without fdtget/fdtput.

Input is the MTK-wrapped stock blob (magic 0xd7b7ab1e, 64-byte wrapper plus
inner FDT, optionally followed by the trailing zero padding present in the
extracted prebuilt).  Output has the same wrapper layout with wrapper total
and inner-size fields updated for the shortened FDT.
"""
from __future__ import annotations

import argparse
import struct
import sys

WRAPPER_MAGIC = 0xD7B7AB1E
FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9

OFFLOAD_NODE = ("soc", "usb0@11201000", "xhci0@11200000")
OFFLOAD_PROPERTY = "mediatek,usb-offload"
XHCI_COMPATIBLE = b"mediatek,mtk-xhci\0"


class DtbPatchError(ValueError):
    pass


def _u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise DtbPatchError("truncated FDT at offset %d" % offset)
    return struct.unpack_from(">I", data, offset)[0]


def _fdt_parse(inner: bytes, remove_offload: bool) -> tuple[bytes, dict]:
    """Validate the inner FDT and optionally remove the offload property.

    Returns (new_inner, info).  If remove_offload is False the inner bytes are
    returned unchanged and info only reports validation results.
    """
    if len(inner) < 40:
        raise DtbPatchError("inner FDT is too short")
    (
        magic,
        totalsize,
        off_struct,
        off_strings,
        _off_rsvmap,
        _version,
        _last_comp,
        _cpuid,
        size_strings,
        size_struct,
    ) = struct.unpack_from(">10I", inner, 0)
    if magic != FDT_MAGIC:
        raise DtbPatchError("inner FDT magic is 0x%08x, expected 0x%08x" % (magic, FDT_MAGIC))
    if totalsize != len(inner):
        raise DtbPatchError("inner FDT totalsize %d != actual %d" % (totalsize, len(inner)))
    if off_struct < 40 or size_struct < 4:
        raise DtbPatchError("invalid FDT structure offsets")
    if off_strings < 40 or size_strings < 0:
        raise DtbPatchError("invalid FDT strings offsets")
    struct_end = off_struct + size_struct
    strings_end = off_strings + size_strings
    if struct_end > len(inner) or strings_end > len(inner):
        raise DtbPatchError("FDT sections extend past totalsize")

    strings = inner[off_strings:strings_end]

    def prop_name(nameoff: int) -> str:
        if nameoff >= len(strings):
            raise DtbPatchError("property name offset %d outside strings block" % nameoff)
        end = strings.find(b"\0", nameoff)
        if end < 0:
            raise DtbPatchError("unterminated property name at offset %d" % nameoff)
        return strings[nameoff:end].decode("utf-8", "strict")

    stack: list[str] = []
    target_path = "/" + "/".join(OFFLOAD_NODE)
    target_seen = False
    compatible_ok = False
    offload_spans: list[tuple[int, int]] = []
    offload_values: list[bytes] = []
    saw_end = False

    pos = off_struct
    while pos < struct_end:
        token = _u32(inner, pos)
        token_start = pos
        pos += 4
        if token == FDT_BEGIN_NODE:
            nul = inner.find(b"\0", pos, struct_end)
            if nul < 0:
                raise DtbPatchError("unterminated node name at structure offset %d" % pos)
            name = inner[pos:nul].decode("utf-8", "strict")
            pos = (nul + 1 + 3) & ~3
            stack.append(name)
            if stack and "/" + "/".join(stack[1:]) == target_path:
                target_seen = True
        elif token == FDT_END_NODE:
            if not stack:
                raise DtbPatchError("unbalanced FDT_END_NODE")
            stack.pop()
        elif token == FDT_PROP:
            if pos + 8 > struct_end:
                raise DtbPatchError("truncated FDT_PROP header")
            value_len, nameoff = struct.unpack_from(">II", inner, pos)
            pos += 8
            value_end = pos + value_len
            aligned_end = (value_end + 3) & ~3
            if aligned_end > struct_end:
                raise DtbPatchError("FDT_PROP value extends past structure block")
            name = prop_name(nameoff)
            current_path = "/" + "/".join(stack[1:]) if stack else ""
            if current_path == target_path:
                if name == "compatible":
                    value = inner[pos:value_end]
                    if value.rstrip(b"\0") == XHCI_COMPATIBLE.rstrip(b"\0"):
                        compatible_ok = True
                if name == OFFLOAD_PROPERTY:
                    offload_spans.append((token_start, aligned_end))
                    offload_values.append(inner[pos:value_end])
            pos = aligned_end
        elif token == FDT_NOP:
            pass
        elif token == FDT_END:
            saw_end = True
            if pos != struct_end:
                raise DtbPatchError("FDT_END at offset %d before end of structure block %d"
                                    % (pos, struct_end))
            break
        else:
            raise DtbPatchError("unknown FDT token 0x%x at offset %d" % (token, token_start))

    if not saw_end:
        raise DtbPatchError("FDT structure block has no FDT_END")
    if stack:
        raise DtbPatchError("unbalanced FDT node stack at end: %r" % stack)
    if not target_seen:
        raise DtbPatchError("target node %s not found" % target_path)
    if not compatible_ok:
        raise DtbPatchError("%s compatible != mediatek,mtk-xhci" % target_path)
    if len(offload_spans) != 1:
        raise DtbPatchError("expected exactly one %s property on %s, found %d"
                            % (OFFLOAD_PROPERTY, target_path, len(offload_spans)))

    info = {
        "target_path": target_path,
        "offload_value": offload_values[0].hex(),
        "removed_property_bytes": offload_spans[0][1] - offload_spans[0][0],
    }

    if not remove_offload:
        return inner, info

    start, end = offload_spans[0]
    new_struct = inner[off_struct:start] + inner[end:struct_end]
    gap = inner[struct_end:off_strings]
    inner_tail = inner[strings_end:]
    new_inner = bytearray()
    new_inner += inner[:off_struct]
    new_inner += new_struct
    new_inner += gap
    new_inner += strings
    new_inner += inner_tail
    new_off_strings = off_struct + len(new_struct) + len(gap)
    struct.pack_into(">I", new_inner, 4, len(new_inner))
    struct.pack_into(">I", new_inner, 12, new_off_strings)
    struct.pack_into(">I", new_inner, 36, len(new_struct))
    return bytes(new_inner), info


def _validate_patched_inner(inner: bytes) -> None:
    """Validate a patched inner FDT: compatible present, offload absent."""
    if len(inner) < 40:
        raise DtbPatchError("patched inner FDT is too short")
    (
        magic,
        totalsize,
        off_struct,
        off_strings,
        _off_rsvmap,
        _version,
        _last_comp,
        _cpuid,
        size_strings,
        size_struct,
    ) = struct.unpack_from(">10I", inner, 0)
    if magic != FDT_MAGIC or totalsize != len(inner):
        raise DtbPatchError("patched inner FDT header is inconsistent")
    struct_end = off_struct + size_struct
    strings_end = off_strings + size_strings
    if struct_end > len(inner) or strings_end > len(inner):
        raise DtbPatchError("patched FDT sections extend past totalsize")
    strings = inner[off_strings:strings_end]
    stack: list[str] = []
    target_path = "/" + "/".join(OFFLOAD_NODE)
    target_seen = False
    compatible_ok = False
    offload_seen = False
    saw_end = False
    pos = off_struct
    while pos < struct_end:
        token = _u32(inner, pos)
        pos += 4
        if token == FDT_BEGIN_NODE:
            nul = inner.find(b"\0", pos, struct_end)
            if nul < 0:
                raise DtbPatchError("unterminated node name in patched FDT")
            stack.append(inner[pos:nul].decode("utf-8", "strict"))
            pos = (nul + 1 + 3) & ~3
            if "/" + "/".join(stack[1:]) == target_path:
                target_seen = True
        elif token == FDT_END_NODE:
            if not stack:
                raise DtbPatchError("unbalanced node in patched FDT")
            stack.pop()
        elif token == FDT_PROP:
            value_len, nameoff = struct.unpack_from(">II", inner, pos)
            pos += 8
            name_end = strings.find(b"\0", nameoff)
            if nameoff >= len(strings) or name_end < 0:
                raise DtbPatchError("bad property name in patched FDT")
            name = strings[nameoff:name_end].decode("utf-8", "strict")
            current_path = "/" + "/".join(stack[1:]) if stack else ""
            if current_path == target_path:
                if name == "compatible" and inner[pos:pos + value_len].rstrip(b"\0") == XHCI_COMPATIBLE.rstrip(b"\0"):
                    compatible_ok = True
                if name == OFFLOAD_PROPERTY:
                    offload_seen = True
            pos = (pos + value_len + 3) & ~3
        elif token == FDT_NOP:
            pass
        elif token == FDT_END:
            saw_end = True
            break
        else:
            raise DtbPatchError("unknown token in patched FDT")
    if not saw_end or stack:
        raise DtbPatchError("patched FDT structure is incomplete")
    if not target_seen or not compatible_ok:
        raise DtbPatchError("patched FDT lost the xHCI node/compatible property")
    if offload_seen:
        raise DtbPatchError("patched FDT still contains %s" % OFFLOAD_PROPERTY)


def patch_wrapped_dtb(data: bytes) -> tuple[bytes, dict]:
    if len(data) < 64:
        raise DtbPatchError("wrapper is shorter than 64 bytes")
    magic = _u32(data, 0)
    if magic != WRAPPER_MAGIC:
        raise DtbPatchError("wrapper magic is 0x%08x, expected 0x%08x" % (magic, WRAPPER_MAGIC))
    wrapped_size = _u32(data, 4)
    inner_size = _u32(data, 32)
    inner_offset = _u32(data, 36)
    if inner_offset < 40 or inner_size < 40:
        raise DtbPatchError("invalid wrapper inner offset/size")
    if inner_offset + inner_size > len(data):
        raise DtbPatchError("wrapper inner FDT extends past file length")
    if wrapped_size != inner_offset + inner_size:
        raise DtbPatchError("wrapper declared size %d != inner_offset %d + inner_size %d"
                            % (wrapped_size, inner_offset, inner_size))
    inner = data[inner_offset:inner_offset + inner_size]
    header_total = _u32(inner, 4)
    if header_total != inner_size:
        raise DtbPatchError("inner FDT totalsize %d != wrapper inner_size %d"
                            % (header_total, inner_size))

    new_inner, info = _fdt_parse(inner, remove_offload=True)
    _validate_patched_inner(new_inner)

    trailing = data[inner_offset + inner_size:]
    out = bytearray(data[:inner_offset])
    struct.pack_into(">I", out, 4, inner_offset + len(new_inner))
    struct.pack_into(">I", out, 32, len(new_inner))
    out += new_inner
    out += trailing
    return bytes(out), info


def patch_raw_fdt_if_present(data: bytes) -> tuple[bytes, dict]:
    """Validate a raw FDT and remove xHCI mediatek,usb-offload if present."""
    if len(data) < 40 or _u32(data, 0) != FDT_MAGIC:
        raise DtbPatchError("raw DTB does not start with FDT magic 0x%08x" % FDT_MAGIC)
    try:
        new_inner, info = _fdt_parse(data, remove_offload=True)
    except DtbPatchError as exc:
        if "found 0" in str(exc):
            _validate_patched_inner(data)
            return data, {
                "target_path": "/" + "/".join(OFFLOAD_NODE),
                "removed_property_bytes": 0,
            }
        raise
    _validate_patched_inner(new_inner)
    return new_inner, info


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", help="MTK-wrapped stock DTB blob")
    parser.add_argument("output", help="patched wrapped DTB blob to write")
    args = parser.parse_args(argv)

    try:
        with open(args.input, "rb") as fh:
            stock = fh.read()
        patched, info = patch_wrapped_dtb(stock)
    except (OSError, DtbPatchError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1

    try:
        with open(args.output, "wb") as fh:
            fh.write(patched)
        with open(args.output, "rb") as fh:
            written = fh.read()
        if written != patched:
            raise OSError("written DTB readback mismatch")
        inner_offset = _u32(written, 36)
        inner_size = _u32(written, 32)
        _validate_patched_inner(written[inner_offset:inner_offset + inner_size])
        if _u32(written, 4) != inner_offset + inner_size:
            raise DtbPatchError("written wrapper size mismatch")
    except (OSError, DtbPatchError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1

    print("patched DTB: removed %s (%s) at %s; %d bytes shorter; wrapper %d -> %d bytes"
          % (OFFLOAD_PROPERTY, info["offload_value"], info["target_path"],
             info["removed_property_bytes"], len(stock), len(patched)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
