// Quick tool mode: pick a tool, paste text, choose its setting, run, read the output.
// Nothing is stored: no drafts, no revisions, no history of runs. Credits are charged like the workspace.
(() => {
  const $ = (id) => document.getElementById(id);
  // Same word rule as the workspace and the server prices, so the price shown is the price charged.
  const wordsOf = (t) => (t.match(/[A-Za-z][A-Za-z'’-]*/g) || []).length;
  const credits = (n) => (n === 0 ? "Free" : `${n.toLocaleString()} credit${n === 1 ? "" : "s"}`);

  // ---- the three tools: prices and limits match app/tohuman.py, app/detector.py, app/evaluation.py ----
  const TOOLS = {
    human: {
      title: "AI Traits Remover",
      desc: "Removes the patterns AI detectors look for, while keeping your meaning.",
      block: 500, // words per price step
      max: 2000,
      cost: (w) => (w > 0 ? Math.ceil(w / 500) * 10 : 0),
      action: () => "Remove AI traits",
    },
    detect: {
      title: "AI Detector Report",
      desc: "Content detection from mainstream AI detectors.",
      block: 500,
      max: 10000,
      cost: (w) => (w > 0 ? Math.ceil(w / 500) * 25 : 0),
      action: () => `Connect ${checked("detector").closest("label").querySelector("strong").textContent}`,
    },
    evaluate: {
      title: "Draft Evaluation",
      desc: "Scores your writing: vocabulary, sentences, voice, coherence, originality and CEFR level.",
      block: 0, // no price line: each engine card shows its own price
      max: Infinity,
      cost: (w) => evalCost(w, Number(checked("engine").dataset.multiplier)),
      action: () => `Evaluate with ${checked("engine").closest("label").querySelector("strong").textContent}`,
    },
  };
  // Per started 1,000 words × the engine's rate (Basic 0, Alternative 0.5, Advanced 1, Premium 2), rounded up, at least 1.
  const evalCost = (w, m) => (m === 0 || w === 0 ? 0 : Math.max(1, Math.ceil(Math.ceil(w / 1000) * m)));
  // Prices are always given as "N credits for a–b words": the price step the text falls in (the first one
  // when the box is empty).
  const band = (w, size) => {
    const n = Math.max(1, Math.ceil(w / size));
    return `${((n - 1) * size + 1).toLocaleString()}–${(n * size).toLocaleString()}`;
  };
  const engineRate = (w, m) => (m === 0 ? "Always free" : `${credits(evalCost(w || 1, m))} for ${band(w, 1000)} words`);
  const checked = (name) => document.querySelector(`input[name="${name}"]:checked`);
  const TOOL_IDS = Object.keys(TOOLS);

  let tool = "human";
  let balance = null;
  let busy = false;

  // ---- helpers ----
  async function api(path, options = {}) {
    const res = await fetch(path, { credentials: "same-origin", ...options });
    if (res.status === 401) { location.href = "/login?next=/app.html"; throw new Error("Please sign in again."); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = Array.isArray(data.detail) ? "Please check the fields and try again." : data.detail;
      throw new Error(detail || `Something went wrong (${res.status}).`);
    }
    return data;
  }
  const postJSON = (path, body) => api(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });

  // ---- credits and Stripe checkout ----
  const creditDialog = $("credit-dialog");
  const creditMsg = $("credit-msg");
  const creditBalance = $("credit-balance");
  function setBalance(n) {
    if (typeof n !== "number") return;
    balance = n;
    creditBalance.textContent = n.toLocaleString();
    paint();
  }
  function showCreditMessage(text, error = false) {
    creditMsg.textContent = text;
    creditMsg.classList.toggle("error", error);
    creditMsg.hidden = !text;
  }
  async function refreshCredits() {
    try {
      const data = await api("/api/credits");
      setBalance(data.balance);
    } catch {
      creditBalance.textContent = "—";
    }
  }
  $("credit-buy").addEventListener("click", () => { showCreditMessage(""); creditDialog.showModal(); });
  $("credit-dialog-close").addEventListener("click", () => creditDialog.close());
  for (const packageButton of document.querySelectorAll(".credit-package")) {
    packageButton.addEventListener("click", async () => {
      const amountCents = Number(packageButton.dataset.amountCents);
      packageButton.disabled = true;
      showCreditMessage("Opening secure checkout…");
      try {
        // Only the package amount is sent; the server decides how many credits it buys.
        const data = await postJSON("/api/credits/checkout", { amountCents, returnTo: "app" });
        if (!data.url) throw new Error("Checkout is not available yet.");
        location.href = data.url;
      } catch (e) {
        showCreditMessage(e.message, true);
        packageButton.disabled = false;
      }
    });
  }

  // Returning from Stripe Checkout: ?credits=success&session_id=cs_... or ?credits=cancelled
  function creditNotice(text, kind) {
    const box = $("credit-notice");
    $("credit-notice-text").textContent = text;
    box.classList.toggle("error", kind === "error");
    box.classList.toggle("ok", kind === "ok");
    box.hidden = !text;
  }
  $("credit-notice-close").addEventListener("click", () => { $("credit-notice").hidden = true; });
  async function handleCheckoutReturn() {
    const params = new URLSearchParams(location.search);
    const outcome = params.get("credits");
    if (!outcome) return;
    const sessionId = params.get("session_id");
    history.replaceState(null, "", location.pathname + location.hash); // don't re-run on refresh
    if (outcome === "cancelled") { creditNotice("Checkout was cancelled. You weren't charged.", "info"); return; }
    if (outcome !== "success" || !sessionId) return;
    creditNotice("Confirming your payment…", "info");
    for (let attempt = 0; attempt < 5; attempt++) {
      try {
        const r = await postJSON("/api/credits/confirm", { sessionId });
        setBalance(r.balance);
        if (r.pending) { await new Promise((ok) => setTimeout(ok, 2000)); continue; }
        creditNotice(r.duplicate
          ? "Those credits were already added to your balance."
          : `Payment received. ${r.added.toLocaleString()} credits were added to your balance.`, "ok");
        return;
      } catch (e) {
        creditNotice(e.message, "error");
        return;
      }
    }
    creditNotice("Your payment is still processing. Your credits will appear once it clears.", "info");
  }

  // ---- tool tabs (with the sliding highlight) ----
  const tabNav = document.querySelector(".app-nav");
  const tabIndicator = tabNav.querySelector(".tab-indicator");
  function placeIndicator() {
    const tab = tabNav.querySelector('.tool-tab[aria-selected="true"]');
    if (!tab) return;
    tabIndicator.style.width = `${tab.offsetWidth}px`;
    tabIndicator.style.transform = `translateX(${tab.offsetLeft}px)`;
    if (!tabNav.classList.contains("is-ready")) {
      void tabIndicator.offsetWidth; // commit the first position so it doesn't animate in from the left
      tabNav.classList.add("is-ready");
    }
  }
  window.addEventListener("resize", placeIndicator);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(placeIndicator);

  function select(id, focus = false) {
    if (!TOOLS[id]) id = "human";
    if (busy) return; // don't switch while a tool is running
    tool = id;
    for (const tab of document.querySelectorAll(".tool-tab")) {
      const on = tab.dataset.tool === id;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
      if (on && focus) tab.focus();
    }
    for (const card of document.querySelectorAll(".qd-card")) card.setAttribute("aria-pressed", String(card.dataset.pick === id));
    for (const box of document.querySelectorAll(".quick-opts")) box.hidden = box.dataset.for !== id;
    $("quick").setAttribute("aria-labelledby", `tab-${id}`);
    $("q-title").textContent = TOOLS[id].title;
    $("q-desc").textContent = TOOLS[id].desc;
    clearOutput();
    showMessage("");
    placeIndicator();
    history.replaceState(null, "", `#${id}`);
    paint();
  }
  for (const tab of document.querySelectorAll(".tool-tab")) {
    tab.addEventListener("click", () => select(tab.dataset.tool));
    tab.addEventListener("keydown", (e) => {
      const i = TOOL_IDS.indexOf(tab.dataset.tool);
      if (e.key === "ArrowRight" || e.key === "ArrowDown") { e.preventDefault(); select(TOOL_IDS[(i + 1) % TOOL_IDS.length], true); }
      if (e.key === "ArrowLeft" || e.key === "ArrowUp") { e.preventDefault(); select(TOOL_IDS[(i + TOOL_IDS.length - 1) % TOOL_IDS.length], true); }
    });
  }

  // The cards under the text box pick a tool too, then put the cursor in the box.
  for (const card of document.querySelectorAll(".qd-card")) {
    card.addEventListener("click", () => { select(card.dataset.pick); $("q-text").focus(); });
  }

  // ---- price, limits and the Run button ----
  const text = $("q-text");
  function paint() {
    const t = TOOLS[tool];
    const w = wordsOf(text.value);
    $("q-count").textContent = `${w.toLocaleString()} words`;
    // Engine cards show their price for this text.
    for (const input of document.querySelectorAll('input[name="engine"]')) {
      const m = Number(input.dataset.multiplier);
      input.closest("label").querySelector("[data-engine-price]").textContent = engineRate(w, m);
    }
    const cost = t.cost(w);
    // Empty for Draft Evaluation: the line then takes no space.
    $("q-rate").textContent = t.block ? `${credits(t.cost(w || 1))} for ${band(w, t.block)} words` : "";
    const problem = !w ? "" // an empty box needs no warning; Run just stays disabled
      : w > t.max ? `${t.title} takes up to ${t.max.toLocaleString()} words. Shorten your text.`
      : balance !== null && cost > balance ? "Not enough credits. Buy more credits to continue." : "";
    const warn = $("q-warn");
    warn.textContent = problem;
    warn.hidden = !problem;
    if (busy) return;
    const run = $("q-run");
    // With no text, the rate is already on the page (price line or engine card), so the button only names the action.
    run.textContent = w ? `${t.action()} · ${credits(cost)}` : t.action();
    run.disabled = !w || Boolean(problem);
    run.classList.toggle("short", run.disabled); // gray: nothing to run, too long, or not enough credits
  }
  text.addEventListener("input", paint);
  for (const input of document.querySelectorAll(".quick-opts input")) input.addEventListener("change", paint);

  function showMessage(msg, error = false, working = false) {
    const box = $("q-msg");
    box.textContent = msg;
    box.classList.toggle("error", error);
    box.classList.toggle("working", working);
    box.hidden = !msg;
  }

  // ---- output ----
  function clearOutput() {
    $("q-out").hidden = true;
    $("q-out-text").value = "";
    $("q-out-text").hidden = true;
    $("q-copy").hidden = true;
    $("q-out-list").replaceChildren();
  }
  // Each row is [label, value, explanation, level word]. The value can be text or an element (the CEFR button).
  function showRows(rows) {
    const list = $("q-out-list");
    list.replaceChildren();
    for (const [k, v, explain, word] of rows) {
      const dt = document.createElement("dt"); dt.textContent = k;
      const dd = document.createElement("dd"); dd.append(v);
      const extra = (tag, cls, content) => {
        const el = document.createElement(tag);
        el.className = cls;
        el.textContent = content;
        dd.append(el);
      };
      if (word && v !== "-") extra("span", "quick-level", word);
      if (explain) extra("small", "quick-explain", explain);
      list.append(dt, dd);
    }
  }

  // ---- CEFR pop-up: what the level means, with this text's level highlighted ----
  const cefrDialog = $("cefr-dialog");
  function openCefr(level) {
    for (const li of document.querySelectorAll("#cefr-list li")) li.classList.toggle("current", li.dataset.level === level);
    $("cefr-dialog-title").textContent = `CEFR level ${level}`;
    cefrDialog.showModal();
  }
  $("cefr-dialog-close").addEventListener("click", () => cefrDialog.close());
  function cefrButton(level) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "detail-value";
    b.textContent = level;
    b.setAttribute("aria-haspopup", "dialog");
    b.addEventListener("click", () => openCefr(level));
    return b;
  }
  $("q-copy").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("q-out-text").value);
    $("q-copy").textContent = "Copied";
    setTimeout(() => { $("q-copy").textContent = "Copy"; }, 1500);
  });

  const pct = (x, digits = 0) => (typeof x === "number" ? `${(x * 100).toFixed(digits)}%` : "-");
  const score = (x) => (typeof x === "number" ? `${Math.round(x)} / 5` : "-");
  // Same cut-offs and words as the workspace's Draft characteristics.
  const level = (x, lo, hi, names) => (typeof x !== "number" ? "" : x < lo ? names[0] : x > hi ? names[2] : names[1]);
  const grade = (x) => level(x, 2.5, 3.5, ["weak", "fair", "strong"]);

  function showHuman(data) {
    $("q-out-title").textContent = "Rewritten text";
    $("q-out-text").value = data.text || "";
    $("q-out-text").hidden = false;
    $("q-copy").hidden = false;
    const r = data.response || {};
    const det = r.scores && typeof r.scores.detectability === "number" && r.status === "completed" ? r.scores.detectability : null;
    const ratio = r.scores && typeof r.scores.change_ratio === "number" ? pct(r.scores.change_ratio) : "-";
    showRows([
      ...(det === null ? [] : [["Detectability score", `${det.toFixed(3)} (${(det * 100).toFixed(1)}%)`,
        "The rewriting engine's own estimate of how AI-like the new text looks. Lower is better; it isn't a guarantee for any detector."]]),
      ["Text changed", data.unchanged ? "No, returned unchanged" : `Yes (${ratio} of the text)`,
        "How much of your text was rewritten."],
    ]);
  }

  function showDetect(data) {
    const r = data.report || {};
    $("q-out-title").textContent = `AI report · ${r.name || "Detector"}`;
    const seg = [r.num_ai_segments, r.num_ai_assisted_segments, r.num_human_segments];
    showRows([
      ["Result", r.headline || r.prediction_short || "-", "The detector's one-line classification of the whole text."],
      ["Verdict", r.prediction || "-", "The detector's fuller statement of that result."],
      ["AI-written", pct(r.fraction_ai), "Share of the text the detector classes as generated by AI."],
      ["AI-assisted", pct(r.fraction_ai_assisted), "Share that looks written by a person and edited or polished with AI."],
      ["Human-written", pct(r.fraction_human), "Share the detector classes as written by a person."],
      ["Segments", seg.every((n) => typeof n === "number") ? `${seg[0]} AI · ${seg[1]} AI-assisted · ${seg[2]} human` : "-",
        "The detector splits the text into passages and classes each one. This counts them."],
    ]);
  }

  function showEvaluate(data, engineName) {
    const m = data.metrics || {};
    $("q-out-title").textContent = `Draft evaluation · ${engineName}`;
    showRows([
      ["CEFR level", m.cefr ? cefrButton(m.cefr) : "-",
        "English level your writing reads at, from A1 (beginner) to C2 (near-native). Click the level for details."],
      ["Genre", m.genre || "-", "The kind of writing this reads as."],
      ["Tone", m.tone || "-", "The attitude or mood a reader picks up."],
      ["Unique word rate", pct(m.unique), "Share of distinct words. Higher means less repetition.",
        level(m.unique, 0.4, 0.6, ["repetitive", "typical", "varied"])],
      ["Rare word rate", pct(m.rare), "Share of uncommon words. Very high can make text hard to read.",
        level(m.rare, 0.12, 0.28, ["plain", "balanced", "dense"])],
      ["Sentence complexity", typeof m.clauses === "number" ? `${m.clauses.toFixed(1)} clauses per sentence` : "-",
        "Average number of clauses in a sentence.", level(m.clauses, 1.8, 2.8, ["simple", "moderate", "complex"])],
      ["Sentence variation", pct(m.variation), "How much sentence lengths differ. Very even lengths read as AI-like.",
        level(m.variation, 0.3, 0.55, ["uniform (AI-like)", "some", "high (human-like)"])],
      ["Descriptive language", score(m.descriptive),
        "Concrete, sensory detail. 1 is flat and abstract, 5 is vivid and precise.", grade(m.descriptive)],
      ["Mechanics", score(m.mechanics),
        "Grammar, punctuation and word use. 1 has frequent errors, 5 is clean.", grade(m.mechanics)],
      ["Voice", score(m.voice), "How much a distinct writer comes through. 1 is generic.", grade(m.voice)],
      ["Coherence", score(m.coherence), "How well each part follows from the last.", grade(m.coherence)],
      ["Originality", score(m.originality), "1 relies on clichés and stock phrases, 5 has fresh ideas and wording.",
        grade(m.originality)],
    ]);
  }

  // ---- recent runs: this browser only (localStorage), newest first ----
  // The server keeps nothing from quick mode, so the list lives with the visitor and Clear removes it.
  const RECENT_KEY = "ed-quick-recent";
  const RECENT_MAX = 8;
  const RECENT_LABEL = { human: "AI traits removed", detect: "AI check", evaluate: "Draft evaluation" };
  let lastData = null;
  let lastEngine = "";
  function readRecent() {
    try {
      const list = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      return Array.isArray(list) ? list.filter((r) => r && TOOLS[r.tool] && typeof r.input === "string") : [];
    } catch { return []; }
  }
  function writeRecent(list) {
    // If the browser runs out of room, keep dropping the oldest entry until it fits.
    while (list.length) {
      try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)); return; } catch { list.pop(); }
    }
    try { localStorage.removeItem(RECENT_KEY); } catch { /* storage blocked */ }
  }
  function saveRecent(toolId, input, data, engine) {
    if (!data) return;
    const { balance: _ignored, ...result } = data; // the balance is stale by the next visit
    const entry = { id: Date.now(), tool: toolId, input: input.slice(0, 80000), data: result, engine, at: Date.now() };
    writeRecent([entry, ...readRecent()].slice(0, RECENT_MAX));
    renderRecent();
  }
  // One short fact about the result, shown next to the tool name.
  function recentFact(r) {
    const d = r.data || {};
    if (r.tool === "detect" && d.report && typeof d.report.fraction_ai === "number") return `${Math.round(d.report.fraction_ai * 100)}% AI`;
    if (r.tool === "evaluate" && d.metrics && d.metrics.cefr) return `CEFR ${d.metrics.cefr}`;
    return "";
  }
  function ago(ms) {
    const s = Math.max(0, (Date.now() - ms) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)}m ago`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
    if (s < 86400 * 7) return `${Math.floor(s / 86400)}d ago`;
    return new Date(ms).toLocaleDateString([], { month: "short", day: "numeric" });
  }
  function renderRecent() {
    const list = readRecent();
    const ul = $("recent-list");
    ul.replaceChildren();
    $("recent-empty").hidden = list.length > 0;
    $("recent-clear").hidden = list.length === 0;
    for (const r of list) {
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.type = "button";
      b.className = `qd-recent-item tool-${r.tool}`;
      const icon = document.createElement("span");
      icon.className = "qd-recent-icon";
      icon.setAttribute("aria-hidden", "true");
      const title = document.createElement("span");
      title.className = "qd-recent-title";
      // User text goes in as textContent only, never as HTML.
      const words = r.input.trim().split(/\s+/);
      title.textContent = words.slice(0, 8).join(" ") + (words.length > 8 ? "…" : "");
      const meta = document.createElement("span");
      meta.className = "qd-recent-meta";
      const fact = recentFact(r);
      meta.textContent = `${RECENT_LABEL[r.tool]}${fact ? ` · ${fact}` : ""} · ${wordsOf(r.input).toLocaleString()} words`;
      const when = document.createElement("time");
      when.className = "qd-recent-when";
      when.dateTime = new Date(r.at).toISOString();
      when.textContent = ago(r.at);
      b.append(icon, title, meta, when);
      b.addEventListener("click", () => openRecent(r));
      li.append(b);
      ul.append(li);
    }
  }
  function openRecent(r) {
    if (busy) return;
    select(r.tool);
    text.value = r.input;
    paint();
    if (r.tool === "human") showHuman(r.data);
    else if (r.tool === "detect") showDetect(r.data);
    else showEvaluate(r.data, r.engine || "");
    $("q-out").hidden = false;
    $("quick").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  $("recent-clear").addEventListener("click", () => {
    try { localStorage.removeItem(RECENT_KEY); } catch { /* storage blocked */ }
    renderRecent();
  });

  // ---- run ----
  $("q-run").addEventListener("click", async () => {
    if (busy) return;
    const input = text.value;
    if (!wordsOf(input)) return;
    const run = $("q-run");
    busy = true;
    run.disabled = true;
    run.textContent = "Working…";
    text.readOnly = true;
    clearOutput();
    showMessage(tool === "detect" ? "Checking your text…" : tool === "evaluate" ? "Evaluating your text…" : "Rewriting your text…", false, true);
    try {
      lastEngine = "";
      if (tool === "human") {
        const data = await postJSON("/api/humanize", { text: input, intensity: checked("human-level").value });
        setBalance(data.balance);
        showHuman(data);
        lastData = data;
      } else if (tool === "detect") {
        const data = await postJSON("/api/detect", { text: input, detector: checked("detector").value });
        setBalance(data.balance);
        showDetect(data);
        lastData = data;
      } else {
        const engine = checked("engine");
        // No draftId: the server evaluates and charges, and stores nothing.
        const data = await postJSON("/api/evaluate", { text: input, doctor: engine.value });
        setBalance(data.balance);
        lastEngine = engine.closest("label").querySelector("strong").textContent;
        showEvaluate(data, lastEngine);
        lastData = data;
      }
      $("q-out").hidden = false;
      showMessage("");
      saveRecent(tool, input, lastData, lastEngine);
      // On a phone the result lands below the fold, so bring it into view.
      if (window.matchMedia("(max-width: 640px)").matches) $("q-out").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      showMessage(e.message, true);
      refreshCredits(); // a failed run is refunded by the server
    } finally {
      busy = false;
      text.readOnly = false;
      paint();
    }
  });

  // ---- session, payment history, account menu ----
  fetch("/api/session")
    .then((r) => r.json())
    .then((s) => {
      if (!s.signedIn) return;
      $("user-email").textContent = s.email || "";
      const initial = (s.email || "").charAt(0).toUpperCase();
      if (initial) $("avatar-initial").textContent = initial;
      if (s.adminUrl) $("admin-link").href = s.adminUrl; // only admins are told the address
      $("admin-link").hidden = !s.adminUrl; // display only; the server checks admin on the page itself
    })
    .catch(() => {});

  const historyDialog = $("history-dialog");
  async function openHistory() {
    const status = $("history-status");
    const table = $("history-table");
    const rows = $("history-rows");
    rows.replaceChildren();
    table.hidden = true;
    status.textContent = "Loading…";
    historyDialog.showModal();
    try {
      const { items } = await api("/api/credits/history");
      if (!items.length) { status.textContent = "No purchases yet. Credits you buy will show up here."; return; }
      for (const item of items) {
        const tr = document.createElement("tr");
        const cells = [
          item.date ? new Date(item.date).toLocaleDateString([], { dateStyle: "medium" }) : "-",
          typeof item.amountCents === "number" ? `$${(item.amountCents / 100).toFixed(2)}` : "-",
          typeof item.credits === "number" ? item.credits.toLocaleString() : "-",
        ];
        for (const cell of cells) {
          const td = document.createElement("td");
          td.textContent = cell;
          tr.append(td);
        }
        rows.append(tr);
      }
      status.textContent = `${items.length} purchase${items.length === 1 ? "" : "s"}`;
      table.hidden = false;
    } catch (e) {
      status.textContent = e.message;
    }
  }
  $("history-close").addEventListener("click", () => historyDialog.close());
  $("credit-history").addEventListener("click", () => { creditDialog.close(); openHistory(); });

  const accountBtn = $("account-btn");
  const accountMenu = $("account-menu");
  const setAccountMenu = (open) => {
    accountMenu.hidden = !open;
    accountBtn.setAttribute("aria-expanded", String(open));
  };
  accountBtn.addEventListener("click", (e) => { e.stopPropagation(); setAccountMenu(accountMenu.hidden); });
  $("history-btn").addEventListener("click", () => { setAccountMenu(false); openHistory(); });
  document.addEventListener("click", (e) => { if (!accountMenu.hidden && !accountMenu.contains(e.target)) setAccountMenu(false); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !accountMenu.hidden) { setAccountMenu(false); accountBtn.focus(); } });

  // ---- start ----
  // Text typed into the home page's try box (kept by home.js across sign-in): open the AI Traits
  // Remover with it. Read once; nothing runs (or is charged) until the user presses the button.
  let pending = null;
  try {
    pending = sessionStorage.getItem("ed-try-text");
    sessionStorage.removeItem("ed-try-text");
  } catch { /* storage blocked: the box just starts empty */ }
  if (pending) text.value = pending;
  select(pending ? "human" : location.hash.slice(1));
  renderRecent();
  refreshCredits();
  handleCheckoutReturn();
  setInterval(() => { if (!document.hidden) refreshCredits(); }, 30000);
})();
