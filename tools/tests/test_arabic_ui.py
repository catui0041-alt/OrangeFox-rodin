"""Feeds for the Arabic UI fix in the OrangeFox recovery patcher.

The recovery renderer blits one glyph per codepoint with no bidi and no
complex shaping, so ar_SA.xml has to carry shaped Presentation Forms-B in
visual left-to-right order and every theme font has to be overridden with an
Arabic-capable face (DejaVuSans).  The expected strings below were validated
against arabic_reshaper 3.1.0 and python-bidi 0.4.2 and checked against the
DejaVuSans cmap; the integration test runs the real patcher function on a
small ar_SA.xml fixture.
"""

import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
DEVICE = ROOT / "device/xiaomi/rodin"
TOOLS = DEVICE / "tools"


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, TOOLS / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


patcher = load("patch_ofox", "patch-orangefox-recovery.py")

FIXTURE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<language>
\t<display>Arabic</display>

\t<resources>
\t\t<!-- Font overrides - only change these if your language requires special characters -->

\t\t<!-- Partition display names -->
\t\t<string name="system">القائمة الرئيسية</string>
\t\t<string name="download_error">فشل تحميل '{1}' ({2})</string>
\t\t<string name="digest_created" version="2"> * تم إنشاء ملف (MD5).</string>
\t\t<string name="temp">المعالج: %tw_cpu_temp% °C</string>
\t\t<string name="mbyte">ميجابايت</string>
\t\t<string name="magisk_not_found_3"/>
\t\t<string name="plain">OrangeFox</string>
\t</resources>
</language>
"""


class ShapingTests(unittest.TestCase):
    def test_known_visual_orders(self):
        cases = {
            "القائمة الرئيسية": "ﺔﻴﺴﻴﺋﺮﻟﺍ ﺔﻤﺋﺎﻘﻟﺍ",
            "فشل تحميل '{1}' ({2})": "({2}) '{1}' ﻞﻴﻤﺤﺗ ﻞﺸﻓ",
            "(-11 عن التوقيت العالمي) ساموا، جزر ميدواي":
                "ﻱﺍﻭﺪﻴﻣ ﺭﺰﺟ ،ﺍﻮﻣﺎﺳ (ﻲﻤﻟﺎﻌﻟﺍ ﺖﻴﻗﻮﺘﻟﺍ ﻦﻋ 11-)",
            " * تم إنشاء ملف (MD5).": ".(MD5) ﻒﻠﻣ ﺀﺎﺸﻧﺇ ﻢﺗ * ",
            "كيلوبايت": "ﺖﻳﺎﺑﻮﻠﻴﻛ",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(patcher.to_visual(source), expected)

    def test_shaping_is_idempotent(self):
        source = "فشل تحميل '{1}' ({2})"
        once = patcher.to_visual(source)
        self.assertEqual(patcher.to_visual(once), once)

    def test_data_manager_tokens_stay_atomic(self):
        self.assertEqual(
            patcher.to_visual("المعالج: %tw_cpu_temp% °C"),
            "C° %tw_cpu_temp% :ﺞﻟﺎﻌﻤﻟﺍ",
        )
        self.assertEqual(
            patcher.to_visual("السطوع %tw_brightness_pct%%"),
            "%tw_brightness_pct%% ﻉﻮﻄﺴﻟﺍ",
        )

    def test_printf_formats_keep_logical_order(self):
        cases = {
            "%llu من %llu ملفات، %i%%": "%llu ﻣﻦ %llu ﻣﻠﻔﺎﺕ، %i%%",
            "%llu من %llu ميغابايت، %i%%": "%llu ﻣﻦ %llu ﻣﻴﻐﺎﺑﺎﻳﺖ، %i%%",
            "%llu/%llu ملفات,": "%llu/%llu ﻣﻠﻔﺎﺕ,",
            "%llu/%llu ميجابايت (%i%%)": "%llu/%llu ﻣﻴﺠﺎﺑﺎﻳﺖ (%i%%)",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertTrue(patcher.is_printf_format(source))
                self.assertEqual(patcher.to_visual(source), expected)
        self.assertFalse(patcher.is_printf_format("المعالج: %tw_cpu_temp% °C"))
        self.assertFalse(patcher.is_printf_format("السطوع %tw_brightness_pct%%"))

    def test_marks_and_bidi_controls_are_dropped(self):
        source = "سَلامٌ \u202eعليكم\u202c"
        result = patcher.to_visual(source)
        self.assertFalse(any(patcher._is_mark(ch) for ch in result))
        self.assertFalse(any(ord(ch) in patcher.BIDI_CONTROLS for ch in result))
        self.assertFalse(patcher.has_arabic(result))
        self.assertTrue(all(0xFE70 <= ord(ch) <= 0xFEFF or not ch for ch in result if ch != " "))

    def test_latin_and_empty_values_stay_untouched(self):
        for value in ("", "OrangeFox", "2026-12-19"):
            self.assertEqual(patcher.to_visual(value), value)

    def test_font_overrides_cover_theme_fonts_once(self):
        names = patcher.ARABIC_FONT_OVERRIDES
        self.assertEqual(len(names), 38)
        self.assertEqual(len(set(names)), 38)
        for required in ("menu", "title", "splash", "font1", "about", "of", "recovery"):
            self.assertIn(required, names)
        self.assertNotIn("OhnoSans", names)
        self.assertNotIn("OhnoSans-small", names)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name) / "source"
        gui = self.root / "bootable/recovery/gui/theme"
        (gui / "common/fonts").mkdir(parents=True)
        (gui / "common/languages").mkdir(parents=True)
        self.language = gui / "common/languages/ar_SA.xml"
        self.language.write_text(FIXTURE_XML, encoding="utf-8")

    def test_install_arabic_language_patches_fixture(self):
        patcher.install_arabic_language(self.root)
        patched = self.language.read_text(encoding="utf-8")
        fonts = self.root / "bootable/recovery/gui/theme/common/fonts"
        font = DEVICE / "prebuilt/fonts/DejaVuSans.ttf"
        self.assertEqual((fonts / "DejaVuSans.ttf").read_bytes(), font.read_bytes())
        self.assertEqual(
            hashlib.sha256((fonts / "DejaVuSans.ttf").read_bytes()).hexdigest(),
            patcher.ARABIC_FONT_SHA256,
        )
        self.assertEqual(
            (fonts / "DejaVuSans-LICENSE.txt").read_bytes(),
            (DEVICE / "prebuilt/fonts/DejaVuSans-LICENSE.txt").read_bytes(),
        )

        self.assertEqual(patched.count('type="fontoverride"'), 38)
        for name in patcher.ARABIC_FONT_OVERRIDES:
            needle = (
                f'<resource name="{name}" type="fontoverride" '
                'filename="DejaVuSans.ttf" scale="100"/>'
            )
            self.assertEqual(patched.count(needle), 1, name)

        tree = ET.fromstring(patched)
        self.assertEqual(tree.findtext("display"), "Arabic")
        strings = {
            element.attrib["name"]: element.text or ""
            for element in tree.find("resources")
            if element.tag == "string"
        }
        self.assertEqual(strings["system"], patcher.to_visual("القائمة الرئيسية"))
        self.assertEqual(strings["download_error"], patcher.to_visual("فشل تحميل '{1}' ({2})"))
        self.assertEqual(strings["digest_created"], patcher.to_visual(" * تم إنشاء ملف (MD5)."))
        self.assertEqual(strings["temp"], patcher.to_visual("المعالج: %tw_cpu_temp% °C"))
        self.assertEqual(strings["plain"], "OrangeFox")
        self.assertEqual(strings["kbyte"], " " + patcher.to_visual("كيلوبايت"))
        self.assertEqual(strings["mbyte"], " " + patcher.to_visual("ميجابايت"))
        self.assertIn('<string name="digest_created" version="2">', patched)
        self.assertIn('<string name="magisk_not_found_3"/>', patched)
        for name in patcher.ARABIC_ADDED_STRINGS:
            self.assertEqual(patched.count(f'<string name="{name}">'), 1, name)
            self.assertEqual(strings[name], patcher.to_visual(patcher.ARABIC_ADDED_STRINGS[name]))

        patcher.install_arabic_language(self.root)
        self.assertEqual(self.language.read_text(encoding="utf-8"), patched)

    def test_install_branding_only_replaces_about_photo(self):
        about = self.root / "bootable/recovery/gui/theme/portrait_hdpi/images/Default/About"
        splash = self.root / "bootable/recovery/gui/theme/portrait_hdpi/images/Splash"
        about.mkdir(parents=True)
        splash.mkdir(parents=True)
        (about / "maintainer.png").write_bytes(b"old-about")
        (splash / "user.png").write_bytes(b"stock-transparent")
        patcher.install_branding(self.root)
        self.assertEqual(
            (about / "maintainer.png").read_bytes(),
            (DEVICE / "prebuilt/branding/maintainer.png").read_bytes(),
        )
        self.assertEqual((splash / "user.png").read_bytes(), b"stock-transparent")
        self.assertNotIn(
            "splash_user.png",
            (TOOLS / "patch-orangefox-recovery.py").read_text(encoding="utf-8"),
        )
        self.assertFalse((DEVICE / "prebuilt/branding/splash_user.png").exists())

    def test_build_trim_keeps_default_arabic_language(self):
        script = (TOOLS / "make-vendor-boot.sh").read_text(encoding="utf-8")
        self.assertIn('RECOVERY_LANGUAGES_KEEP="en.xml ar_SA.xml"', script)
        self.assertIn('find "${RECOVERY_ROOT}/twres/languages"', script)
        self.assertIn('"${keep_language[@]}" -delete', script)
        board = (DEVICE / "BoardConfig.mk").read_text(encoding="utf-8")
        self.assertIn("TW_DEFAULT_LANGUAGE := ar_SA", board)


if __name__ == "__main__":
    unittest.main()
