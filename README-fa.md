# ویرا وی‌پی‌ان (ViraVPN)

## ساختار
- `backend/` بک‌اند سبک FastAPI + پنل مدیریت (فارسی، RTL، وزیرمتن) در `/admin` — بدون نیاز به ابزارهای ساخت اندروید
- `android/` اپ اندروید = فورک ics-openvpn (فلِیوِر skeleton) + رابط فارسی در `main/src/skeleton/java/ir/viravpn/`
- `tools/apk-builder.html` سازنده آفلاین APK (یک فایل، بدون اینترنت)
- `builder/` سورس سازنده (`apktool.js`، `page.html`؛ با `python3 builder/make.py` فایل `tools/apk-builder.html` ساخته می‌شود)
- `install.sh` نصب یک‌خطی + منوی مدیریت `viravpn`

## نصب یک‌خطی روی سرور پنل NV (Ubuntu/Debian، با root)
ریپو خصوصی است؛ پس یک توکن GitHub لازم است (Fine-grained token، فقط همین ریپو، دسترسی Contents: Read-only):
```
export GH_TOKEN=github_pat_xxx; bash <(curl -fsSL -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/silent4time/viravpn/main/install.sh)
```
اسکریپت می‌پرسد: ساب‌دامنه (مثلاً `app.silentping.site` که A رکوردش به IP سرور اشاره کند)، ایمیل، پورت داخلی (پیش‌فرض 8100)، آدرس gateway (پیش‌فرض `http://127.0.0.1:8090`) و توکن gateway (اختیاری).
- کد در `/opt/viravpn`، داده‌ها در `/var/lib/viravpn`، تنظیمات در `/etc/viravpn` (توکن GitHub برای «به‌روزرسانی» با دسترسی 600 در `/etc/viravpn/token` ذخیره می‌شود؛ داخل `.git/config` نه).
- سرویس systemd به نام `viravpn` فقط روی `127.0.0.1`.
- وب‌سرور را مثل نصاب gateway تشخیص می‌دهد (nginx ← apache ← caddy) و فقط یک فایل جدا اضافه می‌کند: `sites-available/viravpn-<domain>.conf` یا `/etc/caddy/conf.d/viravpn-<domain>`، و SSL را با certbot می‌گیرد. به فایل‌های `nvgw-*` دست نمی‌زند.
- بعد از نصب: دستور `viravpn` منو را باز می‌کند: نصب، به‌روزرسانی، ری‌استارت، وضعیت، لاگ، پشتیبان/بازیابی، تغییر دامنه، تغییر پورت، تنظیم gateway، حذف. (یا مستقیم: `viravpn update`، `viravpn backup`، …)
- اولین ورود به `https://<domain>/admin/login` حساب مدیر را می‌سازد. همه چیز (gateway، کارت، قیمت‌ها، ربات، سرورها، نگاشت محصول به گروه) در پنل قابل تغییر است.

## ساخت اپ (آفلاین، روی کامپیوتر خودتان)
1. از پنل ← «اپلیکیشن» فایل `apk-builder.html` و از صفحه ریلیز `ViraVPN-template.apk` را دانلود کنید.
2. `apk-builder.html` را با Chrome/Edge/Firefox باز کنید (اینترنت لازم نیست).
3. APK قالب را انتخاب کنید، «ساخت کلید جدید» بزنید (فایل `viravpn-key.json` دانلود می‌شود — **نگهش دارید**؛ برای آپدیت‌ها همان را بارگذاری کنید وگرنه اندروید آپدیت را قبول نمی‌کند).
4. آدرس بک‌اند، نام اپ و (اختیاری) آیکون PNG را بدهید و «ساخت» بزنید.
5. `ViraVPN.apk` را در پنل ← «اپلیکیشن» بارگذاری کنید تا مشتری‌ها از `https://<domain>/download/latest.apk` بگیرند.

سازنده چه می‌کند: فایل `assets/config.json` داخل APK (آدرس و نام) را عوض می‌کند، نام اپ را در AndroidManifest باینری و آیکون `app_icon.png` را جایگزین می‌کند، zip را با هم‌ترازی درست (zipalign) دوباره می‌سازد و با کلید RSA-2048 شما امضای v1 (JAR) و v2 می‌زند — همه با WebCrypto در مرورگر. اپ موقع اجرا آدرس را از `config.json` می‌خواند. شناسه بسته (`ir.viravpn.app`) ثابت است.

## به‌روزرسانی خودکار
- **بک‌اند:** پنل هر ۶ ساعت آخرین ریلیز `silent4time/viravpn` را از GitHub API (`releases/latest`) با توکن ذخیره‌شده (تنظیمات یا `/etc/viravpn/token`) بررسی می‌کند. اگر تگ `vX.Y.Z` از `VERSION` بزرگ‌تر باشد، بالای پنل اعلان و در «درباره» تغییرات و دکمه «به‌روزرسانی» نشان داده می‌شود که دقیقاً `viravpn update` را (جدا در یک unit سیستمی) اجرا می‌کند و سورس را روی همان تگ می‌برد.
- **قالب APK:** دکمه «دریافت آخرین قالب از GitHub» در صفحه اپلیکیشن، `ViraVPN-template.apk` آخرین ریلیز را دانلود و با `SHA256SUMS` بررسی می‌کند (برای ریپوی خصوصی لازم نیست ادمین در GitHub لاگین باشد).
- **اپ اندروید:** توکن GitHub ندارد. ادمین APK ساخته‌شده را در پنل منتشر می‌کند؛ پنل versionCode را از خود APK می‌خواند و SHA256 را حساب می‌کند. اپ هنگام اجرا `/app/version` را می‌پرسد (کش ۶ ساعت)، اگر نسخه بزرگ‌تر بود اعلان می‌دهد و در «درباره و به‌روزرسانی» دکمه «به‌روزرسانی» دارد: دانلود، بررسی SHA256، و باز کردن نصاب اندروید (نیاز به اجازه «نصب برنامه‌های ناشناس» برای خود اپ). نسخه جدید باید با **همان کلید** امضا شده باشد.
- قرارداد نسخه: `VERSION` + `CHANGELOG-fa.md` + تگ `vX.Y.Z` روی ریلیز عادی (نه draft، نه prerelease) با فایل‌های `ViraVPN-template.apk`، `apk-builder.html`، `SHA256SUMS`.

## ساخت قالب از سورس (فقط توسعه‌دهنده)
JDK 17، Android SDK (platforms;android-37.0، build-tools;36.0.0، ndk;30.0.14904198، cmake;3.31.6)، swig، و ساب‌ماژول‌ها (`git submodule update --init --recursive` در `android/`):
`./gradlew :main:assembleSkeletonOvpn2Debug`

## مجوز
ics-openvpn تحت GPLv2 است؛ اپ نهایی هم باید متن‌باز (GPL) منتشر شود یا از نویسنده مجوز تجاری گرفته شود.
