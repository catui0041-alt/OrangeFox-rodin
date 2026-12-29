#!/usr/bin/env python3
"""Apply the rodin recovery source fixes to an OrangeFox source checkout.

The workflow pins OrangeFox repositories to exact commits. These fixes are
applied to the pinned working tree after the pinned-commit check and before
the recovery image is built, so the pinned commits themselves never change:

* gui/pages.cpp: map the legacy saved language code "ar" to the shipped
  ar_SA.xml so existing /sdcard/Fox/.foxs files load Arabic instead of failing.
* twrp-functions.cpp: never write compressed recovery logs into a nearly full
  /cache (ENOSPC from pigz); fall back to /data or skip cleanly, and harden
  Copy_Log's pipe/open/wait handling.
* theme branding and Arabic UI: install the maintainer photo (nader) only
  as the About maintainer_img (the stock OrangeFox splash stays clean, with
  no photo); bundle DejaVuSans.ttf, override every theme font in ar_SA.xml,
  add the 10 strings ar_SA.xml was missing, and rewrite its Arabic values
  into shaped Presentation Forms-B in visual order for the one-glyph-per-
  codepoint recovery renderer.
* safety UI and installer guard: add the rodinsafety GUI action, show its
  verdict on the ZIP/image confirmation pages, and block UNSAFE targets in
  TWinstall_zip/flashimage before any flash starts.
* build/soong/ui/build/soong.go: forward GOMEMLIMIT into the soong_build
  invocation. soong_build is started with "env -i", so the Go runtime's
  memory limit otherwise never reaches it; on the 16 GB hosted runner its
  heap grew past RAM + swap and GitHub shut the VM down mid-analysis.
* system/core/init/first_stage_init.cpp: keep full release module directory
  names such as 6.6.118-android15-8-...-4k from being used as major.minor
  fallbacks for a different 6.6 kernel. Exact uname -r matches and generic
  fallback directories (for example 6.6 or 6.6-gki) keep their upstream
  behavior; unknown custom kernels no longer force-load mismatched 6.6.118
  modules and panic during first-stage boot.

Usage: python3 patch-orangefox-recovery.py <OrangeFox source root>
"""

from __future__ import annotations

import hashlib
import html
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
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


def patch_first_stage_modules(source_root: Path) -> None:
    """Use exact match first, else smart GKI KMI closest-patchlevel fallback."""
    path = source_root / "system/core/init/first_stage_init.cpp"
    text = path.read_text()

    marker = "rodin: a full release name such as 6.6.118-android15-8"
    if marker not in text:
        old = (
            "        int dir_major = 0, dir_minor = 0;\n"
            '        if (sscanf(entry->d_name, "%d.%d", &dir_major, &dir_minor) != 2 || dir_major != major ||\n'
            "            dir_minor != minor) {\n"
            "            continue;\n"
            "        }\n"
            "        module_dirs.emplace_back(entry->d_name);\n"
        )
        new = (
            "        int dir_major = 0, dir_minor = 0, version_end = 0;\n"
            '        if (sscanf(entry->d_name, "%d.%d%n", &dir_major, &dir_minor, &version_end) != 2 ||\n'
            "            dir_major != major || dir_minor != minor) {\n"
            "            continue;\n"
            "        }\n"
            "        // rodin: a full release name such as 6.6.118-android15-8-...-4k is only\n"
            "        // safe as a fallback when both the running kernel and directory share\n"
            "        // the Android 15 GKI KMI contract (-android15-8-) and dir_patch <= run_patch.\n"
            "        // Non-GKI custom kernels still strictly require an exact uname -r match.\n"
            "        const char next = entry->d_name[version_end];\n"
            "        if (next == '.' || (next >= '0' && next <= '9')) {\n"
            "            int run_maj = 0, run_min = 0, run_patch = -1;\n"
            "            int dir_patch = -1;\n"
            '            bool gki_compat = strstr(uts.release, "-android15-8-") != nullptr &&\n'
            '                              strstr(entry->d_name, "-android15-8-") != nullptr &&\n'
            '                              sscanf(uts.release, "%d.%d.%d", &run_maj, &run_min, &run_patch) == 3 &&\n'
            '                              sscanf(entry->d_name, "%d.%d.%d", &dir_major, &dir_minor, &dir_patch) == 3 &&\n'
            "                              dir_patch >= 0 && dir_patch <= run_patch;\n"
            "            if (!gki_compat) {\n"
            '                LOG(INFO) << "Skipping release-specific kernel module dir " << entry->d_name\n'
            '                          << " for kernel " << uts.release;\n'
            "                continue;\n"
            "            }\n"
            '            LOG(INFO) << "Accepting GKI KMI fallback dir " << entry->d_name\n'
            '                      << " for kernel " << uts.release;\n'
            "        }\n"
            "        module_dirs.emplace_back(entry->d_name);\n"
        )
        text = replace_once(text, old, new, "first_stage_init.cpp module dir fallback")

    sort_marker = "rodin: prefer the highest compatible patchlevel"
    if sort_marker not in text:
        old_sort = "    std::sort(module_dirs.begin(), module_dirs.end());\n"
        new_sort = (
            "    // rodin: prefer the highest compatible patchlevel first (e.g. 6.6.143 -> 6.6.118 -> 6.6.89).\n"
            "    std::sort(module_dirs.begin(), module_dirs.end(),\n"
            "              [](const std::string& a, const std::string& b) {\n"
            "                  int am = 0, an = 0, ap = -1, bm = 0, bn = 0, bp = -1;\n"
            '                  sscanf(a.c_str(), "%d.%d.%d", &am, &an, &ap);\n'
            '                  sscanf(b.c_str(), "%d.%d.%d", &bm, &bn, &bp);\n'
            "                  if (ap != bp) return ap > bp;\n"
            "                  return a < b;\n"
            "              });\n"
        )
        text = replace_once(text, old_sort, new_sort, "first_stage_init.cpp module dir sort")

    require(marker in text, "first_stage_init.cpp missing release-dir fallback guard after patch")
    require(sort_marker in text, "first_stage_init.cpp missing patchlevel sort comparator after patch")
    require(
        'sscanf(entry->d_name, "%d.%d%n"' in text,
        "first_stage_init.cpp fallback guard was not applied correctly",
    )
    path.write_text(text)


def patch_soong_gomemlimit(source_root: Path) -> None:
    """Forward GOMEMLIMIT to soong_build, which bootstrap ninja starts with env -i."""
    path = source_root / "build/soong/ui/build/soong.go"
    text = path.read_text()

    marker = 'invocationEnv["GOMEMLIMIT"] = v'
    if marker not in text:
        old = (
            '\t\tinvocationEnv["GODEBUG"] = "asyncpreemptoff=1"\n'
            "\t}\n"
            "\n"
            "\tvar allArgs []string\n"
        )
        new = (
            '\t\tinvocationEnv["GODEBUG"] = "asyncpreemptoff=1"\n'
            "\t}\n"
            "\t// soong_build is started with \"env -i\", so the Go runtime's memory limit has to be\n"
            "\t// passed explicitly.\n"
            '\tif v, ok := config.Environment().Get("GOMEMLIMIT"); ok {\n'
            '\t\tinvocationEnv["GOMEMLIMIT"] = v\n'
            "\t}\n"
            "\n"
            "\tvar allArgs []string\n"
        )
        text = replace_once(text, old, new, "soong.go GOMEMLIMIT forwarding")

    require(marker in text, "soong.go missing GOMEMLIMIT forwarding after patch")
    if "rodin: 64-bit touch scaling" not in text:
        old_scale = '    *x = (p->x - p->xi.minimum) * (fb_width - 1) / (p->xi.maximum - p->xi.minimum);\n    *y = (p->y - p->yi.minimum) * (fb_height - 1) / (p->yi.maximum - p->yi.minimum);\n'
        new_scale = '    // rodin: 64-bit touch scaling avoids signed 32-bit overflow on high-DPI panels\n    *x = (int)((int64_t)(p->x - p->xi.minimum) * (fb_width - 1) / (p->xi.maximum - p->xi.minimum));\n    *y = (int)((int64_t)(p->y - p->yi.minimum) * (fb_height - 1) / (p->yi.maximum - p->yi.minimum));\n'
        if old_scale in text:
            text = replace_once(text, old_scale, new_scale, "events.cpp 64-bit vk_tp_to_screen scaling")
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
    """Copy the tracked nader maintainer photo over the theme About image."""
    device_root = Path(__file__).resolve().parent.parent
    src = device_root / "prebuilt/branding/maintainer.png"
    dst = source_root / "bootable/recovery/gui/theme/portrait_hdpi/images/Default/About/maintainer.png"
    require(src.is_file(), f"missing branding asset {src}")
    require(dst.parent.is_dir(), f"theme branding directory missing: {dst.parent.relative_to(source_root)}")
    if not dst.is_file() or dst.read_bytes() != src.read_bytes():
        dst.write_bytes(src.read_bytes())


# ---------------------------------------------------------------------------
# Arabic shaping and bidi reordering for the OrangeFox theme renderer.
#
# The recovery text renderer (minuitwrp/truetype.cpp) walks the UTF-8 string
# and blits one glyph per codepoint, left to right, with no bidi and no
# complex-text shaping.  ar_SA.xml values therefore have to carry text that is
# already shaped into Arabic Presentation Forms-B and already reordered into
# visual left-to-right order.  The shaping rules were validated string by
# string against arabic_reshaper 3.1.0 and python-bidi 0.4.2 over the real
# ar_SA.xml, and every output codepoint was checked against the DejaVuSans
# cmap.
# ---------------------------------------------------------------------------

ARABIC_FONT_NAME = "DejaVuSans.ttf"
ARABIC_FONT_LICENSE_NAME = "DejaVuSans-LICENSE.txt"
ARABIC_FONT_SHA256 = "b4c632e3cdf9acc7f28758fb5a323c8524d7fc6660d46904d9b6cbe2809c419c"
# Font resource names defined by ui.xml and its includes (themes/font.xml,
# resources/images.xml, pages/recovery.xml).
ARABIC_FONT_OVERRIDES = (
    "status", "bigfont", "body1", "body2", "subhead", "title", "mainbutton",
    "button", "menu", "input_fail", "splash", "font_l", "font_m", "font_s",
    "font_b", "keylabel", "keylabel-bold", "keylabel-num", "keylabel-small",
    "keylabel-longpress", "Secondary", "Secondary-navbar", "Secondary-title",
    "caption", "clock", "info", "font1", "font2", "font3", "font4", "font5",
    "font6", "font7", "orangefont", "about", "fixed", "of", "recovery",
)
# Strings en.xml defines but ar_SA.xml never had, so the UI fell back to
# English for them.
ARABIC_ADDED_STRINGS = {
    "brand_theme_no_accents": "لا تدعم أنماط العلامة الألوان المميزة",
    "listbox_group_additions": "إضافات",
    "listbox_group_dynamic_part": "الأقسام الديناميكية",
    "listbox_group_main": "الرئيسي",
    "listbox_group_static_part": "الأقسام الثابتة",
    "partitions_management": "إدارة الأقسام",
    "remove_factory_reset_protection": "إزالة حماية إعادة ضبط المصنع",
    "theme_custom_style": "السمات الكلاسيكية",
    "theme_fox_style": "أنماط العلامة",
}
# Unit labels are concatenated directly after a number by the C++ callers
# ("123" + kbyte/mbyte), so they are shaped and reordered like other Arabic
# values and prefixed with a space, matching en.xml's " KB"/" MB".
ARABIC_UNIT_STRINGS = {
    "kbyte": "كيلوبايت",
    "mbyte": "ميجابايت",
}
ARABIC_FONT_OVERRIDE_COMMENT = "<!-- Font overrides - only change these if your language requires special characters -->"

# Arabic letters -> (isolated, final, initial, medial) presentation forms.
ARABIC_FORMS = {
    0x0621: (0xFE80, 0x0000, 0x0000, 0x0000),
    0x0622: (0xFE81, 0xFE82, 0x0000, 0x0000),
    0x0623: (0xFE83, 0xFE84, 0x0000, 0x0000),
    0x0624: (0xFE85, 0xFE86, 0x0000, 0x0000),
    0x0625: (0xFE87, 0xFE88, 0x0000, 0x0000),
    0x0626: (0xFE89, 0xFE8A, 0xFE8B, 0xFE8C),
    0x0627: (0xFE8D, 0xFE8E, 0x0000, 0x0000),
    0x0628: (0xFE8F, 0xFE90, 0xFE91, 0xFE92),
    0x0629: (0xFE93, 0xFE94, 0x0000, 0x0000),
    0x062A: (0xFE95, 0xFE96, 0xFE97, 0xFE98),
    0x062B: (0xFE99, 0xFE9A, 0xFE9B, 0xFE9C),
    0x062C: (0xFE9D, 0xFE9E, 0xFE9F, 0xFEA0),
    0x062D: (0xFEA1, 0xFEA2, 0xFEA3, 0xFEA4),
    0x062E: (0xFEA5, 0xFEA6, 0xFEA7, 0xFEA8),
    0x062F: (0xFEA9, 0xFEAA, 0x0000, 0x0000),
    0x0630: (0xFEAB, 0xFEAC, 0x0000, 0x0000),
    0x0631: (0xFEAD, 0xFEAE, 0x0000, 0x0000),
    0x0632: (0xFEAF, 0xFEB0, 0x0000, 0x0000),
    0x0633: (0xFEB1, 0xFEB2, 0xFEB3, 0xFEB4),
    0x0634: (0xFEB5, 0xFEB6, 0xFEB7, 0xFEB8),
    0x0635: (0xFEB9, 0xFEBA, 0xFEBB, 0xFEBC),
    0x0636: (0xFEBD, 0xFEBE, 0xFEBF, 0xFEC0),
    0x0637: (0xFEC1, 0xFEC2, 0xFEC3, 0xFEC4),
    0x0638: (0xFEC5, 0xFEC6, 0xFEC7, 0xFEC8),
    0x0639: (0xFEC9, 0xFECA, 0xFECB, 0xFECC),
    0x063A: (0xFECD, 0xFECE, 0xFECF, 0xFED0),
    0x0640: (0x0640, 0x0640, 0x0640, 0x0640),  # tatweel joins on both sides
    0x0641: (0xFED1, 0xFED2, 0xFED3, 0xFED4),
    0x0642: (0xFED5, 0xFED6, 0xFED7, 0xFED8),
    0x0643: (0xFED9, 0xFEDA, 0xFEDB, 0xFEDC),
    0x0644: (0xFEDD, 0xFEDE, 0xFEDF, 0xFEE0),
    0x0645: (0xFEE1, 0xFEE2, 0xFEE3, 0xFEE4),
    0x0646: (0xFEE5, 0xFEE6, 0xFEE7, 0xFEE8),
    0x0647: (0xFEE9, 0xFEEA, 0xFEEB, 0xFEEC),
    0x0648: (0xFEED, 0xFEEE, 0x0000, 0x0000),
    0x0649: (0xFEEF, 0xFEF0, 0x0000, 0x0000),
    0x064A: (0xFEF1, 0xFEF2, 0xFEF3, 0xFEF4),
}

# lam + alef ligatures: alef -> (isolated, final)
LAM_ALEF = {
    0x0622: (0xFEF5, 0xFEF6),
    0x0623: (0xFEF7, 0xFEF8),
    0x0625: (0xFEF9, 0xFEFA),
    0x0627: (0xFEFB, 0xFEFC),
}

# Combining marks that the renderer cannot position; they are dropped.
MARK_RANGES = (
    (0x0610, 0x061A),
    (0x064B, 0x065F),
    (0x0670, 0x0670),
    (0x06D6, 0x06DC),
    (0x06DF, 0x06E4),
    (0x06E7, 0x06E8),
    (0x06EA, 0x06ED),
    (0x08D3, 0x08E1),
    (0x08E3, 0x08FF),
)

# Explicit bidi controls have no glyphs and would render as tofu.
BIDI_CONTROLS = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A)) | {
    0x200E, 0x200F, 0x061C,
}

PRESENTATION_FORMS = re.compile("[\uFB50-\uFDFF\uFE70-\uFEFF]")

# Atomic left-to-right runs: %data_manager% variables (including a trailing
# run of literal percent signs such as the "%%" in the brightness label),
# printf placeholders and {1} style substitutions.
TOKEN_RE = re.compile(
    r"%(?:[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)?%%?"
    r"|%(?:[0-9]+\$)?[-+ #0']*[0-9]*(?:\.[0-9]+)?(?:hh|h|ll|l|j|z|t|L)?[diouxXfFeEgGaAcspn]"
)

# Real C printf conversions (not %data_manager% variables).
PRINTF_RE = re.compile(
    r"%(?:[0-9]+\$)?[-+ #0']*[0-9]*(?:\.[0-9]+)?(?:hh|h|ll|l|j|z|t|L)?[diouxXfFeEgGaAcspn]"
)
VARIABLE_RE = re.compile(r"%([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)%")
PRINTF_CONVERSIONS = set("diouxXfFeEgGaAcspn")

MIRROR = {
    "(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{",
    "<": ">", ">": "<", "\u00ab": "\u00bb", "\u00bb": "\u00ab",
    "\u2039": "\u203a", "\u203a": "\u2039", "\u2045": "\u2046",
    "\u2046": "\u2045",
}


def _is_mark(ch):
    cp = ord(ch)
    return any(a <= cp <= b for a, b in MARK_RANGES)


def _is_arabic_letter(ch):
    # U+0640 ARABIC TATWEEL is kept as-is (it is a joining glyph, not a letter).
    return 0x0621 <= ord(ch) <= 0x064A and ord(ch) != 0x0640


def _joins_forward(ch):
    forms = ARABIC_FORMS.get(ord(ch))
    return bool(forms and (forms[2] or forms[3]))


def _accepts_prev(ch):
    forms = ARABIC_FORMS.get(ord(ch))
    return bool(forms and (forms[1] or forms[3]))


def is_printf_format(text):
    """True when the string is a C format string for sprintf.

    A %data_manager% variable is not a format specifier, but a one letter
    variable such as %i% is indistinguishable from a printf conversion and is
    treated as one.
    """
    def keep_conversion(match):
        name = match.group(1)
        if len(name) == 1 and name in PRINTF_CONVERSIONS:
            return match.group(0)
        return ""

    stripped = VARIABLE_RE.sub(keep_conversion, text)
    return bool(PRINTF_RE.search(stripped))


def has_arabic(text):
    return any(_is_arabic_letter(ch) for ch in text)


def shape_arabic(text):
    """Shape Arabic letters into their context presentation forms."""
    chars = [ch for ch in text if not _is_mark(ch) and ord(ch) not in BIDI_CONTROLS]
    out = []
    i = 0
    n = len(chars)
    while i < n:
        ch = chars[i]
        cp = ord(ch)
        if cp == 0x0644 and i + 1 < n and ord(chars[i + 1]) in LAM_ALEF:
            isolated, final = LAM_ALEF[ord(chars[i + 1])]
            out.append(chr(final if i > 0 and _joins_forward(chars[i - 1]) else isolated))
            i += 2
            continue
        forms = ARABIC_FORMS.get(cp)
        if forms:
            prev_joins = i > 0 and _joins_forward(chars[i - 1]) and _accepts_prev(ch)
            next_joins = (
                i + 1 < n and _joins_forward(ch) and _accepts_prev(chars[i + 1])
            )
            if prev_joins and next_joins and forms[3]:
                out.append(chr(forms[3]))
            elif prev_joins and forms[1]:
                out.append(chr(forms[1]))
            elif next_joins and forms[2]:
                out.append(chr(forms[2]))
            else:
                out.append(chr(forms[0]))
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _bidi_type(ch, token):
    if token:
        # A placeholder behaves like a number: it is drawn left to right as a
        # unit and it counts as RTL when resolving surrounding punctuation.
        return "EN"
    bidi = unicodedata.bidirectional(ch)
    if bidi in ("R", "AL"):
        return "R"
    if bidi == "L":
        return "L"
    if bidi == "EN":
        return "EN"
    if bidi == "AN":
        return "AN"
    if bidi == "NSM":
        return "NSM"
    if bidi in ("WS", "B", "S"):
        return "WS"
    if bidi == "ES":
        return "ES"
    if bidi == "ET":
        return "ET"
    if bidi == "CS":
        return "CS"
    return "ON"


def _token_mask(text):
    mask = [False] * len(text)
    for match in TOKEN_RE.finditer(text):
        for index in range(match.start(), match.end()):
            mask[index] = True
    return mask


def visual_order(text, base_level=1):
    """Reorder shaped text into visual order for a left-to-right renderer.

    A compact implementation of the unicode bidi algorithm rules that matter
    for short UI labels: W1-W7, N1-N2, I1-I2, L2 and mirroring.
    """
    types = [_bidi_type(ch, m) for ch, m in zip(text, _token_mask(text))]
    n = len(types)
    if n == 0:
        return text
    base = "R" if base_level % 2 else "L"

    # W1: non-spacing marks take the type of the previous character.
    previous = base
    for i in range(n):
        if types[i] == "NSM":
            types[i] = previous
        elif types[i] not in ("WS", "ON", "ES", "ET", "CS", "BN"):
            previous = types[i]

    # W2: european numbers after arabic letters become arabic numbers.
    last_strong = base
    for i in range(n):
        if types[i] in ("R", "L", "AL"):
            last_strong = types[i]
        elif types[i] == "EN" and last_strong == "AL":
            types[i] = "AN"

    # W3
    types = ["R" if t == "AL" else t for t in types]

    # W4: a single separator between two numbers joins them.
    for i in range(1, n - 1):
        if types[i] == "ES" and types[i - 1] == types[i + 1] == "EN":
            types[i] = "EN"
        elif types[i] == "CS":
            if types[i - 1] == types[i + 1] == "EN":
                types[i] = "EN"
            elif types[i - 1] == types[i + 1] == "AN":
                types[i] = "AN"

    # W5: european terminators next to a european number become numbers.
    i = 0
    while i < n:
        if types[i] == "ET":
            j = i
            while j < n and types[j] == "ET":
                j += 1
            if (i > 0 and types[i - 1] == "EN") or (j < n and types[j] == "EN"):
                for k in range(i, j):
                    types[k] = "EN"
            i = j
        else:
            i += 1

    # W6
    types = ["ON" if t in ("ES", "ET", "CS") else t for t in types]

    # W7
    last_strong = base
    for i in range(n):
        if types[i] in ("R", "L"):
            last_strong = types[i]
        elif types[i] == "EN" and last_strong == "L":
            types[i] = "L"

    # N1/N2
    strong = {"R": "R", "L": "L", "EN": "R", "AN": "R"}
    neutral = ("WS", "ON", "BN")
    i = 0
    while i < n:
        if types[i] in neutral:
            j = i
            while j < n and types[j] in neutral:
                j += 1
            before = strong.get(types[i - 1], base) if i > 0 else base
            after = strong.get(types[j], base) if j < n else base
            resolved = before if before == after else base
            for k in range(i, j):
                types[k] = resolved
            i = j
        else:
            i += 1

    # I1/I2
    levels = []
    for t in types:
        if base_level % 2 == 0:
            levels.append(base_level + (1 if t == "R" else 2 if t in ("EN", "AN") else 0))
        else:
            levels.append(base_level + (1 if t in ("L", "EN", "AN") else 0))

    # L2: reverse every run from the highest level down to the lowest odd one.
    order = list(range(n))
    highest = max(levels) if levels else 0
    for level in range(highest, 0, -1):
        i = 0
        while i < n:
            if levels[order[i]] >= level:
                j = i
                while j < n and levels[order[j]] >= level:
                    j += 1
                order[i:j] = reversed(order[i:j])
                i = j
            else:
                i += 1

    out = []
    for index in order:
        ch = text[index]
        if levels[index] % 2 == 1:
            ch = MIRROR.get(ch, ch)
        out.append(ch)
    return "".join(out)


def to_visual(text):
    """Return the string the recovery renderer should receive.

    Arabic text is shaped and reordered.  C printf format strings keep their
    logical order because the argument order of sprintf must not change; their
    Arabic words are still shaped.
    """
    if not has_arabic(text) or PRESENTATION_FORMS.search(text):
        return text
    shaped = shape_arabic(text)
    if is_printf_format(text):
        return shaped
    return visual_order(shaped)


def _transform_value(value):
    if "<" in value:
        return value
    decoded = html.unescape(value)
    if not has_arabic(decoded):
        return value
    shaped = to_visual(decoded)
    return shaped.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


STRING_RE = re.compile(r'<string name="([^"]+)"([^>]*)>([^<]*)</string>')


def transform_language_xml(text):
    """Rewrite every plain <string> value in an OrangeFox language XML."""
    def replace(match):
        value = _transform_value(match.group(3))
        return f'<string name="{match.group(1)}"{match.group(2)}>{value}</string>'

    return STRING_RE.sub(replace, text)


def _xml_escape(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _upsert_language_string(text: str, name: str, value: str) -> str:
    pattern = re.compile(r'(<string name="%s"(?:[^>]*)?>)([^<]*)(</string>)' % re.escape(name))
    found = pattern.findall(text)
    require(len(found) <= 1, f'ar_SA.xml: duplicate <string name="{name}">')
    if found:
        return pattern.sub(lambda match: match.group(1) + value + match.group(3), text, count=1)
    closing = "\n\t</resources>"
    require(text.count(closing) == 1, "ar_SA.xml: expected a single closing resources tag")
    element = '\n\t\t<string name="%s">%s</string>' % (name, value)
    return text.replace(closing, element + closing, 1)


def install_arabic_language(source_root: Path) -> None:
    """Bundle DejaVuSans and make ar_SA.xml renderable by the theme renderer."""
    device_root = Path(__file__).resolve().parent.parent
    font_src = device_root / "prebuilt/fonts" / ARABIC_FONT_NAME
    license_src = device_root / "prebuilt/fonts" / ARABIC_FONT_LICENSE_NAME
    require(font_src.is_file(), f"missing Arabic UI font {font_src}")
    require(license_src.is_file(), f"missing Arabic UI font licence {license_src}")
    font_bytes = font_src.read_bytes()
    require(
        hashlib.sha256(font_bytes).hexdigest() == ARABIC_FONT_SHA256,
        f"{font_src} does not match the pinned sha256",
    )
    fonts_dir = source_root / "bootable/recovery/gui/theme/common/fonts"
    require(fonts_dir.is_dir(), "theme common fonts directory is missing")
    for name, data in ((ARABIC_FONT_NAME, font_bytes), (ARABIC_FONT_LICENSE_NAME, license_src.read_bytes())):
        dst = fonts_dir / name
        if not dst.is_file() or dst.read_bytes() != data:
            dst.write_bytes(data)

    language = source_root / "bootable/recovery/gui/theme/common/languages/ar_SA.xml"
    text = language.read_text(encoding="utf-8")

    if f'filename="{ARABIC_FONT_NAME}"' not in text:
        require(text.count(ARABIC_FONT_OVERRIDE_COMMENT) == 1, "ar_SA.xml: font override comment anchor missing")
        overrides = "".join(
            '\t\t<resource name="%s" type="fontoverride" filename="%s" scale="100"/>\n'
            % (name, ARABIC_FONT_NAME)
            for name in ARABIC_FONT_OVERRIDES
        )
        text = text.replace(
            ARABIC_FONT_OVERRIDE_COMMENT + "\n",
            ARABIC_FONT_OVERRIDE_COMMENT + "\n" + overrides,
            1,
        )

    text = transform_language_xml(text)

    for name, word in ARABIC_ADDED_STRINGS.items():
        text = _upsert_language_string(text, name, _xml_escape(to_visual(word)))
    for name, word in ARABIC_UNIT_STRINGS.items():
        text = _upsert_language_string(text, name, " " + _xml_escape(to_visual(word)))

    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise PatchError(f"ar_SA.xml is not well-formed after patching: {exc}") from exc

    leftover = []
    for element in root.iter("string"):
        value = element.text or ""
        if has_arabic(value) or any(_is_mark(ch) for ch in value) or any(ord(ch) in BIDI_CONTROLS for ch in value):
            leftover.append(element.attrib.get("name", "?"))
    require(not leftover, f"ar_SA.xml still has unshaped Arabic, marks or bidi controls in: {', '.join(leftover)}")
    require(f'filename="{ARABIC_FONT_NAME}"' in text, "ar_SA.xml: DejaVuSans font overrides missing")

    if language.read_text(encoding="utf-8") != text:
        language.write_text(text, encoding="utf-8")



def patch_safety_ui(source_root: Path) -> None:
    """Add the rodin pre-flash safety action and installer guard."""
    objects = source_root / "bootable/recovery/gui/objects.hpp"
    text = objects.read_text()
    if "int rodinsafety(std::string arg);" not in text:
        old = "\tint toast(std::string arg);\n"
        new = old + "\tint rodinsafety(std::string arg);\n"
        text = replace_once(text, old, new, "objects.hpp rodinsafety declaration")
    require("int rodinsafety(std::string arg);" in text, "objects.hpp missing rodinsafety declaration")
    objects.write_text(text)

    action = source_root / "bootable/recovery/gui/action.cpp"
    text = action.read_text()
    helper_anchor = "GUIAction::GUIAction(xml_node <> *node):GUIObject(node)\n{\n"
    if "Rodin_Safety_Verdict" not in text:
        helper = (
            "static std::string Rodin_Safety_Quote(const std::string& value) {\n"
            "    std::string quoted;\n"
            "    for (size_t i = 0; i < value.size(); ++i) {\n"
            "        char c = value[i];\n"
            "        if (c == '\\'')\n"
            "            quoted += \"'\\\\''\";\n"
            "        else\n"
            "            quoted += c;\n"
            "    }\n"
            "    return quoted;\n"
            "}\n"
            "\n"
            "static std::string Rodin_Safety_Verdict(const std::string& path) {\n"
            "    if (path.empty())\n"
            "        return \"WARNING: no target selected for the safety check\";\n"
            "    if (!TWFunc::Path_Exists(\"/system/bin/rodin-safety-check\"))\n"
            "        return \"WARNING: rodin-safety-check is missing from this build\";\n"
            "    std::string cmd = \"/system/bin/rodin-safety-check check '\" + Rodin_Safety_Quote(path) + \"'\";\n"
            "    TWFunc::Exec_Cmd(cmd, false);\n"
            "    std::ifstream ifs(\"/tmp/rodin-safety-verdict.txt\");\n"
            "    if (!ifs.is_open())\n"
            "        return \"WARNING: safety checker produced no verdict\";\n"
            "    std::string verdict;\n"
            "    std::getline(ifs, verdict);\n"
            "    while (!verdict.empty() && (verdict.back() == '\\r' || verdict.back() == '\\n'))\n"
            "        verdict.pop_back();\n"
            "    if (verdict.empty())\n"
            "        return \"WARNING: safety checker produced no verdict\";\n"
            "    return verdict;\n"
            "}\n"
            "\n"
        )
        text = replace_once(text, helper_anchor, helper + helper_anchor, "action.cpp safety helper")

    ctor_old = "      ADD_ACTION(toast);\n"
    ctor_new = ctor_old + "      ADD_ACTION(rodinsafety);\n"
    if "ADD_ACTION(rodinsafety);" not in text:
        text = replace_once(text, ctor_old, ctor_new, "action.cpp rodinsafety registration")

    toast_old = (
        "int GUIAction::toast(std::string arg)\n"
        "{\n"
        "  // arg is already var/string-expanded by the dispatcher. ~3s at ~30fps.\n"
        "  gui_toast(arg, 90);\n"
        "  return 0;\n"
        "}\n"
    )
    toast_new = toast_old + (
        "\n"
        "int GUIAction::rodinsafety(std::string arg)\n"
        "{\n"
        "  std::string path = arg;\n"
        "  if (path.empty())\n"
        "    DataManager::GetValue(\"tw_filename\", path);\n"
        "  std::string verdict = Rodin_Safety_Verdict(path);\n"
        "  DataManager::SetValue(\"rodin_safety_verdict\", verdict);\n"
        "  LOGINFO(\"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
        "  std::string prefix = \"[warning] \";\n"
        "  if (verdict.compare(0, 4, \"SAFE\") == 0)\n"
        "    prefix = \"[success] \";\n"
        "  else if (verdict.compare(0, 6, \"UNSAFE\") == 0)\n"
        "    prefix = \"[error] \";\n"
        "  gui_toast(prefix + verdict, 150);\n"
        "  return 0;\n"
        "}\n"
    )
    if "GUIAction::rodinsafety(" not in text:
        text = replace_once(text, toast_old, toast_new, "action.cpp rodinsafety implementation")

    flashimage_old = (
        "int GUIAction::flashimage(std::string arg __unused)\n"
        "{\n"
        "  int op_status = 0;\n"
        "  bool flag = true;\n"
        "\n"
        "  operation_start(\"Flash Image\");\n"
        "  string path, filename;\n"
        "  DataManager::GetValue(\"tw_zip_location\", path);\n"
        "  DataManager::GetValue(\"tw_file\", filename);\n"
    )
    flashimage_new = (
        "int GUIAction::flashimage(std::string arg __unused)\n"
        "{\n"
        "  int op_status = 0;\n"
        "  bool flag = true;\n"
        "\n"
        "  string path, filename;\n"
        "  DataManager::GetValue(\"tw_zip_location\", path);\n"
        "  DataManager::GetValue(\"tw_file\", filename);\n"
        "  if (!path.empty() && !filename.empty())\n"
        "    {\n"
        "      std::string target = path;\n"
        "      if (target[target.size() - 1] != '/')\n"
        "        target += \"/\";\n"
        "      target += filename;\n"
        "      if (TWFunc::Path_Exists(target))\n"
        "        {\n"
        "          std::string verdict = Rodin_Safety_Verdict(target);\n"
        "          DataManager::SetValue(\"rodin_safety_verdict\", verdict);\n"
        "          LOGINFO(\"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
        "          if (verdict.compare(0, 6, \"UNSAFE\") == 0)\n"
        "            {\n"
        "              gui_toast(\"[error] \" + verdict, 180);\n"
        "              return 0;\n"
        "            }\n"
        "          if (verdict.compare(0, 7, \"WARNING\") == 0)\n"
        "            gui_toast(\"[warning] \" + verdict, 150);\n"
        "        }\n"
        "    }\n"
        "\n"
        "  operation_start(\"Flash Image\");\n"
    )
    if "Rodin_Safety_Verdict(target)" not in text:
        text = replace_once(text, flashimage_old, flashimage_new, "action.cpp flashimage guard")

    require("GUIAction::rodinsafety(" in text, "action.cpp missing rodinsafety implementation")
    require("Rodin_Safety_Verdict(target)" in text, "action.cpp missing flashimage guard")
    action.write_text(text)

    install = source_root / "bootable/recovery/twrpinstall/twinstall.cpp"
    text = install.read_text()
    tw_helper_anchor = "int TWinstall_zip(const char *path, int *wipe_cache, bool check_for_digest)\n{\n"
    if "Rodin_Twinstall_Safety" not in text:
        helper = (
            "static std::string Rodin_Twinstall_Quote(const std::string& value) {\n"
            "    std::string quoted;\n"
            "    for (size_t i = 0; i < value.size(); ++i) {\n"
            "        char c = value[i];\n"
            "        if (c == '\\'')\n"
            "            quoted += \"'\\\\''\";\n"
            "        else\n"
            "            quoted += c;\n"
            "    }\n"
            "    return quoted;\n"
            "}\n"
            "\n"
            "static bool Rodin_Twinstall_Safety(const char* path, std::string& verdict) {\n"
            "    verdict.clear();\n"
            "    if (DataManager::GetIntValue(FOX_INSTALL_PREBUILT_ZIP) == 1)\n"
            "        return true;\n"
            "    if (!path || !TWFunc::Path_Exists(path)) {\n"
            "        verdict = \"WARNING: target file is not available; the installer will report the error\";\n"
            "        LOGINFO(\"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
            "        return true;\n"
            "    }\n"
            "    if (!TWFunc::Path_Exists(\"/system/bin/rodin-safety-check\")) {\n"
            "        verdict = \"WARNING: rodin-safety-check is missing from this build\";\n"
            "        LOGINFO(\"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
            "        return true;\n"
            "    }\n"
            "    std::string cmd = \"/system/bin/rodin-safety-check check '\" + Rodin_Twinstall_Quote(std::string(path)) + \"'\";\n"
            "    TWFunc::Exec_Cmd(cmd, false);\n"
            "    std::ifstream ifs(\"/tmp/rodin-safety-verdict.txt\");\n"
            "    if (ifs.is_open()) {\n"
            "        std::string line;\n"
            "        while (std::getline(ifs, line)) {\n"
            "            if (!line.empty()) { verdict = line; break; }\n"
            "        }\n"
            "        while (!verdict.empty() && (verdict.back() == '\\r' || verdict.back() == '\\n'))\n"
            "            verdict.pop_back();\n"
            "    }\n"
            "    if (verdict.empty())\n"
            "        verdict = \"WARNING: safety checker produced no verdict\";\n"
            "    LOGINFO(\"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
            "    if (verdict.compare(0, 6, \"UNSAFE\") == 0) {\n"
            "        gui_print_color(\"error\", \"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
            "        return false;\n"
            "    }\n"
            "    if (verdict.compare(0, 7, \"WARNING\") == 0)\n"
            "        gui_print_color(\"warning\", \"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
            "    else\n"
            "        gui_print_color(\"info\", \"RODIN-SAFETY: %s\\n\", verdict.c_str());\n"
            "    return true;\n"
            "}\n"
            "\n"
        )
        text = replace_once(text, tw_helper_anchor, helper + tw_helper_anchor, "twinstall.cpp safety helper")

    tw_call_old = "\tgui_msg(Msg(\"installing_zip=Installing zip file '{1}'\")(path));\n"
    tw_call_new = (
        "\tstd::string safety_verdict;\n"
        "\tif (!Rodin_Twinstall_Safety(path, safety_verdict))\n"
        "\t\treturn INSTALL_CORRUPT;\n"
        + tw_call_old
    )
    if "Rodin_Twinstall_Safety(path, safety_verdict)" not in text:
        text = replace_once(text, tw_call_old, tw_call_new, "twinstall.cpp safety guard")
    require("Rodin_Twinstall_Safety(path, safety_verdict)" in text, "twinstall.cpp missing safety guard")
    install.write_text(text)

    install_xml = source_root / "bootable/recovery/gui/theme/portrait_hdpi/pages/install.xml"
    text = install_xml.read_text()
    zip_anchor = (
        "\t\t\t<slider style=\"slider_action\">\n"
        "\t\t\t\t<placement x=\"%center_x%\" y=\"%slider_y%\" placement=\"5\"/>\n"
        "\t\t\t\t<action function=\"flash\">flash_zip</action>\n"
        "\t\t\t</slider>\n"
        "\n"
        "\t\t\t<template name=\"gestures\"/>\n"
    )
    zip_new = (
        "\t\t\t<slider style=\"slider_action\">\n"
        "\t\t\t\t<placement x=\"%center_x%\" y=\"%slider_y%\" placement=\"5\"/>\n"
        "\t\t\t\t<action function=\"flash\">flash_zip</action>\n"
        "\t\t\t</slider>\n"
        "\n"
        "\t\t\t<action>\n"
        "\t\t\t\t<action function=\"rodinsafety\">%tw_filename%</action>\n"
        "\t\t\t</action>\n"
        "\n"
        "\t\t\t<template name=\"gestures\"/>\n"
    )
    if "function=\"rodinsafety\"" not in text:
        text = replace_once(text, zip_anchor, zip_new, "install.xml flash_confirm safety action")
    img_anchor = (
        "\t\t\t<slider style=\"slider_action\">\n"
        "\t\t\t\t<placement x=\"%center_x%\" y=\"%slider_y%\" placement=\"5\"/>\n"
        "\t\t\t\t<action function=\"page\">flash_image</action>\n"
        "\t\t\t</slider>\n"
        "\n"
        "\t\t\t<action>\n"
        "\t\t\t\t<touch key=\"back\"/>\n"
        "\t\t\t\t<action function=\"page\">%install_back%</action>\n"
        "\t\t\t</action>\n"
    )
    img_new = (
        "\t\t\t<slider style=\"slider_action\">\n"
        "\t\t\t\t<placement x=\"%center_x%\" y=\"%slider_y%\" placement=\"5\"/>\n"
        "\t\t\t\t<action function=\"page\">flash_image</action>\n"
        "\t\t\t</slider>\n"
        "\n"
        "\t\t\t<action>\n"
        "\t\t\t\t<action function=\"rodinsafety\">%tw_filename%</action>\n"
        "\t\t\t</action>\n"
        "\n"
        "\t\t\t<action>\n"
        "\t\t\t\t<touch key=\"back\"/>\n"
        "\t\t\t\t<action function=\"page\">%install_back%</action>\n"
        "\t\t\t</action>\n"
    )
    if text.count("function=\"rodinsafety\"") == 1:
        text = replace_once(text, img_anchor, img_new, "install.xml flash_image_confirm safety action")
    require(text.count("function=\"rodinsafety\"") == 2, "install.xml missing safety actions after patch")
    install_xml.write_text(text)


def patch_usb_mtp_adb_fallback(source_root: Path) -> None:
    """Keep ADB alive when OrangeFox requests sys.usb.config=mtp,adb.

    fox_16.0's etc/init.rc has no ffs.mtp setup or mtp,adb trigger, yet
    TWPartitionManager::Enable_MTP() sets sys.usb.config=none (stopping adbd
    and clearing UDC) followed by sys.usb.config=mtp,adb. Without a trigger,
    ADB dies permanently right after decryption on rodin.
    """
    path = source_root / "bootable/recovery/etc/init.rc"
    text = path.read_text()

    marker = "rodin: fallback mtp,adb to ffs.adb"
    if marker not in text:
        old = (
            "on property:sys.usb.config=adb && property:sys.usb.ffs.ready=1 && property:sys.usb.configfs=1\n"
            "    write /config/usb_gadget/g1/idProduct 0x${ro.recovery.usb.adb.pid}\n"
            '    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration "adb"\n'
            "    symlink /config/usb_gadget/g1/functions/ffs.adb /config/usb_gadget/g1/configs/b.1/f1\n"
            "    write /config/usb_gadget/g1/UDC ${sys.usb.controller}\n"
            "    setprop sys.usb.state ${sys.usb.config}\n"
        )
        new = old + (
            "\n"
            "# rodin: fallback mtp,adb to ffs.adb so Enable_MTP() never leaves adbd stopped\n"
            "# and UDC unbound (fox_16.0 recovery has no ffs.mtp function or trigger).\n"
            "on property:sys.usb.config=mtp,adb\n"
            "    start adbd\n"
            "\n"
            "on property:sys.usb.config=mtp,adb && property:sys.usb.ffs.ready=1 && property:sys.usb.configfs=1\n"
            "    write /config/usb_gadget/g1/idProduct 0x${ro.recovery.usb.adb.pid}\n"
            '    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration "adb"\n'
            "    symlink /config/usb_gadget/g1/functions/ffs.adb /config/usb_gadget/g1/configs/b.1/f1\n"
            "    write /config/usb_gadget/g1/UDC ${sys.usb.controller}\n"
            "    setprop sys.usb.state adb\n"
        )
        text = replace_once(text, old, new, "etc/init.rc mtp,adb fallback trigger")

    require(marker in text, "etc/init.rc missing mtp,adb fallback marker after patch")
    require("on property:sys.usb.config=mtp,adb\n" in text, "etc/init.rc missing mtp,adb start adbd")
    path.write_text(text)


def patch_weaver_timeout(source_root: Path) -> None:
    """Bound Weaver AIDL service lookup so decryption never hangs forever.

    On custom kernels whose module_layout differs from Android 15 GKI (such as
    Halcyon kana-vane-hota), prebuilt p73.ko/nxp_i2c.ko cannot load if missing
    from vendor_dlkm, so rodin_weaver_nxp may not publish IWeaver/default or may
    block inside /dev/p73 open retries during IWeaver::getConfig(). Skip Weaver
    when /dev/p73 is absent, bound the binder lookup to 5s, and guard null
    mDevice in GetConfig().
    """
    path = source_root / "system/vold/Weaver1.cpp"
    text = path.read_text()

    marker = "rodin: bounded wait for IWeaver/default"
    if "#include <unistd.h>" not in text:
        text = replace_once(
            text,
            "#include <android/binder_manager.h>\n",
            "#include <android/binder_manager.h>\n#include <unistd.h>\n",
            "Weaver1.cpp unistd include",
        )
    if marker not in text:
        old = (
            "    AIBinder* binder = AServiceManager_waitForService(instance.c_str());\n"
        )
        new = (
            "    // rodin: bounded wait for IWeaver/default (5s) so missing p73/nxp_i2c\n"
            "    // fails cleanly instead of hanging forever on 'Trying decryption'.\n"
            "    AIBinder* binder = nullptr;\n"
            "    if (access(\"/dev/p73\", F_OK) == 0) {\n"
            "        for (int attempt = 0; attempt < 50; ++attempt) {\n"
            "            binder = AServiceManager_checkService(instance.c_str());\n"
            "            if (binder != nullptr) break;\n"
            "            usleep(100000);\n"
            "        }\n"
            "    }\n"
        )
        text = replace_once(text, old, new, "Weaver1.cpp bounded service wait")
    elif 'access("/dev/p73", F_OK) == 0' not in text:
        old_loop = (
            "    AIBinder* binder = nullptr;\n"
            "    for (int attempt = 0; attempt < 50; ++attempt) {\n"
            "        binder = AServiceManager_checkService(instance.c_str());\n"
            "        if (binder != nullptr) break;\n"
            "        usleep(100000);\n"
            "    }\n"
        )
        new_loop = (
            "    AIBinder* binder = nullptr;\n"
            "    if (access(\"/dev/p73\", F_OK) == 0) {\n"
            "        for (int attempt = 0; attempt < 50; ++attempt) {\n"
            "            binder = AServiceManager_checkService(instance.c_str());\n"
            "            if (binder != nullptr) break;\n"
            "            usleep(100000);\n"
            "        }\n"
            "    }\n"
        )
        text = replace_once(text, old_loop, new_loop, "Weaver1.cpp /dev/p73 guard")

    if "if (mDevice == nullptr)\n\t\treturn false;" not in text:
        old_cfg = "\tWeaverStatus status;\n"
        new_cfg = (
            "\tif (mDevice == nullptr)\n"
            "\t\treturn false;\n"
            "\n"
            "\tWeaverStatus status;\n"
        )
        text = replace_once(text, old_cfg, new_cfg, "Weaver1.cpp GetConfig null guard")

    require(marker in text, "Weaver1.cpp missing bounded wait marker after patch")
    require('access("/dev/p73", F_OK) == 0' in text, "Weaver1.cpp missing /dev/p73 guard")
    require("if (mDevice == nullptr)" in text, "Weaver1.cpp missing mDevice null guard")
    require("AServiceManager_waitForService(" not in text, "Weaver1.cpp still calls unbounded waitForService")
    path.write_text(text)


def patch_fs_mgr_vab_recovery(source_root: Path) -> None:
    """Fix Virtual A/B snapshot cleanup and unencrypted /data COW loop mapping in recovery."""
    # fox_16.0 already has DisableAllImages() in image_manager.h, binder.cpp,
    # image_manager.cpp, and snapshot.cpp.
    im = source_root / "system/core/fs_mgr/libfiemap/image_manager.cpp"
    require(im.is_file(), f"missing {im}")
    im_text = im.read_text(encoding="utf-8")

    defer_marker = "Deferring disabled image cleanup until normal boot"
    if defer_marker not in im_text:
        im_text = replace_once(
            im_text,
            "bool ImageManager::RemoveDisabledImages() {\n",
            "bool ImageManager::RemoveDisabledImages() {\n"
            "#if defined(__ANDROID_RECOVERY__)\n"
            "    // Disabled /data-backed images are intentionally deferred in recovery.\n"
            "    // Normal Android boot will remove them when /data is safely available.\n"
            "    LOG(INFO) << \"Deferring disabled image cleanup until normal boot\";\n"
            "    return true;\n"
            "#endif\n",
            "image_manager.cpp RemoveDisabledImages recovery defer",
        )

    loop_marker = "rodin: loop-map recovery backing image"
    if loop_marker not in im_text:
        im_text = replace_once(
            im_text,
            "#endif\n\n"
            "    if (!MapWithDmLinear(*partition_opener_.get(), name, timeout_ms, path)) {\n"
            "        return false;\n"
            "    }",
            "#endif\n\n"
            "#if defined(__ANDROID_RECOVERY__)\n"
            "    // rodin: loop-map recovery backing image when /data is mounted directly on\n"
            "    // the physical userdata device without dm (prevents dm-linear -EBUSY).\n"
            "    if (device_info_.is_recovery.has_value() && device_info_.is_recovery.value()) {\n"
            "        std::string recovery_block_device;\n"
            "        bool recovery_uses_dm = false;\n"
            "\n"
            "        if (FiemapWriter::GetBlockDeviceForFile(\n"
            "                    image_header, &recovery_block_device, &recovery_uses_dm)) {\n"
            "            if (!recovery_uses_dm) {\n"
            "                LOG(INFO) << \"Recovery: mapping backing image \" << name\n"
            "                          << \" through loop device because \"\n"
            "                          << recovery_block_device\n"
            "                          << \" is mounted without a device-mapper layer\";\n"
            "                if (!MapWithLoopDevice(name, timeout_ms, path)) {\n"
            "                    LOG(ERROR) << \"Recovery: failed to loop-map backing image \" << name;\n"
            "                    return false;\n"
            "                }\n"
            "                auto prop_name = GetStatusPropertyName(name);\n"
            "                if (!android::base::SetProperty(prop_name, *path)) {\n"
            "                    UnmapImageDevice(name, true);\n"
            "                    return false;\n"
            "                }\n"
            "                return true;\n"
            "            }\n"
            "        } else {\n"
            "            LOG(WARNING) << \"Recovery: could not determine backing device for \"\n"
            "                         << image_header << \"; falling back to dm-linear\";\n"
            "        }\n"
            "    }\n"
            "#endif\n\n"
            "    if (!MapWithDmLinear(*partition_opener_.get(), name, timeout_ms, path)) {\n"
            "        return false;\n"
            "    }",
            "image_manager.cpp MapImageDevice recovery loop fallback",
        )
    require(defer_marker in im_text, "image_manager.cpp missing recovery defer")
    require(loop_marker in im_text, "image_manager.cpp missing recovery loop fallback")
    im.write_text(im_text, encoding="utf-8")

    snap = source_root / "system/core/fs_mgr/libsnapshot/snapshot.cpp"
    require(snap.is_file(), f"missing {snap}")
    snap_text = snap.read_text(encoding="utf-8")
    map_marker = "rodin: let recovery MapImageDevice choose loop"
    if map_marker not in snap_text:
        snap_text = replace_once(
            snap_text,
            "    if (device_->IsRecovery() || device_->IsFirstStageInit()) {",
            "    // rodin: let recovery MapImageDevice choose loop when /data is on physical userdata.\n"
            "    if (device_->IsFirstStageInit()) {",
            "snapshot.cpp MapCowImage recovery loop path",
        )
    require(map_marker in snap_text, "snapshot.cpp missing MapCowImage marker")
    snap.write_text(snap_text, encoding="utf-8")


def patch_ab_ota_super_unmap(source_root: Path) -> None:
    """Unmap super partitions before A/B OTA and surface update_engine_sideload stderr."""
    # 1. partitions.hpp: declare non-destructive Unmap_Super_Devices_For_Ota().
    hpp = source_root / "bootable/recovery/partitions.hpp"
    require(hpp.is_file(), f"missing {hpp}")
    hpp_text = hpp.read_text(encoding="utf-8")
    if "Unmap_Super_Devices_For_Ota()" not in hpp_text:
        hpp_text = replace_once(
            hpp_text,
            "\tbool Unmap_Super_Devices();",
            "\tbool Unmap_Super_Devices_For_Ota();\n\tbool Unmap_Super_Devices();",
            "partitions.hpp Unmap_Super_Devices_For_Ota declaration",
        )
        hpp.write_text(hpp_text, encoding="utf-8")
    require("Unmap_Super_Devices_For_Ota()" in hpp_text, "partitions.hpp missing Unmap_Super_Devices_For_Ota")

    # 2. partitionmanager.cpp: unmount & destroy dynamic DM nodes for both slots without deleting TWPartition*.
    pm = source_root / "bootable/recovery/partitionmanager.cpp"
    require(pm.is_file(), f"missing {pm}")
    pm_text = pm.read_text(encoding="utf-8")
    pm_marker = "bool TWPartitionManager::Unmap_Super_Devices_For_Ota()"
    if pm_marker not in pm_text:
        helper = (
            "bool TWPartitionManager::Unmap_Super_Devices_For_Ota() {\n"
            "#ifndef TW_EXCLUDE_APEX\n"
            "\ttwrpApex apex;\n"
            "\tapex.Unmount();\n"
            "#endif\n"
            "\tUnMount_By_Path(Get_Android_Root_Path(), false);\n"
            "\tUnMount_By_Path(\"/vendor\", false);\n"
            "\tconst std::string active_suffix = Get_Active_Slot_Suffix();\n"
            "\tconst std::string inactive_suffix = (active_suffix == \"_a\") ? \"_b\" : ((active_suffix == \"_b\") ? \"_a\" : \"\");\n"
            "\tfor (auto iter = Partitions.begin(); iter != Partitions.end(); ++iter) {\n"
            "\t\tif (!(*iter)->Is_Super) continue;\n"
            "\t\t(*iter)->UnMount(false);\n"
            "\t\tconst std::string bare = Get_Bare_Partition_Name((*iter)->Get_Mount_Point());\n"
            "\t\tconst std::string suffixes[3] = { active_suffix, inactive_suffix, \"\" };\n"
            "\t\tfor (int i = 0; i < 3; ++i) {\n"
            "\t\t\tif (i > 0 && suffixes[i].empty()) continue;\n"
            "\t\t\tif (i == 2 && !active_suffix.empty()) continue;\n"
            "\t\t\tconst std::string name = bare + suffixes[i];\n"
            "\t\t\tconst std::string dev = \"/dev/block/mapper/\" + name;\n"
            "\t\t\tstruct stat st;\n"
            "\t\t\tif (lstat(dev.c_str(), &st) == 0) {\n"
            "\t\t\t\tLOGINFO(\"rodin: unmapping super partition for OTA: %s\\n\", name.c_str());\n"
            "\t\t\t\tDestroyLogicalPartition(name);\n"
            "\t\t\t}\n"
            "\t\t\tconst std::string cow = name + \"-cow\";\n"
            "\t\t\tconst std::string cow_dev = \"/dev/block/mapper/\" + cow;\n"
            "\t\t\tif (lstat(cow_dev.c_str(), &st) == 0) {\n"
            "\t\t\t\tLOGINFO(\"rodin: unmapping cow partition for OTA: %s\\n\", cow.c_str());\n"
            "\t\t\t\tDestroyLogicalPartition(cow);\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t}\n"
            "\treturn true;\n"
            "}\n\n"
        )
        pm_text = replace_once(
            pm_text,
            "bool TWPartitionManager::Unmap_Super_Devices() {",
            helper + "bool TWPartitionManager::Unmap_Super_Devices() {",
            "partitionmanager.cpp Unmap_Super_Devices_For_Ota definition",
        )
    pl_guard_old = 'if (strcmp(partition.c_str(),"userdata") != 0){'
    pl_guard_new = 'if (strcmp(partition.c_str(),"userdata") != 0 && strncmp(partition.c_str(),"preloader_raw",13) != 0 && strncmp(partition.c_str(),"pl_",3) != 0){'
    if pl_guard_old in pm_text:
        pm_text = replace_once(
            pm_text,
            pl_guard_old,
            pl_guard_new,
            "partitionmanager.cpp preserve preloader_raw in Unmap_Super_Devices",
        )
    pm.write_text(pm_text, encoding="utf-8")
    require(pm_marker in pm_text, "partitionmanager.cpp missing Unmap_Super_Devices_For_Ota")

    # 3. twrpinstall/twinstall.cpp: unmap super instead of mounting /system_root + /vendor, and capture stderr.
    ti = source_root / "bootable/recovery/twrpinstall/twinstall.cpp"
    require(ti.is_file(), f"missing {ti}")
    ti_text = ti.read_text(encoding="utf-8")
    if "#include <fstream>" not in ti_text:
        ti_text = replace_once(
            ti_text,
            "#include <unistd.h>",
            "#include <unistd.h>\n#include <fstream>",
            "twinstall.cpp add fstream include",
        )

    ab_marker = "rodin: unmap super before A/B OTA"
    if ab_marker not in ti_text:
        old_ab_pre = (
            "\t\t\t// We need this so backuptool can do its magic\n"
            "\t\t\tbool system_mount_state = PartitionManager.Is_Mounted_By_Path(PartitionManager.Get_Android_Root_Path());\n"
            "\t\t\tbool vendor_mount_state = PartitionManager.Is_Mounted_By_Path(\"/vendor\");\n"
            "\t\t\tPartitionManager.Mount_By_Path(PartitionManager.Get_Android_Root_Path(), false);\n"
            "\t\t\tPartitionManager.Mount_By_Path(\"/vendor\", false);\n"
        )
        new_ab_pre = (
            "\t\t\t// rodin: unmap super before A/B OTA so update_engine_sideload has exclusive super access\n"
            "\t\t\t// and recovery /vendor (VINTF/HALs) is never shadowed by the ROM's vendor_a.\n"
            "\t\t\tPartitionManager.Unmap_Super_Devices_For_Ota();\n"
            "\t\t\tPartitionManager.Unlock_Block_Partitions();\n"
        )
        ti_text = replace_once(ti_text, old_ab_pre, new_ab_pre, "twinstall.cpp AB_OTA pre-flash unmap")
        old_ab_post = (
            "\t\t\tif (!vendor_mount_state)\n"
            "\t\t\t\tPartitionManager.UnMount_By_Path(\"/vendor\", false);\n"
            "\t\t\tif (!system_mount_state)\n"
            "\t\t\t\tPartitionManager.UnMount_By_Path(PartitionManager.Get_Android_Root_Path(), false);\n"
        )
        ti_text = replace_once(ti_text, old_ab_post, "", "twinstall.cpp AB_OTA remove post-flash unmount")

    err_marker = "rodin: capture update_engine_sideload stderr"
    if err_marker not in ti_text:
        old_fork = "\tpid_t pid = fork();\n\tif (pid == 0) {\n\t\tclose(pipe_fd[0]);\n\t\texecve(chr_args[0], const_cast<char**>(chr_args), environ);\n"
        new_fork = (
            "\t// rodin: capture update_engine_sideload stderr\n"
            "\tif (ztype == AB_OTA_ZIP_TYPE)\n"
            "\t\tunlink(\"/tmp/update_engine_sideload.err\");\n"
            "\tpid_t pid = fork();\n"
            "\tif (pid == 0) {\n"
            "\t\tclose(pipe_fd[0]);\n"
            "\t\tif (ztype == AB_OTA_ZIP_TYPE) {\n"
            "\t\t\tint err_fd = open(\"/tmp/update_engine_sideload.err\", O_CREAT | O_WRONLY | O_TRUNC | O_CLOEXEC, 0644);\n"
            "\t\t\tif (err_fd >= 0) {\n"
            "\t\t\t\tdup2(err_fd, STDERR_FILENO);\n"
            "\t\t\t\tclose(err_fd);\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t\texecve(chr_args[0], const_cast<char**>(chr_args), environ);\n"
        )
        ti_text = replace_once(ti_text, old_fork, new_fork, "twinstall.cpp fork stderr capture")
        old_wait = "\tint waitrc = TWFunc::Wait_For_Child(pid, &status, \"Updater\");\n"
        new_wait = (
            "\tint waitrc = TWFunc::Wait_For_Child(pid, &status, \"Updater\");\n"
            "\tif (ztype == AB_OTA_ZIP_TYPE) {\n"
            "\t\tstd::ifstream ue_err(\"/tmp/update_engine_sideload.err\");\n"
            "\t\tstd::vector<std::string> ue_highlights;\n"
            "\t\tstd::string ue_line;\n"
            "\t\twhile (std::getline(ue_err, ue_line)) {\n"
            "\t\t\tprintf(\"%s\\n\", ue_line.c_str());\n"
            "\t\t\tif (ue_line.find(\"ERROR\") != std::string::npos ||\n"
            "\t\t\t    ue_line.find(\"Unable to open\") != std::string::npos ||\n"
            "\t\t\t    ue_line.find(\"does not exist\") != std::string::npos ||\n"
            "\t\t\t    ue_line.find(\"Failed\") != std::string::npos ||\n"
            "\t\t\t    ue_line.find(\"Cannot\") != std::string::npos ||\n"
            "\t\t\t    ue_line.find(\"Error\") != std::string::npos) {\n"
            "\t\t\t\tue_highlights.push_back(ue_line);\n"
            "\t\t\t\tif (ue_highlights.size() > 6)\n"
            "\t\t\t\t\tue_highlights.erase(ue_highlights.begin());\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t\tif (waitrc != 0) {\n"
            "\t\t\tfor (const auto& l : ue_highlights)\n"
            "\t\t\t\tgui_print(\"UE: %s\\n\", l.c_str());\n"
            "\t\t}\n"
            "\t}\n"
        )
        ti_text = replace_once(ti_text, old_wait, new_wait, "twinstall.cpp print update_engine stderr")
    require(ab_marker in ti_text, "twinstall.cpp missing AB_OTA unmap marker")
    require(err_marker in ti_text, "twinstall.cpp missing stderr capture marker")

    # 4. twinstall.cpp: use file-backed package reader for /sideload FUSE ZIPs.
    sideload_marker = "rodin: file-backed package for /sideload"
    if sideload_marker not in ti_text:
        ti_text = replace_once(
            ti_text,
            "\tauto package = Package::CreateMemoryPackage(path);",
            "\t// rodin: file-backed package for /sideload FUSE (never mmap 4-6GB ADB sideload ZIPs)\n"
            "\tstd::unique_ptr<Package> package;\n"
            "\tif (path != nullptr && strncmp(path, \"/sideload\", 9) == 0) {\n"
            "\t\tLOGINFO(\"ADB sideload: using file-backed package reader.\\n\");\n"
            "\t\tpackage = Package::CreateFilePackage(path, [](float progress) { DataManager::SetProgress(progress); });\n"
            "\t} else {\n"
            "\t\tpackage = Package::CreateMemoryPackage(path);\n"
            "\t}",
            "twinstall.cpp /sideload CreateFilePackage",
        )

    # 5. twinstall.cpp: prepare Virtual A/B workspace before update_engine_sideload.
    vab_marker = "rodin: prepare Virtual A/B workspace"
    if vab_marker not in ti_text:
        ti_text = replace_once(
            ti_text,
            "\t\tret_val = abupdate_binary_command(path, 0, pipe_fd[1], &args);",
            "\t\t// rodin: prepare Virtual A/B workspace (/metadata/ota/snapshots, /metadata/gsi/ota, /data/gsi/ota)\n"
            "\t\t{\n"
            "\t\t\tstd::string vab_out;\n"
            "\t\t\tif (!PartitionManager.Is_Mounted_By_Path(\"/metadata\")) {\n"
            "\t\t\t\tPartitionManager.Mount_By_Path(\"/metadata\", true);\n"
            "\t\t\t}\n"
            "\t\t\tif (PartitionManager.Is_Mounted_By_Path(\"/metadata\")) {\n"
            "\t\t\t\tTWFunc::Exec_Cmd(\n"
            "\t\t\t\t\t\"mkdir -p /metadata/ota/snapshots /metadata/gsi/ota \"\n"
            "\t\t\t\t\t\"&& chown 0:1000 /metadata/ota /metadata/ota/snapshots /metadata/gsi /metadata/gsi/ota \"\n"
            "\t\t\t\t\t\"&& chmod 0750 /metadata/ota /metadata/ota/snapshots \"\n"
            "\t\t\t\t\t\"&& chmod 0771 /metadata/gsi /metadata/gsi/ota\",\n"
            "\t\t\t\t\tvab_out);\n"
            "\t\t\t\tTWFunc::Exec_Cmd(\"restorecon -RF /metadata/ota /metadata/gsi 2>/dev/null || true\", vab_out);\n"
            "\t\t\t} else {\n"
            "\t\t\t\tLOGERR(\"A/B OTA: unable to mount /metadata before update_engine_sideload.\\n\");\n"
            "\t\t\t}\n"
            "\t\t\tif (!PartitionManager.Is_Mounted_By_Path(\"/data\")) {\n"
            "\t\t\t\tPartitionManager.Mount_By_Path(\"/data\", false);\n"
            "\t\t\t}\n"
            "\t\t\tif (PartitionManager.Is_Mounted_By_Path(\"/data\")) {\n"
            "\t\t\t\tTWFunc::Exec_Cmd(\n"
            "\t\t\t\t\t\"mkdir -p /data/gsi/ota \"\n"
            "\t\t\t\t\t\"&& chown 0:0 /data/gsi /data/gsi/ota \"\n"
            "\t\t\t\t\t\"&& chmod 0700 /data/gsi /data/gsi/ota\",\n"
            "\t\t\t\t\tvab_out);\n"
            "\t\t\t\tTWFunc::Exec_Cmd(\"restorecon -RF /data/gsi 2>/dev/null || true\", vab_out);\n"
            "\t\t\t}\n"
            "\t\t\tsync();\n"
            "\t\t}\n"
            "\t\tret_val = abupdate_binary_command(path, 0, pipe_fd[1], &args);",
            "twinstall.cpp Virtual A/B workspace preparation",
        )
    require(sideload_marker in ti_text, "twinstall.cpp missing /sideload file package marker")
    require(vab_marker in ti_text, "twinstall.cpp missing VAB workspace marker")
    ti.write_text(ti_text, encoding="utf-8")

    # 6. twrpinstall/package.cpp: avoid double-close of fd_ in FilePackage.
    pkg = source_root / "bootable/recovery/twrpinstall/package.cpp"
    require(pkg.is_file(), f"missing {pkg}")
    pkg_text = pkg.read_text(encoding="utf-8")
    if "OpenArchiveFd(fd_.get(), path_.c_str(), &zip_handle_, false)" not in pkg_text:
        pkg_text = replace_once(
            pkg_text,
            "OpenArchiveFd(fd_.get(), path_.c_str(), &zip_handle_);",
            "OpenArchiveFd(fd_.get(), path_.c_str(), &zip_handle_, false);",
            "package.cpp OpenArchiveFd close_fd=false",
        )
        pkg.write_text(pkg_text, encoding="utf-8")
    require(
        "OpenArchiveFd(fd_.get(), path_.c_str(), &zip_handle_, false)" in pkg_text,
        "package.cpp missing OpenArchiveFd close_fd=false",
    )


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: patch-orangefox-recovery.py <OrangeFox source root>", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve()
    if not (root / "bootable/recovery").is_dir():
        print(f"error: {root} is not an OrangeFox source tree", file=sys.stderr)
        return 2
    try:
        patch_first_stage_modules(root)
        patch_soong_gomemlimit(root)
        patch_pages(root)
        patch_twrp_functions(root)
        patch_usb_mtp_adb_fallback(root)
        patch_weaver_timeout(root)
        patch_fs_mgr_vab_recovery(root)
        patch_ab_ota_super_unmap(root)
        patch_safety_ui(root)
        install_branding(root)
        install_arabic_language(root)
    except (OSError, PatchError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print("Applied rodin recovery source fixes, safety checks, nader branding and Arabic UI support to", root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
