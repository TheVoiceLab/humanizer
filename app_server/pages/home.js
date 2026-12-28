(function () {
  "use strict";
  var SIGNUP_URL = "/login/external?next=/app.html";
  var MIN_CHARS = 100;
  var MAX_CHARS = 20000;
  var MAX_FILE = 1024 * 1024;

  /* Flipping word */
  var flip = document.getElementById("flip");
  var words = ["essays", "reports", "articles", "emails", "cover letters", "stories"];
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
  if (flip && !reduce) { deleting = true; setTimeout(tick, 1600); }

  /* Try box */
  var form = document.getElementById("try-form");
  if (!form) return;
  var go = document.getElementById("try-go");
  var count = document.getElementById("try-count");
  var msg = document.getElementById("try-msg");
  var upload = document.getElementById("try-upload");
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

  upload.addEventListener("click", function () { file.click(); });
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
    msg.hidden = false;
    msg.className = "lp-try-msg";
    msg.innerHTML = '<span class="lp-spin" aria-hidden="true"></span><span>Humanizing your text\u2026</span>';
    setTimeout(function () {
      msg.innerHTML = "";
      var a = document.createElement("a");
      a.href = SIGNUP_URL;
      a.textContent = "Sign up now";
      msg.appendChild(a);
      msg.appendChild(document.createTextNode(" to see the result."));
      setTimeout(function () { window.location.href = SIGNUP_URL; }, 1500);
    }, 1800);
  });

  refresh();
})();
