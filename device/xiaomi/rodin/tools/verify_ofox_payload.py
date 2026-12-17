#!/usr/bin/env python3
"""Verify merged OrangeFox recovery payload (VINTF, ELF closure, fstab/flags).

Runs at pack time against the sanitized stock platform CPIO overlaid with the
built OrangeFox recovery root so missing VINTF manifests, duplicate/conflicting
HAL declarations, malformed twrp.flags, or unresolved dynamic library / symbol
dependencies fail the build before an image is published.

The shipped recovery uses the normal Android servicemanager and libvintf
(VintfObject), not VintfObjectRecovery. Normal VintfObject loads:

  * device manifests from /vendor/etc/vintf/manifest.xml and
    /vendor/etc/vintf/manifest/*.xml (all must be type="device"); and
  * framework manifests from /system/etc/vintf/manifest.xml and
    /system/etc/vintf/manifest/*.xml (all must be type="framework").

A device fragment placed under /system or a framework fragment placed under
/vendor is invalid for normal VintfObject and does not satisfy HAL lookup.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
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
    ("aidl", "android.hardware.boot"): "IBootControl/default",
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

# (manifest tree, expected type, base manifest, fragment prefix, required HALs)
VINTF_TREES: tuple[tuple[str, str, str, str, dict[tuple[str, str], str]], ...] = (
    (
        "vendor",
        "device",
        "vendor/etc/vintf/manifest.xml",
        "vendor/etc/vintf/manifest/",
        REQUIRED_VENDOR_HALS,
    ),
    (
        "system",
        "framework",
        "system/etc/vintf/manifest.xml",
        "system/etc/vintf/manifest/",
        REQUIRED_FRAMEWORK_HALS,
    ),
)

HIDL_FQNAME_RE = re.compile(r"^@(\d+)\.(\d+)::([^/\s]+)/([^/\s]+)$")
VERSION_RE = re.compile(r"^(\d+)(?:\.(\d+))?$")

# (binary path, default search dirs matching service LD_LIBRARY_PATH)
ENTRYPOINT_SEARCH_DIRS: list[tuple[str, tuple[str, ...]]] = [
    ("system/bin/recovery", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/servicemanager", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/logd", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/logcat", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/keystore2", ("system/lib64", "system/lib64/bootstrap")),
    ("system/bin/se_omapi", ("system/lib64", "system/lib64/bootstrap")),
    (
        "system/bin/hw/android.hardware.boot-service.mtk_recovery",
        ("system/lib64", "system/lib64/bootstrap", "vendor/lib64"),
    ),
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


def _parse_version(text: str, source: str) -> tuple[int, int]:
    match = VERSION_RE.match(text.strip())
    if not match:
        raise ValueError(f"{source}: invalid HAL <version> value {text!r}")
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    return major, minor


def _extract_manifest_entries(
    xml_bytes: bytes, source: str, expected_type: str
) -> list[dict[str, object]]:
    """Parse one VINTF manifest fragment and validate its schema entries."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"{source}: invalid XML: {exc}") from exc
    if root.tag != "manifest":
        raise ValueError(f"{source}: root tag is <{root.tag}>, expected <manifest>")
    if not (root.attrib.get("version") or "").strip():
        raise ValueError(f"{source}: missing <manifest version=...> attribute")
    mtype = root.attrib.get("type")
    if mtype != expected_type:
        raise ValueError(f"{source}: type={mtype!r}, expected {expected_type!r}")

    entries: list[dict[str, object]] = []
    for hal_idx, hal in enumerate(root.findall("hal"), 1):
        block = f"{source}#hal{hal_idx}"
        fmt_raw = hal.attrib.get("format")
        if fmt_raw is None:
            raise ValueError(f"{source}: <hal> #{hal_idx} missing format attribute")
        fmt = fmt_raw.strip().lower()
        if fmt not in ("aidl", "hidl", "native"):
            raise ValueError(f"{source}: <hal> #{hal_idx} has invalid format {fmt_raw!r}")

        name_el = hal.find("name")
        if name_el is None or not (name_el.text or "").strip():
            raise ValueError(f"{source}: <hal> #{hal_idx} missing <name>")
        hal_name = name_el.text.strip()

        version_els = hal.findall("version")
        versions: list[tuple[int, int]] = []
        for vel in version_els:
            vtext = (vel.text or "").strip()
            if not vtext:
                raise ValueError(f"{source}: {hal_name}: empty <version> element")
            versions.append(_parse_version(vtext, source))
        if not versions:
            versions = [(0, 0)]

        if fmt == "native":
            if version_els:
                continue
            raise ValueError(f"{source}: native HAL {hal_name} missing <version>")

        fqnames = hal.findall("fqname")
        interfaces = hal.findall("interface")
        if not fqnames and not interfaces and fmt != "native":
            raise ValueError(
                f"{source}: {fmt}:{hal_name} declares neither <fqname> nor <interface>"
            )

        for fq in fqnames:
            fq_text = (fq.text or "").strip()
            if not fq_text:
                raise ValueError(f"{source}: {hal_name}: empty <fqname> element")
            if fmt == "aidl":
                if "@" in fq_text:
                    raise ValueError(
                        f"{source}: AIDL {hal_name}: <fqname> {fq_text!r} must not specify a version"
                    )
                if fq_text.count("/") != 1:
                    raise ValueError(
                        f"{source}: AIDL {hal_name}: invalid <fqname> {fq_text!r} (expected Interface/instance)"
                    )
                iface, instance = fq_text.split("/", 1)
                if not iface or not instance:
                    raise ValueError(f"{source}: AIDL {hal_name}: invalid <fqname> {fq_text!r}")
                if "." in iface or "::" in fq_text:
                    raise ValueError(
                        f"{source}: AIDL {hal_name}: <fqname> {fq_text!r} must not specify a package"
                    )
                for major, minor in versions:
                    entries.append(
                        {
                            "format": fmt,
                            "name": hal_name,
                            "major": major,
                            "minor": minor,
                            "interface": iface,
                            "instance": instance,
                            "block": block,
                            "source": source,
                        }
                    )
            elif fmt == "hidl":
                match = HIDL_FQNAME_RE.match(fq_text)
                if not match:
                    raise ValueError(
                        f"{source}: HIDL {hal_name}: invalid <fqname> {fq_text!r} "
                        "(expected @major.minor::Interface/instance)"
                    )
                major = int(match.group(1))
                minor = int(match.group(2))
                iface = match.group(3)
                instance = match.group(4)
                entries.append(
                    {
                        "format": fmt,
                        "name": hal_name,
                        "major": major,
                        "minor": minor,
                        "interface": iface,
                        "instance": instance,
                        "block": block,
                        "source": source,
                    }
                )

        for iface_el in interfaces:
            iname_el = iface_el.find("name")
            if iname_el is None or not (iname_el.text or "").strip():
                raise ValueError(f"{source}: {hal_name}: <interface> missing <name>")
            iname = iname_el.text.strip()
            inst_els = iface_el.findall("instance")
            if not inst_els:
                raise ValueError(f"{source}: {hal_name}: <interface> {iname} missing <instance>")
            for inst_el in inst_els:
                inst = (inst_el.text or "").strip()
                if not inst:
                    raise ValueError(f"{source}: {hal_name}: empty <instance>")
                if fmt == "aidl":
                    for major, minor in versions:
                        entries.append(
                            {
                                "format": fmt,
                                "name": hal_name,
                                "major": major,
                                "minor": minor,
                                "interface": iname,
                                "instance": inst,
                                "block": block,
                                "source": source,
                            }
                        )
                elif fmt == "hidl":
                    for major, minor in versions:
                        entries.append(
                            {
                                "format": fmt,
                                "name": hal_name,
                                "major": major,
                                "minor": minor,
                                "interface": iname,
                                "instance": inst,
                                "block": block,
                                "source": source,
                            }
                        )
    return entries


def verify_vintf(files: dict[str, tuple[int, bytes]]) -> list[str]:
    """Verify VINTF manifests using normal VintfObject vendor/system rules.

    Matches libvintf merge semantics: reject wrong schema/type per side,
    duplicate FqInstances (normalized to minor version 0; AIDL ignores the
    declared version for instance identity), and duplicate major versions
    across separate non-AIDL <hal> blocks with the same HAL name. The recovery
    base + platform AIDL boot fragment and HIDL boot @1.2 declaration are
    distinct FqInstances and do not conflict.
    """
    errors: list[str] = []

    for side, expected_type, base_path, frag_prefix, required in VINTF_TREES:
        if base_path not in files:
            errors.append(f"missing {side} base VINTF manifest: {base_path}")

        sources = []
        if base_path in files:
            sources.append(base_path)
        sources.extend(
            sorted(
                p for p in files if p.startswith(frag_prefix) and p.endswith(".xml")
            )
        )

        seen_fq: dict[tuple[str, str, str, str, str], str] = {}
        seen_major: dict[tuple[str, str, int], tuple[str, str]] = {}
        declared: set[tuple[str, str, str]] = set()

        for src in sources:
            try:
                entries = _extract_manifest_entries(files[src][1], src, expected_type)
            except ValueError as exc:
                errors.append(str(exc))
                continue

            for entry in entries:
                fmt = str(entry["format"])
                name = str(entry["name"])
                iface = str(entry["interface"])
                instance = str(entry["instance"])
                block = str(entry["block"])
                major = int(entry["major"])
                declared.add((fmt, name, f"{iface}/{instance}"))

                if fmt == "aidl":
                    norm_version = "0"
                else:
                    norm_version = f"{major}.0"
                fq_key = (fmt, name, norm_version, iface, instance)
                if fq_key in seen_fq:
                    errors.append(
                        f"duplicate VINTF HAL {fmt}:{name}/{iface}/{instance} "
                        f"in {src} and {seen_fq[fq_key]}"
                    )
                else:
                    seen_fq[fq_key] = src

                if fmt not in ("aidl", "native"):
                    major_key = (fmt, name, major)
                    previous = seen_major.get(major_key)
                    if previous is not None and previous[0] != block:
                        errors.append(
                            f"conflicting VINTF major version for {fmt}:{name}@{major} "
                            f"in {src} and {previous[1]}"
                        )
                    elif previous is None:
                        seen_major[major_key] = (block, src)

        for (fmt, name), fqname in required.items():
            if (fmt, name, fqname) not in declared:
                errors.append(
                    f"missing required {side} VINTF HAL in {base_path} or "
                    f"{frag_prefix}*.xml: {fmt}:{name}/{fqname}"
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


def verify_task_profiles(files: dict[str, tuple[int, bytes]]) -> list[str]:
    """Verify recovery task_profiles.json so libprocessgroup and logd succeed."""
    errors: list[str] = []
    tp_path = "system/etc/task_profiles.json"
    if tp_path not in files:
        errors.append(f"missing {tp_path} (required by Android 16 logd set_sched_policy)")
        return errors
    try:
        doc = json.loads(files[tp_path][1].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"{tp_path}: invalid JSON: {exc}")
        return errors
    if not isinstance(doc, dict):
        errors.append(f"{tp_path}: top-level JSON value must be an object")
        return errors
    names = {
        entry.get("Name")
        for key in ("Profiles", "AggregateProfiles")
        for entry in doc.get(key, [])
        if isinstance(entry, dict)
    }
    for required in ("SCHED_SP_BACKGROUND", "SCHED_SP_DEFAULT"):
        if required not in names:
            errors.append(f"{tp_path}: missing required profile {required!r}")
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
    errors.extend(verify_task_profiles(files))
    if not args.skip_elf:
        errors.extend(verify_elf_closures(files))

    if errors:
        print("error: OrangeFox payload verification failed:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        "   payload verified: normal VintfObject VINTF (vendor device manifests + "
        "system framework manifests, no conflicts, required HALs declared), "
        "fstab/twrp.flags/task_profiles syntax OK" + ("" if args.skip_elf else ", ELF symbol closures OK")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
