# ربات ویرانت

هر ریلیز اندروید دو فایل دارد و هر دو با همان `viranet-key.json` قبلی امضا می‌شوند. کلید تازه نساز. امضای تازه روی نصب‌های فعلی خطا می‌دهد.

1. `viranet-X.Y.Z.apk` — کامل. `assets/config.json` نشانی واقعی و `key_passphrase` را دارد. این فایل برای نصب است.
2. `viranet-template.apk` — خام، برای صفحهٔ وب. همان امضا. `assets/config.json` فقط اسکلت است: نشانی خالی، بدون `key_passphrase`. سازندهٔ آفلاین همین فایل را پر می‌کند. بدون `assets/config.json` صفحهٔ وب خطا می‌دهد، پس فایل را پاک نکن؛ فقط مقدارهای واقعی را داخلش نگذار.

هر دو را در ریلیز بگذار و `SHA256SUMS` قالب را عوض کن. گذرواژهٔ ovpn را در گیت ننویس.

## کلاینت ویندوز

نسخهٔ ویندوز `0.7.1` (کد ۷۰۱، فقط ویندوز، هم‌سطح امکانات اندروید ۰.۷.۰) در `windows/` است. فایل `VERSION` مخزن نسخهٔ سرور است؛ برای نسخهٔ فقط‌ویندوز آن را عوض نکن. نسخهٔ ویندوز در `windows/src/ViraNet.Core/AppVersion.cs`، `ViraNet.App.csproj` (Version/FileVersion) و `app.manifest` است و گردش‌کار ناهمخوانی را رد می‌کند.

از این به بعد هر تغییر رابط یا رفتار اندروید (`android/main/src/skeleton/java/ir/viranet/`) در ویندوز هم اعمال شود. ظاهر ویندوز عمداً همان اندروید است: رنگ‌ها و نمادها در `UiKit.cs`، سبک دکمه‌ها در `App.xaml`، صفحه‌ها در `MainWindow.xaml.cs` با همان چیدمان `MainActivity.kt` و `AppsPage.kt`. `ViraNet.exe --preview <پوشه>` صفحه‌ها را با دادهٔ نمونه به PNG می‌دهد (بدون شبکه و بدون تنظیمات ذخیره‌شده).

موتور، OpenVPN ۲.۶ رسمی با wintun است و از رابط management رانده می‌شود. تقسیم برنامه‌ها با WinDivert ۲.۲ در فرایند کمکیِ بالاآمده انجام می‌شود؛ خود ویرانت همیشه داخل تونل می‌ماند و تغییر فهرست تا اتصال دوباره اثر ندارد. خرید و تمدید فقط `/shop` همان `backend_url` را در مرورگر باز می‌کند؛ هیچ تماس مستقیمی با nvpanel نیست.

تحویل: یک فایل نصب Inno Setup (`windows/installer/viranet.iss`، زبان فارسی از `windows/installer/lang/Farsi.isl`) به نام `viranet-X.Y.Z-windows.exe`. پوشهٔ داخل نصب‌کننده تک‌فایلی خوداستخراج نیست و UPX ندارد (کمتر حساسیت آنتی‌ویروس).

امضا: گواهی Authenticode جداگانهٔ ویندوز «CN=ViraNet, O=ViraNet» (RSA 4096، تا ۲۰۳۶). کلید تازه نساز؛ همان PFX در رازهای مخزن (`VIRANET_WIN_SIGN_PFX_B64`، `VIRANET_WIN_SIGN_PASSWORD`) و نسخهٔ پشتیبان در گوگل درایو کاربر (پوشهٔ ViraNet ← `viranet win sign`) است. این گواهی هیچ ربطی به کلید امضای اندروید ندارد. گذرواژه را جایی چاپ یا commit نکن.

ساخت روی ویندوز (همان کاری که `.github/workflows/windows.yml` می‌کند):

```
dotnet test windows/ViraNet.sln -c Release
dotnet publish windows/src/ViraNet.App/ViraNet.App.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=false -p:DebugType=none -o windows/artifacts/publish
pwsh windows/scripts/fetch-vpn-bins.ps1 -Dest windows/artifacts/publish/vpn
pwsh windows/scripts/stage-config.ps1 -Dest windows/artifacts/publish
iscc /DAppVersion=0.7.1 /DSourceDir=<publish> /DOutputDir=<out> windows/installer/viranet.iss
```

`stage-config.ps1` بدون `-Release` فقط قالب را می‌گذارد: `backend_url` و `key_passphrase` خالی. با `-Release` مقدارها از محیط خوانده می‌شوند (`VIRANET_BACKEND_URL`، `VIRANET_OVPN_KEY_PASSPHRASE`) و چاپ نمی‌شوند؛ در گردش‌کار از رازهای مخزن با همین نام‌ها می‌آیند.

گذرواژه، کلید امضا، و `config.json` پر شده را commit نکنید. پروفایل‌ها از `backend/seed` خوانده می‌شوند و در gitِ خروجی نمی‌آیند مگر همان seed که از قبل در مخزن است.

ریلیز گیت‌هاب، علاوه بر دو APK و `SHA256SUMS` و `viranet-template.apk`، می‌تواند `viranet-X.Y.Z-windows.exe` (ترجیحی) یا `viranet-X.Y.Z-windows.zip` داشته باشد. خط `SHA256SUMS-windows` آرتیفکت را به `SHA256SUMS` ریلیز اضافه کن. نام APK همچنان فقط `^viranet-\d+\.\d+\.\d+\.apk$` است. بک‌اند اندروید را از `/app/version` و `/download/latest.apk` می‌دهد و ویندوز را از `/app/version?platform=windows` و `/download/latest-windows.exe` یا `.zip`. بک‌اند فایل ویندوز را از «آخرین ریلیز» برمی‌دارد و اگر برچسب همان ریلیز قبلاً ذخیره شده باشد دوباره نمی‌گیرد؛ پس افزودن فایل تازه به ریلیز قدیمی کافی نیست. پیوست به ریلیز فقط با اجرای دستی گردش‌کار و ورودی `attach_to_release`، و فقط با تأیید صاحب پروژه.
