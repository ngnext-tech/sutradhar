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
  document.body.classList.add("js");
  // How tall the bar at the top stands now (none on a wide screen): what sticks below it sticks below it.
  var topbar = document.querySelector("header.bar");
  function barHeight() { document.documentElement.style.setProperty("--barh", (topbar ? topbar.offsetHeight : 0) + "px"); }
  barHeight(); window.addEventListener("resize", barHeight);
  // "/" goes to finding: the list's own box where there is one, the search page elsewhere.
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "/" || ev.ctrlKey || ev.metaKey || ev.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(ev.target.tagName) || ev.target.isContentEditable) { return; }
    var box = document.getElementById("filter") || document.querySelector('form.find input[name="q"]');
    ev.preventDefault();
    if (box) { box.focus(); box.select(); } else { location.href = "/search"; }
  });
  // A time is said as a person would: the hour alone for today, "Yesterday" with it, the day for this year, the year
  // only for an older one. The whole of it stands in the title, for whoever wants the minute and the day.
  var fmtFull = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
  var fmtHour = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });
  var fmtDay = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });
  var fmtYear = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
  function said(d, now) {
    var day = function (x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); };
    var gone = Math.round((day(now) - day(d)) / 86400000);
    if (gone === 0) { return fmtHour.format(d); }
    if (gone === 1) { return "Yesterday " + fmtHour.format(d); }
    if (d.getFullYear() === now.getFullYear() || (gone > 0 && gone < 180)) { return fmtDay.format(d) + ", " + fmtHour.format(d); }
    return fmtYear.format(d);
  }
  function localTimes(root) {
    var now = new Date();
    (root || document).querySelectorAll("time[datetime]").forEach(function (t) {
      var d = new Date(t.getAttribute("datetime"));
      if (!isNaN(d)) { t.textContent = said(d, now); if (!t.classList.contains("exacttime")) { t.title = fmtFull.format(d); } }
    });
  }
  localTimes();

  // An agent's reply uses a little formatting (bold, code, lists, headings). Show it as
  // such. Built node by node from the text: nothing in a message is ever run as HTML.
  // A full path on the server, named in a message, opens in the console.
  var FILE = /^(?:~|\/home\/[a-z0-9_-]+)\/[^\s`"'<>|]+$/i;
  // A folder's name may hold spaces. A path with one is told from a command ("~/bin/tool -x /tmp/y") by what stands at
  // each space: never after a file's ending, never before an option or another path.
  var SPACED = /^(?:~|\/home\/[a-z0-9_-]+)\/[^\n`"'<>|]+$/i;
  // a space in the file's own name counts for a kind made to be looked at: "~/docs/plan final.pdf", not "~/bin/tool in.txt"
  var MADE = /\.(pdf|md|docx?|odt|rtf|xlsx?|ods|csv|pptx?|odp|zip|epub|png|jpe?g|gif|webp|avif|bmp|mp4|webm|mov|mkv|mp3|m4a|ogg|wav|flac)$/i;
  function spaced(v) { return /\s/.test(v) && SPACED.test(v) && !/\s[-\/~]/.test(v) && !/\.[A-Za-z0-9]{1,8}\s/.test(v) && (/\s[^\n]*\//.test(v) || MADE.test(v)); }
  function isFile(v) { return FILE.test(v) || (spaced(v) && /\/[^\/]+\.[A-Za-z0-9]{1,8}$/.test(v)); }
  function fileLink(path, inner) {
    var a = document.createElement("a"); a.href = "/file?path=" + encodeURIComponent(path); a.className = "filelink";
    a.append(inner); return a;
  }
  var LINK = /^\[([^\]\n]+)\]\(([^()\s]+)\)$/;
  function linked(label, target) {
    var path = target.replace(/:\d+(?::\d+)?$/, ""), a;
    if (isFile(path) || (WINPATH.test(path) && /[\\/][^\\/]+\.[A-Za-z0-9]{1,8}$/.test(path))) { a = fileLink(path, label); a.title = target; return a; }
    if (/^\/(talk|waiting|ticket)(\/|\?|#|$)/.test(target)) {          // a page of the console itself
      a = document.createElement("a"); a.href = target; a.append(label); return a;
    }
    if (/^https?:\/\//i.test(target)) {
      a = document.createElement("a"); a.href = target; a.rel = "noopener noreferrer"; a.target = "_blank"; a.append(label); return a;
    }
    var span = document.createElement("span"); span.title = target; span.append(label); return span;
  }
  // A ticket's number, wherever it is written, opens that ticket.
  var TICKET = /\bT-\d{4,}\b/g;
  function ticketLink(id) {
    var a = document.createElement("a"); a.href = "/ticket/" + id; a.className = "tlink"; a.textContent = id; return a;
  }
  function linkTickets(root) {                         // plain text the server drew: a need, a search hit, a line of the console's
    var walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null), nodes = [], n;
    while ((n = walk.nextNode())) {
      if (!n.parentNode.closest("a, code, pre, textarea, button, select, label, summary h3, .tid")) { nodes.push(n); }
    }
    nodes.forEach(function (node) {
      var text = node.nodeValue, last = 0, m, out = document.createDocumentFragment(); TICKET.lastIndex = 0;
      while ((m = TICKET.exec(text))) {
        if (m.index > last) { out.append(text.slice(last, m.index)); }
        out.append(ticketLink(m[0])); last = TICKET.lastIndex;
      }
      if (!last) { return; }
      if (last < text.length) { out.append(text.slice(last)); }
      node.parentNode.replaceChild(out, node);
    });
  }
  // A file he gave ("Attached: `PATH` (size)"): a picture is shown as the picture, anything else as a named file.
  var ATT = /^Attached: `?((?:~|\/)[^`\n]+?)`? \(([^()\n]*)\)\s*$/, PICTURE = /\.(png|jpe?g|gif|webp|avif|bmp)$/i;
  function attachment(path, size) {
    var name = path.split("/").pop(), a = document.createElement("a"), label = document.createElement("span");
    a.href = "/file?path=" + encodeURIComponent(path); a.className = "att"; a.title = name;
    label.textContent = name + (size ? " · " + size.split(",").pop().trim() : "");
    if (PICTURE.test(name)) {
      var im = document.createElement("img"); im.loading = "lazy"; im.alt = name; a.classList.add("shot"); a.dataset.shot = a.href;
      im.addEventListener("error", function () { a.classList.remove("shot"); delete a.dataset.shot; im.remove(); });
      im.src = a.href; a.append(im);
    }
    a.append(label); return a;
  }
  // An exact value an agent wrote as code (a commit's id, a path, a time) is shown in a plain form made from the value
  // itself, and a press copies the value whole. The agent writes the value and nothing else: what is said of it here
  // comes from the value (a path's own parts, a time's own instant) or from the console (a commit's version and place,
  // asked of the repository it runs from), never from the agent's words, so it cannot say more than is so.
  var HEXID = /^[0-9a-f]{10,40}$/, WINPATH = /^(?:\\\\\?\\)?[A-Za-z]:[\\/][^\n]+$/, ABSPATH = /^(?:~|\/)[^\s`"'<>|]*\/[^\s`"'<>|]+$/;
  var ISOTIME = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})$/;
  function small(text) { var x = document.createElement("small"); x.textContent = text; return x; }
  function exactChip(full, kind, label) {
    // a span that acts as a button: a real button is one unbroken box, and the words after it dropped to a new line
    var b = document.createElement("span"); b.setAttribute("role", "button"); b.tabIndex = 0; b.className = "exact " + kind; b.dataset.full = full;
    b.title = full + " (press to copy all of it)"; b.setAttribute("aria-label", label + ", press to copy the exact value");
    return b;
  }
  function hexChip(id) {
    var b = exactChip(id, "hex", "Id " + id.slice(0, 12)), c = document.createElement("code");
    c.textContent = id.slice(0, 12); b.append(c); return b;
  }
  // A path, said by its own parts: the name, then where it lives ("switch.log in sutradhar, app data").
  function placeWords(path) {
    var win = /^(?:\\\\\?\\)?([A-Za-z]):[\\/](.*)$/.exec(path), segs, base = "";
    if (win) {
      segs = win[2].split(/[\\/]+/).filter(Boolean); base = win[1].toUpperCase() + " drive";
      if (/^users$/i.test(segs[0] || "") && segs.length > 2) {
        base = "user folder of " + segs[1]; segs = segs.slice(2);       // whose it is, from the path itself
        if (/^appdata$/i.test(segs[0] || "")) { segs = segs.slice(/^(local|roaming|locallow)$/i.test(segs[1] || "") ? 2 : 1); base = "app data"; }
      }
    } else {
      segs = path.split("/").filter(Boolean);
      if (segs[0] === "~") { segs = segs.slice(1); base = "home folder"; }
      else if (segs[0] === "home" && segs.length > 2) { segs = segs.slice(2); base = "home folder"; }
    }
    var name = segs.pop() || path, near = segs.slice(-1).join("");
    return { name: name, where: near && base ? near + ", " + base : near || base };
  }
  function placeNodes(path) {
    var w = placeWords(path), f = document.createDocumentFragment(), c = document.createElement("code");
    c.textContent = w.name; f.append(c); if (w.where) { f.append(small(" in " + w.where)); } return f;
  }
  function placeChip(path) { var b = exactChip(path, "place", "A path, " + placeWords(path).name); b.append(placeNodes(path)); return b; }
  document.addEventListener("keydown", function (ev) {
    if ((ev.key === "Enter" || ev.key === " ") && ev.target.matches && ev.target.matches(".exact[role=button]")) { ev.preventDefault(); ev.target.click(); }
  });
  document.addEventListener("click", function (ev) {
    var b = ev.target.closest ? ev.target.closest(".exact[role=button]") : null; if (!b) { return; }
    ev.preventDefault();
    var done = function (ok) {
      if (ok) {
        var said = small(" copied"); said.className = "said"; b.append(said); setTimeout(function () { said.remove(); }, 1200);
      } else {                                           // it cannot be copied here: show it whole, to be selected
        b.textContent = ""; var c = document.createElement("code"); c.className = "long"; c.textContent = b.dataset.full; b.append(c); b.classList.add("whole");
      }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) { navigator.clipboard.writeText(b.dataset.full).then(function () { done(true); }, function () { done(false); }); }
    else { done(false); }
  });
  // The commits written on the page, named by the console: asked once for all of them, and only those it holds are named.
  var dayOnly = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });
  function nameCommits(root) {
    var chips = Array.prototype.slice.call((root || document).querySelectorAll(".exact.hex:not([data-asked])"));
    if (!chips.length || document.body.classList.contains("standby")) { return; }
    var ids = [];
    // at most 120 ids of one page are asked for: a report full of checksums is not a reason to ask for thousands
    chips.forEach(function (c) { c.dataset.asked = "1"; if (ids.indexOf(c.dataset.full) < 0 && ids.length < 120) { ids.push(c.dataset.full); } });
    var asks = [];
    for (var i = 0; i < ids.length; i += 30) {            // thirty to a question, as many questions as it takes
      asks.push(fetch("/commits?ids=" + ids.slice(i, i + 30).join(","), { credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.json() : null; }).catch(function () { return null; }));
    }
    Promise.all(asks).then(function (answers) {
      var known = {};
      answers.forEach(function (j) { if (j && j.commits) { Object.keys(j.commits).forEach(function (k) { known[k] = j.commits[k]; }); } });
      chips.forEach(function (c) {
        var k = known[c.dataset.full]; if (!k || c.classList.contains("whole")) { return; }
        var words = k.state === "runs" ? "running now" : k.state === "apart" ? "not in what runs here" : "";
        var d = new Date(k.day), code = document.createElement("code");
        c.textContent = ""; code.textContent = k.version || k.id.slice(0, 12); c.append(code);
        // never the version alone: two commits can carry one version, and their day and time tell them apart
        c.append(small((isNaN(d) ? "" : " · " + dayOnly.format(d) + ", " + fmtHour.format(d)) + (words ? " · " + words : "")));
        c.dataset.full = k.id; c.classList.add("commit"); c.dataset.says = c.textContent;
        c.title = "Commit " + k.id + " (press to copy all of it)";
        c.setAttribute("aria-label", "Commit of version " + (k.version || "unknown") + (words ? ", " + words : "") + ", press to copy its id");
      });
      // two commits made in the same minute would read the same: then each also shows the start of its id
      var same = {};
      Array.prototype.forEach.call(document.querySelectorAll(".exact.commit"), function (c) { (same[c.dataset.says] = same[c.dataset.says] || []).push(c); });
      Object.keys(same).forEach(function (label) {
        var group = same[label], distinct = {};
        group.forEach(function (c) { distinct[c.dataset.full] = 1; });
        if (Object.keys(distinct).length < 2) { return; }
        group.forEach(function (c) { if (!c.querySelector("small.tail")) { var x = small(" · " + c.dataset.full.slice(0, 12)); x.className = "tail"; c.append(x); } });
      });
    });
  }
  function inline(parent, text) {
    // (a full path to a file, written bare, is one too: "Open the sheet: /home/x/work/sheet.md" gave him nothing to tap, 1.3.3)
    var re = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^()\s]+\)|\bT-\d{4,}\b|(?<![\w\/`~.])(?:~|\/home\/[a-z0-9_-]+)\/[^\s`"'<>|()]+\.[A-Za-z0-9]{1,8}(?=[\s.,;:)]|$))/g, last = 0, m, el;
    while ((m = re.exec(text))) {
      if (m.index > last) { parent.append(text.slice(last, m.index)); }
      if (m[0].charAt(0) === "T") { el = ticketLink(m[0]); }
      else if (m[0].charAt(0) === "/" || m[0].charAt(0) === "~") {
        el = document.createElement("code"); el.textContent = m[0];
        if (m[0].length > 22) { el.className = "long"; }
        el = fileLink(m[0], m[0].length > 22 ? placeNodes(m[0]) : el); el.title = m[0];
      }
      else if (m[0].charAt(0) === "[") {
        var lk = LINK.exec(m[0]); el = linked(lk[1], lk[2]);
      } else if (m[0].charAt(0) === "`") {
        var val = m[0].slice(1, -1), when = ISOTIME.test(val) ? new Date(val.replace(" ", "T")) : null;
        el = document.createElement("code"); el.textContent = val;
        // a long address goes on from where the words before it stop, instead of dropping whole to a line of its own
        if (val.length > 22 && !/\s/.test(val)) { el.className = "long"; }
        if (isFile(val)) { el = fileLink(val, val.length > 22 ? placeNodes(val) : el); el.title = val; }   // a file he can open
        // a file on a Windows machine of his: its page asks that machine for it (0.9.97). A folder stays a chip to copy.
        else if (WINPATH.test(val) && /[\\/][^\\/]+\.[A-Za-z0-9]{1,8}$/.test(val)) { el = fileLink(val, val.length > 22 ? placeNodes(val) : el); el.title = val; }
        else if ((WINPATH.test(val) || ABSPATH.test(val) || spaced(val)) && val.length > 22) { el = placeChip(val); }        // a path elsewhere
        else if (HEXID.test(val)) { el = hexChip(val); }                             // a commit, perhaps: named once asked
        else if (when && !isNaN(when)) {                                             // an exact time, as a clock reads it
          var tm = document.createElement("time"); tm.setAttribute("datetime", val.replace(" ", "T"));
          tm.textContent = said(when, new Date()); tm.title = val; tm.className = "exacttime";
          el = exactChip(val, "when", "A time, " + tm.textContent); el.append(tm);
        }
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
      } else if (ATT.test(ln)) {
        node = document.createElement("div"); node.className = "atts";
        while (i < lines.length && ATT.test(lines[i])) { var at = ATT.exec(lines[i]); node.append(attachment(at[1], at[2])); i++; }
        out.append(node);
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
               && !ATT.test(lines[i]) && !(ROW.test(lines[i]) && i + 1 < lines.length && RULE.test(lines[i + 1]))) {
          if (node.childNodes.length) { node.append(document.createElement("br")); }
          inline(node, lines[i]); i++;
        }
        out.append(node);
      }
    }
    el.textContent = ""; el.append(out); el.classList.add("done");
  }
  document.querySelectorAll(".md").forEach(formatted);
  // The files an answer hands over stand under its first words, not below all of it (1.0.7).
  function placeCards(li) {
    var body = li.querySelector(".md"), files = li.querySelector(":scope > .fcards");
    if (body && files && body.firstElementChild) { body.firstElementChild.after(files); }
  }
  document.querySelectorAll("#thread > li.them").forEach(placeCards);
  nameCommits(document);
  document.querySelectorAll(".needs, .hits .pre, .fields dd, .waitcard, .changes li").forEach(linkTickets);

  // A picture in a message opens over the page, large; Escape, the cross or a click beside it closes it.
  var viewer = null;
  document.addEventListener("click", function (ev) {
    var a = ev.target.closest ? ev.target.closest("a.shot[data-shot]") : null;
    if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey || typeof HTMLDialogElement === "undefined") { return; }
    ev.preventDefault();
    if (!viewer) {
      viewer = document.createElement("dialog"); viewer.className = "viewer";
      viewer.innerHTML = '<form method="dialog"><button class="icon" aria-label="Close">×</button></form><img alt=""><p><a class="vopen" target="_blank" rel="noopener">Open in a new tab</a> · <a class="vsave">Download</a></p>';
      viewer.addEventListener("click", function (e) { if (e.target === viewer) { viewer.close(); } });
      document.body.append(viewer);
    }
    viewer.querySelector("img").src = a.dataset.shot; viewer.querySelector("img").alt = a.title || "";
    viewer.querySelector(".vopen").href = a.dataset.shot; viewer.querySelector(".vsave").href = a.dataset.shot + "&raw=1";
    viewer.showModal();
  });

  function post(url, data) {
    return fetch(url, { method: "POST", body: new URLSearchParams(data), credentials: "same-origin",
                        headers: { "X-Requested-With": "fetch" } })
      .then(function (r) {
        if (r.redirected && /\/(login|setup)$/.test(new URL(r.url).pathname)) { location.href = r.url; throw new Error("signed out"); }
        return r.json().then(function (j) {
          // `status` says the console answered and refused; an error without one is no answer at all
          if (!r.ok) { var e = new Error(j.detail || "It was not saved."); e.status = r.status; e.refused = j.refused || ""; throw e; }
          return j;
        });
      });
  }

  // Giving a file: a photo, a video, any file, from the phone or the PC. It is sent in
  // pieces as soon as it is chosen, and its path on the server goes into the message.
  function giver(form) {
    // every control of the form that gives a file: the one for pictures (a phone opens its gallery) and the one for any file
    var inputs = Array.prototype.slice.call(form.querySelectorAll(".give input")), input = inputs[0], list = form.querySelector(".given");
    if (!input || !list) { return { busy: function () { return false; }, failed: function () { return false; }, lines: function () { return ""; }, clear: function () {} }; }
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
    function drop(it) { if (it.url) { URL.revokeObjectURL(it.url); it.url = ""; } }
    function add(file) {
      // A picture pasted from the clipboard arrives as "image.png" every time: give each its own name.
      if (/^image\.[a-z]+$/i.test(file.name) && file.lastModified && Date.now() - file.lastModified < 5000) {
        var d = new Date(), two = function (n) { return ("0" + n).slice(-2); };
        try {
          file = new File([file], "pasted-" + d.getFullYear() + two(d.getMonth() + 1) + two(d.getDate()) + "-" + two(d.getHours())
                          + two(d.getMinutes()) + two(d.getSeconds()) + "." + file.name.split(".").pop(), { type: file.type });
        } catch (e) { /* an old browser: the name stays */ }
      }
      var li = document.createElement("li"), note = document.createElement("span"), x = document.createElement("button");
      var it = { file: file, note: note, path: "", busy: true, url: "", li: li };
      li.className = "busy";
      if (/^image\//.test(file.type)) {                 // show the picture itself, at once, while it is sent
        var im = document.createElement("img"); it.url = URL.createObjectURL(file); im.src = it.url; im.alt = "";
        im.addEventListener("error", function () { im.remove(); li.classList.add("plain"); });     // a kind this browser cannot draw
        li.append(im);
      } else { li.classList.add("plain"); }
      note.textContent = file.name + " · sending"; x.type = "button"; x.textContent = "×"; x.setAttribute("aria-label", "Remove " + file.name);
      x.addEventListener("click", function () { drop(it); items.splice(items.indexOf(it), 1); li.remove(); list.hidden = !items.length; });
      li.append(note, x); list.append(li); list.hidden = false; items.push(it);
      piece(it, uid(), 0, 0).then(function (j) {
        it.path = j.path; it.size = j.size; it.name = j.name; note.textContent = file.name + " · " + j.size;
        li.classList.add("ready");
      }).catch(function (e) { it.bad = true; li.classList.add("bad"); note.textContent = file.name + " · " + e.message; })
        .finally(function () { it.busy = false; li.classList.remove("busy"); });
    }
    function addAll(fl) { for (var i = 0; i < fl.length; i++) { add(fl[i]); } }
    inputs.forEach(function (inp) { inp.addEventListener("change", function () { addAll(inp.files); inp.value = ""; }); });
    return {
      real: true, form: form, add: addAll,
      busy: function () { return items.some(function (it) { return it.busy; }); },
      // a file that was not taken stays in the way until he takes it off: what he meant to send must not go without it
      failed: function () { return items.some(function (it) { return it.bad; }); },
      lines: function () {
        return items.filter(function (it) { return it.path; })
          .map(function (it) { return "Attached: `" + it.path + "` (" + it.size + ")"; }).join("\n");
      },
      clear: function () { items.forEach(drop); items.length = 0; list.textContent = ""; list.hidden = true; },
      // For a form that sends while its box stays open: what stands in the list is taken out of it when the send
      // starts (a file given after that is not part of the send), given up when the send is answered, and put back
      // in front when it failed.
      take: function () {
        var out = items.splice(0, items.length);
        out.forEach(function (it) { if (it.li) { it.li.remove(); } });
        list.hidden = !items.length;
        return out;
      },
      put: function (back) {
        back.slice().reverse().forEach(function (it) { items.unshift(it); if (it.li) { list.insertBefore(it.li, list.firstChild); } });
        list.hidden = !items.length;
      },
      gone: function (sent) { sent.forEach(drop); }
    };
  }
  // One per form, made when the form is first met: a card drawn later (an approval in a thread) gets its own too.
  var givers = new WeakMap();
  function giverOf(form) {
    var g = givers.get(form);
    if (!g) { g = giver(form); givers.set(form, g); }
    return g;
  }
  function givingForm(el) {
    var f = el && el.closest ? el.closest("form") : null;
    return f && f.querySelector(".give input") && f.querySelector(".given") ? f : null;
  }
  // Where a picture pasted or dropped outside any box goes: the message box of a thread, the one answer box of a
  // ticket's page, or the one card that stands open on the waiting list. With none of these it goes nowhere.
  function nearestGiving() {
    var c = document.getElementById("say") || null;
    if (c && givingForm(c.querySelector(".give"))) { return c; }
    // a row narrowed out of sight, or one already answered, takes nothing: only what he can see open
    var open = Array.prototype.filter.call(document.querySelectorAll("details.card[open] form.answer, article.card form.answer"), function (f) {
      // (a box folded away while work runs takes nothing either, 1.3.3)
      var c = f.closest(".card"); return !c.hidden && !c.classList.contains("gone") && c.offsetParent !== null && f.offsetParent !== null;
    });
    return open.length === 1 && givingForm(open[0].querySelector(".give")) ? open[0] : null;
  }
  // Where what was pasted or dropped at `el` goes. Inside a form: that form, when it takes files and stands open, in
  // sight and unanswered; a form that takes none (an approval's words, a search box) takes none, and nothing is sent
  // elsewhere in its place. Outside every form: the nearest box that takes files.
  function givingAt(el, dropped) {
    var f = el && el.closest ? el.closest("form") : null;
    if (f) {
      var c = f.closest(".card");
      return givingForm(el) && !(c && (c.hidden || c.classList.contains("gone"))) ? f : null;
    }
    // on a card, outside its form (an approval's command, a row's heading): that card's own box when it takes files
    // and stands open and in sight, and nothing otherwise; never another ticket's
    var card = el && el.closest ? el.closest(".card") : null;
    if (card) {
      var own = card.querySelector("form.answer");
      var open = own && givingForm(own.querySelector(".give")) && !card.hidden && !card.classList.contains("gone") && (card.tagName !== "DETAILS" || card.open);
      return open ? own : null;
    }
    if (el && el.closest && el.closest("input, textarea, select")) { return null; }
    // A drop says where: on what stands around the page's own matter (the card of what waits at a thread's top, the
    // sidebar, the panel, the bar) it goes nowhere. A paste says nothing of where: with the cursor left on one of
    // those (a tab of the panel just pressed) it goes to the nearest box, as it does from the page's open ground.
    if (dropped && el && el.closest && el.closest(".waitcard, .waitwrap, #side, #panel, header, dialog")) { return null; }
    return nearestGiving();
  }
  // The two controls are reached with the keyboard too: Tab comes to them, Enter or Space opens the device's picker.
  document.addEventListener("keydown", function (ev) {
    var l = ev.target && ev.target.matches && ev.target.matches("label.give") ? ev.target : null;
    if (!l || (ev.key !== "Enter" && ev.key !== " ")) { return; }
    ev.preventDefault(); var inp = l.querySelector("input"); if (inp) { giverOf(l.closest("form")); inp.click(); }
  });
  function filesOf(dt) { return dt && dt.files && dt.files.length ? dt.files : null; }
  function draggingFiles(ev) { return ev.dataTransfer && Array.prototype.indexOf.call(ev.dataTransfer.types || [], "Files") >= 0; }
  document.addEventListener("focusin", function (ev) { var f = givingForm(ev.target); if (f) { giverOf(f); } });
  document.addEventListener("click", function (ev) { var f = givingForm(ev.target); if (f) { giverOf(f); } }, true);
  document.addEventListener("paste", function (ev) {
    var fl = filesOf(ev.clipboardData); if (!fl) { return; }
    // Words copied from a spreadsheet or a document come with a picture of themselves: he pasted the words.
    try { if ((ev.clipboardData.getData("text/plain") || "").trim()) { return; } } catch (e) { /* no text to ask for */ }
    var f = givingAt(ev.target); if (!f) { return; }
    ev.preventDefault(); giverOf(f).add(fl);
    if (f.tagName === "FORM" && f.closest("details") && !f.closest("details").open) { f.closest("details").open = true; }
  });
  var overNow = null;
  function over(f) { if (overNow && overNow !== f) { overNow.classList.remove("over"); } overNow = f; if (f) { f.classList.add("over"); } }
  document.addEventListener("dragover", function (ev) {
    if (!draggingFiles(ev)) { return; }
    ev.preventDefault();                                 // a file dropped beside the box must not replace the page
    var f = givingAt(ev.target, true); over(f);
    ev.dataTransfer.dropEffect = f ? "copy" : "none";
  });
  document.addEventListener("dragleave", function (ev) { if (!ev.relatedTarget) { over(null); } });
  document.addEventListener("drop", function (ev) {
    if (!draggingFiles(ev)) { return; }
    ev.preventDefault();
    var f = givingAt(ev.target, true); over(null);
    if (f && filesOf(ev.dataTransfer)) { giverOf(f).add(ev.dataTransfer.files); }
  });
  function withFiles(text, given) {
    var t = text.trim(), l = given.lines();
    return t && l ? t + "\n\n" + l : t || l;
  }

  // Answer boxes: save in place, say what happened, keep the reader's position.
  var words = { answer: "Sent. Work starts on your answer.", done: "Closed as done.", drop: "Closed as not needed.", note: "Note added.", start: "Started. Your agents have it.",
                later: "Put off. It comes back to this list by itself.", back: "Back on your list." };
  // The buttons are named "action", so form.action is a button, not the URL: read the attribute.
  document.querySelectorAll("form.answer").forEach(function (form) {
    var given = giverOf(form);
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      // a fixed answer the agent offered is a button named "choice": its value is the answer, and it is an answer
      var picked = ev.submitter && ev.submitter.name === "choice" ? ev.submitter.value : "";
      var action = picked ? "answer" : ev.submitter ? ev.submitter.value : "answer";
      var card = form.closest(".card"), out = form.querySelector(".result"), text = form.elements.text;
      if (given.busy()) { out.hidden = false; out.classList.add("bad"); out.textContent = "A file is still being sent. Wait for it, then press again."; return; }
      if (given.failed()) { out.hidden = false; out.classList.add("bad"); out.textContent = "A file was not sent. Take it off (the cross on it), then press again; give it again if you want it sent."; return; }
      var buttons = form.querySelectorAll(".acts > button");
      buttons.forEach(function (b) { b.disabled = true; });
      // One id per submission, kept until it is saved: pressing again after a lost response sends the same one, and
      // the server then starts nothing new, even when the work the first one started has ended.
      // a fixed answer the agent offered is sent as his words, with anything he typed under it (1.0.1)
      var typed = withFiles(text.value, given), words_now = typed;
      if (!form.dataset.sub || form.dataset.subText !== action + "\n" + picked + "\n" + words_now) {
        form.dataset.sub = (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
          : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
        form.dataset.subText = action + "\n" + picked + "\n" + words_now;
      }
      // seen: the ticket as this page showed it; an Answer to a question changed since is refused, and he reloads.
      post(form.getAttribute("action"), { action: action, text: words_now, sub: form.dataset.sub,
                                          seen: form.dataset.seen || "", choice: picked }).then(function (j) {
        delete form.dataset.sub; delete form.dataset.subText;
        given.clear();
        out.hidden = false; out.classList.remove("bad");
        out.textContent = j.queued ? "Kept on this machine. It is stored when " + server + " is back."
          + (action === "answer" ? " Then, where answers start work and an agent worked this ticket (or there is a chief), it goes to that agent,"
             + " and the ticket says to whom; if nobody can take it, it is set aside here with the reason." : "")
          : j.said || words[action];
        text.value = "";
        if (action === "back" || (action === "later" && !document.getElementById("left"))) { location.reload(); return; }
        if (action !== "note" && document.getElementById("left")) {
          card.classList.add("gone");
          var left = document.getElementById("left"); left.textContent = Math.max(0, parseInt(left.textContent, 10) - 1);
          var tab = document.querySelector(".waitrow .n"); if (tab) { tab.textContent = left.textContent; }
          out.textContent += " " + left.textContent + " left for you.";        // the count he came to bring down, said where he looks
          document.dispatchEvent(new Event("waiting-changed"));       // the list's marks and heading count again, after this count
        } else if (action !== "note") { location.reload(); }
      }).catch(function (e) {
        out.hidden = false; out.classList.add("bad"); out.textContent = e.message;
      }).finally(function () { buttons.forEach(function (b) { b.disabled = false; }); });
    });
  });

  // The Work page (1.0.4): a stuck ticket is started, or closed as already done, where it stands in the list;
  // since 1.0.6 every row has the closing. The
  // row says what became of it and the counts follow, so that a list of finished work is cleared tap by tap without
  // the page moving.
  document.querySelectorAll("form.wkacts").forEach(function (form) {
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      var b = ev.submitter || form.querySelector("button"), close = b.value === "done";
      var card = form.closest(".card"), out = card.querySelector(".result"), buttons = form.querySelectorAll("button");
      buttons.forEach(function (x) { x.disabled = true; });
      post(close ? form.getAttribute("action") : b.getAttribute("formaction"), Object.assign({ seen: (form.querySelector('input[name="seen"]') || {}).value || "" }, close ? { action: "done" } : {})).then(function (j) {
        card.classList.add("gone");
        out.hidden = false; out.classList.remove("bad");
        out.textContent = close ? "Closed as done. It is under Finished." : words.start;
        var lane = card.group || card.closest("details");      // in a sorted list the row stands outside its area (1.1.2)
        var count = function (el, by) {
          if (!el) { return; }
          el.textContent = Math.max(0, parseInt(el.textContent, 10) + by);
          if (el.className === "lstuck" && el.textContent === "0") { el.parentNode.hidden = true; }
        };
        // 1.0.6: a row that was moving is closed here too; it leaves the moving count, not the stuck one
        var wasStuck = card.classList.contains("stuck");
        if (wasStuck) { count(document.getElementById("wstuck"), -1); count(lane && lane.querySelector(".lstuck"), -1); }
        if (close) {
          count(document.getElementById("wtotal"), -1); count(lane && lane.querySelector(".lcount"), -1);
          count(document.querySelector('.tabs3 a[href="/work"] b'), -1);        // the number on the Work tab
          if (!wasStuck) { count(document.getElementById("wmoving"), -1); }
        }
        else { count(document.getElementById("wmoving"), 1); }
        document.dispatchEvent(new Event("waiting-changed"));
      }).catch(function (e) {
        out.hidden = false; out.classList.add("bad"); out.textContent = e.message;
        buttons.forEach(function (x) { x.disabled = false; });
      });
    });
  });

  // The way back from a ticket is the list as he left it, sorted or narrowed, when he came from that list in this tab
  // and sent nothing here since; else the list afresh.
  var crumb = document.querySelector(".crumb a"), sent = false;
  if (crumb) {
    document.addEventListener("submit", function () { sent = true; }, true);
    crumb.addEventListener("click", function (ev) {
      if (sent || history.length < 2 || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button) { return; }
      if (document.referrer.split(/[?#]/)[0] === crumb.href) { ev.preventDefault(); history.back(); }
    });
  }

  // His words take a model some seconds to read: the page says so, and a second press is not sent. (In a thread the
  // card is saved in place, below.)
  document.addEventListener("submit", function (ev) {
    var form = ev.target, text = form.elements && form.elements.text;
    if (!form.classList || ev.defaultPrevented || !(form.classList.contains("approval") || form.classList.contains("reading")) || form.closest("#thread") || !text || !text.value.trim()) { return; }
    if (form.dataset.sent) { ev.preventDefault(); return; }
    form.dataset.sent = "1";
    var said = form.querySelector(".result") || document.createElement("p");
    if (!said.parentNode) { said.className = "result"; said.setAttribute("role", "status"); form.append(said); }
    said.hidden = false; said.textContent = "Reading your words\u2026";
  });
  window.addEventListener("pageshow", function () { document.querySelectorAll("form[data-sent]").forEach(function (f) { delete f.dataset.sent; }); });
  // Yes or No to a sentence read back to him, saved in place.
  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (!form.classList || !form.classList.contains("keeprule") || !ev.submitter || form.elements.back.value === "/rules") { return; }
    ev.preventDefault();
    var out = form.querySelector(".result"), keep = ev.submitter.value === "keep", buttons = form.querySelectorAll("button");
    buttons.forEach(function (b) { b.disabled = true; });
    post(form.getAttribute("action"), { action: ev.submitter.value, back: form.elements.back.value }).then(function () {
      out.hidden = false; out.classList.remove("bad"); out.textContent = keep ? "Kept. It stands on the page of your rules." : "Not kept. It was for this time only.";
      buttons.forEach(function (b) { b.hidden = true; });
    }).catch(function (e) { out.hidden = false; out.classList.add("bad"); out.textContent = e.message; buttons.forEach(function (b) { b.disabled = false; }); });
  });

  // Every list of tickets (For you, Work, Finished; the standby's list, with its find box alone): find by a word or a
  // ticket's number, sort either way, narrow to one kind (1.1.2). With nothing chosen the page stands in its groups.
  // With a sort, a find or a narrowing the rows stand in one list (#lflat), or in that list by area when he asks for it
  // ("Keep areas together"), and go back to their places after it.
  var filter = document.getElementById("filter"), wlist = document.getElementById("wlist");
  if (filter) {
    var shown = document.getElementById("wshown"), lflat = document.getElementById("lflat"), lmenu = document.getElementById("lmenu");
    var lsort = document.getElementById("lsort"), ldir = document.getElementById("ldir"), lshow = document.getElementById("lshow");
    var wappr = document.getElementById("wapprovals"), wprop = document.getElementById("wproposed"), wnone = document.getElementById("wnone");
    var ROW = "details.wrow, div.card.wk", all = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
    // what a sort reads from a row, its words each way, and the way it starts with. A row with nothing to sort by
    // (no due date) stands last whichever way the list runs.
    var SORTS = {
      created: { key: function (d) { return [d.created]; }, up: "Oldest first", down: "Newest first", first: "down" },
      moved: { key: function (d) { return [d.moved]; }, up: "Oldest first", down: "Newest first", first: "down" },
      due: { key: function (d) { return [d.due]; }, up: "Soonest first", down: "Latest first", first: "up" },
      num: { key: function (d) { return [+d.n]; }, up: "Lowest first", down: "Highest first", first: "up" },
      urgent: { key: function (d) { return [d.urgent === "1" ? 1 : 0, d.due ? 1 : 0, d.due ? -Date.parse(d.due) : 0]; },
                up: "Least urgent first", down: "Most urgent first", first: "down" }
    };
    // Every visit begins in the page's groups with all of it (1.1.5; from 1.1.2 a sort was kept on the device, so one
    // sort took the groups away for good). What he chose is kept with this entry of the browser's history alone: it is
    // there again when he comes back to the list from a ticket he opened in it.
    var show = "all", sort = "", dir = "down", byArea = false, marked = 0, areaBox = document.getElementById("larea"), lby = document.getElementById("lby");
    if (lsort) {
      forget("sort:" + lmenu.dataset.page);
      var nav = window.performance && performance.getEntriesByType ? performance.getEntriesByType("navigation")[0] : null;
      var was = nav && nav.type === "back_forward" && history.state && history.state.list;
      if (was) {
        if (SORTS[was.sort] && lsort.querySelector('option[value="' + was.sort + '"]')) { sort = was.sort; dir = was.dir === "up" ? "up" : "down"; }
        show = String(was.show || "all"); byArea = !!was.byArea; filter.value = String(was.q || "");
      }
      lsort.value = sort; lby.checked = byArea;
    }
    function keepView() {
      if (!lmenu) { return; }
      try { history.replaceState({ list: { sort: sort, dir: dir, show: show, byArea: byArea, q: filter.value } }, "", location.href); } catch (e) { /* kept for this view only */ }
    }
    function cmp(a, b) { for (var i = 0; i < a.length; i++) { if (a[i] < b[i]) { return -1; } if (a[i] > b[i]) { return 1; } } return 0; }
    function inOrder(rows) {
      if (!sort) { return rows.slice().sort(function (a, b) { return a.placeNo - b.placeNo; }); }
      var by = SORTS[sort], way = dir === "up" ? 1 : -1;
      return rows.map(function (r) { var k = by.key(r.dataset); return { r: r, k: k, none: k[0] === "" || k[0] === undefined, n: +r.dataset.n }; })
        .sort(function (a, b) { return a.none !== b.none ? (a.none ? 1 : -1) : way * (cmp(a.k, b.k) || a.n - b.n); })
        .map(function (x) { return x.r; });
    }
    function matches(text, q) {
      if (!q) { return true; }
      var num = /^#?t?-?0*(\d+)$/.exec(q);                 // "244", "t244", "T-0244", "#244": that ticket's number
      if (num && new RegExp("\\bt-0*" + num[1] + "\\b").test(text)) { return true; }
      return text.indexOf(q) >= 0;
    }
    // what a narrowing keeps: a ticket, with or without a proposal ("approvals" are the cards, never a ticket)
    function fits(d, s) {
      return s === "all" || (s === "urgent" && d.urgent === "1") || (s === "due" && d.soon === "1") || (s === "stuck" && d.stuck === "1")
        || s === "lane:" + d.lane || (!!d.agent && s === "agent:" + d.agent) || (!!d.from && s === "from:" + d.from)
        || (s === "nodate" && d.urgent !== "1" && d.dated !== "1");
    }
    var wurgent = document.getElementById("wurgent"), wleft = document.getElementById("left");
    // a group of proposals says how many of it stand in sight and ticked: that many are approved with it
    function groupCounts() {
      if (!wprop) { return; }
      all("details.lane", wprop).forEach(function (g) {
        var b = g.querySelector(".gcount"), n = all(".card.proposal:not([hidden])", g).filter(function (p) {
          var tick = p.querySelector('input[type="checkbox"]'); return !tick || tick.checked;
        }).length;
        if (b) { b.textContent = String(n) === b.dataset.n ? n : n + " of " + b.dataset.n; }
      });
    }
    if (wprop) { wprop.addEventListener("change", groupCounts); }
    // one list, or every row back where the page had it. A group marked "keep" (put off, closed as not needed) is
    // never mixed into the list: its rows are found, narrowed and sorted where they stand.
    function place(rows, flat) {
      if (!lflat) { return; }
      rows.forEach(function (r) {
        if (r.place) { return; }
        r.place = document.createComment(""); r.placeNo = marked++; r.group = r.closest("details.lane, section.area");
        r.parentNode.insertBefore(r.place, r);
      });
      var parts = {};
      if (flat || sort) {
        inOrder(rows).forEach(function (r) {
          var keep = r.group && r.group.classList.contains("keep");
          if (keep && sort) { r.group.append(r); } else if (keep) { r.place.parentNode.insertBefore(r, r.place.nextSibling); } else if (byArea) { part(parts, r).append(r); } else { lflat.append(r); }
        });
        // the area whose first ticket comes first in the order stands first, and one with nothing in sight is not drawn
        Object.keys(parts).forEach(function (k) { lflat.append(parts[k]); });
      } else {
        rows.forEach(function (r) { r.place.parentNode.insertBefore(r, r.place.nextSibling); });
      }
      // a heading of the order before this one holds no row any more
      all(".byarea", lflat).forEach(function (p) { if (!p.querySelector(ROW)) { p.remove(); } });
      lflat.hidden = !(flat || sort);
    }
    function part(parts, r) {
      var lane = r.dataset.lane || "", k = "lane:" + lane;
      if (!parts[k]) {
        var s = document.createElement("section"), h = document.createElement("h2"), b = document.createElement("b");
        s.className = "area byarea"; b.className = "acount"; h.append(lane ? lane.charAt(0).toUpperCase() + lane.slice(1) : "Other", b);
        s.append(h); parts[k] = s;
      }
      return parts[k];
    }
    function option(value, text, n, into) {
      if (!n && value !== "all" && value !== show) { return; }
      var o = document.createElement("option"); o.value = value; o.textContent = text + " (" + n + ")"; into.append(o);
    }
    // what can be shown is read from the rows as they stand now, each with its count: a ticket answered a moment ago
    // is no longer counted, and what nothing would match is not offered
    function choices(items, cards) {
      if (!lshow) { return; }
      var n = function (s) { return items.filter(function (r) { return fits(r.dataset, s); }).length; };
      lshow.textContent = "";
      option("all", "Everything", items.length + cards.length, lshow);
      [["urgent", "Urgent"], ["due", "Due soon"], ["nodate", "No date"], ["approvals", "Approvals"], ["stuck", "Stuck"]].forEach(function (x) {
        option(x[0], x[1], x[0] === "approvals" ? cards.length : n(x[0]), lshow);
      });
      // who raised it is named as its tag says it ("From Old list"), read from that tag (1.2.6)
      var said = {}; all(".chip.pick[data-show^='from:']").forEach(function (c) { said[c.dataset.show.slice(5)] = c.textContent.replace(/^From /, ""); });
      [["lane", "Area"], ["from", "From"], ["agent", "Put to you by"]].forEach(function (x) {
        var names = {}; items.forEach(function (r) { if (r.dataset[x[0]]) { names[r.dataset[x[0]]] = 1; } });
        if (show.indexOf(x[0] + ":") === 0 && show.length > x[0].length + 1) { names[show.slice(x[0].length + 1)] = 1; }
        var g = document.createElement("optgroup"); g.label = x[1];
        Object.keys(names).sort().forEach(function (k) { option(x[0] + ":" + k, x[0] === "from" && said[k] ? said[k] : k.charAt(0).toUpperCase() + k.slice(1), n(x[0] + ":" + k), g); });
        if (g.children.length) { lshow.append(g); }
      });
      lshow.value = show;
    }
    function wapply(ev) {
      var answered = !!(ev && ev.type === "waiting-changed");       // he answered a row a moment ago: nothing moves under him
      var q = filter.value.trim().toLowerCase(), rows = all(ROW), narrowed = !!q || show !== "all";
      var cards = wappr ? all(".card", wappr) : [], props = wprop ? all(".card.proposal", wprop) : [];
      if (!answered) { place(rows, narrowed); }
      // a row he put off (under Later) is not one of those that wait: it is not in the count until its day (1.0.1)
      var live = rows.filter(function (r) { return !r.classList.contains("gone") && !r.closest("details.lane.later"); }), seen = 0;
      rows.forEach(function (r) {
        // one just answered stays where it was, with what became of it, until he narrows or sorts the list
        var gone = r.classList.contains("gone"), ok = gone ? (answered ? !r.hidden : !narrowed) : matches(r.dataset.text || "", q) && fits(r.dataset, show);
        r.hidden = !ok; if (ok && live.indexOf(r) >= 0) { seen++; }
      });
      var aseen = 0, pseen = 0;
      cards.forEach(function (c) {
        var ok = (show === "all" || show === "approvals") && matches(c.dataset.text || "", q); c.hidden = !ok; if (ok) { aseen++; }
      });
      // a proposal narrowed out of sight is not approved with its group: its tick is not sent
      props.forEach(function (p) {
        var ok = matches(p.dataset.text || "", q) && fits(p.dataset, show), tick = p.querySelector('input[type="checkbox"]');
        p.hidden = !ok; if (tick) { tick.disabled = !ok; } if (ok) { pseen++; }
      });
      if (wappr) { wappr.hidden = !aseen; }
      if (wprop) { wprop.hidden = !pseen; }
      if (wlist) { wlist.hidden = !rows.some(function (r) { return !r.hidden; }); }
      all("details.lane, section.area").forEach(function (d) {
        if (d.classList.contains("answered")) { return; }
        var any = d.querySelector("details.wrow:not([hidden]), div.card.wk:not([hidden]), .card.proposal:not([hidden])");
        d.hidden = !any;
        // a group opened to show what was found is folded again after it, unless a row in it stands open
        if (narrowed && any && !d.open) { d.open = true; d.dataset.opened = "1"; }
        else if (!narrowed && d.dataset.opened) { delete d.dataset.opened; if (!d.querySelector("details.wrow[open]")) { d.open = false; } }
      });
      var total = live.length + cards.length + props.length, inSight = seen + aseen + pseen;
      if (shown) {
        shown.hidden = !narrowed && !sort;
        if (areaBox) { areaBox.hidden = !narrowed && !sort; }
        var said = document.getElementById("wsaid"), what = lshow && show !== "all" ? lshow.options[lshow.selectedIndex] : null;
        var name = !narrowed || show === "all" || !what ? "" : what.textContent.replace(/ \(\d+\)$/, "");
        var by = sort ? lsort.options[lsort.selectedIndex].textContent + ", " + SORTS[sort][dir].toLowerCase() : "";
        said.textContent = (narrowed ? "Showing " + inSight + " of " + total + (name ? ": " + name : "") + "." : "") + (by ? (narrowed ? " " : "") + "Sorted by " + by.charAt(0).toLowerCase() + by.slice(1) + (byArea ? ", in each area" : "") + "." : "");
      }
      if (lmenu) { lmenu.classList.toggle("on", !!sort || show !== "all"); }
      if (ldir) {
        ldir.hidden = !sort;
        all("button", ldir).forEach(function (b) {
          b.querySelector("span").textContent = sort ? SORTS[sort][b.dataset.dir] : "";
          b.setAttribute("aria-pressed", b.dataset.dir === dir ? "true" : "false");
        });
      }
      if (wnone) { wnone.hidden = !narrowed || inSight > 0 || rows.some(function (r) { return !r.hidden; }); }
      all("#lflat .byarea").forEach(function (p) { p.querySelector(".acount").textContent = all(ROW, p).filter(function (r) { return !r.hidden && !r.classList.contains("gone"); }).length; });
      groupCounts();
      if (!answered) { keepView(); }
      // the heading counts as the list does; on the standby, each lane's heading too
      var items = live.concat(props), urgentNow = items.filter(function (r) { return r.dataset.urgent === "1"; }).length;
      if (wurgent) { wurgent.textContent = urgentNow ? ", " + urgentNow + " urgent" : ""; }
      if (wleft && wlist) { wleft.textContent = total; }
      all("details.lane").forEach(function (d) {
        var b = d.querySelector(".lcount"); if (!b || d.hidden) { return; }
        if (d.querySelector("details.wrow")) { b.textContent = all("details.wrow:not(.gone)", d).length; }
        else if (d.classList.contains("keep")) { b.textContent = all("div.card.wk:not([hidden])", d).length; }
      });
      choices(items, cards);
    }
    filter.addEventListener("input", wapply);
    document.addEventListener("waiting-changed", wapply);
    var clear = function () { filter.value = ""; show = "all"; };
    if (lmenu) {
      lsort.addEventListener("change", function () { sort = lsort.value; if (sort) { dir = SORTS[sort].first; } wapply(); });
      ldir.addEventListener("click", function (ev) { var b = ev.target.closest("button"); if (b) { dir = b.dataset.dir; wapply(); } });
      lby.addEventListener("change", function () { byArea = lby.checked; wapply(); });
      lshow.addEventListener("change", function () { show = lshow.value; wapply(); });
      document.getElementById("lreset").addEventListener("click", function () { clear(); sort = lsort.value = ""; byArea = lby.checked = false; wapply(); });
      document.addEventListener("click", function (ev) { if (lmenu.open && !lmenu.contains(ev.target)) { lmenu.open = false; } });
      lmenu.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && lmenu.open) { lmenu.open = false; lmenu.querySelector("summary").focus(); } });
    }
    // A tag on a card (its area, who raised it, "No date") is a way to narrow the list to its kind with one tap (1.2.6).
    // It does not open or close the card it is on.
    document.addEventListener("click", function (ev) {
      var c = ev.target.closest && ev.target.closest(".chip.pick[data-show]");
      if (!c || !lshow) { return; }
      ev.preventDefault(); ev.stopPropagation();
      show = c.dataset.show; filter.value = "";
      if (lshow.querySelector('option[value="' + CSS.escape(show) + '"]')) { lshow.value = show; }      // the line above the list names it
      wapply();
      var top = document.getElementById("wbar"); if (top && top.scrollIntoView) { top.scrollIntoView({ block: "start" }); }
    }, true);
    var wclear = document.getElementById("wclear");
    if (wclear) { wclear.addEventListener("click", function () { clear(); wapply(); }); }
    wapply();
    // A row opened is a row to answer: the cursor goes to its box (where there is a keyboard; a phone's would cover the row).
    if (wlist) {
      wlist.addEventListener("toggle", function (ev) {
        var d = ev.target; if (!d.open || !d.matches("details.wrow") || d.classList.contains("gone")) { return; }
        var t = d.querySelector("textarea");
        if (t && window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches) { t.focus({ preventScroll: true }); }
      }, true);
    }
  }
  // Talk: send without leaving, then watch for the reply.
  var thread = document.getElementById("thread"), say = document.getElementById("say");
  if (thread && say) {
    var agent = thread.dataset.agent, pending = document.getElementById("pending"), given = giverOf(say);
    function add(m) {
      if (thread.querySelector('[data-id="' + m.id + '"]')) { return; }
      var none = thread.querySelector(".empty-thread"); if (none) { none.remove(); }
      var li = document.createElement("li"); li.dataset.id = m.id;
      if (m.aside) {                                  // what agents tell each other: one folded line
        li.className = "sys aside";
        var fold = document.createElement("details"), head = document.createElement("summary"), at0 = document.createElement("time"), all0 = document.createElement("div");
        at0.setAttribute("datetime", m.at); all0.className = "pre md"; all0.textContent = m.body; formatted(all0);
        head.append(at0, " " + (m.sender === "console" ? "Sutradhar" : m.sender) + " to " + m.to + ": " + m.body.split("\n")[0].slice(0, 140));
        fold.append(head, all0); li.append(fold);
        var below = thread.querySelector("li.ask article.urgent");
        thread.insertBefore(li, below ? below.closest("li") : null); localTimes(li); nameCommits(li);
        return;
      }
      if (m.sender === "console") {                   // what the console itself says: a line in the stream, not a bubble
        li.className = "sys";
        var st = document.createElement("time"); st.setAttribute("datetime", m.at);
        var sb = document.createElement("span"); sb.className = "pre md"; sb.textContent = m.body; formatted(sb);
        li.append(st, " ", sb);
        var o = thread.querySelector("li.ask article.urgent");
        thread.insertBefore(li, o ? o.closest("li") : null); localTimes(li); nameCommits(li); li.scrollIntoView({ block: "end" });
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
      if (m.cards) { var hold = document.createElement("template"); hold.innerHTML = m.cards; li.append(hold.content); placeCards(li); }
      if (m.searched && m.searched.length) {
        var sp = document.createElement("p"); sp.className = "searched"; sp.textContent = "Searched before answering: " + m.searched.join(", ");
        li.append(sp);
      }
      var open = thread.querySelector("li.ask article.urgent");
      thread.insertBefore(li, open ? open.closest("li") : null); localTimes(li); nameCommits(li);
      li.scrollIntoView({ block: "end" });
    }
    // One question at a time. The timer, a tab coming back and a send can all ask in the same moment: two answers
    // on their way could arrive in the wrong order, and the older one set the place back. A question asked while one
    // is out waits for it, and only one waits. The page asks from the place it has read to and is given what comes
    // after it, the oldest first; while the answer says more waits there, it asks again at once.
    // A question that gets no answer is given up after a while and asked again: a phone that changes from one network
    // to another leaves it hanging for minutes, and with one question at a time the page would stand still (1.3.8).
    var asking = false, askAgain = false, GIVES_UP = 20000;
    function poll() {
      if (asking) { askAgain = true; return; }
      asking = true;
      var stop = typeof AbortController === "function" ? new AbortController() : null;
      var late = stop && setTimeout(function () { stop.abort(); }, GIVES_UP);
      var from = thread.dataset.cursor || "";
      fetch("/talk/" + agent + "/messages?cursor=" + encodeURIComponent(from)
            + (thread.dataset.t ? "&t=" + encodeURIComponent(thread.dataset.t) : ""),
            stop ? { credentials: "same-origin", signal: stop.signal } : { credentials: "same-origin" })
        .then(function (r) {
          // a place the console does not take (its key changed): the page is drawn again, as after a reset
          if (r.status === 400 && from) { drawAgain(); return null; }
          return r.ok ? r.json() : null;
        })
        .then(function (j) { polled(from, j); })
        .catch(function () {})
        .then(function () { clearTimeout(late); asking = false; if (askAgain) { askAgain = false; poll(); } });
    }
    // The thread was put back to an earlier state on the console (a restore), or the place this page holds is not
    // taken any more: what the page shows may be of a history that is gone, and appending to it would leave a gap.
    // The page is loaded again from the thread's record, with what stands in the box kept and a line that says so.
    var AGAIN = "drawnAgain:" + location.pathname + location.search;
    function drawAgain() {
      if (sending || unsure) { return; }            // a send that is not settled is held only by this page: it waits
      var was = null;
      try { was = JSON.parse(sessionStorage.getItem(AGAIN) || "null"); } catch (e) { was = null; }
      if (was && Date.now() - was.at < 30000) { return; }            // just done: no loop if the console keeps saying so
      try { sessionStorage.setItem(AGAIN, JSON.stringify({ at: Date.now(), text: say.elements.text.value, fresh: true })); } catch (e) { /* private mode */ }
      location.reload();
    }
    (function () {
      var was = null;
      try { was = JSON.parse(sessionStorage.getItem(AGAIN) || "null"); } catch (e) { was = null; }
      if (!was || !was.fresh) { return; }
      try { sessionStorage.setItem(AGAIN, JSON.stringify({ at: was.at })); } catch (e) { /* private mode */ }
      if (was.text) { say.elements.text.value = was.text; }
      var note = document.createElement("p"); note.className = "pending"; note.id = "drawnagain";
      note.textContent = "This thread was put back to an earlier state on the console. It is shown again from its record.";
      pending.parentNode.insertBefore(note, pending);
    })();
    function polled(from, j) {
          if (!j) { return; }
          if (j.reset) { drawAgain(); return; }
          if ((thread.dataset.cursor || "") !== from) { return; }      // the place moved since this was asked: an old answer
          if (j.version && loadedAs && j.version !== loadedAs && sessionStorage.getItem("reloadedFor") !== j.version
              && !say.elements.text.value.trim() && !given.busy() && !sending && !unsure) {
            sessionStorage.setItem("reloadedFor", j.version);      // once per version: no loop if the page cannot change
            location.reload(); return;
          }
          j.messages.forEach(add);                          // what is shown already is left out by its id
          if (j.next_cursor) { thread.dataset.cursor = j.next_cursor; }
          if (j.has_more) { askAgain = true; }                // it slept through more than one answer holds
          // The panel's thread list and this thread's title change once something is said in it.
          var list = document.getElementById("threadlist"), title = document.getElementById("ttitle");
          if (list && j.threads_html && list.dataset.was !== j.threads_html) {
            var keep = list.querySelector("details.notes"), open = keep && keep.open;
            glide(list, ".th", function () { list.innerHTML = j.threads_html; }); list.dataset.was = j.threads_html; localTimes(list);
            list.querySelectorAll(".md").forEach(formatted); nameCommits(list);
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
          var page = document.scrollingElement || document.documentElement;
          var atFoot = page.scrollHeight - page.scrollTop - window.innerHeight < 60, stood = pending.offsetHeight;
          pending.hidden = !j.status;
          if (j.status) { if (j.status_html) { pending.innerHTML = j.status_html; } else { pending.textContent = j.status; } }
          if (typeof barh === "function") { barh(); }           // the line at the foot may have come or gone
          if (atFoot && pending.offsetHeight > stood) { page.scrollTop = page.scrollHeight; }      // and is not left behind the box
          // Approval cards: a new request is added, one answered here or elsewhere is redrawn.
          (j.approvals || []).forEach(function (a) {
            var have = document.getElementById("approval-" + a.id);
            if (have && have.dataset.stamp === a.stamp) { return; }
            var li = have ? have.closest("li") : document.createElement("li");
            // What he had typed or unticked on a card that has grown meanwhile is kept, and a step that came while he
            // was reading comes unticked and marked: his yes is for what he has seen (the review of 1.1.3: it came
            // ticked, and the press took the card's new version with it).
            var typed = have ? (have.querySelector('textarea[name="text"]') || {}).value : "", off = {};
            var known = have ? (have.dataset.steps || "").trim().split(/\s+/) : null, late = have && have.dataset.late ? have.dataset.late.split(" ") : [];
            if (have) { have.querySelectorAll('input[name="acts"]').forEach(function (x) { if (!x.checked) { off[x.value] = 1; } }); }
            li.className = "them ask"; li.innerHTML = a.html; localTimes(li); li.querySelectorAll(".md").forEach(formatted); nameCommits(li);
            var box = li.querySelector('textarea[name="text"]'); if (box && typed) { box.value = typed; }
            li.querySelectorAll('input[name="acts"]').forEach(function (x) { if (off[x.value]) { x.checked = false; } });
            var fresh = li.querySelector(".approvalcard.urgent");
            if (fresh && known) {
              var now = (fresh.dataset.steps || "").trim().split(/\s+/);
              late = late.filter(function (n) { return now.indexOf(n) >= 0; });
              now.forEach(function (n) {
                if (known.indexOf(n) >= 0) { return; }
                late.push(n);
                var tick = li.querySelector('input[name="acts"][value="' + n + '"]'); if (tick) { tick.checked = false; }
              });
              late.forEach(function (n) { var row = li.querySelector('.jobstep[data-step="' + n + '"]'); if (row) { row.classList.add("late"); } });
              if (late.length) {
                fresh.dataset.late = late.join(" ");
                var say1 = document.createElement("p"); say1.className = "grown"; say1.setAttribute("role", "status");
                say1.textContent = (late.length > 1 ? "Steps were" : "A step was") + " added while you had this card open. " +
                  (late.length > 1 ? "They are" : "It is") + " marked new and not ticked: tick what may run too. Approve leaves out what is not ticked.";
                fresh.insertBefore(say1, fresh.firstChild);
              }
            }
            if (!have) { thread.append(li); li.scrollIntoView({ block: "end" }); }
          });
    }
    // One send at a time. The button is shut while a send is on its way, but the keyboard sends too (Enter, and
    // Ctrl+Enter everywhere), and that does not ask the button: the form itself refuses a second send until the first
    // is answered. What he types meanwhile waits in the box.
    // A send keeps its words and its id together from the moment it is made until the console answers for that id.
    // When no answer comes (the line dropped, perhaps after the console took it), the send is not put back into the
    // box: it is kept as it was, `unsure`, with a line that says so, and the next press of Send sends that same send
    // again under its own id; the console then answers with what the first came to, or does it once. What he has typed
    // since stays in the box and is a new send with a new id, never part of the old one: merged into it, the first
    // instruction went out a second time under a new id. A send the console refused was not made: its words and files
    // go back, above what he has typed since.
    var sending = false, unsure = null;
    function unsureLine(text) {
      var el = document.getElementById("unsure");
      if (!text) { if (el) { el.remove(); } return; }
      if (!el) { el = document.createElement("p"); el.id = "unsure"; el.className = "pending"; el.setAttribute("role", "status"); pending.parentNode.insertBefore(el, pending); }
      el.textContent = text;
    }
    function go(what) {
      var text = say.elements.text, b = say.querySelector("button[type=submit]");
      sending = true; b.disabled = true;
      post(say.getAttribute("action"), { text: what.whole, tool: what.tool, intent: what.intent, seen: what.seen })
        .then(function () { unsure = null; unsureLine(""); if (given.gone) { given.gone(what.files); } poll(); })
        .catch(function (e) {
          if (e.refused && e.refused === what.intent) {   // the console itself, of this very send: it was not made
            unsure = null; unsureLine("");
            text.value = what.sent + (text.value ? "\n" + text.value : ""); if (given.put) { given.put(what.files); } grow();
            pending.hidden = false; pending.textContent = e.message;
          } else {
            unsure = what;
            var words = what.sent.split("\n")[0];
            unsureLine("Your last message may not have reached the console: \u201c" + (words.length > 80 ? words.slice(0, 80) + "\u2026" : words)
                       + "\u201d. Press Send to send it again. What you have typed since stays in the box and is not part of it.");
          }
        })
        .finally(function () { sending = false; b.disabled = false; });
    }
    say.addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (sending) { return; }                       // one send at a time, whatever was pressed
      if (unsure) { go(unsure); return; }            // the one that is not confirmed goes first, as it was
      var text = say.elements.text, whole = withFiles(text.value, given);
      if (given.busy()) { pending.hidden = false; pending.textContent = "A file is still being sent. Wait for it, then send."; return; }
      if (given.failed()) { pending.hidden = false; pending.textContent = "A file was not sent. Take it off (the cross on it), then send; give it again if you want it sent."; return; }
      if (!whole) { return; }
      // What is sent leaves the box and the list at this moment, so what he types and gives while the send is on its
      // way is new, whatever it is.
      var what = { whole: whole, sent: text.value, tool: say.elements.tool ? say.elements.tool.value : "",
                   files: given.take ? given.take() : [],
                   seen: thread.dataset.cursor || "",       // the place this page has read to: what he was shown
                   intent: (window.crypto && crypto.randomUUID) ? crypto.randomUUID()
                     : Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12) };
      text.value = ""; grow();
      go(what);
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
      if (form.elements.text.value.trim()) { out.hidden = false; out.classList.remove("bad"); out.textContent = "Reading your words\u2026"; }
      post(form.getAttribute("action"), { action: ev.submitter.value, text: form.elements.text.value,
                                          treat: form.elements.treat.value, back: form.elements.back.value,
                                          treat_on: form.elements.treat_on && form.elements.treat_on.checked ? "1" : "",
                                          seen_n: form.elements.seen_n ? form.elements.seen_n.value : "",
                                          seen_v: form.elements.seen_v ? form.elements.seen_v.value : "",
                                          treat_type: form.elements.treat_type ? form.elements.treat_type.value : "",
                                          picked: form.elements.picked ? "1" : "",
                                          acts: Array.prototype.map.call(form.elements, function (x) { return x.name === "acts" && x.checked ? x.value : ""; }).join(" ").trim() })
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
      // what stands over the foot of the thread (the box, the line above it): the newest message stops above it (1.3.9)
      // measured, with whatever lines stand between the two (what is going on, a notice, a send in doubt) and their
      // spaces: counted by its height alone, the line that says what the work is doing stood half behind the box (1.4.1)
      var foot = say.previousElementSibling, gap = 0;
      while (foot && foot !== thread && !foot.offsetHeight) { foot = foot.previousElementSibling; }
      if (foot && foot !== thread) {
        gap = foot.getBoundingClientRect().bottom + (parseFloat(getComputedStyle(foot).marginBottom) || 0) - thread.getBoundingClientRect().bottom;
      }
      s.setProperty("--footh", (say.offsetHeight + Math.max(0, gap)) + "px");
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
  function forget(k) { try { localStorage.removeItem(k); } catch (e) { /* private mode */ } }
  function recall(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function shut() {
    [side, panel].forEach(function (el) { if (el) { el.classList.remove("open"); } });
    if (scrim) { scrim.classList.remove("on"); }
    if (/^#(side|panel)$/.test(location.hash)) { history.replaceState(history.state, "", location.pathname + location.search); }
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

  // Rows that change places slide to their new ones, so the eye can follow (not for who asked for less motion).
  function glide(root, sel, change) {
    var tops = {}, key = function (r) { return r.dataset.agent || r.getAttribute("href"); };
    root.querySelectorAll(sel).forEach(function (r) { tops[key(r)] = r.offsetTop; });
    change();
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) { return; }
    root.querySelectorAll(sel).forEach(function (r) {
      var by = tops[key(r)] === undefined ? 0 : tops[key(r)] - r.offsetTop;
      if (by && r.animate) { r.animate([{ transform: "translateY(" + by + "px)" }, { transform: "none" }], { duration: 240, easing: "ease-out" }); }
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
        if (!small && a.ago) { small = document.createElement("small"); row.append(small); }
        if (a.href) { row.setAttribute("href", a.href); }
        if (a.waits) { if (small) { small.hidden = true; } badge(row, a.waits); }
        else {
          badge(row, 0);
          if (small) { small.hidden = false; small.className = a.busy ? "busy" : ""; small.textContent = a.busy ? "working" : a.ago; }
        }
      });
      // the one spoken with last moves up by itself, as its threads do (1.1.6); the chief and the pinned ones stay put
      var nav = side.querySelector("nav.agents"), up = {}; (j.order || []).forEach(function (n) { up[n] = 1; });
      var rows = nav ? Array.prototype.filter.call(nav.querySelectorAll("a.row[data-agent]"), function (r) { return up[r.dataset.agent]; }) : [];
      var now = rows.map(function (r) { return r.dataset.agent; }), then = (j.order || []).filter(function (n) { return now.indexOf(n) >= 0; });
      if (now.join() !== then.join()) {
        glide(nav, "a.row[data-agent]", function () { then.forEach(function (n) { nav.append(rows[now.indexOf(n)]); }); });
      }
    }).catch(function () {});
  }
  setInterval(counts, 15000);

  // The Tools page follows what is under way: only a part whose stamp changed is drawn again, so a code being pasted,
  // or a page being read aloud, is left alone.
  var bench = document.getElementById("tools");
  if (bench) {
    var follow = function () {
      setTimeout(function () {
        if (document.hidden) { return follow(); }
        fetch("/tools/part", { credentials: "same-origin" }).then(function (r) { return r.ok && !r.redirected ? r.text() : ""; }).then(function (t) {
          var now = t ? new DOMParser().parseFromString(t, "text/html").getElementById("tools") : null;
          if (!now) { return; }
          var parts = function (root) { return Array.prototype.map.call(root.querySelectorAll("[data-part]"), function (p) { return p.dataset.part; }).join(); };
          if (parts(now) !== parts(bench)) { bench.innerHTML = now.innerHTML; }
          else {
            now.querySelectorAll("[data-part]").forEach(function (p) {
              var was = bench.querySelector('[data-part="' + p.dataset.part + '"]');
              if (was.dataset.stamp !== p.dataset.stamp) { was.replaceWith(document.importNode(p, true)); }
            });
            var old = bench.querySelectorAll(".place"), fresh = now.querySelectorAll(".place");
            old.forEach(function (h, i) { if (fresh[i] && h.innerHTML !== fresh[i].innerHTML) { h.innerHTML = fresh[i].innerHTML; } });
          }
          bench.dataset.moving = now.dataset.moving;
        }).catch(function () {}).then(follow);
      }, bench.dataset.moving === "1" ? 2000 : 30000);
    };
    follow();
    document.addEventListener("visibilitychange", function () { if (!document.hidden) { bench.dataset.moving = "1"; } });
    bench.addEventListener("click", function (ev) {
      var b = ev.target.closest("button[data-code]"); if (!b || !navigator.clipboard) { return; }
      navigator.clipboard.writeText(b.dataset.code).then(function () { b.textContent = "Copied"; }, function () {});
    });
  }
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
