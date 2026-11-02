import hashlib, hmac, os, secrets, time, re, pathlib
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware
from . import db, gateway, orders, bot, updater, apkinfo

HERE = pathlib.Path(__file__).resolve().parent
db.init()
SECRET = db.get("_secret") or secrets.token_hex(32); db.put("_secret", SECRET)
app = FastAPI(title="ViraVPN backend")
app.add_middleware(SessionMiddleware, secret_key=SECRET, max_age=7 * 86400)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
T = Jinja2Templates(directory=HERE / "templates")

@app.on_event("startup")
def _start():
    bot.start()

# ---------------------------------------------------------------- helpers
def group_for(product_id):
    m = db.q("SELECT group_code FROM product_map WHERE product_id=?", (str(product_id),), one=True)
    return m["group_code"] if m else db.get("default_group")

def servers_of(group):
    return [{"id": s["id"], "name": s["name"], "ovpn": s["ovpn"]} for s in
            db.q("SELECT * FROM servers WHERE group_code=? AND enabled=1 ORDER BY sort,id", (group,))]

def app_token(username, password):
    return hmac.new(SECRET.encode(), f"{username}\0{password}".encode(), hashlib.sha256).hexdigest()

# ---------------------------------------------------------------- app API
class LoginIn(BaseModel):
    username: str
    password: str

@app.get("/api/config")
def api_config():
    s = db.all_settings()
    plans = db.q("SELECT id,title,price_toman,kind FROM plans WHERE enabled=1 ORDER BY sort,id")
    return {"app_name": s["app_name"], "card_number": s["card_number"], "card_holder": s["card_holder"],
            "card_bank": s["card_bank"], "support_text": s["support_text"], "plans": plans}

@app.post("/api/login")
def api_login(b: LoginIn):
    u = b.username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{2,64}", u):
        raise HTTPException(400, "نام کاربری نامعتبر است")
    r = gateway.user(u, True)
    if not r.get("ok"):
        if r.get("_http") == 404:
            raise HTTPException(401, "نام کاربری یا رمز عبور اشتباه است")
        raise HTTPException(503, "ارتباط با سرور مدیریت برقرار نشد، کمی بعد تلاش کنید")
    if not hmac.compare_digest(str(r.get("password") or ""), b.password.strip()):
        raise HTTPException(401, "نام کاربری یا رمز عبور اشتباه است")
    g = group_for(r.get("product_id"))
    return {"ok": True, "username": u, "status": r.get("status"), "expire_at_jalali": r.get("expire_at_jalali"),
            "remaining_days": r.get("remaining_days"), "product": r.get("product"), "group": g,
            "servers": servers_of(g)}

class OrderIn(BaseModel):
    kind: str            # new | renew
    plan_id: int
    tracking: str
    card_last4: str = ""
    username: str = ""
    password: str = ""   # required for renew (proves ownership)

@app.post("/api/orders")
def api_order(b: OrderIn):
    if b.kind not in ("new", "renew") or len(b.tracking.strip()) < 4:
        raise HTTPException(400, "اطلاعات پرداخت کامل نیست")
    if b.kind == "renew":
        r = gateway.user(b.username.strip(), True)
        if not r.get("ok") or str(r.get("password")) != b.password.strip():
            raise HTTPException(401, "برای تمدید ابتدا وارد حساب شوید")
    try:
        o = orders.create(b.kind, b.plan_id, b.username.strip(), b.tracking.strip(), b.card_last4.strip()[-4:])
    except ValueError as e:
        raise HTTPException(400, str(e))
    bot.notify_order(o)
    return {"id": o["id"], "token": o["token"], **orders.public(o)}

@app.get("/api/orders/{oid}")
def api_order_status(oid: int, token: str):
    o = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not o or not hmac.compare_digest(o["token"], token):
        raise HTTPException(404, "سفارش پیدا نشد")
    return orders.public(o)

@app.get("/health")
def health():
    return {"ok": True}

# ---------------------------------------------------------------- admin panel
def admin_ok(req):
    return req.session.get("admin") is True

def need(req):
    if not admin_ok(req):
        raise HTTPException(303, headers={"Location": "/admin/login"})

def pw_hash(p, salt):
    return hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 200000).hex()

def render(req, name, **kw):
    upd = None
    if req.session.get("admin"):
        try: upd = updater.status()
        except Exception: upd = None
    return T.TemplateResponse(req, name, {"s": db.all_settings(), "msg": req.query_params.get("msg"), "upd": upd, **kw})

@app.get("/admin/login", response_class=HTMLResponse)
def login_page(req: Request):
    return render(req, "login.html", first=not db.get("_admin_user"))

@app.post("/admin/login")
def login_post(req: Request, username: str = Form(...), password: str = Form(...)):
    au = db.get("_admin_user")
    if not au:  # first run: create admin
        if len(password) < 8:
            return RedirectResponse("/admin/login?msg=رمز حداقل ۸ کاراکتر", 303)
        salt = secrets.token_hex(8); db.put("_admin_user", username); db.put("_admin_salt", salt)
        db.put("_admin_hash", pw_hash(password, salt))
    elif not (username == au and hmac.compare_digest(pw_hash(password, db.get("_admin_salt")), db.get("_admin_hash"))):
        time.sleep(1); return RedirectResponse("/admin/login?msg=اطلاعات ورود اشتباه است", 303)
    req.session["admin"] = True
    return RedirectResponse("/admin", 303)

@app.get("/admin/logout")
def logout(req: Request):
    req.session.clear(); return RedirectResponse("/admin/login", 303)

@app.get("/admin", response_class=HTMLResponse)
def dash(req: Request):
    need(req)
    o = db.q("SELECT * FROM orders ORDER BY id DESC LIMIT 100")
    return render(req, "orders.html", orders=o, fa=orders.STATUS_FA)

@app.post("/admin/orders/{oid}/{act}")
def order_act(req: Request, oid: int, act: str):
    need(req)
    m = orders.approve(oid) if act == "approve" else orders.reject(oid)
    return RedirectResponse(f"/admin?msg={m}", 303)

SETTING_KEYS = ["app_name", "app_package", "backend_public_url", "gateway_url", "card_number", "card_holder",
                "card_bank", "bot_platform", "bot_token", "admin_chat_id", "support_text", "default_group", "template_apk_url", "github_token"]

@app.get("/admin/settings", response_class=HTMLResponse)
def settings_page(req: Request):
    need(req); return render(req, "settings.html", groups=db.q("SELECT * FROM groups"))

@app.post("/admin/settings")
async def settings_post(req: Request):
    need(req); f = await req.form()
    for k in SETTING_KEYS:
        if k in f: db.put(k, str(f[k]).strip())
    if f.get("gateway_token"):  # blank = keep current
        db.put("gateway_token", str(f["gateway_token"]).strip())
    icon = f.get("app_icon")
    if icon is not None and getattr(icon, "filename", ""):
        data = await icon.read()
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            (db.DATA_DIR / "app_icon.png").write_bytes(data); db.put("app_icon", "app_icon.png")
    return RedirectResponse("/admin/settings?msg=ذخیره شد", 303)

@app.post("/admin/test/{what}")
def test(req: Request, what: str):
    need(req)
    try:
        r = gateway.health() if what == "gateway" else (bot.send("پیام آزمایشی ویرا وی‌پی‌ان ✅") or {"ok": False})
    except Exception as e:
        r = {"ok": False, "error": str(e)}
    return RedirectResponse(f"/admin/settings?msg={'موفق' if r.get('ok') else 'ناموفق'}: {str(r)[:200]}", 303)

@app.get("/admin/servers", response_class=HTMLResponse)
def servers_page(req: Request):
    need(req)
    return render(req, "servers.html", groups=db.q("SELECT * FROM groups"),
                  servers=db.q("SELECT id,group_code,name,sort,enabled,substr(ovpn,1,0) x, "
                               "(SELECT 1) y FROM servers ORDER BY group_code,sort,id"),
                  remotes={s["id"]: (re.search(r"^remote .*$", s["ovpn"], re.M) or [""])[0]
                           for s in db.q("SELECT id,ovpn FROM servers")},
                  pmap=db.q("SELECT * FROM product_map"))

@app.post("/admin/groups")
def group_add(req: Request, code: str = Form(...), title: str = Form(...)):
    need(req); db.q("INSERT OR REPLACE INTO groups(code,title) VALUES(?,?)", (code.strip(), title.strip()))
    return RedirectResponse("/admin/servers", 303)

@app.post("/admin/groups/{gid}/delete")
def group_del(req: Request, gid: int):
    need(req); db.q("DELETE FROM groups WHERE id=?", (gid,)); return RedirectResponse("/admin/servers", 303)

@app.post("/admin/pmap")
def pmap_add(req: Request, product_id: str = Form(...), group_code: str = Form(...)):
    need(req); db.q("INSERT OR REPLACE INTO product_map VALUES(?,?)", (product_id.strip(), group_code))
    return RedirectResponse("/admin/servers", 303)

@app.post("/admin/pmap/{pid}/delete")
def pmap_del(req: Request, pid: str):
    need(req); db.q("DELETE FROM product_map WHERE product_id=?", (pid,)); return RedirectResponse("/admin/servers", 303)

@app.post("/admin/servers")
async def server_add(req: Request, group_code: str = Form(...), name: str = Form(...), sort: int = Form(0),
                     file: UploadFile = File(...)):
    need(req); txt = (await file.read()).decode("utf-8", "replace")
    if "remote " not in txt:
        return RedirectResponse("/admin/servers?msg=فایل ovpn معتبر نیست", 303)
    db.q("INSERT INTO servers(group_code,name,ovpn,sort) VALUES(?,?,?,?)", (group_code, name, txt, sort))
    return RedirectResponse("/admin/servers?msg=اضافه شد", 303)

@app.post("/admin/servers/{sid}/edit")
def server_edit(req: Request, sid: int, name: str = Form(...), sort: int = Form(0), group_code: str = Form(...),
                enabled: str = Form("0")):
    need(req); db.q("UPDATE servers SET name=?,sort=?,group_code=?,enabled=? WHERE id=?",
                    (name, sort, group_code, 1 if enabled == "1" else 0, sid))
    return RedirectResponse("/admin/servers", 303)

@app.post("/admin/servers/{sid}/delete")
def server_del(req: Request, sid: int):
    need(req); db.q("DELETE FROM servers WHERE id=?", (sid,)); return RedirectResponse("/admin/servers", 303)

@app.get("/admin/plans", response_class=HTMLResponse)
def plans_page(req: Request):
    need(req); return render(req, "plans.html", plans=db.q("SELECT * FROM plans ORDER BY sort,id"))

@app.post("/admin/plans")
def plan_save(req: Request, id: int = Form(0), title: str = Form(...), price_toman: int = Form(...),
              product: str = Form(""), kind: str = Form("both"), sort: int = Form(0), enabled: str = Form("1")):
    need(req); en = 1 if enabled == "1" else 0
    if id:
        db.q("UPDATE plans SET title=?,price_toman=?,product=?,kind=?,sort=?,enabled=? WHERE id=?",
             (title, price_toman, product, kind, sort, en, id))
    else:
        db.q("INSERT INTO plans(title,price_toman,product,kind,sort,enabled) VALUES(?,?,?,?,?,?)",
             (title, price_toman, product, kind, sort, en))
    return RedirectResponse("/admin/plans?msg=ذخیره شد", 303)

@app.post("/admin/plans/{pid}/delete")
def plan_del(req: Request, pid: int):
    need(req); db.q("DELETE FROM plans WHERE id=?", (pid,)); return RedirectResponse("/admin/plans", 303)

APK_PATH = db.DATA_DIR / "app.apk"
BUILDER_HTML = HERE.parent.parent / "tools" / "apk-builder.html"
TEMPLATE_URL = "https://github.com/silent4time/viravpn/releases"

@app.get("/admin/app", response_class=HTMLResponse)
def app_page(req: Request):
    need(req)
    info = {"has": APK_PATH.exists(), "size": APK_PATH.stat().st_size // 1024 if APK_PATH.exists() else 0,
            "when": time.strftime("%Y-%m-%d %H:%M", time.localtime(APK_PATH.stat().st_mtime)) if APK_PATH.exists() else ""}
    info.update(code=db.get("app_version_code"), name=db.get("app_version_name"), notes=db.get("app_notes"),
                tpl=updater.TEMPLATE_PATH.exists(), tpl_ver=db.get("template_version"))
    return render(req, "app.html", info=info, template_url=db.get("template_apk_url") or TEMPLATE_URL)

@app.get("/admin/app/builder.html")
def app_builder(req: Request):
    need(req)
    if not BUILDER_HTML.exists(): raise HTTPException(404)
    return FileResponse(BUILDER_HTML, filename="viravpn-apk-builder.html", media_type="text/html")

@app.post("/admin/app/upload")
async def app_upload(req: Request, apk: UploadFile = File(...), notes: str = Form("")):
    need(req); data = await apk.read()
    try: inf = apkinfo.info(data)
    except Exception: return RedirectResponse("/admin/app?msg=فایل APK معتبر نیست", 303)
    old = int(db.get("app_version_code") or 0)
    if inf.get("version_code", 0) <= old:
        return RedirectResponse(f"/admin/app?msg=versionCode این فایل ({inf.get('version_code')}) باید از نسخه منتشرشده ({old}) بیشتر باشد", 303)
    APK_PATH.write_bytes(data)
    for k, v in {"app_version_code": inf.get("version_code", 0), "app_version_name": inf.get("version_name", ""),
                 "app_sha256": hashlib.sha256(data).hexdigest(), "app_notes": notes.strip()}.items(): db.put(k, str(v))
    return RedirectResponse("/admin/app?msg=نسخه " + str(inf.get("version_name")) + " منتشر شد؛ اپ‌ها اعلان به‌روزرسانی می‌گیرند", 303)

@app.get("/app/version")
def app_version():
    """Public: the app compares version_code with its own and offers the update."""
    if not APK_PATH.exists(): raise HTTPException(404)
    return {"version_code": int(db.get("app_version_code") or 0), "version_name": db.get("app_version_name") or "",
            "notes": db.get("app_notes") or "", "sha256": db.get("app_sha256") or "", "url": "/download/latest.apk"}

@app.get("/download/latest.apk")
def public_apk():
    """Public link for customers to download the APK the admin published."""
    if not APK_PATH.exists(): raise HTTPException(404)
    return FileResponse(APK_PATH, filename="ViraVPN.apk", media_type="application/vnd.android.package-archive")

@app.post("/admin/app/pull-template")
def app_pull_template(req: Request):
    need(req)
    try: m = "قالب نسخه " + updater.pull_template() + " دریافت و checksum تایید شد"
    except Exception as e: m = "دریافت قالب ناموفق: " + str(e)
    return RedirectResponse("/admin/app?msg=" + m, 303)

@app.get("/admin/app/template.apk")
def app_template(req: Request):
    need(req)
    if not updater.TEMPLATE_PATH.exists(): raise HTTPException(404)
    return FileResponse(updater.TEMPLATE_PATH, filename="ViraVPN-template.apk", media_type="application/vnd.android.package-archive")

@app.get("/admin/about", response_class=HTMLResponse)
def about(req: Request):
    need(req)
    st = updater.status(force=req.query_params.get("check") == "1")
    return render(req, "about.html", st=st, log=updater.log())

@app.post("/admin/update")
def do_update(req: Request):
    need(req)
    try: m = updater.run_update()
    except Exception as e: m = "خطا: " + str(e)
    return RedirectResponse("/admin/about?msg=" + m, 303)
