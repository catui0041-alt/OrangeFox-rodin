#!/usr/bin/env python3
"""Verify merged OrangeFox recovery payload (VINTF, ELF closure, fstab/flags).

Runs at pack time against the sanitized stock platform CPIO overlaid with the
built OrangeFox recovery root so missing VINTF manifests, duplicate HAL
declarations, malformed twrp.flags, or unresolved dynamic library / symbol
dependencies fail the build before an image is published.

Android recovery servicemanager uses VintfObjectRecovery, which reads only
/system/etc/vintf/manifest.xml and /system/etc/vintf/manifest/*.xml; vendor
VINTF declarations are validated by libvintf only for normal boot and do not
satisfy recovery service registration.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import importlib.util


def _load_validator():
    spec = importlib.util.spec_from_file_location(
        "validate_recovery_runtime", SCRIPT_DIR / "validate-recovery-runtime.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


REQUIRED_VENDOR_HALS: dict[tuple[str, str], str] = {
    ("aidl", "android.hardware.security.keymint"): "IKeyMintDevice/default",
    ("aidl", "android.hardware.security.secureclock"): "ISecureClock/default",
    ("aidl", "android.hardware.security.sharedsecret"): "ISharedSecret/default",
    ("aidl", "android.hardware.gatekeeper"): "IGatekeeper/default",
    ("aidl", "android.hardware.weaver"): "IWeaver/default",
    ("aidl", "android.hardware.secure_element"): "ISecureElement/eSE1",
    ("aidl", "android.se.omapi"): "ISecureElementService/default",
}

REQUIRED_FRAMEWORK_HALS: dict[tuple[str, str], str] = {
    ("aidl", "android.system.keystore2"): "IKeystoreService/default",
}

# (binary path, default search dirs matching service LD_LIBRARY_PATH)
ENTRYPOINT_SEARCH_DIRS: list[tuple[str, tuple[str, ...]]] = [
    ("system/bin/recovery", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/servicemanager", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/keystore2", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/se_omapi", ("system/lib64", "system/lib64/bootstrap")),
    ("vendor/bin/tee-supplicant", ("vendor/lib64", "system/lib64", "system/lib64/bootstrap")),
    (
        "vendor/bin/hw/android.hardware.security.keymint@3.0-service.mitee",
        ("vendor/lib64", "system/lib64", "system/lib64/bootstrap"),
    ),
    (
        "vendor/bin/hw/android.hardware.gatekeeper-service.mitee",
        ("vendor/lib64", "system/lib64", "system/lib64/bootstrap"),
    ),
    (
        "vendor/bin/hw/android.hardware.weaver-service.nxp",
        ("vendor/lib64", "system/lib64", "system/lib64/bootstrap"),
    ),
    (
        "vendor/bin/hw/vendor.xiaomi.hardware.secure_element-service",
        ("vendor/lib64", "system/lib64", "system/lib64/bootstrap"),
    ),
    (
        "system/bin/vendor.xiaomi.hw.touchfeature-service-recovery",
        ("system/lib64/rodin-touch", "system/lib64", "system/lib64/bootstrap", "vendor/lib64"),
    ),
]


def _extract_manifest_entries(
    xml_bytes: bytes, source: str, expected_types: str | tuple[str, ...]
) -> list[tuple[str, str, str]]:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"{source}: invalid XML: {exc}") from exc
    if root.tag != "manifest":
        raise ValueError(f"{source}: root tag is <{root.tag}>, expected <manifest>")
    allowed = (expected_types,) if isinstance(expected_types, str) else tuple(expected_types)
    mtype = root.attrib.get("type")
    if mtype not in allowed:
        expected_desc = " or ".join(repr(t) for t in allowed)
        raise ValueError(f"{source}: type={mtype!r}, expected {expected_desc}")

    entries: list[tuple[str, str, str]] = []
    for hal in root.findall("hal"):
        fmt = hal.attrib.get("format", "")
        name_el = hal.find("name")
        if name_el is None or not (name_el.text or "").strip():
            continue
        hal_name = name_el.text.strip()
        for fq in hal.findall("fqname"):
            if fq.text and fq.text.strip():
                entries.append((fmt, hal_name, fq.text.strip()))
        for iface in hal.findall("interface"):
            in_el = iface.find("name")
            if in_el is None or not (in_el.text or "").strip():
                continue
            iname = in_el.text.strip()
            for inst in iface.findall("instance"):
                if inst.text and inst.text.strip():
                    entries.append((fmt, hal_name, f"{iname}/{inst.text.strip()}"))
    return entries


def verify_vintf(files: dict[str, tuple[int, bytes]]) -> list[str]:
    """Verify the VINTF manifest Android recovery servicemanager actually reads.

    Recovery's libvintf (VintfObjectRecovery) loads only
    /system/etc/vintf/manifest.xml and /system/etc/vintf/manifest/*.xml,
    forcing every fragment to type="device". Anything under
    /vendor/etc/vintf is invisible there, so required declarations must live
    in the /system tree.
    """
    errors: list[str] = []
    base_path = "system/etc/vintf/manifest.xml"
    frag_prefix = "system/etc/vintf/manifest/"

    if base_path not in files:
        return [f"missing recovery base VINTF manifest: {base_path}"]

    seen: dict[tuple[str, str, str], str] = {}
    sources = [base_path] + sorted(
        p for p in files if p.startswith(frag_prefix) and p.endswith(".xml")
    )
    for src in sources:
        try:
            parsed = _extract_manifest_entries(files[src][1], src, ("framework", "device"))
        except ValueError as exc:
            errors.append(str(exc))
            continue
        for key in parsed:
            if key in seen:
                errors.append(
                    f"duplicate VINTF HAL {key[0]}:{key[1]}/{key[2]} in {src} and {seen[key]}"
                )
            else:
                seen[key] = src

    required = {**REQUIRED_VENDOR_HALS, **REQUIRED_FRAMEWORK_HALS}
    for (fmt, name), fqname in required.items():
        if (fmt, name, fqname) not in seen:
            errors.append(
                f"missing required recovery VINTF HAL in {base_path} or {frag_prefix}*.xml: "
                f"{fmt}:{name}/{fqname}"
            )

    return errors


def verify_fstab_and_flags(files: dict[str, tuple[int, bytes]]) -> list[str]:
    errors: list[str] = []

    flags_path = "system/etc/twrp.flags"
    if flags_path not in files:
        errors.append(f"missing {flags_path}")
    else:
        for lineno, raw in enumerate(files[flags_path][1].decode("utf-8", "replace").splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) < 3:
                errors.append(f"{flags_path}:{lineno}: expected '<mount> <fstype> <device> [flags=...]', got {line!r}")
                continue
            if parts[0].startswith("/dev/"):
                errors.append(f"{flags_path}:{lineno}: first column must be mount point, not block device ({parts[0]})")
            if parts[1].startswith("flags="):
                errors.append(f"{flags_path}:{lineno}: missing fstype column before {parts[1]}")

    fstab_path = "system/etc/recovery.fstab"
    if fstab_path not in files:
        errors.append(f"missing {fstab_path}")
    else:
        for lineno, raw in enumerate(files[fstab_path][1].decode("utf-8", "replace").splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) >= 5 and "bind" in parts[4].split(","):
                errors.append(f"{fstab_path}:{lineno}: unsupported bind mount in TWRP recovery.fstab: {line!r}")

    return errors


def verify_elf_closures(files: dict[str, tuple[int, bytes]]) -> list[str]:
    val = _load_validator()
    errors: list[str] = []
    for entry, search in ENTRYPOINT_SEARCH_DIRS:
        resolved = val.resolve_file(files, entry)
        if resolved is None:
            errors.append(f"missing required recovery executable: {entry}")
            continue
        if val.elf_is_static(files[resolved][1]):
            print(f"   elf static: {entry}")
            continue
        missing, unresolved = val.check_closure(files, entry, search)
        if missing:
            errors.append(f"{entry}: missing shared libraries: {', '.join(sorted(missing))}")
        if unresolved:
            for obj, syms in sorted(unresolved.items()):
                preview = ", ".join(syms[:12])
                extra = f" (+{len(syms) - 12} more)" if len(syms) > 12 else ""
                errors.append(f"{entry} -> {obj}: unresolved symbols: {preview}{extra}")
        if not missing and not unresolved:
            print(f"   elf ok:     {entry}")
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--platform-cpio", required=True, help="Sanitized platform CPIO")
    ap.add_argument("--recovery-root", required=True, help="Prepared OrangeFox recovery root directory")
    ap.add_argument("--skip-elf", action="store_true", help="Skip readelf ELF closure checks")
    args = ap.parse_args(argv)

    val = _load_validator()
    files = val.platform_files(args.platform_cpio)
    val.overlay_files(files, Path(args.recovery_root))

    errors: list[str] = []
    errors.extend(verify_vintf(files))
    errors.extend(verify_fstab_and_flags(files))
    if not args.skip_elf:
        errors.extend(verify_elf_closures(files))

    if errors:
        print("error: OrangeFox payload verification failed:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        "   payload verified: recovery VINTF /system/etc/vintf base + fragments "
        "(no duplicates, KeyMint/Gatekeeper/Weaver/SE/OMAPI/Keystore2 declared), "
        "fstab/twrp.flags syntax OK" + ("" if args.skip_elf else ", ELF symbol closures OK")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
