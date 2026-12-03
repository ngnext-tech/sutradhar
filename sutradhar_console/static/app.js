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
      var who = document.createElement("span"); who.className = "who"; who.textContent = m.sender;
      var t = document.createElement("time"); t.setAttribute("datetime", m.at);
      var body = document.createElement("div"); body.className = "pre"; body.textContent = m.body;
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

  if ("serviceWorker" in navigator && window.isSecureContext) { navigator.serviceWorker.register("/sw.js").catch(function () {}); }
})();
