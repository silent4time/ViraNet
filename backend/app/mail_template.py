"""RTL HTML body for the post-payment shop email. Plain text stays in orders.maybe_mail."""
from html import escape

# Shop theme (backend/app/static/shop.css :root and hero).
BLUE = "#135f85"
BLUE2 = "#1a82ac"
INK = "#14222e"
MUTED = "#5f7280"
BG = "#f5f8fb"
CARD = "#ffffff"
SOFT = "#eaf1f6"
NAVY = "#0b2742"
LINE = "#d4e3eb"
FONT = "Vazirmatn, Tahoma, Arial, sans-serif"
MONO = "Consolas, 'Courier New', Tahoma, monospace"

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_digits(value):
    return str(value or "").translate(_FA_DIGITS)


# Plans, shop offers and order rows have no duration field. nvpanel renew
# also resets expiry; the period starts on first connection (same as a new account).
DEFAULT_DURATION_DAYS = 30


def duration_days(value=None):
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = DEFAULT_DURATION_DAYS
    if n <= 0:
        n = DEFAULT_DURATION_DAYS
    return n


def validity_note(days=None):
    return "اعتبار اکانت از اولین اتصال %s روز است." % fa_digits(duration_days(days))


def render(kind, plan="", username="", password="", days=None,
           download_url="", app_version="", support_links=None,
           support_text="", logo_url="", app_name="",
           client_links=None, server_links=None):
    """Return email-safe HTML. Every inserted value is escaped. Empty fields are omitted."""
    name = escape((app_name or "").strip() or "ویرانت")
    renew = (kind or "") == "renew"
    title = "تمدید اکانت ویرانت" if renew else "اکانت جدید ویرانت"
    intro = ("تمدید شما انجام شد. مشخصات اکانت در این نامه آمده است."
             if renew else
             "خرید شما انجام شد. مشخصات اکانت در این نامه آمده است.")
    preheader = "مشخصات اکانت در همین نامه آمده است."
    logo = _http_url(logo_url)
    download = _http_url(download_url)
    links = _clean_links(support_links)
    note = (support_text or "").strip()
    if note.lower().startswith("http://") or note.lower().startswith("https://"):
        note = ""
    note = escape(note) if note else ""

    rows = []
    if plan:
        rows.append(_field("پلن", escape(str(plan)), ltr=False, mono=False))
    if username:
        rows.append(_field("نام کاربری", escape(str(username)), ltr=True, mono=True))
    if password:
        rows.append(_field("رمز عبور", escape(str(password)), ltr=True, mono=True))
    fields = "".join(rows)
    validity = escape(validity_note(days))

    brand = _brand(name, logo)
    apps = _apps_block(download, app_version, client_links or {})
    servers = _servers_block(server_links or [])
    if username and password:
        guide = ("همین نام کاربری و رمز عبور را در برنامهٔ %s وارد کنید. "
                 "دکمه‌های سرور برای OpenVPN رسمی آن‌ها را خود در فایل می‌گذارند؛ "
                 "آن فایل شخصی است و نباید به‌اشتراک گذاشته شود.") % name
    elif username:
        guide = ("همین نام کاربری را در برنامهٔ %s وارد کنید. "
                 "دکمه‌های سرور برای OpenVPN رسمی اطلاعات ورود را خود در فایل می‌گذارند؛ "
                 "آن فایل شخصی است و نباید به‌اشتراک گذاشته شود.") % name
    else:
        guide = ("با مشخصات همین نامه وارد برنامهٔ %s شوید. "
                 "فایل‌های OpenVPN رسمی شخصی هستند و نباید به‌اشتراک گذاشته شوند.") % name
    support = _support_block(links, note)
    footer = "این نامه به‌صورت خودکار پس از تأیید پرداخت فرستاده شده است."

    return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="x-ua-compatible" content="ie=edge">
<title>{escape(title)}</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
<style type="text/css">
  @media only screen and (max-width: 620px) {{
    .shell {{ width: 100% !important; }}
    .pad {{ padding-left: 18px !important; padding-right: 18px !important; }}
  }}
</style>
</head>
<body dir="rtl" style="margin:0;padding:0;background:{BG};color:{INK};font-family:{FONT};-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;">
  <div style="display:none;font-size:1px;line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden;mso-hide:all;">{escape(preheader)}</div>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{BG};" dir="rtl">
    <tr>
      <td align="center" style="padding:24px 12px;">
        <table role="presentation" class="shell" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;background:{CARD};border-radius:20px;overflow:hidden;border:1px solid {LINE};" dir="rtl">
          <tr>
            <td style="background:{BLUE};font-size:0;line-height:0;height:6px;">&nbsp;</td>
          </tr>
          <tr>
            <td style="background:{BG};padding:18px 28px 16px;border-bottom:1px solid {LINE};" class="pad">
              {brand}
            </td>
          </tr>
          <tr>
            <td class="pad" style="padding:28px 28px 8px;font-family:{FONT};">
              <h1 style="margin:0 0 10px;font-size:22px;line-height:1.5;font-weight:800;color:{INK};">{escape(title)}</h1>
              <p style="margin:0 0 20px;font-size:15px;line-height:1.8;color:{MUTED};">{escape(intro)}</p>
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{SOFT};border:1px solid {LINE};border-radius:16px;" dir="rtl">
                <tr>
                  <td style="padding:8px 18px 12px;font-family:{FONT};">{fields}</td>
                </tr>
              </table>
              <p style="margin:16px 0 0;font-size:14px;line-height:1.8;color:{MUTED};">{validity}</p>
              {apps}
              {servers}
              <p style="margin:20px 0 0;font-size:14px;line-height:1.8;color:{MUTED};">{guide}</p>
            </td>
          </tr>
          <tr>
            <td class="pad" style="padding:8px 28px 24px;font-family:{FONT};">
              {support}
              <p style="margin:20px 0 0;font-size:12px;line-height:1.8;color:{MUTED};">{escape(footer)}</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


def _http_url(raw):
    text = str(raw or "").strip()
    if not text.startswith("https://"):
        return ""
    if text.lower().startswith("javascript:") or " " in text:
        return ""
    return text


def _clean_links(rows):
    out = []
    for item in rows or []:
        if not isinstance(item, dict):
            continue
        url = _http_url(item.get("url"))
        if not url.startswith("https://"):
            continue
        label = str(item.get("label") or "پشتیبانی").strip()[:40] or "پشتیبانی"
        out.append({"label": label, "url": url})
        if len(out) == 8:
            break
    return out


def _brand(name, logo):
    img = ""
    if logo:
        src = escape(logo, quote=True)
        img = (
            f'<td style="vertical-align:middle;padding-left:12px;">'
            f'<img src="{src}" width="42" height="42" alt="{name}" '
            f'style="display:block;width:42px;height:42px;border-radius:12px;border:0;outline:none;" /></td>'
        )
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" dir="rtl"><tr>'
        f'{img}'
        f'<td style="vertical-align:middle;font-family:{FONT};">'
        f'<div style="font-size:18px;line-height:1.3;font-weight:800;color:{INK};">{name}</div>'
        f'<div style="font-size:12px;line-height:1.5;color:{MUTED};">خرید و تمدید اکانت</div>'
        f'</td></tr></table>'
    )


def _field(label, value, ltr, mono):
    direction = "ltr" if ltr else "rtl"
    family = MONO if mono else FONT
    weight = "700" if mono else "800"
    box = (
        f'<div dir="{direction}" style="direction:{direction};unicode-bidi:embed;'
        f'font-family:{family};font-size:16px;line-height:1.6;font-weight:{weight};'
        f'color:#eaf6ff;background:{NAVY};border-radius:12px;padding:8px 12px;text-align:start;'
        f'word-break:break-all;">{value}</div>'
    )
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" dir="rtl" style="margin-top:10px;">'
        f'<tr><td style="font-family:{FONT};font-size:13px;line-height:1.6;color:{MUTED};padding-bottom:4px;">{label}</td></tr>'
        f'<tr><td>{box}</td></tr></table>'
    )


def _download_button(url, version):
    href = escape(url, quote=True)
    label = "دانلود برنامه"
    if version:
        label = "دانلود برنامه " + fa_digits(version)
    label = escape(label)
    return f"""
              <table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center" style="margin:22px auto 0;" dir="rtl">
                <tr>
                  <td align="center" bgcolor="{BLUE}" style="background:linear-gradient(135deg,{BLUE},{BLUE2});background-color:{BLUE};border-radius:12px;">
                    <a href="{href}" target="_blank" rel="noopener" style="display:inline-block;padding:12px 28px;font-family:{FONT};font-size:16px;line-height:1.5;font-weight:700;color:#ffffff;text-decoration:none;">{label}</a>
                  </td>
                </tr>
              </table>
"""


def _support_block(links, note):
    if not links and not note:
        return ""
    items = []
    if note:
        items.append(
            f'<p style="margin:0 0 10px;font-size:13px;line-height:1.8;color:{MUTED};">{note}</p>'
        )
    if links:
        pills = []
        for row in links:
            href = escape(row["url"], quote=True)
            label = escape(row["label"])
            pills.append(
                f'<a href="{href}" target="_blank" rel="noopener" '
                f'style="display:inline-block;margin:0 0 8px 8px;padding:8px 14px;'
                f'font-family:{FONT};font-size:13px;line-height:1.5;font-weight:700;'
                f'color:{BLUE};text-decoration:none;background:#e6eef3;border-radius:12px;">{label}</a>'
            )
        items.append("".join(pills))
    inner = "".join(items)
    return (
        f'<p style="margin:18px 0 8px;font-size:13px;line-height:1.6;font-weight:700;color:{INK};">پشتیبانی</p>'
        f'{inner}'
    )

def plain_links(download_url="", app_version="", client_links=None, server_links=None):
    """Plain-text fallback for the app and server links in the HTML body."""
    lines = []
    android = _http_url(download_url)
    lines.append("")
    lines.append("نرم‌افزار ویرانت")
    if android:
        label = "اندروید"
        if app_version:
            label = "اندروید " + fa_digits(app_version)
        lines.append(label + ": " + android)
    lines.append("نسخهٔ سیستم‌عامل‌های دیگر به‌زودی.")
    urls = client_links or {}
    win = _http_url(urls.get("windows"))
    mac = _http_url(urls.get("macos")) or win
    andr = _http_url(urls.get("android"))
    ios = _http_url(urls.get("ios"))
    linux = _http_url(urls.get("linux"))
    alt = _http_url(urls.get("alt_android"))
    if win or mac or andr or ios or linux or alt:
        lines.append("")
        lines.append("OpenVPN رسمی")
        if win:
            lines.append("ویندوز: " + win)
        if mac:
            lines.append("مک: " + mac)
        if andr:
            lines.append("اندروید: " + andr)
        if ios:
            lines.append("آیفون: " + ios)
        if linux:
            lines.append("لینوکس (خط فرمان): " + linux)
        if alt:
            lines.append("جایگزین اندروید (OpenVPN for Android): " + alt)
    servers = [row for row in (server_links or []) if _http_url((row or {}).get("url"))]
    if servers:
        lines.append("")
        lines.append("افزودن سرور به OpenVPN")
        for row in servers:
            lines.append(str(row.get("label") or "سرور") + ": " + _http_url(row.get("url")))
        lines.append("پس از افزودن پروفایل، وارد کردن دوبارهٔ نام کاربری و رمز لازم نیست.")
        lines.append("این فایل شخصی است؛ آن را برای کسی نفرستید و لینکش را به‌اشتراک نگذارید.")
    return lines


def _apps_block(download, version, client_links):
    viranet = ""
    if download:
        label = "اندروید"
        if version:
            label = "اندروید " + fa_digits(version)
        viranet = _pill(download, label, primary=True)
    viranet += (
        f'<p style="margin:10px 0 0;font-size:13px;line-height:1.8;color:{MUTED};">'
        f"نسخهٔ سیستم‌عامل‌های دیگر به‌زودی.</p>"
    )
    urls = client_links or {}
    official = []
    for key, title in (
        ("windows", "ویندوز"),
        ("macos", "مک"),
        ("android", "اندروید"),
        ("ios", "آیفون"),
        ("linux", "لینوکس (خط فرمان)"),
    ):
        href = _http_url(urls.get(key))
        if href:
            official.append(_pill(href, title, primary=False))
    alt = _http_url(urls.get("alt_android"))
    alt_html = ""
    if alt:
        alt_html = (
            f'<p style="margin:10px 0 0;font-size:13px;line-height:1.8;">'
            f'<a href="{escape(alt, quote=True)}" target="_blank" rel="noopener" '
            f'style="color:{BLUE};text-decoration:none;font-weight:700;">'
            f"جایگزین اندروید: OpenVPN for Android</a></p>"
        )
    official_html = "".join(official) + alt_html
    parts = [_section("نرم‌افزار ویرانت", viranet)]
    if official_html:
        parts.append(_section("OpenVPN رسمی", official_html))
    return "".join(parts)


def _servers_block(rows):
    pills = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        href = _http_url(row.get("url"))
        if not href:
            continue
        label = escape(str(row.get("label") or "سرور").strip()[:40] or "سرور")
        pills.append(_pill(href, label, primary=True))
    if not pills:
        return ""
    note = (
        f'<p style="margin:10px 0 0;font-size:13px;line-height:1.8;color:{MUTED};">'
        f"پس از افزودن پروفایل، وارد کردن دوبارهٔ نام کاربری و رمز لازم نیست. این فایل شخصی است؛ آن را برای کسی نفرستید و لینکش را به‌اشتراک نگذارید.</p>"
    )
    return _section("افزودن سرور به OpenVPN", "".join(pills) + note)


def _section(title, inner):
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" dir="rtl" style="margin-top:20px;">'
        f'<tr><td style="font-family:{FONT};font-size:15px;line-height:1.6;font-weight:800;color:{INK};padding-bottom:8px;">{escape(title)}</td></tr>'
        f'<tr><td>{inner}</td></tr></table>'
    )


def _pill(url, label, primary=False):
    href = escape(url, quote=True)
    text = escape(label)
    if primary:
        return (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 8px;" dir="rtl"><tr>'
            f'<td align="center" bgcolor="{BLUE}" style="background:linear-gradient(135deg,{BLUE},{BLUE2});background-color:{BLUE};border-radius:12px;">'
            f'<a href="{href}" target="_blank" rel="noopener" style="display:inline-block;padding:10px 20px;font-family:{FONT};font-size:15px;line-height:1.5;font-weight:700;color:#ffffff;text-decoration:none;">{text}</a>'
            f"</td></tr></table>"
        )
    return (
        f'<a href="{href}" target="_blank" rel="noopener" '
        f'style="display:inline-block;margin:0 0 8px 8px;padding:8px 14px;'
        f'font-family:{FONT};font-size:13px;line-height:1.5;font-weight:700;'
        f'color:{BLUE};text-decoration:none;background:#e6eef3;border-radius:12px;">{text}</a>'
    )
