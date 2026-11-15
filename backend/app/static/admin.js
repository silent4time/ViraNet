(function () {
  var meta = document.querySelector('meta[name="csrf"]');
  var csrf = meta ? meta.content : "";
  function tokenCookie(name, value) {
    var secure = location.protocol === "https:" ? "; Secure" : "";
    document.cookie = name + "=" + value + "; Path=/; Max-Age=31536000; SameSite=Lax" + secure;
  }
  function setTheme(dark) {
    document.documentElement.classList.toggle("dark", dark);
    tokenCookie("vira-theme", dark ? "dark" : "light");
  }
  document.querySelectorAll("[data-theme]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      setTheme(!document.documentElement.classList.contains("dark"));
    });
  });
  window.viraToast = function (text) {
    var el = document.getElementById("toast");
    if (!el) return;
    el.textContent = text;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.classList.remove("show"); }, 1600);
  };
  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (!(form instanceof HTMLFormElement)) return;
    var ask = form.getAttribute("data-confirm");
    if (ask && !window.confirm(ask)) { ev.preventDefault(); return; }
    ev.preventDefault();
    fetch(form.action, {
      method: "POST",
      body: new FormData(form),
      credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf },
      redirect: "follow"
    }).then(function (r) { location.href = r.url; }).catch(function () { viraToast("ارسال نشد"); });
  }, true);
  function post(url, body) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().then(function (d) {
        if (!r.ok || d.ok === false) throw new Error(d.error || "ذخیره نشد");
        return d;
      });
    });
  }
  function flip(btn, on) {
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
    var card = btn.closest(".plan");
    if (card && btn.classList.contains("enabled")) card.classList.toggle("on", on);
  }
  var sales = document.getElementById("sales");
  if (!sales) return;
  sales.addEventListener("click", function () {
    var next = sales.getAttribute("aria-pressed") !== "true";
    flip(sales, next);
    var label = document.getElementById("sale-text");
    if (label) label.textContent = next ? "روشن" : "خاموش";
    post("/admin/api/sales", { on: next }).then(function () {
      viraToast(next ? "خرید روشن شد" : "خرید خاموش شد");
    }).catch(function (e) {
      flip(sales, !next);
      if (label) label.textContent = !next ? "روشن" : "خاموش";
      viraToast(e.message);
    });
  });
  function payload(article) {
    return {
      product_id: article.dataset.id,
      title: article.querySelector(".title").value,
      sell_toman: article.querySelector(".sell").value,
      renew_toman: article.querySelector(".renew").value,
      enabled: article.querySelector(".enabled").classList.contains("on"),
      kind: (article.querySelector(".seg button.on") || {}).dataset ? article.querySelector(".seg button.on").dataset.kind : "both"
    };
  }
  var timers = {};
  document.querySelectorAll(".plan[data-id]").forEach(function (article) {
    article.querySelector(".enabled").addEventListener("click", function () {
      var btn = this;
      var next = !btn.classList.contains("on");
      flip(btn, next);
      post("/admin/api/offer", payload(article)).then(function () {
        viraToast(next ? "در برنامه دیده می‌شود" : "از برنامه پنهان شد");
      }).catch(function (e) { flip(btn, !next); viraToast(e.message); });
    });
    article.querySelectorAll(".seg button").forEach(function (b) {
      b.addEventListener("click", function () {
        var prev = article.querySelector(".seg button.on");
        article.querySelectorAll(".seg button").forEach(function (x) { x.classList.remove("on"); });
        b.classList.add("on");
        post("/admin/api/offer", payload(article)).then(function () {
          viraToast("نوع پلن عوض شد");
        }).catch(function (e) {
          article.querySelectorAll(".seg button").forEach(function (x) { x.classList.remove("on"); });
          if (prev) prev.classList.add("on");
          viraToast(e.message);
        });
      });
    });
    article.querySelectorAll("input").forEach(function (input) {
      input.addEventListener("input", function () {
        clearTimeout(timers[article.dataset.id]);
        timers[article.dataset.id] = setTimeout(function () {
          post("/admin/api/offer", payload(article)).then(function () { viraToast("ذخیره شد"); }).catch(function (e) { viraToast(e.message); });
        }, 350);
      });
    });
  });
  var kind = "both";
  var nk = document.getElementById("new-kind");
  if (nk) nk.querySelectorAll("button").forEach(function (b) {
    b.addEventListener("click", function () {
      kind = b.dataset.kind;
      nk.querySelectorAll("button").forEach(function (x) { x.classList.remove("on"); });
      b.classList.add("on");
    });
  });
  var add = document.getElementById("add-plan");
  if (add) add.addEventListener("click", function () {
    post("/admin/api/offer/new", {
      product_id: document.getElementById("new-id").value,
      title: document.getElementById("new-title").value,
      sell_toman: document.getElementById("new-sell").value,
      renew_toman: document.getElementById("new-renew").value,
      kind: kind
    }).then(function () { location.reload(); }).catch(function (e) { viraToast(e.message); });
  });
  var method = document.getElementById("card-method");
  if (method) method.addEventListener("click", function () {
    var next = method.getAttribute("aria-pressed") !== "true";
    flip(method, next);
    var label = document.getElementById("card-text");
    if (label) label.textContent = next ? "روشن" : "خاموش";
    post("/admin/api/method", { card: next }).then(function () {
      viraToast(next ? "کارت روشن شد" : "کارت خاموش شد");
    }).catch(function (e) { flip(method, !next); if (label) label.textContent = !next ? "روشن" : "خاموش"; viraToast(e.message); });
  });
  document.querySelectorAll(".card-row").forEach(function (row) {
    var t;
    row.querySelectorAll("input").forEach(function (input) {
      input.addEventListener("input", function () {
        clearTimeout(t);
        t = setTimeout(function () {
          post("/admin/api/card", {
            previous: row.dataset.previous,
            number: row.querySelector(".card-number").value,
            holder: row.querySelector(".card-holder").value,
            bank: row.querySelector(".card-bank").value
          }).then(function () {
            row.dataset.previous = row.querySelector(".card-number").value;
            viraToast("کارت ذخیره شد");
          }).catch(function (e) { viraToast(e.message); });
        }, 350);
      });
    });
  });
  var addCard = document.getElementById("add-card");
  if (addCard) addCard.addEventListener("click", function () {
    post("/admin/api/card", {
      number: document.getElementById("add-number").value,
      holder: document.getElementById("add-holder").value,
      bank: document.getElementById("add-bank").value
    }).then(function () { location.reload(); }).catch(function (e) { viraToast(e.message); });
  });
})();
