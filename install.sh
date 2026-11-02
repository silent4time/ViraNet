#!/usr/bin/env bash
# ViraVPN backend installer + management menu (Persian).
# نصب:  export GH_TOKEN=<توکن>; bash <(curl -fsSL -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/silent4time/viravpn/main/install.sh)
# بعد از نصب: دستور  viravpn  منوی مدیریت را باز می‌کند.
set -euo pipefail
REPO="${VIRA_REPO:-silent4time/viravpn}"; BRANCH="${VIRA_BRANCH:-main}"
APP=/opt/viravpn; SRC=$APP/src; VENV=$APP/venv; DATA=/var/lib/viravpn; ETC=/etc/viravpn; CONF=$ETC/viravpn.conf
SVC=viravpn; CLI=/usr/local/bin/viravpn
G='\033[32m'; R='\033[31m'; Y='\033[33m'; N='\033[0m'
ok(){ echo -e "${G}✔ $*${N}"; }
warn(){ echo -e "${Y}⚠ $*${N}"; }
die(){ echo -e "${R}✘ $*${N}"; exit 1; }
[ "$(id -u)" = 0 ] || die "با کاربر root اجرا کنید (sudo -i)"

load(){ DOMAIN=""; PORT=8100; EMAIL=""; GATEWAY_URL="http://127.0.0.1:8090"; GH_TOKEN="${GH_TOKEN:-}"; WEB="";
  [ -f "$CONF" ] && . "$CONF"; [ -f "$ETC/token" ] && [ -z "${GH_TOKEN}" ] && GH_TOKEN=$(cat "$ETC/token"); true; }
save(){ mkdir -p "$ETC"; cat >"$CONF" <<C
DOMAIN="$DOMAIN"
PORT="$PORT"
EMAIL="$EMAIL"
GATEWAY_URL="$GATEWAY_URL"
WEB="$WEB"
C
  if [ -n "$GH_TOKEN" ]; then umask 077; echo "$GH_TOKEN" >"$ETC/token"; fi; chmod 600 "$ETC"/* ; }
ask(){ local v; read -r -p "$1 [$2]: " v </dev/tty || true; echo "${v:-$2}"; }

# ------------------------------------------------------------ code
latest_tag(){ local a=(); [ -n "$GH_TOKEN" ] && a=(-H "Authorization: Bearer $GH_TOKEN")
  curl -fsSL "${a[@]}" -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
    | python3 -c 'import sys,json; print(json.load(sys.stdin)["tag_name"])' 2>/dev/null || true; }
fetch(){
  local ref="${1:-$BRANCH}"
  local url="https://github.com/$REPO.git"
  [ -n "$GH_TOKEN" ] && url="https://x-access-token:${GH_TOKEN}@github.com/$REPO.git"
  if [ -d "$SRC/.git" ]; then
    git -C "$SRC" remote set-url origin "$url"; git -C "$SRC" fetch -q --depth 1 origin "$ref" || die "دریافت $ref ناموفق بود"; git -C "$SRC" reset -q --hard FETCH_HEAD
  else
    rm -rf "$SRC"; git clone -q --depth 1 --filter=blob:none --sparse -b "$ref" "$url" "$SRC" || die "دریافت سورس ناموفق بود (GH_TOKEN درست است؟)"
    git -C "$SRC" sparse-checkout set backend tools install.sh README-fa.md VERSION CHANGELOG-fa.md
  fi
  git -C "$SRC" remote set-url origin "https://github.com/$REPO.git"   # token not stored in .git/config
  install -m 755 "$SRC/install.sh" "$CLI"; ok "سورس دریافت شد: $ref — نسخه $(cat "$SRC/VERSION" 2>/dev/null)"
}
pydeps(){ [ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"; "$VENV/bin/pip" -q install --upgrade pip; "$VENV/bin/pip" -q install -r "$SRC/backend/requirements.txt"; ok "پکیج‌های پایتون نصب شد"; }
setkv(){ VIRA_DATA_DIR=$DATA "$VENV/bin/python" - "$@" <<'P'
import sys; sys.path.insert(0, "/opt/viravpn/src/backend")
from app import db; db.init()
for kv in sys.argv[1:]:
    k, v = kv.split("=", 1); db.put(k, v)
P
}
service(){ cat >/etc/systemd/system/$SVC.service <<S
[Unit]
Description=ViraVPN backend
After=network-online.target
[Service]
WorkingDirectory=$SRC/backend
Environment=VIRA_DATA_DIR=$DATA
ExecStart=$VENV/bin/uvicorn app.main:app --host 127.0.0.1 --port $PORT --proxy-headers --forwarded-allow-ips=127.0.0.1
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
S
  systemctl daemon-reload; systemctl enable -q $SVC; systemctl restart $SVC; ok "سرویس $SVC روی 127.0.0.1:$PORT اجرا شد"; }

# ------------------------------------------------------------ web server (same detection order as nvpanel-gateway installer)
detect_web(){
  if systemctl is-active -q nginx 2>/dev/null || [ -d /etc/nginx/sites-available ]; then WEB=nginx
  elif systemctl is-active -q apache2 2>/dev/null || [ -d /etc/apache2/sites-available ]; then WEB=apache
  elif systemctl is-active -q caddy 2>/dev/null || [ -f /etc/caddy/Caddyfile ]; then WEB=caddy
  else WEB=nginx; apt-get install -y -qq nginx >/dev/null; fi; ok "وب‌سرور: $WEB"; }
certbot_need(){ command -v certbot >/dev/null || apt-get install -y -qq certbot "python3-certbot-$1" >/dev/null;
  dpkg -s "python3-certbot-$1" >/dev/null 2>&1 || apt-get install -y -qq "python3-certbot-$1" >/dev/null; }
cb_mail(){ [ -n "$EMAIL" ] && echo "-m $EMAIL" || echo "--register-unsafely-without-email"; }
vhost_rm(){ local d="$1"; [ -n "$d" ] || return 0
  rm -f /etc/nginx/sites-enabled/viravpn-$d.conf /etc/nginx/sites-available/viravpn-$d.conf /etc/caddy/conf.d/viravpn-$d
  [ -f /etc/apache2/sites-available/viravpn-$d.conf ] && { a2dissite -q viravpn-$d.conf viravpn-$d-le-ssl.conf 2>/dev/null || true; rm -f /etc/apache2/sites-available/viravpn-$d*.conf; }
  true; }
vhost(){
  [ -n "$WEB" ] || detect_web
  case $WEB in
  nginx) certbot_need nginx
    cat >/etc/nginx/sites-available/viravpn-$DOMAIN.conf <<V
server {
    listen 80;
    server_name $DOMAIN;
    client_max_body_size 100m;
    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
V
    ln -sf /etc/nginx/sites-available/viravpn-$DOMAIN.conf /etc/nginx/sites-enabled/
    nginx -t -q || die "پیکربندی nginx خطا دارد"; systemctl reload nginx
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos $(cb_mail) --redirect || warn "گرفتن گواهی SSL ناموفق بود؛ DNS دامنه را بررسی و از منو «تغییر دامنه» را دوباره بزنید";;
  apache) certbot_need apache; a2enmod -q proxy proxy_http headers >/dev/null
    cat >/etc/apache2/sites-available/viravpn-$DOMAIN.conf <<V
<VirtualHost *:80>
    ServerName $DOMAIN
    ProxyPreserveHost On
    RequestHeader set X-Forwarded-Proto expr=%{REQUEST_SCHEME}
    ProxyPass / http://127.0.0.1:$PORT/
    ProxyPassReverse / http://127.0.0.1:$PORT/
</VirtualHost>
V
    a2ensite -q viravpn-$DOMAIN.conf; apache2ctl -t || die "پیکربندی apache خطا دارد"; systemctl reload apache2
    certbot --apache -d "$DOMAIN" --non-interactive --agree-tos $(cb_mail) --redirect || warn "گرفتن گواهی SSL ناموفق بود";;
  caddy) mkdir -p /etc/caddy/conf.d
    grep -q 'import conf.d/\*' /etc/caddy/Caddyfile 2>/dev/null || echo 'import conf.d/*' >>/etc/caddy/Caddyfile
    printf '%s {\n    reverse_proxy 127.0.0.1:%s\n}\n' "$DOMAIN" "$PORT" >/etc/caddy/conf.d/viravpn-$DOMAIN
    caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1 || die "پیکربندی caddy خطا دارد"; systemctl reload caddy;;
  esac; ok "https://$DOMAIN آماده است"; }

# ------------------------------------------------------------ actions
do_install(){
  load; echo "=== نصب بک‌اند ویرا وی‌پی‌ان ==="
  apt-get update -qq; apt-get install -y -qq git python3 python3-venv python3-pip curl sqlite3 >/dev/null
  DOMAIN=$(ask "ساب‌دامنه پنل (مثلاً app.silentping.site، باید به IP همین سرور اشاره کند)" "$DOMAIN"); [ -n "$DOMAIN" ] || die "دامنه لازم است"
  EMAIL=$(ask "ایمیل برای Let's Encrypt (اختیاری)" "$EMAIL")
  PORT=$(ask "پورت داخلی بک‌اند" "$PORT")
  GATEWAY_URL=$(ask "آدرس gateway پنل NV (روی همین سرور)" "$GATEWAY_URL")
  local GW_TOKEN; GW_TOKEN=$(ask "توکن gateway (خالی = بعداً در پنل)" "")
  mkdir -p "$APP" "$DATA"; save; fetch "$(latest_tag)"; pydeps
  setkv "backend_public_url=https://$DOMAIN" "gateway_url=$GATEWAY_URL" ${GW_TOKEN:+"gateway_token=$GW_TOKEN"}
  service; detect_web; vhost; save
  echo; ok "نصب تمام شد. پنل مدیریت: https://$DOMAIN/admin  (اولین ورود، حساب مدیر را می‌سازد)"
  echo "منوی مدیریت: دستور viravpn"; }
do_update(){ load; local t; t=$(latest_tag); [ -n "$t" ] || warn "آخرین ریلیز پیدا نشد؛ از شاخه $BRANCH به‌روزرسانی می‌شود"
  local cur; cur=$(cat "$SRC/VERSION" 2>/dev/null || echo 0)
  [ -n "$t" ] && [ "${t#v}" = "$cur" ] && [ "${1:-}" != force ] && { ok "نسخه $cur آخرین نسخه است"; return 0; }
  fetch "${t:-$BRANCH}"; pydeps; systemctl restart $SVC; ok "به‌روزرسانی انجام شد ($cur ← ${t#v})"; }
do_backup(){ local f=/root/viravpn-backup-$(date +%Y%m%d-%H%M%S).tar.gz
  sqlite3 "$DATA/viravpn.db" ".backup '$DATA/backup.db'" 2>/dev/null || true
  tar czf "$f" -C / "${DATA#/}" "${ETC#/}"; rm -f "$DATA/backup.db"; ok "پشتیبان: $f"; }
do_restore(){ local f; f=$(ask "مسیر فایل پشتیبان" "$(ls -t /root/viravpn-backup-*.tar.gz 2>/dev/null | head -1)"); [ -f "$f" ] || die "فایل پیدا نشد"
  systemctl stop $SVC; tar xzf "$f" -C /; [ -f "$DATA/backup.db" ] && mv "$DATA/backup.db" "$DATA/viravpn.db"; systemctl start $SVC; ok "بازیابی شد"; }
do_domain(){ load; local old=$DOMAIN; DOMAIN=$(ask "دامنه جدید" "$DOMAIN"); EMAIL=$(ask "ایمیل" "$EMAIL")
  [ "$old" != "$DOMAIN" ] && vhost_rm "$old"; vhost; setkv "backend_public_url=https://$DOMAIN"; save; systemctl restart $SVC
  warn "اگر آدرس عوض شد، اپ را با سازنده آفلاین و آدرس جدید دوباره بسازید"; }
do_port(){ load; PORT=$(ask "پورت داخلی جدید" "$PORT"); save; service; vhost; }
do_gateway(){ load; GATEWAY_URL=$(ask "آدرس gateway" "$GATEWAY_URL"); local t; t=$(ask "توکن gateway (خالی = بدون تغییر)" "")
  setkv "gateway_url=$GATEWAY_URL" ${t:+"gateway_token=$t"}; save; systemctl restart $SVC; ok "ذخیره شد"; }
do_uninstall(){ load; [ "$(ask "حذف کامل؟ (yes/no)" no)" = yes ] || return 0
  [ "$(ask "قبلش پشتیبان گرفته شود؟ (yes/no)" yes)" = yes ] && do_backup
  systemctl disable --now $SVC 2>/dev/null || true; rm -f /etc/systemd/system/$SVC.service; systemctl daemon-reload
  vhost_rm "$DOMAIN"; case $WEB in nginx) systemctl reload nginx;; apache) systemctl reload apache2;; caddy) systemctl reload caddy;; esac 2>/dev/null || true
  rm -rf "$APP"; [ "$(ask "داده‌ها (دیتابیس، تنظیمات) هم پاک شود؟ (yes/no)" no)" = yes ] && rm -rf "$DATA" "$ETC"
  rm -f "$CLI"; ok "حذف شد (پنل NV و gateway دست‌نخورده‌اند)"; }
menu(){ while true; do load; echo
  echo "========= ویرا وی‌پی‌ان ========="; echo " دامنه: ${DOMAIN:-—}   پورت: $PORT   وضعیت: $(systemctl is-active $SVC 2>/dev/null)"
  echo " 1) نصب / نصب مجدد      2) به‌روزرسانی"
  echo " 3) ری‌استارت            4) وضعیت"
  echo " 5) لاگ‌ها (زنده)         6) پشتیبان‌گیری"
  echo " 7) بازیابی پشتیبان       8) تغییر دامنه"
  echo " 9) تغییر پورت           10) تنظیم gateway"
  echo "11) حذف                   0) خروج"
  case $(ask "انتخاب" 0) in
   1) do_install;; 2) do_update;; 3) systemctl restart $SVC; ok "ری‌استارت شد";; 4) systemctl status $SVC --no-pager -l | head -20;;
   5) journalctl -u $SVC -f -n 100;; 6) do_backup;; 7) do_restore;; 8) do_domain;; 9) do_port;; 10) do_gateway;; 11) do_uninstall;; *) exit 0;;
  esac; done; }

case "${1:-}" in
  install) do_install;; update) do_update "${2:-}";; restart) systemctl restart $SVC;; status) systemctl status $SVC --no-pager;;
  logs) journalctl -u $SVC -f -n 100;; backup) do_backup;; restore) do_restore;; domain) do_domain;; port) do_port;; uninstall) do_uninstall;;
  "") if [ -f /etc/systemd/system/$SVC.service ]; then menu; else do_install; fi;;
  *) echo "usage: viravpn [install|update [force]|restart|status|logs|backup|restore|domain|port|uninstall]";;
esac
