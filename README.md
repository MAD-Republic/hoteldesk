# مكتب المتابعة — بيانات الفنادق (الجزء الأول)

تطبيق ويب بسيط (ملف واحد) لموظف الحجوزات: يكتب اسم الفندق، فيطلعله **التليفون**، **الموقع**، و**إيميلات الأقسام المنشورة على موقع الفندق** — كل حاجة ومعاها المصدر وتاريخ آخر تحقق.

## المبدأ
- **مفيش اختراع بيانات.** لو مفيش إيميل منشور، التطبيق يكتب «ملقيتش» ويقول المصادر اللي اتفحصت.
- **مصادر مجانية بالكامل، بدون أي مفتاح يحتاج بطاقة:** OpenStreetMap/Nominatim، Wikidata، وموقع الفندق نفسه.
- **القاعدة بتكبر مع الاستخدام:** كل فندق الموظف يدوّر عليه بيتحفظ، وملف `data/hotels.json` بيتحدّث آليًا كل يوم.

## الملفات
```
index.html                      التطبيق (عربي RTL، موبايل أولًا، بدون أي مكتبات خارجية)
data/hotels.json                قاعدة البيانات (كل فندق: تليفون، موقع، إيميلات، مصدر، تاريخ تحقق)
data/queue.json                 فنادق الموظفين طلبوها ولسه ما اتفحصتش
scripts/refresh.py              سكربت الجمع والفحص (Nominatim + Wikidata + موقع الفندق)
.github/workflows/refresh.yml   مهمة مجدولة: تفحص 5 فنادق كل يوم وتعمل commit بالنتيجة
```

## التشغيل محليًا
```bash
python3 -m http.server 8080
# افتح http://localhost:8080
```
مهم: لازم سيرفر (مش فتح الملف مباشرة) عشان المتصفح يقدر يقرأ `data/hotels.json`.

## إضافة فندق / إعادة فحص
```bash
pip install requests
python3 scripts/refresh.py --add "Kempinski Nile Hotel" --city Cairo
python3 scripts/refresh.py --refresh 5     # يعيد فحص أقدم 5 صفوف
python3 scripts/refresh.py --from-queue    # يستهلك قائمة انتظار الموظفين
```

## النشر على GitHub Pages
1. اعمل ريبو (عام) وارفع الملفات.
2. Settings → Pages → Branch: `main` / root.
3. Actions: المهمة `refresh.yml` هتشتغل تلقائيًا كل يوم (محتاجة `Read and write permissions` في Settings → Actions → General).

## اللي المصادر المجانية مش قادرة عليه
- مواقع السلاسل الكبيرة (Marriott، Hilton، Four Seasons، IHG) بترفض الطلبات الآلية (403)، وغالبًا مش بتنشر إيميلات أصلًا (بتستخدم فورم).
- ناس كتير من الفنادق مش متسجلة على الخريطة بموقع/تليفون.
- الإيميلات اللي على مواقع الحجز (Booking، Expedia) مش بتتاخد — مش مصدر رسمي.
- من المتصفح نفسه مفيش طريقة نقرأ بيها موقع الفندق مباشرة (المتصفح بيمنع)، عشان كده الجمع بيحصل في المهمة المجدولة مش لحظيًا.

## نتيجة الاختبار الفعلي (22 ديسمبر 2026)
اتفحصت 8 فنادق حقيقية على المصادر المجانية:

| الفندق | النتيجة |
|---|---|
| Kempinski Nile Hotel, Cairo | ✅ 4 إيميلات (reservation.cairo@ / reservations.cairo@ / meetings.cairo@ / restaurant.cairo@) + تليفون من Wikidata |
| Steigenberger Hotel El Tahrir, Cairo | ✅ 3 إيميلات (reservations.eltahrir@ / frontoffice.eltahrir@ / cairo.eltahrir@) — الموقع بتاع السلسلة فيه إيميلات فنادق تانية، واتجاهلت |
| InterContinental Cairo Semiramis | ✅ info.semiramisic@ihg.com |
| Pyramids View Inn, Giza | ✅ samy@pyramidsviewinn.com (فندق صغير مستقل) |
| Sofitel Cairo El Gezirah | ⚠️ h5307@sofitel.com — إيميل بكود الفندق، مش مؤكد إنه مقروء من حد |
| The Nile Ritz-Carlton, Cairo | ⛔ الموقع اتفتح ومفيش إيميل منشور (فورم بس) → «ملقيتش» |
| Four Seasons Cairo at Nile Plaza | ⛔ الموقع رفض الوصول (403) → «ملقيتش» + المصدر اللي اتفحص |
| Hilton Cairo Zamalek | ⛔ الموقع رفض الوصول (403) |

الخلاصة: الفنادق المستقلة والسلاسل اللي بتنشر إيميلات بتنجح؛ مواقع Marriott/Hilton/FourSeasons/IHG بتحجب الطلبات الآلية.

## اللي جاي
1. زرار «ضيف موقع الفندق» يدويًا للفنادق اللي مالهاش موقع في الخريطة.
2. خدمة صغيرة مجانية (Google Apps Script أو Cloudflare Worker) عشان البحث يرجّع الإيميلات لحظيًا بدل ما يستنى التحديث اليومي.
3. بعد كده: قوالب الإيميلات (غرفة غلط / وجبة غلط / waiver للـ non-refundable) فوق نفس البيانات.

## تطبيق أندرويد (APK)

نفس الموقع متغلّف في تطبيق أندرويد بسيط (WebView) بيحمّل ملفات الموقع من جوّه الـ APK، فالواجهة والبيانات شغالة أوفلاين. اسم التطبيق على الموبايل: **بحث الفنادق**.

- كود التطبيق في مجلد `android/`.
- البناء بيحصل مجانًا على GitHub Actions مع كل push على `main` (وممكن تشغّله يدويًا من تبويب Actions → «بناء APK أندرويد» → Run workflow).
- تحميل النسخة: تبويب **Actions** → آخر تشغيل أخضر لـ «بناء APK أندرويد» → قسم **Artifacts** → `hoteldesk-debug-apk` → فك ضغط الملف وتثبيت الـ APK.
- الـ APK نسخة **debug** للتجربة والتوزيع الداخلي، مش منشورة على Google Play.
- البيانات اللي جوه الـ APK نسخة وقت البناء؛ البحث الأونلاين عن فنادق جديدة (OpenStreetMap) بيحتاج إنترنت، والباقي بيشتغل من غير نت.
