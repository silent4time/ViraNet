#!/usr/bin/env bash
# viranet backend installer + management menu (Persian).
# نصب:  export GH_TOKEN=<توکن>; bash <(curl -fsSL -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/silent4time/ViraNet/main/install.sh)
# بعد از نصب: دستور viranet (و سازگاری: viravpn) منوی مدیریت را باز می‌کند.
# مخزن خصوصی کاننیکال: silent4time/ViraNet
set -euo pipefail
REPO="${VIRANET_REPO:-${VIRA_REPO:-silent4time/ViraNet}}"; BRANCH="${VIRANET_BRANCH:-${VIRA_BRANCH:-main}}"
APP=/opt/viranet; DATA=/var/lib/viranet; ETC=/etc/viranet; CONF=$ETC/viranet.conf
SVC=viranet; CLI=/usr/local/bin/viranet; PREFIX=viranet
SRC=$APP/src; VENV=$APP/venv
RUNUSER=viranet; ENVF=$ETC/viranet.env
# Non-interactive: VIRANET_YES=1 takes every default (DOMAIN, PORT, ... from the environment).
# Local source (no GitHub token on the server): VIRANET_LOCAL_SRC=/path/to/checkout bash install.sh install
LOCAL_SRC="${VIRANET_LOCAL_SRC:-}"
G='\033[32m'; R='\033[31m'; Y='\033[33m'; N='\033[0m'
ok(){ echo -e "${G}✔ $*${N}"; }
warn(){ echo -e "${Y}⚠ $*${N}"; }
die(){ echo -e "${R}✘ $*${N}"; exit 1; }
[ "$(id -u)" = 0 ] || die "با کاربر root اجرا کنید (sudo -i)"

# Existing installs keep /opt/viravpn, /var/lib/viravpn and the viravpn unit. Nothing is moved or deleted.
brand_paths(){
  APP=/opt/viranet; DATA=/var/lib/viranet; ETC=/etc/viranet; CONF=$ETC/viranet.conf
  SVC=viranet; CLI=/usr/local/bin/viranet; PREFIX=viranet
  if [ -d /opt/viravpn ] && [ ! -d /opt/viranet ]; then
    APP=/opt/viravpn; DATA=/var/lib/viravpn; ETC=/etc/viravpn; CONF=$ETC/viravpn.conf
    SVC=viravpn; PREFIX=viravpn
  fi
  SRC=$APP/src; VENV=$APP/venv; ENVF=$ETC/viranet.env
}
brand_paths

load(){ brand_paths; DOMAIN="${DOMAIN:-}"; PORT="${PORT:-8091}"; EMAIL="${EMAIL:-}"; GATEWAY_URL="${GATEWAY_URL:-http://127.0.0.1:8090}"; GH_TOKEN="${GH_TOKEN:-}"; WEB="${WEB:-}";
  [ -f "$CONF" ] && . "$CONF"; token_file_ok
  if [ -z "${GH_TOKEN}" ]; then
    local tf
    for tf in /etc/viranet/token /etc/viravpn/token; do
      if [ -f "$tf" ] && [ ! -L "$tf" ]; then GH_TOKEN=$(cat "$tf"); token_shape_ok; break; fi
    done
  fi
  true; }
save(){ mkdir -p "$ETC"; cat >"$CONF" <<C
DOMAIN="$DOMAIN"
PORT="$PORT"
EMAIL="$EMAIL"
GATEWAY_URL="$GATEWAY_URL"
WEB="$WEB"
C
  if [ -n "${GH_TOKEN:-}" ]; then token_shape_ok; umask 077; printf '%s\n' "$GH_TOKEN" >"$ETC/token"; fi
  chmod 600 "$ETC"/* 2>/dev/null || true; }
ask(){ local v=""; [ "${VIRANET_YES:-}" = 1 ] || read -r -p "$1 [$2]: " v </dev/tty || true; echo "${v:-$2}"; }
ask_secret(){ local v=""; [ "${VIRANET_YES:-}" = 1 ] || read -r -s -p "$1: " v </dev/tty || true; echo >&2; echo "$v"; }
# Gateway URL/token live only in $ENVF (mode 600, owner $RUNUSER). The token is never printed.
# Token input: argument, or NV_GATEWAY_TOKEN_FILE (read from a file so it never appears in argv/history).
write_env(){ local tok="${1:-}"
  [ -z "$tok" ] && [ -n "${NV_GATEWAY_TOKEN_FILE:-}" ] && tok=$(tr -d '\r\n' <"$NV_GATEWAY_TOKEN_FILE")
  [ -z "$tok" ] && [ -f "$ENVF" ] && tok=$(sed -n 's/^NV_GATEWAY_TOKEN=//p' "$ENVF")
  [ -z "$tok" ] || [[ "$tok" =~ ^[A-Za-z0-9._~+/=-]{8,512}$ ]] || die "قالب توکن gateway نامعتبر است"
  mkdir -p "$ETC"; local tmp; tmp=$(mktemp "$ETC/.env.XXXXXX"); chmod 600 "$tmp"
  { echo "NV_GATEWAY_URL=$GATEWAY_URL"; echo "NV_GATEWAY_TOKEN=$tok"
    { [ -f "$ENVF" ] && grep -E '^VIRANET_ORDERS_ENABLED=' "$ENVF"; } || echo "VIRANET_ORDERS_ENABLED=0"; } >"$tmp"
  chown "$RUNUSER:$RUNUSER" "$tmp" 2>/dev/null || true; mv -f "$tmp" "$ENVF"; ok "تنظیمات gateway در $ENVF ذخیره شد"; }
mkuser(){ id -u "$RUNUSER" >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$RUNUSER"
  mkdir -p "$DATA"; chown -R "$RUNUSER:$RUNUSER" "$DATA"; chmod 750 "$DATA"; }

# ------------------------------------------------------------ code
# توکن فقط Fine-grained برای همین ریپو و Contents: Read-only توصیه می‌شود.
# این اسکریپت سطح دسترسی واقعی توکن را از GitHub اثبات نمی‌کند.
token_file_ok(){
  local f
  for f in /etc/viranet/token /etc/viravpn/token; do
    if [ ! -e "$f" ] && [ ! -L "$f" ]; then continue; fi
    if [ -L "$f" ]; then die "فایل توکن نباید لینک نمادین باشد ($f)"; fi
    local mode; mode=$(stat -c '%a' "$f" 2>/dev/null || echo bad)
    case "$mode" in
      600|400) ;;
      *) die "دسترسی $f باید 600 یا 400 باشد (اکنون: $mode). chmod 600 '$f'" ;;
    esac
  done
}
token_shape_ok(){
  [ -z "${GH_TOKEN:-}" ] && return 0
  [[ "$GH_TOKEN" =~ ^[A-Za-z0-9_]{10,300}$ ]] || die "قالب توکن GitHub نامعتبر است"
}
repo_ok(){
  [[ "$REPO" =~ ^[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}$ ]] || die "نام ریپو نامعتبر است"
  local o="${REPO%%/*}" n="${REPO##*/}"
  if [ "$o" = "." ] || [ "$o" = ".." ] || [ "$n" = "." ] || [ "$n" = ".." ]; then die "نام ریپو نامعتبر است"; fi
  case "$o$n" in *..*) die "نام ریپو نامعتبر است";; esac
}
# توکن داخل آدرس git یا آرگومان‌های فرآیند قرار نمی‌گیرد.
git_with_token(){
  if [ -z "${GH_TOKEN:-}" ]; then "$@"; return; fi
  token_shape_ok
  local ask rc
  ask=$(mktemp)
  chmod 700 "$ask"
  GH_TOKEN="$GH_TOKEN" ASK_PATH="$ask" python3 - <<'PY' || { rm -f "$ask"; die "آماده‌سازی دریافت سورس ناموفق بود"; }
import os, shlex, stat
tok = os.environ.get("GH_TOKEN", "")
path = os.environ["ASK_PATH"]
if not tok or any(c in tok for c in "\r\n\x00"):
    raise SystemExit(1)
script = (
    "#!/bin/sh\n"
    "case \"$1\" in\n"
    "  *sername*) printf '%s\\n' 'x-access-token' ;;\n"
    "  *) printf '%s\\n' " + shlex.quote(tok) + " ;;\n"
    "esac\n"
)
with open(path, "w", encoding="utf-8") as fh:
    fh.write(script)
os.chmod(path, stat.S_IRWXU)
PY
  env -u GH_TOKEN GIT_ASKPASS="$ask" GIT_TERMINAL_PROMPT=0 "$@" && rc=0 || rc=$?
  rm -f "$ask"
  return "$rc"
}
latest_tag(){
  repo_ok; token_shape_ok
  local cfg out
  cfg=$(mktemp)
  chmod 600 "$cfg"
  python3 - "$cfg" "$REPO" "${GH_TOKEN:-}" <<'PY' || { rm -f "$cfg"; die "آماده‌سازی درخواست نسخه ناموفق بود"; }
import sys
cfg, repo, tok = sys.argv[1], sys.argv[2], sys.argv[3]
allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")
if tok and (len(tok) < 10 or len(tok) > 300 or any(c not in allowed for c in tok)):
    raise SystemExit(1)
owner, _, name = repo.partition("/")
if not name or "/" in name or ".." in owner or ".." in name or owner in (".", "..") or name in (".", ".."):
    raise SystemExit(1)
lines = [
    "silent", "show-error", "fail",
    "header = \"Accept: application/vnd.github+json\"",
    "header = \"User-Agent: viranet-updater\"",
    "header = \"X-GitHub-Api-Version: 2022-11-28\"",
]
if tok:
    lines.append('header = "Authorization: Bearer %s"' % tok)
lines.append('url = "https://api.github.com/repos/%s/releases/latest"' % repo)
open(cfg, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
  out=$(curl --proto '=https' --proto-redir '=https' --max-redirs 0 --config "$cfg" 2>/dev/null \
    | python3 -c 'import sys,json
try:
    print((json.load(sys.stdin) or {}).get("tag_name") or "")
except Exception:
    print("")' || true)
  rm -f "$cfg"
  printf '%s' "$out"
}
fetch(){
  local ref="${1:-$BRANCH}"
  if [ -n "$LOCAL_SRC" ]; then
    [ -f "$LOCAL_SRC/backend/app/main.py" ] || die "سورس محلی معتبر نیست: $LOCAL_SRC"
    mkdir -p "$SRC"
    # VPN profiles are baked into the APK; the backend never stores or serves them.
    tar -C "$LOCAL_SRC" --exclude=backend/seed --exclude=backend/data --exclude='__pycache__' \
      -cf - backend tools install.sh README-fa.md VERSION CHANGELOG-fa.md | tar -C "$SRC" -xf -
    rm -rf "$SRC/backend/seed"
    install -m 755 "$SRC/install.sh" /usr/local/bin/viranet
    ln -sfn /usr/local/bin/viranet /usr/local/bin/viravpn
    ok "سورس محلی کپی شد — نسخه $(cat "$SRC/VERSION" 2>/dev/null || echo '?')"; return 0
  fi
  repo_ok
  local url="https://github.com/$REPO.git"
  if [ -d "$SRC/.git" ]; then
    git -C "$SRC" remote set-url origin "$url"
    git_with_token git -c credential.helper= -C "$SRC" fetch -q --depth 1 origin "$ref" || die "دریافت $ref ناموفق بود"
    git -C "$SRC" reset -q --hard FETCH_HEAD
  else
    local stage
    stage=$(mktemp -d)
    git_with_token git -c credential.helper= clone -q --depth 1 --filter=blob:none --sparse -b "$ref" "$url" "$stage" || { rm -rf "$stage"; die "دریافت سورس ناموفق بود (توکن را بررسی کنید)"; }
    git -C "$stage" sparse-checkout set --no-cone '/backend/' '!/backend/seed/' '/tools/' '/install.sh' '/README-fa.md' '/VERSION' '/CHANGELOG-fa.md'
    rm -rf "$SRC"
    mv "$stage" "$SRC"
  fi
  git -C "$SRC" remote set-url origin "$url"   # token not stored in .git/config
  install -m 755 "$SRC/install.sh" /usr/local/bin/viranet
  ln -sfn /usr/local/bin/viranet /usr/local/bin/viravpn
  ok "سورس دریافت شد: $ref — نسخه $(cat "$SRC/VERSION" 2>/dev/null || echo '?')"
}
pydeps(){ [ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"; "$VENV/bin/pip" -q install --upgrade pip; "$VENV/bin/pip" -q install -r "$SRC/backend/requirements.txt"; ok "پکیج‌های پایتون نصب شد"; }
setkv(){ VIRANET_DATA_DIR=$DATA VIRA_DATA_DIR=$DATA "$VENV/bin/python" - "$@" <<P
import sys; sys.path.insert(0, "$SRC/backend")
from app import db; db.init()
for kv in sys.argv[1:]:
    k, v = kv.split("=", 1); db.put(k, v)
P
}
service(){ cat >/etc/systemd/system/$SVC.service <<S
[Unit]
Description=viranet backend
After=network-online.target
[Service]
User=$RUNUSER
Group=$RUNUSER
WorkingDirectory=$SRC/backend
Environment=VIRANET_DATA_DIR=$DATA
Environment=VIRA_DATA_DIR=$DATA
EnvironmentFile=-$ENVF
ExecStart=$VENV/bin/uvicorn app.main:app --host 127.0.0.1 --port $PORT --workers 1 --proxy-headers --forwarded-allow-ips=127.0.0.1 --no-server-header
Restart=always
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=$DATA
MemoryMax=300M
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
certbot_need(){ command -v certbot >/dev/null || NEEDRESTART_MODE=l apt-get install -y -qq certbot "python3-certbot-$1" >/dev/null;
  dpkg -s "python3-certbot-$1" >/dev/null 2>&1 || apt-get install -y -qq "python3-certbot-$1" >/dev/null; }
cb_mail(){ [ -n "$EMAIL" ] && echo "-m $EMAIL" || echo "--register-unsafely-without-email"; }
vhost_rm(){ local d="$1"; [ -n "$d" ] || return 0
  if [ -f /etc/apache2/sites-available/$d.conf ] && grep -q '# managed-by: viranet' /etc/apache2/sites-available/$d.conf; then
    a2dissite -q $d.conf $d-le-ssl.conf 2>/dev/null || true; rm -f /etc/apache2/sites-available/$d.conf /etc/apache2/sites-available/$d-le-ssl.conf; fi
  rm -f /etc/nginx/sites-enabled/$PREFIX-$d.conf /etc/nginx/sites-available/$PREFIX-$d.conf /etc/caddy/conf.d/$PREFIX-$d
  [ -f /etc/apache2/sites-available/$PREFIX-$d.conf ] && { a2dissite -q $PREFIX-$d.conf $PREFIX-$d-le-ssl.conf 2>/dev/null || true; rm -f /etc/apache2/sites-available/$PREFIX-$d*.conf; }
  true; }
vhost(){
  [ -n "$WEB" ] || detect_web
  case $WEB in
  nginx) certbot_need nginx
    cat >/etc/nginx/sites-available/$PREFIX-$DOMAIN.conf <<V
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
    ln -sf /etc/nginx/sites-available/$PREFIX-$DOMAIN.conf /etc/nginx/sites-enabled/
    nginx -t -q || die "پیکربندی nginx خطا دارد"; systemctl reload nginx
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos $(cb_mail) --redirect || warn "گرفتن گواهی SSL ناموفق بود؛ DNS دامنه را بررسی و از منو «تغییر دامنه» را دوباره بزنید";;
  apache) certbot_need apache; a2enmod -q proxy proxy_http headers >/dev/null
    tar czf /root/backup-apache-$(date +%Y%m%d-%H%M%S).tgz -C / etc/apache2
    cat >/etc/apache2/sites-available/$DOMAIN.conf <<V
# managed-by: viranet
<VirtualHost *:80>
    ServerName $DOMAIN
    ProxyPreserveHost On
    RequestHeader set X-Forwarded-Proto expr=%{REQUEST_SCHEME}
    ProxyTimeout 90
    ProxyPass / http://127.0.0.1:$PORT/
    ProxyPassReverse / http://127.0.0.1:$PORT/
</VirtualHost>
V
    a2ensite -q $DOMAIN.conf; apache2ctl -t || die "پیکربندی apache خطا دارد"; systemctl reload apache2
    certbot --apache -d "$DOMAIN" --non-interactive --agree-tos $(cb_mail) --redirect || warn "گرفتن گواهی SSL ناموفق بود";;
  caddy) mkdir -p /etc/caddy/conf.d
    grep -q 'import conf.d/\*' /etc/caddy/Caddyfile 2>/dev/null || echo 'import conf.d/*' >>/etc/caddy/Caddyfile
    printf '%s {\n    reverse_proxy 127.0.0.1:%s\n}\n' "$DOMAIN" "$PORT" >/etc/caddy/conf.d/$PREFIX-$DOMAIN
    caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1 || die "پیکربندی caddy خطا دارد"; systemctl reload caddy;;
  esac; ok "https://$DOMAIN آماده است"; }

# ------------------------------------------------------------ actions
do_install(){
  load; echo "=== نصب بک‌اند viranet ==="
  # Install only what is missing, and never let needrestart bounce other services (nvgw, apache2) on a shared panel server.
  local need=() p; for p in git python3 python3-venv python3-pip curl sqlite3; do dpkg -s "$p" >/dev/null 2>&1 || need+=("$p"); done
  if [ ${#need[@]} -gt 0 ]; then apt-get update -qq; NEEDRESTART_MODE=l NEEDRESTART_SUSPEND=1 DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-upgrade "${need[@]}" >/dev/null; fi
  DOMAIN=$(ask "ساب‌دامنه پنل (مثلاً app.silentping.site، باید به IP همین سرور اشاره کند)" "$DOMAIN"); [ -n "$DOMAIN" ] || die "دامنه لازم است"
  EMAIL=$(ask "ایمیل برای Let's Encrypt (اختیاری)" "$EMAIL")
  PORT=$(ask "پورت داخلی بک‌اند" "$PORT")
  GATEWAY_URL=$(ask "آدرس gateway پنل NV (روی همین سرور)" "$GATEWAY_URL")
  local GW_TOKEN; GW_TOKEN=$(ask_secret "توکن مصرف‌کنندهٔ gateway (نمایش داده نمی‌شود؛ خالی = بدون تغییر)")
  mkdir -p "$APP"; mkuser; save; write_env "$GW_TOKEN"
  if [ -n "$LOCAL_SRC" ]; then fetch; else fetch "$(latest_tag)"; fi; pydeps
  chown -R root:root "$APP"; chmod -R go-w "$APP"
  setkv "backend_public_url=https://$DOMAIN"; chown -R "$RUNUSER:$RUNUSER" "$DATA"
  service; [ "${VIRANET_SKIP_WEB:-}" = 1 ] || { detect_web; vhost; }; save
  echo; ok "نصب تمام شد. پنل مدیریت: https://$DOMAIN/admin  (حساب مدیر اول فقط از روی خود سرور/تونل SSH ساخته می‌شود)"
  echo "منوی مدیریت: دستور viranet  (دستور قبلی viravpn هم کار می‌کند)"; }
do_update(){ load; local t; t=$(latest_tag); [ -n "$t" ] || warn "آخرین ریلیز پیدا نشد؛ از شاخه $BRANCH به‌روزرسانی می‌شود"
  local cur; cur=$(cat "$SRC/VERSION" 2>/dev/null || echo 0)
  [ -n "$t" ] && [ "${t#v}" = "$cur" ] && [ "${1:-}" != force ] && { ok "نسخه $cur آخرین نسخه است"; return 0; }
  if [ -n "$LOCAL_SRC" ]; then fetch; else fetch "${t:-$BRANCH}"; fi; pydeps; chown -R root:root "$APP"; systemctl restart $SVC; ok "به‌روزرسانی انجام شد ($cur ← ${t#v})"; }
do_backup(){ local f=/root/viranet-backup-$(date +%Y%m%d-%H%M%S).tar.gz
  if [ -f "$DATA/viranet.db" ]; then sqlite3 "$DATA/viranet.db" ".backup '$DATA/backup.db'" 2>/dev/null || true
  elif [ -f "$DATA/viravpn.db" ]; then sqlite3 "$DATA/viravpn.db" ".backup '$DATA/backup.db'" 2>/dev/null || true; fi
  tar czf "$f" -C / "${DATA#/}" "${ETC#/}"; rm -f "$DATA/backup.db"; ok "پشتیبان: $f"; }
do_restore(){ local f guess; guess=$(ls -t /root/viranet-backup-*.tar.gz /root/viravpn-backup-*.tar.gz 2>/dev/null | head -1)
  f=$(ask "مسیر فایل پشتیبان" "$guess"); [ -f "$f" ] || die "فایل پیدا نشد"
  systemctl stop $SVC; tar xzf "$f" -C /
  if [ -f "$DATA/backup.db" ]; then
    if [ -f "$DATA/viranet.db" ] || [ ! -f "$DATA/viravpn.db" ]; then mv "$DATA/backup.db" "$DATA/viranet.db"
    else mv "$DATA/backup.db" "$DATA/viravpn.db"; fi
  fi
  systemctl start $SVC; ok "بازیابی شد"; }
do_domain(){ load; local old=$DOMAIN; DOMAIN=$(ask "دامنه جدید" "$DOMAIN"); EMAIL=$(ask "ایمیل" "$EMAIL")
  [ "$old" != "$DOMAIN" ] && vhost_rm "$old"; vhost; setkv "backend_public_url=https://$DOMAIN"; save; systemctl restart $SVC
  warn "اگر آدرس عوض شد، اپ را با سازنده آفلاین و آدرس جدید دوباره بسازید"; }
do_port(){ load; PORT=$(ask "پورت داخلی جدید" "$PORT"); save; service; vhost; }
do_gateway(){ load; GATEWAY_URL=$(ask "آدرس gateway" "$GATEWAY_URL"); local t; t=$(ask_secret "توکن مصرف‌کنندهٔ gateway (نمایش داده نمی‌شود؛ خالی = بدون تغییر)")
  write_env "$t"; save; systemctl restart $SVC; ok "ذخیره شد"; }
do_uninstall(){ load; [ "$(ask "حذف کامل؟ (yes/no)" no)" = yes ] || return 0
  [ "$(ask "قبلش پشتیبان گرفته شود؟ (yes/no)" yes)" = yes ] && do_backup
  systemctl disable --now $SVC 2>/dev/null || true; rm -f /etc/systemd/system/$SVC.service; systemctl daemon-reload
  vhost_rm "$DOMAIN"; case $WEB in nginx) systemctl reload nginx;; apache) systemctl reload apache2;; caddy) systemctl reload caddy;; esac 2>/dev/null || true
  rm -rf "$APP"; [ "$(ask "داده‌ها (دیتابیس، تنظیمات) هم پاک شود؟ (yes/no)" no)" = yes ] && rm -rf "$DATA" "$ETC"
  userdel "$RUNUSER" 2>/dev/null || true
  rm -f "$CLI"; ok "حذف شد (پنل NV و gateway دست‌نخورده‌اند)"; }
menu(){ while true; do load; echo
  echo "========= viranet ========="; echo " دامنه: ${DOMAIN:-—}   پورت: $PORT   وضعیت: $(systemctl is-active $SVC 2>/dev/null)"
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
  logs) journalctl -u $SVC -f -n 100;; gateway) do_gateway;; backup) do_backup;; restore) do_restore;; domain) do_domain;; port) do_port;; uninstall) do_uninstall;;
  "") if [ -f /etc/systemd/system/$SVC.service ]; then menu; else do_install; fi;;
  *) echo "usage: viranet [install|update [force]|restart|status|logs|gateway|backup|restore|domain|port|uninstall]";;
esac
