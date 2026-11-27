# ربات ویرانت

هر ریلیز اندروید دو فایل دارد و هر دو با همان `viranet-key.json` قبلی امضا می‌شوند. کلید تازه نساز. امضای تازه روی نصب‌های فعلی خطا می‌دهد.

1. `viranet-X.Y.Z.apk` — کامل. `assets/config.json` نشانی واقعی و `key_passphrase` را دارد. این فایل برای نصب است.
2. `viranet-template.apk` — خام، برای صفحهٔ وب. همان امضا. `assets/config.json` فقط اسکلت است: نشانی خالی، بدون `key_passphrase`. سازندهٔ آفلاین همین فایل را پر می‌کند. بدون `assets/config.json` صفحهٔ وب خطا می‌دهد، پس فایل را پاک نکن؛ فقط مقدارهای واقعی را داخلش نگذار.

هر دو را در ریلیز بگذار و `SHA256SUMS` قالب را عوض کن. گذرواژهٔ ovpn را در گیت ننویس.

## کلاینت ویندوز

نسخهٔ ویندوز `0.7.0` (کد ۷۰۰، هم‌تراز اندروید) در `windows/` است. موتور، OpenVPN ۲.۶ رسمی با wintun است و از رابط management رانده می‌شود. تقسیم برنامه‌ها با WinDivert ۲.۲ در فرایند کمکیِ بالاآمده انجام می‌شود؛ خود ویرانت همیشه داخل تونل می‌ماند و تغییر فهرست تا اتصال دوباره اثر ندارد.

ساخت و آزمون روی ویندوز:

```
dotnet test windows/ViraNet.sln -c Release
dotnet publish windows/src/ViraNet.App/ViraNet.App.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -o windows/artifacts/publish
pwsh windows/scripts/fetch-vpn-bins.ps1 -Dest windows/artifacts/publish/vpn
pwsh windows/scripts/stage-config.ps1 -Dest windows/artifacts/publish
```

`stage-config.ps1` بدون `-Release` فقط قالب را می‌گذارد: `backend_url` و `key_passphrase` خالی. برای بستهٔ واقعی، روی ماشین خودتان و بدون چاپ مقدار:

```
$env:VIRANET_BACKEND_URL = "https://…"
$env:VIRANET_OVPN_KEY_PASSPHRASE = "…"
pwsh windows/scripts/stage-config.ps1 -Dest windows/artifacts/publish -Release
```

گذرواژه، کلید امضا، و `config.json` پر شده را commit نکنید. پروفایل‌ها از `backend/seed` خوانده می‌شوند و در gitِ خروجی نمی‌آیند مگر همان seed که از قبل در مخزن است.

ریلیز گیت‌هاب، علاوه بر دو APK و `SHA256SUMS` و `viranet-template.apk`، می‌تواند `viranet-X.Y.Z-windows.exe` یا `viranet-X.Y.Z-windows.zip` داشته باشد. نام APK همچنان فقط `^viranet-\d+\.\d+\.\d+\.apk$` است. بک‌اند اندروید را از `/app/version` و `/download/latest.apk` می‌دهد و ویندوز را از `/app/version?platform=windows` و `/download/latest-windows.exe` یا `.zip`. فیلدهای JSON اندروید عوض نشده‌اند.

گردش‌کار `.github/workflows/windows.yml` روی `windows-latest` آزمون را اجرا می‌کند و `viranet-0.7.0-windows.zip` را به‌صورت artifact می‌گذارد. این زیپ قالب پیکربندی است، نه بستهٔ امضاشده با نشانی و گذرواژهٔ واقعی.
