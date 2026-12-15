/* Cairnwright (auto-runner central): small enhancements. Every page works without this file (CSP: script-src 'self'). */
(function () {
  "use strict";

  /* Copy buttons: <button data-copy="input-id"> copies that field and says "Copied". */
  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-copy]");
    if (!b) return;
    var field = document.getElementById(b.getAttribute("data-copy"));
    if (!field) return;
    var done = function () { b.textContent = "Copied"; b.classList.add("copied"); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(field.value).then(done, function () { field.select(); });
    } else { field.select(); try { document.execCommand("copy"); done(); } catch (err) { /* selected for the person */ } }
  });

  /* Confirmations: a form with data-confirm opens a dialog first; confirming posts it with confirm=1. Without this
     file the server shows its own confirm page instead. */
  var dialog = null;
  function confirmDialog(form) {
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.className = "confirm-dialog";
      dialog.innerHTML = '<h2></h2><p></p><div class="row-actions"><button type="button" class="btn" value="cancel">Keep it as it is</button>' +
        '<button type="button" class="btn danger-solid" value="ok"></button></div>';
      document.body.appendChild(dialog);
      dialog.addEventListener("click", function (e) {
        var v = e.target.value;
        if (v === "cancel") dialog.close();
        if (v === "ok" && dialog.form) {
          var f = dialog.form, hidden = document.createElement("input");
          hidden.type = "hidden"; hidden.name = "confirm"; hidden.value = "1";
          f.appendChild(hidden); dialog.close();
          if (f.closest("[data-todo-panel]")) todoPanelSubmit(f, "1"); else if (f.closest("[data-task-panel]")) taskSubmit(f); else f.submit();   /* T-44: stays in the panel */
        }
      });
    }
    dialog.form = form;
    dialog.querySelector("h2").textContent = form.getAttribute("data-confirm");
    dialog.querySelector("p").textContent = form.getAttribute("data-confirm-detail") || "";
    dialog.querySelector('[value="ok"]').textContent = form.getAttribute("data-confirm-action") || "Confirm";
    dialog.showModal();
  }
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (!f.hasAttribute("data-confirm") || f.querySelector('input[name="confirm"]')) return;
    if (typeof HTMLDialogElement === "undefined") return;           /* old browser: the server page asks instead */
    e.preventDefault();
    confirmDialog(f);
  }, true);

  /* A link with data-open="<id>" (and a page opened at #<id>) opens that <details>, e.g. "Create a project". */
  function openDetails(id) { var d = document.getElementById(id); if (d && d.tagName === "DETAILS") { d.open = true; d.scrollIntoView({ block: "nearest" }); } }
  document.querySelectorAll("a[data-open]").forEach(function (a) {
    a.addEventListener("click", function () { openDetails(a.getAttribute("data-open")); });
  });
  if (location.hash.length > 1) openDetails(location.hash.slice(1));

  /* Relative times: <time data-ago datetime="..."> stays "12 min ago" while the page is open. */
  function ago(t) {
    var s = (Date.now() - Date.parse(t)) / 1000;
    if (isNaN(s) || s < 0) return null;            /* a future time ("in 3 days") keeps the server's words */
    if (s < 45) return "just now";
    if (s < 3600) return Math.max(1, Math.round(s / 60)) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    if (s < 7 * 86400) return Math.round(s / 86400) + " days ago";
    return null;
  }
  function tick() {
    document.querySelectorAll("time[data-ago]").forEach(function (el) {
      var text = ago(el.getAttribute("datetime"));
      if (text) el.textContent = text;
    });
    var up = document.querySelector("[data-updated]");
    if (up) {
      var s = Math.round((Date.now() - loaded) / 1000);
      up.textContent = s < 5 ? "Updated just now" : "Updated " + (s < 60 ? s + " s" : Math.round(s / 60) + " min") + " ago";
    }
  }
  var loaded = Date.now();
  setInterval(tick, 15000);

  /* Clock times: <time data-clock="time|day" datetime="..."> shows "15:40" or "Mon 09:00" in the viewer's time zone. */
  function clocks() {
    document.querySelectorAll("time[data-clock]").forEach(function (el) {
      var d = new Date(el.getAttribute("datetime"));
      if (isNaN(d)) return;
      var opts = {hour: "2-digit", minute: "2-digit", hour12: false};
      if (el.getAttribute("data-clock") === "day") opts.weekday = "short";
      el.textContent = d.toLocaleString(undefined, opts);
    });
  }
  clocks();

  /* The sidebar (phase 2 of the board redesign): the top bar's menu button folds it to an icon rail on a wide screen,
     remembered in the `side` cookie that the server renders on <html> (no flash), and opens it as a drawer on a phone
     (Esc, the backdrop or a link closes it). Without this file the sidebar is always shown in full. */
  var sideBtn = document.querySelector("[data-side-toggle]"), side = document.getElementById("side");
  if (sideBtn && side) {
    var sideBack = document.querySelector("[data-side-backdrop]"), root = document.documentElement;
    var phone = window.matchMedia("(max-width: 820px)");
    var drawerOpen = function () { return document.body.classList.contains("side-open"); };
    var sideSync = function () {
      var open = phone.matches ? drawerOpen() : !root.classList.contains("side-rail");
      sideBtn.setAttribute("aria-expanded", open ? "true" : "false");
    };
    var drawer = function (open) {
      document.body.classList.toggle("side-open", open);
      if (sideBack) sideBack.hidden = !open;
      sideSync();
      if (open) { var first = side.querySelector("a, button"); if (first) first.focus(); }
    };
    sideBtn.hidden = false;
    sideBtn.addEventListener("click", function () {
      if (phone.matches) { drawer(!drawerOpen()); return; }
      var rail = !root.classList.contains("side-rail");
      root.classList.toggle("side-rail", rail);
      document.cookie = "side=" + (rail ? "rail" : "full") + "; path=/; max-age=31536000; samesite=lax; secure";
      sideSync();
    });
    var drawerClose = function () { if (drawerOpen()) { drawer(false); sideBtn.focus(); } };
    if (sideBack) sideBack.addEventListener("click", drawerClose);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") drawerClose();
      if (e.key !== "Tab" || !phone.matches || !drawerOpen()) return;   /* the open drawer keeps Tab inside it */
      var stops = Array.prototype.filter.call(side.querySelectorAll("a, button, summary, input, select"), function (el) {
        return el.offsetParent !== null && !el.disabled;
      }).concat([sideBtn]);
      var at = stops.indexOf(document.activeElement);
      if (e.shiftKey && at <= 0) { e.preventDefault(); stops[stops.length - 1].focus(); }
      else if (!e.shiftKey && (at === stops.length - 1 || at < 0)) { e.preventDefault(); stops[0].focus(); }
    });
    side.addEventListener("click", function (e) { if (phone.matches && e.target.closest("a")) drawer(false); });
    if (phone.addEventListener) phone.addEventListener("change", function () { if (!phone.matches) drawer(false); sideSync(); });
    sideSync();
  }

  /* Auto-save: a <select data-autosave> (or a checkbox, such as the board's people chips) sends its form when changed;
     its Save or Apply button is only for pages without JS. */
  document.documentElement.classList.add("js");
  document.addEventListener("change", function (e) {      /* delegated, so a toolbar swapped in place keeps it */
    var el = e.target;
    if (!el.matches || !el.matches("select[data-autosave], input[data-autosave]") || !el.form) return;
    if (el.form.hasAttribute("data-board-filters") && el.form.requestSubmit) el.form.requestSubmit(); else el.form.submit();
  });

  /* Passwords: a Show button next to the field, and a live checklist (length, both the same). The server still decides. */
  document.querySelectorAll("[data-show-password]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var field = document.getElementById(btn.getAttribute("data-show-password"));
      if (!field) return;
      var show = field.type === "password";
      field.type = show ? "text" : "password";
      btn.textContent = show ? "Hide" : "Show";
    });
  });
  document.querySelectorAll("form[data-pw-form]").forEach(function (form) {
    var pw = form.querySelector("[data-pw-new]"), again = form.querySelector("[data-pw-again]");
    if (!pw || !again) return;
    function check() {
      var rules = {length: pw.value.length >= 12, match: pw.value !== "" && pw.value === again.value};
      form.querySelectorAll(".pw-checks [data-rule]").forEach(function (li) {
        li.classList.toggle("ok", !!rules[li.getAttribute("data-rule")]);
      });
    }
    pw.addEventListener("input", check); again.addEventListener("input", check); check();
  });

  /* Countdown: <span data-countdown="ISO time"> shows "7:42 left", then that the code expired. */
  document.querySelectorAll("[data-countdown]").forEach(function (el) {
    var end = Date.parse(el.getAttribute("data-countdown"));
    if (isNaN(end)) return;
    function step() {
      var s = Math.round((end - Date.now()) / 1000);
      if (s <= 0) { el.textContent = "expired: start the sign-in again in Claude"; el.classList.add("expired"); return; }
      el.textContent = Math.floor(s / 60) + ":" + ("0" + (s % 60)).slice(-2) + " left";
      setTimeout(step, 1000);
    }
    step();
  });

  /* Push on this browser. Both the Account page's <div data-push ...> and the "turn on push" bar on other pages
     (<div data-push-ask ...>, queue item A1) carry data-vapid-public-key, data-csrf-token and data-subscribe-url.
     enablePush(box) asks permission, registers /sw.js, subscribes and posts the subscription to the same-origin
     subscribe URL; it rejects with Error("permission") when the browser refuses. */
  var PUSH_BLOCKED = "This browser blocked notifications for this site. Allow them in the browser's site settings, then try again.";
  var PUSH_FAILED = "Could not turn on notifications in this browser. Reload the page and try again.";
  function pushSupported() {
    return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  }
  function registerWorker() { return navigator.serviceWorker.register("/sw.js", {scope: "/"}); }
  function keyBytes(b64) {
    var s = (b64 + "===".slice((b64.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/");
    var raw = window.atob(s), out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }
  function sameOrigin(url) { return new URL(url, window.location.href).origin === window.location.origin; }
  function postJSON(box, url, body) {
    if (!url || !sameOrigin(url)) return Promise.reject(new Error("not same-origin"));
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-CSRF-Token": box.getAttribute("data-csrf-token") || ""},
      body: JSON.stringify(body)
    }).then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r; });
  }
  function enablePush(box) {
    return Notification.requestPermission().then(function (permission) {
      if (permission !== "granted") throw new Error("permission");
      return registerWorker();
    }).then(function (reg) {
      return reg.pushManager.getSubscription().then(function (s) {
        return s || reg.pushManager.subscribe({
          userVisibleOnly: true, applicationServerKey: keyBytes(box.getAttribute("data-vapid-public-key") || "")
        });
      });
    }).then(function (s) {
      return postJSON(box, box.getAttribute("data-subscribe-url"), s.toJSON());
    });
  }
  function pushError(err) { return err && err.message === "permission" ? PUSH_BLOCKED : PUSH_FAILED; }

  /* The Account page's section: Turn on or Turn off for this browser, hidden unless the browser supports push. */
  var pushBox = document.querySelector("[data-push]");
  if (pushBox && pushSupported()) {
    var onBtn = pushBox.querySelector("[data-push-on]"), offBtn = pushBox.querySelector("[data-push-off]");
    var actions = pushBox.querySelector("[data-push-actions]"), status = pushBox.querySelector("[data-push-status]");
    var say = function (text) { if (status) status.textContent = text; };
    var show = function (subscribed) {
      onBtn.hidden = subscribed; offBtn.hidden = !subscribed; actions.hidden = false;
    };
    var registration = registerWorker();
    registration.then(function (reg) { return reg.pushManager.getSubscription(); })
      .then(function (s) { show(!!s); if (s) say("Turned on in this browser."); })
      .catch(function () { /* no service worker here: the buttons stay hidden */ });

    onBtn.addEventListener("click", function () {
      onBtn.disabled = true;
      enablePush(pushBox).then(function () {
        show(true); say("Turned on in this browser.");
      }).catch(function (err) {
        say(pushError(err));
      }).then(function () { onBtn.disabled = false; });
    });

    offBtn.addEventListener("click", function () {
      offBtn.disabled = true;
      registration.then(function (reg) { return reg.pushManager.getSubscription(); }).then(function (s) {
        if (!s) return null;
        var endpoint = s.endpoint;
        return s.unsubscribe().then(function () { return postJSON(pushBox, pushBox.getAttribute("data-unsubscribe-url"), {endpoint: endpoint}); });
      }).then(function () {
        show(false); say("Turned off in this browser.");
      }).catch(function () {
        say("Could not turn off notifications in this browser. Reload the page and try again.");
      }).then(function () { offBtn.disabled = false; });
    });
  }

  /* The "turn on push" bar (queue item A1): shown once per browser, only when push is supported, not blocked, not
     already subscribed here and not answered before (localStorage["push-ask"] set to "done" or "dismissed"). When
     storage cannot be read the bar stays hidden, so it never asks again on every page. */
  var askBox = document.querySelector("[data-push-ask]");
  var askRead = function () { try { return window.localStorage.getItem("push-ask"); } catch (e) { return "unavailable"; } };
  var askWrite = function (v) { try { window.localStorage.setItem("push-ask", v); } catch (e) { /* not remembered */ } };
  if (askBox && pushSupported() && Notification.permission !== "denied" && !askRead()) {
    var askOn = askBox.querySelector("[data-push-ask-on]"), askOff = askBox.querySelector("[data-push-ask-off]");
    var askStatus = askBox.querySelector("[data-push-status]");
    navigator.serviceWorker.getRegistration("/")
      .then(function (reg) { return reg ? reg.pushManager.getSubscription() : null; })
      .then(function (s) { if (!s) askBox.hidden = false; })
      .catch(function () { /* cannot tell: stay hidden */ });
    askOn.addEventListener("click", function () {
      askOn.disabled = true;
      enablePush(askBox).then(function () {
        askBox.hidden = true; askWrite("done");
      }).catch(function (err) {
        if (askStatus) askStatus.textContent = pushError(err);
      }).then(function () { askOn.disabled = false; });
    });
    askOff.addEventListener("click", function () { askBox.hidden = true; askWrite("dismissed"); });
  }

  /* Screenshots: a form with data-paste-images takes pasted or dropped images into its file input (through
     DataTransfer, so the normal multipart post sends them) and lists the chosen files. Without this file the plain
     file input still works. */
  var IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
  function shotInput(form) { return form.querySelector('input[type="file"][name="file"]'); }
  function sizeText(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  function listShots(form) {
    var input = shotInput(form);
    if (!input) return;
    var list = form.querySelector(".picked-files");
    if (!list) {
      list = document.createElement("ul");
      list.className = "picked-files";
      list.setAttribute("aria-live", "polite");
      input.insertAdjacentElement("afterend", list);
    }
    list.textContent = "";
    var total = 0, max = parseInt(form.getAttribute("data-max-bytes") || "0", 10);
    Array.prototype.forEach.call(input.files || [], function (f) {
      total += f.size;
      var li = document.createElement("li");
      li.textContent = f.name + " (" + sizeText(f.size) + ")";
      list.appendChild(li);
    });
    if (max && total > max) {
      var warn = document.createElement("li");
      warn.className = "picked-warn";
      warn.textContent = "Together these are " + sizeText(total) + ", over the " + sizeText(max) + " one form can send. Remove some first.";
      list.appendChild(warn);
    }
  }
  function addShots(form, files) {
    var input = shotInput(form);
    if (!input || typeof DataTransfer === "undefined") return false;
    var images = Array.prototype.filter.call(files || [], function (f) { return IMAGE_TYPES.indexOf(f.type) !== -1; });
    if (!images.length) return false;
    var dt = new DataTransfer();
    Array.prototype.forEach.call(input.files || [], function (f) { dt.items.add(f); });
    images.forEach(function (f, i) {
      if (!f.name || /^image\.\w+$/.test(f.name)) {             /* pasted images all arrive as "image.png" */
        var ext = f.type.split("/")[1].replace("jpeg", "jpg");
        f = new File([f], "pasted-" + (dt.items.length + 1) + "." + ext, { type: f.type });
      }
      dt.items.add(f);
    });
    try { input.files = dt.files; } catch (err) { return false; }
    listShots(form);
    return true;
  }
  function pasteForm(target) {
    var f = target && target.closest ? target.closest("form[data-paste-images]") : null;
    if (f) return f;
    var all = document.querySelectorAll("form[data-paste-images]");
    return all.length === 1 ? all[0] : null;                      /* one form on the page: a paste anywhere goes there */
  }
  document.addEventListener("paste", function (e) {
    var form = pasteForm(e.target);
    if (!form || !e.clipboardData) return;
    if (addShots(form, e.clipboardData.files)) e.preventDefault();  /* text pastes are left alone */
  });
  document.addEventListener("change", function (e) {
    var t = e.target;
    if (t.form && t.form.hasAttribute("data-paste-images") && t === shotInput(t.form)) listShots(t.form);
  });
  document.addEventListener("dragover", function (e) {
    var form = e.target.closest && e.target.closest("form[data-paste-images]");
    if (!form || !e.dataTransfer || Array.prototype.indexOf.call(e.dataTransfer.types || [], "Files") === -1) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    form.classList.add("drop-over");
  });
  document.addEventListener("dragleave", function (e) {
    var form = e.target.closest && e.target.closest("form[data-paste-images]");
    if (form && !form.contains(e.relatedTarget)) form.classList.remove("drop-over");
  });
  document.addEventListener("drop", function (e) {
    var form = e.target.closest && e.target.closest("form[data-paste-images]");
    if (!form || !e.dataTransfer) return;
    form.classList.remove("drop-over");
    if (e.dataTransfer.files && e.dataTransfer.files.length) {
      e.preventDefault();                                            /* never let the browser navigate to the image */
      addShots(form, e.dataTransfer.files);
    }
  });

  /* Live progress (task #37): <div id="task-live" data-live-url=".." data-live-every="8"> re-fetches the live part of a
     task page in place while the tab is visible, so the bar moves without a reload. The server answers X-Live: off once
     the task is no longer being built, and polling stops; a failed fetch keeps the last view and tries again later. */
  var live = document.getElementById("task-live");
  var liveEvery = live ? parseInt(live.getAttribute("data-live-every") || "0", 10) : 0;
  if (live && liveEvery > 0 && window.fetch) {
    var liveTimer = setInterval(function () {
      if (document.visibilityState !== "visible") return;
      fetch(live.getAttribute("data-live-url"), { credentials: "same-origin", headers: { "Accept": "text/html" } })
        .then(function (r) {
          if (!r.ok) return null;
          if (r.headers.get("X-Live") === "off") clearInterval(liveTimer);
          return r.text();
        })
        .then(function (html) {
          if (html === null || html === undefined) return;
          live.innerHTML = html;
          tick();                                                    /* "last step 12 s ago" stays relative */
        })
        .catch(function () { /* offline for a moment: keep what is shown */ });
    }, liveEvery * 1000);
  }

  /* Auto-refresh: <body data-refresh="30"> reloads while the tab is visible and nobody is typing or deciding. */
  var every = parseInt(document.body.getAttribute("data-refresh") || "0", 10);
  if (every > 0) {
    setInterval(function () {
      var a = document.activeElement;
      var busy = a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName);
      if (document.visibilityState !== "visible" || busy || document.querySelector("dialog[open], details[open] form")) return;
      window.location.reload();
    }, every * 1000);
  }
  /* Now (decision record 0014): the day's list becomes a timeline. Each slot is placed by its start and end (minutes
     since midnight) and its column among the ones it overlaps; a line marks the present minute and moves every 30 s.
     Dragging down the empty day (mouse or pen), or tapping it, picks a slot in 15-minute steps and opens the note box.
     Without this file the day stays a list in time order and the box above it adds slots. */
  var nowGrid = document.querySelector("[data-now-grid]");
  if (nowGrid) {
    var gStart = parseInt(nowGrid.getAttribute("data-start"), 10), gEnd = parseInt(nowGrid.getAttribute("data-end"), 10);
    var span = gEnd - gStart, slotsBox = nowGrid.querySelector(".now-slots"), HOUR_PX = 56;
    var pct = function (m) { return ((m - gStart) / span * 100) + "%"; };
    var hhmm = function (m) { m = ((m % 1440) + 1440) % 1440; return ("0" + Math.floor(m / 60)).slice(-2) + ":" + ("0" + (m % 60)).slice(-2); };
    nowGrid.classList.add("timeline");
    nowGrid.style.height = (span / 60 * HOUR_PX) + "px";
    nowGrid.querySelectorAll("[data-slot]").forEach(function (el) {
      var s = parseInt(el.getAttribute("data-start"), 10), e = parseInt(el.getAttribute("data-end"), 10);
      var col = parseInt(el.getAttribute("data-col"), 10) || 0, cols = parseInt(el.getAttribute("data-cols"), 10) || 1;
      el.style.top = pct(s);
      el.style.height = ((e - s) / span * 100) + "%";
      el.style.left = (col / cols * 100) + "%";
      el.style.width = (100 / cols) + "%";
      if (e - s < 60) el.classList.add("short");
    });
    var nowLine = nowGrid.querySelector("[data-now-line]");
    var placeLine = function () {
      if (!nowLine) return;
      var d = new Date(), m = d.getHours() * 60 + d.getMinutes();
      nowLine.hidden = m < gStart || m >= gEnd;
      nowLine.style.top = pct(m);
    };
    placeLine();
    setInterval(placeLine, 30000);
    var scroller = nowGrid.closest(".now-day");
    if (scroller && nowLine && !nowLine.hidden) scroller.scrollTop = Math.max(0, nowLine.offsetTop - scroller.clientHeight / 3);
    else if (scroller) scroller.scrollTop = Math.max(0, (8 * 60 - gStart) / 60 * HOUR_PX);

    var pick = document.querySelector("[data-now-pick]");
    var minuteAt = function (y) {
      var r = slotsBox.getBoundingClientRect();
      var m = gStart + (y - r.top) / r.height * span;
      return Math.max(gStart, Math.min(gEnd, Math.floor(m / 15) * 15));
    };
    var ghost = null, from = null, moved = false;
    var showGhost = function (a, b) {
      if (!ghost) { ghost = document.createElement("div"); ghost.className = "now-ghost"; slotsBox.appendChild(ghost); }
      ghost.style.top = pct(a);
      ghost.style.height = ((b - a) / span * 100) + "%";
      ghost.textContent = hhmm(a) + "–" + hhmm(b);
    };
    var openPick = function (a, b) {
      if (!pick || typeof pick.showModal !== "function") return;
      pick.querySelector("[data-pick-start]").value = hhmm(a);
      pick.querySelector("[data-pick-end]").value = hhmm(b);
      pick.querySelector("[data-pick-title]").textContent = "New slot " + hhmm(a) + "–" + hhmm(b);
      pick.showModal();
      var note = pick.querySelector('input[name="text"]');
      if (note) note.focus();
    };
    var range = function (y) {
      var m = minuteAt(y), a = Math.min(from, m), b = Math.max(from, m) + 15;
      return [a, Math.min(b, gEnd)];
    };
    var onBlank = function (e) { return !e.target.closest("[data-slot], a, button, details, input, select"); };
    slotsBox.addEventListener("pointerdown", function (e) {
      if (!onBlank(e) || e.button !== 0) return;
      from = minuteAt(e.clientY);
      moved = false;
      if (e.pointerType === "touch") return;                 /* a finger scrolls the day; a tap still picks below */
      slotsBox.setPointerCapture(e.pointerId);
      e.preventDefault();
      showGhost(from, from + 30);
    });
    slotsBox.addEventListener("pointermove", function (e) {
      if (from === null || !ghost || e.pointerType === "touch") return;
      moved = true;
      var r = range(e.clientY);
      showGhost(r[0], r[1]);
    });
    slotsBox.addEventListener("pointerup", function (e) {
      if (from === null) return;
      var r = moved && e.pointerType !== "touch" ? range(e.clientY) : [from, Math.min(from + 30, gEnd)];
      if (e.pointerType === "touch" && Math.abs(minuteAt(e.clientY) - from) > 15) { from = null; return; }   /* a scroll */
      from = null;
      if (ghost) { ghost.remove(); ghost = null; }
      if (r[1] > r[0]) openPick(r[0], r[1]);
    });
    slotsBox.addEventListener("pointercancel", function () { from = null; if (ghost) { ghost.remove(); ghost = null; } });
    if (pick) pick.addEventListener("click", function (e) {
      if (e.target.hasAttribute("data-pick-cancel") || e.target === pick) pick.close();
    });

    /* Full screen: body.now-full hides the menus and lets the day fill the window; the browser's own full screen is asked
       for too, when it exists. Remembered in localStorage so a wall screen that reloads comes back the same way. */
    var fullBtn = document.querySelector("[data-now-full]");
    if (fullBtn) {
      var fullRead = function () { try { return window.localStorage.getItem("now-full") === "1"; } catch (e) { return false; } };
      var fullWrite = function (on) { try { window.localStorage.setItem("now-full", on ? "1" : "0"); } catch (e) { /* not remembered */ } };
      var recentre = function () {
        if (scroller && nowLine && !nowLine.hidden) scroller.scrollTop = Math.max(0, nowLine.offsetTop - scroller.clientHeight / 3);
      };
      var setFull = function (on, fromBrowser) {
        document.body.classList.toggle("now-full", on);
        fullBtn.setAttribute("aria-pressed", on ? "true" : "false");
        fullBtn.textContent = on ? "Exit full screen" : "Full screen";
        fullWrite(on);
        if (!fromBrowser) {
          var root = document.documentElement;
          if (on && root.requestFullscreen && !document.fullscreenElement) { root.requestFullscreen().catch(function () { /* the page mode still works */ }); }
          else if (!on && document.fullscreenElement && document.exitFullscreen) { document.exitFullscreen().catch(function () { /* already out */ }); }
        }
        recentre();
      };
      fullBtn.hidden = false;
      if (fullRead()) setFull(true, true);
      fullBtn.addEventListener("click", function () { setFull(!document.body.classList.contains("now-full"), false); });
      document.addEventListener("fullscreenchange", function () {
        if (!document.fullscreenElement && document.body.classList.contains("now-full")) setFull(false, true);   /* Esc left it */
      });
      document.addEventListener("keydown", function (e) {
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        var a = document.activeElement, typing = a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable);
        if (e.key === "Escape" && document.body.classList.contains("now-full") && !document.querySelector("dialog[open]")) setFull(false, false);
        else if ((e.key === "f" || e.key === "F") && !typing && !document.querySelector("dialog[open]")) setFull(!document.body.classList.contains("now-full"), false);
      });
    }
  }

  /* My to-dos (central task T-41). The page's offset from UTC for quick add and due dates. */
  document.cookie = "tz_offset=" + (-new Date().getTimezoneOffset()) + "; path=/; max-age=31536000; samesite=lax; secure";   /* what "due today" means here */
  document.querySelectorAll("input[data-tz-offset]").forEach(function (el) { el.value = String(-new Date().getTimezoneOffset()); });

  /* Drag and drop on the to-do board: pointer events (mouse, pen and touch, from the card's handle; a mouse may also
     drag the card itself) and Alt+arrow keys on a focused card. Each move is saved as JSON with the page's CSRF token;
     when the save fails the card goes back and the message says why. Without this file the ◀▲▼▶ buttons move cards. */
  var todoBoard = document.querySelector("[data-todo-board]");
  if (todoBoard && window.fetch) {
    var msg = document.querySelector("[data-todo-msg]");
    var say = function (text) { if (!msg) return; msg.textContent = text || ""; msg.hidden = !text; };
    var columnOf = function (card) { return card.parentElement && card.parentElement.getAttribute("data-drop"); };
    var indexOf = function (card) {
      return Array.prototype.filter.call(card.parentElement.children, function (c) { return c.hasAttribute("data-todo"); }).indexOf(card);
    };
    var counts = function () {
      todoBoard.querySelectorAll("[data-col]").forEach(function (col) {
        var n = col.querySelectorAll("[data-todo]").length, c = col.querySelector("h2 .count");
        if (c) c.textContent = String(n);
        var empty = col.querySelector(".todo-empty");
        if (empty) empty.hidden = n > 0;
      });
    };
    var save = function (card, from) {
      var status = columnOf(card), position = indexOf(card);
      if (from.parent === card.parentElement && from.index === position) return;
      card.setAttribute("data-status", status);
      counts();
      fetch("/todos/" + card.getAttribute("data-todo") + "/move", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": todoBoard.getAttribute("data-csrf-token") },
        body: JSON.stringify({ status: status, position: status === "done" ? 0 : position })
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (body) {
          if (!r.ok) throw new Error(body.error || ("the move was not saved (" + r.status + ")"));
          say("");
          if (status === "done" || from.status === "done") window.location.reload();   /* repeats, done order */
        });
      }).catch(function (err) {
        from.parent.insertBefore(card, from.next && from.next.parentElement === from.parent ? from.next : null);
        card.setAttribute("data-status", from.status);
        counts();
        say("Not moved: " + err.message + ". Try again, or use the arrow buttons.");
      });
    };
    var place = function (card) {
      return { parent: card.parentElement, next: card.nextElementSibling, index: indexOf(card), status: card.getAttribute("data-status") };
    };

    var drag = null;
    todoBoard.addEventListener("pointerdown", function (e) {
      var card = e.target.closest("[data-todo]");
      if (!card || e.button !== 0) return;
      var handle = e.target.closest("[data-drag-handle]");
      if (!handle && (e.pointerType !== "mouse" || e.target.closest("a, button, input, select, textarea, form"))) return;
      drag = { card: card, from: place(card), x: e.clientX, y: e.clientY, on: false, id: e.pointerId };
    });
    todoBoard.addEventListener("pointermove", function (e) {
      if (!drag || e.pointerId !== drag.id) return;
      if (!drag.on) {
        if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) < 6) return;
        var r = drag.card.getBoundingClientRect();
        drag.on = true;
        drag.dx = drag.x - r.left; drag.dy = drag.y - r.top;
        drag.ph = document.createElement("div");
        drag.ph.className = "todo-placeholder";
        drag.ph.style.height = r.height + "px";
        drag.card.parentElement.insertBefore(drag.ph, drag.card);
        drag.card.style.width = r.width + "px";
        drag.card.classList.add("dragging");
        drag.card.style.position = "fixed";
        todoBoard.classList.add("drag-on");
        try { todoBoard.setPointerCapture(e.pointerId); } catch (err) { /* older browsers */ }
      }
      e.preventDefault();
      drag.card.style.left = (e.clientX - drag.dx) + "px";
      drag.card.style.top = (e.clientY - drag.dy) + "px";
      var under = document.elementFromPoint(e.clientX, e.clientY);
      var col = under && under.closest("[data-col]");
      if (!col) return;
      var drop = col.querySelector("[data-drop]");
      var before = null;
      Array.prototype.some.call(drop.querySelectorAll("[data-todo]"), function (c) {
        if (c === drag.card) return false;
        var b = c.getBoundingClientRect();
        if (e.clientY < b.top + b.height / 2) { before = c; return true; }
        return false;
      });
      drop.insertBefore(drag.ph, before);
    });
    var end = function (e, cancel) {
      if (!drag || e.pointerId !== drag.id) return;
      var d = drag; drag = null;
      if (!d.on) return;
      d.card.classList.remove("dragging");
      d.card.style.position = d.card.style.left = d.card.style.top = d.card.style.width = "";
      todoBoard.classList.remove("drag-on");
      if (cancel) { d.ph.remove(); return; }
      d.ph.parentElement.insertBefore(d.card, d.ph);
      d.ph.remove();
      save(d.card, d.from);
    };
    todoBoard.addEventListener("pointerup", function (e) { end(e, false); });
    todoBoard.addEventListener("pointercancel", function (e) { end(e, true); });
    todoBoard.addEventListener("click", function (e) {   /* a drag that ends on a link does not open it */
      if (e.target.closest(".dragging")) e.preventDefault();
    }, true);

    todoBoard.addEventListener("keydown", function (e) {
      var card = e.target.closest && e.target.closest("[data-todo]");
      if (!card || e.target !== card || !e.altKey || !/^Arrow(Up|Down|Left|Right)$/.test(e.key)) return;
      e.preventDefault();
      var from = place(card), drop = card.parentElement, cols = Array.prototype.slice.call(todoBoard.querySelectorAll("[data-drop]"));
      if (e.key === "ArrowUp" && card.previousElementSibling) drop.insertBefore(card, card.previousElementSibling);
      else if (e.key === "ArrowDown" && card.nextElementSibling) drop.insertBefore(card.nextElementSibling, card);
      else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        var i = cols.indexOf(drop) + (e.key === "ArrowLeft" ? -1 : 1);
        if (i < 0 || i >= cols.length) return;
        cols[i].insertBefore(card, cols[i].firstElementChild);
      } else return;
      card.focus();
      save(card, from);
    });
  }
  /* A to-do's chosen days: the Every day / Weekdays shortcuts tick the boxes and pick "On chosen days". */
  document.querySelectorAll("[data-repeat-days] [data-days]").forEach(function (b) {
    b.addEventListener("click", function () {
      var mask = b.getAttribute("data-days"), box = b.closest("[data-repeat-days]");
      box.querySelectorAll('input[name="days"]').forEach(function (c) { c.checked = mask.charAt(parseInt(c.value, 10)) === "1"; });
      var sel = document.querySelector("[data-repeats]");
      if (sel) sel.value = "days";
    });
  });
  document.querySelectorAll('[data-repeat-days] input[name="days"]').forEach(function (c) {
    c.addEventListener("change", function () { var sel = document.querySelector("[data-repeats]"); if (sel && c.checked) sel.value = "days"; });
  });
  /* Edit to-dos on the board (central task T-44): a side panel (a bottom sheet on phones) with the to-do's content,
     fields saved as you leave them, and quick edits on the cards (double-click or F2 renames; priority, estimate and
     due chips; ✓ done). Every change posts the same forms as without this file, with X-Todo-Panel, and swaps in the
     board's columns, the hours strip and the panel that come back. Without this file, links open the to-do's page. */
  var todoPanel = document.querySelector("[data-todo-panel]");
  var todoPanelBody = todoPanel && todoPanel.querySelector("[data-panel-body]");
  var todoCurrent = null, todoReturnFocus = null, todoChanged = false, todoClickTimer = null;

  function todoCsrf() {
    var b = document.querySelector("[data-todo-board]");
    var i = document.querySelector('input[name="csrf_token"]');
    return (b && b.getAttribute("data-csrf-token")) || (i && i.value) || "";
  }
  function todoUrl(n) {
    var u = new URL(window.location.href);
    if (n) u.searchParams.set("open", String(n)); else u.searchParams.delete("open");
    return u.pathname + u.search + u.hash;
  }
  function todoSay(text, saved) {
    if (!todoPanelBody) return;
    var msg = todoPanelBody.querySelector("[data-panel-msg]"), ok = todoPanelBody.querySelector("[data-panel-saved]");
    if (msg) { msg.textContent = text || ""; msg.hidden = !text; }
    if (ok) ok.textContent = saved ? "Saved ✓" : "";
  }
  function todoBoardMsg(text) {
    var m = document.querySelector("[data-todo-msg]");
    if (m) { m.textContent = text || ""; m.hidden = !text; }
  }
  function todoMark() {
    document.querySelectorAll("[data-todo].is-open").forEach(function (c) { c.classList.remove("is-open"); });
    var card = todoCurrent && document.querySelector('[data-todo="' + todoCurrent + '"]');
    if (card) card.classList.add("is-open");
  }
  function todoFill(html) {
    todoPanelBody.innerHTML = html;
    todoPanelBody.querySelectorAll("input[data-tz-offset]").forEach(function (el) { el.value = String(-new Date().getTimezoneOffset()); });
  }
  function todoApply(body, mode) {
    if (body.go) { window.location.href = body.go; return; }
    var board = document.querySelector("[data-todo-board]"), loadBox = document.querySelector("[data-todo-load]");
    if (board && body.columns !== undefined) board.innerHTML = body.columns;
    if (loadBox && body.load !== undefined) loadBox.innerHTML = body.load;
    todoChanged = true;
    if (body.closed) { todoClose(true); return; }
    if (todoPanelBody && body.panel && todoCurrent === body.number) {
      if (mode === "fields") {                     /* keep the fields being typed in; refresh the header only */
        var tmp = document.createElement("div"); tmp.innerHTML = body.panel;
        var fresh = tmp.querySelector("[data-panel-head]"), here = todoPanelBody.querySelector("[data-panel-head]");
        if (fresh && here) here.replaceWith(fresh);
      } else {
        todoFill(body.panel);
      }
    }
    todoMark();
    if (todoCurrent === body.number) todoSay(body.error || "", !body.error && mode === "fields");
    else todoBoardMsg(body.error || "");
  }
  function todoPost(url, data, mode) {
    return fetch(url, {
      method: "POST", credentials: "same-origin", body: data,
      headers: { "X-Todo-Panel": mode || "1", "X-CSRF-Token": todoCsrf(), "Accept": "application/json" }
    }).then(function (r) {
      return r.json().catch(function () { return { error: "not saved (" + r.status + ")" }; }).then(function (b) {
        if (!r.ok && !b.columns) {
          if (todoCurrent && todoPanel && !todoPanel.hidden) todoSay(b.error || "not saved"); else todoBoardMsg("Not saved: " + (b.error || r.status));
          return b;
        }
        todoApply(b, mode);
        return b;
      });
    }).catch(function () {
      var text = "Not saved: the connection failed. Try again.";
      if (todoCurrent && todoPanel && !todoPanel.hidden) todoSay(text); else todoBoardMsg(text);
    });
  }
  function todoPanelSubmit(form, mode, submitter) {
    var data = new FormData(form);
    if (submitter && submitter.name) data.append(submitter.name, submitter.value);
    return todoPost(form.action, data, mode);
  }
  function todoOpen(n, push) {
    if (!todoPanel || !window.fetch) { window.location.href = "/todos/" + n; return; }
    n = parseInt(n, 10);
    if (!todoCurrent) todoReturnFocus = document.activeElement;
    todoCurrent = n;
    fetch("/todos/" + n + "/panel", { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) throw new Error(String(r.status));
      return r.text();
    }).then(function (html) {
      todoFill(html);
      todoPanel.hidden = false;
      document.body.classList.add("todo-panel-open");
      todoMark();
      if (push) history.pushState({ todo: n }, "", todoUrl(n));
      var h = todoPanelBody.querySelector("h1");
      if (h) h.focus();
    }).catch(function () {
      todoCurrent = null;
      todoBoardMsg("That to-do could not be opened. It may have been deleted.");
    });
  }
  function todoClose(push) {
    if (!todoPanel || todoPanel.hidden) { todoCurrent = null; return; }
    var card = todoCurrent && document.querySelector('[data-todo="' + todoCurrent + '"]');
    todoPanel.hidden = true;
    todoPanelBody.innerHTML = "";
    document.body.classList.remove("todo-panel-open");
    todoCurrent = null;
    todoMark();
    if (push) history.pushState({}, "", todoUrl(null));
    if (todoChanged && !document.querySelector("[data-todo-board]")) { window.location.reload(); return; }   /* list view */
    var back = card || todoReturnFocus;
    if (back && back.focus) back.focus();
  }

  if (todoPanel && window.fetch && window.FormData) {
    document.documentElement.classList.add("js-todo");
    var openParam = new URL(window.location.href).searchParams.get("open");
    if (openParam && /^\d+$/.test(openParam)) todoOpen(openParam, false);
    window.addEventListener("popstate", function () {
      var n = new URL(window.location.href).searchParams.get("open");
      if (n && /^\d+$/.test(n)) todoOpen(n, false); else todoClose(false);
    });

    /* Open: a click on a card's title (one click; a double click renames instead). */
    document.addEventListener("click", function (e) {
      var a = e.target.closest("[data-todo-open]");
      if (a && !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button)) {
        e.preventDefault();
        if (a.isContentEditable) return;
        clearTimeout(todoClickTimer);
        var n = a.getAttribute("data-todo-open");
        todoClickTimer = setTimeout(function () { todoOpen(n, String(n) !== String(todoCurrent) || todoPanel.hidden); }, a.closest("[data-todo]") ? 230 : 0);
        return;
      }
      if (e.target.closest("[data-panel-close]")) { todoClose(true); return; }
      if (e.target.closest("[data-todo-panel] [data-days]")) {               /* Every day / Weekdays shortcuts */
        var form = e.target.closest("form");
        setTimeout(function () { if (form) todoPanelSubmit(form, "fields"); }, 0);
      }
    });

    /* Forms inside the panel and the cards' quick forms post with fetch. */
    document.addEventListener("submit", function (e) {
      var f = e.target;
      if (e.defaultPrevented) return;
      var inPanel = f.closest("[data-todo-panel]"), quick = f.hasAttribute("data-todo-quick");
      if (!inPanel && !quick) return;
      e.preventDefault();
      todoPanelSubmit(f, quick ? "fields" : "1", e.submitter);
    });

    /* Fields save as you leave them; the status menu moves at once. */
    document.addEventListener("change", function (e) {
      var f = e.target.form;
      if (!f || !f.closest("[data-todo-panel]")) return;
      if (f.hasAttribute("data-todo-edit")) { todoPanelSubmit(f, "fields"); return; }
      if (f.hasAttribute("data-todo-autosubmit")) todoPanelSubmit(f, "1");
    });

    /* Esc closes; Up and Down open the card above or below. */
    document.addEventListener("keydown", function (e) {
      if (todoPanel.hidden || document.querySelector("dialog[open]") || document.querySelector(".todo-picker")) return;
      var typing = /^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || "");
      if (e.key === "Escape") { e.preventDefault(); todoClose(true); return; }
      if (typing || e.altKey || !/^Arrow(Up|Down)$/.test(e.key) || !todoCurrent) return;
      var cards = Array.prototype.slice.call(document.querySelectorAll("[data-todo]"));
      var i = cards.findIndex(function (c) { return c.getAttribute("data-todo") === String(todoCurrent); });
      var next = cards[i + (e.key === "ArrowUp" ? -1 : 1)];
      if (i < 0 || !next) return;
      e.preventDefault();
      todoOpen(next.getAttribute("data-todo"), false);
      history.replaceState({ todo: next.getAttribute("data-todo") }, "", todoUrl(next.getAttribute("data-todo")));
    });

    /* Rename in place: double-click a card's title, or F2 on a focused card. Enter saves, Esc cancels. */
    function todoRename(card) {
      var a = card.querySelector("[data-todo-open]");
      if (!a || a.isContentEditable) return;
      clearTimeout(todoClickTimer);
      var before = a.textContent, n = card.getAttribute("data-todo"), done = false;
      a.contentEditable = "true";
      a.classList.add("renaming");
      a.focus();
      var range = document.createRange(); range.selectNodeContents(a);
      var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      function finish(save) {
        if (done) return; done = true;
        a.contentEditable = "false"; a.classList.remove("renaming");
        var title = a.textContent.replace(/\s+/g, " ").trim();
        if (!save || !title || title === before) { a.textContent = before; return; }
        var data = new FormData(); data.append("csrf_token", todoCsrf()); data.append("title", title);
        todoPost("/todos/" + n, data, "fields");
      }
      a.addEventListener("keydown", function k(e) {
        if (e.key === "Enter") { e.preventDefault(); a.removeEventListener("keydown", k); finish(true); }
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); a.removeEventListener("keydown", k); finish(false); }
      });
      a.addEventListener("blur", function () { finish(true); }, { once: true });
    }
    document.addEventListener("dblclick", function (e) {
      var a = e.target.closest("[data-todo] [data-todo-open]");
      if (a) { e.preventDefault(); todoRename(a.closest("[data-todo]")); }
    });
    document.addEventListener("keydown", function (e) {
      var card = e.target.closest && e.target.closest("[data-todo]");
      if (e.key === "F2" && card && e.target === card) { e.preventDefault(); todoRename(card); }
      if (e.key === "Enter" && card && e.target === card) { e.preventDefault(); todoOpen(card.getAttribute("data-todo"), true); }
    });

    /* Chips: a small picker for priority, estimate or due date. */
    var picker = null;
    function closePicker() { if (picker) { picker.remove(); picker = null; } }
    function isoDay(d) { return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); }
    function quickSave(n, fields) {
      var data = new FormData(); data.append("csrf_token", todoCsrf());
      Object.keys(fields).forEach(function (k) { data.append(k, fields[k]); });
      closePicker();
      return todoPost("/todos/" + n, data, "fields");
    }
    function addButton(box, label, onClick, cls) {
      var b = document.createElement("button"); b.type = "button"; b.className = "todo-pick" + (cls ? " " + cls : "");
      b.textContent = label; b.addEventListener("click", onClick); box.appendChild(b); return b;
    }
    document.addEventListener("click", function (e) {
      var chip = e.target.closest("[data-chip]");
      if (picker && !e.target.closest(".todo-picker") && !chip) closePicker();
      if (!chip) return;
      e.preventDefault();
      closePicker();
      var n = chip.closest("[data-todo]").getAttribute("data-todo"), kind = chip.getAttribute("data-chip");
      picker = document.createElement("div");
      picker.className = "todo-picker"; picker.setAttribute("role", "dialog");
      picker.setAttribute("aria-label", { priority: "Priority", est: "Estimate", due: "Due date" }[kind]);
      if (kind === "priority") {
        [1, 2, 3, 4].forEach(function (p) { addButton(picker, "P" + p, function () { quickSave(n, { priority: String(p) }); }, "p" + p); });
        addButton(picker, "None", function () { quickSave(n, { priority: "" }); });
      } else if (kind === "est") {
        [["¼ h", "0.25"], ["½ h", "0.5"], ["1 h", "1"], ["2 h", "2"], ["4 h", "4"], ["8 h", "8"]].forEach(function (x) {
          addButton(picker, x[0], function () { quickSave(n, { est: x[1] }); });
        });
        var inp = document.createElement("input"); inp.type = "text"; inp.placeholder = "1h30m"; inp.size = 6;
        inp.setAttribute("aria-label", "Estimate in hours"); inp.value = chip.getAttribute("data-value") || "";
        inp.addEventListener("keydown", function (k) {
          if (k.key === "Enter") { k.preventDefault(); quickSave(n, { est: inp.value }); }
          if (k.key === "Escape") closePicker();
        });
        picker.appendChild(inp);
        addButton(picker, "Clear", function () { quickSave(n, { est: "" }); });
      } else {
        var today = new Date(), tomorrow = new Date(today.getTime() + 864e5), mon = new Date(today.getTime());
        mon.setDate(today.getDate() + ((8 - today.getDay()) % 7 || 7));
        addButton(picker, "Today", function () { quickSave(n, { due_on: isoDay(today) }); });
        addButton(picker, "Tomorrow", function () { quickSave(n, { due_on: isoDay(tomorrow) }); });
        addButton(picker, "Next Mon", function () { quickSave(n, { due_on: isoDay(mon) }); });
        var day = document.createElement("input"); day.type = "date"; day.value = chip.getAttribute("data-value") || "";
        day.setAttribute("aria-label", "Due date");
        day.addEventListener("change", function () { if (day.value) quickSave(n, { due_on: day.value }); });
        picker.appendChild(day);
        addButton(picker, "Clear", function () { quickSave(n, { due_on: "", due_time: "" }); });
      }
      document.body.appendChild(picker);
      var r = chip.getBoundingClientRect();
      picker.style.top = (window.scrollY + r.bottom + 4) + "px";
      picker.style.left = Math.max(8, Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - picker.offsetWidth - 8)) + "px";
      var first = picker.querySelector("button, input"); if (first) first.focus();
      picker.addEventListener("keydown", function (k) { if (k.key === "Escape") { closePicker(); chip.focus(); } });
    });
  }

  /* Project tasks open in a side panel over the board or list (central task T-55). The panel shows the task page's
     [data-task-body], so it has the same forms and rights; a form in it posts with fetch, shows the page that comes back
     and refreshes the board. Without this file, links open the task's page. */
  var taskPanel = document.querySelector("[data-task-panel]");
  var taskBox = taskPanel && taskPanel.querySelector("[data-task-panel-body]");
  var taskCurrent = null, taskFocus = null, taskTimer = null, taskAsk = 0;

  function taskPage(n) { return taskPanel.getAttribute("data-base") + "/" + n; }
  function taskUrl(n) {
    var u = new URL(window.location.href);
    if (u.pathname !== taskPanel.getAttribute("data-base")) u = new URL(taskPanel.getAttribute("data-base"), u);   /* a refused quick add */
    if (n) u.searchParams.set("open", String(n)); else u.searchParams.delete("open");
    return u.pathname + u.search;
  }
  function taskSay(text) {
    var m = document.querySelector("[data-task-msg]");
    if (m) { m.textContent = text || ""; m.hidden = !text; if (text) m.scrollIntoView({ block: "nearest" }); }
  }
  function taskMark() {
    document.querySelectorAll("[data-task].is-open").forEach(function (c) { c.classList.remove("is-open"); });
    var card = taskCurrent && document.querySelector('[data-task="' + taskCurrent + '"]');
    if (card) card.classList.add("is-open");
    return card;
  }
  function taskLive() {                              /* the live part of a task being built, as on its page */
    clearTimeout(taskTimer);
    var box = taskBox.querySelector("#task-live"), every = box ? parseInt(box.getAttribute("data-live-every") || "0", 10) : 0;
    if (!every) return;
    taskTimer = setTimeout(function () {
      fetch(box.getAttribute("data-live-url"), { credentials: "same-origin" }).then(function (r) {
        if (r.headers.get("X-Live") === "off") box.removeAttribute("data-live-every");
        return r.ok ? r.text() : null;
      }).then(function (html) { if (html !== null && box.isConnected) box.innerHTML = html; taskLive(); }).catch(taskLive);
    }, every * 1000);
  }
  function taskFill(html) {                          /* false: the answer is not a task page (signed out, a confirm page) */
    var body = new DOMParser().parseFromString(html, "text/html").querySelector("[data-task-body]");
    if (!body) return false;
    taskBox.textContent = "";
    taskBox.appendChild(document.importNode(body, true));
    taskLive();
    return true;
  }
  function taskShow(n, push) {
    n = parseInt(n, 10);
    var ask = ++taskAsk;
    if (taskPanel.hidden) taskFocus = document.activeElement;
    fetch(taskPage(n), { credentials: "same-origin" }).then(function (r) {
      return r.text().then(function (html) {
        if (ask !== taskAsk) return;                 /* another task was asked for meanwhile */
        if (!r.ok || !taskFill(html)) { window.location.href = taskPage(n); return; }
        taskCurrent = n;
        taskPanel.hidden = false;
        taskPanel.scrollTop = 0;
        taskPanel.querySelector("[data-task-page]").href = taskPage(n);
        document.body.classList.add("todo-panel-open");
        taskMark();
        taskSay("");
        if (push === "replace") history.replaceState({}, "", taskUrl(n));
        else if (push) history.pushState({}, "", taskUrl(n));
        taskBox.focus({ preventScroll: true });
      });
    }).catch(function () { if (ask === taskAsk) taskSay("The task could not be opened: the connection failed. Try again."); });
  }
  function taskClose(push) {
    taskAsk++;
    if (taskPanel.hidden) return;
    var card = taskMark();
    taskPanel.hidden = true;
    taskBox.textContent = "";
    clearTimeout(taskTimer);
    document.body.classList.remove("todo-panel-open");
    taskCurrent = null;
    taskMark();
    if (push) history.pushState({}, "", taskUrl(null));
    var back = (card && card.querySelector("[data-task-open]")) || taskFocus;
    if (back && back.focus) back.focus();
  }
  function taskRefreshBoard(after) {
    fetch(taskUrl(null), { credentials: "same-origin" }).then(function (r) { return r.ok ? r.text() : ""; }).then(function (html) {
      var fresh = new DOMParser().parseFromString(html, "text/html").querySelector("[data-task-board]");
      var here = document.querySelector("[data-task-board]");
      if (fresh && here) {
        var shut = Array.prototype.map.call(here.querySelectorAll("details.lane:not([open])"), function (d) { return d.getAttribute("data-lane-key"); });
        fresh.querySelectorAll("details.lane").forEach(function (d) { if (shut.indexOf(d.getAttribute("data-lane-key")) >= 0) d.open = false; });
        here.replaceWith(document.importNode(fresh, true)); taskMark();
        if (after) after();
      }
    }).catch(function () {});
  }
  function taskSubmit(form, submitter) {
    var data = new FormData(form), n = taskCurrent;
    if (submitter && submitter.name) data.append(submitter.name, submitter.value);
    if (form.getAttribute("data-sending")) return;   /* one press, one post */
    form.setAttribute("data-sending", "1");
    fetch(form.getAttribute("action"), { method: "POST", credentials: "same-origin", body: data }).then(function (r) {
      return r.text().then(function (html) {
        if (n !== taskCurrent) { taskRefreshBoard(); return; }
        if (!taskFill(html)) { window.location.href = taskPage(n); return; }
        taskPanel.scrollTop = 0;
        taskRefreshBoard();
      });
    }).catch(function () {
      form.removeAttribute("data-sending");
      taskSay("Not saved: the connection failed. Try again.");
    });
  }
  if (taskPanel && window.fetch && window.FormData && window.DOMParser) {
    var taskParam = new URL(window.location.href).searchParams.get("open");
    if (taskParam && /^\d+$/.test(taskParam)) taskShow(taskParam, false);
    window.addEventListener("popstate", function () {
      var n = new URL(window.location.href).searchParams.get("open");
      if (n && /^\d+$/.test(n)) taskShow(n, false); else taskClose(false);
    });
    document.addEventListener("click", function (e) {
      var a = e.target.closest("[data-task-open]");
      if (a && !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button)) {
        e.preventDefault();
        taskShow(a.getAttribute("data-task-open"), true);
      } else if (e.target.closest("[data-task-close]")) taskClose(true);
    });
    document.addEventListener("submit", function (e) {
      if (e.defaultPrevented || !e.target.closest("[data-task-panel]") || e.target.method !== "post") return;
      e.preventDefault();
      taskSubmit(e.target, e.submitter);
    });
    document.addEventListener("keydown", function (e) {
      if (taskPanel.hidden || document.querySelector("dialog[open]")) return;
      if (e.key === "Escape") { e.preventDefault(); taskClose(true); return; }
      if (/^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || "") || e.altKey || !/^Arrow(Up|Down)$/.test(e.key)) return;
      var cards = Array.prototype.slice.call(document.querySelectorAll("[data-task]"));
      var i = cards.findIndex(function (c) { return c.getAttribute("data-task") === String(taskCurrent); });
      var next = cards[i + (e.key === "ArrowUp" ? -1 : 1)];
      if (i < 0 || !next) return;
      e.preventDefault();
      taskShow(next.getAttribute("data-task"), "replace");
    });
  }
  /* The board grouped by priority (phase 3): a card you may change is dragged with a mouse or pen to another priority
     lane, in its own column (runners move cards between columns), or moved with Alt+Up/Down when focused. The move
     shows at once and is saved to the task's edit route as JSON; when that fails the card goes back and the message says
     why. Touch screens and pages without this file change the priority on the task page. */
  if (taskPanel && window.fetch && window.FormData) {
    var laneDrag = null, laneJustDropped = false;
    var laneBox = function () { return document.querySelector('.lanes[data-lanes="priority"]'); };
    var laneSave = function (card, from, cell) {
      var box = laneBox(), lane = cell.getAttribute("data-lane"), data = new FormData();
      data.append("csrf_token", box.getAttribute("data-csrf-token"));
      data.append("priority", lane === "none" ? "" : lane);
      card.classList.add("saving");
      fetch(box.getAttribute("data-edit-base") + "/" + card.getAttribute("data-task") + "/edit", {
        method: "POST", credentials: "same-origin", body: data, headers: { "X-Task-Board": "1", "Accept": "application/json" }
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (b) {
          if (!r.ok) throw new Error(b.error || ("not saved (" + r.status + ")"));
          taskSay("");
          var focused = document.activeElement === card, n = card.getAttribute("data-task");
          taskRefreshBoard(function () {                        /* the priority icon, the lane counts */
            var again = focused && document.querySelector('.lanes [data-task="' + n + '"]');
            if (again) again.focus();
          });
        });
      }).catch(function (err) {
        card.classList.remove("saving");
        from.parent.insertBefore(card, from.next && from.next.parentElement === from.parent ? from.next : null);
        taskSay("Priority not changed: " + (err && err.message || "the connection failed") + ".");
      });
    };
    var laneOk = function (cell, from) {
      return cell && cell.getAttribute("data-col") === from.parent.getAttribute("data-col");
    };
    var laneMark = function (cell, ok) {
      document.querySelectorAll(".lane-cell.drop-ok, .lane-cell.drop-no").forEach(function (c) { c.classList.remove("drop-ok", "drop-no"); });
      if (cell) cell.classList.add(ok ? "drop-ok" : "drop-no");
    };
    document.addEventListener("pointerdown", function (e) {
      var card = e.target.closest('.lanes[data-lanes="priority"] [data-can-edit]');
      if (!card || e.button !== 0 || e.pointerType === "touch" || e.target.closest("button, input, select, textarea")) return;
      laneDrag = { card: card, from: { parent: card.parentElement, next: card.nextElementSibling }, x: e.clientX, y: e.clientY, on: false, id: e.pointerId };
    });
    document.addEventListener("pointermove", function (e) {
      var d = laneDrag;
      if (!d || e.pointerId !== d.id) return;
      if (!d.on) {
        if (Math.abs(e.clientX - d.x) + Math.abs(e.clientY - d.y) < 6) return;
        var r = d.card.getBoundingClientRect();
        d.on = true; d.dx = d.x - r.left; d.dy = d.y - r.top;
        d.ph = document.createElement("div");
        d.ph.className = "todo-placeholder";
        d.ph.style.height = r.height + "px";
        d.card.parentElement.insertBefore(d.ph, d.card);
        d.card.style.width = r.width + "px";
        d.card.style.position = "fixed";
        d.card.classList.add("dragging");
        laneBox().classList.add("drag-on");
      }
      e.preventDefault();
      d.card.style.left = (e.clientX - d.dx) + "px";
      d.card.style.top = (e.clientY - d.dy) + "px";
      var under = document.elementFromPoint(e.clientX, e.clientY);
      var cell = under && under.closest(".lane-cell");
      var ok = laneOk(cell, d.from);
      laneMark(cell, ok);
      if (ok && d.ph.parentElement !== cell) cell.appendChild(d.ph);
    });
    var laneEnd = function (e, cancel) {
      var d = laneDrag;
      if (!d || e.pointerId !== d.id) return;
      laneDrag = null;
      if (!d.on) return;
      laneJustDropped = true;
      setTimeout(function () { laneJustDropped = false; }, 0);
      d.card.classList.remove("dragging");
      d.card.style.position = d.card.style.left = d.card.style.top = d.card.style.width = "";
      var box = laneBox();
      if (box) box.classList.remove("drag-on");
      laneMark(null);
      var cell = d.ph.parentElement;
      d.ph.remove();
      if (cancel || cell === d.from.parent) return;
      cell.appendChild(d.card);
      laneSave(d.card, d.from, cell);
    };
    document.addEventListener("pointerup", function (e) { laneEnd(e, false); });
    document.addEventListener("pointercancel", function (e) { laneEnd(e, true); });
    document.addEventListener("click", function (e) {      /* a drop on the title link does not open the task */
      if (laneJustDropped) { e.preventDefault(); e.stopPropagation(); }
    }, true);
    document.addEventListener("keydown", function (e) {
      var card = e.target.closest && e.target.closest('.lanes[data-lanes="priority"] [data-can-edit]');
      if (!card || e.target !== card || !e.altKey || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
      e.preventDefault();
      var col = card.parentElement.getAttribute("data-col");
      var cells = Array.prototype.slice.call(laneBox().querySelectorAll('.lane-cell[data-col="' + col + '"]'));
      var to = cells[cells.indexOf(card.parentElement) + (e.key === "ArrowUp" ? -1 : 1)];
      if (!to) return;
      var from = { parent: card.parentElement, next: card.nextElementSibling };
      var lane = to.closest("details.lane");
      if (lane) lane.open = true;
      to.appendChild(card);
      card.focus();
      laneSave(card, from, to);
    });
  }

  /* Toasts (phase 4): a short message at the bottom, gone after 5 s unless hovered or focused; `undo` adds an Undo
     button. Errors stay in the page's own message line (role=alert). */
  var toastBox = document.querySelector("[data-toasts]");
  function toast(text, undo) {
    if (!toastBox) return;
    var t = document.createElement("div"), timer = null;
    t.className = "toast";
    var span = document.createElement("span"); span.textContent = text; t.appendChild(span);
    var gone = function () { if (timer) clearTimeout(timer); t.remove(); };
    if (undo) {
      var b = document.createElement("button"); b.type = "button"; b.className = "toast-undo"; b.textContent = "Undo";
      b.addEventListener("click", function () { gone(); undo(); });
      t.appendChild(b);
    }
    var x = document.createElement("button"); x.type = "button"; x.className = "toast-x"; x.setAttribute("aria-label", "Dismiss");
    x.textContent = "×"; x.addEventListener("click", gone); t.appendChild(x);
    var later = function () { timer = setTimeout(gone, 5000); };
    t.addEventListener("mouseenter", function () { clearTimeout(timer); });
    t.addEventListener("mouseleave", later);
    t.addEventListener("focusin", function () { clearTimeout(timer); });
    t.addEventListener("focusout", later);
    while (toastBox.children.length >= 3) toastBox.firstElementChild.remove();
    toastBox.appendChild(t);
    later();
  }

  /* Editing on the card (phase 4): on a card you may change, the title (pencil), priority, due date and assignee are
     buttons (data-tchip) that open a small editor. Saves go to the task's edit route as JSON (X-Task-Board: 1) and
     offer Undo; giving a task to someone else asks first (the server's own question) and has no Undo, because work
     goes back one step. Pages without this file edit on the task page. */
  var cardInfo = document.querySelector("[data-card-base]");
  if (cardInfo && taskPanel && window.fetch && window.FormData) {
    var cardBase = cardInfo.getAttribute("data-card-base"), cardPick = null;
    var cardPost = function (n, path, fields) {
      var data = new FormData();
      data.append("csrf_token", cardInfo.getAttribute("data-card-csrf"));
      Object.keys(fields).forEach(function (k) { data.append(k, fields[k] == null ? "" : String(fields[k])); });
      return fetch(cardBase + "/" + n + "/" + path, {
        method: "POST", credentials: "same-origin", body: data, headers: { "X-Task-Board": "1", "Accept": "application/json" }
      }).then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (b) { return { status: r.status, ok: r.ok, body: b }; });
      });
    };
    var cardRefresh = function (n, focusChip) {
      taskRefreshBoard(function () {
        var card = document.querySelector('[data-task="' + n + '"]');
        var target = card && (focusChip && card.querySelector('[data-tchip="' + focusChip + '"]') || card);
        if (target) target.focus();
      });
    };
    var NAMES = { title: "Title", priority: "Priority", due_on: "Due date" };
    var closeCardPick = function (back) {
      if (!cardPick) return;
      var anchor = cardPick.anchor;
      cardPick.el.remove(); cardPick = null;
      if (back && anchor && document.contains(anchor)) anchor.focus();
    };
    var cardSave = function (n, fields, chip) {
      closeCardPick();
      return cardPost(n, "edit", fields).then(function (res) {
        if (!res.ok) throw new Error(res.body.error || ("not saved (" + res.status + ")"));
        taskSay("");
        var undo = res.body.undo || {}, keys = Object.keys(undo);
        if (keys.length) {
          toast(NAMES[keys[0]] + " of T-" + n + " saved.", function () {
            cardPost(n, "edit", undo).then(function (r) {
              if (!r.ok) throw new Error(r.body.error || "not undone");
              toast("Undone.");
              cardRefresh(n, chip);
            }).catch(function (err) { taskSay("Not undone: " + err.message + "."); });
          });
        }
        cardRefresh(n, chip);
      }).catch(function (err) { taskSay("T-" + n + " not saved: " + (err && err.message || "the connection failed") + "."); });
    };
    var pickButton = function (box, label, onClick, cls) {
      var b = document.createElement("button"); b.type = "button"; b.className = "todo-pick" + (cls ? " " + cls : "");
      b.textContent = label; b.addEventListener("click", onClick); box.appendChild(b); return b;
    };
    var isoDay = function (d) {
      return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    };
    var openCardPick = function (chip, label) {
      closeCardPick();
      var el = document.createElement("div");
      el.className = "todo-picker tpicker"; el.setAttribute("role", "dialog"); el.setAttribute("aria-label", label);
      document.body.appendChild(el);
      cardPick = { el: el, anchor: chip };
      el.addEventListener("keydown", function (k) { if (k.key === "Escape") { k.stopPropagation(); closeCardPick(true); } });
      return el;
    };
    var placePick = function () {
      var r = cardPick.anchor.getBoundingClientRect(), el = cardPick.el;
      el.style.top = (window.scrollY + r.bottom + 4) + "px";
      el.style.left = Math.max(8, Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - el.offsetWidth - 8)) + "px";
      var first = el.querySelector("button, input"); if (first) first.focus();
    };
    var people = function () {
      var t = document.querySelector("template[data-card-people]");
      return t ? Array.prototype.map.call(t.content.querySelectorAll("option"), function (o) {
        return { id: o.value, email: o.getAttribute("data-email"), name: o.textContent };
      }) : [];
    };
    var giveTo = function (n, value, name, el) {
      var send = function (fields) {
        return cardPost(n, "release", fields).then(function (res) {
          if (res.status === 409 && res.body.confirm) {              /* ask first, in the picker */
            el.textContent = "";
            var q = document.createElement("p"); q.className = "tpicker-q"; q.textContent = res.body.confirm; el.appendChild(q);
            var d = document.createElement("p"); d.className = "muted small"; d.textContent = res.body.detail || ""; el.appendChild(d);
            pickButton(el, res.body.action || "Confirm", function () { send({ assignee: value, confirm: "1" }); }, "primary");
            pickButton(el, "Cancel", function () { closeCardPick(true); });
            el.querySelector("button").focus();
            return;
          }
          if (!res.ok) throw new Error(res.body.error || ("not saved (" + res.status + ")"));
          closeCardPick();
          taskSay("");
          toast(value === "pool" ? "T-" + n + " is back in the pool." : "T-" + n + " given to " + name + ".");
          cardRefresh(n, "assignee");
        }).catch(function (err) { closeCardPick(); taskSay("T-" + n + " not reassigned: " + (err && err.message || "the connection failed") + "."); });
      };
      send({ assignee: value });
    };
    var renameCard = function (card, n) {
      var link = card.querySelector(".tcard-title");
      if (!link || card.querySelector(".tcard-rename")) return;
      var old = link.textContent, done = false;
      var inp = document.createElement("input");
      inp.type = "text"; inp.className = "tcard-rename"; inp.value = old; inp.maxLength = 200;
      inp.setAttribute("aria-label", "New title for T-" + n);
      link.hidden = true;
      link.parentElement.insertBefore(inp, link);
      inp.focus(); inp.select();
      var finish = function (save) {
        if (done) return;
        done = true;
        var v = inp.value.trim();
        inp.remove(); link.hidden = false;
        if (save && v && v !== old) { link.textContent = v; cardSave(n, { title: v }, "title"); }
        else { var pen = card.querySelector('[data-tchip="title"]'); if (pen) pen.focus(); }
      };
      inp.addEventListener("keydown", function (k) {
        if (k.key === "Enter") { k.preventDefault(); finish(true); }
        if (k.key === "Escape") { k.preventDefault(); k.stopPropagation(); finish(false); }
      });
      inp.addEventListener("blur", function () { finish(true); });
    };
    document.addEventListener("click", function (e) {
      if (cardPick && !e.target.closest(".tpicker") && !e.target.closest("[data-tchip]")) closeCardPick();
      var chip = e.target.closest("[data-tchip]");
      if (!chip) return;
      var card = chip.closest("[data-task][data-can-edit]");
      if (!card) return;
      e.preventDefault(); e.stopPropagation();
      var n = card.getAttribute("data-task"), kind = chip.getAttribute("data-tchip");
      if (cardPick && cardPick.anchor === chip) { closeCardPick(true); return; }
      if (kind === "title") { closeCardPick(); renameCard(card, n); return; }
      var el;
      if (kind === "priority") {
        el = openCardPick(chip, "Priority of T-" + n);
        var now = card.getAttribute("data-priority");
        [1, 2, 3, 4].forEach(function (p) {
          var b = pickButton(el, "P" + p, function () { cardSave(n, { priority: String(p) }, "priority"); }, "p" + p);
          if (now === String(p)) b.setAttribute("aria-pressed", "true");
        });
        pickButton(el, "None", function () { cardSave(n, { priority: "" }, "priority"); });
      } else if (kind === "due") {
        el = openCardPick(chip, "Due date of T-" + n);
        var today = new Date(), tomorrow = new Date(today), mon = new Date(today);
        tomorrow.setDate(today.getDate() + 1);
        mon.setDate(today.getDate() + ((8 - today.getDay()) % 7 || 7));
        pickButton(el, "Today", function () { cardSave(n, { due_on: isoDay(today) }, "due"); });
        pickButton(el, "Tomorrow", function () { cardSave(n, { due_on: isoDay(tomorrow) }, "due"); });
        pickButton(el, "Next Mon", function () { cardSave(n, { due_on: isoDay(mon) }, "due"); });
        var day = document.createElement("input"); day.type = "date"; day.setAttribute("aria-label", "Pick a date");
        day.value = card.getAttribute("data-due-on") || "";
        day.addEventListener("change", function () { if (day.value) cardSave(n, { due_on: day.value }, "due"); });
        el.appendChild(day);
        if (card.getAttribute("data-due-on")) pickButton(el, "Clear", function () { cardSave(n, { due_on: "" }, "due"); });
      } else if (kind === "assignee") {
        el = openCardPick(chip, "Assignee of T-" + n);
        var current = (card.getAttribute("data-assignee") || "").toLowerCase();
        var me = cardInfo.getAttribute("data-card-me");
        people().forEach(function (m) {
          if (m.email.toLowerCase() === current) return;
          pickButton(el, m.id === me ? "Me" : m.name, function () { giveTo(n, m.id, m.id === me ? "you" : m.name, el); });
        });
        if (current) pickButton(el, "Pool", function () { giveTo(n, "pool", "", el); });
        if (!el.children.length) {
          var none = document.createElement("p"); none.className = "muted small"; none.textContent = "Nobody else can run tasks here.";
          el.appendChild(none);
        }
      }
      if (el) placePick();
    }, true);
  }

  /* The board reloads in place (phase 4b): a filter, people chip, Group by or search sends the toolbar's form, and the
     board and toolbar are swapped from the fetched page while grey placeholder cards stand in; the address changes
     with history.pushState, and Back reloads the board the same way. Anything going wrong falls back to a normal page
     load. The task panel's own refresh (taskRefreshBoard) stays silent. */
  var boardForm = function () { return document.querySelector("form[data-board-filters]"); };
  if (boardForm() && taskPanel && window.fetch && window.DOMParser && window.history && window.history.pushState) {
    var boardQuery = function (href) { var u = new URL(href, window.location.href); u.searchParams.delete("open"); return u.search; };
    var boardShown = boardQuery(window.location.href);
    var skeleton = function () {
      var board = document.querySelector("[data-task-board]");
      if (!board) return;
      board.classList.add("loading");
      board.setAttribute("aria-busy", "true");
      board.querySelectorAll(".board-col, .lane-cell").forEach(function (col) {
        for (var i = 0; i < (col.classList.contains("lane-cell") ? 1 : 3); i++) {
          var sk = document.createElement("div"); sk.className = "tcard-skel"; sk.setAttribute("aria-hidden", "true"); col.appendChild(sk);
        }
      });
    };
    var loadBoard = function (href, push) {
      var focusId = document.activeElement && document.activeElement.id;
      skeleton();
      return fetch(href, { credentials: "same-origin" }).then(function (r) {
        if (!r.ok) throw new Error(String(r.status));
        return r.text();
      }).then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        var fresh = doc.querySelector("[data-task-board]"), bar = doc.querySelector(".board-toolbar");
        var here = document.querySelector("[data-task-board]"), hereBar = document.querySelector(".board-toolbar");
        if (!fresh || !bar || !here || !hereBar) throw new Error("no board");
        here.replaceWith(document.importNode(fresh, true));
        hereBar.replaceWith(document.importNode(bar, true));
        var next = doc.querySelector("form.todo-quick input[name=next]"), nextHere = document.querySelector("form.todo-quick input[name=next]");
        if (next && nextHere) nextHere.value = next.value;
        if (push) window.history.pushState(null, "", href);
        boardShown = boardQuery(href);
        taskMark();
        var again = focusId && document.getElementById(focusId);
        if (again) again.focus();
      }).catch(function () { window.location.href = href; });
    };
    document.addEventListener("submit", function (e) {
      var form = e.target;
      if (!form.hasAttribute || !form.hasAttribute("data-board-filters")) return;
      e.preventDefault();
      var u = new URL(form.action, window.location.href);
      new FormData(form).forEach(function (v, k) { if (v !== "") u.searchParams.append(k, v); });
      var open = new URL(window.location.href).searchParams.get("open");
      if (open) u.searchParams.set("open", open);
      loadBoard(u.pathname + u.search, true);
    });
    window.addEventListener("popstate", function () {
      if (boardQuery(window.location.href) !== boardShown) loadBoard(window.location.pathname + window.location.search, false);
    });
  }

  /* Keyboard shortcuts on the board (phase 4b): c adds a task, / searches, j and k move between cards, Enter opens
     the focused card, ? lists them. Off while typing, with a modifier key, or while a dialog or picker is open. */
  var keys = document.querySelector("dialog[data-keys]");
  if (keys && taskPanel) {
    document.addEventListener("keydown", function (e) {
      var a = document.activeElement || {};
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName || "") || a.isContentEditable) return;
      if (document.querySelector("dialog[open]") || document.querySelector(".tpicker, .todo-picker")) return;
      var cardHere = a.closest && a.closest("[data-task-board] [data-task]");
      if (e.key === "Enter" && cardHere && a === cardHere) {
        e.preventDefault();
        taskShow(cardHere.getAttribute("data-task"), true);
        return;
      }
      if (e.key === "?") { e.preventDefault(); keys.showModal(); return; }
      if (e.key === "/") {
        var q = document.getElementById("task-q");
        if (q) { e.preventDefault(); q.focus(); q.select(); }
        return;
      }
      if (e.key === "c") {
        var quick = document.getElementById("task-quick"), add = document.querySelector(".col-add");
        if (quick) { e.preventDefault(); quick.focus(); } else if (add) { e.preventDefault(); window.location.href = add.href; }
        return;
      }
      if (e.key !== "j" && e.key !== "k") return;
      var cards = Array.prototype.filter.call(document.querySelectorAll("[data-task-board] [data-task]"), function (c) {
        return c.offsetParent !== null;                          /* not in a folded lane */
      });
      if (!cards.length) return;
      e.preventDefault();
      var from = cardHere || (taskCurrent && document.querySelector('[data-task-board] [data-task="' + taskCurrent + '"]'));
      var i = cards.indexOf(from);
      var to = cards[i < 0 ? 0 : Math.max(0, Math.min(cards.length - 1, i + (e.key === "j" ? 1 : -1)))];
      to.focus();
      to.scrollIntoView({ block: "nearest", inline: "nearest" });
      if (!taskPanel.hidden) taskShow(to.getAttribute("data-task"), "replace");
    });
  }
})();
