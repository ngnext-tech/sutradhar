// Copyright 2026 NG-NeXT Tech Private Limited
// SPDX-License-Identifier: AGPL-3.0-or-later

// Sutradhar console. Small on purpose: every form also works without this file.
(function () {
  "use strict";
  var fmt = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  function localTimes(root) {
    (root || document).querySelectorAll("time[datetime]").forEach(function (t) {
      var d = new Date(t.getAttribute("datetime"));
      if (!isNaN(d)) { t.textContent = fmt.format(d); }
    });
  }
  localTimes();

  // An agent's reply uses a little formatting (bold, code, lists, headings). Show it as
  // such. Built node by node from the text: nothing in a message is ever run as HTML.
  // A full path on the server, named in a message, opens in the console.
  var FILE = /^(?:~|\/home\/[a-z0-9_-]+)\/[^\s`"'<>|]+$/i;
  function fileLink(path, inner) {
    var a = document.createElement("a"); a.href = "/file?path=" + encodeURIComponent(path); a.className = "filelink";
    a.append(inner); return a;
  }
  function inline(parent, text) {
    var re = /(\*\*[^*\n]+\*\*|`[^`\n]+`)/g, last = 0, m, el;
    while ((m = re.exec(text))) {
      if (m.index > last) { parent.append(text.slice(last, m.index)); }
      if (m[0].charAt(0) === "`") {
        el = document.createElement("code"); el.textContent = m[0].slice(1, -1);
        if (FILE.test(el.textContent)) { el = fileLink(el.textContent, el); }       // a file he can open
      }
      else { el = document.createElement("strong"); inline(el, m[0].slice(2, -2)); }
      parent.append(el); last = re.lastIndex;
    }
    if (last < text.length) { parent.append(text.slice(last)); }
  }
  var ITEM = /^\s*(?:[-*]|\d+[.)])\s+/, HEAD = /^#{1,6}\s+/, FENCE = /^\s*```/;
  var ROW = /^\s*\|.*\|\s*$/, RULE = /^\s*\|[\s:|-]+\|\s*$/;
  function cells(line) {
    var t = line.trim().replace(/^\|/, "").replace(/\|$/, "");
    return t.split(/(?<!\\)\|/).map(function (c) { return c.trim().replace(/\\\|/g, "|"); });
  }
  function formatted(el) {
    if (el.classList.contains("done")) { return; }
    var lines = el.textContent.replace(/\r/g, "").split("\n"), out = document.createDocumentFragment(), i = 0, node, item;
    while (i < lines.length) {
      var ln = lines[i];
      if (FENCE.test(ln)) {
        var code = []; i++;
        while (i < lines.length && !FENCE.test(lines[i])) { code.push(lines[i]); i++; }
        i++; node = document.createElement("pre"); item = document.createElement("code");
        item.textContent = code.join("\n"); node.append(item); out.append(node);
      } else if (!ln.trim()) { i++;
      } else if (ROW.test(ln) && i + 1 < lines.length && RULE.test(lines[i + 1])) {
        // A table: a row of cells, a rule under it, then more rows.
        node = document.createElement("table"); var first = true, wrap = document.createElement("div");
        wrap.className = "tablewrap";
        while (i < lines.length && ROW.test(lines[i])) {
          if (!RULE.test(lines[i])) {
            var tr = document.createElement("tr");
            cells(lines[i]).forEach(function (c) {
              var td = document.createElement(first ? "th" : "td"); inline(td, c); tr.append(td);
            });
            node.append(tr); first = false;
          }
          i++;
        }
        wrap.append(node); out.append(wrap);
      } else if (HEAD.test(ln)) {
        node = document.createElement("h3"); inline(node, ln.replace(HEAD, "")); out.append(node); i++;
      } else if (ITEM.test(ln)) {
        node = document.createElement(/^\s*\d/.test(ln) ? "ol" : "ul");
        while (i < lines.length && lines[i].trim() && !FENCE.test(lines[i]) && (ITEM.test(lines[i]) || /^\s+\S/.test(lines[i]))) {
          if (ITEM.test(lines[i])) { item = document.createElement("li"); inline(item, lines[i].replace(ITEM, "")); node.append(item); }
          else { item.append(" "); inline(item, lines[i].trim()); }
          i++;
        }
        out.append(node);
      } else {
        node = document.createElement("p");
        while (i < lines.length && lines[i].trim() && !ITEM.test(lines[i]) && !HEAD.test(lines[i]) && !FENCE.test(lines[i])
               && !(ROW.test(lines[i]) && i + 1 < lines.length && RULE.test(lines[i + 1]))) {
          if (node.childNodes.length) { node.append(document.createElement("br")); }
          inline(node, lines[i]); i++;
        }
        out.append(node);
      }
    }
    el.textContent = ""; el.append(out); el.classList.add("done");
  }
  document.querySelectorAll(".md").forEach(formatted);

  function post(url, data) {
    return fetch(url, { method: "POST", body: new URLSearchParams(data), credentials: "same-origin",
                        headers: { "X-Requested-With": "fetch" } })
      .then(function (r) {
        if (r.redirected && /\/(login|setup)$/.test(new URL(r.url).pathname)) { location.href = r.url; throw new Error("signed out"); }
        return r.json().then(function (j) { if (!r.ok) { throw new Error(j.detail || "It was not saved."); } return j; });
      });
  }

  // Answer boxes: save in place, say what happened, keep the reader's position.
  var words = { answer: "Answered. Now open.", done: "Recorded as done.", drop: "Dropped.", note: "Note added." };
  // The buttons are named "action", so form.action is a button, not the URL: read the attribute.
  document.querySelectorAll("form.answer").forEach(function (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var action = ev.submitter ? ev.submitter.value : "answer";
      var card = form.closest(".card"), out = form.querySelector(".result"), text = form.elements.text;
      var buttons = form.querySelectorAll("button");
      buttons.forEach(function (b) { b.disabled = true; });
      post(form.getAttribute("action"), { action: action, text: text.value }).then(function (j) {
        out.hidden = false; out.classList.remove("bad");
        out.textContent = j.queued ? "Kept on this machine. It is stored when the server is back." : words[action];
        text.value = "";
        if (action !== "note" && document.getElementById("left")) {
          card.classList.add("gone");
          var left = document.getElementById("left"); left.textContent = Math.max(0, parseInt(left.textContent, 10) - 1);
          var tab = document.querySelector(".tabs b"); if (tab) { tab.textContent = left.textContent; }
        } else if (action !== "note") { location.reload(); }
      }).catch(function (e) {
        out.hidden = false; out.classList.add("bad"); out.textContent = e.message;
      }).finally(function () { buttons.forEach(function (b) { b.disabled = false; }); });
    });
  });

  // Filter on the waiting page.
  var filter = document.getElementById("filter");
  if (filter) {
    filter.addEventListener("input", function () {
      var q = filter.value.trim().toLowerCase();
      document.querySelectorAll(".card[data-text]").forEach(function (c) { c.hidden = q && c.dataset.text.indexOf(q) < 0; });
      document.querySelectorAll("details.lane").forEach(function (d) {
        var any = d.querySelector(".card:not([hidden])");
        d.hidden = !any; if (q && any) { d.open = true; }
      });
    });
  }

  // Talk: send without leaving, then watch for the reply.
  var thread = document.getElementById("thread"), say = document.getElementById("say");
  if (thread && say) {
    var agent = thread.dataset.agent, pending = document.getElementById("pending");
    function add(m) {
      if (thread.querySelector('[data-id="' + m.id + '"]')) { return; }
      var li = document.createElement("li"); li.className = m.sender === "owner" ? "me" : "them"; li.dataset.id = m.id;
      var who = document.createElement("span"); who.className = "who"; who.textContent = m.who || m.sender;
      var t = document.createElement("time"); t.setAttribute("datetime", m.at);
      var body = document.createElement("div"); body.className = "pre md"; body.textContent = m.body; formatted(body);
      li.append(who, " ", t, body); thread.append(li); localTimes(li);
      li.scrollIntoView({ block: "end" });
    }
    function poll() {
      fetch("/talk/" + agent + "/messages?after=" + encodeURIComponent(thread.dataset.cursor), { credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (j) {
          if (!j) { return; }
          j.messages.forEach(function (m) { add(m); thread.dataset.cursor = m.cursor; });
          pending.hidden = j.pending.length === 0;
          if (j.pending.length) {
            pending.textContent = j.pending[0].state === "claimed" ? (j.pending[0].runner + " is working on it…") : "Queued. Waiting for a runner to pick it up…";
          }
        }).catch(function () {});
    }
    say.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var text = say.elements.text; if (!text.value.trim()) { return; }
      var b = say.querySelector("button"); b.disabled = true;
      post(say.getAttribute("action"), { text: text.value }).then(function () { text.value = ""; poll(); })
        .catch(function (e) { pending.hidden = false; pending.textContent = e.message; })
        .finally(function () { b.disabled = false; });
    });
    say.elements.text.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { say.requestSubmit(); }
    });
    setInterval(poll, 3000);
    var last = thread.lastElementChild; if (last) { last.scrollIntoView({ block: "end" }); }
  }

  var worker = ("serviceWorker" in navigator && window.isSecureContext) ? navigator.serviceWorker.register("/sw.js") : null;
  if (worker) { worker.catch(function () {}); }

  // Notifications: on the Activity page, turn them on or off for this device.
  var box = document.getElementById("push");
  if (box && worker && "PushManager" in window && "Notification" in window) {
    var state = document.getElementById("push-state"), on = document.getElementById("push-on"),
        off = document.getElementById("push-off"), test = document.getElementById("push-test");
    document.getElementById("push-none").hidden = true; box.hidden = false;
    function json(url, data) {
      return fetch(url, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
                          body: JSON.stringify(data || {}) })
        .then(function (r) { return r.json().then(function (j) { if (!r.ok) { throw new Error(j.detail || "It did not work."); } return j; }); });
    }
    function bytes(b64) {
      var s = atob((b64 + "===".slice((b64.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/")), a = new Uint8Array(s.length);
      for (var i = 0; i < s.length; i++) { a[i] = s.charCodeAt(i); }
      return a;
    }
    function show(sub, note) {
      var denied = Notification.permission === "denied";
      on.hidden = !!sub || denied; off.hidden = !sub; test.hidden = !sub;
      state.textContent = note || (denied ? "Notifications are blocked for this site in the browser's settings. Allow them there, then reload."
        : sub ? "Notifications are on for this device." : "Notifications are off for this device.");
    }
    function current() { return navigator.serviceWorker.ready.then(function (reg) { return reg.pushManager.getSubscription(); }); }
    current().then(function (sub) {
      show(sub);
      if (sub) { json("/push/subscribe", sub.toJSON()).catch(function () {}); }     // keep the console's copy current
    });
    on.addEventListener("click", function () {
      on.disabled = true;
      Notification.requestPermission().then(function (p) {
        if (p !== "granted") { throw new Error(p === "denied" ? "" : "Permission was not given."); }
        return Promise.all([navigator.serviceWorker.ready, fetch("/push/key", { credentials: "same-origin" }).then(function (r) { return r.json(); })]);
      }).then(function (v) {
        return v[0].pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(v[1].key) });
      }).then(function (sub) {
        return json("/push/subscribe", sub.toJSON()).then(function () { show(sub, "Notifications are on for this device. Send a test to see one."); });
      }).catch(function (e) { current().then(function (sub) { show(sub, e.message || undefined); }); })
        .finally(function () { on.disabled = false; });
    });
    off.addEventListener("click", function () {
      current().then(function (sub) {
        if (!sub) { return show(null); }
        return json("/push/unsubscribe", { endpoint: sub.endpoint }).then(function () { return sub.unsubscribe(); }).then(function () { show(null); });
      }).catch(function (e) { state.textContent = e.message; });
    });
    test.addEventListener("click", function () {
      test.disabled = true;
      json("/push/test").then(function (j) {
        var all = Object.keys(j.sent), ok = all.filter(function (k) { return j.sent[k] >= 200 && j.sent[k] < 300; });
        state.textContent = all.length ? ("Test sent to " + ok.length + " of " + all.length + " device(s)." +
          (ok.length < all.length ? " A push service refused: " + all.filter(function (k) { return ok.indexOf(k) < 0; }).map(function (k) { return k + " (" + (j.sent[k] || "no answer") + ")"; }).join(", ") : ""))
          : "No device has notifications turned on.";
      }).catch(function (e) { state.textContent = e.message; }).finally(function () { test.disabled = false; });
    });
  }
})();
