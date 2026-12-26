# proprietary/ — where the recovered ROM blobs live

This directory is populated. The current copy inventory has 40 listed inputs
and three MiTEE `.ta` files (checked 2026-11-02). `vendor-blobs.mk` skips missing
inputs; a successful build or a zero-missing inventory is **not** runtime proof.

## Why they are needed

On rodin the recovery environment has to talk to the MiTEE stack to unlock
FBE-encrypted `/data`, and to the Xiaomi touch service to get a touchscreen.
Both are vendor binaries that are not built from the recovery sources.

## How to fill this directory

The helper reads the path/remap lists from `vendor-blobs.mk`. TA files are copied
separately because the makefile expands the TA directory with a wildcard.
Use only your independently verified matching firmware region and revision.
The helper cannot authenticate a dump; never mix `WOJMIXM` and `WOJCNXM`.

```bash
# what is present / missing right now
tools/collect-blobs.sh --check

# From your own matching firmware dump (changes local inputs)
tools/collect-blobs.sh --from-dump /path/to/extracted/rom
```

Community ports are design references only. `--from-orangefox` and `--ref` now
fail before cloning or copying; an existing ignored `.collect-cache` is untouched.
The synthetic collector tests do not import real firmware or community binaries.

## Outstanding runtime gates

* The six packaged TEE/touch binaries lack service definitions in the audited
  historical startup graph. Do not activate them with guessed labels/permissions.
* TouchReport contains absolute `/odm/lib64` dlopen paths, while the copy rules
  install its libraries under `/system/lib64/rodin-touch`. Embedded RUNPATH does
  not rewrite an absolute dlopen request. The touch service's own dependency
  libraries are now installed in that same directory, which its RUNPATH names.
* KeyMint's `libtrusty.so` is now copied from `vendor/lib64`, and the
  firmware-built TEE blobs search the firmware's `/system/lib64` before PBRP's
  Android 14 copies (their C++ imports need the firmware libc++). Weaver still
  needs the firmware's `libhardware_legacy.so` and
  `android.system.suspend-V1-ndk.so`: they are not in this folder, the rules for
  them are guarded, and `tools/collect-blobs.sh --from-dump <matching dump>`
  supplies them. Until then the isolated candidate fails its closure check.
* Three TAs at `/vendor/mitee/ta` do not certify complete UUID coverage, signed-TA
  acceptance, rollback state or persistent-store access. Preserve original MiTEE
  paths; never redirect/reset secure storage just to make a startup check pass.
* VINTF placement must match the actual selected manager API: stock recovery
  reads `/system/etc/vintf`, unlike ordinary Android VINTF. Do not call stock
  `/system` device fragments malformed or assume `/vendor` fragments are visible.

Evidence and the proposed ownership gates are recorded in
`.planning/reviews/rodin-vintf-tee-touch-REVIEW.md` and
`.planning/reviews/rodin-second-stage-CONTRACT.md` at the repository root.

## Notes

* Paths here mirror the ROM layout (`odm/...`, `vendor/...`).
* Check actual packed modes, owners, symlinks, ELF closure, dlopen paths, imported
  service definitions and device-node access before proposing a hardware test.
  Host `/sdcard` modes alone do not describe mkbootfs output.
* Do not redistribute files without permission; a private repository does not
  itself grant redistribution rights. FBE, touch and hardware boot remain unproven.
