---
status: investigating
trigger: "Latest build hangs at POCO logo; an older CLEAN image boots Android but recovery is black and falls back to Android."
created: 2026-11-02
updated: 2026-12-13
---

## Symptoms

- Expected: normal Android boot remains working, and recovery boot opens PBRP.
- Latest tested build: run 41449503448 (commit 6b3f3e8); tester reports a POCO-logo hang. Exact release variant has not been confirmed.
- Older tested image: `vendor_boot-rodin-DIAG-ZSTD-PBRP-CLEAN.img` from run 41341683559 (d5005af). Android reaches the home screen; recovery boot shows black, then restarts into Android.
- Original stock vendor_boot: Android and the factory recovery both work.
- User initially called the older tested file "2 zstd", but later supplied the CLEAN filename. Do not attribute this result to `DIAG-ZSTD-STOCKRECOVERY` without another confirmation.

## Current Focus

hypothesis: Correcting private ELF selection is insufficient while recovery second-stage startup, unmodified SCP/touch modules and generic init_boot baseline/bootloader identity remain unresolved. The supplied generic image has Android 16 payload metadata despite Android 15 AVB properties.
test: Close the explicit second-stage ownership gates, using actual cached startup/VINTF/TA/dlopen evidence and matching generic init_boot; keep module startup fail-closed.
expecting: Separate source-confirmed gaps from maintainer reports and unproven hardware root causes. No external patches or region payloads are imported.
next_action: The 2026-12-13 logcat shows the device now runs Chinese Android 17 `OS4.0.3.0.XOJCNXM` (SDK 37, kernel 6.6.144), not the Global Android 15 `OS3.0.302.0.WOJMIXM` baseline used for the current image. Restore the exact matching stock vendor_boot for the installed firmware first, then obtain that firmware's full vendor_boot/DTB/vendor_dlkm/odm_dlkm/prop.default dump and rebuild before any further flash. Capture the actual recovery attempt separately (pstore/LK/UART) because this logcat is normal Android only.

## Evidence

- timestamp: 2026-11-02
  checked: GitHub API and build log for run 41449503448.
  found: Build succeeded. Only HOS AVB-enabled/disabled and the historical alias were produced. There is no diagnostics block; diagnostics defaults to false for push builds.
  implication: Latest release images still use the uncleaned recovery fragment. Commit 0da9ef3 changes CLEAN diagnostics only, so this release is not a test of the cleanup correction.

- timestamp: 2026-11-02
  checked: Tester clarification and commit history.
  found: Old CLEAN booted Android but did not show recovery. Run 41341683559 predates the RECOVERY_OWNED_PATHS keep-list (0da9ef3).
  implication: Do not claim PBRP recovery was tested successfully, or that zstd is conclusively exonerated for every boot mode.

- timestamp: 2026-11-02
  checked: Workflow dispatch.
  found: Run 41527974781 started on main with diagnostics=true, sign_image=true, android-14.0 and build_jobs=4.
  implication: This run was subsequently cancelled by this session after discovering that the CLEAN library ABI is also incompatible; do not use it as a fix.

- timestamp: 2026-11-02
  checked: Actual ELF symbols and dependency closure from cached platform/PBRP archives; GNU_IFUNC rows handled correctly.
  found: Corrected CLEAN lacks PBRP's fs_mgr_do_mount signature and minuitwrp's android_memset16/32. The unclean closure also falls back to stock protobuf, requiring a C++ symbol missing from PBRP libc++. Stock init's original closure has no missing libraries or symbols.
  implication: Add private PBRP libraries and stop trimming protobuf. These are confirmed static ABI problems, not a complete hardware root-cause diagnosis.

- timestamp: 2026-11-02
  checked: Binary stock sepolicy using offline libsepol access queries, and official Android 15 bionic source.
  found: init -> recovery/adbd/fastbootd process:noatsecure is DENY for all three. LD_LIBRARY_PATH is ignored when AT_SECURE is set. Cancelled run 41529988109 before recommending an artifact.
  implication: f62c2be is not a flash-ready fix. Local revision embeds RUNPATH instead; service definitions contain no LD environment override.

- timestamp: 2026-11-02
  checked: Stock linker64 --list in a temporary chroot without hardware mounts or LD variables; tightened static validator.
  found: Embedded RUNPATH selects private libraries for recovery/adbd/fastbootd and stock libraries for init. Old cached recovery lacks PBRP protobuf: revised validator rejects its fallback to stock protobuf and missing C++ symbol instead of adding a second libc++ to conceal it.
  implication: This proves library selection and negative static coverage, not successful relocation/constructors or a new flashable image.

- timestamp: 2026-11-02
  checked: Pinned woshimaniubi8/NEESCHAL source, Global module hashes and local SCP disassembly/DTB.
  found: Local SCP/Goodix/FocalTech match the reference's unmodified Global input hashes. References use recovery-only SCP no-op/offload-disabled modules; local SCP still dereferences its region pointer and offline DTB lacks the referenced reserved-memory compatible node.
  implication: Withdraw automatic recovery module startup. Disable the service and make its helper diagnostic-only; no module patch imported. Live bootloader memory changes and tester panic remain unconfirmed.

- timestamp: 2026-11-02
  checked: Official Android generic/vendor ramdisk ordering and first_stage_init/util source; local stock PLATFORM and recovery rc.
  found: Generic /init is loaded last, normally from init_boot; /system/bin/init supplies recovery second-stage init. Matching init_boot is unavailable. Local PLATFORM retains device VINTF fragments under /system (subsequently confirmed intentional for the stock recovery API); full TouchReport/TEE startup remains absent.
  implication: Stock-init/private-library isolation is not a complete recovery architecture. Do not claim the historical hangs are explained solely by PBRP init replacement, pruning or compressed size.

- timestamp: 2026-11-02
  checked: woshimaniubi8 issue #1, dated releases, RooTurkk README/release metadata.
  found: Maintainer screenshots show Fastbootd enumeration and is-userspace=yes after a reported fix; another publisher reports FBE/MTP/ADB/system reboot for a credited older Global image. No reporter retest appears in issue comments, and source/release evidence covers distinct revisions.
  implication: Other ports supply useful staged evidence but do not certify our image or authorize importing their firmware. No new cloud build started.

- timestamp: 2026-11-02
  checked: Local recovery/stock __versions sections and pinned Android common kernel module/version.c.
  found: All seven recovery modules agree with stock on module_layout=4e276f37; 650 shared per-module imported CRCs agree, out of 766 versioned imports. Common same_magic ignores release strings when CRCs are present.
  implication: Correct the blanket vermagic rejection warning. This partial comparison does not validate live exports, dependencies, signatures or SCP initialization; keep the loader disabled.

- timestamp: 2026-11-02
  checked: Read-only default init import/service declaration audit of cached PBRP cpio 9181ed3c33a161bab3b1e6143281331f10f5e2b945eddc6c712712afb14f3687 and an rc-only stock-init source projection.
  found: Six TEE/touch binaries lack service definitions. Duplicate servicemanager retains the PBRP recovery domain. keystore2 has an explicit start but its tmp database directory is absent from the stock-init projection; binder setup is incomplete.
  implication: Recommend planning a coherent source-built PBRP second-stage runtime instead of accumulating stock-init compensations. This projection is not a packed candidate and does not prove actual trigger execution or a hardware root cause.

- timestamp: 2026-11-02
  checked: Extended ELF validator, real cached limited RUNPATH probe, unit suite and tree syntax discovery.
  found: Guest symlink loops no longer falsely pass; managers/keystore/logd and named packaged vendor services are checked. Actual cached protobuf mismatch is still rejected. 32 tests and 90 project-tree checks pass; older counts included ignored reference-cache syntax checks.
  implication: Stronger negative/static verification, not boot approval. Reference cache was not deleted or imported; no new cloud build or partition operation occurred.

- timestamp: 2026-11-02
  checked: Full historical cpio merge, local vendor ELF strings/UUID bytes and pinned Android 15 libvintf/recovery servicemanager/fs_config source.
  found: Stock manager uses VintfObjectRecovery, which intentionally reads /system fragments; our five /vendor security fragments are outside that API's scan. Cached six entrypoints are 0755, not the host's 0660. Two direct TA UUID correlations were found, but authentication/coverage/device permissions remain unverified. TouchReport requests absolute ODM paths absent from the guest map; several cached vendor dependency/ABI gaps remain.
  implication: Correct the blanket VINTF placement concern and source-mode inference. Do not activate services, redirect secure storage or globally mix libc++ to conceal these gaps. Record an explicit unimplemented ownership/pre-build contract.

- timestamp: 2026-11-02
  checked: Packer/collector control flow and synthetic negative regression fixtures before and after local fixes.
  found: Old packer mutated its input root, emitted HOS before diagnostic failure and could alias a stale HOS image in AOSP-only runs. New disposable staging preserves inputs and previous outputs on validation failure. UBSan is no longer trimmed, forbidden fstab symlinks fail closed, community import flags are rejected and matching-dump collection copies regular TAs separately.
  implication: 41 regression tests and 92 tree checks pass with warnings; these are source/control-flow tests, not firmware/AVB/hardware validation. No external real payload, new cloud build, device operation, architecture migration, commit or push occurred.

- timestamp: 2026-11-02
  checked: Supplied init_boot 1929a905...09b5dea, sibling vendor_boot/boot/vbmeta/LK, official read-only AVB checks, independently cross-checked LZ4 decode, strict cpio inventory and AArch64 disassembly.
  found: Sibling vendor_boot equals committed d6921924...9aa85f60. Init_boot footer says Android 15 Global OS3.0.302.0 but generic build.prop says Android 16 missi and ELF note API 36. Its regular static ARM64 /init really hands off to /system/bin/init selinux_setup. Selected root-vbmeta hashes agree with the supplied files, but all three sibling vbmeta headers have flags=2 and stale self-signatures; setting only flags=0 in memory validates those signatures. LK strings show loader machinery, not actual selection/order/arguments.
  implication: File availability is resolved, stock/installed-baseline compatibility is not. This can be an intentional custom-ROM combination and does not diagnose the historical hang. G0 stays blocked. No image was modified, imported, executed or flashed; generic snapuserd/toolbox/rc must join future ownership audits. See .planning/reviews/rodin-init-boot-REVIEW.md.

- timestamp: 2026-11-03
  checked: ELF API notes, dynamic/static status and generic-last overlay resolution across the supplied generic cpio, stock PLATFORM and historical PBRP archives; platform sepolicy and rc command usage.
  found: Generic /init, toolbox_ramdisk and snapuserd_ramdisk are static API 36; PLATFORM init/recovery are dynamic API 35; historical PBRP init/recovery are dynamic API 34. Generic-last unpacking retargets getprop/setprop/start/stop/getevent/modprobe from PLATFORM toolbox (API 35) to the static API 36 toolbox_ramdisk, while system/bin/toolbox stays PBRP's. Generic snapuserd.rc is imported by the older second-stage init; PLATFORM sepolicy contains the snapuserd domain string but no task_profiles file exists in the vendor ramdisk.
  implication: Normal boot remains version-coherent after switch-root; recovery mode is an unverified API 36 first-stage / API 35-or-34 second-stage handoff. Static generic tools mean no libc/C++ mixing for them, not runtime compatibility. No execution, image change or build occurred.

- timestamp: 2026-11-03
  checked: Tester confirmation of which firmware bundle is currently installed.
  found: The exact supplied /storage/emulated/0/HyperOS4_Rodin/images bundle (Android 16/API 36 generic init_boot and byte-identical Global vendor_boot) is the one installed on the test device. Active slot and ROM build revision remain unrecorded. The validator now reports static ELF entrypoints explicitly (STATIC ... closure not applicable) and 43 regression tests plus 92 tree checks pass.
  implication: G0 moves from blocked to partial: the API 36 handoff is the real installed baseline, not a hypothetical combination. It is still not official untouched stock, and the failing recovery filename/logs remain necessary. No image, prebuilt or partition changed; no build or flash occurred.

- timestamp: 2026-11-03
  checked: PBRP manifest branch heads and default manifests; Android 16 FirstStageMain against Android 14 main/SetupSelinux from official source.
  found: PitchBlackRecoveryProject/manifest_pb has no Android 15/16 branch. android-14.0 (AOSP android-14.0.0_r17) is the newest; the PBRP branch is Android 8.1. The API 36 first stage execs the same /system/bin/init selinux_setup interface that API 34 handles. API 34 ignores the new INIT_AVB_VERSION/INIT_FIRST_STAGE_STARTED_AT/INIT_MODULE_DURATION_MS keys and /second_stage_resources, and loads the API 34 ramdisk policy, so no static blocker was found.
  implication: A PBRP-native second stage can only be API 34 under the installed API 36 first stage. This is plausible but unproven; ISOLATED (stock API 35 init + private PBRP recovery) is the alternative with a smaller init gap. Architecture choice remains explicit, not settled by packaging.

- timestamp: 2026-11-03
  checked: Official OrangeFox branch identity and the stock platform property surface.
  found: `FOX_INTERNAL_RELEASE := R12.0` is identical on fox_12.1, fox_14.1, fox_16.0 and fox_16.0_wifidev; vendor/recovery main `OrangeFox_vendor.sh` also says R12.0 (release commit `4d65aa1 R12`). Branch numbers name the AOSP base, so fox_16.0 is the newest base and not an OrangeFox release number. R12.1 exists only in unofficial/community builds. The stock Global 302 platform `prop.default` reports ro.build.version.sdk=35, ro.build.version.release=15, and an effective ro.product.first_api_level=35 (a `34` line earlier in sysprop.txt is overridden), so the product uses API 35.
  implication: The build target is official fox_16.0 at OrangeFox R12.0 with PRODUCT_SHIPPING_API_LEVEL 35, while the generic first-stage `/init` remains API 36. Property measurement is not boot evidence. No source was modified, built, imported or flashed.

- timestamp: 2026-11-03
  checked: OrangeFox product/board draft and the OrangeFox-shaped vendor_boot packer end to end against the real stock platform fragment, DTB and container parser.
  found: `twrp_rodin.mk`, `fox_rodin.mk`, `AndroidProducts.mk`, `vendorsetup.sh`, `BoardConfig.mk` and `tools/make-orangefox-vendor-boot.sh` now exist. The packer copies the recovery root, refuses a recovery-side `first_stage_ramdisk/fstab.mt6899`, proves the platform is the 244-module Global 302 table with `mi_ext`, keeps the DTB/wrapper byte-identical, strips build vbmeta, adds an unsigned AVB footer with the stock fingerprint, verifies the result and publishes atomically. Three new tests cover the no-AVB repack, the fstab-shadow refusal and the missing-essentials refusal. Full suite: 46 tests pass, 103 tree checks, 0 failures, 5 warnings.
  implication: The container/build-input path is now implemented and regression-tested; the payload and hardware path are not. The AVB-signed branch and a real OrangeFox recovery fragment remain untested (no host avbtool, no build). Product drafts are unbuilt. No image, prebuilt or partition changed; no build, commit, push or flash occurred. Verdict: NOT FLASH-READY.

- timestamp: 2026-11-30
  checked: Cloud build execution path and runner configuration for the OrangeFox product.
  found: `.github/workflows/orangefox-build.yml` is dispatch-only, pins the manifest, `bootable/recovery`, `build/make`, `build/soong`, `vendor/twrp` and resolved `vendor/recovery` commit, asserts R12.0, builds `vendorbootimage` and runs the OrangeFox packer. The default runner is `avrea-ubuntu-24.04-16-vcpu`; 8/32-vCPU and `ubuntu-24.04` are selectable. Avrea requires its GitHub App or the job stays queued, and its scratch-disk size is undocumented, so a billed 200 GB persistent disk is an explicit opt-in. ccache is now keyed by the manifest commit. The workflow has not been dispatched.
  implication: The build can be offloaded to Avrea without changing the GitHub Actions file layout, but no compile, artifact or hardware evidence exists yet. The hosted fallback may fail the 55 GiB capacity gate. No build, image, commit, push or flash occurred. Verdict: NOT FLASH-READY.

- timestamp: 2026-11-30
  checked: Avrea run 46414154544, `repo` source and a local detached-manifest reproduction.
  found: `repo sync` failed with `revision refs/heads/master in manifests not found`. `repo init -b fox_16.0` and the pinned-commit fetch succeeded, but the workflow detached `.repo/manifests` before sync. `ManifestProject` starts with `revisionExpr=refs/heads/<default branch>`, and `PreSync()` only replaces it when the checkout is on a branch; a detached manifest keeps `refs/heads/master`, which the OrangeFox repository does not have. Adding `repo sync --no-manifest-update` skips the manifest-project update and the same detached checkout syncs successfully.
  implication: The failure is a workflow ordering bug, not a GitLab outage. `--no-manifest-update` is now part of the pinned sync and a tree check requires it. No local source change beyond the workflow and verifier; no new image or flash.

- timestamp: 2026-11-30
  checked: Run 46419717082 after the detached-manifest sync fix.
  found: `repo sync --no-manifest-update` succeeded in 3m09s. The next step failed with `fatal: unable to read tree (0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2)` because repo synced with `--depth=1`: the pinned commits are ancestors whose tree objects were never downloaded. `git checkout --detach` therefore cannot materialise them.
  implication: The sync fix is correct and now proven remotely. The identity check must deepen each project before checkout. The new `pin()` helper fetches the exact commit from the project's manifest-named remote, falls back to `--unshallow`, and refuses to continue if the tree is still missing. No image was produced; no hardware action occurred.

- timestamp: 2026-11-30
  checked: OrangeFox run 46424421344 after the pinned-commit fetch fix, through step 19 `Build vendor_boot`.
  found: Steps 1–18 succeeded, including the pinned source identity and device-tree install. Compilation then failed with hundreds of `ccache: error: Read-only file system` errors on `out/soong/...` compiles. `CCACHE_DIR` was `$GITHUB_WORKSPACE/.ccache`, outside `out/`; the Soong compile sandbox makes the source tree read-only and only `out/` writable. The outside-sandbox `ccache -M`/`-z` steps had succeeded, masking the problem.
  implication: The image was never produced. The workflow now keeps `CCACHE_DIR` at `$GITHUB_WORKSPACE/OrangeFox/out/ccache`, creates it before `actions/cache/restore`, and measures capacity through the `OrangeFox` symlink. No hardware action; NOT FLASH-READY.

- timestamp: 2026-12-09
  checked: Avrea run 46431159944 after committing the ccache path fix `cf8e499`.
  found: The build completed successfully and uploaded one 64 MiB image. The packer reported recovery 42,283,036 bytes, stock platform 17,369,432 bytes (244 modules, `mi_ext`), combined 59,652,468 bytes under the 62,000,000 guard, byte-identical DTB/wrapper, unchanged bootconfig and a verified unsigned AVB NONE footer with the stock fingerprint. The downloaded artifact's SHA-256 is `75385bad7241434f1b0207ea19bdcec5f32f171c42491ead24758968ae784c2e`; the recovery ramdisk has 4,204 files, the expected entrypoints and exactly seven modules.
  implication: Compilation, packing, AVB container and static content checks now pass on a real OrangeFox build. This does not prove bootloader selection, second-stage startup, display, touch, USB, FBE or normal Android boot. No device operation, flash or partition write occurred. Verdict remains NOT FLASH-READY.

- timestamp: 2026-12-11
  checked: Tester-supplied `console-ramoops-0` and `pmsg-ramoops-0` from `/storage/emulated/0/Download/Nekogram/`.
  found: Neither file contains `recovery`, `OrangeFox`, `bootloader`, `vbmeta`, `fs_mgr`, `first_stage` or `ramdisk` (0 exact matches). `console-ramoops-0` is a kernel ring tail from uptime 1112.1s to 1341.7s; it has no boot banner, panic or watchdog expiry and ends with `reboot reason: 1000,com.android.systemui` / `reboot: Restarting system with command '1000,com.android.systemui'`. `pmsg-ramoops-0` is Android logcat from 10:01:37.617 to 10:02:58.572; at 10:02:52 the user taps `MiuiGlobalActionsDialog`, then `ShutdownThread: Reboot reason:1000,com.android.systemui`, followed by the normal vold shutdown sequence.
  implication: These logs document the Android session that issued a userspace reboot, not a recovery boot. There is no recovery-kernel log, so they cannot identify an OrangeFox init/fstab/second-stage failure. The absence of a newer post-reboot kernel record is consistent with a failure before the recovery kernel starts (bootloader/AVB/DTB/vendor_boot) or with pstore being overwritten/cleared, but does not prove either. Need pstore captured immediately after reproducing the recovery hang, without booting Android again, plus the exact entry method and any LK/UART log. Verdict remains NOT FLASH-READY.

- timestamp: 2026-12-13
  checked: Tester-supplied `logcat.txt` from `/storage/emulated/0/Android/data/tw.nekomimi.nekogram/files/Telegram/Telegram Files/` (12,244,804 bytes, 81,314 lines, 21:56:42–21:57:52).
  found: This is a normal Android boot (`beginning of main`, `vold`, `system_server`), not a recovery boot; `OrangeFox`, `first_stage`, `ramdisk`, `vbmeta` and `avb` have zero matches. The device reports `Redmi/rodin/rodin:17/CP2A.260605.016/OS4.0.3.0.XOJCNXM:user/release-keys`, kernel `6.6.144-EVONIX-HOS-V4.6`, SDK 37, active slot `_a`. SurfaceFlinger fails with `eglInitialize ... EGL_NOT_INITIALIZED`, `no suitable EGLConfig found, giving up`, then `Fatal signal 6 (SIGABRT)` every ~5 seconds; `graphicsengine` gets `SIGSEGV` at fault addr 0x0 and `mi_thermald` gets `SIGSEGV` in `__strcmp_aarch64`.
  implication: The installed firmware is Chinese Android 17 `OS4.0.3.0.XOJCNXM`, not the Global Android 15 `OS3.0.302.0.WOJMIXM` baseline the current OrangeFox image was built from. The old vendor_boot platform carries 6.6.118 modules while this kernel is 6.6.144, so flashing that image on this firmware can break normal Android graphics and cannot be treated as a recovery-only test. The log still does not contain the recovery attempt, so the original recovery hang remains unproven; rebuild or restore against the exact installed firmware before any further flash. Verdict remains NOT FLASH-READY.

- timestamp: 2026-12-16
  checked: Latest OrangeFox build 49845059973 (head `d37f83f`, recovery built `Wed Dec 16 16:41:33 2026`) logs `/storage/emulated/0/Download/Nekogram/recovery.log` and `rodin-recovery-diag.log`; AOSP `frameworks/native` servicemanager, `system/libvintf`, `system/security` keystore2, and init sources; artifact `/tmp/opencode/ofox49845059973/rec-root`.
  found: The splash hang is a VINTF visibility bug. `recovery.log` ends at vold `Using additional fstab for decryption /etc/additional.fstab ` inside `fscrypt_mount_metadata_encrypted`; OrangeFox never receives a return, and vold's `Keystore` constructor blocks in `AServiceManager_waitForService("android.system.keystore2.IKeystoreService/default")`. Recovery `servicemanager` is built with `__ANDROID_RECOVERY__`, so `ServiceManager.cpp` `GetManifestsWithDescription()` uses only `VintfObjectRecovery::GetInstance()`; `VintfObjectRecovery.cpp` reads only `/system/etc/vintf/manifest.xml` and `/system/etc/vintf/manifest/*.xml` (forcing fragments to device type) and never reads `/vendor/etc/vintf`. Our KeyMint/Gatekeeper/Weaver/SecureClock/SharedSecret fragments and generated `se_omapi.xml` were installed under `/vendor/etc/vintf/manifest/`, so they were invisible. `keystore2` therefore could not find/verify a declared KeyMint `default` instance during `KeystoreService::new_native_binder`, panicked before registering its service, and vold waited forever. Early-boot diag values (modules/touch ready, `rodin_tee_supplicant=running`, blank keymint/gatekeeper/etc.) are expected because all `on property:` triggers run only after `on boot`; with declarations visible, those triggers start KeyMint/Gatekeeper after boot and keystore2 retries via init restart.
  fix: Remapped the five proprietary variant VINTF fragments in `vendor-blobs.mk` from `recovery/root/vendor/etc/vintf/manifest/` to `recovery/root/system/etc/vintf/manifest/`; added static `/system/etc/vintf/manifest/se_omapi.xml` (`android.se.omapi.ISecureElementService/default`) and `/system/etc/vintf/manifest/android.hardware.secure_element-service.xml` (`android.hardware.secure_element.ISecureElement/eSE1`, verified against `plat_service_contexts` and stock ODM manifests); added PRODUCT_COPY_FILES rules in `device.mk`. Rewrote `verify_ofox_payload.py` `verify_vintf()` to emulate recovery visibility (only system base + system fragments, duplicates across that merged tree, all required HALs required there; vendor declarations cannot satisfy it). Updated both regression suites and manifest comments.
  verification: `python3 -m pytest -q tools/tests` -> 56 passed; `bash tools/verify-tree.sh` -> 109 checks, 0 failures (tree consistency only); `git diff --check` clean. Not hardware-tested; no device attached; no image built after this change; NOT FLASH-READY.

## Eliminated

- hypothesis: Stock device VINTF fragments under /system are inherently misplaced or require ordinary Android's /vendor layout.
  evidence: Stock manager dynamically imports VintfObjectRecovery, whose official recovery implementation scans /system fragments and deliberately coerces schema types; it accepts a fragment-only layout.
  limit: This does not prove visibility of our /vendor security HAL declarations, selected PBRP manager API, registration or full VINTF compatibility.

- hypothesis: All recovery modules must be rejected solely because their kernel-release strings differ from the platform modules.
  evidence: Android common same_magic ignores the release part with version CRCs present. All seven local recovery modules and stock modules agree on module_layout=4e276f37; the shared imported-CRC subset has no disagreements.
  limit: This eliminates the blanket inference, not all KMI risks. Live exported CRCs, dependencies, signatures and SCP firmware initialization remain unverified; loading stays disabled.

- hypothesis: The latest run failed to compile.
  evidence: GitHub reports success for 41449503448; reported failure now concerns device boot.
- hypothesis: The older black-screen result identifies ZSTD-STOCKRECOVERY as failing.
  evidence: User supplied a different filename (ZSTD-PBRP-CLEAN).

## Resolution

root_cause: Recovery VINTF declarations were installed under `/vendor/etc/vintf/manifest/`, but Android recovery `servicemanager` (`__ANDROID_RECOVERY__`) reads only `/system/etc/vintf/manifest.xml` and `/system/etc/vintf/manifest/*.xml` via `VintfObjectRecovery`. KeyMint and peers were invisible, so `keystore2` panicked before registering `android.system.keystore2.IKeystoreService/default`, and `vold` blocked forever in `fscrypt_mount_metadata_encrypted`.
fix: Moved the five proprietary variant VINTF fragment remaps to `recovery/root/system/etc/vintf/manifest/`; added static system fragments for `android.se.omapi` and `android.hardware.secure_element` (`eSE1`); registered them in `device.mk`; updated `verify_ofox_payload.py` to enforce recovery `/system`-only VINTF visibility and duplicate checks; updated regression tests and comments. Earlier hardening remains in place.
verification: 56 regression tests pass; project-tree validation passes 109 checks with 0 failures. The fix is source- and static-verified only: no device is attached, no new image has been built or booted, and hardware boot/decryption remains unproven. Verdict: NOT FLASH-READY.
files_changed: device.mk, proprietary/vendor-blobs.mk, recovery/root/system/etc/vintf/manifest.xml, recovery/root/vendor/etc/vintf/manifest.xml, recovery/root/system/etc/vintf/manifest/{se_omapi.xml,android.hardware.secure_element-service.xml}, tools/verify_ofox_payload.py, tools/tests/test_recovery_runtime.py, tools/tests/test_orangefox_vendor_boot.py, .planning/debug/rodin-recovery-boot.md.

## Safety

Use only the tester's matching global firmware and current active slot. Preserve the known-working original vendor_boot rollback image. No bootloader locking, wipes, or writes to boot/vbmeta/preloader. Experimental recovery cannot be promised risk-free. Pause further flashing until the new candidate is verified.
