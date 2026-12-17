#!/usr/bin/env python3
"""Apply the rodin recovery source fixes to an OrangeFox source checkout.

The workflow pins OrangeFox repositories to exact commits. These fixes are
applied to the pinned working tree after the pinned-commit check and before
the recovery image is built, so the pinned commits themselves never change:

* minuitwrp/events.cpp: support the rodin SIH6887 haptic driver's sysfs
  attributes (/sys/bus/i2c/drivers/sih_haptic_688X/0-006b/{activate,effect_id,
  gain}) with a calibrated pulse instead of failing on the absent
  /sys/class/timed_output/vibrator/enable node.
* gui/pages.cpp: map the legacy saved language code "ar" to the shipped
  ar_SA.xml so existing /sdcard/Fox/.foxs files load Arabic instead of failing.
* twrp-functions.cpp: never write compressed recovery logs into a nearly full
  /cache (ENOSPC from pigz); fall back to /data or skip cleanly, and harden
  Copy_Log's pipe/open/wait handling.
* theme branding: install the maintainer photo (nader) as the About
  maintainer_img and as the portrait splash background (Splash/user.png).

Usage: python3 patch-orangefox-recovery.py <OrangeFox source root>
"""

from __future__ import annotations

import sys
from pathlib import Path


class PatchError(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise PatchError(message)


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    require(count == 1, f"{label}: expected exactly 1 match, found {count}")
    return text.replace(old, new, 1)


def patch_events(source_root: Path) -> None:
    path = source_root / "bootable/recovery/minuitwrp/events.cpp"
    text = path.read_text()

    if "SIH_HAPTICS_ACTIVATE_FILE" not in text:
        old_defines = '#define LEDS_HAPTICS_ACTIVATE_FILE\t"/sys/class/leds/vibrator/activate"\n'
        new_defines = old_defines + (
            "\n"
            '#define SIH_HAPTICS_ACTIVATE_FILE "/sys/bus/i2c/drivers/sih_haptic_688X/0-006b/activate"\n'
            '#define SIH_HAPTICS_EFFECT_FILE   "/sys/bus/i2c/drivers/sih_haptic_688X/0-006b/effect_id"\n'
            '#define SIH_HAPTICS_GAIN_FILE     "/sys/bus/i2c/drivers/sih_haptic_688X/0-006b/gain"\n'
        )
        text = replace_once(text, old_defines, new_defines, "events.cpp SIH defines")

        old_branch = (
            "    if (std::ifstream(LEDS_HAPTICS_ACTIVATE_FILE).good()) {\n"
            "        write_to_file(LEDS_HAPTICS_DURATION_FILE, tout);\n"
            '        write_to_file(LEDS_HAPTICS_ACTIVATE_FILE, "1");\n'
            "    } else\n"
            "        write_to_file(VIBRATOR_TIMEOUT_FILE, tout);\n"
        )
        new_branch = (
            "    if (std::ifstream(LEDS_HAPTICS_ACTIVATE_FILE).good()) {\n"
            "        write_to_file(LEDS_HAPTICS_DURATION_FILE, tout);\n"
            '        write_to_file(LEDS_HAPTICS_ACTIVATE_FILE, "1");\n'
            "    } else if (std::ifstream(SIH_HAPTICS_ACTIVATE_FILE).good()) {\n"
            "        // rodin: SIH6887 exposes activate/effect_id/gain under the I2C driver.\n"
            "        int strength = timeout_ms;\n"
            "        if (strength < 1) strength = 1;\n"
            "        if (strength > 100) strength = 100;\n"
            "        const int min_gain = 0x1e;\n"
            "        const int max_gain = 0x80;\n"
            "        const int gain = min_gain + ((max_gain - min_gain) * strength + 50) / 100;\n"
            '        write_to_file(SIH_HAPTICS_ACTIVATE_FILE, "0");\n'
            '        write_to_file(SIH_HAPTICS_EFFECT_FILE, "7");\n'
            '        write_to_file(SIH_HAPTICS_ACTIVATE_FILE, "1");\n'
            "        usleep(1000);\n"
            "        write_to_file(SIH_HAPTICS_GAIN_FILE, std::to_string(gain));\n"
            "    } else\n"
            "        write_to_file(VIBRATOR_TIMEOUT_FILE, tout);\n"
        )
        text = replace_once(text, old_branch, new_branch, "events.cpp vibrate branch")

    require("SIH_HAPTICS_ACTIVATE_FILE" in text, "events.cpp missing SIH fix after patch")
    require("SIH_HAPTICS_EFFECT_FILE" in text, "events.cpp missing SIH effect fix")
    require("SIH_HAPTICS_GAIN_FILE" in text, "events.cpp missing SIH gain fix")
    path.write_text(text)


def patch_pages(source_root: Path) -> None:
    path = source_root / "bootable/recovery/gui/pages.cpp"
    text = path.read_text()

    if 'filename == "ar"' not in text:
        old = (
            "void PageManager::LoadLanguage(string filename) {\n"
            "\tstring actual_filename;\n"
        )
        new = (
            "void PageManager::LoadLanguage(string filename) {\n"
            "\t// rodin: older settings saved the bare \"ar\" code; the theme ships ar_SA.xml.\n"
            '\tif (filename == "ar" && !TWFunc::Path_Exists(TWRES "customlanguages/ar.xml"))\n'
            '\t\tfilename = "ar_SA";\n'
            "\tstring actual_filename;\n"
        )
        text = replace_once(text, old, new, "pages.cpp LoadLanguage")

    require('filename == "ar"' in text, "pages.cpp missing Arabic alias after patch")
    path.write_text(text)


def patch_twrp_functions(source_root: Path) -> None:
    path = source_root / "bootable/recovery/twrp-functions.cpp"
    text = path.read_text()

    copy_start = "void TWFunc::Copy_Log(string Source, string Destination) {\n"
    copy_end = "\nvoid TWFunc::Update_Log_File(void) {\n"
    update_start = copy_end
    update_end = "\nvoid TWFunc::Clear_Bootloader_Message() {\n"

    if "rodin: fall back from a full /cache" not in text:
        start = text.find(copy_start)
        end = text.find(copy_end)
        require(start != -1 and end != -1 and end > start, "twrp-functions.cpp Copy_Log markers not found")
        old_copy = text[start:end]
        require("pigz" in old_copy and "destination_fd = open" in old_copy, "twrp-functions.cpp Copy_Log unexpected base")

        new_copy = """void TWFunc::Copy_Log(string Source, string Destination) {
\tint logPipe[2];
\tint pigz_pid;
\tint destination_fd;
\tint write_error = 0;
\tstd::string destLogBuffer;

\tPartitionManager.Mount_By_Path(Destination, false);

\tsize_t extPos = Destination.find(".gz");
\tstd::string uncompressedLog(Destination);
\tuncompressedLog.replace(extPos, Destination.length(), "");

\tif (Path_Exists(Destination)) {
\t\tArchive_Type type = Get_File_Type(Destination);
\t\tif (type == COMPRESSED) {
\t\t\tstd::string destFileBuffer;
\t\t\tstd::string getCompressedContents = "pigz -c -d " + Destination;
\t\t\tif (Exec_Cmd(getCompressedContents, destFileBuffer) < 0) {
\t\t\t\tLOGINFO("Unable to get destination logfile contents.\\n");
\t\t\t\treturn;
\t\t\t}
\t\t\tdestLogBuffer.append(destFileBuffer);
\t\t}
\t} else if (Path_Exists(uncompressedLog)) {
\t\tstd::ifstream uncompressedIfs(uncompressedLog);
\t\tstd::stringstream uncompressedSS;
\t\tuncompressedSS << uncompressedIfs.rdbuf();
\t\tuncompressedIfs.close();
\t\tstd::string uncompressedLogBuffer(uncompressedSS.str());
\t\tdestLogBuffer.append(uncompressedLogBuffer);
\t\tstd::remove(uncompressedLog.c_str());
\t}

\tstd::ifstream ifs(Source);
\tstd::stringstream ss;
\tss << ifs.rdbuf();
\tstd::string srcLogBuffer(ss.str());
\tifs.close();

\tif (pipe(logPipe) < 0) {
\t\tLOGINFO("Unable to open pipe to write to persistent log file: %s\\n", Destination.c_str());
\t\treturn;
\t}

\tdestination_fd = open(Destination.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0666);
\tif (destination_fd < 0) {
\t\tLOGINFO("Unable to open persistent log file %s (errno %d)\\n", Destination.c_str(), errno);
\t\tclose(logPipe[0]);
\t\tclose(logPipe[1]);
\t\treturn;
\t}

\tpigz_pid = fork();
\tif (pigz_pid < 0) {
\t\tLOGINFO("fork() failed\\n");
\t\tclose(destination_fd);
\t\tclose(logPipe[0]);
\t\tclose(logPipe[1]);
\t\treturn;
\t} else if (pigz_pid == 0) {
\t\tclose(logPipe[1]);
\t\tdup2(logPipe[0], fileno(stdin));
\t\tdup2(destination_fd, fileno(stdout));
\t\tclose(logPipe[0]);
\t\tclose(destination_fd);
\t\tif (execlp("pigz", "pigz", "-", NULL) < 0) {
\t\t\t_exit(-1);
\t\t}
\t\t_exit(0);
\t}

\tclose(logPipe[0]);
\tclose(destination_fd);

\tauto writeAll = [&](const std::string& data) -> bool {
\t\tconst char* ptr = data.data();
\t\tsize_t remaining = data.size();
\t\twhile (remaining > 0) {
\t\t\tssize_t written = write(logPipe[1], ptr, remaining);
\t\t\tif (written < 0) {
\t\t\t\tif (errno == EINTR)
\t\t\t\t\tcontinue;
\t\t\t\treturn false;
\t\t\t}
\t\t\tif (written == 0)
\t\t\t\treturn false;
\t\t\tptr += written;
\t\t\tremaining -= (size_t)written;
\t\t}
\t\treturn true;
\t};
\tif (!writeAll(destLogBuffer) || !writeAll(srcLogBuffer)) {
\t\tLOGINFO("Unable to append to persistent log: %s (errno %d)\\n", Destination.c_str(), errno);
\t\twrite_error = 1;
\t}
\tclose(logPipe[1]);

\tint status = 0;
\tpid_t waited;
\tdo {
\t\twaited = waitpid(pigz_pid, &status, 0);
\t} while (waited < 0 && errno == EINTR);
\tif (write_error || waited != pigz_pid || !WIFEXITED(status) || WEXITSTATUS(status) != 0) {
\t\tLOGINFO("Unable to write persistent log file: %s\\n", Destination.c_str());
\t\tunlink(Destination.c_str());
\t}
}
"""
        text = text[:start] + new_copy + text[end:]

        # Recompute marker positions after Copy_Log replacement.
        update_start_idx = text.find(update_start)
        update_end_idx = text.find(update_end)
        require(update_start_idx != -1 and update_end_idx != -1 and update_end_idx > update_start_idx,
                "twrp-functions.cpp Update_Log_File markers not found")
        old_update = text[update_start_idx:update_end_idx]
        require("Copy_Log(TMP_LOG_FILE, logCopy)" in old_update and "get_log_dir()" in old_update,
                "twrp-functions.cpp Update_Log_File unexpected base")
        new_update = """void TWFunc::Update_Log_File(void) {
\t// rodin: fall back from a full /cache (less than 8 MiB free) to /data so
\t// recovery log compression does not fail with pigz ENOSPC. If no writable
\t// fallback exists, skip the persistent update instead of truncating a log.
\tconst unsigned long long min_free = 8ULL * 1024ULL * 1024ULL;
\tstd::string logDir = get_log_dir();
\tbool cache_selected = false;

\tif (logDir.empty()) {
\t\tLOGINFO("Unable to find a directory to store OrangeFox logs; skipping persistent log update.\\n");
\t\treturn;
\t}

\tif (logDir == CACHE_LOGS_DIR) {
\t\tcache_selected = true;
\t\tif (!PartitionManager.Mount_By_Path(CACHE_LOGS_DIR, false)) {
\t\t\tLOGINFO("Failed to mount %s for TWFunc::Update_Log_File\\n", CACHE_LOGS_DIR);
\t\t}
\t\tstruct statfs cacheFs;
\t\tbool cacheLow = true;
\t\tif (statfs(CACHE_LOGS_DIR, &cacheFs) == 0) {
\t\t\tcacheLow = (unsigned long long)cacheFs.f_bavail * (unsigned long long)cacheFs.f_bsize < min_free;
\t\t}
\t\tif (cacheLow) {
\t\t\tstd::string fallback = "";
\t\t\tif (PartitionManager.Find_Partition_By_Path(DATA_LOGS_DIR) != NULL &&
\t\t\t    PartitionManager.Mount_By_Path(DATA_LOGS_DIR, false)) {
\t\t\t\tstruct statfs dataFs;
\t\t\t\tif (statfs(DATA_LOGS_DIR, &dataFs) == 0 &&
\t\t\t\t    (unsigned long long)dataFs.f_bavail * (unsigned long long)dataFs.f_bsize >= min_free) {
\t\t\t\t\tfallback = DATA_LOGS_DIR;
\t\t\t\t}
\t\t\t}
\t\t\tif (!fallback.empty()) {
\t\t\t\tLOGINFO("%s has less than 8 MiB free; writing OrangeFox logs to %s\\n", CACHE_LOGS_DIR, fallback.c_str());
\t\t\t\tlogDir = fallback;
\t\t\t} else {
\t\t\t\tLOGINFO("%s has less than 8 MiB free and no writable data fallback; skipping persistent log update.\\n", CACHE_LOGS_DIR);
\t\t\t\tlogDir.clear();
\t\t\t}
\t\t}
\t}

\tif (!logDir.empty()) {
\t\tstd::string recoveryDir = logDir + "recovery/";
\t\tif (!TWFunc::Path_Exists(recoveryDir)) {
\t\t\tLOGINFO("Recreating %s folder.\\n", recoveryDir.c_str());
\t\t\tif (!Create_Dir_Recursive(recoveryDir, S_IRWXU | S_IRWXG | S_IWGRP | S_IXGRP, AID_MEDIA_RW, AID_MEDIA_RW)) {
\t\t\t\tLOGINFO("Unable to create %s folder.\\n", recoveryDir.c_str());
\t\t\t}
\t\t}

\t\tstd::string logCopy = recoveryDir + "log.gz";
\t\tstd::string lastLogCopy = recoveryDir + "last_log.gz";
\t\tcopy_file(logCopy, lastLogCopy, 0600);
\t\tCopy_Log(TMP_LOG_FILE, logCopy);
\t\tchown(logCopy.c_str(), 1000, 1000);
\t\tchmod(logCopy.c_str(), 0600);
\t\tchmod(lastLogCopy.c_str(), 0640);
\t}

\tif (cache_selected || PartitionManager.Find_Partition_By_Path(CACHE_LOGS_DIR) != NULL) {
\t\tif (PartitionManager.Mount_By_Path("/cache", false)) {
\t\t\tif (unlink("/cache/recovery/command") && errno != ENOENT) {
\t\t\t\tLOGINFO("Can't unlink %s\\n", "/cache/recovery/command");
\t\t\t}
\t\t}
\t}
\tsync();
}
"""
        text = text[:update_start_idx] + new_update + text[update_end_idx:]

    require("rodin: fall back from a full /cache" in text, "twrp-functions.cpp missing logging fix after patch")
    require("waitpid(pigz_pid" in text, "twrp-functions.cpp missing pigz wait after patch")
    path.write_text(text)


def install_branding(source_root: Path) -> None:
    """Copy the tracked nader branding PNGs over the default theme resources."""
    device_root = Path(__file__).resolve().parent.parent
    assets = {
        device_root / "prebuilt/branding/maintainer.png":
            source_root / "bootable/recovery/gui/theme/portrait_hdpi/images/Default/About/maintainer.png",
        device_root / "prebuilt/branding/splash_user.png":
            source_root / "bootable/recovery/gui/theme/portrait_hdpi/images/Splash/user.png",
    }
    for src, dst in assets.items():
        require(src.is_file(), f"missing branding asset {src}")
        require(dst.parent.is_dir(), f"theme branding directory missing: {dst.parent.relative_to(source_root)}")
        if not dst.is_file() or dst.read_bytes() != src.read_bytes():
            dst.write_bytes(src.read_bytes())


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: patch-orangefox-recovery.py <OrangeFox source root>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve()
    if not (root / "bootable/recovery").is_dir():
        print(f"error: {root} is not an OrangeFox source tree", file=sys.stderr)
        return 2
    try:
        patch_events(root)
        patch_pages(root)
        patch_twrp_functions(root)
        install_branding(root)
    except (OSError, PatchError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("Applied rodin recovery source fixes and nader branding to", root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
