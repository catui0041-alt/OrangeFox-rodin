# rodin recovery second-stage ownership / pre-build contract

**Proposed design, not an implemented migration or flash approval.**
2026-11-02. This document turns the successful-port review into explicit gates;
it does not activate HALs, modify PLATFORM, patch modules or start a build.

## Intended candidate — changed 2026-11-03

**Decision: build from official OrangeFox `fox_16.0` (AOSP `android-16.0.0_r1`,
API 36), not from a PBRP-native second stage.** The installed generic first
stage is API 36; PBRP has no Android 15/16 source branch, so a PBRP-native
second stage would force an unproven API 36 → 34 init handoff. `fox_16.0`
removes that handoff. See `rodin-orangefox-fox16-REVIEW.md`.

The runtime contract below still applies; only the source owner changes. Keep
the stock-init/private-runtime ISOLATED output as a diagnostic comparison, not
the default release architecture. Existing HOS/alias outputs still use the old
mixed layout; changing packaging staging alone does not change that ownership
or certify boot. The OrangeFox product/board drafts
(`twrp_rodin.mk`, `fox_rodin.mk`) and the packer
(`tools/make-orangefox-vendor-boot.sh`) exist as unbuilt source, but no
OrangeFox build, artifact or flash exists yet.

### Source identity — recorded 2026-11-03

Official OrangeFox source is **R12.0**, not R12.1. `FOX_INTERNAL_RELEASE := R12.0`
is identical on `fox_12.1`, `fox_14.1`, `fox_16.0` and `fox_16.0_wifidev`, and
`vendor/recovery` `main` line 37 in `OrangeFox_vendor.sh` says the same. The
release commit is `4d65aa1 R12`. Branch numbers (`fox_12.1`, `fox_14.1`,
`fox_16.0`) name the AOSP base, so `fox_16.0` is the newest base and the
correct target for this API 36 first stage. R12.1 appears only in
unofficial/community builds; do not describe our build as R12.1.

| Component | Proposed owner / acceptance condition |
|---|---|
| Generic first-stage `/init` | Supplied image is tester-confirmed installed; Android 16 payload / Android 15 AVB identity conflict is the observed baseline. Active slot and measured bootloader order still required |
| Firmware fstab, DTB/wrapper, module metadata and normal-boot support | Exact matching stock baseline, with retained bytes/modes/symlinks/owners checked |
| Recovery second-stage init, rc graph, ueventd, linker and common system libraries | One compatible source-built PBRP set; no unreviewed stock/PBRP substitution |
| Recovery service managers, keystore2, recovery, ADB and Fastbootd | Compatible with that set, unique imported service ownership and real prerequisites |
| Vendor TEE/eSE/touch programs and libraries | Independently verified matching payload, per-process ABI/path contract; no global libc++ mixing |
| VINTF fragments | Locations/merge appropriate to the actual chosen recovery manager API, not normal-Android assumptions |
| SCP/touch recovery modules | Disabled and fail-closed until independent KMI/hardware prerequisites are established |

No binary patch, permissive-policy workaround, forced module loading or external
region payload substitution is authorized by this design proposal.

## Gates before launching the next cloud build

These are **review gates**, not all automated today. The current ELF validator
does not implement them; a CI success cannot be cited as satisfying this list.

The cloud path exists as `.github/workflows/orangefox-build.yml` but has never
been dispatched. It is manual-only, pins the six reviewed revisions, asserts
the R12.0 source identity, builds `vendorbootimage`, runs
`make-orangefox-vendor-boot.sh`, and uploads only after the static checks. The
default runner is Avrea's 16-vCPU label (its GitHub App must be installed, or
the job queues); 8/32-vCPU and hosted `ubuntu-24.04` are alternatives, and a
billed persistent disk is an explicit opt-in because Avrea does not document
the scratch-disk size. No gate below is closed by the workflow file existing.

### G0 — firmware / first-stage evidence — PARTIAL

The supplied `/storage/emulated/0/HyperOS4_Rodin/images/init_boot.img` is now
available and statically inspected. Its sibling vendor_boot exactly matches the
committed Global baseline. The tester confirms this bundle is the one installed
on the test device, so its Android 16/API 36 generic first stage with Android 15
footer properties is the observed baseline; this is not an untouched stock pair.
Sibling vbmeta headers have verification-disabled flags and stale signatures.
See `rodin-init-boot-REVIEW.md`. Do not infer official stock provenance.

Still obtain the tester's current active slot, exact ROM build revision, exact
hanging filename/checksum and available bootloader/kernel/init logs. The supplied
regular, statically linked `/init` hands off to `/system/bin/init selinux_setup`;
final boot arguments, ramdisk ordering and real LK selection remain unresolved.
Preserve the matching installed rollback. Neither guessed properties nor another
port's unified-region claim substitutes for these inputs; never mix MIXM and
CNXM.

Measured 2026-11-03 from the stock Global 302 platform `prop.default`:
`ro.build.version.sdk=35`, `ro.build.version.release=15`, and the effective
`ro.product.first_api_level=35` (a `34` line earlier in `sysprop.txt` is
overridden). The product therefore uses `PRODUCT_SHIPPING_API_LEVEL := 35`.
This is a property measurement, not boot evidence, and it does not change the
API 36 identity of the generic first-stage `/init`.

### G1 — coherent second-stage ownership — BLOCKED

Pin the OrangeFox `fox_16.0` source revisions/build flags (manifest
`64cf55fb...`, `bootable/recovery` `0f7831d3...`, `build/make` `1bffc009...`,
`build/soong` `6dc77879...`, `vendor/twrp` `3e0b71f4...`, and the resolved
`vendor/recovery` `main` commit `428b7583...`). Compare full merged path
ownership, service manager/VINTF API, libc/C++ ABI, linker namespace config,
init rc and policy. Include the verified generic ramdisk's
snapuserd/toolbox/applications and rc, not only PLATFORM+RECOVERY; the supplied
generic image contains no second-stage init. Record first-stage/second-stage
Android API levels: the supplied generic `/init` is static API 36, `fox_16.0`
builds an API 36 second stage, and PLATFORM init is API 35. A PBRP-native second
stage would instead be API 34 (the PBRP manifest has no Android 15/16 branch;
`android-14.0` is AOSP `android-14.0.0_r17`), which is why the OrangeFox
direction was chosen. The static API 36 `FirstStageMain` → `selinux_setup`
interface found no concrete blocker, but this is not a boot proof. Also account
for generic-last applet symlinks shadowing
`getprop`/`setprop`/`start`/`stop`/`getevent`/`modprobe`, and for the imported
generic `snapuserd.rc`. Reject duplicate active service ownership, unsupported
dependency fallbacks and required programs without imported definitions. The
product/board draft now pins the OrangeFox product shape
(`twrp_rodin.mk`/`fox_rodin.mk`, API 35, Global 302), but it has not been
compiled, so merged path ownership is still unaudited. No migration has been
made.

### G2 — deliberate PLATFORM treatment — BLOCKED

If stock recovery duplicates must be removed, first define an explicit removal
allowlist and reason per path. Compare every retained normal-boot entry's bytes,
type/mode, owner, symlink target and module metadata against the matching stock
archive. Reject nonallowlisted changes. Keep first-stage fstab/DTB wrapper and
firmware identity coherent. Full stock preservation and blind pruning are both
unproven boot strategies; no sanitation list is approved yet.

### G3 — complete startup / VINTF / TEE contract — BLOCKED

Require the resolved imports/triggers and unique owners for primary services,
managers, keystore2 and each required vendor service. Check executable paths and
actual archive metadata; prove binder/hwbinder/vndbinder availability, temporary
keystore ownership and correct classes/explicit or interface-driven starts.
Use the actual manager's VINTF API to verify declaration visibility and conflicts,
then applicable host `checkvintf`/matrix checks; a generic XML parse is not enough.

Close full ELF/versioned and executed dlopen dependencies, not just the current
conditional entrypoint subset. Verify TEE device/persist/RPMB access, TA UUID
coverage and original secure-storage paths/permissions. Counted TAs and direct
UUID byte matches are insufficient. No guessed service startup, insecure chmod,
persist redirect, `deleteAllKeys` opt-in or data wipe is allowed.

### G4 — required touch / module policy — BLOCKED

Resolve the absolute `/odm/lib64` TouchReport requests and split `/touch/lib64`
dependencies using a measured path/runtime design, without changing unrelated
processes' libc++. Identify the actual controller/algorithm/plugins, required
firmware and device nodes, and define a complete readiness barrier.
Keep the loader disabled unless independently verified live exported CRCs,
dependencies/signatures, SCP firmware/reserved memory and initialization evidence
justify a separately reviewed recovery-only strategy. Partial CRC agreement is
not permission to load. No external module patch has been imported.

### G5 — reproducible, fail-closed packaging — PARTIAL

Local packer changes now stage roots and all requested outputs privately; failed
checks do not publish legacy files or mutate the build root. Final publication
is not an atomic directory transaction; require successful script exit plus
checksums, especially after a copy/I/O failure. Tests verify staged control flow
with synthetic fragments, including AVB-enabled/disabled separation and stale
HOS-alias rejection in AOSP-only runs. Required secure-element UBSan dependency
is no longer trimmed. This is not real image/AVB or startup validation.

The OrangeFox packer (`make-orangefox-vendor-boot.sh`) adds a second,
independent path: it copies the recovery root, refuses a recovery-side
`first_stage_ramdisk/fstab.mt6899`, verifies the stock platform is the
244-module Global 302 table with `mi_ext`, keeps the DTB/wrapper
byte-identical, and publishes only after the container and AVB checks pass.
Three regression tests cover a no-AVB repack, the fstab-shadow refusal and the
missing-essentials refusal.

That path has now run end to end on a real build: run 46431159944 produced a
67,108,864-byte image, recovery fragment 42,283,036 bytes, platform 17,369,432
bytes, combined 59,652,468 bytes under the 62,000,000-byte guard, DTB/wrapper
byte-identical, bootconfig unchanged, unsigned AVB NONE footer with the stock
fingerprint, and `verify_image` success. The downloaded artifact matched its
SHA-256 `75385bad7241434f1b0207ea19bdcec5f32f171c42491ead24758968ae784c2e`;
its recovery ramdisk contains the expected entrypoints and exactly seven
modules. This proves compilation, packing and static container checks, not
startup or hardware behaviour.

Still required: inspect the packed candidate after G0–G4 review and complete
startup/ABI/VINTF validation, then make required-feature failures block
publication. The current diagnostics flag only gates its ELF subset; legacy
non-diagnostic outputs do not acquire full runtime validation from this staging
change.

## After a candidate build, before a hardware test

1. Audit actual checksums (including alias/consolidated file), AVB NONE footer and
   matching fingerprint, v4 fragment metadata/board IDs, DTB wrapper and budgets.
2. Repeat G1–G4 checks on the **packed** archive, not source or a limited probe.
3. Agree one rollback-capable test; hardware GUI/display/touch/USB/FBE/Fastbootd
   and normal Android boot remain pending until measured on this candidate.
4. No wipes, bootloader locking, unrelated partition writes or forced module
   loads. Missing tester evidence is a blocker, not an invitation to flash more.

Both AOSP variants remain separately blocked on an actual matching AOSP ROM
vendor_boot baseline. Four filenames are not proof of four compatible profiles.
