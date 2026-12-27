(function () {
  var data = null;
  var cart = [];
  var screen = "home";
  var booted = false;
  var busy = false;
  var emailDraft = "";
  var couponDraft = "";
  var couponApplied = null;
  var receiptFiles = {};

  function fa(n) {
    return String(n).replace(/\d/g, function (d) { return "۰۱۲۳۴۵۶۷۸۹"[d]; });
  }
  function money(n) {
    var s = String(Math.round(Number(n) || 0));
    return fa(s.replace(/\B(?=(\d{3})+(?!\d))/g, "٬")) + " تومان";
  }
  function moneyRial(n) {
    var s = String(Math.round(Number(n) || 0));
    return fa(s.replace(/\B(?=(\d{3})+(?!\d))/g, "٬")) + " ریال";
  }
  function el(html) {
    var t = document.createElement("template");
    t.innerHTML = html.trim();
    return t.content.firstChild;
  }
  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }
  var sayTimer = 0;
  function say(text, bad, fade) {
    var box = document.getElementById("notice");
    clearTimeout(sayTimer);
    if (!text) { box.hidden = true; box.textContent = ""; box.className = "notice"; return; }
    box.hidden = false;
    box.textContent = text;
    box.className = bad ? "notice err" : "notice";
    if (fade) sayTimer = setTimeout(function () { say(""); }, 4000);
  }
  function api(path, body) {
    var opt = { credentials: "same-origin", headers: { "x-shop-csrf": data && data.csrf || "" } };
    if (body) {
      opt.method = "POST";
      opt.headers["content-type"] = "application/json";
      opt.body = JSON.stringify(body);
    }
    return fetch(path, opt).then(function (r) {
      return r.json().then(function (j) { j._status = r.status; return j; });
    });
  }
  function account() {
    return (data && data.accounts && data.accounts[0]) || null;
  }
  function pending() {
    return (data.orders || []).some(function (o) {
      return o.status === "pending" || o.status === "processing" || o.status === "review" || o.status === "paid";
    });
  }
  function go(name) {
    screen = name;
    say("");
    draw();
  }
  function homeScreen() {
    return account() ? "panel" : "home";
  }

  function cartKey(kind, id, username) {
    return kind + ":" + id + ":" + (username || "");
  }
  function addNew(plan) {
    cart = [{ key: cartKey("new", plan.id, ""), kind: "new", plan_id: plan.id, username: "", title: plan.title, price: plan.price_toman, qty: 1 }];
    say("");
    draw();
  }

  function openBuy() {
    cart = cart.filter(function (row) { return row.kind === "new"; });
    go("buy");
  }

  function drawHome() {
    var box = document.getElementById("stage");
    clear(box);
    var form = el("<form class='card form gate' novalidate><h2>ورود به پنل کاربری</h2><p class='muted'>برای مشاهده مشخصات اکانت، لینک‌های نرم‌افزار و کانفیگ‌های آماده وارد شوید.</p><label>نام کاربری<input name='username' autocomplete='username' dir='ltr'></label><label>رمز عبور<input name='password' type='password' autocomplete='current-password' dir='ltr'></label><button class='pri' type='submit'>ورود</button><button class='ghost' type='button'>خرید جدید</button><p class='err' hidden></p></form>");
    form.querySelector(".ghost").addEventListener("click", openBuy);
    var button = form.querySelector(".pri");
    function loginReady() {
      button.disabled = form.username.value.trim() === "" || form.password.value === "";
    }
    loginReady();
    form.addEventListener("input", loginReady);
    form.addEventListener("change", loginReady);
    form.addEventListener("animationstart", function (e) {
      if (e.animationName === "autofillstart") setTimeout(loginReady, 50);
    });
    var seen = 0;
    var watch = setInterval(function () {
      loginReady();
      seen += 1;
      if (!button.disabled || seen > 24) clearInterval(watch);
    }, 250);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var err = form.querySelector(".err");
      err.hidden = true;
      if (form.username.value.trim() === "" || form.password.value === "") {
        err.hidden = false;
        err.textContent = "نام کاربری و رمز عبور را وارد کنید";
        return;
      }
      button.disabled = true;
      var slow = setTimeout(function () {
        button.disabled = false;
        if (!err.hidden) return;
        err.hidden = false;
        err.textContent = "ارتباط برقرار نشد";
      }, 20000);
      api("/shop/login", { username: form.username.value, password: form.password.value }).then(function (j) {
        clearTimeout(slow);
        button.disabled = false;
        if (!j.ok) { err.hidden = false; err.textContent = j.error || "ورود انجام نشد"; return; }
        return load("panel");
      }).catch(function () {
        clearTimeout(slow);
        button.disabled = false;
        err.hidden = false;
        err.textContent = "ارتباط برقرار نشد";
      });
    });
    drawPendingLink(box);
    box.appendChild(form);
  }

  function fact(label, value) {
    var row = el("<div><span></span><b></b></div>");
    row.querySelector("span").textContent = label;
    row.querySelector("b").textContent = value;
    return row;
  }

  function cfgFile(slug, username) {
    var user = String(username || "").replace(/[^A-Za-z0-9_.-]+/g, "").replace(/^[.-]+|[.-]+$/g, "").slice(0, 40);
    return "viranet-" + slug + (user ? "-" + user : "");
  }
  function osMark(kind) {
    var paths = {
      windows: "<path fill='currentColor' d='M3 5.2 10.6 4.2v6.7H3zm8.2-1.1L21 2.6v8.3h-9.8zM3 12.9h7.6v6.8L3 18.7zm8.2.1H21v8.4l-9.8-1.4z'/>",
      android: "<path fill='currentColor' d='M8 8.2h8a1 1 0 0 1 1 1v6.2a2 2 0 0 1-2 2H9a2 2 0 0 1-2-2V9.2a1 1 0 0 1 1-1z'/><path fill='currentColor' d='M9.2 8 7.6 5.6M14.8 8l1.6-2.4'/><circle cx='10' cy='11.2' r='.7' fill='currentColor'/><circle cx='14' cy='11.2' r='.7' fill='currentColor'/>",
      macos: "<rect x='3' y='4' width='18' height='12' rx='1.6' fill='none' stroke='currentColor' stroke-width='1.7'/><path d='M2 19h20' fill='none' stroke='currentColor' stroke-width='1.7' stroke-linecap='round'/>",
      ios: "<rect x='7' y='2.5' width='10' height='19' rx='2.2' fill='none' stroke='currentColor' stroke-width='1.7'/><path d='M10 5.2h4' fill='none' stroke='currentColor' stroke-width='1.4' stroke-linecap='round'/><circle cx='12' cy='18.2' r='.8' fill='currentColor'/>",
      linux: "<path fill='currentColor' d='M12 3.2c-1.6 0-2.6 1.3-2.6 2.8 0 .5.1 1 .3 1.4-.8.3-1.5.9-1.9 1.7-.6 1.1-.5 2.4.1 3.4-.2.5-.3 1-.3 1.6 0 1.6 1.1 2.6 2.4 2.6.3 0 .6 0 .8-.1.4.7 1.1 1.2 2 1.2h.4c.9 0 1.6-.5 2-1.2.2.1.5.1.8.1 1.3 0 2.4-1 2.4-2.6 0-.6-.1-1.1-.3-1.6.6-1 .7-2.3.1-3.4-.4-.8-1.1-1.4-1.9-1.7.2-.4.3-.9.3-1.4 0-1.5-1-2.8-2.6-2.8z'/><circle cx='10.2' cy='6.3' r='.55' fill='#fff'/><circle cx='13.8' cy='6.3' r='.55' fill='#fff'/>",
      vpn: "<path fill='currentColor' d='M12 3 5 6v5.2c0 4.2 2.9 7.2 7 8.8 4.1-1.6 7-4.6 7-8.8V6z'/><path fill='#fff' d='M12 8.2a2 2 0 0 0-2 2v.6h-.4v3.2h4.8v-3.2H14v-.6a2 2 0 0 0-2-2zm0 1.2a.8.8 0 0 1 .8.8v.6h-1.6v-.6a.8.8 0 0 1 .8-.8z'/>"
    };
    return "<span class='mark'>" + "<svg viewBox='0 0 24 24' aria-hidden='true'>" + (paths[kind] || paths.vpn) + "</svg></span>";
  }
  function appButton(href, kind, title, sub) {
    var a = el("<a class='appbtn' target='_blank' rel='noopener'></a>");
    a.href = href;
    if (kind === "vira") {
      a.insertAdjacentHTML("beforeend", "<span class='mark'><img src='/static/logo.webp' alt=''></span>");
    } else {
      a.insertAdjacentHTML("beforeend", osMark(kind));
    }
    var txt = el("<span class='btxt'><b></b><small></small></span>");
    txt.querySelector("b").textContent = title;
    txt.querySelector("small").textContent = sub;
    a.appendChild(txt);
    return a;
  }
  function openConfig(slug, username) {
    var file = cfgFile(slug, username) + ".ovpn";
    var token = (data && data.cfg_token) || "";
    var httpsUrl = location.origin + "/shop/ovpn/" + encodeURIComponent(token) + "/" + encodeURIComponent(file);
    var ua = navigator.userAgent || "";
    if (/Android/i.test(ua)) {
      location.href = "intent://import-profile/" + httpsUrl + "#Intent;scheme=openvpn;package=net.openvpn.openvpn;S.browser_fallback_url=" + encodeURIComponent(httpsUrl) + ";end";
      return;
    }
    var deep = "openvpn://import-profile/" + httpsUrl;
    var timer = setTimeout(function () {
      if (document.visibilityState === "visible") location.href = httpsUrl;
    }, 1400);
    function onHide() {
      if (document.visibilityState === "hidden") {
        clearTimeout(timer);
        document.removeEventListener("visibilitychange", onHide);
      }
    }
    document.addEventListener("visibilitychange", onHide);
    location.href = deep;
  }


  function daysLeft(user) {
    if (!user) return null;
    var n = Number(user.remaining_days);
    if (isFinite(n)) return Math.round(n);
    var raw = String(user.expire_at_jalali || user.expire_at || "").trim();
    if (!raw) return null;
    var ascii = raw.replace(/[۰-۹]/g, function (d) { return "۰۱۲۳۴۵۶۷۸۹".indexOf(d); })
      .replace(/[٠-٩]/g, function (d) { return "٠١٢٣٤٥٦٧٨٩".indexOf(d); });
    var m = ascii.match(/(\d{4})\D+(\d{1,2})\D+(\d{1,2})/);
    if (!m) return null;
    var y = +m[1], mo = +m[2], d = +m[3], end;
    if (y >= 1300 && y <= 1499) {
      var jy = y - 979, jm = mo - 1, jd = d - 1;
      var jdn = 365 * jy + Math.floor(jy / 33) * 8 + Math.floor(((jy % 33) + 3) / 4);
      for (var i = 0; i < jm; ++i) jdn += i < 6 ? 31 : 30;
      jdn += jd;
      var g = jdn + 79, gy = 1600 + 400 * Math.floor(g / 146097);
      g %= 146097;
      var leap = true;
      if (g >= 36525) { g--; gy += 100 * Math.floor(g / 36524); g %= 36524; if (g >= 365) g++; else leap = false; }
      gy += 4 * Math.floor(g / 1461); g %= 1461;
      if (g >= 366) { leap = false; g--; gy += Math.floor(g / 365); g %= 365; }
      var gd = g + 1, md = [0, 31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31], gm;
      for (gm = 1; gm <= 12 && gd > md[gm]; gm++) gd -= md[gm];
      end = new Date(gy, gm - 1, gd);
    } else end = new Date(y, mo - 1, d);
    if (isNaN(end.getTime())) return null;
    var now = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Tehran" }));
    var start = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
    var stop = Date.UTC(end.getFullYear(), end.getMonth(), end.getDate());
    return Math.round((stop - start) / 86400000);
  }
  function dayPhrase(user) {
    var n = daysLeft(user);
    if (user.expired || (n !== null && n < 0)) {
      if (n === null) return "منقضی شده";
      return fa(Math.abs(n)) + " روز پیش منقضی شد";
    }
    if (n === null) return "";
    if (n === 0) return "امروز آخرین روز است";
    return fa(n) + " روز مانده";
  }
  function statusKind(user) {
    var n = daysLeft(user);
    if (user.expired || (n !== null && n < 0)) return "bad";
    if (n !== null && n <= 3) return "warn";
    return "ok";
  }
  function logoutSvg() {
    return "<svg viewBox='0 0 24 24' aria-hidden='true'><path d='M10 6V4.5A1.5 1.5 0 0 1 11.5 3H19v18h-7.5A1.5 1.5 0 0 1 10 19.5V18' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round'/><path d='M4 12h11M12 8l4 4-4 4' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/></svg>";
  }
  function syncLogout() {
    var wrap = document.querySelector(".hd .wrap");
    var old = document.getElementById("shop-logout");
    if (old) old.remove();
    var user = account();
    if (!wrap || !user) return;
    var btn = el("<button type='button' id='shop-logout' class='outbtn'>خروج از سیستم</button>");
    btn.addEventListener("click", function () {
      api("/shop/logout", { username: user.username }).then(function () { cart = []; say(""); load("home"); });
    });
    wrap.appendChild(btn);
  }
  function syncRenewBar(user) {
    var old = document.getElementById("renewbar");
    if (old) old.remove();
    if (!user || !user.expired) return;
    var bar = el("<div id='renewbar' class='renewbar'><button type='button' class='pri'></button></div>");
    var button = bar.querySelector("button");
    button.textContent = user.renew_plan_id ? ("تمدید " + money(user.renew_price)) : "تمدید";
    button.disabled = !user.renew_plan_id || busy || !data.orders_open;
    button.addEventListener("click", function () { renewNow(user); });
    document.body.appendChild(bar);
  }
  function serverTitle(slug) {
    var n = String(slug || "").replace(/^s/i, "");
    return "سرور " + fa(n);
  }
  function thisOs() {
    var ua = navigator.userAgent || "";
    if (/Android/i.test(ua)) return "android";
    if (/iPhone|iPad|iPod/i.test(ua)) return "ios";
    if (/Mac OS X|Macintosh/i.test(ua)) return "macos";
    if (/Windows/i.test(ua)) return "windows";
    if (/Linux/i.test(ua)) return "linux";
    return "";
  }

  function drawPanel() {
    var box = document.getElementById("stage");
    clear(box);
    var user = account();
    if (!user) { drawHome(); return; }
    var kind = statusKind(user);
    var left = daysLeft(user);

    if (user.expired || (left !== null && left < 0)) {
      var gone = left === null ? "" : fa(Math.abs(left));
      var bad = el("<p class='banner bad' role='status'></p>");
      bad.textContent = gone ? ("اکانت شما " + gone + " روز پیش منقضی شد") : "اکانت شما منقضی شده است";
      box.appendChild(bad);
    } else if (left !== null && left <= 3) {
      var warn = el("<p class='banner warn' role='status'></p>");
      warn.textContent = left === 0 ? "اکانت شما امروز منقضی می‌شود" : ("اکانت شما تا " + fa(left) + " روز دیگر منقضی می‌شود");
      box.appendChild(warn);
    }
    drawPendingLink(box);

    var card = el("<article class='card account'><h2>مشخصات کاربری</h2><div class='facts'></div></article>");
    var facts = card.querySelector(".facts");
    facts.appendChild(fact("نام کاربری", user.username));
    if (user.email) {
      emailDraft = user.email;
      var mailFact = fact("ایمیل کاربر", user.email);
      mailFact.querySelector("b").setAttribute("dir", "ltr");
      facts.appendChild(mailFact);
    }
    if (user.product) facts.appendChild(fact("سرویس", user.product));
    var phrase = dayPhrase(user);
    var state = el("<div class='fact'><span>وضعیت</span><span class='statline'><b class='pill'></b></span></div>");
    var pill = state.querySelector(".pill");
    pill.textContent = kind === "bad" ? "منقضی" : (kind === "warn" ? "نزدیک انقضا" : "فعال");
    pill.classList.add(kind === "bad" ? "bad" : (kind === "warn" ? "warn" : "ok"));
    if (phrase) {
      var beside = document.createElement("em");
      beside.className = "daybeside";
      beside.textContent = phrase;
      state.querySelector(".statline").appendChild(beside);
    }
    facts.appendChild(state);
    if (user.expire_at_jalali) facts.appendChild(fact("تاریخ انقضا", user.expire_at_jalali));
    if (kind !== "bad" && left !== null && left >= 0) {
      var pct = Math.max(0, Math.min(100, Math.round((left / 30) * 100)));
      var meter = el("<div class='meter' role='progressbar' aria-valuemin='0' aria-valuemax='30'></div>");
      meter.setAttribute("aria-valuenow", String(Math.max(0, Math.min(30, left))));
      meter.setAttribute("aria-label", phrase);
      var fill = document.createElement("span");
      fill.style.width = pct + "%";
      meter.appendChild(fill);
      card.appendChild(meter);
    }
    var renewRow = el("<div class='renewrow'><button type='button' class='pri'></button></div>");
    if (!user.email) {
      var mailBox = el("<label><span class='maillabel'>ایمیل خود را ثبت کنید</span><input name='shop_email' type='email' dir='ltr' autocomplete='email' placeholder='name@example.com'></label>");
      var saveMail = el("<button type='button' class='ghost savemail'>ثبت</button>");
      renewRow.insertBefore(saveMail, renewRow.firstChild);
      renewRow.insertBefore(mailBox, renewRow.firstChild);
      var mailInput = mailBox.querySelector("input");
      mailInput.value = emailDraft && emailDraft !== user.email ? emailDraft : "";
      mailInput.addEventListener("input", function (e) { emailDraft = e.target.value; });
      saveMail.addEventListener("click", function () {
        var email = mailInput.value.trim();
        if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { say("ایمیل معتبر وارد کنید.", true); return; }
        saveMail.disabled = true;
        api("/shop/email", { email: email }).then(function (j) {
          saveMail.disabled = false;
          if (!j.ok) { say(j.error || "ثبت ایمیل ممکن نشد.", true); return; }
          user.email = j.email || email;
          emailDraft = user.email;
          say("ایمیل ثبت شد.");
          draw();
        }).catch(function () { saveMail.disabled = false; say("ارتباط برقرار نشد", true); });
      });
    }
    var renew = renewRow.querySelector(".pri");
    renew.textContent = user.renew_plan_id ? ("تمدید " + money(user.renew_price)) : "تمدید";
    renew.disabled = !user.renew_plan_id || busy || !data.orders_open;
    renew.addEventListener("click", function () { renewNow(user); });
    card.appendChild(renewRow);
    card.appendChild(el("<p class='fine'>📅 یک ماهه، 📦 حجم نامحدود، 👤 تک کاربره</p>"));
    if (!data.orders_open) card.appendChild(el("<p class='err'>پرداخت الان بسته است.</p>"));
    box.appendChild(card);

    var vira = el("<section class='card apps'><h2 class='with-ico'><img src='/static/logo.webp' alt='' width='36' height='36'>نرم افزار اختصاصی ویرانت</h2><div class='vira'></div></section>");
    var vbox = vira.querySelector(".vira");
    if (data.app_download) {
      var dl = el("<a class='pri dl' target='_blank' rel='noopener'>دانلود برای اندروید</a>");
      dl.href = data.app_download;
      vbox.appendChild(dl);
    }
    if (data.app_windows) {
      var win = el("<a class='pri dl' target='_blank' rel='noopener'>دانلود برای ویندوز</a>");
      win.href = data.app_windows;
      vbox.appendChild(win);
    }
    vbox.appendChild(el("<p class='soon'>نسخه iOS به‌زودی</p>"));
    box.appendChild(vira);

    var ovpn = el("<section class='card ovpn'><h2 class='with-ico'><img src='/static/openvpn.png' alt='' width='36' height='36'>OpenVPN</h2><p class='muted'>کلاینت استاندارد برای اتصال با کانفیگ‌ها</p><div class='osgrid'></div></section>");
    var grid = ovpn.querySelector(".osgrid");
    var mine = thisOs();
    (data.openvpn_links || []).forEach(function (item) {
      if (!item || !item.url) return;
      var btn = appButton(item.url, item.os || "vpn", item.label || "OpenVPN", "");
      if (item.os && item.os === mine) btn.classList.add("on");
      grid.appendChild(btn);
    });
    if (grid.childNodes.length) box.appendChild(ovpn);

    var configs = el("<section class='card configs'><h2>کانفیگ‌ها</h2><p class='muted'></p><div class='appbtns'></div></section>");
    var note = configs.querySelector(".muted");
    var cbox = configs.querySelector(".appbtns");
    var servers = data.user_servers || [];
    var locked = !!(user.expired || (left !== null && left < 0));
    if (locked) {
      configs.classList.add("is-off");
      note.textContent = "برای استفاده از کانفیگ‌ها، اکانت را تمدید کنید";
    } else {
      note.textContent = "با زدن هر دکمه، کانفیگ همان سرور در OpenVPN باز می‌شود.";
    }
    servers.forEach(function (slug) {
      var name = cfgFile(slug, user.username);
      var btn = el("<button type='button' class='appbtn'></button>");
      btn.insertAdjacentHTML("beforeend", osMark("vpn"));
      var txt = el("<span class='btxt'><b></b><small dir='ltr'></small></span>");
      txt.querySelector("b").textContent = serverTitle(slug);
      txt.querySelector("small").textContent = name;
      btn.appendChild(txt);
      btn.title = "باز شدن در OpenVPN";
      btn.setAttribute("aria-label", serverTitle(slug) + "، باز شدن در OpenVPN");
      if (locked) btn.disabled = true;
      else btn.addEventListener("click", function () { openConfig(slug, user.username); });
      cbox.appendChild(btn);
    });
    if (servers.length) box.appendChild(configs);
  }

  function renewNow(user) {
    cart = [{
      key: cartKey("renew", user.renew_plan_id, user.username),
      kind: "renew",
      plan_id: user.renew_plan_id,
      username: user.username,
      title: "تمدید " + user.username,
      price: user.renew_price,
      qty: 1
    }];
    checkout();
  }

  function drawBuy() {
    var box = document.getElementById("stage");
    clear(box);
    var head = el("<div class='sheet'><button type='button' class='back'>بازگشت</button><p class='lead'>یک پلن را انتخاب کنید. هر فاکتور فقط برای یک اکانت است.</p><div class='plans'></div></div>");
    head.querySelector(".back").addEventListener("click", function () { go(homeScreen()); });
    var grid = head.querySelector(".plans");
    (data.plans || []).forEach(function (plan) {
      var picked = cart.some(function (row) { return row.plan_id === plan.id; });
      var card = el("<article class='plan'><h2></h2><p class='price'></p><button type='button' class='pri'></button></article>");
      card.classList.toggle("on", picked);
      card.querySelector("h2").textContent = plan.title;
      card.querySelector(".price").textContent = money(plan.price_toman);
      card.querySelector("button").textContent = picked ? "انتخاب شده" : "انتخاب";
      card.querySelector("button").addEventListener("click", function () { addNew(plan); });
      grid.appendChild(card);
    });
    if (!(data.plans || []).length) head.appendChild(el("<p class='empty'>الان پلنی برای فروش روشن نیست.</p>"));
    var basket = el("<aside class='cart'><h2>سبد خرید</h2><div id='cart'></div></aside>");
    head.appendChild(basket);
    box.appendChild(head);
    drawCart();
  }

  function drawCart() {
    var box = document.getElementById("cart");
    if (!box) return;
    clear(box);
    if (!cart.length) {
      box.appendChild(el("<p class='empty'>هنوز چیزی انتخاب نشده است.</p>"));
      return;
    }
    var sum = 0;
    cart.forEach(function (row) {
      var line = el("<div class='line'><div><b></b><div class='muted'></div></div><button type='button' class='tiny'>حذف</button></div>");
      line.querySelector("b").textContent = row.title;
      line.querySelector(".muted").textContent = money(row.price);
      line.querySelector("button").addEventListener("click", function () {
        cart = [];
        draw();
      });
      box.appendChild(line);
      sum += row.price * row.qty;
    });
    var baseLine = el("<div class='total'><span>مبلغ پایه</span><span></span></div>");
    baseLine.lastChild.textContent = money(sum);
    box.appendChild(baseLine);
    var cwrap = el("<div class='coupon-box'><label>کد تخفیف<div class='coupon-row'><input name='coupon_code' type='text' dir='ltr' placeholder='مثلاً VIRANET20'><button type='button' class='pri coupon-apply'>اعمال</button></div></label><p class='coupon-msg' hidden></p></div>");
    var cInput = cwrap.querySelector("input");
    var cBtn = cwrap.querySelector("button");
    var cMsg = cwrap.querySelector(".coupon-msg");
    cInput.value = couponDraft;
    cInput.addEventListener("input", function (e) {
      couponDraft = e.target.value;
      if (couponApplied && couponApplied.code !== couponDraft.trim().toUpperCase()) {
        couponApplied = null;
      }
    });
    if (couponApplied && couponApplied.ok) {
      cMsg.hidden = false;
      cMsg.className = "coupon-msg ok";
      cMsg.textContent = "کد " + couponApplied.code + " اعمال شد (" + money(couponApplied.discount_toman) + " تخفیف)";
    }
    cBtn.addEventListener("click", function () {
      var code = cInput.value.trim();
      if (!code) { couponApplied = null; drawCart(); return; }
      var first = cart[0] || {};
      cBtn.disabled = true;
      api("/api/coupon/preview", { code: code, plan_id: first.plan_id || 0, kind: first.kind || "new", amount: sum }).then(function (j) {
        cBtn.disabled = false;
        if (j && j.ok) {
          couponApplied = j;
          couponDraft = j.code;
          drawCart();
        } else {
          couponApplied = null;
          cMsg.hidden = false;
          cMsg.className = "coupon-msg err";
          cMsg.textContent = (j && j.error) ? j.error : "کد تخفیف معتبر نیست.";
        }
      }).catch(function () {
        cBtn.disabled = false;
        cMsg.hidden = false;
        cMsg.className = "coupon-msg err";
        cMsg.textContent = "بررسی کد تخفیف ناموفق بود.";
      });
    });
    box.appendChild(cwrap);
    if (couponApplied && couponApplied.ok && couponApplied.discount_toman > 0) {
      var discLine = el("<div class='total disc'><span>تخفیف</span><span></span></div>");
      discLine.lastChild.textContent = "− " + money(couponApplied.discount_toman);
      box.appendChild(discLine);
      var finalLine = el("<div class='total final'><span>مبلغ نهایی قابل پرداخت</span><span></span></div>");
      finalLine.lastChild.textContent = money(couponApplied.final_toman);
      box.appendChild(finalLine);
    }
    var mail = el("<label>ایمیل<input name='shop_email' type='email' dir='ltr' autocomplete='email' placeholder='name@example.com'></label>");
    mail.querySelector("input").value = emailDraft;
    mail.querySelector("input").addEventListener("input", function (e) { emailDraft = e.target.value; });
    box.appendChild(mail);
    var goBtn = el("<button type='button' class='pri'>ادامه و پرداخت</button>");
    goBtn.disabled = busy || !data.orders_open;
    goBtn.addEventListener("click", checkout);
    box.appendChild(goBtn);
    if (!data.orders_open) box.appendChild(el("<p class='err'>پرداخت الان بسته است.</p>"));
  }

  function askCancel(id) {
    var old = document.getElementById("confirm");
    if (old) old.remove();
    var box = el("<div id='confirm' class='modal' role='dialog' aria-modal='true' aria-label='تأیید لغو سفارش'><div class='ask'><p>این سفارش لغو شود؟</p><div class='row'><button type='button' class='pri'>تأیید لغو</button><button type='button' class='ghost'>انصراف</button></div></div></div>");
    box.querySelector(".pri").addEventListener("click", function () { box.remove(); cancelOrder(id); });
    box.querySelector(".ghost").addEventListener("click", function () { box.remove(); });
    box.addEventListener("click", function (e) { if (e.target === box) box.remove(); });
    document.body.appendChild(box);
    box.querySelector(".ghost").focus();
  }

  function cancelOrder(id) {
    if (busy) return;
    busy = true;
    api("/shop/orders/cancel", { id: id }).then(function (j) {
      busy = false;
      if (!j.ok) { say(j.error || "سفارش لغو نشد", true); draw(); return; }
      data.orders = stamp(j.orders);
      screen = homeScreen();
      say("سفارش لغو شد.", false, true);
      draw();
    }).catch(function () { busy = false; say("ارتباط برقرار نشد", true); draw(); });
  }

  function drawPendingLink(box) {
    if (!pending() || !box) return;
    var open = (data.orders || []).filter(function (o) { return o.status === "pending" || o.status === "processing" || o.status === "paid"; })[0];
    var link = el("<div class='banner pay' role='status'><span>یک فاکتور باز دارید</span><div class='banner-actions'><button type='button' class='pri'>مشاهده فاکتور</button></div></div>");
    if (open && open.status === "pending" && !open.receipt) {
      link.querySelector("span").textContent = "شما یک سفارش پرداخت نشده دارید";
      link.querySelector(".pri").textContent = "تکمیل سفارش";
    }
    link.querySelector(".pri").addEventListener("click", function () { go("bill"); });
    if (open && open.status === "pending") {
      var stop = el("<button type='button' class='ghost'>لغو سفارش</button>");
      stop.addEventListener("click", function () { askCancel(open.id); });
      link.querySelector(".banner-actions").appendChild(stop);
    }
    box.appendChild(link);
  }

  function statusText(order) {
    if (order.status === "done") return "تکمیل شد";
    if ((order.status === "review" || order.status === "processing") && order.receipt) return "در حال تکمیل";
    if (order.status === "review" || order.status === "processing" || order.status === "paid") return "در حال تأیید";
    if (order.status === "pending") return "در انتظار واریز";
    return order.status_fa || order.status || "";
  }

  function billLead(order) {
    if (order.status === "done") return "سفارش شما کامل شد.";
    if ((order.status === "review" || order.status === "processing") && order.receipt) return "رسید ارسال شد. سفارش در حال تکمیل است.";
    if (order.status === "review" || order.status === "processing" || order.status === "paid") return "واریز ثبت شد. سفارش در حال تکمیل است.";
    if (order.status === "pending" && order.receipt) return "رسید ارسال شد. سفارش تا دیده شدن واریز منتظر می‌ماند.";
    if (order.status === "pending" && order.pay_left === 0) return "مهلت واریز تمام شد.";
    if (order.status === "pending") return "مبلغ دقیق فاکتور را به یکی از شماره‌های واریز زیر منتقل کنید.";
    return "";
  }

  function stepOf(order) {
    if (order.status === "done") return 3;
    if (order.status === "processing" || order.status === "review" || order.status === "paid") return 2;
    if (order.status === "pending") return 1;
    return 0;
  }

  function stamp(list) {
    (list || []).forEach(function (o) {
      if (typeof o.pay_left !== "number") return;
      o.pay_end = Date.now() + o.pay_left * 1000;
      o.cancel_end = o.pay_end + o.grace_left * 1000;
    });
    return list || [];
  }

  function addTimer(item, order) {
    if (!order.cancel_end) return;
    if (order.status !== "pending" || order.receipt) return;
    var box = el("<div class='paytimer'><span></span><b dir='ltr'></b></div>");
    var label = box.querySelector("span");
    var clock = box.querySelector("b");
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    function tick() {
      var grace = Date.now() >= order.pay_end;
      // The card is hidden once the pay time ends, so redraw the invoice then.
      if (grace && order.pay_left !== 0 && box.isConnected) { order.pay_left = 0; draw(); return false; }
      var left = Math.max(0, Math.ceil(((grace ? order.cancel_end : order.pay_end) - Date.now()) / 1000));
      label.textContent = grace
        ? (left ? "اگر واریز انجام داده‌اید، رسید را بفرستید تا به مدیر اطلاع داده شود" : "مهلت تمام شد. سفارش لغو می‌شود")
        : "زمان باقیمانده برای واریز و تکمیل سفارش";
      clock.textContent = pad(Math.floor(left / 60)) + ":" + pad(left % 60);
      box.classList.toggle("late", grace);
      return left > 0 || !grace;
    }
    tick();
    var id = setInterval(function () { if (!box.isConnected || !tick()) clearInterval(id); }, 1000);
    item.appendChild(box);
  }

  function drawBill() {
    var box = document.getElementById("stage");
    clear(box);
    var back = el("<button type='button' class='back'>بازگشت</button>");
    back.addEventListener("click", function () { go(homeScreen()); });
    box.appendChild(back);
    box.appendChild(el("<div class='card'><h2>صورتحساب</h2></div>"));
    var orders = data.orders || [];
    var activeOrders = orders.filter(function (order) {
      return order.status !== "done" && order.status !== "rejected" && order.status !== "expired" && order.status !== "cancelled";
    });
    if (activeOrders.length) orders = activeOrders;
    if (!orders.length) box.appendChild(el("<p class='empty'>فاکتوری در این مرورگر نیست.</p>"));
    orders.forEach(function (order) {
      var item = el("<article class='card bill'></article>");
      var steps = el("<div class='steps'></div>");
      ["صدور", "واریز", "بررسی", "تکمیل"].forEach(function (label, index) {
        var bit = el("<span><i></i></span>");
        bit.appendChild(document.createTextNode(label));
        if (index <= stepOf(order)) bit.className = index === stepOf(order) ? "on" : "did";
        steps.appendChild(bit);
      });
      item.appendChild(steps);
      var leadText = billLead(order);
      if (leadText) {
        var lead = el("<p class='billlead'></p>");
        lead.textContent = leadText;
        if (order.status === "done") lead.classList.add("ok");
        item.appendChild(lead);
      }
      var head = el("<div class='row'><h2></h2><span class='pill'></span></div>");
      head.querySelector("h2").textContent = (order.kind === "renew" ? "تمدید " : "خرید ") + (order.plan || "");
      var pill = head.querySelector(".pill");
      pill.textContent = statusText(order);
      if (order.status === "done") pill.classList.add("ok");
      else if (order.status === "processing" || order.status === "review") pill.classList.add("warn");
      item.appendChild(head);
      var rialAmt = Number(order.rial || (Number(order.amount || 0) * 10));
      var baseRial = Number(order.amount || 0) * 10;
      var isUnique = Boolean(order.unique_amount) || (rialAmt > 0 && baseRial > 0 && rialAmt !== baseRial);
      if (order.discount_toman && Number(order.discount_toman) > 0) {
        var dinfo = el("<div class='disc-summary'></div>");
        dinfo.textContent = "مبلغ پایه: " + money(order.base_amount || (Number(order.amount || 0) + Number(order.discount_toman))) + " · تخفیف: " + money(order.discount_toman) + (order.coupon_code ? (" (" + order.coupon_code + ")") : "");
        item.appendChild(dinfo);
      }
      var sum = el("<div class='sumbox'><span>مبلغ قابل واریز</span><b></b><button type='button' class='tiny'>کپی مبلغ</button></div>");
      sum.querySelector("b").textContent = moneyRial(rialAmt);
      sum.querySelector("button").addEventListener("click", function () { copy(String(rialAmt || ""), sum.querySelector("button")); });
      item.appendChild(sum);
      if (isUnique && order.status === "pending") {
        item.appendChild(el("<p class='exact-pay-note'>لطفاً مبلغ را دقیق واریز نمایید</p>"));
      }
      var payNumber = order.pay_number || "";
      if ((order.status === "pending" || order.status === "processing" || order.status === "review") && payNumber && !(order.pay_left === 0)) {
        var pay = el("<div class='bankcard'><span>کارت ویراکارت</span><code></code><button type='button' class='tiny'>کپی شماره کارت</button></div>");
        var digits = String(payNumber).replace(/\D/g, "");
        var code = pay.querySelector("code");
        code.dir = "ltr";
        code.textContent = digits.replace(/(\d{4})(?=\d)/g, "$1 ").trim();
        pay.querySelector("button").addEventListener("click", function () { copy(digits, pay.querySelector("button")); });
        var who = [order.pay_bank, order.pay_holder].filter(Boolean).join(" — ");
        if (who) {
          var whoLine = el("<span class='cardwho'></span>");
          whoLine.textContent = who;
          pay.insertBefore(whoLine, pay.querySelector("button"));
        }
        [["شماره حساب", order.account_number], ["شماره شبا", order.iban]].forEach(function (pair) {
          if (!pair[1]) return;
          var raw = String(pair[1]);
          var transfer = el("<div class='bank-transfer'><span></span><code dir='ltr'></code><button type='button' class='tiny'></button></div>");
          transfer.querySelector("span").textContent = pair[0];
          transfer.querySelector("code").textContent = raw;
          var copyButton = transfer.querySelector("button");
          copyButton.textContent = "کپی " + pair[0];
          copyButton.addEventListener("click", function () { copy(raw, copyButton); });
          pay.appendChild(transfer);
        });
        item.appendChild(pay);
      } else if (order.status === "pending" && order.pay_left !== 0) {
        item.appendChild(el("<p class='muted'>شماره کارت این فاکتور دیگر فعال نیست. برای واریز با پشتیبانی تماس بگیرید.</p>"));
      }
      addTimer(item, order);
      if (order.status === "done" && (order.username || order.password || order.expire_at_jalali)) {
        var creds = el("<div class='creds'></div>");
        [["نام کاربری", order.username], ["رمز عبور", order.password], ["انقضا", order.expire_at_jalali]].forEach(function (pair) {
          if (!pair[1]) return;
          var row = el("<div class='cred'><span></span><code></code><button type='button' class='tiny'>کپی</button></div>");
          row.querySelector("span").textContent = pair[0];
          row.querySelector("code").textContent = pair[1];
          row.querySelector("button").addEventListener("click", function () { copy(String(pair[1]), row.querySelector("button")); });
          creds.appendChild(row);
        });
        item.appendChild(creds);
      } else if (order.username) {
        var note = el("<p class='muted'></p>");
        note.textContent = "نام کاربری: " + order.username;
        item.appendChild(note);
      }
      if (order.status === "pending" || order.status === "review" || order.status === "processing") {
        var shot = el("<div class='receipt'><p class='muted'></p><span class='filelabel'>ارسال عکس رسید (اختیاری)</span><div class='filebox'><span class='filehint'>فایلی انتخاب نشده</span><button type='button' class='pick'>انتخاب فایل</button><input type='file' accept='image/jpeg,image/png,image/webp'></div><button type='button' class='pri'>ارسال رسید</button></div>");
        shot.querySelector("p").textContent = order.receipt
          ? "رسید ارسال شد."
          : "تأیید واریز خودکار انجام می‌شود.";
        var fileInput = shot.querySelector("input");
        var fileHint = shot.querySelector(".filehint");
        function openFile() { fileInput.click(); }
        shot.querySelector(".pick").addEventListener("click", openFile);
        fileHint.addEventListener("click", openFile);
        var kept = receiptFiles[order.id];
        if (kept) {
          fileHint.textContent = kept.name;
          fileHint.classList.add("on");
        }
        fileInput.addEventListener("change", function () {
          var chosen = fileInput.files && fileInput.files[0];
          if (chosen) receiptFiles[order.id] = chosen;
          else delete receiptFiles[order.id];
          var show = receiptFiles[order.id];
          fileHint.textContent = show ? show.name : "فایلی انتخاب نشده";
          fileHint.classList.toggle("on", !!show);
        });
        var sendBtn = shot.querySelector(".pri");
        if (order.receipt) {
          sendBtn.textContent = "ارسال موفق بود";
          sendBtn.disabled = true;
        } else {
          sendBtn.addEventListener("click", function () {
            var file = receiptFiles[order.id] || (fileInput.files && fileInput.files[0]);
            sendReceipt(order.id, file, sendBtn);
          });
        }
        item.appendChild(shot);
      }
      if (order.status === "pending") {
        var stop = el("<button type='button' class='ghost'>لغو سفارش</button>");
        stop.addEventListener("click", function () { askCancel(order.id); });
        item.appendChild(stop);
      }
      box.appendChild(item);
    });
  }

  function sendReceipt(id, file, button) {
    if (busy) return;
    if (!file) { say("اول عکس رسید را انتخاب کنید", true); return; }
    if (file.size > 4000000) { say("عکس باید کمتر از ۴ مگابایت باشد", true); return; }
    var body = new FormData();
    body.append("id", String(id));
    body.append("file", file);
    busy = true;
    var old = button.textContent;
    var outcome = null;
    var revealed = false;
    var counted = false;
    button.disabled = true;
    say("");
    function showResult(ok, orders, error) {
      if (revealed) return;
      revealed = true;
      busy = false;
      say("");
      if (ok) {
        delete receiptFiles[id];
        (orders || data.orders || []).forEach(function (o) {
          if (String(o.id) === String(id)) o.receipt = true;
        });
        if (orders) data.orders = stamp(orders);
        button.disabled = true;
        button.textContent = "ارسال موفق بود";
        draw();
        return;
      }
      button.disabled = false;
      button.textContent = "ارسال ناموفق بود";
      if (error) say(error, true);
    }
    function saved(then) {
      fetch("/shop/orders", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
        var row = (j.orders || []).filter(function (o) { return String(o.id) === String(id); })[0];
        if (row && row.receipt) { showResult(true, j.orders || []); return; }
        then();
      }).catch(then);
    }
    function watch(tries) {
      if (revealed) return;
      button.disabled = true;
      button.textContent = "در حال ارسال";
      var ctrl = typeof AbortController === "function" ? new AbortController() : null;
      var killer = setTimeout(function () { if (ctrl) ctrl.abort(); }, 8000);
      fetch("/shop/orders/receipt-status?id=" + encodeURIComponent(id), {
        credentials: "same-origin",
        signal: ctrl ? ctrl.signal : undefined
      }).then(function (r) {
        return r.json();
      }).then(function (j) {
        clearTimeout(killer);
        if (revealed) return;
        if (j.state === "sent") { showResult(true); return; }
        if (j.state === "failed") {
          saved(function () { showResult(false, null, j.error || "ربات مدیر عکس را قبول نکرد."); });
          return;
        }
        if (tries <= 0) {
          saved(function () { showResult(false, null, "رسید هنوز ثبت نشد. یک بار دیگر بفرستید."); });
          return;
        }
        setTimeout(function () { watch(tries - 1); }, 2000);
      }).catch(function () {
        clearTimeout(killer);
        if (revealed) return;
        if (tries <= 0) {
          saved(function () { showResult(false, null, "وضعیت رسید خوانده نشد."); });
          return;
        }
        setTimeout(function () { watch(tries - 1); }, 2000);
      });
    }
    var ends = Date.now() + 20000;
    function tick() {
      if (revealed) return;
      var left = Math.ceil((ends - Date.now()) / 1000);
      if (left > 0) {
        button.textContent = "در حال ارسال " + fa(left);
        setTimeout(tick, 250);
        return;
      }
      button.textContent = "در حال ارسال";
      counted = true;
      if (outcome && outcome.error) showResult(false, null, outcome.error);
      else watch(30);
    }
    tick();
    fetch("/shop/orders/receipt", {
      method: "POST",
      credentials: "same-origin",
      headers: { "x-shop-csrf": data && data.csrf || "" },
      body: body
    }).then(function (r) {
      return r.json().then(function (j) { j._status = r.status; return j; });
    }).then(function (j) {
      if (!j.ok) outcome = { error: j.error || "رسید فرستاده نشد" };
      else outcome = { waiting: true };
      if (counted && outcome.error) showResult(false, null, outcome.error);
    }).catch(function () {
      outcome = { waiting: true };
    });
  }

  function copy(text, button) {
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(text).then(function () {
      var old = button.textContent;
      button.textContent = "کپی شد";
      setTimeout(function () { button.textContent = old; }, 1200);
    });
  }

  function checkout() {
    if (busy || !cart.length) return;
    var email = emailDraft.trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { say("ایمیل معتبر وارد کنید.", true); return; }
    busy = true;
    draw();
    api("/shop/checkout", { email: email, coupon_code: (couponApplied && couponApplied.code) ? couponApplied.code : couponDraft.trim(), lines: cart.map(function (row) {
      return { kind: row.kind, plan_id: row.plan_id, username: row.username, qty: row.qty };
    }) }).then(function (j) {
      busy = false;
      if (!j.ok) {
        say(j.error || "فاکتور صادر نشد", true);
        if (j.partial) return load("bill");
        draw();
        return;
      }
      cart = [];
      couponDraft = "";
      couponApplied = null;
      data.orders = stamp(j.orders);
      screen = "bill";
      draw();
      say("فاکتور صادر شد. مبلغ را به کارت ویراکارت همین صفحه واریز کنید.");
    }).catch(function () { busy = false; say("ارتباط برقرار نشد", true); draw(); });
  }

  function supportIcon(kind) {
    var paths = {
      telegram: "<path fill='#2aa1d8' d='M20.6 5.2 3.9 11.6c-1.1.4-1.1 1.1-.2 1.4l4.3 1.3 1.7 5.2c.2.6.1.8.7.8.4 0 .6-.2.8-.4l2.4-2.3 5 3.7c.9.5 1.6.2 1.8-.9l3.3-15.5c.3-1.3-.5-1.9-1.3-1.5zM8.7 13.8l8.7-5.3c.4-.3.8-.1.5.2l-7.1 6.4-.3 3.2z'/>",
      whatsapp: "<path fill='#25d366' d='M12 4.2a7.4 7.4 0 0 0-6.4 11.1L4.6 19.4l4.2-1.1A7.4 7.4 0 1 0 12 4.2zm4.3 10.5c-.2.5-1 .9-1.4.9-.4 0-.8.2-2.7-.6-2.3-1-3.7-3.3-3.8-3.5-.1-.2-1-1.3-1-2.5s.6-1.8.8-2c.2-.2.4-.3.6-.3h.4c.1 0 .3 0 .5.4.2.5.6 1.6.7 1.7.1.1.1.3 0 .5-.1.2-.2.3-.3.5l-.4.4c-.1.1-.2.2 0 .4.3.5 1.1 1.7 2.3 2.2.3.1.5.1.7 0l.5-.6c.1-.2.3-.1.5-.1.2.1 1.3.6 1.5.7.2.1.3.2.4.3.1.2 0 .6-.2.9z'/>",
      instagram: "<rect x='5' y='5' width='14' height='14' rx='4' fill='none' stroke='#e1306c' stroke-width='1.7'/><circle cx='12' cy='12' r='3.2' fill='none' stroke='#e1306c' stroke-width='1.7'/><circle cx='16.4' cy='7.6' r='.8' fill='#e1306c'/>",
      bale: "<circle cx='12' cy='12' r='8' fill='#4c6ef5'/><path fill='#fff' d='M9.2 8.2h3.2a2.6 2.6 0 0 1 0 5.2H11v2.4H9.2zm1.8 1.5v2.2h1.2a1.1 1.1 0 0 0 0-2.2z'/>",
      rubika: "<path fill='#7c4dff' d='M12 4.2 19 8.2v7.6L12 19.8 5 15.8V8.2z'/><path fill='#fff' d='M12 8.2 15.2 12 12 15.8 8.8 12z'/>",
      eitaa: "<path fill='#ef6c00' d='M6 7.2h12a2 2 0 0 1 2 2v5.2a2 2 0 0 1-2 2H11l-3.2 2.4V16.4H6a2 2 0 0 1-2-2V9.2a2 2 0 0 1 2-2z'/>",
      soroush: "<path fill='#00897b' d='M5 15.5c2.2-3.4 4.2-5.2 7-5.2 1.6 0 2.4.8 3.6.8 1.8 0 3.2-2.2 3.4-2.5' fill='none' stroke='#00897b' stroke-width='1.8' stroke-linecap='round'/><path d='M5 11.2c2.2-3.2 4.4-4.8 7-4.8 1.5 0 2.3.7 3.4.7 1.6 0 2.8-1.8 3.2-2.2' fill='none' stroke='#00897b' stroke-width='1.8' stroke-linecap='round'/>"
    };
    return "<svg viewBox='0 0 24 24' aria-hidden='true'>" + (paths[kind] || "<circle cx='12' cy='12' r='7' fill='none' stroke='currentColor' stroke-width='1.7'/><path d='M10 12h4M12 10v4' stroke='currentColor' stroke-width='1.6' stroke-linecap='round'/>") + "</svg>";
  }
  function drawSupport() {
    var sup = document.getElementById("support");
    clear(sup);
    var links = (data.support_links || []).filter(function (row) { return row && /^https:\/\//.test(row.url || ""); });
    if (!links.length) { sup.hidden = true; return; }
    sup.hidden = false;
    var btn = el("<button type='button' class='suplink' aria-expanded='false'>پشتیبانی</button>");
    var menu = el("<div class='supmenu' hidden></div>");
    links.forEach(function (row) {
      var a = document.createElement("a");
      a.href = row.url;
      a.target = "_blank";
      a.rel = "noopener";
      a.insertAdjacentHTML("beforeend", supportIcon(row.kind));
      var name = document.createElement("span");
      name.textContent = row.label || "پشتیبانی";
      a.appendChild(name);
      menu.appendChild(a);
    });
    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      var open = menu.hidden;
      menu.hidden = !open;
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    menu.addEventListener("click", function (e) { e.stopPropagation(); });
    if (!sup.dataset.bound) {
      sup.dataset.bound = "1";
      document.addEventListener("click", function () {
        var openMenu = sup.querySelector(".supmenu");
        var openBtn = sup.querySelector("button.suplink");
        if (openMenu) openMenu.hidden = true;
        if (openBtn) openBtn.setAttribute("aria-expanded", "false");
      });
    }
    sup.appendChild(btn);
    sup.appendChild(menu);
  }

  function draw() {
    if (!data) return;
    document.getElementById("brand").textContent = data.app_name || "ویرانت";
    document.title = "پنل کاربری | " + (data.app_name || "ویرانت");
    document.body.dataset.screen = screen;
    document.body.classList.toggle("is-expired", !!(account() && account().expired));
    syncLogout();
    syncRenewBar(screen === "panel" || screen === "renew" ? account() : null);
    drawSupport();
    if (screen === "buy") drawBuy();
    else if (screen === "bill") drawBill();
    else if (screen === "panel" || screen === "renew") drawPanel();
    else drawHome();
  }

  function load(next) {
    return fetch("/shop/data", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      data = j;
      stamp(data.orders);
      if (next) screen = next;
      else if (!booted) screen = account() ? "panel" : "home";
      booted = true;
      if ((screen === "panel" || screen === "renew") && !account()) screen = "home";
      if (screen === "home" && account()) screen = "panel";
      draw();
    });
  }

  window.addEventListener("pagehide", function () {
    var user = account();
    var token = data && data.cfg_token;
    if (user && token && navigator.sendBeacon) {
      navigator.sendBeacon("/shop/bye/" + encodeURIComponent(token));
    }
  });

  var notice = document.getElementById("notice");
  if (notice && !notice.hasAttribute("aria-live")) notice.setAttribute("aria-live", "polite");
  load();
  setInterval(function () {
    if (!data || screen !== "bill" || !pending()) return;
    var before = (data.orders || []).map(function (o) { return o.id + ":" + o.status + ":" + (o.receipt ? 1 : 0) + ":" + [o.pay_number, o.pay_holder, o.pay_bank, o.account_number, o.iban].map(function (v) { return encodeURIComponent(v || ""); }).join("|"); }).join(",");
    fetch("/shop/orders", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      if (!j.ok || screen !== "bill") return;
      data.orders = stamp(j.orders);
      if (busy) return;
      var after = data.orders.map(function (o) { return o.id + ":" + o.status + ":" + (o.receipt ? 1 : 0) + ":" + [o.pay_number, o.pay_holder, o.pay_bank, o.account_number, o.iban].map(function (v) { return encodeURIComponent(v || ""); }).join("|"); }).join(",");
      if (after === before) return;
      var ids = data.orders.map(function (o) { return o.id + ":"; });
      if (before && before.split(",").some(function (b) { return !ids.some(function (i) { return b.indexOf(i) === 0; }); })) say("سفارش بسته شد. اگر مبلغی واریز کرده‌اید با پشتیبانی تماس بگیرید.", true);
      if (data.orders.some(function (o) { return o.status === "done"; })) {
        say("پرداخت تأیید شد.", false, true);
        load(screen);
        return;
      }
      draw();
    }).catch(function () {});
  }, 5000);
})();
