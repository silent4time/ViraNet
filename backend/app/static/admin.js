(function () {
  var meta = document.querySelector('meta[name="csrf"]');
  var csrf = meta ? meta.content : "";
  var pageGen = 0;
  var navGen = 0;
  var autoGen = 0;
  var autoCtl = null;
  var refreshHold = 0;
  var pollT = 0;
  var holdT = 0;
  var hoverT = 0;
  var holdBtn = null;
  var skipClick = false;
  var openAsk = null;

  function tokenCookie(name, value) {
    var secure = location.protocol === "https:" ? "; Secure" : "";
    document.cookie = name + "=" + value + "; Path=/; Max-Age=31536000; SameSite=Lax" + secure;
  }
  document.querySelectorAll("[data-theme]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var dark = !document.documentElement.classList.contains("dark");
      document.documentElement.classList.toggle("dark", dark);
      tokenCookie("vira-theme", dark ? "dark" : "light");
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

  function closeTip() {
    if (!openAsk) return;
    var tip = openAsk.querySelector(".tip");
    var btn = openAsk.querySelector(".hlp");
    if (tip) tip.hidden = true;
    if (btn) btn.setAttribute("aria-expanded", "false");
    openAsk.classList.remove("open");
    openAsk = null;
  }
  function placeTip(ask) {
    var btn = ask.querySelector(".hlp");
    var tip = ask.querySelector(".tip");
    if (!btn || !tip) return;
    tip.hidden = false;
    var box = btn.getBoundingClientRect();
    var width = Math.min(320, window.innerWidth - 16);
    tip.style.width = width + "px";
    var left = box.left + box.width / 2 - width / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - width - 8));
    var top = box.bottom + 8;
    tip.style.left = left + "px";
    tip.style.top = top + "px";
    var height = tip.offsetHeight;
    if (top + height > window.innerHeight - 8) {
      tip.style.top = Math.max(8, box.top - height - 8) + "px";
    }
  }
  function openTip(ask) {
    if (openAsk && openAsk !== ask) closeTip();
    openAsk = ask;
    var btn = ask.querySelector(".hlp");
    if (btn) btn.setAttribute("aria-expanded", "true");
    ask.classList.add("open");
    placeTip(ask);
  }
  function moveTip() { if (openAsk) placeTip(openAsk); }
  window.addEventListener("resize", moveTip);
  window.addEventListener("scroll", moveTip, true);

  function releaseHold() {
    refreshHold = Math.max(0, refreshHold - 1);
  }
  function stopAuto() {
    autoGen += 1;
    var ctl = autoCtl;
    autoCtl = null;
    if (ctl) ctl.abort();
  }
  function post(url, body) {
    refreshHold += 1;
    stopAuto();
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().then(function (d) {
        if (!r.ok || d.ok === false) throw new Error((d && d.error) || "ذخیره نشد");
        return d;
      });
    }).then(function (d) {
      releaseHold();
      return d;
    }, function (err) {
      releaseHold();
      throw err;
    });
  }
  function flip(btn, on) {
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
    var card = btn.closest(".plan");
    if (card && btn.classList.contains("enabled")) card.classList.toggle("on", on);
  }
  function payload(article) {
    var kindBtn = article.querySelector(".seg button.on");
    return {
      product_id: article.dataset.id,
      title: article.querySelector(".title").value,
      sell_toman: article.querySelector(".sell").value,
      renew_toman: article.querySelector(".renew").value,
      enabled: article.querySelector(".enabled").classList.contains("on"),
      kind: kindBtn ? kindBtn.dataset.kind : "both"
    };
  }
  function markNav(url) {
    var path = new URL(url, location.href).pathname;
    document.querySelectorAll(".side nav a, .bar nav a").forEach(function (a) {
      var p = new URL(a.getAttribute("href"), location.href).pathname;
      a.classList.toggle("on", p === path);
    });
  }
  function setNav(open) {
    document.body.classList.toggle("nav-open", open);
    var btn = document.querySelector(".menubtn");
    var scrim = document.querySelector(".scrim");
    if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (scrim) {
      if (open) scrim.removeAttribute("hidden");
      else scrim.setAttribute("hidden", "");
    }
  }
  function patchUpdate(html) {
    var doc = new DOMParser().parseFromString(html, "text/html");
    if (!doc.querySelector("[data-update-wait]")) return false;
    var fs = doc.getElementById("upd-step");
    var ls = document.getElementById("upd-step");
    if (fs && ls && !(window.__updLeft === 0)) ls.textContent = fs.textContent;
    var fbar = doc.querySelector(".updbar > span");
    var lbar = document.querySelector(".updbar > span");
    if (fbar && lbar) {
      var server = parseFloat(fbar.style.width) || 12;
      var elapsed = 90 - (window.__updLeft == null ? 90 : window.__updLeft);
      var grown = Math.min(95, Math.max(server, 12 + elapsed));
      lbar.style.width = (server >= 100 ? 100 : grown) + "%";
      var bar = lbar.parentNode;
      if (bar) bar.setAttribute("aria-valuenow", String(Math.round(server >= 100 ? 100 : grown)));
    }
    var fline = doc.querySelector(".upd .status");
    var lline = document.querySelector(".upd .status");
    if (fline && lline) lline.textContent = fline.textContent;
    return true;
  }
  function selectDirty(el) {
    var sawDefault = false;
    var i;
    for (i = 0; i < el.options.length; i++) {
      if (!el.options[i].defaultSelected) continue;
      sawDefault = true;
      if (el.options[i].selected) return false;
    }
    if (!sawDefault) return el.selectedIndex > 0;
    return true;
  }
  function fieldDirty(el) {
    var type;
    if (!el || el.disabled || el.readOnly || el.id === "user-size") return false;
    type = (el.type || "").toLowerCase();
    if (el.tagName === "INPUT") {
      if (type === "hidden" || type === "button" || type === "submit" || type === "reset" || type === "file" || type === "image") return false;
      if (type === "checkbox" || type === "radio") return el.checked !== el.defaultChecked;
      return el.value !== el.defaultValue;
    }
    if (el.tagName === "TEXTAREA") return el.value !== el.defaultValue;
    if (el.tagName === "SELECT") return selectDirty(el);
    return false;
  }
  function adminBusy() {
    var active, nodes, i, pageEl, m;
    if (openAsk || refreshHold > 0 || document.querySelector("form[data-busy='1']")) return true;
    if (document.querySelector(".cardbox .save-row:not([hidden])")) return true;
    active = document.activeElement;
    if (active && active.closest && active.closest("#content input, #content textarea, #content select")) return true;
    nodes = document.querySelectorAll("#content input, #content textarea, #content select");
    for (i = 0; i < nodes.length; i++) if (fieldDirty(nodes[i])) return true;
    if (document.querySelector("#users th[data-dir]")) return true;
    pageEl = document.getElementById("user-page");
    if (pageEl) {
      m = /^\s*(\d+)/.exec(pageEl.textContent || "");
      if (m && parseInt(m[1], 10) > 1) return true;
    }
    return false;
  }
  function backgroundBlocked() {
    return !!document.querySelector("[data-update-wait]") || adminBusy();
  }
  function keepPolling() {
    if (refreshHold > 0 || !document.querySelector("[data-poll]")) return;
    armPoll();
  }
  function armPoll() {
    clearTimeout(pollT);
    if (document.querySelector("[data-update-wait]")) return;
    var node = document.querySelector("[data-poll]");
    if (!node) return;
    var wait = Math.max(2, parseInt(node.getAttribute("data-poll"), 10) || 4) * 1000;
    pollT = setTimeout(function () {
      if (backgroundBlocked()) { keepPolling(); return; }
      softLoad(location.pathname + location.search, false, true);
    }, wait);
  }
  var statusT = 0;
  function armStatusRefresh() {
    clearInterval(statusT);
    statusT = setInterval(function () {
      if (document.hidden || backgroundBlocked()) return;
      softLoad(location.pathname + location.search, false, true);
    }, 60000);
  }
  var saleRev = "";
  var saleWatchT = 0;
  function shownSaleRev() {
    var el = document.getElementById("sale-rev");
    return el ? (el.getAttribute("data-rev") || "") : "";
  }
  function checkSale() {
    if (document.hidden || !document.querySelector(".app") || backgroundBlocked()) return;
    fetch("/admin/api/sale-rev", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Accept": "application/json" }
    }).then(function (r) {
      if (document.hidden || backgroundBlocked()) return;
      if (new URL(r.url, location.href).pathname === "/admin/login") { location.href = r.url; return; }
      var ct = r.headers.get("content-type") || "";
      if (ct.indexOf("json") < 0) return;
      return r.json();
    }).then(function (d) {
      if (!d || typeof d.rev !== "string") return;
      if (d.rev === saleRev) return;
      if (document.hidden || backgroundBlocked() || autoCtl) return;
      softLoad(location.pathname + location.search, false, true);
    }).catch(function () {});
  }
  function armSaleWatch() {
    clearInterval(saleWatchT);
    saleWatchT = setInterval(checkSale, 3000);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) checkSale();
    });
  }
  function swap(html, url, keep) {
    var doc = new DOMParser().parseFromString(html, "text/html");
    var path = new URL(url, location.href).pathname;
    var wasWaiting, next, cur, freshPills, livePills, i, here;
    if (path === "/admin/login") {
      location.href = url;
      return false;
    }
    next = doc.querySelector("#content");
    cur = document.getElementById("content");
    if (!doc.querySelector(".app") || !next || !cur) return false;
    wasWaiting = !!document.querySelector("[data-poll]");
    pageGen += 1;
    closeTip();
    cur.innerHTML = next.innerHTML;
    freshPills = doc.querySelectorAll(".pill.sess");
    livePills = document.querySelectorAll(".pill.sess");
    for (i = 0; i < livePills.length && i < freshPills.length; i++) {
      livePills[i].className = freshPills[i].className;
      livePills[i].textContent = freshPills[i].textContent;
    }
    if (doc.title) document.title = doc.title;
    markNav(url);
    armPoll();
    if (!keep) window.scrollTo(0, 0);
    else if (wasWaiting && !document.querySelector("[data-poll]")) {
      here = document.getElementById("manual-sale");
      if (here && here.scrollIntoView) here.scrollIntoView();
    }
    initUsers();
    initStore();
    initManual();
    armUpdateWait();
    saleRev = shownSaleRev();
    return true;
  }
  function softLoad(url, push, auto) {
    var ctl = null;
    var seq;
    var myAuto = 0;
    var applied = false;
    var silent;
    if (auto && (autoCtl || backgroundBlocked())) {
      if (backgroundBlocked()) keepPolling();
      return Promise.resolve();
    }
    if (auto) {
      myAuto = autoGen += 1;
      seq = navGen;
      ctl = new AbortController();
      autoCtl = ctl;
    } else {
      stopAuto();
      seq = navGen += 1;
    }
    silent = !!auto || (!push && !!document.querySelector("[data-update-wait]"));
    if (!silent) document.documentElement.classList.add("busy");
    return fetch(url, {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Accept": "text/html" },
      signal: ctl ? ctl.signal : undefined
    }).then(function (r) {
      if (auto) {
        if (myAuto !== autoGen || seq !== navGen || backgroundBlocked()) return;
      } else if (seq !== navGen) return;
      if (new URL(r.url, location.href).pathname === "/admin/login") {
        if (!(auto && backgroundBlocked())) location.href = r.url;
        return;
      }
      return r.text().then(function (html) {
        if (auto) {
          if (myAuto !== autoGen || seq !== navGen || backgroundBlocked()) return;
        } else if (seq !== navGen) return;
        if (document.querySelector("[data-update-wait]")) return;
        if (!auto) navGen += 1;
        applied = !!swap(html, r.url, !push);
        if (applied && push) history.pushState({}, "", r.url);
      });
    }).catch(function (err) {
      if (err && err.name === "AbortError") return;
      if (seq !== navGen && !(auto && myAuto === autoGen)) return;
      if (document.querySelector("[data-update-wait]")) {
        var step = document.getElementById("upd-step");
        if (step) step.textContent = "سرویس در حال بالا آمدن است";
      } else if (!auto) viraToast("صفحه باز نشد");
    }).then(function () {
      if (ctl && autoCtl === ctl) autoCtl = null;
      if (!silent && refreshHold === 0 && (applied || seq === navGen)) document.documentElement.classList.remove("busy");
      if (!applied && auto) keepPolling();
      if (document.querySelector("[data-update-wait]")) armPoll();
    });
  }
  function hardPath(path) {
    return path === "/admin/login" || path === "/admin/logout";
  }
  function appFile(path) {
    return path.indexOf("/admin/app/") === 0;
  }

  document.addEventListener("click", function (e) {
    if (e.target.closest(".menubtn")) {
      setNav(!document.body.classList.contains("nav-open"));
      e.preventDefault();
      return;
    }
    if (e.target.closest(".navclose") || e.target.closest(".scrim")) {
      setNav(false);
      e.preventDefault();
      return;
    }
    var hlp = e.target.closest(".hlp");
    if (hlp) {
      if (skipClick) { skipClick = false; e.preventDefault(); return; }
      var ask = hlp.closest(".ask");
      if (!ask) return;
      if (openAsk === ask) closeTip(); else openTip(ask);
      e.preventDefault();
      return;
    }
    if (e.target.closest(".tip")) return;
    if (openAsk) closeTip();

    var sales = e.target.closest("#sales");
    if (sales) {
      var next = sales.getAttribute("aria-pressed") !== "true";
      flip(sales, next);
      var label = document.getElementById("sale-text");
      if (label) label.textContent = next ? "روشن" : "خاموش";
      post("/admin/api/sales", { on: next }).then(function () {
        viraToast(next ? "خرید روشن شد" : "خرید خاموش شد");
      }).catch(function (err) {
        flip(sales, !next);
        if (label) label.textContent = !next ? "روشن" : "خاموش";
        viraToast(err.message);
      });
      return;
    }
    var method = e.target.closest("#card-method");
    if (method) {
      var cardOn = method.getAttribute("aria-pressed") !== "true";
      flip(method, cardOn);
      var cardLabel = document.getElementById("card-text");
      if (cardLabel) cardLabel.textContent = cardOn ? "روشن" : "خاموش";
      post("/admin/api/method", { card: cardOn }).then(function () {
        viraToast(cardOn ? "کارت روشن شد" : "کارت خاموش شد");
      }).catch(function (err) {
        flip(method, !cardOn);
        if (cardLabel) cardLabel.textContent = !cardOn ? "روشن" : "خاموش";
        viraToast(err.message);
      });
      return;
    }
    var enabled = e.target.closest(".plan[data-id] .enabled");
    if (enabled) {
      var article = enabled.closest(".plan");
      var shown = !enabled.classList.contains("on");
      flip(enabled, shown);
      post("/admin/api/offer", payload(article)).then(function () {
        viraToast(shown ? "در برنامه دیده می‌شود" : "از برنامه پنهان شد");
      }).catch(function (err) { flip(enabled, !shown); viraToast(err.message); });
      return;
    }
    var seg = e.target.closest(".seg button");
    if (seg) {
      var group = seg.parentNode;
      var prev = group.querySelector("button.on");
      group.querySelectorAll("button").forEach(function (x) { x.classList.remove("on"); });
      seg.classList.add("on");
      var plan = seg.closest(".plan[data-id]");
      if (!plan) return;
      post("/admin/api/offer", payload(plan)).then(function () {
        viraToast("نوع پلن عوض شد");
      }).catch(function (err) {
        group.querySelectorAll("button").forEach(function (x) { x.classList.remove("on"); });
        if (prev) prev.classList.add("on");
        viraToast(err.message);
      });
      return;
    }
    if (e.target.closest("#add-plan")) {
      var kindBtn = document.querySelector("#new-kind button.on");
      post("/admin/api/offer/new", {
        product_id: document.getElementById("new-id").value,
        title: document.getElementById("new-title").value,
        sell_toman: document.getElementById("new-sell").value,
        renew_toman: document.getElementById("new-renew").value,
        kind: kindBtn ? kindBtn.dataset.kind : "both"
      }).then(function () {
        viraToast("پلن اضافه شد");
        return softLoad(location.pathname + location.search, false);
      }).catch(function (err) { viraToast(err.message); });
      return;
    }
    if (e.target.closest(".del-plan")) {
      var plan = e.target.closest(".plan[data-id]");
      if (!plan || !window.confirm("این پلن حذف شود؟")) return;
      post("/admin/api/offer/delete", { product_id: plan.dataset.id }).then(function () {
        viraToast("پلن حذف شد");
        return softLoad(location.pathname + location.search, false);
      }).catch(function (err) { viraToast(err.message); });
      return;
    }
    if (e.target.closest(".edit-card")) {
      var box = e.target.closest(".cardbox");
      if (!box) return;
      box.querySelectorAll("input, select").forEach(function (el) { el.disabled = false; });
      var save = box.querySelector(".save-row");
      if (save) save.hidden = false;
      return;
    }
    if (e.target.closest(".cancel-card")) {
      softLoad(location.pathname + location.search, false);
      return;
    }
    if (e.target.closest(".save-card")) {
      var cardBox = e.target.closest(".cardbox");
      if (!cardBox) return;
      post("/admin/api/card", {
        previous: cardBox.dataset.previous,
        number: cardBox.querySelector(".card-number").value,
        holder: cardBox.querySelector(".card-holder").value,
        bank: cardBox.querySelector(".card-bank").value
      }).then(function () {
        viraToast("کارت ذخیره شد");
        return softLoad(location.pathname + location.search, false);
      }).catch(function (err) { viraToast(err.message); });
      return;
    }
    if (e.target.closest(".del-card")) {
      var delBox = e.target.closest(".cardbox");
      if (!delBox || !window.confirm("این کارت حذف شود؟")) return;
      post("/admin/api/card/delete", { number: delBox.dataset.previous }).then(function () {
        viraToast("کارت حذف شد");
        return softLoad(location.pathname + location.search, false);
      }).catch(function (err) { viraToast(err.message); });
      return;
    }
    if (e.target.closest("#add-card")) {
      post("/admin/api/card", {
        number: document.getElementById("add-number").value,
        holder: document.getElementById("add-holder").value,
        bank: document.getElementById("add-bank").value
      }).then(function () {
        viraToast("کارت اضافه شد");
        return softLoad(location.pathname + location.search, false);
      }).catch(function (err) { viraToast(err.message); });
      return;
    }

    var a = e.target.closest("a");
    if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
    if (a.target && a.target !== "_self") return;
    if (a.hasAttribute("download")) return;
    var url;
    try { url = new URL(a.href, location.href); } catch (err) { return; }
    if (url.origin !== location.origin || !url.pathname.startsWith("/admin")) return;
    if (hardPath(url.pathname) || appFile(url.pathname)) return;
    if (!document.querySelector(".app")) return;
    if (a.closest(".side")) setNav(false);
    e.preventDefault();
    softLoad(url.pathname + url.search, true);
  });

  document.addEventListener("pointerdown", function (e) {
    var btn = e.target.closest(".hlp");
    if (!btn) return;
    clearTimeout(holdT);
    holdBtn = btn;
    btn.classList.add("holding");
    holdT = setTimeout(function () {
      btn.classList.remove("holding");
      skipClick = true;
      var ask = btn.closest(".ask");
      if (ask) openTip(ask);
    }, 2000);
  });
  function endHold() {
    clearTimeout(holdT);
    if (holdBtn) holdBtn.classList.remove("holding");
    holdBtn = null;
  }
  document.addEventListener("pointerup", endHold);
  document.addEventListener("pointercancel", endHold);
  document.addEventListener("pointerover", function (e) {
    var btn = e.target.closest(".hlp");
    if (!btn || btn !== e.target && !btn.contains(e.target)) return;
    clearTimeout(hoverT);
    hoverT = setTimeout(function () {
      var ask = btn.closest(".ask");
      if (ask) openTip(ask);
    }, 2000);
  });
  document.addEventListener("pointerout", function (e) {
    if (e.target.closest && e.target.closest(".hlp")) clearTimeout(hoverT);
  });
  document.addEventListener("contextmenu", function (e) {
    if (e.target.closest(".hlp")) e.preventDefault();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeTip();
  });

  var timers = {};
  function initUsers() {
    var table = document.getElementById("users");
    var q = document.getElementById("user-q");
    if (!table || !q || !table.tBodies[0] || table.dataset.bound) return;
    table.dataset.bound = "1";
    var body = table.tBodies[0];
    var rows = Array.prototype.filter.call(body.rows, function (row) { return row.cells.length > 1; });
    var badge = document.getElementById("user-count");
    var sizeEl = document.getElementById("user-size");
    var prev = document.getElementById("user-prev");
    var next = document.getElementById("user-next");
    var pageEl = document.getElementById("user-page");
    var page = 1;
    var size = 10;
    try {
      var saved = parseInt(localStorage.getItem("vira_user_size"), 10);
      if ([10, 20, 50, 100].indexOf(saved) >= 0) { size = saved; if (sizeEl) sizeEl.value = String(saved); }
    } catch (e) {}
    function cell(row, i) {
      var td = row.cells[i];
      var box = td.querySelector("input[type=email]");
      var text = box ? box.value : (td.textContent || "");
      return text.replace(/\s+/g, " ").trim();
    }
    function matched() { return rows.filter(function (row) { return row.dataset.hit !== "0"; }); }
    function apply() {
      var term = (q.value || "").trim().toLowerCase();
      rows.forEach(function (row) {
        row.dataset.hit = (!term || row.textContent.toLowerCase().indexOf(term) !== -1) ? "1" : "0";
      });
      var list = matched();
      var pages = Math.max(1, Math.ceil(list.length / size) || 1);
      if (page > pages) page = pages;
      if (page < 1) page = 1;
      var from = (page - 1) * size;
      rows.forEach(function (row) { row.hidden = true; });
      list.forEach(function (row, i) { row.hidden = i < from || i >= from + size; });
      if (badge) badge.textContent = String(list.length);
      if (pageEl) pageEl.textContent = page + " / " + pages;
      if (prev) prev.disabled = page <= 1;
      if (next) next.disabled = page >= pages;
    }
    q.addEventListener("input", function () { page = 1; apply(); });
    if (sizeEl) sizeEl.addEventListener("change", function () {
      size = parseInt(sizeEl.value, 10) || 10;
      page = 1;
      try { localStorage.setItem("vira_user_size", String(size)); } catch (e) {}
      apply();
    });
    if (prev) prev.addEventListener("click", function () { if (page > 1) { page -= 1; apply(); } });
    if (next) next.addEventListener("click", function () { page += 1; apply(); });
    Array.prototype.forEach.call(table.tHead.rows[0].cells, function (th, i) {
      if (!th.getAttribute("data-sort")) return;
      var dir = "desc";
      function sort() {
        dir = dir === "asc" ? "desc" : "asc";
        var num = th.getAttribute("data-sort") === "num";
        rows.sort(function (a, b) {
          var av = cell(a, i);
          var bv = cell(b, i);
          var c = num ? ((parseFloat(av) || 0) - (parseFloat(bv) || 0)) : av.localeCompare(bv, "fa");
          return dir === "asc" ? c : -c;
        });
        rows.forEach(function (row) { body.appendChild(row); });
        Array.prototype.forEach.call(table.tHead.rows[0].cells, function (h) { h.removeAttribute("data-dir"); });
        th.setAttribute("data-dir", dir);
        apply();
      }
      th.addEventListener("click", sort);
      th.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); sort(); }
      });
    });
    apply();
  }
  function initStore() {
    var box = document.getElementById("support-rows");
    var add = document.getElementById("add-support");
    if (!box || !add || box.dataset.bound) return;
    box.dataset.bound = "1";
    add.addEventListener("click", function () {
      if (!box.children.length || box.children.length >= 8) return;
      var row = box.children[0].cloneNode(true);
      row.querySelectorAll("input").forEach(function (i) { i.value = ""; });
      var sel = row.querySelector("select");
      if (sel) sel.selectedIndex = 0;
      box.appendChild(row);
    });
    box.addEventListener("click", function (e) {
      var rm = e.target.closest("[data-remove]");
      if (!rm || !box.contains(rm)) return;
      var row = rm.closest(".srow");
      if (!row) return;
      if (box.children.length === 1) {
        row.querySelectorAll("input").forEach(function (i) { i.value = ""; });
        return;
      }
      row.remove();
    });
  }
  initUsers();
  initStore();
  function initManual() {
    var table = document.getElementById("pick-users");
    var input = document.getElementById("renew-user");
    var q = document.getElementById("pick-q");
    if (!table || table.dataset.bound) return;
    table.dataset.bound = "1";
    var rows = Array.prototype.filter.call(table.tBodies[0] ? table.tBodies[0].rows : [], function (row) {
      return row.cells.length > 1;
    });
    function apply() {
      var term = (q && q.value || "").trim().toLowerCase();
      var n = 0;
      rows.forEach(function (row) {
        var show = !term || (row.getAttribute("data-user") || "").toLowerCase().indexOf(term) !== -1;
        row.hidden = !show;
        if (show) n += 1;
      });
      var badge = document.getElementById("pick-count");
      if (badge) badge.textContent = String(n);
    }
    if (q) q.addEventListener("input", apply);
    table.addEventListener("click", function (e) {
      var b = e.target.closest(".pick");
      if (!b || !table.contains(b)) return;
      var tr = b.closest("tr");
      var name = tr ? tr.getAttribute("data-user") : "";
      if (input && name) {
        input.value = name;
        input.focus();
      }
    });
  }
  initManual();

  document.addEventListener("input", function (e) {
    var input = e.target;
    if (!(input instanceof HTMLInputElement)) return;
    var article = input.closest(".plan[data-id]");
    if (article && article.contains(input) && (input.classList.contains("title") || input.classList.contains("sell") || input.classList.contains("renew"))) {
      var gen = pageGen;
      var id = article.dataset.id;
      clearTimeout(timers[id]);
      timers[id] = setTimeout(function () {
        if (gen !== pageGen) return;
        post("/admin/api/offer", payload(article)).then(function () { viraToast("ذخیره شد"); }).catch(function (err) { viraToast(err.message); });
      }, 350);
      return;
    }
  });

  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-copy]");
    if (!b) return;
    var text = b.getAttribute("data-copy") || "";
    if (!text || !navigator.clipboard) return;
    navigator.clipboard.writeText(text).then(function () { viraToast("لینک کپی شد"); });
  });

  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (!(form instanceof HTMLFormElement)) return;
    var ask = form.getAttribute("data-confirm");
    if (ask && !window.confirm(ask)) { ev.preventDefault(); return; }
    if (form.dataset.busy === "1") { ev.preventDefault(); return; }
    ev.preventDefault();
    refreshHold += 1;
    stopAuto();
    navGen += 1;
    var actionUrl = form.getAttribute("action") || location.pathname;
    var action = new URL(actionUrl, location.href);
    var manualSale = action.pathname === "/admin/manual";
    var slow = manualSale || action.pathname === "/admin/tools" || action.pathname.indexOf("/admin/ops/") === 0;
    var buttons = form.querySelectorAll("button");
    form.dataset.busy = "1";
    buttons.forEach(function (b) { b.disabled = true; });
    if (slow && !form.querySelector(".waitnote")) {
      var note = document.createElement("p");
      note.className = "waitnote";
      note.setAttribute("role", "status");
      note.innerHTML = manualSale
        ? "<span class=\"spin\" aria-hidden=\"true\"></span>منتظر باشید. تا نمایش مشخصات حساب، این دکمه خاموش است."
        : "<span class=\"spin\" aria-hidden=\"true\"></span>منتظر باشید…";
      (form.querySelector(".actions") || form).appendChild(note);
    }
    document.documentElement.classList.add("busy");
    fetch(action.href, {
      method: "POST",
      body: new FormData(form),
      credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf },
      redirect: "follow"
    }).then(function (r) {
      var path = new URL(r.url, location.href).pathname;
      if (hardPath(action.pathname) || path === "/admin/login" || !document.querySelector(".app")) {
        location.href = r.url;
        return;
      }
      return r.text().then(function (html) {
        navGen += 1;
        if (swap(html, r.url)) history.pushState({}, "", r.url);
        else viraToast("انجام نشد");
      });
    }).catch(function () { viraToast("ارسال نشد"); })
      .then(function () {
        releaseHold();
        document.documentElement.classList.remove("busy");
        if (!form.isConnected || form.querySelector("[data-poll]")) return;
        form.dataset.busy = "";
        var gone = form.querySelector(".waitnote");
        if (gone) gone.remove();
        buttons.forEach(function (b) { b.disabled = false; });
      });
  }, true);

  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") setNav(false);
  });
  window.addEventListener("resize", function () {
    if (window.matchMedia("(min-width:1100px)").matches) setNav(false);
  });
  function paintUpdate() {
    var total = window.__updTotal || 90;
    var left = window.__updLeft == null ? total : window.__updLeft;
    var count = document.getElementById("upd-count");
    if (count) count.textContent = left.toLocaleString("fa-IR");
    var pct = Math.max(0, Math.min(100, Math.round((total - left) / total * 100)));
    var lbar = document.querySelector(".updbar > span");
    if (lbar) lbar.style.width = pct + "%";
    var bar = document.querySelector(".updbar");
    if (bar) bar.setAttribute("aria-valuenow", String(pct));
  }
  function armUpdateWait() {
    var box = document.querySelector("[data-update-wait]");
    if (!box) return;
    clearTimeout(pollT);
    if (window.__updTimer || window.__updDone) return;
    window.__updTotal = parseInt(box.getAttribute("data-update-wait"), 10) || 90;
    if (window.__updLeft == null) window.__updLeft = window.__updTotal;
    paintUpdate();
    window.__updTimer = setInterval(function () {
      if (!document.querySelector("[data-update-wait]")) {
        clearInterval(window.__updTimer);
        window.__updTimer = null;
        window.__updLeft = null;
        return;
      }
      if (window.__updLeft > 0) window.__updLeft -= 1;
      paintUpdate();
      if (window.__updLeft === 0) {
        clearInterval(window.__updTimer);
        window.__updTimer = null;
        window.__updDone = true;
        location.replace("/admin/about?done=1");
      }
    }, 1000);
  }
  window.addEventListener("popstate", function () {
    if (!document.querySelector(".app")) return;
    softLoad(location.pathname + location.search, false);
  });
  saleRev = shownSaleRev();
  armPoll();
  armStatusRefresh();
  armSaleWatch();
  armUpdateWait();
})();

(function(){
  var box = document.getElementById("side-balance");
  if (!box) return;
  var amt = box.querySelector(".sidebal-amt");
  var sync = box.querySelector(".sidebal-sync");
  var warn = box.querySelector(".sidebal-warn");
  var timer = 0, inflight = false;
  function paint(d){
    if (!d) return;
    if (d.balance_fa) amt.textContent = d.balance_fa;
    else if (d.balance_toman === 0 || d.balance_toman) amt.textContent = String(d.balance_toman);
    box.classList.toggle("low", !!d.low);
    box.classList.toggle("stale", !!d.stale || !!d.error);
    if (d.error) { warn.hidden = false; warn.textContent = d.stale ? (d.error + " — آخرین مقدار") : d.error; }
    else { warn.hidden = true; warn.textContent = ""; }
    sync.textContent = d.updated_fa ? ("همگام‌سازی " + d.updated_fa) : (sync.textContent || "");
  }
  function load(){
    if (inflight) return Promise.resolve();
    inflight = true;
    return fetch("/admin/api/balance", { credentials: "same-origin", headers: { "Accept": "application/json" } })
      .then(function(r){
        if (new URL(r.url, location.href).pathname === "/admin/login") { location.href = r.url; return; }
        var ct = r.headers.get("content-type") || "";
        if (ct.indexOf("json") < 0) throw new Error("bad");
        return r.json().then(paint);
      })
      .catch(function(){
        box.classList.add("stale");
        warn.hidden = false;
        if (!warn.textContent) warn.textContent = "همگام‌سازی نشد";
      })
      .then(function(){ inflight = false; });
  }
  function tick(){ clearTimeout(timer); load().then(function(){ timer = setTimeout(tick, 45000); }); }
  tick();
  document.addEventListener("visibilitychange", function(){ if (!document.hidden) tick(); });
  window.addEventListener("focus", function(){ tick(); });
})();
