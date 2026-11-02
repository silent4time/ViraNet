# ویرا وی‌پی‌ان (ViraVPN)

## ساختار
- `backend/` بک‌اند FastAPI + پنل مدیریت وب (فارسی، RTL، وزیرمتن) در `/admin`
- `android/` اپ اندروید = فورک ics-openvpn (فلِیوِر skeleton، موتور OpenVPN 2) + رابط فارسی در `main/src/skeleton/java/ir/viravpn/`
- `dist/ViraVPN-debug.apk` نمونه APK ساخته‌شده (آدرس بک‌اند آزمایشی: https://vpn.example.com)

## نصب بک‌اند روی سرور (Ubuntu/Debian)
```
python3 -m venv venv && venv/bin/pip install -r backend/requirements.txt
cd backend && ../venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8100
```
پشت nginx/Caddy با HTTPS. اولین ورود به `/admin/login` حساب مدیر را می‌سازد.
داده‌ها: `backend/data/` (یا `VIRA_DATA_DIR`).

## دکمه «ساخت اپ» روی سرور نیاز دارد به
JDK 17، Android SDK (platforms;android-37.0، build-tools;36.0.0، ndk;30.0.14904198، cmake;3.31.6)، swig (`pip install swig`)،
و متغیرهای `JAVA_HOME`، `ANDROID_HOME` و PATH شامل swig در سرویس. حدود ۸ گیگ فضا و ۴ گیگ رم. مسیر پروژه اندروید: `VIRA_ANDROID_DIR`.
دستی: `./gradlew :main:assembleSkeletonOvpn2Debug -PviraBackendUrl=https://... -PviraAppName=... -PviraPackage=...`

## مجوز
ics-openvpn تحت GPLv2 است؛ اپ نهایی هم باید متن‌باز (GPL) منتشر شود یا از نویسنده مجوز تجاری گرفته شود.
