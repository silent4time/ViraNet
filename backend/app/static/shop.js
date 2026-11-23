(function () {
  var data = null;
  var cart = [];
  var screen = "home";
  var booted = false;
  var busy = false;
  var emailDraft = "";

  function fa(n) {
    return String(n).replace(/\d/g, function (d) { return "۰۱۲۳۴۵۶۷۸۹"[d]; });
  }
  function money(n) {
    var s = String(Math.round(Number(n) || 0));
    return fa(s.replace(/\B(?=(\d{3})+(?!\d))/g, "٬")) + " تومان";
  }
  function el(html) {
    var t = document.createElement("template");
    t.innerHTML = html.trim();
    return t.content.firstChild;
  }
  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }
  function say(text, bad) {
    var box = document.getElementById("notice");
    if (!text) { box.hidden = true; box.textContent = ""; return; }
    box.hidden = false;
    box.textContent = text;
    box.className = bad ? "notice err" : "notice";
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
      return o.status === "pending" || o.status === "processing" || o.status === "paid";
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
    var form = el("<form class='card form gate'><h2>ورود به پنل کاربری</h2><p class='muted'>برای مشاهده مشخصات اکانت، لینک‌های نرم‌افزار و کانفیگ‌های آماده وارد شوید.</p><label>نام کاربری<input name='username' autocomplete='username' dir='ltr' required></label><label>رمز عبور<input name='password' type='password' autocomplete='current-password' dir='ltr' required></label><button class='pri' type='submit'>ورود</button><button class='ghost' type='button'>خرید جدید</button><p class='err' hidden></p></form>");
    form.querySelector(".ghost").addEventListener("click", openBuy);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var err = form.querySelector(".err");
      err.hidden = true;
      var button = form.querySelector(".pri");
      button.disabled = true;
      api("/shop/login", { username: form.username.value, password: form.password.value }).then(function (j) {
        button.disabled = false;
        if (!j.ok) { err.hidden = false; err.textContent = j.error || "ورود انجام نشد"; return; }
        return load("panel");
      }).catch(function () { button.disabled = false; err.hidden = false; err.textContent = "ارتباط برقرار نشد"; });
    });
    box.appendChild(form);
    drawPendingLink(box);
  }

  function fact(label, value) {
    var row = el("<div><span></span><b></b></div>");
    row.querySelector("span").textContent = label;
    row.querySelector("b").textContent = value;
    return row;
  }

  function drawPanel() {
    var box = document.getElementById("stage");
    clear(box);
    var user = account();
    if (!user) { drawHome(); return; }

    var card = el("<article class='card account gate'><div class='row'><h2>پنل کاربری</h2><button type='button' class='tiny'>خروج</button></div><div class='facts'></div></article>");
    var facts = card.querySelector(".facts");
    facts.appendChild(fact("نام کاربری", user.username));
    if (user.product) facts.appendChild(fact("سرویس", user.product));
    if (user.expire_at_jalali) facts.appendChild(fact("انقضا", user.expire_at_jalali));
    if (user.remaining_days !== null && user.remaining_days !== undefined && user.remaining_days !== "") {
      facts.appendChild(fact("روز مانده", fa(user.remaining_days)));
    }
    facts.appendChild(fact("وضعیت", user.expired ? "منقضی" : (user.status || "فعال")));
    card.querySelector(".tiny").addEventListener("click", function () {
      api("/shop/logout", { username: user.username }).then(function () { cart = []; load("home"); });
    });
    box.appendChild(card);

    var soft = el("<section class='card'><h2>نرم‌افزارها</h2><div class='soft-links'></div></section>");
    var links = soft.querySelector(".soft-links");
    if (data.app_download) {
      var dl = el("<a class='ghost dl' target='_blank' rel='noopener'></a>");
      dl.href = data.app_download;
      dl.textContent = data.app_version ? ("دانلود ویرانت " + fa(data.app_version)) : "دانلود نرم‌افزار ویرانت";
      links.appendChild(dl);
    }
    var ovpnLinks = data.openvpn_links || [
      {label: "OpenVPN ویندوز/مک", url: "https://openvpn.net/client/"},
      {label: "OpenVPN اندروید", url: "https://play.google.com/store/apps/details?id=net.openvpn.openvpn"},
      {label: "OpenVPN آیفون", url: "https://apps.apple.com/us/app/openvpn-connect/id590379981"},
      {label: "OpenVPN لینوکس", url: "https://openvpn.net/connect-docs/linux-clients/"}
    ];
    ovpnLinks.forEach(function (item) {
      var a = el("<a class='ghost dl' target='_blank' rel='noopener'></a>");
      a.href = item.url;
      a.textContent = item.label;
      links.appendChild(a);
    });
    box.appendChild(soft);

    var configs = el("<section class='card'><h2>کانفیگ‌های آماده</h2><p class='muted'>این لینک‌ها فقط تا زمان باز بودن این صفحه یا خروج معتبر هستند و با بستن صفحه پاک می‌شوند. یوزر و پسورد داخل خود کانفیگ قرار دارد.</p><div class='config-links'></div></section>");
    var cbox = configs.querySelector(".config-links");
    var servers = data.user_servers || ["s1", "s2", "s3", "s4", "s5", "s6", "s7"];
    servers.forEach(function (slug) {
      var a = el("<a class='ghost dl' target='_blank' rel='noopener'></a>");
      a.href = "/shop/config/" + slug + ".ovpn";
      a.textContent = "دانلود کانفیگ " + slug.toUpperCase();
      cbox.appendChild(a);
    });
    box.appendChild(configs);

    var renewCard = el("<section class='card'><h2>تمدید اکانت</h2><p class='muted'></p><button type='button' class='pri'>تمدید</button><button type='button' class='ghost'>خرید جدید</button></section>");
    var note = renewCard.querySelector(".muted");
    note.textContent = user.renew_plan_id ? (user.renew_title + " — " + money(user.renew_price)) : "پلن قابل تمدید برای این اکانت پیدا نشد.";
    var mail = el("<label>ایمیل<input name='shop_email' type='email' dir='ltr' autocomplete='email' placeholder='name@example.com'></label>");
    mail.querySelector("input").value = emailDraft;
    mail.querySelector("input").addEventListener("input", function (e) { emailDraft = e.target.value; });
    var renew = renewCard.querySelector(".pri");
    renewCard.insertBefore(mail, renew);
    renew.disabled = !user.renew_plan_id || busy || !data.orders_open;
    renew.addEventListener("click", function () { renewNow(user); });
    renewCard.querySelector(".ghost").addEventListener("click", openBuy);
    box.appendChild(renewCard);

    if (!data.orders_open) box.appendChild(el("<p class='err gate'>پرداخت الان بسته است.</p>"));
    drawPendingLink(box);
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
    var total = el("<div class='total'><span>جمع قیمت پلن‌ها</span><span></span></div>");
    total.lastChild.textContent = money(sum);
    box.appendChild(total);
    var mail = el("<label>ایمیل<input name='shop_email' type='email' dir='ltr' autocomplete='email' placeholder='name@example.com'></label>");
    mail.querySelector("input").value = emailDraft;
    mail.querySelector("input").addEventListener("input", function (e) { emailDraft = e.target.value; });
    box.appendChild(mail);
    box.appendChild(el("<p class='muted'>بعد از تأیید پرداخت، مشخصات اکانت به همین ایمیل هم فرستاده می‌شود. رمز ورود به این صفحه ایمیل نمی‌شود.</p>"));
    var goBtn = el("<button type='button' class='pri'>تأیید و صدور فاکتور</button>");
    goBtn.disabled = busy || !data.orders_open;
    goBtn.addEventListener("click", checkout);
    box.appendChild(goBtn);
    if (!data.orders_open) box.appendChild(el("<p class='err'>پرداخت الان بسته است.</p>"));
  }

  function drawPendingLink(box) {
    if (!pending()) return;
    var link = el("<button type='button' class='back'>فاکتور باز را ببینید</button>");
    link.addEventListener("click", function () { go("bill"); });
    box.appendChild(link);
  }

  function statusText(order) {
    if (order.status === "done") return "انجام شد";
    if (order.status === "pending") return "در انتظار واریز دقیق";
    return order.status_fa || order.status || "";
  }

  function drawBill() {
    var box = document.getElementById("stage");
    clear(box);
    var back = el("<button type='button' class='back'>بازگشت</button>");
    back.addEventListener("click", function () { go(homeScreen()); });
    box.appendChild(back);
    box.appendChild(el("<div class='card'><h2>صورتحساب</h2><p class='muted'>دقیقاً مبلغ هر ردیف را جداگانه کارت‌به‌کارت کنید. با رسیدن پیامک بانک، همان اکانت ساخته یا تمدید می‌شود.</p></div>"));
    if (data.card_number) {
      var card = el("<div class='card'><div class='pay'><span>شماره کارت</span><code></code><button type='button' class='tiny'>کپی</button></div><p class='muted'></p></div>");
      card.querySelector("code").textContent = data.card_number;
      card.querySelector("p").textContent = [data.card_bank, data.card_holder].filter(Boolean).join(" — ");
      card.querySelector("button").addEventListener("click", function () { copy(data.card_number, card.querySelector("button")); });
      box.appendChild(card);
    }
    var orders = data.orders || [];
    if (!orders.length) box.appendChild(el("<p class='empty'>فاکتوری در این مرورگر نیست.</p>"));
    orders.forEach(function (order) {
      var item = el("<article class='card bill'><div class='row'><h2></h2><span class='pill'></span></div><p class='pay'><span>مبلغ دقیق</span> <code></code> <button type='button' class='tiny'>کپی مبلغ</button></p><p class='muted'></p></article>");
      item.querySelector("h2").textContent = (order.kind === "renew" ? "تمدید " : "خرید ") + (order.plan || "");
      item.querySelector(".pill").textContent = statusText(order);
      item.querySelector("code").textContent = money(order.amount);
      item.querySelector("button").addEventListener("click", function () { copy(String(order.amount || ""), item.querySelector("button")); });
      var bits = [];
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
        item.querySelector(".muted").hidden = true;
      } else {
        if (order.username) bits.push("نام کاربری: " + order.username);
        item.querySelector(".muted").textContent = bits.join(" — ");
      }
      box.appendChild(item);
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
    api("/shop/checkout", { email: email, lines: cart.map(function (row) {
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
      data.orders = j.orders || [];
      screen = "bill";
      draw();
      say("فاکتور صادر شد. مبلغ دقیق هر ردیف را واریز کنید.");
    }).catch(function () { busy = false; say("ارتباط برقرار نشد", true); draw(); });
  }

  function drawSupport() {
    var sup = document.getElementById("support");
    clear(sup);
    var links = (data.support_links || []).filter(function (row) { return row && /^https:\/\//.test(row.url || ""); });
    var note = (data.support_text || "").trim();
    if (!links.length && !note) { sup.hidden = true; return; }
    sup.hidden = false;
    if (links.length === 1 && !note) {
      var one = document.createElement("a");
      one.className = "suplink";
      one.href = links[0].url;
      one.target = "_blank";
      one.rel = "noopener";
      one.textContent = links[0].label || "پشتیبانی";
      sup.appendChild(one);
      return;
    }
    var btn = el("<button type='button' class='suplink' aria-expanded='false'>پشتیبانی</button>");
    var menu = el("<div class='supmenu' hidden></div>");
    if (note && !/^https?:\/\//.test(note)) {
      var p = el("<p class='muted'></p>");
      p.textContent = note;
      menu.appendChild(p);
    }
    links.forEach(function (row) {
      var a = document.createElement("a");
      a.href = row.url;
      a.target = "_blank";
      a.rel = "noopener";
      a.textContent = row.label || "پشتیبانی";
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
    drawSupport();
    if (screen === "buy") drawBuy();
    else if (screen === "bill") drawBill();
    else if (screen === "panel" || screen === "renew") drawPanel();
    else drawHome();
  }

  function load(next) {
    return fetch("/shop/data", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      data = j;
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
    if (user && navigator.sendBeacon) {
      navigator.sendBeacon("/shop/logout", JSON.stringify({ username: user.username }));
    }
  });

  load();
  setInterval(function () {
    if (!data || screen !== "bill" || !pending()) return;
    fetch("/shop/orders", { credentials: "same-origin" }).then(function (r) { return r.json(); }).then(function (j) {
      if (!j.ok) return;
      data.orders = j.orders || [];
      drawBill();
    }).catch(function () {});
  }, 5000);
})();
