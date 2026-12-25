# البناء والفلاش

## 1) تجهيز الـ prebuilts

من مجلد `device/xiaomi/rodin`:

```bash
bash tools/extract-prebuilts.sh <مجلد يحتوي boot.img و vendor_boot.img>
```

إن لم تمرّر مساراً، يُجرّب تلقائياً:
`/storage/emulated/0/HyperOS.4.0.3.0.Rodin.CN/images`.

المخرجات المتوقعة (من دامب الفلاشة المثبّتة — حاليًا عالمي `OS3.0.302.0.WOJMIXM`):

```
prebuilt/kernel                    17,184,688 بايت  (lz4 legacy — من الإصدار السابق، لا يُضمَّن في البناء)
prebuilt/vendor_ramdisk00          29,241,054 بايت  (lz4 legacy، 244 وحدة بنواة 6.6.118)
prebuilt/dtb/mt6899-rodin.dtb        444,841 بايت  (FDT)
prebuilt/dtb/mt6899-rodin.dtb.mtk-wrapped  نسخة بالحاوية الأصلية للمقارنة
prebuilt/vendor_boot_stock.img      67,108,864 بايت (شبكة الأمان للرجوع)
```

## 2) بناء سحابي (المسار الموصى به)

1. ارفع المستودع إلى GitHub.
2. Actions → **Build PBRP for rodin** → Run workflow.
   * `pbrp_branch`: `android-14.0` افتراضياً، و`android-12.1` بديل.
   * `build_jobs`: 4 مناسب لرَنر 16 جيجا. قلّله إذا رأيت swap كثيف.
   * `sign_image`: ينصح بإبقائه `true`.
3. عند النجاح حمّل الـ artifact: `vendor_boot-rodin.img` + `.sha256` + `build-info.md`.

الـ workflow يتحقق قبل الفلاش من:
* وجود الـ prebuilts وبحجم `vendor_boot_stock.img` الصحيح.
* مساحة قرص ≥ 98 جيجا وذاكرة ≥ 14 جيجا (وإلا يفشل برسالة واضحة بدل السقوط في منتصف البناء).
* أن الصورة النهائية = 67,108,864 بايت، وأن `sha256sum --check` يمر، وأن
  `avbtool verify_image` ينجح، وأن أداة التجميع تعيد قراءة الصورة بنجاح.

### إضافة الـ blobs إلى البناء

الـ blobs تُنسخ إلى `recovery/root/...` عبر `proprietary/vendor-blobs.mk`. أي
ملف غير موجود يُتجاهل بصمت، فتحقق من سجل البناء والأخطاء داخل الاسترجاع:

```bash
# داخل الاسترجاع
adb shell "logcat -d | grep -Ei 'keymint|weaver|gatekeeper|touch'"
```

## 3) بناء محلي (على PC)

```bash
repo init --depth=1 -u https://github.com/PitchBlackRecoveryProject/manifest_pb -b android-14.0
repo sync -c -j8 --no-clone-bundle --no-tags
cp -a <هذا المستودع>/device/xiaomi /path/to/PBRP/device/  # أو rsync
cd /path/to/PBRP

export ALLOW_MISSING_DEPENDENCIES=true
export GOMEMLIMIT=6GiB GOGC=20 _JAVA_OPTIONS=-Xmx3g
. build/envsetup.sh
lunch pb_rodin-eng
mka vendorbootimage

# ثم التجميع النهائي (يستبدل ramdisk الـ recovery ويوقّع الصورة)
bash device/xiaomi/rodin/tools/make-vendor-boot.sh
```

المتطلبات: ~100 جيجا مساحة، 16 جيجا رام على الأقل + swap (استخدم
`bash tools/setup-swap.sh`)، وlz4 وpython3.

> استدعِ كل سكربت عبر `bash` دائماً (كما يفعل الـ CI). الشجرة تُحرَّر من
> الهاتف، و`/sdcard` لا يحمل بت تنفيذ أصلاً، فلا يمكن تثبيته في git من هناك؛
> والاستدعاء المباشر (`tools/x.sh`) يفشل بـ `Permission denied` وexit 126
> بعد نجاح البناء كاملاً. السكربتات التنفيذية محفوظة بـ mode 100755 في
> الفهرسه (`bash tools/verify-tree.sh` يفحص ذلك).

## 3.5) صور OrangeFox الحالية (5 ملفات تعريف = 10 صور)

يعتمد OrangeFox على `prebuilt/vendor_boot_profiles.json` ويبني خمسة ملفات تعريف:
- `universal`: نسخة شاملة (HyperOS 3/4 + AOSP 16/17 + rexprjkt OSS 16.2/17.0 + LineageOS 24، GKI 6.6) تجمع وحدات `6.6.118` (247) و`6.6.89` (248) و`6.6.143` لـAOSP/OSS (226) و`6.6.143-android15-8-ge73c6b29af13-4k` لـLineageOS 24 (225) — 946 وحدة — مع وحدتي `panel-o10` المصححتين من AOSP 16. تدعم OSS 16.2/17.0 وLineageOS 24 صراحةً عبر مصادر `oss16`/`oss17`/`lineage24` المثبّتة في البيان؛ تُحفظ بيانات LineageOS الأصلية وتُعاد كتابة بادئات `modules.dep` فقط إلى مسارات نسبية، مع حماية رمزية لوحدات SCP/اللمس في مجلد OSS 16.2. التوافق مع أنوية OSS وLineageOS 24 ثابت/محلي فقط ولم يُختبر على العتاد.
- `hos`: نسخة HyperOS موحدة (Global وChina، HyperOS 3/4، أنوية Android 15 GKI 6.6، مبنية على خط الأساس ذي 247 وحدة).
- `aosp16`: AOSP 16 (Lunaris AOSP 3.14).
- `aosp17`: AOSP 17 (PixelOS 17.0).
- `halcyon`: بروفايل منفصل لروم `POCO/halcyon_rodin` أندرويد 17 (`CP2A.260605.016`) ونواة `6.6.143-kana-vane-hota-4k-g6fe9e94d9b0c`، مبني على `boot (1).img` (SHA-256 `31b138ee…`) و`vendor_boot (1).img` (SHA-256 `2474dd13…`) المزوّدين؛ يحتفظ بـ225 وحدة مسطحة في `/lib/modules/*.ko` كلها بنفس vermagic، وبـbootconfig بحجم 28 بايت (`androidboot.serialconsole=0\n`)، وFDT خام بحجم 447,811 بايت، وبصمة AVB `POCO/halcyon_rodin`. يُحفظ كملف تعريف مستقل لئلا يتجاوز حجم الـramdisk المشترك حد 62,000,000 بايت (المجموع المتوقع نحو 60,366,000 بايت مع قطعة الاسترجاع المرجعية). فحوص ثابتة/محلية فقط ولم يُختبر على العتاد.

أسماء الصور المنشورة في GitHub Release كملفات مستقلة (بلا أي ZIP) تكون:

| الصورة | متى تُستعمل |
|---|---|
| `OrangeFox-rodin-Universal-AVB-ENABLED.img` | HyperOS 3/4 وAOSP 16/17 وrexprjkt OSS وLineageOS 24 على GKI 6.6 (AVB مفعّل) |
| `OrangeFox-rodin-Universal-AVB-DISABLED.img` | HyperOS 3/4 وAOSP 16/17 وrexprjkt OSS وLineageOS 24 على GKI 6.6 (AVB معطّل) |
| `OrangeFox-rodin-HyperOS-AVB-ENABLED.img` | HyperOS 3/4 Global وChina (AVB مفعّل) |
| `OrangeFox-rodin-HyperOS-AVB-DISABLED.img` | HyperOS 3/4 Global وChina (AVB معطّل) |
| `OrangeFox-rodin-AOSP16-AVB-ENABLED.img` | AOSP 16 (Lunaris AOSP 3.14) (AVB مفعّل) |
| `OrangeFox-rodin-AOSP16-AVB-DISABLED.img` | AOSP 16 (Lunaris AOSP 3.14) (AVB معطّل) |
| `OrangeFox-rodin-AOSP17-AVB-ENABLED.img` | AOSP 17 (PixelOS 17.0) (AVB مفعّل) |
| `OrangeFox-rodin-AOSP17-AVB-DISABLED.img` | AOSP 17 (PixelOS 17.0) (AVB معطّل) |
| `OrangeFox-rodin-Halcyon-AVB-ENABLED.img` | Halcyon (POCO/halcyon_rodin، نواة kana-vane-hota 6.6.143) (AVB مفعّل) |
| `OrangeFox-rodin-Halcyon-AVB-DISABLED.img` | Halcyon (POCO/halcyon_rodin، نواة kana-vane-hota 6.6.143) (AVB معطّل) |

نسخ `AVB-DISABLED` تزيل `avb`/`avb_keys` من first-stage fstab فقط دون كتابة أي
تجاوز في bootconfig. تنشر CI كل `.img` مع `.sha256` الخاص به وملفات
`RODIN-ORANGEFOX-SHA256SUMS.txt` و`RODIN-ORANGEFOX-OUTPUTS.tsv`
و`RODIN-ORANGEFOX-BUILD.md` و`build-info.md` كأصول Release منفصلة، كي ينزّل
المستخدم صورته فقط. صور AOSP/Halcyon تحتفظ بمنصتها وbootconfig وDTB الخام (FDT
غير ملفوف) وبصمة AVB الخاصة بكل روم، ولا تستخدم أي جزء من HyperOS.

> **تحذير الجدول الأول**: لا تجعل أي ملف داخل قطعة الاسترجاع يحمل نفس مسار ملف
> في قطعة الـplatform (خصوصاً `first_stage_ramdisk/fstab.mt6899`)؛ فالأجزاء تُفكّ
> بالترتيب وملف الاسترجاع يحجب ملف الفيرموير — وهو سبب التوقف عند لوجو POCO.

خيارات `make-orangefox-vendor-boot.sh`: `--profile <id>|all` (الافتراضي
`hos`)، `--out-dir`، `--both-avb`، `--no-avb --strip-avb-fstab`.
وصورة `vendor_boot-rodin-HOS/AOSP-*` تخص المسار القديم `make-vendor-boot.sh`
فقط.

## 3.6) حزمة KernelFlasher (`OrangeFox-rodin-Universal-KernelFlasher.zip`)

بالإضافة إلى صورتي `OrangeFox-rodin-Universal-AVB-{ENABLED,DISABLED}.img`، يُنتج الـ workflow حزمة ZIP بأسلوب AnyKernel3 يمكن تفليشها مباشرة عبر تطبيق **KernelFlasher** (أو من داخل الريكفري):
- تسحب `vendor_boot` الحالي للفتحة النشطة وتحفظ نسخة احتياطية في `/sdcard/Download/` إن أمكن.
- تستعمل الأداة الثابتة `tools/rodin_vbpatch` لاستبدال جزئية الاسترجاع فقط بـ OrangeFox مع الحفاظ على منصة الروم/النواة الحالية والـ DTB (مع ترقيع `mediatek,usb-offload`) والـ bootconfig والـ cmdline.
- إذا تجاوز مجموع الـ ramdisk ميزانية 62,000,000 بايت (كما في منصة HyperOS الأصلية بحجم 29 ميجا)، تتراجع تلقائياً إلى تفليش `universal.img` المدمج ثم تتحقق من SHA-256 بعد القراءة العكسية.
- **شرط مهم**: يجب أن يكون التحقق من `vbmeta` معطّلاً مسبقاً على الجهاز.

## 4) الفلاش

```bash
# احتياط إلزامي أولاً
adb reboot bootloader
fastboot getvar current-slot
fastboot getvar partition-size:vendor_boot     # يجب أن يطبع 0x4000000 (64 MiB)
fastboot flash vendor_boot_a OrangeFox-rodin-HyperOS-AVB-ENABLED.img
fastboot reboot recovery
```

اسم القسم المطلوب: `vendor_boot_a` أو `vendor_boot_b` (الفتحة النشطة من
`current-slot`). لا تستعمل `vendor_boot_ab`.

إن رفض البوت لودر الاسم المجرّد (رسالة "partition not found") فهذا **خطأ بلا كتابة**،
واستعمل اسم الفتحة النشطة من `current-slot` (عادة `_a`):

```bash
fastboot flash vendor_boot_a vendor_boot-rodin.img
```

وتقبل بعض بوت لودرات MTK الصيغة `_ab` كما تفعل حزمة الفلاش الخاصة بالجهاز. كل هذه
الأسماء تكتب **القسم نفسه**؛ لا تفلّش أي اسم آخر في هذه الجلسة، وبالخصوص
`preloader`/`lk`/`bootloader` — فهنا فقط يوجد الهاردبريك الحقيقي.

للرجوع (الصورة التي يعمل بها الجهاز فعلاً — نفس الخط الأساسي المُثبَّت في الشجرة):

```bash
# أولاً: ما اسم الفتحة النشطة؟ ثم استخدمه في الأمرين
fastboot getvar current-slot
fastboot flash vendor_boot_a device/xiaomi/rodin/prebuilt/vendor_boot_stock.img
fastboot reboot
```

> خط الأساس الحالي = `d6921924…` (`OS3.0.302.0.WOJMIXM`، نواة
> `6.6.118-android15-8-g461cf67b3067`، 244 وحدة) — وهي **نفس** الصورة الموجودة
> على جهازك الآن في `/storage/emulated/0/HyperOS4_Rodin/images/vendor_boot.img`
> (تحقّقنا من التطابق بالـsha256). لا تستعمل الخط الأقدم `f3e58747…` (6.6.89):
> وحداته لا تُحمَّل على نواة 6.6.118 فيتوقف first-stage قبل تركيب التخزين.

## 5) أدوات التشخيص

```bash
# معلومات صورة (بدون أي تبعيات)
python3 device/xiaomi/rodin/tools/vendor_boot_tool.py info vendor_boot-rodin.img

# اختبار ذاتي: إعادة بناء الصورة الأصلية ومقارنتها
python3 device/xiaomi/rodin/tools/vendor_boot_tool.py rebuild \
    prebuilt/vendor_boot_stock.img /tmp/rt.img
cmp /tmp/rt.img prebuilt/vendor_boot_stock.img && echo "الأداة سليمة"
```

## تحذيرات أخيرة

* **لا تتجاوز 62,000,000 بايت للـ ramdisk المشترك** (platform + recovery مضغوطين).
  تجاوزه = بوتلوب فوري بلا رسالة؛ السكربت يرفض البناء في هذه الحالة. قطعة
  الـplatform تُنقل كما هي من الفيرموير وتُضغط `zstd -19` (~17.35 ميجا بدل
  29.2)، فتبقى المساحة الكافية لقطعة الاسترجاع.
* **لا تجعل ملفات الشجرة تحجب ملفات الـplatform**: قطعة الاسترجاع تُفكّ فوق
  قطعة الـplatform، فأي `first_stage_ramdisk/fstab.mt6899` فيها يحلّ محل جدول
  الفيرموير (فيه `mi_ext` والـoverlays و`avb_keys`) ويتوقف الجهاز عند اللوجو.
  الشجرة تثبّت جدولها باسم `fstab.emmc` فقط، والسكربت يرفض غير ذلك.
* **لا توقّع بمفتاح** — الصورة الأصلية `algorithm NONE`؛ التوقيع بمفتاح اختبار
  يغيّر شكل vbmeta (2112 بدل 704 بايت) وهذا ما لا يعرفه البوت لودر.
* الفلاش على جهاز **مفتوح البوت لودر** فقط.
* لا تفلش `recovery.img` — الاسترجاع يسكن في `vendor_boot` على هذا اللوح.
* أول إقلاع قد يفشل؛ لا تحذف `vendor_boot_stock.img` أبداً.
