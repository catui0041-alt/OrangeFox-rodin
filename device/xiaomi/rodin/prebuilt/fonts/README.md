# Arabic-capable OrangeFox UI font

`DejaVuSans.ttf` is the unmodified DejaVu Sans regular face (format version
2.37, 759720 bytes, sha256
`b4c632e3cdf9acc7f28758fb5a323c8524d7fc6660d46904d9b6cbe2809c419c`).

It is bundled because the OrangeFox theme fonts (Roboto, GoogleSans,
InterDisplay, ...) have no Arabic glyphs, and the recovery FreeType renderer
(`minuitwrp/truetype.cpp`) blits one glyph per codepoint with no bidi and no
complex-text shaping. `DejaVuSans.ttf` carries complete Latin glyphs plus the
Arabic Presentation Forms-B codepoints the patcher produces.

`patch-orangefox-recovery.py` copies the font and its licence into
`bootable/recovery/gui/theme/common/fonts/`, emits `fontoverride` entries for
every theme font loaded by `ui.xml` (`themes/font.xml`, `resources/images.xml`,
`splash.xml`) in `gui/theme/common/languages/ar_SA.xml`, and rewrites the
Arabic `<string>` values into shaped Presentation Forms-B in visual
left-to-right order (harakat/combining marks and bidi controls are stripped
because the renderer cannot draw them).

Licensed under the Bitstream Vera Fonts license; see
`DejaVuSans-LICENSE.txt` (copied next to the font in the theme tree).
