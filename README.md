# OrangeFox Recovery (`fox_16.0`) لجهاز Poco X7 Pro / Redmi Turbo 4 (rodin)

شجرة جهاز (device tree) لبناء **OrangeFox Recovery R12.0 (`fox_16.0` / Android 16)** لجهاز rodin
بمشغّل MediaTek MT6899، مع بناء سحابي عبر GitHub Actions (تنتج صورتي `AVB-ENABLED` و`AVB-DISABLED` بحجم 64 MiB).

## الميزات والحالة الحالية

| الجزء | الحالة |
|---|---|
| قاعدة البناء | ✅ **OrangeFox R12.0 / `fox_16.0` (Android 16 / API 36)** |
| منصة النواة (GKI KMI) | ✅ `6.6.118-android15-8` مع `MODVERSIONS` + محمّل وحدات ذكي متعدد الأنوية (`6.6.x`) |
| اللمس والاهتزاز وشريحة الأمان | ✅ وحدات **Goodix + FocalTech + Xiaomi Touch + SCP**، الاهتزاز **`si_haptic.ko`** (تأخير آمن بعد اللمس)، و**`nxp_i2c` + `p73`** |
| منظومة فك التشفير (FBE / MiTEE) | ✅ `init.recovery.mitee.rc` + ملفات VINTF + مكتبات `libhardware_legacy` / `suspend` / `libtrusty` من الهاتف مباشرة |
| الشاشة والواجهة | ✅ شاشة **120Hz** (`TW_FRAMERATE := 120`) + لغة عربية افتراضية + انتظار sysfs للبطارية |
| صور الإصدار (AVB) | ✅ توليد تلقائي لنسختي **`AVB-ENABLED`** و**`AVB-DISABLED`** (نزع أعلام AVB الأولى فقط مع الحفاظ على `mi_ext`) |
| التحقق والاختبارات | ✅ اختبارات آلية + مدقّق `verify-tree.sh`؛ ⚠️ **التجربة الميدانية على العتاد مطلوبة لاعتماد الإصدار النهائي** |

## لماذا البناء على الهاتف مستحيل

المساحة المتاحة على جهازك الآن **1.6 جيجا** فقط، وبناء PBRP يكسر 80 جيجا.
لذلك المسار: ترفع هذا المجلد كمستودع GitHub → تشغّل الـ workflow → ينزل لك
`vendor_boot.img` جاهز للفلاش.

## كيف يعمل الاسترجاع على rodin (مهم)

rodin ليس جهاز recovery تقليدي:

* الكيرنل في `boot.img` (GKI، header v4)، والاسترجاع **لا يحمل كيرنل خاص به**.
* صور `vendor_boot.img` الأصلية تحتوي **ramdisk نوع platform** (تعريفات
  التخزين/الشاشة من MediaTek) + **ramdisk نوع recovery**.
* الـ DTB داخل vendor_boot **مغلّف بحاوية MTK من 64 بايت** (وثّقنا ذلك بالقياس).
* لذلك لا يكفي `mka vendorbootimage` وحده: البناء يعيد صنع ramdisk الـ platform
  من المصدر، وهو **ليس** مكافئاً للأصلي. الحل عندنا: إعادة تجميع vendor_boot
  مع الاحتفاظ بـ ramdisk الأصلي واستبدال جزئية الـ recovery فقط.

النتيجة: **`vendor_boot.img` بحجم 67,108,864 بايت بالضبط** تُفلَش على قسم
`vendor_boot`، ثم تقلع إلى الاسترجاع.

### ميزانية الحجم (قيدان حقيقيان)

1. **القيد القاتل: الـ ramdisk المشترك < 62,000,000 بايت** (platform + recovery
   مضغوطين). فوق هذا الحد يعيد الجهاز التشغيل بعد اللوجو بلا أي رسالة، لأن
   النواة تفكّ الـ initramfs عند `0x66f00000` وتدخل في الحجز التالي. الصورة
   الأصلية 43.4 ميجا. قطعة الـplatform الأصلية تُنقل كما هي وتُضغط `zstd -19`
   (~17.35 ميجا بدل 29.2)، فتبقى المساحة لقطعة استرجاع بحجم PBRP (~37.4 ميجا)
   والمجموع ≈ 54.8 ميجا.
2. قسم `vendor_boot` نفسه 64 ميجا، ومنها ~17.35 ميجا لـ platform + 0.42 ميجا
   للـ DTB + حصة avbtool + الجدول وbootconfig.

`make-vendor-boot.sh` يقيس الاثنين ويفشل برسالة واضحة قبل أن تصل صورة سيئة إلى
الهاتف. لا توقّع الصورة بمفتاح: الصورة الأصلية `algorithm NONE` والعيب الحقيقي
في التوقيع بمفتاح اختبار أن شكله مختلف (2112 بايت بدل 704).

### مخرجات البناء السحابي (Universal `.img` + KernelFlasher `.zip`)

يبني الـ workflow حالياً مخرجين فقط لتسريع دورة البناء والنشر:
1. **`OrangeFox-rodin-Universal-AVB-ENABLED.img`** و**`OrangeFox-rodin-Universal-AVB-DISABLED.img`**: النسخة الشاملة `.img` (تضم وحدات HyperOS 3/4 وAOSP 16/17 وrexprjkt OSS 16.2/17.0 وLineageOS 24 وHalcyon مع مطابقة GKI KMI الذكية).
2. **`OrangeFox-rodin-Universal-KernelFlasher.zip`**: حزمة تثبيت بأسلوب AnyKernel3 تُفلّش عبر **KernelFlasher** أو من الريكفري؛ تقرأ قسم `vendor_boot` الحالي على جهازك وتحتفظ بوحدات الروم/النواة والـ DTB (مع إزالة `mediatek,usb-offload`) والـ bootconfig والـ cmdline وتستبدل جزئية الريكفري فقط بـ OrangeFox، وتعود تلقائياً إلى `universal.img` المدمج إذا تجاوز الحجم ميزانية 62 ميجا (مثل منصة HyperOS الأصلية). يتطلب تعطيل التحقق من `vbmeta` مسبقاً.

### إصدارات OrangeFox (5 ملفات تعريف = 10 صور مع AVB)

يدعم OrangeFox الآن 5 ملفات تعريف مثبّتة بالبصمات:
- `universal`: نسخة شاملة تجمع وحدات HyperOS 3/4 (`6.6.118`) وrexprjkt OSS 16.2 (`6.6.89`) وAOSP 17/OSS 17.0 (`6.6.143`) وLineageOS 24 (`6.6.143-android15-8-ge73c6b29af13-4k`) في منصة واحدة (946 وحدة)، مع وحدتي `panel-o10` المصححتين من AOSP 16 لمجلد `6.6.118`، ودعم صريح لـrexprjkt OSS وLineageOS 24 عبر مصادر وحدات مثبّتة (`oss16` و`oss17` و`lineage24`) وقوائم تحميل خاصة بها؛ التغطية ثابتة/محلية فقط ولم تُختبر على العتاد.
- `hos`: نسخة HyperOS موحدة تغطي HyperOS 3/4 Global وChina على أنوية Android 15 GKI 6.6 (مبنية على خط الأساس ذي 247 وحدة).
- `aosp16`: نسخة منفصلة لـ AOSP 16 (Lunaris AOSP 3.14).
- `aosp17`: نسخة منفصلة لـ AOSP 17 (PixelOS 17.0).
- `halcyon`: نسخة منفصلة مبنية على زوج الصور المزوّد `boot (1).img` و`vendor_boot (1).img` لروم `POCO/halcyon_rodin` أندرويد 17 (`CP2A.260605.016`) ونواة `6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c`؛ تحتفظ بمنصة الـvendor_boot الأصلية (225 وحدة بترتيب `/lib/modules/*.ko` مسطح) وbootconfig (28 بايت) والـFDT الخام (447,811 بايت) وبصمة AVB الخاصة بها، مع تثبيت بصمة `boot (1).img` في البيان. فحوص ثابتة/محلية فقط ولم تُختبر على العتاد.

لكل ملف تعريف نسختا AVB (مفعّلة/معطّلة)، أي **10 صور إجمالًا** تصدر كملفات منفصلة في GitHub Release بلا أي ZIP جامع:
`OrangeFox-rodin-Universal-AVB-ENABLED.img`،
`OrangeFox-rodin-Universal-AVB-DISABLED.img`،
`OrangeFox-rodin-HyperOS-AVB-ENABLED.img`،
`OrangeFox-rodin-HyperOS-AVB-DISABLED.img`،
`OrangeFox-rodin-AOSP16-AVB-ENABLED.img`،
`OrangeFox-rodin-AOSP16-AVB-DISABLED.img`،
`OrangeFox-rodin-AOSP17-AVB-ENABLED.img`،
`OrangeFox-rodin-AOSP17-AVB-DISABLED.img`،
`OrangeFox-rodin-Halcyon-AVB-ENABLED.img`،
`OrangeFox-rodin-Halcyon-AVB-DISABLED.img`.
لا تُخلط أبدًا منصات HyperOS مع AOSP/Halcyon أو خطوط أساس الأنوية المختلفة. طريقة
`import-aosp-vendor-boot.sh` القديمة تبقى لاستيراد روم AOSP جديد فقط، ومدخلات
`aosp16`/`aosp17`/`halcyon` مثبّتة في `prebuilt/profiles/`.

## المحتويات

```
device/xiaomi/rodin/
├── BoardConfig.mk              إعدادات اللوح (قيم من دامبك)
├── device.mk / pb_rodin.mk      تعريف منتج PBRP ومحتوى الـ ramdisk
├── twrp_rodin.mk / fox_rodin.mk تعريف منتج OrangeFox وإعدادات اللوحة
├── AndroidProducts.mk          أهداف lunch (pb_rodin-eng و twrp_rodin-bp2a-eng)
├── vendorsetup.sh
├── recovery/root/              fstab + twrp.flags + init rc + first_stage
├── prebuilt/                   مخرجات الاستخراج (kernel, dtb, vendor_ramdisk00, stock vendor_boot)
├── proprietary/                تُملأ بالـ blobs (vendor-blobs.mk + README)
└── tools/
    ├── extract-prebuilts.sh    يستخرج الـ prebuilts من دامب الفلاشة (مُجرَّب)
    ├── vendor_boot_tool.py     parse/rebuild/استخراج ramdisks (مُجرَّب round-trip)
    ├── vendor_ramdisk.py       فكّ lz4 + قراءة cpio ببايثون خالص (بدون tools)
    ├── collect-blobs.sh        جمع الـ blobs + الوحدات (+ --check)
    ├── import-aosp-vendor-boot.sh  استيراد platform الـ AOSP + bootconfig من روم
    ├── vendor_boot_profiles.py التحقق من ملفات التعريف (universal وhos وaosp16 وaosp17 وhalcyon) ومصادر OSS وLineageOS 24 المثبّتة
    ├── make-vendor-boot.sh     المسار القديم (HOS/AOSP × AVB) + حماية الحجم
    └── make-orangefox-vendor-boot.sh  تجميع vendor_boot لـ OrangeFox
.github/workflows/pbrp-build.yml      البناء السحابي لـ PBRP
.github/workflows/orangefox-build.yml البناء السحابي لـ OrangeFox (تشغيل يدوي فقط)
.github/actionlint.yaml          تعريف labels الخاصة بـ Avrea لـ actionlint
bash tools/setup-swap.sh         swap للـ CI
docs/                             ملاحظات rodin + البناء والفلاش
```

## الخطوات العملية

### 1) املأ الـ prebuilts (على الهاتف ممكن)

```bash
cd device/xiaomi/rodin
bash tools/extract-prebuilts.sh /storage/emulated/0/HyperOS.4.0.3.0.Rodin.CN/images
```

تنتج: `prebuilt/kernel` و`prebuilt/vendor_ramdisk00` و
`prebuilt/dtb/mt6899-rodin.dtb` و`prebuilt/vendor_boot_stock.img`.

### 2) اجمع الـ blobs (تحتاج PC أو استخراج من الفلاشة)

هذه الملفات مسؤولة عن **فتح تشفير /data** (KeyMint/Weaver عبر MiTEE) وعن
**عمل اللمس** داخل الاسترجاع. راجع `device/xiaomi/rodin/proprietary/README.md`.
بدونها: البناء ينجح لكن الاسترجاع أنقص (لا فك تشفير ولا لمس).

### 3) ارفع المستودع وشغّل البناء

```bash
git init && git add -A && git commit -m "PBRP device tree for rodin"
git remote add origin git@github.com:<user>/<repo>.git
git push -u origin main
```

ثم من تبويب Actions: `Build PBRP for rodin` → Run workflow
(الفرع الافتراضي `android-14.0`). بعد ~1–3 ساعات ينزل
`vendor_boot-rodin.img` في الـ artifacts.

### 3.1) مسار OrangeFox (اختياري، غير مُثبت على العتاد)

المسار الرسمي هو `fox_16.0` من OrangeFox (قاعدة AOSP 16، وإصدار المصدر
**R12.0** وليس R12.1). الـ workflow `Build OrangeFox for rodin` يعمل بتشغيل
يدوي فقط، ويُثبّت commits الـ manifest و`bootable/recovery` و`build/make` و
`build/soong` و`vendor/twrp` و`vendor/recovery` قبل البناء:

**Avrea (أسرع):** الـ runner الافتراضي هو
`avrea-ubuntu-24.04-16-vcpu` (64 GB RAM، بسعر \$0.032/دقيقة حسب صفحة
Avrea). لتشغيله:

1. سجّل الدخول إلى <https://console.avrea.com> وثبّت **Avrea GitHub App**
   على هذا المستودع أو على المؤسسة المالكة له.
2. اترك الـ workflow في `.github/workflows/` — GitHub هو من يجدول التشغيل،
   وAvrea ينفّذه على عتاده.
3. اختياري: فعّل Git checkout acceleration والـ cache المجاور للـ runner.

إن لم يكن الـ App مثبّتاً على المستودع سيبقى الـ job في قائمة الانتظار ولن
يبدأ شيء. عندها اختر `ubuntu-24.04` من قائمة `runner` للرجوع إلى GitHub.
خيار `build_jobs=0` يضبط عدد المهام تلقائياً على `nproc` (بحد أقصى 24).
القرص الافتراضي للـ runner غير موثّق؛ إن رفض فحص السعة (55 GiB) فاختر
`avrea-disk-ofox-200gb` من قائمة `disk` (قرص 200 GB بسعر \$0.50/GB/شهر،
أي نحو \$100/شهر متناسباً مع مدة التوفير). هذا الخيار صريح ولا يُفعّل تلقائياً.
انتبه: تشغيل `workflow_dispatch` ينسخ القرص المنشور ثم يتجاهل التغييرات، لذلك
القرص يوفّر السعة أثناء التشغيل فقط ولا يحفظ شجرة البناء بين التشغيلات؛
`actions/cache` هو ما يحفظ ccache بينها.

```
lunch twrp_rodin-bp2a-eng
mka vendorbootimage avbtool
bash device/xiaomi/rodin/tools/make-orangefox-vendor-boot.sh
```

الناتج لكل ملف تعريف مثل `OrangeFox-rodin-HyperOS-AVB-ENABLED.img`
أو `OrangeFox-rodin-AOSP17-AVB-DISABLED.img` يحتفظ بـ platform الفلاشة
الأصلية و DTB/الغلاف الخاص بملف التعريف، ويستبدل جزئية الـ recovery فقط.
تُنشر الصور كملفات مستقلة (`.img` و`.img.sha256` وملفات الفحص والتقرير) في
GitHub Release بلا ZIP جامع. هوية المشرف في صفحة About وشاشة البداية هي
`nader` مع صورته، ويُركّبها `tools/patch-orangefox-recovery.py` أثناء البناء
مع إصلاحات اللغة العربية والاهتزاز والسجلات. لا صورة من هذا المسار مُعتمدة
للفلاش، والاختبار على العتاد ما زال مطلوباً.

أول بناء ناجح: [run 46431159944](https://github.com/catui0041-alt/PitchBlack-rodin/actions/runs/46431159944)
على commit `cf8e499`. الصورة 67,108,864 بايت، وSHA-256:
`75385bad7241434f1b0207ea19bdcec5f32f171c42491ead24758968ae784c2e`.
فُحصت محلياً: توافق SHA، وصحة footer الـ AVB (`algorithm NONE`)، وتطابق
الـ DTB/الغلاف بايت ببايت مع الأصل، ووجود 7 وحدات recovery وملفات
OrangeFox الأساسية. هذا يثبت سلامة الحاوية والبناء فقط، **وليس الإقلاع**.

### 4) الفلاش

```bash
fastboot flash vendor_boot vendor_boot-rodin.img
fastboot reboot recovery
```

للرجوع للوضع الأصلي:

```bash
fastboot flash vendor_boot device/xiaomi/rodin/prebuilt/vendor_boot_stock.img
```

## تحذيرات

* **البوت لودر يجب أن يكون مفتوحاً** (جهازك يبدو كذلك لأنه يحمل Magisk/KSU).
* احتفظ دائماً بـ `prebuilt/vendor_boot_stock.img` — هذه شبكة الأمان الوحيدة.
* لا تفلش `recovery.img` على هذا الجهاز؛ الاسترجاع يعمل من `vendor_boot`.
* إن لم يقلع الاسترجاع: التقط `recovery.log` من `/tmp` داخل الاسترجاع أو استخدم
  `adb logcat` من وضع fastbootd، وراجع `docs/RODIN-NOTES.md`.
* توقيع AVB يبقى بمفتاح AOSP التجريبي: هذا يعني أن الصورة **غير موقَّعة رسمياً**،
  وهو المتوقع لأي recovery غير رسمي.

## الترخيص

هذا المستودع مفتوح المصدر تحت رخصة **Apache License 2.0** — النص الكامل في
[`LICENSE`](LICENSE)، والاستثناءات في [`NOTICE`](NOTICE).

الرخصة تغطي الشيفرة والأدوات والتوثيق الأصلي في هذا المستودع. ملفات
`device/xiaomi/rodin/prebuilt/` و`device/xiaomi/rodin/proprietary/` هي
بيانات/مكتبات من Xiaomi وMediaTek وتبقى تحت شروط أصحابها، ولا يعيد هذا
المستودع ترخيصها. مكوّنات OrangeFox وTWRP وPBRP وAOSP تحتفظ برخصها الأصلية.

## الإسناد (مهم قانونياً وأخلاقياً)

قيم العتاد وبنية images مؤكَّدة من دامب الجهاز نفسه. البنية العامة لبناء
الاسترجاع على هذا اللوح استَفدتُ فيها من المنفذ العام (مفتوح المصدر) لـ rodin:

* <https://github.com/woshimaniubi8/orangefox_twrp_device_xiaomi_rodin>

لم أنسخ شيفرته كما هي، لكن قائمة الـ blobs المطلوبة وتقنيات العمل (ramdisk
الأصلي + FBE + اللمس + إقلاع الخدمات) مبنية على ما وثّقه صاحب ذلك المنفذ.
كذلك استُلهمت وأُعيد تنفيذها هنا من تصميمه: إزالة `mediatek,usb-offload` من
DTB الخاص بـ xHCI (في `tools/patch-vendor-boot-dtb.py`)، وترك `init.rc` العام
مالكاً وحيداً لـ ConfigFS/FunctionFS مع إبقاء إعداد UDC في
`init.recovery.usb.rc`، وترتيب تحميل وحدات scp/اللمس. المستودع المرجعي لا يحمل
ملف LICENSE صريحاً، والإسناد هنا ليس ترخيصاً لإعادة التوزيع. PBRP نفسه
Apache-2.0، وTWRP الذي يبني عليه GPL. احتفظ بهذا الإسناد إن نشرت شجرتك.
