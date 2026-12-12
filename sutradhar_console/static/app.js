// Copyright 2026 NG-NeXT Tech Private Limited
// SPDX-License-Identifier: AGPL-3.0-or-later

// Sutradhar console. Small on purpose: every form also works without this file.
(function () {
  "use strict";
  // The version this page was loaded with, from the script's own address.
  var loadedAs = "";
  try { loadedAs = new URL(document.currentScript.src).searchParams.get("v") || ""; } catch (e) { loadedAs = ""; }
  // What this installation calls the machine that holds the ledger; the page says it on <body>.
  var server = document.body.dataset.server || "the server";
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
  var LINK = /^\[([^\]\n]+)\]\(([^()\s]+)\)$/;
  function linked(label, target) {
    var path = target.replace(/:\d+(?::\d+)?$/, ""), a;
    if (FILE.test(path)) { a = fileLink(path, label); a.title = target; return a; }
    if (/^\/(talk|waiting|ticket)(\/|\?|#|$)/.test(target)) {          // a page of the console itself
      a = document.createElement("a"); a.href = target; a.append(label); return a;
    }
    if (/^https?:\/\//i.test(target)) {
      a = document.createElement("a"); a.href = target; a.rel = "noopener noreferrer"; a.target = "_blank"; a.append(label); return a;
    }
    var span = document.createElement("span"); span.title = target; span.append(label); return span;
  }
  function inline(parent, text) {
    var re = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^()\s]+\))/g, last = 0, m, el;
    while ((m = re.exec(text))) {
      if (m.index > last) { parent.append(text.slice(last, m.index)); }
      if (m[0].charAt(0) === "[") {
        var lk = LINK.exec(m[0]); el = linked(lk[1], lk[2]);
      } else if (m[0].charAt(0) === "`") {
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
        var num = /^\s*(\d+)[.)]/.exec(ln);
        if (num && num[1] !== "1") { node.start = parseInt(num[1], 10); }
        else if (num && out.lastChild && out.lastChild.nodeName === "OL") {        // "1." again after a blank line: the same list
          node.start = (out.lastChild.start || 1) + out.lastChild.children.length;
        }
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

  // Giving a file: a photo, a video, any file, from the phone or the PC. It is sent in
  // pieces as soon as it is chosen, and its path on the server goes into the message.
  function giver(form) {
    var input = form.querySelector(".give input"), list = form.querySelector(".given");
    if (!input || !list) { return { busy: function () { return false; }, lines: function () { return ""; }, clear: function () {} }; }
    var items = [], PIECE = 16 * 1024 * 1024;
    function uid() {
      var a = new Uint8Array(12), out = ""; crypto.getRandomValues(a);
      for (var i = 0; i < a.length; i++) { out += ("0" + a[i].toString(16)).slice(-2); }
      return out;
    }
    function piece(it, id, off, tries) {
      var f = it.file, end = Math.min(off + PIECE, f.size), last = end >= f.size ? 1 : 0;
      return fetch("/give?upload=" + id + "&offset=" + off + "&last=" + last + "&name=" + encodeURIComponent(f.name),
                   { method: "POST", body: f.slice(off, end), credentials: "same-origin", headers: { "Content-Type": "application/octet-stream" } })
        .then(function (r) {
          if (r.redirected) { throw new Error("You are signed out. Sign in again, then attach."); }
          return r.json().then(function (j) {
            if (r.status === 409 && typeof j.have === "number" && j.have !== off) { return piece(it, id, j.have, 0); }
            if (!r.ok) { var e = new Error(j.detail || "It was not sent."); e.final = true; throw e; }
            if (last) { return j; }
            it.note.textContent = f.name + " · " + Math.round(100 * j.have / f.size) + "%";
            return piece(it, id, j.have, 0);
          });
        }, function () {                                  // the network dropped: the same piece again, a few times
          if (tries >= 4) { throw new Error("The connection dropped. Try again."); }
          return new Promise(function (ok) { setTimeout(ok, 2000); }).then(function () { return piece(it, id, off, tries + 1); });
        });
    }
    function add(file) {
      var li = document.createElement("li"), note = document.createElement("span"), x = document.createElement("button");
      var it = { file: file, note: note, path: "", busy: true };
      note.textContent = file.name + " · sending"; x.type = "button"; x.textContent = "×"; x.setAttribute("aria-label", "Remove " + file.name);
      x.addEventListener("click", function () { items.splice(items.indexOf(it), 1); li.remove(); list.hidden = !items.length; });
      li.append(note, x); list.append(li); list.hidden = false; items.push(it);
      piece(it, uid(), 0, 0).then(function (j) {
        it.path = j.path; it.size = j.size; it.name = j.name; note.textContent = file.name + " · " + j.size + " · ready";
      }).catch(function (e) { li.classList.add("bad"); note.textContent = file.name + " · " + e.message; })
        .finally(function () { it.busy = false; });
    }
    function addAll(fl) { for (var i = 0; i < fl.length; i++) { add(fl[i]); } }
    input.addEventListener("change", function () { addAll(input.files); input.value = ""; });
    form.addEventListener("paste", function (ev) {
      var fl = ev.clipboardData && ev.clipboardData.files;
      if (fl && fl.length) { ev.preventDefault(); addAll(fl); }
    });
    form.addEventListener("dragover", function (ev) { ev.preventDefault(); form.classList.add("over"); });
    form.addEventListener("dragleave", function () { form.classList.remove("over"); });
    form.addEventListener("drop", function (ev) {
      ev.preventDefault(); form.classList.remove("over");
      if (ev.dataTransfer && ev.dataTransfer.files.length) { addAll(ev.dataTransfer.files); }
    });
    return {
      busy: function () { return items.some(function (it) { return it.busy; }); },
      lines: function () {
        return items.filter(function (it) { return it.path; })
          .map(function (it) { return "Attached: `" + it.path + "` (" + it.size + ")"; }).join("\n");
      },
      clear: function () { items.length = 0; list.textContent = ""; list.hidden = true; }
    };
  }
  function withFiles(text, given) {
    var t = text.trim(), l = given.lines();
    return t && l ? t + "\n\n" + l : t || l;
  }

  // Answer boxes: save in place, say what happened, keep the reader's position.
  var words = { answer: "Answered. Now open.", done: "Recorded as done.", drop: "Dropped.", note: "Note added." };
  // The buttons are named "action", so form.action is a button, not the URL: read the attribute.
  document.querySelectorAll("form.answer").forEach(function (form) {
    var given = giver(form);
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var action = ev.submitter ? ev.submitter.value : "answer";
      var card = form.closest(".card"), out = form.querySelector(".result"), text = form.elements.text;
      if (given.busy()) { out.hidden = false; out.classList.add("bad"); out.textContent = "A file is still being sent. Wait for it, then press again."; return; }
      var buttons = form.querySelectorAll(".acts > button");
      buttons.forEach(function (b) { b.disabled = true; });
      // One id per submission, kept until it is saved: pressing again after a lost response sends the same one, and
      // the server then starts nothing new, even when the work the first one started has ended.
      var words_now = withFiles(text.value, given);
      if (!form.dataset.sub || form.dataset.subText !== action + "\n" + words_now) {
        form.dataset.sub = (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
          : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
        form.dataset.subText = action + "\n" + words_now;
      }
      // seen: the ticket as this page showed it; an Answer to a question changed since is refused, and he reloads.
      post(form.getAttribute("action"), { action: action, text: words_now, sub: form.dataset.sub,
                                          seen: form.dataset.seen || "" }).then(function (j) {
        delete form.dataset.sub; delete form.dataset.subText;
        given.clear();
        out.hidden = false; out.classList.remove("bad");
        out.textContent = j.queued ? "Kept on this machine. It is stored when " + server + " is back."
          + (action === "answer" ? " Then, where answers start work and an agent worked this ticket (or there is a chief), it goes to that agent,"
             + " and the ticket says to whom; if nobody can take it, it is set aside here with the reason." : "")
          : j.said || words[action];
        text.value = "";
        if (action !== "note" && document.getElementById("left")) {
          card.classList.add("gone");
          var left = document.getElementById("left"); left.textContent = Math.max(0, parseInt(left.textContent, 10) - 1);
          var tab = document.querySelector(".waitrow .n"); if (tab) { tab.textContent = left.textContent; }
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
    var agent = thread.dataset.agent, pending = document.getElementById("pending"), given = giver(say);
    function add(m) {
      if (thread.querySelector('[data-id="' + m.id + '"]')) { return; }
      var none = thread.querySelector(".empty-thread"); if (none) { none.remove(); }
      var li = document.createElement("li"); li.dataset.id = m.id;
      if (m.sender === "console") {                   // what the console itself says: a line in the stream, not a bubble
        li.className = "sys";
        var st = document.createElement("time"); st.setAttribute("datetime", m.at);
        var sb = document.createElement("span"); sb.className = "pre md"; sb.textContent = m.body; formatted(sb);
        li.append(st, " ", sb);
        var o = thread.querySelector("li.ask article.urgent");
        thread.insertBefore(li, o ? o.closest("li") : null); localTimes(li); li.scrollIntoView({ block: "end" });
        return;
      }
      li.className = m.sender === "owner" ? "me" : "them";
      var who = document.createElement("span"); who.className = "who"; who.textContent = m.who || m.sender;
      var t = document.createElement("time"); t.setAttribute("datetime", m.at);
      var body = document.createElement("div"); body.className = "pre md"; body.textContent = m.body; formatted(body);
      li.append(who, " ", t);
      // Answers to separate tasks can arrive in any order now: each says which ticket it is about.
      if (m.ticket && m.sender !== "owner") {
        var about = document.createElement("a"); about.className = "about"; about.href = "/ticket/" + encodeURIComponent(m.ticket);
        about.textContent = m.ticket; li.append(" ", about);
      }
      li.append(body);
      if (m.searched && m.searched.length) {
        var sp = document.createElement("p"); sp.className = "searched"; sp.textContent = "Searched before answering: " + m.searched.join(", ");
        li.append(sp);
      }
      var open = thread.querySelector("li.ask article.urgent");
      thread.insertBefore(li, open ? open.closest("li") : null); localTimes(li);
      li.scrollIntoView({ block: "end" });
    }
    function poll() {
      fetch("/talk/" + agent + "/messages?after=" + encodeURIComponent(thread.dataset.cursor)
            + (thread.dataset.t ? "&t=" + encodeURIComponent(thread.dataset.t) : ""), { credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (j) {
          if (!j) { return; }
          if (j.version && loadedAs && j.version !== loadedAs && sessionStorage.getItem("reloadedFor") !== j.version
              && !say.elements.text.value.trim() && !given.busy()) {
            sessionStorage.setItem("reloadedFor", j.version);      // once per version: no loop if the page cannot change
            location.reload(); return;
          }
          j.messages.forEach(function (m) { add(m); thread.dataset.cursor = m.cursor; });
          // The panel's thread list and this thread's title change once something is said in it.
          var list = document.getElementById("threadlist"), title = document.getElementById("ttitle");
          if (list && j.threads_html && list.dataset.was !== j.threads_html) {
            var keep = list.querySelector("details.notes"), open = keep && keep.open;
            list.innerHTML = j.threads_html; list.dataset.was = j.threads_html; localTimes(list);
            list.querySelectorAll(".md").forEach(formatted);
            var again = list.querySelector("details.notes"); if (again && open) { again.open = true; }
          }
          if (title && j.title && title.textContent !== j.title) { title.textContent = j.title; }
          // The panel's work, files and machine as they are now.
          var ids = { work: "worklist", files: "filelist", machine: "machine", waitcard: "waitcard" };
          Object.keys(j.panel || {}).forEach(function (k) {
            var el = document.getElementById(ids[k]);
            if (el && el.dataset.was !== j.panel[k]) { el.innerHTML = j.panel[k]; el.dataset.was = j.panel[k]; localTimes(el); }
          });
          if (typeof barh === "function") { barh(); }           // the card's height may have changed
          pending.hidden = !j.status;
          if (j.status) { if (j.status_html) { pending.innerHTML = j.status_html; } else { pending.textContent = j.status; } }
          // Approval cards: a new request is added, one answered here or elsewhere is redrawn.
          (j.approvals || []).forEach(function (a) {
            var have = document.getElementById("approval-" + a.id);
            if (have && have.dataset.stamp === a.stamp) { return; }
            var li = have ? have.closest("li") : document.createElement("li");
            li.className = "them ask"; li.innerHTML = a.html; localTimes(li);
            if (!have) { thread.append(li); li.scrollIntoView({ block: "end" }); }
          });
        }).catch(function () {});
    }
    say.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var text = say.elements.text, whole = withFiles(text.value, given);
      if (given.busy()) { pending.hidden = false; pending.textContent = "A file is still being sent. Wait for it, then send."; return; }
      if (!whole) { return; }
      var b = say.querySelector("button[type=submit]"); b.disabled = true;
      post(say.getAttribute("action"), { text: whole, tool: say.elements.tool ? say.elements.tool.value : "" })
        .then(function () { text.value = ""; given.clear(); grow(); poll(); })
        .catch(function (e) { pending.hidden = false; pending.textContent = e.message; })
        .finally(function () { b.disabled = false; });
    });
    // Enter sends where there is a keyboard (Shift+Enter is a new line); on a touch screen Enter is a new line
    // and the send button sends. Ctrl+Enter sends everywhere.
    var keyboard = window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
    say.elements.text.addEventListener("keydown", function (ev) {
      if (ev.key !== "Enter" || ev.isComposing) { return; }
      if (ev.ctrlKey || ev.metaKey || (keyboard && !ev.shiftKey)) { ev.preventDefault(); say.requestSubmit(); }
    });
    // The box grows with what is typed, up to a part of the screen.
    function grow() { var t = say.elements.text; t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight + 2, innerHeight * 0.4) + "px"; }
    say.elements.text.addEventListener("input", grow);
    // An approval answered in the thread: saved in place, then the card is redrawn from the record.
    // Without a known button nothing is assumed: the form is sent as it is.
    thread.addEventListener("submit", function (ev) {
      var form = ev.target;
      if (!form.classList || !form.classList.contains("approval") || !ev.submitter) { return; }
      ev.preventDefault();
      var out = form.querySelector(".result"), buttons = form.querySelectorAll("button");
      buttons.forEach(function (b) { b.disabled = true; });
      post(form.getAttribute("action"), { action: ev.submitter.value, text: form.elements.text.value,
                                          treat: form.elements.treat.value, back: form.elements.back.value })
        .then(function () { poll(); })
        .catch(function (e) {
          out.hidden = false; out.classList.add("bad"); out.textContent = e.message;
          buttons.forEach(function (b) { b.disabled = false; });
        });
    });
    // The waiting card sticks just below the header bar, whose height changes with the screen and a phone's notch.
    var bar = document.querySelector("header.bar");
    var card = document.getElementById("waitcard");
    function barh() {
      var s = document.documentElement.style;
      if (bar) { s.setProperty("--barh", bar.offsetHeight + "px"); }
      s.setProperty("--cardh", (card ? card.offsetHeight : 0) + "px");      // a link from the card lands below it
    }
    barh(); window.addEventListener("resize", barh);
    setInterval(poll, 3000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { poll(); } });
    var asked = /^#approval-[0-9a-f-]+$/.test(location.hash) ? document.getElementById(location.hash.slice(1)) : null;
    var last = asked || thread.lastElementChild; if (last) { last.scrollIntoView({ block: asked ? "center" : "end" }); }
  }

  // The frame. The sidebar is a drawer on a phone and the agent's panel a sheet over the thread on a
  // narrower screen; both open by their links without this file too (#side, #panel). On a wide screen
  // the panel stands beside the thread and its button hides or shows it, remembered on this device.
  var side = document.getElementById("side"), panel = document.getElementById("panel"), scrim = document.querySelector(".scrim");
  var wide = window.matchMedia("(min-width: 1181px)"), roomy = window.matchMedia("(min-width: 901px)");
  function remember(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } }
  function recall(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function shut() {
    [side, panel].forEach(function (el) { if (el) { el.classList.remove("open"); } });
    if (scrim) { scrim.classList.remove("on"); }
    if (/^#(side|panel)$/.test(location.hash)) { history.replaceState(null, "", location.pathname + location.search); }
  }
  if (recall("rail") === "1") { document.body.classList.add("rail"); }
  if (panel && recall("panel") === "0") { document.body.classList.add("nopanel"); }
  document.addEventListener("click", function (ev) {
    var open = ev.target.closest("[data-open]"), close = ev.target.closest("[data-close]"), rail = ev.target.closest("[data-rail]");
    if (open) {
      var el = document.getElementById(open.dataset.open); if (!el) { return; }
      ev.preventDefault();
      if (el === panel && wide.matches) {             // beside the thread: hide or show it
        var hide = !document.body.classList.contains("nopanel");
        document.body.classList.toggle("nopanel", hide); remember("panel", hide ? "0" : "1"); return;
      }
      el.classList.add("open"); if (scrim) { scrim.classList.add("on"); }
      var first = el.querySelector("a, button"); if (first) { first.focus({ preventScroll: true }); }
    } else if (close) {
      ev.preventDefault();
      if (close.closest("#panel") && wide.matches) { document.body.classList.add("nopanel"); remember("panel", "0"); return; }
      shut();
    } else if (rail) {
      var on = document.body.classList.toggle("rail"); rail.setAttribute("aria-pressed", on ? "true" : "false"); remember("rail", on ? "1" : "0");
    }
    var menu = document.querySelector("details.me[open]");
    if (menu && !ev.target.closest("details.me")) { menu.open = false; }
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") { return; }
    var menu = document.querySelector("details.me[open]"); if (menu) { menu.open = false; return; }
    shut();
  });
  if (side) { side.querySelectorAll("a.row").forEach(function (a) { a.addEventListener("click", function () { if (!roomy.matches) { shut(); } }); }); }
  // The panel's three parts as tabs, one shown at a time; without this file they stand one under another.
  if (panel) {
    var tabs = panel.querySelector(".ptabs"), panes = panel.querySelectorAll(".pane");
    if (tabs) {
      tabs.hidden = false; panel.classList.add("tabbed");
      var pick = function (name) {
        tabs.querySelectorAll("[data-pane]").forEach(function (b) { b.setAttribute("aria-selected", b.dataset.pane === name ? "true" : "false"); });
        panes.forEach(function (p) { p.hidden = p.dataset.pane !== name; });
      };
      tabs.addEventListener("click", function (ev) { var b = ev.target.closest("[data-pane]"); if (b) { pick(b.dataset.pane); } });
      pick("threads");
    }
  }

  // Settings: a change is saved as it is made, and says so in its row; the search box narrows the rows.
  // The whole row is sent (a value, and the unit of a length of time); Reset and Undo go to the server as forms.
  var setChain = Promise.resolve();          // one save at a time on the whole page, in the order made
  var asked = 0, askedRow = {};
  function refresh(form) {                    // this row's words and Details, and the Changes list, as the page is now
    var mine = ++asked, mineRow = askedRow[form.id] = (askedRow[form.id] || 0) + 1;
    var on = form.elements.where ? form.elements.where.value : "";
    fetch("/settings" + (on ? "?for=" + encodeURIComponent(on) : ""), { credentials: "same-origin" }).then(function (r) {
      if (!r.ok) { throw new Error(String(r.status)); } return r.text();
    }).then(function (t) {
      var doc = new DOMParser().parseFromString(t, "text/html");
      // each row takes its own newest answer; the Changes list takes only the page's newest
      var row = doc.getElementById(form.id), fresh = row && row.querySelector(".setlabel");
      if (!fresh) { throw new Error("no row"); }
      if (mineRow === askedRow[form.id]) { form.querySelector(".setlabel").innerHTML = fresh.innerHTML; }
      var ch = doc.getElementById("changes"), here = document.getElementById("changes");
      if (ch && here && mine === asked) { here.innerHTML = ch.innerHTML; localTimes(here); }
    }).catch(function () {                   // saved, but the page could not be brought up to date: say so
      var out = form.querySelector(".saved");
      if (out) { out.textContent = "Saved. Reload the page to see Reset and Undo for it"; }
    });
  }
  // A row typed into and not yet saved (the cursor still in its box) makes leaving the page ask first.
  var unsaved = [];
  window.addEventListener("beforeunload", function (ev) {
    if (unsaved.some(function (f) { return f(); })) { ev.preventDefault(); ev.returnValue = ""; }
  });
  document.querySelectorAll('form.setrow[action="/settings/set"]').forEach(function (form) {
    var out = form.querySelector(".saved"), num = form.querySelector('input[type="number"]');
    function data() { var d = {}; new FormData(form).forEach(function (v, k) { d[k] = v; }); if (!("value" in d)) { d.value = ""; } return d; }
    var was = JSON.stringify(data());
    document.body.classList.add("js");
    unsaved.push(function () { return was === null || JSON.stringify(data()) !== was; });
    function save() {
      if (num && num.validity && num.validity.badInput) {           // not a number: never read as "take it out"
        out.hidden = false; out.classList.add("bad"); out.textContent = "Not a number: nothing was saved."; return;
      }
      var d = data(), sent = JSON.stringify(d);
      if (sent === was) { return; }
      was = sent;
      out.hidden = false; out.classList.remove("bad"); out.textContent = "Saving";
      setChain = setChain.then(function () {
        return post(form.getAttribute("action"), d)
          .then(function () {
            if (JSON.stringify(data()) !== sent) { out.textContent = "Changed again"; return; }   // that change saves next
            out.textContent = d.value === "" ? "Taken out" : "Saved";
            refresh(form);                       // the row's Reset and the list of changes follow the save
          })
          .catch(function (e) { out.classList.add("bad"); out.textContent = e.message; was = null; });
      });
    }
    form.addEventListener("submit", function (ev) {
      if (ev.submitter && ev.submitter.getAttribute("formaction")) { return; }       // Reset: an ordinary post
      ev.preventDefault(); save();
    });
    // A length of time is saved when he has finished with it: the number and its unit together, not one of them alone.
    form.addEventListener("change", save);
    form.querySelectorAll(".step").forEach(function (b) {
      b.addEventListener("click", function () {
        var v = parseFloat(num.value || num.placeholder || "0") + parseFloat(b.dataset.step);
        num.value = String(Math.max(0, v)); save();
      });
    });
  });
  var setfind = document.getElementById("setfind");
  if (setfind) {
    setfind.addEventListener("input", function () {
      var q = setfind.value.trim().toLowerCase();
      document.querySelectorAll('form.setrow[action="/settings/set"]').forEach(function (r) {
        r.hidden = q && (r.dataset.text || "").indexOf(q) < 0;
      });
    });
  }

  // The sidebar's counts follow what happens while a page stands open: "Waiting on you", each agent's count, its dot.
  function badge(row, n) {
    var b = row.querySelector("b.n");
    if (!n) { if (b) { b.remove(); } return; }
    if (!b) { b = document.createElement("b"); b.className = "n"; row.append(b); }
    b.textContent = n;
  }
  function counts() {
    if (document.hidden || !side || document.body.classList.contains("standby")) { return; }     // the standby serves no counts
    fetch("/side/counts", { credentials: "same-origin" }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (!j) { return; }
      var w = side.querySelector(".waitrow"); if (w) { badge(w, j.waiting); }
      side.querySelectorAll("a.row[data-agent]").forEach(function (row) {
        var a = j.agents[row.dataset.agent]; if (!a) { return; }
        var dot = row.querySelector(".dot"); if (dot && a.state) { dot.className = "dot " + a.state; }
        var small = row.querySelector(":scope > small");
        if (small && small.dataset.was === undefined) { small.dataset.was = small.className === "busy" ? "" : small.textContent; }
        if (a.waits) { if (small) { small.hidden = true; } badge(row, a.waits); }
        else {
          badge(row, 0);
          if (small) { small.hidden = false; small.className = a.busy ? "busy" : ""; small.textContent = a.busy ? "working" : small.dataset.was; }
        }
      });
    }).catch(function () {});
  }
  setInterval(counts, 15000);
  document.addEventListener("visibilitychange", counts);
  document.addEventListener("submit", function () { setTimeout(counts, 1500); }, true);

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
          (ok.length < all.length ? " Not delivered: " + all.filter(function (k) { return ok.indexOf(k) < 0; }).map(function (k) { return k + " (" + (j.sent[k] ? "refused, " + j.sent[k] : "no answer: the device or the network may be away") + ")"; }).join(", ") : ""))
          : "No device has notifications turned on.";
      }).catch(function (e) { state.textContent = e.message; }).finally(function () { test.disabled = false; });
    });
  }
})();
