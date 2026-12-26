#!/usr/bin/env python3
"""Profile manifest and validation for rodin vendor_boot packing.

Each firmware profile (HyperOS 3/4 Global/CN, AOSP 16/17, the Halcyon
kana-vane-hota 6.6.143 baseline and the universal all-in-one with rexprjkt OSS
+ LineageOS 24 module sources) pins the exact stock vendor_boot image, platform
ramdisk CPIO, kernel module count/vermagic and stock AVB footer fingerprint it
came from.  The packer must never substitute another profile's baseline.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

TOOLS_DIR = Path(__file__).resolve().parent
DEVICE_DIR = TOOLS_DIR.parent
MANIFEST_PATH = DEVICE_DIR / "prebuilt" / "vendor_boot_profiles.json"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "patch_vendor_boot_dtb", TOOLS_DIR / "patch-vendor-boot-dtb.py"
)
pdtb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pdtb)

import build_universal_platform_cpio as bupc  # noqa: E402
import sanitize_platform_cpio as spc  # noqa: E402
import strip_fstab_avb as sfa  # noqa: E402
import vendor_boot_tool as vbt  # noqa: E402
import vendor_ramdisk as vr  # noqa: E402

KINDS = {"hos", "aosp", "universal"}
ENCODINGS = {"raw", "zstd"}
PLATFORM_ENCODINGS = {"lz4", "zstd-cpio"}
VERMAGIC_RE = re.compile(rb"vermagic=([^\x00\n ]+)")


class ProfileError(RuntimeError):
    pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(cmd: list[str], *, input_bytes: bytes | None = None) -> bytes:
    result = subprocess.run(cmd, input=input_bytes, capture_output=True)
    if result.returncode != 0:
        raise ProfileError(
            "%s failed (%d): %s"
            % (" ".join(cmd), result.returncode,
               result.stderr.decode("utf-8", "replace").strip())
        )
    return result.stdout


def load_manifest(path: Path | str = MANIFEST_PATH) -> dict:
    path = Path(path)
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileError(f"cannot read profile manifest {path}: {exc}") from exc
    if data.get("schema") != 1:
        raise ProfileError(f"{path}: unsupported schema {data.get('schema')!r}")
    if not isinstance(data.get("profiles"), dict) or not data["profiles"]:
        raise ProfileError(f"{path}: missing profiles object")
    shared = data.get("shared_dtb")
    if not isinstance(shared, dict) or not shared.get("path") or not shared.get("sha256"):
        raise ProfileError(f"{path}: missing shared_dtb path/sha256")
    module_sources = data.get("module_sources", {})
    if not isinstance(module_sources, dict):
        raise ProfileError(f"{path}: module_sources must be an object")
    for ms_id, source in module_sources.items():
        if not isinstance(source, dict):
            raise ProfileError(f"{path}: module source {ms_id} is not an object")
        if source.get("platform_encoding") not in PLATFORM_ENCODINGS:
            raise ProfileError(
                f"{path}: module source {ms_id} has invalid platform encoding"
            )
        for field in (
            "title", "platform", "platform_encoding",
            "platform_cpio_sha256", "module_count", "module_vermagic",
        ):
            if not source.get(field):
                raise ProfileError(f"{path}: module source {ms_id} missing {field}")
        if not isinstance(source["module_count"], int) or source["module_count"] <= 0:
            raise ProfileError(f"{path}: module source {ms_id} has invalid module_count")
    seen = {
        "stock_image_sha256": {},
        "platform_cpio_sha256": {},
        "avb_fingerprint": {},
    }
    seen_file_tags: dict[str, str] = {}
    for pid, profile in data["profiles"].items():
        if not isinstance(profile, dict):
            raise ProfileError(f"{path}: profile {pid} is not an object")
        if profile.get("kind") not in KINDS:
            raise ProfileError(f"{path}: profile {pid} has invalid kind {profile.get('kind')!r}")
        if profile.get("stock_image_encoding", "raw") not in ENCODINGS:
            raise ProfileError(f"{path}: profile {pid} has invalid stock image encoding")
        is_universal = profile.get("kind") == "universal"
        if not is_universal and profile.get("platform_encoding") not in PLATFORM_ENCODINGS:
            raise ProfileError(f"{path}: profile {pid} has invalid platform encoding")
        if is_universal:
            sources = profile.get("source_profiles")
            if not isinstance(sources, list) or len(sources) < 2 or not all(isinstance(s, str) for s in sources):
                raise ProfileError(f"{path}: universal profile {pid} must declare >=2 source_profiles")
            for src_id in sources:
                if src_id not in data["profiles"]:
                    raise ProfileError(f"{path}: universal profile {pid} references unknown source {src_id!r}")
                if data["profiles"][src_id].get("kind") == "universal":
                    raise ProfileError(f"{path}: universal profile {pid} cannot reference universal source {src_id!r}")
            ms_ids = profile.get("module_sources")
            if not isinstance(ms_ids, list) or not ms_ids or not all(
                isinstance(s, str) for s in ms_ids
            ) or len(set(ms_ids)) != len(ms_ids):
                raise ProfileError(
                    f"{path}: universal profile {pid} must declare a non-empty unique module_sources list"
                )
            for ms_id in ms_ids:
                if ms_id not in module_sources:
                    raise ProfileError(
                        f"{path}: universal profile {pid} references unknown module source {ms_id!r}"
                    )
        file_tag = profile.get("file_tag")
        if not isinstance(file_tag, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", file_tag or ""):
            raise ProfileError(f"{path}: profile {pid} has invalid file_tag {file_tag!r}")
        if file_tag in seen_file_tags:
            raise ProfileError(
                f"{path}: profiles {seen_file_tags[file_tag]} and {pid} share "
                f"file_tag {file_tag}; output filenames must stay distinct"
            )
        seen_file_tags[file_tag] = pid
        required_fields = (
            ("title", "os", "os_version", "region", "stock_image",
             "stock_image_sha256", "stock_image_size", "avb_fingerprint")
            if is_universal
            else ("title", "os", "os_version", "region", "stock_image",
                  "platform", "stock_image_sha256", "stock_image_size",
                  "platform_cpio_sha256")
        )
        for field in required_fields:
            if profile.get("optional") and profile.get("stock_image_sha256") is None \
                    and field in ("stock_image_sha256", "platform_cpio_sha256"):
                continue
            if not profile.get(field):
                raise ProfileError(f"{path}: profile {pid} missing {field}")
        if profile.get("boot_image_sha256") is not None:
            boot_sha = profile["boot_image_sha256"]
            if not isinstance(boot_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", boot_sha):
                raise ProfileError(f"{path}: profile {pid} has invalid boot_image_sha256")
            if not isinstance(profile.get("boot_image_size"), int) or profile["boot_image_size"] <= 0:
                raise ProfileError(f"{path}: profile {pid} has invalid boot_image_size")
            if profile.get("boot_kernel_vermagic") != profile.get("module_vermagic"):
                raise ProfileError(
                    f"{path}: profile {pid} boot_kernel_vermagic must match module_vermagic"
                )
        if not is_universal:
            for field, seen_field in seen.items():
                value = profile.get(field)
                if not value:
                    if profile.get("optional"):
                        continue
                    raise ProfileError(f"{path}: profile {pid} missing {field}")
                if value in seen_field:
                    raise ProfileError(
                        f"{path}: profiles {seen_field[value]} and {pid} share "
                        f"{field} {value}; firmware profiles must not mix"
                    )
                seen_field[value] = pid
    return data


def select_profiles(manifest: dict, selection: str,
                    device_dir: Path = DEVICE_DIR) -> tuple[list[str], list[str]]:
    profiles = manifest["profiles"]
    if selection == "all":
        wanted = list(profiles)
    elif selection in profiles:
        wanted = [selection]
    else:
        raise ProfileError(
            "--profile must be one of %s or all" % ", ".join(profiles)
        )

    selected: list[str] = []
    skipped: list[str] = []
    for pid in wanted:
        profile = profiles[pid]
        if profile.get("kind") == "universal":
            inputs = [device_dir / profile["stock_image"]]
            for src_id in profile["source_profiles"]:
                src = profiles[src_id]
                inputs.extend([device_dir / src["stock_image"], device_dir / src["platform"]])
                if src.get("bootconfig"):
                    inputs.append(device_dir / src["bootconfig"])
            for ms_id in profile.get("module_sources", []):
                inputs.append(device_dir / manifest["module_sources"][ms_id]["platform"])
        else:
            inputs = [device_dir / profile["stock_image"], device_dir / profile["platform"]]
            if profile.get("bootconfig"):
                inputs.append(device_dir / profile["bootconfig"])
        missing = [str(p.relative_to(device_dir)) for p in inputs if not p.is_file()]
        if missing:
            if profile.get("optional"):
                if selection == pid:
                    raise ProfileError(
                        f"the {pid} profile needs {', '.join(missing)}. "
                        "Restore its committed profile inputs or import a matching ROM "
                        "vendor_boot with device/xiaomi/rodin/tools/import-aosp-vendor-boot.sh"
                    )
                skipped.append(pid)
                continue
            raise ProfileError(
                f"profile {pid} is missing committed input(s): {', '.join(missing)}"
            )
        selected.append(pid)
    if not selected:
        raise ProfileError(f"nothing to build for --profile {selection}")
    return selected, skipped


def _materialize_source(device_dir: Path, rel: str, encoding: str,
                        work: Path, stem: str) -> Path:
    src = device_dir / rel
    if not src.is_file():
        raise ProfileError(f"missing input {rel}")
    if encoding == "raw":
        return src
    if encoding == "zstd":
        out = work / stem
        _run(["zstd", "-d", "-q", "-f", str(src), "-o", str(out)])
        return out
    raise ProfileError(f"unsupported encoding {encoding}")


def _materialize_platform(device_dir: Path, profile: dict, work: Path) -> Path:
    src = device_dir / profile["platform"]
    if not src.is_file():
        raise ProfileError(f"missing platform input {profile['platform']}")
    out = work / "platform-stock.cpio"
    enc = profile["platform_encoding"]
    if enc == "lz4":
        _run(["lz4", "-d", "-f", str(src), str(out)])
    elif enc == "zstd-cpio":
        _run(["zstd", "-d", "-q", "-f", str(src), "-o", str(out)])
    else:
        raise ProfileError(f"unsupported platform encoding {enc}")
    return out


def _decompress_stock_platform(blob: bytes) -> bytes:
    if blob[:4] == b"\x28\xb5\x2f\xfd":
        return _run(["zstd", "-d", "-c"], input_bytes=blob)
    return _run(["lz4", "-d", "-c", "-"], input_bytes=blob)


def _module_info(cpio_data: bytes) -> tuple[int, dict[str, int], list[str]]:
    entries = list(vr.cpio_entries(cpio_data))
    names = {name.removeprefix("./") for name, _mode, _off, _size in entries}
    modules: list[tuple[str, bytes]] = []
    for name, mode, offset, size in entries:
        norm = name.removeprefix("./")
        if (mode & 0o170000) == 0o100000 and norm.startswith("lib/modules/") \
                and norm.endswith(".ko"):
            modules.append((norm, cpio_data[offset:offset + size]))
    vermagics: dict[str, int] = {}
    for name, payload in modules:
        match = VERMAGIC_RE.search(payload)
        if not match:
            raise ProfileError(f"platform module {name} has no vermagic")
        text = match.group(1).decode("utf-8", "replace")
        vermagics[text] = vermagics.get(text, 0) + 1
    return len(modules), vermagics, sorted(names)


def _materialize_module_source(device_dir: Path, source: dict, work: Path,
                               label: str) -> bytes:
    source_work = work / "_module_sources" / label
    source_work.mkdir(parents=True, exist_ok=True)
    cpio_path = _materialize_platform(device_dir, source, source_work)
    raw = cpio_path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    pinned = source["platform_cpio_sha256"]
    if sha != pinned:
        raise ProfileError(
            f"module source {label}: CPIO SHA-256 {sha} != pinned {pinned}"
        )
    count, vermagics, _names = _module_info(raw)
    if count != source["module_count"]:
        raise ProfileError(
            f"module source {label}: archive has {count} modules, "
            f"expected {source['module_count']}"
        )
    expected_vermagic = source["module_vermagic"]
    if vermagics != {expected_vermagic: count}:
        raise ProfileError(
            f"module source {label}: module vermagics {vermagics} != "
            f"{expected_vermagic!r} ({count} modules)"
        )
    return raw


def prepare_profile(profile_id: str, work_dir: Path | str,
                    device_dir: Path = DEVICE_DIR,
                    manifest: dict | None = None) -> dict:
    device_dir = Path(device_dir)
    work_dir = Path(work_dir)
    manifest = manifest or load_manifest()
    try:
        profile = manifest["profiles"][profile_id]
    except KeyError as exc:
        raise ProfileError(f"unknown profile {profile_id!r}") from exc

    work = work_dir / profile_id
    work.mkdir(parents=True, exist_ok=True)

    stock_path = _materialize_source(
        device_dir, profile["stock_image"],
        profile.get("stock_image_encoding", "raw"), work, "vendor_boot_stock.img"
    )
    size = stock_path.stat().st_size
    expected_size = profile.get("stock_image_size", 67108864)
    if size != expected_size:
        raise ProfileError(
            f"{profile_id}: stock image is {size} bytes, expected {expected_size}"
        )
    stock_sha = _sha256_file(stock_path)
    pinned_stock = profile.get("stock_image_sha256")
    if pinned_stock:
        if stock_sha != pinned_stock:
            raise ProfileError(
                f"{profile_id}: stock image SHA-256 {stock_sha} != pinned {pinned_stock}"
            )
    else:
        for other_id, other in manifest["profiles"].items():
            if other_id != profile_id and other.get("stock_image_sha256") == stock_sha:
                raise ProfileError(
                    f"{profile_id}: imported stock image is the {other_id} baseline; "
                    "refusing to mix firmware profiles"
                )

    if profile["kind"] == "universal":
        try:
            stock = vbt.VendorBoot(str(stock_path))
        except SystemExit as exc:
            raise ProfileError(f"{profile_id}: cannot parse stock image: {exc}") from exc
        if stock.version != 4 or stock.page_size != 4096:
            raise ProfileError(
                f"{profile_id}: stock image header v{stock.version} page {stock.page_size}; "
                "expected v4 page 4096"
            )
        src_work = work / "_sources"
        prepared_sources = {
            src_id: prepare_profile(src_id, src_work, device_dir, manifest)
            for src_id in profile["source_profiles"]
        }
        hos_cpio = Path(prepared_sources["hos"]["platform_cpio_path"]).read_bytes()
        aosp17_cpio = Path(prepared_sources["aosp17"]["platform_cpio_path"]).read_bytes()
        aosp16_cpio = (
            Path(prepared_sources["aosp16"]["platform_cpio_path"]).read_bytes()
            if "aosp16" in prepared_sources
            else None
        )
        halcyon_cpio = (
            Path(prepared_sources["halcyon"]["platform_cpio_path"]).read_bytes()
            if "halcyon" in prepared_sources
            else None
        )
        module_source_bytes = {
            ms_id: _materialize_module_source(
                device_dir, manifest["module_sources"][ms_id], work, ms_id
            )
            for ms_id in profile.get("module_sources", [])
        }
        missing_module_sources = sorted(
            {"oss16", "oss17", "lineage24", "infi66165", "redpanda618"} - set(module_source_bytes)
        )
        if missing_module_sources:
            raise ProfileError(
                f"{profile_id}: missing required module source(s): "
                f"{', '.join(missing_module_sources)}"
            )
        try:
            merged_cpio, _merge_stats = bupc.build_universal_platform_cpio(
                hos_cpio, aosp17_cpio, aosp16_cpio,
                oss16_cpio=module_source_bytes["oss16"],
                oss17_cpio=module_source_bytes["oss17"],
                lineage24_cpio=module_source_bytes["lineage24"],
                halcyon_cpio=halcyon_cpio,
                infi66165_cpio=module_source_bytes["infi66165"],
                redpanda618_cpio=module_source_bytes["redpanda618"],
            )
        except ValueError as exc:
            raise ProfileError(f"{profile_id}: universal platform build failed: {exc}") from exc
        cpio_path = work / "platform-universal.cpio"
        cpio_path.write_bytes(merged_cpio)
        cpio_sha = _sha256_file(cpio_path)
        module_count, vermagics, _all_names = _module_info(merged_cpio)
        if profile.get("module_count") is not None and module_count != profile["module_count"]:
            raise ProfileError(
                f"{profile_id}: universal platform has {module_count} modules, expected {profile['module_count']}"
            )
        try:
            patched, _patch_info = pdtb.patch_wrapped_dtb(stock.dtb_blob)
        except pdtb.DtbPatchError as exc:
            raise ProfileError(f"{profile_id}: cannot patch stock DTB: {exc}") from exc
        shared = manifest["shared_dtb"]
        shared_path = device_dir / shared["path"]
        if not shared_path.is_file():
            raise ProfileError(f"missing shared DTB {shared['path']}")
        shared_bytes = shared_path.read_bytes()
        if len(shared_bytes) != shared.get("size", len(shared_bytes)) or \
                hashlib.sha256(shared_bytes).hexdigest() != shared["sha256"]:
            raise ProfileError("shared DTB does not match the pinned manifest hash")
        if stock.dtb_blob != shared_bytes:
            raise ProfileError(
                f"{profile_id}: stock image DTB {hashlib.sha256(stock.dtb_blob).hexdigest()} "
                f"does not match the shared wrapped DTB {shared['sha256']}"
            )
        if len(stock.dtb_blob) - len(patched) != 16 or patched[-64:] != stock.dtb_blob[-64:]:
            raise ProfileError(f"{profile_id}: unexpected DTB patch result")
        dtb_patched = work / "dtb.patched"
        dtb_patched.write_bytes(patched)
        if stock.bootconfig_size != 0:
            raise ProfileError(
                f"{profile_id}: universal baseline stock image unexpectedly carries a bootconfig"
            )
        bootconfig_out = work / "bootconfig"
        bootconfig_out.write_bytes(b"")
        fingerprint = vbt.avb_property(str(stock_path), "com.android.build.vendor_boot.fingerprint")
        if not fingerprint:
            raise ProfileError(
                f"{profile_id}: stock image has no readable AVB footer fingerprint; refusing a guessed identity"
            )
        if profile.get("avb_fingerprint") and fingerprint != profile["avb_fingerprint"]:
            raise ProfileError(
                f"{profile_id}: stock AVB fingerprint {fingerprint!r} != pinned {profile['avb_fingerprint']!r}"
            )
        result = {
            "id": profile_id,
            "title": profile["title"],
            "os": profile["os"],
            "os_version": profile["os_version"],
            "region": profile["region"],
            "kind": profile["kind"],
            "file_tag": profile["file_tag"],
            "stock_path": str(stock_path),
            "stock_source": profile["stock_image"],
            "stock_source_encoding": profile.get("stock_image_encoding", "raw"),
            "stock_sha256": stock_sha,
            "stock_fingerprint": fingerprint,
            "platform_cpio_path": str(cpio_path),
            "platform_source": "synthesized:" + "+".join(
                list(profile["source_profiles"]) + list(profile.get("module_sources", []))
            ),
            "platform_cpio_sha256": cpio_sha,
            "platform_encoding": "synthesized-cpio",
            "module_count": module_count,
            "module_vermagic": next(iter(vermagics)) if len(vermagics) == 1 else "",
            "observed_vermagics": vermagics,
            "dtb_patched_path": str(dtb_patched),
            "stock_dtb_sha256": hashlib.sha256(stock.dtb_blob).hexdigest(),
            "bootconfig_path": str(bootconfig_out),
            "bootconfig_source": "",
            "bootconfig_bytes": 0,
            "avb_fingerprint": fingerprint,
        }
        (work / "profile.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        return result

    cpio_path = _materialize_platform(device_dir, profile, work)
    cpio_sha = _sha256_file(cpio_path)
    pinned_cpio = profile.get("platform_cpio_sha256")
    if pinned_cpio:
        if cpio_sha != pinned_cpio:
            raise ProfileError(
                f"{profile_id}: platform CPIO SHA-256 {cpio_sha} != pinned {pinned_cpio}"
            )
    else:
        for other_id, other in manifest["profiles"].items():
            if other_id != profile_id and other.get("platform_cpio_sha256") == cpio_sha:
                raise ProfileError(
                    f"{profile_id}: imported platform CPIO is the {other_id} baseline; "
                    "refusing to mix firmware profiles"
                )

    try:
        stock = vbt.VendorBoot(str(stock_path))
    except SystemExit as exc:
        raise ProfileError(f"{profile_id}: cannot parse stock image: {exc}") from exc
    if stock.version != 4 or stock.page_size != 4096:
        raise ProfileError(
            f"{profile_id}: stock image header v{stock.version} page {stock.page_size}; "
            "expected v4 page 4096"
        )
    by_type = {entry["type"]: entry for entry in stock.ramdisks}
    if 1 not in by_type:
        raise ProfileError(f"{profile_id}: stock image has no type-1 platform ramdisk")
    if profile["kind"] == "hos" and 2 not in by_type:
        raise ProfileError(
            f"{profile_id}: HyperOS stock image must carry its type-1 platform "
            "and type-2 recovery ramdisks"
        )

    stock_platform_blob = by_type[1]["data"]
    stock_platform_cpio = _decompress_stock_platform(stock_platform_blob)
    stock_platform_sha = hashlib.sha256(stock_platform_cpio).hexdigest()
    if stock_platform_sha != cpio_sha:
        raise ProfileError(
            f"{profile_id}: stock platform ramdisk CPIO {stock_platform_sha} "
            f"!= declared platform CPIO {cpio_sha}; input platform does not belong to this stock baseline"
        )
    if profile["platform_encoding"] == "lz4":
        stored_blob_sha = _sha256_file(device_dir / profile["platform"])
        if stored_blob_sha != hashlib.sha256(stock_platform_blob).hexdigest():
            raise ProfileError(
                f"{profile_id}: stored LZ4 platform blob does not match the stock image's type-1 ramdisk"
            )

    cpio_data = cpio_path.read_bytes()
    module_count, vermagics, all_names = _module_info(cpio_data)
    if profile.get("module_count") is not None:
        if module_count != profile["module_count"]:
            raise ProfileError(
                f"{profile_id}: platform has {module_count} modules, expected {profile['module_count']}"
            )
        expected_vermagic = profile.get("module_vermagic")
        if expected_vermagic and vermagics != {expected_vermagic: module_count}:
            raise ProfileError(
                f"{profile_id}: platform module vermagic {vermagics} != {expected_vermagic!r}"
            )
    elif module_count <= 0:
        raise ProfileError(f"{profile_id}: platform carries no kernel modules")

    # DTB validation / disposable patched copy.  HyperOS ships the shared
    # MTK-wrapped DTB whose xHCI usb-offload property must be patched out;
    # the AOSP baselines ship an unwrapped FDT that is kept byte-for-byte.
    dtb_patched = work / "dtb.patched"
    if profile["kind"] == "hos":
        try:
            patched, patch_info = pdtb.patch_wrapped_dtb(stock.dtb_blob)
        except pdtb.DtbPatchError as exc:
            raise ProfileError(f"{profile_id}: cannot patch stock DTB: {exc}") from exc
        shared = manifest["shared_dtb"]
        shared_path = device_dir / shared["path"]
        if not shared_path.is_file():
            raise ProfileError(f"missing shared DTB {shared['path']}")
        shared_bytes = shared_path.read_bytes()
        if len(shared_bytes) != shared.get("size", len(shared_bytes)) or \
                hashlib.sha256(shared_bytes).hexdigest() != shared["sha256"]:
            raise ProfileError("shared DTB does not match the pinned manifest hash")
        if stock.dtb_blob != shared_bytes:
            raise ProfileError(
                f"{profile_id}: stock image DTB {hashlib.sha256(stock.dtb_blob).hexdigest()} "
                f"does not match the shared wrapped DTB {shared['sha256']}"
            )
        if len(stock.dtb_blob) - len(patched) != 16 or patched[-64:] != stock.dtb_blob[-64:]:
            raise ProfileError(f"{profile_id}: unexpected DTB patch result")
    else:
        if len(stock.dtb_blob) < 40 or stock.dtb_blob[:4] != b"\xd0\x0d\xfe\xed":
            raise ProfileError(
                f"{profile_id}: AOSP stock DTB is not a raw FDT (magic {stock.dtb_blob[:4].hex()})"
            )
        try:
            patched, _patch_info = pdtb.patch_raw_fdt_if_present(stock.dtb_blob)
        except pdtb.DtbPatchError as exc:
            raise ProfileError(f"{profile_id}: cannot patch AOSP raw FDT: {exc}") from exc
    dtb_patched.write_bytes(patched)

    # Bootconfig: HOS stock images carry none; AOSP carries its own imported file.
    stock_bootconfig = stock.raw[
        stock.bootconfig_start:stock.bootconfig_start + stock.bootconfig_size
    ]
    bootconfig_out = work / "bootconfig"
    if profile.get("bootconfig"):
        bootconfig_src = device_dir / profile["bootconfig"]
        if not bootconfig_src.is_file():
            raise ProfileError(f"{profile_id}: missing bootconfig {profile['bootconfig']}")
        bootconfig_bytes = bootconfig_src.read_bytes()
        if bootconfig_bytes != stock_bootconfig:
            raise ProfileError(
                f"{profile_id}: bootconfig file does not match the stock image's bootconfig section"
            )
    else:
        if stock.bootconfig_size != 0:
            raise ProfileError(
                f"{profile_id}: stock image carries a bootconfig but the profile has no bootconfig input"
            )
        bootconfig_bytes = b""
    bootconfig_out.write_bytes(bootconfig_bytes)

    fingerprint = vbt.avb_property(str(stock_path), "com.android.build.vendor_boot.fingerprint")
    if not fingerprint:
        raise ProfileError(
            f"{profile_id}: stock image has no readable AVB footer fingerprint; refusing a guessed identity"
        )
    pinned_fp = profile.get("avb_fingerprint")
    if pinned_fp:
        if fingerprint != pinned_fp:
            raise ProfileError(
                f"{profile_id}: stock AVB fingerprint {fingerprint!r} != pinned {pinned_fp!r}"
            )
    else:
        for other_id, other in manifest["profiles"].items():
            if other_id != profile_id and other.get("avb_fingerprint") == fingerprint:
                raise ProfileError(
                    f"{profile_id}: imported stock fingerprint equals the {other_id} profile; "
                    "refusing to mix firmware profiles"
                )

    result = {
        "id": profile_id,
        "title": profile["title"],
        "os": profile["os"],
        "os_version": profile["os_version"],
        "region": profile["region"],
        "kind": profile["kind"],
        "file_tag": profile["file_tag"],
        "stock_path": str(stock_path),
        "stock_source": profile["stock_image"],
        "stock_source_encoding": profile.get("stock_image_encoding", "raw"),
        "stock_sha256": stock_sha,
        "stock_fingerprint": fingerprint,
        "platform_cpio_path": str(cpio_path),
        "platform_source": profile["platform"],
        "platform_cpio_sha256": cpio_sha,
        "platform_encoding": profile["platform_encoding"],
        "module_count": module_count,
        "module_vermagic": next(iter(vermagics)) if len(vermagics) == 1 else "",
        "observed_vermagics": vermagics,
        "dtb_patched_path": str(dtb_patched),
        "stock_dtb_sha256": hashlib.sha256(stock.dtb_blob).hexdigest(),
        "bootconfig_path": str(bootconfig_out),
        "bootconfig_source": profile.get("bootconfig", ""),
        "bootconfig_bytes": len(bootconfig_bytes),
        "avb_fingerprint": fingerprint,
    }
    (work / "profile.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def _expected_platform_cpio(prepared: dict, strip_avb: bool) -> bytes:
    raw = Path(prepared["platform_cpio_path"]).read_bytes()
    if prepared["kind"] == "hos":
        sanitized, _stats = spc.sanitize_platform_cpio(
            raw, expected_modules=prepared["module_count"]
        )
        expected = sanitized
    else:
        expected = raw
    if strip_avb:
        expected, _removed = sfa.rewrite_cpio_strip_avb(expected)
    return expected


def verify_image(profile_id: str, image_path: Path | str, variant: str,
                 device_dir: Path = DEVICE_DIR, manifest: dict | None = None,
                 strip_avb: bool | None = None) -> dict:
    device_dir = Path(device_dir)
    manifest = manifest or load_manifest()
    if variant not in ("ENABLED", "DISABLED"):
        raise ProfileError("variant must be ENABLED or DISABLED")
    if strip_avb is None:
        strip_avb = variant == "DISABLED"
    with tempfile.TemporaryDirectory(prefix="rodin-profile-verify-") as tmp:
        work = Path(tmp)
        prepared = prepare_profile(profile_id, work, device_dir, manifest)
        stock = vbt.VendorBoot(prepared["stock_path"])
        out_path = Path(image_path)
        size = out_path.stat().st_size
        if size != 67108864:
            raise ProfileError(f"image is {size} bytes, expected 67108864")
        out = vbt.VendorBoot(str(out_path))
        if out.version != 4 or out.page_size != 4096:
            raise ProfileError("unexpected image header version/page size")
        types = [e["type"] for e in out.ramdisks]
        if types != [1, 2]:
            raise ProfileError(f"expected platform+recovery fragments, got types {types}")
        expected_dtb = Path(prepared["dtb_patched_path"]).read_bytes()
        if out.dtb_blob != expected_dtb:
            raise ProfileError("image DTB/wrapper is not the profile's patched stock DTB")
        expected_bootconfig = (stock.raw[
            stock.bootconfig_start:stock.bootconfig_start + stock.bootconfig_size
        ])
        got_bootconfig = out.raw[
            out.bootconfig_start:out.bootconfig_start + out.bootconfig_size
        ]
        if out.bootconfig_size != len(expected_bootconfig) or got_bootconfig != expected_bootconfig:
            raise ProfileError("image bootconfig does not match the profile's stock bootconfig")
        plat = out.ramdisks[0]["data"]
        if prepared["kind"] == "aosp":
            if plat[:4] != b"\x02\x21\x4c\x18":
                raise ProfileError("AOSP platform fragment must be LZ4 legacy")
            plat_cpio = _run(["lz4", "-d", "-c", "-"], input_bytes=plat)
        elif prepared["kind"] == "universal":
            if plat[:4] != b"\x28\xb5\x2f\xfd":
                raise ProfileError("Universal platform fragment must be zstd")
            plat_cpio = _run(["zstd", "-d", "-c"], input_bytes=plat)
        elif plat[:4] == b"\x28\xb5\x2f\xfd":
            plat_cpio = _run(["zstd", "-d", "-c"], input_bytes=plat)
        else:
            plat_cpio = _run(["lz4", "-d", "-c", "-"], input_bytes=plat)
        expected_cpio = _expected_platform_cpio(prepared, strip_avb)
        if plat_cpio != expected_cpio:
            raise ProfileError(
                f"platform fragment content does not match the {variant} payload for {profile_id}"
            )
        rec = out.ramdisks[1]["data"]
        if rec[:4] == b"\x28\xb5\x2f\xfd":
            rec_cpio = _run(["zstd", "-d", "-q", "-c", "-"], input_bytes=rec)
        elif rec[:4] == b"\x02\x21\x4c\x18":
            rec_cpio = _run(["lz4", "-d", "-c", "-"], input_bytes=rec)
        else:
            raise ProfileError("recovery fragment is neither zstd nor LZ4 legacy")
        if not rec_cpio.startswith(b"070701") and not rec_cpio.startswith(b"070702"):
            raise ProfileError("recovery fragment is not a newc CPIO archive")

        data = out.raw
        has_footer = len(data) >= 256 and data[-64:-60] == vbt.AVB_FOOTER_MAGIC
        if variant == "ENABLED":
            if not has_footer:
                raise ProfileError("ENABLED image has no AVB footer")
            got_fp = vbt.avb_property(str(out_path), "com.android.build.vendor_boot.fingerprint")
            if got_fp != prepared["stock_fingerprint"]:
                raise ProfileError(
                    f"image AVB fingerprint {got_fp!r} != stock {prepared['stock_fingerprint']!r}"
                )
        else:
            if has_footer:
                raise ProfileError("DISABLED image unexpectedly carries an AVB footer")
        return {
            "profile": profile_id,
            "variant": variant,
            "image_sha256": _sha256_file(out_path),
            "stock_sha256": prepared["stock_sha256"],
            "platform_cpio_sha256": prepared["platform_cpio_sha256"],
            "module_count": prepared["module_count"],
            "avb_fingerprint": prepared["stock_fingerprint"],
            "image_size": size,
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p_list = sub.add_parser("list-profiles", help="resolve a --profile selection")
    p_list.add_argument("--selection", default="hos")
    p_list.add_argument("--device-dir", default=str(DEVICE_DIR))
    p_list.add_argument("--manifest", default=str(MANIFEST_PATH))
    p_prep = sub.add_parser("prepare", help="validate and materialize one profile")
    p_prep.add_argument("--profile", required=True)
    p_prep.add_argument("--work-dir", required=True)
    p_prep.add_argument("--device-dir", default=str(DEVICE_DIR))
    p_prep.add_argument("--manifest", default=str(MANIFEST_PATH))
    p_verify = sub.add_parser("verify-image", help="verify a built image against its profile")
    p_verify.add_argument("--profile", required=True)
    p_verify.add_argument("--image", required=True)
    p_verify.add_argument("--variant", choices=("ENABLED", "DISABLED"), required=True)
    p_verify.add_argument("--strip-avb-fstab", dest="strip_avb_fstab",
                          action="store_true", default=None,
                          help="image platform has first-stage AVB fstab flags stripped")
    p_verify.add_argument("--no-strip-avb-fstab", dest="strip_avb_fstab",
                          action="store_false",
                          help="image platform keeps the stock first-stage AVB fstab flags")
    p_verify.add_argument("--device-dir", default=str(DEVICE_DIR))
    p_verify.add_argument("--manifest", default=str(MANIFEST_PATH))
    p_check = sub.add_parser("check-manifest", help="validate the profile manifest and committed inputs")
    p_check.add_argument("--device-dir", default=str(DEVICE_DIR))
    p_check.add_argument("--manifest", default=str(MANIFEST_PATH))
    p_check.add_argument("--skip-optional", action="store_true")
    p_src = sub.add_parser("check-aosp-source", help="reject a HyperOS stock image as an AOSP source")
    p_src.add_argument("source")
    p_src.add_argument("--manifest", default=str(MANIFEST_PATH))

    args = ap.parse_args(argv)
    try:
        if args.command == "list-profiles":
            manifest = load_manifest(args.manifest)
            selected, skipped = select_profiles(manifest, args.selection, Path(args.device_dir))
            for pid in skipped:
                print(
                    f"== profile {pid} skipped: no imported inputs. "
                    "Import a matching ROM vendor_boot with "
                    "tools/import-aosp-vendor-boot.sh <vendor_boot.img>",
                    file=sys.stderr,
                )
            for pid in selected:
                print(pid)
            return 0
        if args.command == "prepare":
            result = prepare_profile(
                args.profile, Path(args.work_dir), Path(args.device_dir),
                load_manifest(args.manifest)
            )
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.command == "verify-image":
            result = verify_image(
                args.profile, Path(args.image), args.variant,
                Path(args.device_dir), load_manifest(args.manifest),
                strip_avb=args.strip_avb_fstab,
            )
            print(json.dumps(result, sort_keys=True))
            return 0
        if args.command == "check-manifest":
            manifest = load_manifest(args.manifest)
            with tempfile.TemporaryDirectory(prefix="rodin-profile-check-") as tmp:
                for pid, profile in manifest["profiles"].items():
                    if profile.get("optional") and args.skip_optional:
                        continue
                    if profile.get("optional"):
                        inputs = [Path(args.device_dir) / profile["stock_image"],
                                  Path(args.device_dir) / profile["platform"]]
                        if not all(p.is_file() for p in inputs):
                            print(f"   {pid}: optional profile not imported (skipped)")
                            continue
                    result = prepare_profile(pid, Path(tmp), Path(args.device_dir), manifest)
                    print(
                        f"   {pid} ({result['file_tag']}): stock {result['stock_sha256'][:12]}…, "
                        f"platform {result['platform_cpio_sha256'][:12]}…, "
                        f"{result['module_count']} modules, "
                        f"vermagic {result['module_vermagic'] or '(mixed)'}, "
                        f"fingerprint {result['avb_fingerprint']}"
                    )
            return 0
        if args.command == "check-aosp-source":
            manifest = load_manifest(args.manifest)
            src = Path(args.source)
            if not src.is_file():
                raise ProfileError(f"{src}: not a file")
            sha = _sha256_file(src)
            try:
                stock = vbt.VendorBoot(str(src))
            except SystemExit as exc:
                raise ProfileError(f"{src}: not a vendor_boot image: {exc}") from exc
            by_type = {entry["type"]: entry for entry in stock.ramdisks}
            if 1 not in by_type:
                raise ProfileError(f"{src}: missing type-1 platform ramdisk")
            platform_sha = hashlib.sha256(
                _decompress_stock_platform(by_type[1]["data"])
            ).hexdigest()
            fingerprint = vbt.avb_property(
                str(src), "com.android.build.vendor_boot.fingerprint"
            )
            hos_baselines = [
                (pid, profile)
                for pid, profile in manifest["profiles"].items()
                if profile.get("kind") == "hos"
            ] + [
                (entry["id"], entry)
                for entry in manifest.get("legacy_hos_baselines", [])
            ]
            for pid, profile in hos_baselines:
                if profile.get("stock_image_sha256") == sha:
                    raise ProfileError(
                        f"{src}: this is the {pid} HyperOS stock image, not an AOSP ROM vendor_boot"
                    )
                if profile.get("platform_cpio_sha256") == platform_sha:
                    raise ProfileError(
                        f"{src}: its platform CPIO matches the {pid} HyperOS profile; "
                        "never share a HyperOS platform with the AOSP profile"
                    )
                if fingerprint and profile.get("avb_fingerprint") == fingerprint:
                    raise ProfileError(
                        f"{src}: its AVB fingerprint matches the {pid} HyperOS profile; "
                        "import a genuine AOSP ROM vendor_boot"
                    )
            print(
                f"source not a pinned HyperOS input: stock sha256 {sha}, "
                f"platform {platform_sha}"
            )
            return 0
    except (ProfileError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
