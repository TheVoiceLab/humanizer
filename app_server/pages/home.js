(function () {
  "use strict";
  var SIGNIN_URL = "/login/external?next=/app.html"; /* the provider's page offers both sign up and log in */
  var TOOL_URL = "/app.html#human";
  var TEXT_KEY = "ed-try-text";
  var MIN_CHARS = 100;
  var MAX_CHARS = 20000;
  var MAX_FILE = 1024 * 1024;

  /* Header: no background at the top of the page, frosted bar once scrolled */
  var header = document.querySelector(".lp-header");
  function onScroll() {
    if (header) header.classList.toggle("is-scrolled", window.scrollY > 8);
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  /* Flipping word */
  var flip = document.getElementById("flip");
  var words = ["essays", "reports", "articles", "emails", "letters", "stories"];
  var textarea = document.getElementById("try-text");
  var idx = 0;
  var pos = words[0].length;
  var deleting = false;
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function paused() { return document.hidden || document.activeElement === textarea; }

  /* Types the word out, holds, deletes it, then moves to the next one. */
  function tick() {
    var delay;
    if (paused()) { setTimeout(tick, 300); return; }
    var word = words[idx];
    if (!deleting) {
      pos++;
      flip.textContent = word.slice(0, pos);
      if (pos >= word.length) { deleting = true; delay = 1600; } else { delay = 90; }
    } else {
      pos--;
      flip.textContent = word.slice(0, pos);
      if (pos <= 0) { deleting = false; idx = (idx + 1) % words.length; delay = 250; } else { delay = 45; }
    }
    setTimeout(tick, delay);
  }
  // Reserve the width of the longest word: one invisible copy of each word sits in the same spot,
  // so the rest of the headline stays still while the word types (see .lp-type in home.css).
  if (flip) {
    var box = flip.closest(".lp-type");
    words.forEach(function (word) {
      var size = document.createElement("span");
      size.className = "lp-type-size";
      size.setAttribute("aria-hidden", "true");
      size.textContent = word;
      box.appendChild(size);
    });
  }
  if (flip && !reduce) { deleting = true; setTimeout(tick, 1600); }

  /* Detector belt: show /logos/<name>.svg (or .png) when the file exists; otherwise keep the styled name. */
  document.querySelectorAll(".lp-belt-track [data-logo]").forEach(function (item) {
    var name = item.getAttribute("data-logo");
    var label = item.textContent.trim();
    var exts = [".svg", ".png"];
    (function tryNext(i) {
      if (i >= exts.length) return;
      var img = new Image();
      img.alt = item.getAttribute("aria-hidden") === "true" ? "" : label;
      img.onload = function () { item.replaceChildren(img); };
      img.onerror = function () { tryNext(i + 1); };
      img.src = "/logos/" + name + exts[i];
    })(0);
  });

  /* Try box */
  var form = document.getElementById("try-form");
  if (!form) return;
  var go = document.getElementById("try-go");
  var count = document.getElementById("try-count");
  var msg = document.getElementById("try-msg");
  var upload = document.getElementById("try-upload");
  var plus = document.getElementById("try-plus");
  var menu = document.getElementById("try-menu");
  var paste = document.getElementById("try-paste");
  var file = document.getElementById("try-file");
  var running = false;

  function length() { return textarea.value.trim().length; }

  function refresh() {
    var n = length();
    var ok = n >= MIN_CHARS;
    count.textContent = ok ? "\u2713 " + n + " characters" : n + " / " + MIN_CHARS + " characters";
    count.classList.toggle("is-ok", ok);
    go.disabled = running;
    go.setAttribute("aria-disabled", ok ? "false" : "true");
  }

  var warnTimer = null;
  function warn() {
    count.classList.add("is-warn");
    clearTimeout(warnTimer);
    warnTimer = setTimeout(function () { count.classList.remove("is-warn"); }, 1500);
  }

  function show(text, isError) {
    msg.hidden = false;
    msg.className = "lp-try-msg" + (isError ? " is-error" : "");
    msg.textContent = text;
  }

  textarea.addEventListener("input", function () { msg.hidden = true; refresh(); });

  function setMenu(open) {
    menu.hidden = !open;
    plus.setAttribute("aria-expanded", open ? "true" : "false");
  }
  plus.addEventListener("click", function (e) { e.stopPropagation(); setMenu(menu.hidden); });
  document.addEventListener("click", function (e) {
    if (!menu.hidden && !menu.contains(e.target)) setMenu(false);
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !menu.hidden) { setMenu(false); plus.focus(); }
  });

  upload.addEventListener("click", function () { setMenu(false); file.click(); });

  paste.addEventListener("click", function () {
    setMenu(false);
    if (!navigator.clipboard || !navigator.clipboard.readText) {
      show("Your browser can't read the clipboard here. Paste into the box with Ctrl+V instead.", true);
      return;
    }
    navigator.clipboard.readText().then(function (t) {
      if (!t || !t.trim()) { show("Your clipboard has no text.", true); return; }
      if (t.length > MAX_CHARS) { show("That text is over " + MAX_CHARS.toLocaleString() + " characters.", true); return; }
      textarea.value = t;
      msg.hidden = true;
      refresh();
      textarea.focus();
    }, function () {
      show("Clipboard access was blocked. Paste into the box with Ctrl+V instead.", true);
    });
  });
  file.addEventListener("change", function () {
    var f = file.files && file.files[0];
    file.value = "";
    if (!f) return;
    if (!/\.(txt|md)$/i.test(f.name)) {
      show("Only .txt and .md files can be uploaded. For Word or PDF files, paste the text instead.", true);
      return;
    }
    if (f.size > MAX_FILE) { show("That file is over 1 MB. Try a shorter one.", true); return; }
    f.text().then(function (t) {
      if (t.length > MAX_CHARS) { show("That file is over " + MAX_CHARS.toLocaleString() + " characters.", true); return; }
      textarea.value = t;
      msg.hidden = true;
      refresh();
    }, function () { show("Could not read that file.", true); });
  });

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (running) return;
    if (length() < MIN_CHARS) { warn(); return; }
    running = true;
    go.disabled = true;
    go.classList.add("is-loading");
    go.setAttribute("aria-busy", "true");
    go.setAttribute("aria-label", "Processing");
    go.innerHTML = '<span class="lp-button-spin" aria-hidden="true"></span>';
    msg.hidden = true;

    /* app.js picks the text up from here. sessionStorage stays in this tab and survives the sign-in redirects. */
    try {
      sessionStorage.setItem(TEXT_KEY, textarea.value);
    } catch (err) {
      reset();
      show("Your browser is blocking storage, so we can't carry your text over. Copy it before you sign in.", true);
      return;
    }

    fetch("/api/session", { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (s) { return !!s.signedIn; })
      .catch(function () { return false; }) /* the tool page itself still requires sign-in */
      .then(function (signedIn) {
        if (signedIn) { window.location.href = TOOL_URL; return; }
        msg.hidden = false;
        msg.className = "lp-try-msg";
        msg.innerHTML = "";
        var a = document.createElement("a");
        a.href = SIGNIN_URL;
        a.textContent = "Sign up or log in";
        msg.appendChild(a);
        msg.appendChild(document.createTextNode(" to continue. Your text will be waiting."));
        setTimeout(function () { window.location.href = SIGNIN_URL; }, 1500);
      });
  });

  var goIcon = go.innerHTML;
  function reset() {
    running = false;
    go.classList.remove("is-loading");
    go.removeAttribute("aria-busy");
    go.setAttribute("aria-label", "Humanize");
    go.innerHTML = goIcon;
    refresh();
  }
  /* Coming back with the Back button can restore the page mid-spin. */
  window.addEventListener("pageshow", function (e) { if (e.persisted) { msg.hidden = true; reset(); } });

  refresh();
})();
