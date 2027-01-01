// Draft Studio (workspace.html): drafts, live draft characteristics, tools with a credit estimate.
// Design preview: drafts and revisions are stored on the server (SQL). The tools apply a small demo change in the browser.
(() => {
  const $ = (id) => document.getElementById(id);
  const FOLDS = "essaydoctor.studio.folds.v1";
  const MAX_REVISIONS = 10;   // per draft, kept on the server too; the oldest are dropped

  // ---- foldable panels (state remembered in this browser) -------------------------------------
  const folds = (() => { try { return JSON.parse(localStorage.getItem(FOLDS)) || {}; } catch { return {}; } })();
  for (const panel of document.querySelectorAll(".panel.foldable")) {
    const key = panel.dataset.fold;
    const btn = panel.querySelector(".fold-btn");
    if (!(key in folds) && btn.dataset.foldDefault === "folded") folds[key] = true; // e.g. the doctor panel
    const name = btn.getAttribute("aria-label").replace(/^Fold /, "");
    const paint = () => {
      const folded = Boolean(folds[key]);
      panel.classList.toggle("folded", folded);
      btn.setAttribute("aria-expanded", String(!folded));
      btn.setAttribute("aria-label", `${folded ? "Unfold" : "Fold"} ${name}`);
      btn.title = folded ? "Unfold" : "Fold";
    };
    btn.addEventListener("click", () => {
      folds[key] = !folds[key];
      localStorage.setItem(FOLDS, JSON.stringify(folds));
      paint();
    });
    paint();
  }

  // ---- placeholder pricing (credits; 1 credit = 1 cent) ---------------------------------------
  const RATES = {
    style: 20,                                          // per 1,000 words
    describe: { short: 3, medium: 6, long: 10 },        // flat, per description
  };
  const perThousand = (words, rate) => (words > 0 ? Math.max(1, Math.ceil((words * rate) / 1000)) : 0);
  // Human Voice Tool: 10 credits for every 500 words or part of 500 (1-500 = 10, 501-1000 = 20, 1001-1500 = 30).
  // The same price for Light, Standard and Intensive.
  const humanCost = (words) => (words > 0 ? Math.ceil(words / 500) * 10 : 0);
  // AI Detector Report: 25 credits per 500 words or part of 500, at most 10,000 words (matches app/detector.py).
  const detectCost = (words) => (words > 0 ? Math.ceil(words / 500) * 25 : 0);
  const DETECT_MAX_WORDS = 10000;
  const DETECTOR_NAMES = { pangram: "Pangram", gptzero: "GPTZero" };

  // ---- text statistics ---------------------------------------------------------------------
  // The most common English words; anything else (4+ letters) counts as a rarer word.
  const COMMON = new Set(("the of and to a in is it you that he was for on are with as i his they be at one have this " +
    "from or had by not word but what some we can out other were all there when up use your how said an each she " +
    "which do their time if will way about many then them write would like so these her long make thing see him two " +
    "has look more day could go come did number sound no most people my over know water than call first who may down " +
    "side been now find any new work part take get place made live where after back little only round man year came " +
    "show every good me give our under name very through just form sentence great think say help low line differ turn " +
    "cause much mean before move right boy old too same tell does set three want air well also play small end put home " +
    "read hand port large spell add even land here must big high such follow act why ask men change went light kind off " +
    "need house picture try us again animal point mother world near build self earth father head stand own page should " +
    "country found answer school grow study still learn plant cover food sun four between state keep eye never last let " +
    "thought city tree cross farm hard start might story saw far sea draw left late run don't while press close night " +
    "real life few north open seem together next white children begin got walk example ease paper group always music " +
    "those both mark often letter until mile river car feet care second book carry took science eat room friend began " +
    "idea fish mountain stop once base hear horse cut sure watch color face wood main enough plain girl usual young ready " +
    "above ever red list though feel talk bird soon body dog family direct pose leave song measure door product black " +
    "short numeral class wind question happen complete ship area half rock order fire south problem piece told knew pass " +
    "since top whole king space heard best hour better true during hundred five remember step early hold west ground " +
    "interest reach fast verb sing listen six table travel less morning ten simple several vowel toward war lay against " +
    "pattern slow center love person money serve appear road map rain rule govern pull cold notice voice unit power town " +
    "fine certain fly fall lead cry dark machine note wait plan figure star box noun field rest correct able pound done " +
    "beauty drive stood contain front teach week final gave green quick develop ocean warm free minute strong special " +
    "mind behind clear tail produce fact street inch multiply nothing course stay wheel full force blue object decide " +
    "surface deep moon island foot system busy test record boat common gold possible plane stead dry wonder laugh " +
    "thousand ago ran check game shape equate miss brought heat snow tire bring yes distant fill east paint language " +
    "among because into its said very really feel felt every something nothing anything everything around another " +
    "being going maybe there's i'm it's that's didn't can't won't wasn't")
    .split(/\s+/));
  const ARGUE = /\b(however|therefore|moreover|furthermore|evidence|argue|in conclusion|thus|consequently|whereas)\b/gi;
  const SUBORD = /\b(because|although|though|which|while|whereas|unless|since|whose|whom|if|when|after|before)\b/gi;
  const POSITIVE = /\b(love|happy|joy|hope|warm|bright|grateful|proud|smile|laugh|beautiful|calm|kind)\w*/gi;
  const NEGATIVE = /\b(sad|fear|afraid|angry|lost|pain|hurt|dark|alone|cry|tears|worry|anxious|grief)\w*/gi;
  const REFLECT = /\b(remember|realiz|wonder|learn|understand|think|thought|felt|reflect)\w*/gi;

  const wordsOf = (t) => (t.match(/[A-Za-z][A-Za-z'’-]*/g) || []).map((w) => w.toLowerCase().replace(/’/g, "'"));
  const sentencesOf = (t) => t.replace(/\s+/g, " ").split(/(?<=[.!?])\s+(?=["“A-Z0-9])/).map((s) => s.trim()).filter((s) => wordsOf(s).length);
  const syllables = (w) => {
    const m = w.replace(/'s$|e$/, "").match(/[aeiouy]+/g);
    return Math.max(1, m ? m.length : 1);
  };
  const count = (t, re) => (t.match(re) || []).length;

  function analyze(text) {
    const words = wordsOf(text);
    const n = words.length;
    const sentences = sentencesOf(text);
    const s = Math.max(1, sentences.length);
    const lens = sentences.map((x) => wordsOf(x).length);
    const mean = n / s;
    const sd = lens.length > 1 ? Math.sqrt(lens.reduce((a, l) => a + (l - mean) ** 2, 0) / lens.length) : 0;
    const unique = new Set(words).size;
    const rare = words.filter((w) => w.length >= 4 && !COMMON.has(w)).length;
    const syl = words.reduce((a, w) => a + syllables(w), 0);
    const clauses = (count(text, /,/g) + count(text, SUBORD)) / s + 1;
    const flesch = n ? 206.835 - 1.015 * mean - 84.6 * (syl / n) : 0;

    const firstPerson = count(text, /\b(i|me|my|we|our)\b/gi) / Math.max(1, n);
    const dialogue = count(text, /["“][^"”]{2,}["”]/g);
    const argue = count(text, ARGUE);
    let genre = "Expository essay";
    if (dialogue >= 2) genre = "Fiction / narrative";
    else if (argue >= 3 && firstPerson < 0.03) genre = "Argumentative essay";
    else if (firstPerson >= 0.03) genre = "Personal narrative";

    const contractions = count(text, /\b\w+'(t|s|re|ve|ll|d|m)\b/gi) + count(text, /\b\w+’(t|s|re|ve|ll|d|m)\b/gi);
    const formal = contractions / Math.max(1, n) < 0.01 && mean > 17 ? "Formal" : contractions / Math.max(1, n) > 0.03 ? "Conversational" : "Neutral";
    const pos = count(text, POSITIVE), neg = count(text, NEGATIVE), refl = count(text, REFLECT);
    const mood = refl >= 2 && refl >= Math.max(pos, neg) ? "reflective" : pos > neg + 1 ? "warm" : neg > pos + 1 ? "somber" : "even";

    return {
      words: n, sentences: sentences.length, genre, tone: `${formal} · ${mood}`,
      unique: n ? unique / n : 0, rare: n ? rare / n : 0,
      avgLen: n ? mean : 0, variation: mean ? sd / mean : 0, clauses: n ? clauses : 0,
      readability: Math.max(0, Math.min(100, flesch)),
    };
  }

  // ---- traits panel --------------------------------------------------------------------------
  const pct = (x) => `${(x * 100).toFixed(1)}%`;
  const level = (x, lo, hi, names) => (x < lo ? names[0] : x > hi ? names[2] : names[1]);
  // Click a CEFR level in the characteristics to see what it means; the draft's level is highlighted.
  const cefrDialog = $("cefr-dialog");
  function openCefr(level) {
    for (const li of document.querySelectorAll("#cefr-list li")) li.classList.toggle("current", li.dataset.level === level);
    $("cefr-dialog-title").textContent = `CEFR level ${level}`;
    cefrDialog.showModal();
  }
  $("cefr-dialog-close").addEventListener("click", () => cefrDialog.close());

  const TRAITS = [
    { key: "genre", label: "Genre", wide: true, fmt: (m) => m.genre },
    { key: "tone", label: "Tone", wide: true, fmt: (m) => m.tone },
    { key: "unique", label: "Unique word rate", fmt: (m) => pct(m.unique), bar: (m) => m.unique,
      sub: (m) => level(m.unique, 0.4, 0.6, ["repetitive", "typical", "varied"]), better: 1 },
    { key: "rare", label: "Rare word rate", fmt: (m) => pct(m.rare), bar: (m) => m.rare * 2.5,
      sub: (m) => level(m.rare, 0.12, 0.28, ["plain", "balanced", "dense"]), better: 0 },
    { key: "clauses", label: "Sentence complexity", fmt: (m) => `${m.clauses.toFixed(1)} clauses`, bar: (m) => (m.clauses - 1) / 3,
      sub: (m) => level(m.clauses, 1.8, 2.8, ["simple", "moderate", "complex"]), better: 0 },
    { key: "variation", label: "Sentence variation", fmt: (m) => pct(m.variation), bar: (m) => m.variation / 0.8,
      sub: (m) => level(m.variation, 0.3, 0.55, ["uniform (AI-like)", "some", "high (human-like)"]), better: 1 },
    // Computed in the browser, so it shows as soon as there is text.
    // From the evaluation model, on the CEFR scale for English ability.
    // Craft scores from the model, 1 to 5. Drafts evaluated before these existed show "-".
    ...[["descriptive", "Descriptive language"], ["mechanics", "Mechanics"], ["voice", "Voice"],
        ["coherence", "Coherence"], ["originality", "Originality"]].map(([key, label]) => ({
      key, label,
      fmt: (m) => (typeof m[key] === "number" ? `${Math.round(m[key])} / 5` : "-"),
      bar: (m) => (typeof m[key] === "number" ? m[key] / 5 : 0),
      sub: (m) => (typeof m[key] === "number" ? level(m[key], 2.5, 3.5, ["weak", "fair", "strong"]) : ""),
      better: 1,
    })),
    { key: "cefr", label: "CEFR level", fmt: (m) => m.cefr || "-" },
  ];

  let previous = null; // metrics before the last applied change, for the arrows

  // The characteristics are the last evaluation of this draft (from the Foundry model). Typing does not change them.
  function paintTraits() {
    const scoped = scope === "selection" && hasSelection();
    const text = scoped ? selectedText() : editor.value;
    const local = analyze(text); // word and sentence counts only
    const ev = active()?.evaluation || null;
    const ready = Boolean(ev) && local.words > 0;
    const m = ready ? { ...local, ...ev } : local;
    $("traits-scope").textContent = `${local.words.toLocaleString()} words`;
    const box = $("traits");
    box.replaceChildren();
    for (const t of TRAITS) {
      const wrap = document.createElement("div");
      wrap.className = `trait${t.wide ? " wide" : ""}`;
      const dt = document.createElement("dt");
      dt.textContent = t.label;
      const dd = document.createElement("dd");
      let value = document.createElement("span");
      const shown = t.local ? local.words > 0 : ready;
      // Values with an explanation open a dialog when clicked.
      const detail = (text, onClick) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "detail-value";
        b.textContent = text;
        b.setAttribute("aria-haspopup", "dialog");
        b.addEventListener("click", onClick);
        return b;
      };
      if (t.key === "cefr" && shown && m.cefr) {
        value = detail(m.cefr, () => openCefr(m.cefr));
      } else {
        value.textContent = shown ? t.fmt(m) : "-";
      }
      dd.append(value);
      if (shown && previous && !scoped && typeof m[t.key] === "number" && previous[t.key] !== m[t.key]) {
        const diff = m[t.key] - previous[t.key];
        if (Math.abs(diff) > 1e-6) {
          const chip = document.createElement("span");
          const good = t.better === undefined ? diff > 0 : (diff > 0) === Boolean(t.better);
          chip.className = `delta ${good ? "up" : "down"}`;
          chip.textContent = `${diff > 0 ? "▲" : "▼"} ${["unique", "rare", "variation"].includes(t.key) ? pct(Math.abs(diff)) : Math.abs(diff).toFixed(1)}`;
          dd.append(chip);
        }
      }
      if (shown && t.sub) {
        const sub = document.createElement("span");
        sub.className = "sub";
        sub.textContent = t.sub(m);
        dd.append(sub);
      }
      wrap.append(dt, dd);
      if (t.bar && shown) {
        const bar = document.createElement("div");
        bar.className = "bar";
        const fill = document.createElement("i");
        fill.style.width = `${Math.round(Math.max(0, Math.min(1, t.bar(m))) * 100)}%`;
        bar.append(fill);
        wrap.append(bar);
      }
      box.append(wrap);
    }
  }

  // ---- drafts (server: Azure SQL, dbo.Drafts and dbo.DraftRevisions) --------------------------
  let drafts = [];      // filled from the server by loadDrafts(), called at the end of this script
  let current = null;   // id of the draft shown in the editor
  const active = () => drafts.find((d) => d.id === current);
  const ago = (t) => {
    const s = Math.round((Date.now() - t) / 1000);
    return s < 60 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : new Date(t).toLocaleDateString();
  };

  // With no draft open, the editor is disabled and says how to start one.
  function paintNoDraft() {
    const none = !active();
    editor.disabled = none;
    title.disabled = none;
      $("draft-evaluate").disabled = none;
    editor.placeholder = none ? "No draft open. Click + New to start one." : "Paste or write your draft here…";
    title.placeholder = none ? "" : "Untitled draft";
  }

  function paintDrafts() {
    paintNoDraft();
    const q = $("draft-search").value.trim().toLowerCase();
    const list = $("draft-list");
    list.replaceChildren();
    for (const d of [...drafts].sort((a, b) => b.updated - a.updated)) {
      if (q && !(d.title || "").toLowerCase().includes(q)) continue;
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.type = "button";
      b.className = "draft-item";
      b.setAttribute("aria-current", String(d.id === current));
      const t = document.createElement("strong");
      t.textContent = d.title || "Untitled draft";
      const meta = document.createElement("span");
      meta.textContent = `${wordsOf(d.text).length.toLocaleString()} words · ${ago(d.updated)}`;
      b.append(t, meta);
      b.addEventListener("click", () => openDraft(d.id));
      const del = document.createElement("button");
      del.type = "button";
      del.className = "draft-del";
      del.textContent = "×";
      del.title = "Delete draft";
      del.setAttribute("aria-label", `Delete draft "${d.title || "Untitled draft"}"`);
      del.addEventListener("click", () => askDeleteDraft(d));
      li.className = "draft-row";
      li.append(b, del);
      list.append(li);
    }
  }

  const editor = $("editor");
  const title = $("draft-title");

  // ---- revisions: each draft keeps up to MAX_REVISIONS snapshots, newest last ----------------------
  // A revision is made only by Save or by an action that changes the text (tool, undo). Restore only loads text.
  // Each of those also saves the draft to the server right away (see commit()).
  const REV_PAGE = 5;   // revisions shown at first, and added per "Load more"
  let revLimit = REV_PAGE;
  const revisionsOf = (d) => (d.revisions ||= []);

  /** Snapshot the draft's text, unless it's the same as the newest snapshot. */
  function addRevision(label, text = editor.value, force = false) {
    const d = active();
    if (!d) return false; // no draft open
    const revs = revisionsOf(d);
    // `force` (AI checks) records the revision even when the text matches the newest one, so the check is listed.
    if (!force && revs.length && revs[revs.length - 1].text === text) return false;
    revs.push({ at: Date.now(), label, text, words: wordsOf(text).length });
    if (revs.length > MAX_REVISIONS) revs.splice(0, revs.length - MAX_REVISIONS);
    setDirty();
    paintRevisions();
    return true;
  }

  /** Record a revision of the current text and save the draft and the revision to the server. */
  function commit(label) {
    if (editor.value.trim()) addRevision(label);
    return markSaved();
  }

  // "Save as revision", or a gray "Saved ✓" when the editor already matches the latest revision and the
  // draft is on the server.
  function paintSave() {
    const btn = $("draft-save");
    if (btn.querySelector(".btn-spinner")) return; // saving now
    const d = active();
    const revs = d ? revisionsOf(d) : [];
    const stored = Boolean(d) && JSON.stringify([d.title, d.text]) === d.savedKey && revs.every((r) => r.id);
    const saved = stored && revs.length > 0 && revs[revs.length - 1].text === editor.value;
    const nothing = !d || (stored && !editor.value.trim());
    btn.textContent = saved ? "Saved ✓" : "Save as revision";
    btn.disabled = saved || nothing;
    btn.classList.toggle("is-saved", btn.disabled);
  }

  // Icon buttons: the name shows on hover and is read out by screen readers.
  function setIcon(button, icon, label) {
    const paths = {
      view: "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7Z M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6Z",
      restore: "M4 10h10a5 5 0 0 1 0 10H9 M8 6l-4 4 4 4",
      delete: "M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13 M10 11v5 M14 11v5",
    };
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", paths[icon]);
    svg.append(path);
    button.append(svg);
    button.classList.add("icon");
    button.title = label;
    button.setAttribute("aria-label", label);
  }

  function paintRevisions() {
    paintSave();
    const d = active();
    const revs = d ? revisionsOf(d) : [];
    $("rev-count").textContent = `${revs.length}/${MAX_REVISIONS}`;
    const list = $("rev-list");
    list.replaceChildren();
    if (!revs.length) {
      const li = document.createElement("li");
      li.className = "hint";
      li.textContent = "No revisions yet. Changes will appear here.";
      list.append(li);
      $("rev-more").hidden = true;
      return;
    }
    const newestFirst = revs.map((_, i) => i).reverse();
    newestFirst.slice(0, revLimit).forEach((i) => {
      const r = revs[i];
      const isCurrent = r.text === editor.value;
      const li = document.createElement("li");
      li.className = `rev${isCurrent ? " current" : ""}`;
      const top = document.createElement("div");
      top.className = "rev-top";
      const name = document.createElement("strong");
      name.textContent = r.label;
      const when = document.createElement("span");
      when.className = "rev-meta";
      when.textContent = ago(r.at);
      when.title = new Date(r.at).toLocaleString();
      top.append(name);
      const meta = document.createElement("div");
      meta.className = "rev-meta";
      const prev = i > 0 ? revs[i - 1].words : null;
      const diff = prev === null ? "" : ` (${r.words - prev >= 0 ? "+" : ""}${r.words - prev})`;
      // The shading already marks the revision that matches the current text.
      meta.append(`${r.words.toLocaleString()} words${diff} · `, when);
      const actions = document.createElement("div");
      actions.className = "rev-actions";
      const view = document.createElement("button");
      view.type = "button";
      view.className = "button secondary small";
      setIcon(view, "view", "View this revision");
      view.addEventListener("click", () => viewRevision(r));
      const restore = document.createElement("button");
      restore.type = "button";
      restore.className = "button secondary small";
      setIcon(restore, "restore", "Restore into the editor");
      restore.disabled = isCurrent;
      restore.addEventListener("click", () => restoreRevision(r));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "button secondary small";
      setIcon(remove, "delete", "Delete this revision");
      remove.addEventListener("click", () => askDeleteRevision(r));
      actions.append(view, restore, remove);
      li.append(top, meta, actions);
      list.append(li);
    });
    const more = $("rev-more");
    more.hidden = newestFirst.length <= revLimit;
    more.textContent = `Load more (${Math.max(0, newestFirst.length - revLimit)} older)`;
    more.onclick = () => { revLimit += REV_PAGE; paintRevisions(); };
  }

  // Delete one revision, after confirmation. The draft text in the editor is not changed.
  const revDeleteDialog = $("rev-delete-dialog");
  let revToDelete = null;
  function askDeleteRevision(r) {
    revToDelete = r;
    $("rev-delete-text").textContent = `"${r.label}" (${new Date(r.at).toLocaleString()}) will be removed. This cannot be undone.`;
    revDeleteDialog.showModal();
  }
  for (const id of ["rev-delete-close", "rev-delete-cancel"]) $(id).addEventListener("click", () => revDeleteDialog.close());
  $("rev-delete-confirm").addEventListener("click", async () => {
    const d = active();
    const r = revToDelete;
    if (!d || !r) return;
    const btn = $("rev-delete-confirm");
    btn.disabled = true;
    setBusy(btn, true);
    try {
      if (r.id) { // stored on the server; unsaved revisions only live in the page
        const res = await fetch(`/api/drafts/${d.id}/revisions/${r.id}`, { method: "DELETE", credentials: "same-origin" });
        if (res.status === 401) { location.href = "/login?next=/workspace.html"; return; }
        if (!res.ok) throw new Error("Could not delete the revision. Please try again.");
      }
      d.revisions = revisionsOf(d).filter((x) => x !== r);
      revDeleteDialog.close();
      paintRevisions();
      toast("Revision deleted.");
    } catch (e) {
      toast(e.message);
    } finally {
      setBusy(btn, false);
      btn.disabled = false;
      revToDelete = null;
    }
  });

  const policyDialog = $("rev-policy-dialog");
  $("rev-info").addEventListener("click", () => policyDialog.showModal());
  $("rev-policy-close").addEventListener("click", () => policyDialog.close());

  const revDialog = $("rev-dialog");
  let viewing = null;
  function viewRevision(r) {
    viewing = r;
    $("rev-dialog-title").textContent = r.label;
    $("rev-dialog-meta").textContent = `${new Date(r.at).toLocaleString()} · ${r.words.toLocaleString()} words`;
    $("rev-dialog-text").value = r.text;
    $("rev-dialog-restore").disabled = r.text === editor.value;
    revDialog.showModal();
  }
  for (const id of ["rev-dialog-close", "rev-dialog-cancel"]) $(id).addEventListener("click", () => revDialog.close());
  $("rev-dialog-restore").addEventListener("click", () => { revDialog.close(); if (viewing) restoreRevision(viewing); });

  function restoreRevision(r) {
    editor.value = r.text;
    previous = null;
    lastChange = null;
    $("last-change").hidden = true;
    markDirty(); // the editor now differs from the saved draft; Save makes it a revision
    refresh();
    paintRevisions();
    toast("Revision loaded into the editor. Click “Save as revision” to keep it.");
  }

  function openDraft(id) {
    current = id;
    revLimit = REV_PAGE;
    const d = active();
    title.value = d.title;
    editor.value = d.text;
    previous = null;
    lastChange = null;
    $("last-change").hidden = true;
    setScope("all");
    refresh();
    paintDrafts();
    paintRevisions();
  }

  // Drafts deleted in this session; the server removes them when the user clicks Save.
  const pendingDeletes = [];
  // The save status is worked out from the data each time, not from a flag: a draft is unsaved only if its
  // title or text differs from what the server last stored, or it has revisions the server doesn't have yet.
  // Typing a change and then undoing it by hand shows "Saved" again.
  function hasUnsaved() {
    return pendingDeletes.length > 0 || drafts.some((d) =>
      JSON.stringify([d.title, d.text]) !== d.savedKey || (d.revisions || []).some((r) => !r.id));
  }
  function setDirty() {
    // The Save button already shows that there's something to save, so nothing is written for that.
    if (!saving) $("save-state").textContent = hasUnsaved() ? "" : "Saved";
    paintSave();
  }
  let saving = false;
  let saveAgain = false; // a commit arrived while a save was running; save once more when it ends
  /** Send changed drafts (text, title, new revisions) and deleted drafts to the server. Returns true if all saved. */
  async function markSaved() {
    if (saving) { saveAgain = true; return false; }
    saving = true;
    $("save-state").textContent = "Saving…";
    try {
      for (const id of [...pendingDeletes]) {
        const res = await fetch(`/api/drafts/${id}`, { method: "DELETE", credentials: "same-origin" });
        if (!res.ok) throw new Error("Could not delete a draft. Try Save again.");
        pendingDeletes.splice(pendingDeletes.indexOf(id), 1);
      }
      for (const d of drafts) {
        const text = d.text;
        const key = JSON.stringify([d.title, text]);
        const unsaved = (d.revisions || []).filter((r) => !r.id);
        if (key === d.savedKey && !unsaved.length) continue;
        const body = {
          title: d.title, text, updated: d.updated,
          revisions: unsaved.map(({ label, text: t, words, at }) => ({ label, text: t, words, at })),
        };
        const res = await fetch(`/api/drafts/${d.id}`, {
          method: "PUT", credentials: "same-origin",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || "Could not save. Your changes are still here.");
        // The server's copy (stored ids, newest 10). Revisions made while this save was running stay unsaved.
        const madeDuringSave = (d.revisions || []).filter((r) => !r.id && !unsaved.includes(r));
        d.savedKey = key;
        d.onServer = true;
        d.revisions = [...data.revisions, ...madeDuringSave];
        if (d.id === current) paintRevisions();
      }
      saving = false;
      setDirty(); // "Saved", unless something changed while the save was running
      paintDrafts();
      return true;
    } catch (e) {
      $("save-state").textContent = "Not saved";
      toast(e.message);
      return false;
    } finally {
      saving = false;
      if (saveAgain) { saveAgain = false; markSaved(); }
    }
  }
  function markDirty() {
    const d = active();
    if (!d) return;
    d.title = title.value;
    d.text = editor.value;
    d.updated = Date.now();
    setDirty();
  }
  $("draft-save").addEventListener("click", async () => {
    const btn = $("draft-save");
    // Save what is on screen now: take the title and text from the fields, and always send them.
    markDirty();
    const d = active();
    if (d) d.savedKey = undefined;
    btn.disabled = true;
    setBusy(btn, true);
    try {
      if (await commit("Saved by you")) toast("Draft saved.");
    } finally {
      setBusy(btn, false);
      paintSave();
    }
  });

  // Evaluate is separate from Save. The user picks who evaluates; the server runs that doctor's model and
  // charges the price. The draft is not saved by Evaluate.
  // Price: per started 1,000 words, × the engine's rate (Basic 0, Alternative 0.5, Advanced 1, Premium 2),
  // rounded up, at least 1 for a paid doctor. The server charges the same amount.
  function evalCost(multiplier) {
    if (multiplier === 0) return 0;
    const thousands = Math.ceil(wordsOf(editor.value).length / 1000);
    return Math.max(1, Math.ceil(thousands * multiplier));
  }
  const creditsText = (c) => (c === 0 ? "Free" : `${c} credit${c === 1 ? "" : "s"}`);
  function paintEvalCost() {
    const d = active();
    if (!d) { $("traits-evaluated").textContent = ""; return; }
    const when = d.evaluation ? `Last Evaluated at: ${hhmm(d.evaluatedAtMs)}` : "Not evaluated yet";
    const stale = d.evaluation && d.evaluatedText !== editor.value ? " · text changed since" : "";
    $("traits-evaluated").textContent = `${when}${stale}`; // the price is its own blue line under this
  }
  // A spinner inside a button while it works. The caller sets the label and the disabled state.
  function setBusy(btn, on) {
    btn.querySelector(".btn-spinner")?.remove();
    if (on) {
      const spinner = document.createElement("span");
      spinner.className = "btn-spinner";
      spinner.setAttribute("aria-hidden", "true");
      btn.prepend(spinner);
    }
  }
  // Visible progress while the model runs: spinner on the status line, pulsing values, sweeping bars.
  function setEvaluating(on) {
    $("traits-evaluated").classList.toggle("evaluating", on);
    $("traits-body").classList.toggle("evaluating", on);
  }
  // Evaluate opens the "Who should evaluate your draft?" pop-up; its Evaluate button runs runEvaluate().
  $("draft-evaluate").addEventListener("click", () => {
    const d = active();
    if (!d) return;
    if (!d.onServer) { toast("Save this draft once, then evaluate it."); return; }
    openEvaluatePicker();
  });
  async function runEvaluate(doctorId) {
    const d = active();
    if (!d) return;
    const btn = $("draft-evaluate");
    const text = editor.value;
    btn.disabled = true;
    btn.textContent = "Evaluating…";
    setBusy(btn, true);
    setEvaluating(true);
    $("traits-evaluated").textContent = "Evaluating…";
    try {
      const res = await fetch("/api/evaluate", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ draftId: d.id, text, doctor: doctorId }),
      });
      if (res.status === 401) { location.href = "/login?next=/workspace.html"; return; }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "The evaluation didn't finish. You were not charged.");
      balance = data.balance;
      paintBalance();
      d.evaluation = metricsOf(data.metrics);
      d.evaluatedAtMs = data.evaluatedAt;
      d.evaluatedText = text; // the server has stored it on the draft; Save does not touch it
      paintTraits();
      paintEstimate();
      toast(data.cost ? `Evaluated. ${data.cost} credit${data.cost === 1 ? "" : "s"} used.` : "Evaluated. Free with Basic.");
    } catch (e) {
      toast(e.message);
    } finally {
      setEvaluating(false);
      setBusy(btn, false);
      btn.textContent = "Evaluate";
      btn.disabled = !active();
      paintEvalCost();
    }
  }

  $("draft-new").addEventListener("click", () => {
    const d = { id: crypto.randomUUID(), title: "", text: "", updated: Date.now() };
    drafts.push(d);
    setDirty();
    openDraft(d.id);
    title.focus();
  });

  const deleteDialog = $("delete-dialog");
  let draftToDelete = null;
  function askDeleteDraft(d) {
    draftToDelete = d;
    $("delete-text").textContent = `"${d.title.trim() || "Untitled draft"}" and its ${revisionsOf(d).length} revisions will be removed. This cannot be undone.`;
    deleteDialog.showModal();
  }
  for (const id of ["delete-close", "delete-cancel"]) $(id).addEventListener("click", () => deleteDialog.close());
  // Delete removes the draft and its revisions on the server right away. A draft that was never saved
  // only exists in the page, so it is just dropped.
  $("delete-confirm").addEventListener("click", async () => {
    const d = draftToDelete;
    if (!d || !drafts.includes(d)) return;
    const btn = $("delete-confirm");
    btn.disabled = true;
    setBusy(btn, true);
    try {
      if (d.onServer) {
        const res = await fetch(`/api/drafts/${d.id}`, { method: "DELETE", credentials: "same-origin" });
        if (res.status === 401) { location.href = "/login?next=/workspace.html"; return; }
        if (!res.ok) throw new Error("Could not delete the draft. Please try again.");
      }
      deleteDialog.close();
      const i = drafts.indexOf(d);
      drafts.splice(i, 1);
      draftToDelete = null;
      if (d.id !== current) paintDrafts(); // deleted another draft: the open one stays as it is
      else {
        current = drafts.length ? drafts[Math.min(i, drafts.length - 1)].id : null;
        if (current) openDraft(current);
        else { title.value = ""; editor.value = ""; paintDrafts(); paintRevisions(); refresh(); }
      }
      setDirty();
      toast("Draft deleted.");
    } catch (e) {
      toast(e.message);
    } finally {
      setBusy(btn, false);
      btn.disabled = false;
    }
  });
  $("draft-search").addEventListener("input", paintDrafts);
  title.addEventListener("input", markDirty);
  editor.addEventListener("input", () => {
    previous = null;
    markDirty();
    refresh();
    paintRevisions(); // the "current text" marker moves as soon as you type
  });

  // ---- scope: whole draft or selected text ----------------------------------------------------
  let scope = "all";
  let sel = { start: 0, end: 0 };
  const hasSelection = () => sel.end > sel.start && wordsOf(editor.value.slice(sel.start, sel.end)).length > 0;
  const selectedText = () => editor.value.slice(sel.start, sel.end);

  function setScope(next) {
    scope = next;
    for (const b of document.querySelectorAll(".scope-btn")) b.setAttribute("aria-checked", String(b.dataset.scope === next));
    refresh();
  }
  for (const b of document.querySelectorAll(".scope-btn")) b.addEventListener("click", () => setScope(b.dataset.scope));

  function trackSelection() {
    sel = { start: editor.selectionStart, end: editor.selectionEnd };
    if (hasSelection() && scope === "all") setScope("selection"); else refresh();
  }
  for (const ev of ["select", "keyup", "mouseup"]) editor.addEventListener(ev, trackSelection);

  function paintScope() {
    const selBtn = document.querySelector('.scope-btn[data-scope="selection"]');
    selBtn.disabled = !hasSelection();
    if (!hasSelection() && scope === "selection") scope = "all";
    for (const b of document.querySelectorAll(".scope-btn")) b.setAttribute("aria-checked", String(b.dataset.scope === scope));
    const info = $("scope-info");
    if (hasSelection()) {
      const t = selectedText().trim().replace(/\s+/g, " ");
      const snip = t.length > 60 ? `${t.slice(0, 28)}…${t.slice(-28)}` : t;
      info.textContent = `${wordsOf(t).length} words selected: “${snip}”`;
    } else {
      info.textContent = "Select text in the draft to work on just that part.";
    }
    $("editor-count").textContent = `${wordsOf(editor.value).length.toLocaleString()} words`;
  }

  // ---- tools and the credit estimate ------------------------------------------------------------
  // The dropdown picks the tool; its settings pane below switches to match.
  const toolSelect = $("tool-select");
  let tool = toolSelect.value;
  function showTool(repaint = true) {
    tool = toolSelect.value;
    for (const pane of document.querySelectorAll(".tool-pane")) pane.hidden = pane.dataset.tool !== tool;
    $("review").textContent = reviewLabel();
    if (repaint) refresh();
  }
  // The AI Detector Report's button names the selected detector, e.g. "Connect Pangram".
  const detectorName = () => DETECTOR_NAMES[(document.querySelector('input[name="detector"]:checked') || {}).value] || "detector";
  const reviewLabel = () => (tool === "detect" ? `Connect ${detectorName()}` : "Review & apply");
  toolSelect.addEventListener("change", () => showTool());
  showTool(false); // the first refresh happens when the draft opens, below
  // Back/forward and reloads can restore the dropdown without a change event; match the pane to it.
  window.addEventListener("pageshow", () => { if (toolSelect.value !== tool) showTool(); });
  for (const el of document.querySelectorAll("#p-human input, #p-detect input, #p-style select, #p-describe select, #p-describe input")) {
    el.addEventListener("input", paintEstimate);
    el.addEventListener("change", paintEstimate);
  }

  let balance = null;
  fetch("/api/credits", { credentials: "same-origin" })
    .then((r) => {
      if (r.status === 401) { location.href = "/login?next=/workspace.html"; return null; }
      return r.ok ? r.json() : null;
    })
    .then((d) => { balance = d && typeof d.balance === "number" ? d.balance : null; paintBalance(); paintEstimate(); })
    .catch(() => paintBalance());
  function paintBalance() { $("balance").textContent = balance === null ? "—" : balance.toLocaleString(); }

  // ---- Buy credits: the same Stripe checkout as the tools page ---------------------------------
  const creditDialog = $("credit-dialog");
  const creditMsg = (text, error = false) => {
    const box = $("credit-msg");
    box.textContent = text;
    box.classList.toggle("error", error);
    box.hidden = !text;
  };
  $("buy-credits").addEventListener("click", () => { creditMsg(""); creditDialog.showModal(); });

  // ---- Payment history: opened from the purchase dialog ----------------------------------------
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
      const res = await fetch("/api/credits/history", { credentials: "same-origin" });
      if (res.status === 401) { location.href = "/login?next=/workspace.html"; return; }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Your payment history is temporarily unavailable.");
      if (!data.items.length) {
        status.textContent = "No purchases yet. Credits you buy will show up here.";
        return;
      }
      for (const item of data.items) {
        const tr = document.createElement("tr");
        const cells = [
          item.date ? new Date(item.date).toLocaleDateString([], { dateStyle: "medium" }) : "-",
          typeof item.amountCents === "number" ? `$${(item.amountCents / 100).toFixed(2)}` : "-",
          typeof item.credits === "number" ? item.credits.toLocaleString() : "-",
        ];
        for (const text of cells) {
          const td = document.createElement("td");
          td.textContent = text;
          tr.append(td);
        }
        rows.append(tr);
      }
      status.textContent = `${data.items.length} purchase${data.items.length === 1 ? "" : "s"}`;
      table.hidden = false;
    } catch (e) {
      status.textContent = e.message;
    }
  }
  $("credit-history").addEventListener("click", () => { creditDialog.close(); openHistory(); });
  $("history-close").addEventListener("click", () => historyDialog.close());
  $("credit-dialog-close").addEventListener("click", () => creditDialog.close());
  // Back from Stripe Checkout: ?credits=success&session_id=cs_... or ?credits=cancelled
  async function handleCheckoutReturn() {
    const params = new URLSearchParams(location.search);
    const outcome = params.get("credits");
    if (!outcome) return;
    const sessionId = params.get("session_id");
    history.replaceState(null, "", location.pathname + location.hash); // don't re-run on refresh
    if (outcome === "cancelled") { toast("Checkout was cancelled. You weren't charged."); return; }
    if (outcome !== "success" || !sessionId) return;
    toast("Confirming your payment…");
    for (let attempt = 0; attempt < 5; attempt++) {
      try {
        const res = await fetch("/api/credits/confirm", {
          method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sessionId }),
        });
        const r = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(r.detail || "We couldn't confirm the payment yet.");
        if (typeof r.balance === "number") { balance = r.balance; paintBalance(); paintEstimate(); }
        if (r.pending) { await new Promise((ok) => setTimeout(ok, 2000)); continue; }
        toast(r.duplicate ? "Those credits were already added to your balance."
          : `Payment received. ${Number(r.added).toLocaleString()} credits were added.`);
        return;
      } catch (e) {
        toast(e.message);
        return;
      }
    }
    toast("Your payment is still processing. Your credits will appear once it clears.");
  }

  for (const pkg of document.querySelectorAll(".credit-package")) {
    pkg.addEventListener("click", async () => {
      pkg.disabled = true;
      creditMsg("Opening secure checkout…");
      try {
        // Only the package amount is sent; the server decides how many credits it buys.
        const res = await fetch("/api/credits/checkout", {
          method: "POST", credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ amountCents: Number(pkg.dataset.amountCents), returnTo: "workspace" }),
        });
        if (res.status === 401) { location.href = "/login?next=/workspace.html"; return; }
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.url) throw new Error(data.detail || "Checkout is not available yet.");
        location.href = data.url;
      } catch (e) {
        creditMsg(e.message, true);
        pkg.disabled = false;
      }
    });
  }

  // ---- Evaluation engine: Basic (free), Alternative ×0.5, Advanced ×1, Premium ×2. Internal ids: resident, fellow, attending, chief ----
  const doctorInputs = [...document.querySelectorAll('input[name="doctor"]')];
  const fallbackDoctor = () => doctorInputs.find((x) => x.value === "attending") || doctorInputs[0];
  // The chosen team is stored on the user's Cosmos profile. The page starts on resident until the server answers.
  async function saveDoctor(id) {
    const res = await fetch("/api/doctor", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ doctor: id }),
    });
    if (!res.ok) throw new Error("save failed");
  }
  fetch("/api/doctor", { credentials: "same-origin" })
    .then((r) => (r.ok ? r.json() : null))
    .then((d) => {
      if (!d || !d.doctor) return;
      for (const i of doctorInputs) i.checked = i.value === d.doctor;
      paintDoctor();
      paintEstimate();
    })
    .catch(() => {});
  const doctor = () => {
    const i = doctorInputs.find((x) => x.checked) || fallbackDoctor();
    return { id: i.value, name: i.closest(".doctor").querySelector("strong").textContent, multiplier: Number(i.dataset.multiplier) };
  };
  // In the engine pop-up, each card shows its rate per 1,000 words, and the Evaluate button names the
  // chosen engine and what this draft will cost (gray when the balance doesn't cover it).
  function paintDoctor() {
    const words = wordsOf(editor.value).length;
    for (const i of doctorInputs) {
      const price = i.closest(".doctor").querySelector(".doctor-price");
      const m = Number(i.dataset.multiplier);
      price.textContent = m === 0 ? "Always free" : `${m} credit${m > 1 ? "s" : ""} per 1,000 words`;
      price.classList.toggle("free", m === 0);
      // An engine this draft's price is more than the balance can't be picked.
      i.disabled = Boolean(words) && balance !== null && evalCost(m) > balance;
    }
    // If the saved choice is now too expensive, fall back to the free engine (without changing the saved choice).
    if (doctorInputs.some((x) => x.checked && x.disabled)) doctorInputs.find((x) => !x.disabled).checked = true;
    const chosen = doctorInputs.find((x) => x.checked) || fallbackDoctor();
    const tier = chosen.closest(".doctor").querySelector("strong").textContent; // e.g. "Advanced"
    const empty = !wordsOf(editor.value).length;
    const cost = empty ? 0 : evalCost(Number(chosen.dataset.multiplier));
    const short = balance !== null && cost > balance;
    const run = $("doctor-evaluate");
    run.textContent = empty ? `Evaluate with ${tier}`
      : `Evaluate with ${tier} · ${creditsText(cost)}${short ? " (not enough credits)" : ""}`;
    run.disabled = empty || short;
    run.classList.toggle("short", short);
  }
  const doctorDialog = $("doctor-dialog");
  function openEvaluatePicker() {
    paintDoctor(); // prices depend on the draft's current length
    doctorDialog.showModal();
    (doctorInputs.find((x) => x.checked) || doctorInputs[0]).focus(); // keyboard users start on the current one
  }
  for (const id of ["doctor-dialog-close", "doctor-cancel"]) $(id).addEventListener("click", () => doctorDialog.close());
  // Picking a card only selects it (and remembers it for next time); the Evaluate button runs the evaluation,
  // so moving through the cards with the arrow keys never charges credits.
  for (const i of doctorInputs) {
    i.addEventListener("change", () => {
      paintDoctor();
      paintEstimate();
      saveDoctor(i.value).catch(() => {}); // only a default for next time; the evaluation sends the choice itself
    });
  }
  $("doctor-evaluate").addEventListener("click", () => {
    const chosen = doctorInputs.find((x) => x.checked) || fallbackDoctor();
    doctorDialog.close();
    runEvaluate(chosen.value);
  });

  /** The chosen tool's cost at the Advanced rate (×1), then the engine's multiplier on top.
      Credits are whole numbers, so a fraction (e.g. ×0.5 of 3 = 1.5) rounds up; free stays 0. */
  function plan() {
    const p = basePlan();
    const doc = doctor();
    // Flat-rate tools (external services, like the Human Voice Tool) ignore the diagnosis team's multiplier.
    const cost = p.flat ? p.cost : doc.multiplier === 0 || p.cost === 0 ? 0 : Math.ceil(p.cost * doc.multiplier);
    return { ...p, doctor: doc, baseCost: p.cost, cost };
  }

  function basePlan() {
    const scoped = scope === "selection" && hasSelection();
    const targetWords = wordsOf(scoped ? selectedText() : editor.value).length;
    const where = scoped ? `Selected text (${targetWords} words)` : `Whole draft (${targetWords} words)`;
    if (tool === "human") {
      const lvl = document.querySelector('input[name="human-level"]:checked').value;
      return { tool, name: "AI Traits Remover", option: lvl[0].toUpperCase() + lvl.slice(1), where, words: targetWords,
               cost: humanCost(targetWords), rate: "10 credits per 500 words (or part of 500)", flat: true, lvl };
    }
    if (tool === "detect") {
      // A report on the current draft: always the whole draft, and the text isn't changed.
      const detector = document.querySelector('input[name="detector"]:checked').value;
      const words = wordsOf(editor.value).length;
      return { tool, name: "AI Detector Report", option: DETECTOR_NAMES[detector], where: `Whole draft (${words} words)`,
               words, cost: detectCost(words), rate: "25 credits per 500 words (or part of 500)", flat: true, detector };
    }
    if (tool === "style") {
      const sel = $("style-target");
      return { tool, name: "Style", option: sel.options[sel.selectedIndex].text, where, words: targetWords,
               cost: perThousand(targetWords, RATES.style), rate: `${RATES.style} credits / 1,000 words`, target: sel.value };
    }
    const len = $("desc-length").value;
    return { tool, name: "Description", option: `${$("desc-kind").value}, ${len}`,
             where: scoped ? "Replaces the selected text" : "Inserted at the cursor", words: targetWords,
             cost: RATES.describe[len], rate: `${RATES.describe[len]} credits per description`, len };
  }

  function paintEstimate() {
    const p = plan();
    $("est-target").textContent = p.where;
    $("est-cost").textContent = p.flat ? `${p.cost} credit${p.cost === 1 ? "" : "s"}`
      : p.doctor.multiplier === 0 ? "Always free"
      : `${p.cost} credit${p.cost === 1 ? "" : "s"}${p.doctor.multiplier !== 1 ? ` (×${p.doctor.multiplier})` : ""}`;
    // Not enough credits: the cost turns red and Review & apply is disabled (below).
    $("est-cost").classList.toggle("over", balance !== null && p.cost > balance);
    const msg = $("tool-msg");
    const problem = p.tool !== "describe" && !p.words ? "There's no text to change yet."
      : p.tool === "human" && p.words > 2000 ? "The AI Traits Remover takes up to 2,000 words. Select part of your draft."
      : p.tool === "detect" && p.words > DETECT_MAX_WORDS ? `The AI Detector takes up to ${DETECT_MAX_WORDS.toLocaleString()} words per check.`
      : p.tool === "describe" && !$("desc-brief").value.trim() ? "Say what the description should show."
      : balance !== null && p.cost > balance ? "Not enough credits for this change." : "";
    msg.textContent = problem;
    msg.hidden = !problem;
    $("review").disabled = Boolean(problem);
    $("review").classList.toggle("short", balance !== null && p.cost > balance); // gray: not enough credits
    // Follow the selected detector, but not while a tool is working (the button then shows a spinner).
    if (!$("review").querySelector(".btn-spinner")) $("review").textContent = reviewLabel();
  }

  function refresh() { paintScope(); paintTraits(); paintEstimate(); paintEvalCost(); }

  // ---- confirm, then apply (demo transformation) -------------------------------------------------
  const dialog = $("confirm");
  let pending = null;
  $("review").addEventListener("click", () => {
    pending = { ...plan(), sel: { ...sel }, scoped: tool !== "detect" && scope === "selection" && hasSelection() };
    const detect = pending.tool === "detect";
    $("confirm-title").textContent = detect ? "Get an AI report?" : "Apply this change?";
    $("confirm-apply").textContent = detect ? `Connect ${pending.option}` : "Apply";
    const list = $("confirm-list");
    list.replaceChildren();
    const m = pending.doctor.multiplier;
    // Flat-rate tools: just the price. Team-priced tools: the team, the base rate and the multiplied cost.
    const rows = pending.flat
      ? [["Tool", `${pending.name} · ${pending.option}`], ["Applies to", pending.where],
         ["Price", `${pending.cost} credits (${wordBand(pending.words)} words)`]]
      : [["Doctor", `${pending.doctor.name} (${m === 0 ? "free" : `×${m}`})`],
         ["Tool", `${pending.name} · ${pending.option}`], ["Applies to", pending.where],
         ["Base rate", pending.rate],
         ["Cost", m === 0 ? "Free" : m === 1 ? `${pending.cost} credits`
           : `${pending.baseCost} × ${m} = ${pending.cost} credits${pending.baseCost * m !== pending.cost ? " (rounded up)" : ""}`]];
    for (const [k, v] of rows) {
      const dt = document.createElement("dt"); dt.textContent = k;
      const dd = document.createElement("dd"); dd.textContent = v;
      if (k === "Price" || k === "Cost") dd.className = "price-label";
      list.append(dt, dd);
    }
    $("confirm-note").textContent = detect
      ? `Your draft is first saved as a revision named “AI Check - ${pending.option}”, then checked and the credits are charged. If the check fails, you are not charged. Your text isn't changed.`
      : pending.tool === "human"
      ? `The ${pending.scoped ? "selected text is" : "whole draft is"} rewritten and the credits are charged. If the rewrite fails, you are not charged. You can undo the change.`
      : "Preview: this applies a demo change and no credits are charged. You can undo it.";
    dialog.showModal();
  });
  for (const id of ["confirm-close", "confirm-cancel"]) $(id).addEventListener("click", () => dialog.close());

  const SWAPS = [
    [/\bplays? a pivotal role in\b/gi, "matters for"], [/\bpivotal\b/gi, "key"], [/\bfoster(ing|s)?\b/gi, "build$1"],
    [/\bdelve into\b/gi, "dig into"], [/\bleverag(e|es|ing)\b/gi, "us$1"], [/\butiliz(e|es|ing)\b/gi, "us$1"],
    [/\bMoreover,\s*/g, "Also, "], [/\bFurthermore,\s*/g, "On top of that, "], [/\bIn conclusion,\s*/g, "In the end, "],
    [/\bserve as\b/gi, "are"], [/\ba vital resource\b/gi, "worth having"], [/\bdensely populated\b/gi, "crowded"],
  ];
  const CONTRACT = [[/\bdo not\b/g, "don't"], [/\bit is\b/g, "it's"], [/\bthey are\b/g, "they're"], [/\bcannot\b/g, "can't"], [/\bis not\b/g, "isn't"]];
  const EXPAND = [[/\bdon't\b/g, "do not"], [/\bit's\b/g, "it is"], [/\bcan't\b/g, "cannot"], [/\bisn't\b/g, "is not"], [/\bthey're\b/g, "they are"]];
  const apply = (t, pairs) => pairs.reduce((acc, [re, to]) => acc.replace(re, to), t);
  const splitLong = (t) => t.replace(/([^.!?]{60,}?),\s+(which|and|but)\s+/g, (_, a, w) => `${a}. ${w[0].toUpperCase()}${w.slice(1)} `);

  function demoTransform(p, text) {
    if (p.tool === "human") {
      let out = apply(text, SWAPS);
      if (p.lvl !== "subtle") out = splitLong(out);
      if (p.lvl === "heavy") out = apply(out, CONTRACT);
      return out;
    }
    if (p.tool === "style") return p.target === "academic" ? apply(text, EXPAND) : splitLong(apply(apply(text, SWAPS), CONTRACT));
    const brief = $("desc-brief").value.trim();
    const kind = $("desc-kind").value;
    const lines = {
      short: [`[Demo ${kind} description: ${brief}.]`, "The details would come in close and specific, the way you'd notice them yourself."],
      medium: [`[Demo ${kind} description: ${brief}.]`, "It would start with one concrete detail, the kind you'd only catch if you were standing there.",
               "Then a sound, or a smell, something the eye can't carry.", "It would end on a small movement that hints at how the moment felt."],
      long: [`[Demo ${kind} description: ${brief}.]`, "It would open wide, then narrow to a single detail that anchors the reader.",
             "Light and texture would come next, written plainly, without stacking adjectives.",
             "A sound would break the stillness: a kettle, a door, a voice two rooms away.",
             "Somewhere in the middle, a memory would slip in, short and unexplained.",
             "And it would close on something small and physical, so the feeling lands without being named."],
    }[p.len];
    return lines.join(" ");
  }

  let lastChange = null;
  // The Human Voice Tool asks the server (which charges the credits) for the new text.
  // It rewrites the selected text, or the whole draft when nothing is selected.
  async function humanizeText(text, intensity) {
    const res = await fetch("/api/humanize", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, intensity }),
    });
    if (res.status === 401) { location.href = "/login?next=/workspace.html"; throw new Error("Please sign in again."); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "The AI Traits Remover didn't finish. You were not charged.");
    return data;
  }

  // The 500-word band a word count falls in, e.g. 1 to 500 -> "1-500", 600 -> "501-1,000".
  function wordBand(words) {
    const block = Math.max(1, Math.ceil(words / 500));
    return `${((block - 1) * 500 + 1).toLocaleString()}-${(block * 500).toLocaleString()}`;
  }

  // The result of the last Human Voice run: the main fields, and the raw JSON under "Raw response".
  function showHumanResult(r, cost) {
    const box = $("human-result");
    if (!r || typeof r !== "object") { box.hidden = true; return; }
    const ratio = r.scores && typeof r.scores.change_ratio === "number" ? `${Math.round(r.scores.change_ratio * 100)}%` : "-";
    // Detectability: the provider's estimate (0-1) of how likely AI detectors flag the new text. Lower is better.
    // Shown only for a successful run that returned a number.
    const det = r.scores && typeof r.scores.detectability === "number" && r.status === "completed"
      ? r.scores.detectability : null;
    const rows = [
      ["Status", r.status || "-"],
      // Small differences matter (human writing scores around 0.004), so show three decimals and a 0.1% figure.
      ...(det === null ? [] : [["Detectability score", `${det.toFixed(3)} (${(det * 100).toFixed(1)}%, lower is better)`]]),
      ["Text changed", r.unchanged ? "No, returned unchanged" : `Yes (${ratio} of the text)`],
      ["Processing time", typeof r.processing_time === "number" ? `${r.processing_time.toFixed(1)} s` : "-"],
      ["Credits used", cost ? `${cost}` : "0"],
    ];
    const list = $("human-result-list");
    list.replaceChildren();
    for (const [k, v] of rows) {
      const dt = document.createElement("dt"); dt.textContent = k;
      const dd = document.createElement("dd"); dd.textContent = v;
      list.append(dt, dd);
    }
    $("human-result-raw").textContent = JSON.stringify(r, null, 2);
    box.hidden = false;
  }

  // AI Detector Tool: save the draft as an "AI Check - <detector>" revision, then ask the server for the report.
  async function runDetect(p) {
    const btn = $("review");
    btn.disabled = true;
    btn.textContent = "Checking…";
    setBusy(btn, true);
    editor.readOnly = true; // the checked text is the saved revision
    try {
      const text = editor.value;
      markDirty();
      addRevision(`AI Check - ${p.option}`, text, true);
      const saved = await markSaved();
      if (!saved && !saving) return; // markSaved already showed why; nothing was charged
      const res = await fetch("/api/detect", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, detector: p.detector }),
      });
      if (res.status === 401) { location.href = "/login?next=/workspace.html"; return; }
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "The AI report didn't finish. You were not charged.");
      if (typeof data.balance === "number") { balance = data.balance; paintBalance(); }
      showDetectResult(data.report, data.cost);
      toast(`AI report ready (${data.cost ? `${data.cost} credits` : "free"}).`);
    } catch (e) {
      toast(e.message);
    } finally {
      editor.readOnly = false;
      setBusy(btn, false);
      btn.textContent = reviewLabel();
      refresh();
    }
  }

  const share = (x) => (typeof x === "number" ? `${Math.round(x * 100)}%` : "-");
  function showDetectResult(r, cost) {
    const box = $("detect-result");
    if (!r || typeof r !== "object") { box.hidden = true; return; }
    $("detect-result-title").textContent = `AI report · ${r.name || "Detector"}`;
    const seg = [r.num_ai_segments, r.num_ai_assisted_segments, r.num_human_segments];
    const rows = [
      ["Result", r.headline || r.prediction_short || "-"],
      ["Verdict", r.prediction || "-"],
      ["AI-written", share(r.fraction_ai)],
      ["AI-assisted", share(r.fraction_ai_assisted)],
      ["Human-written", share(r.fraction_human)],
      ["Segments", seg.every((n) => typeof n === "number") ? `${seg[0]} AI · ${seg[1]} AI-assisted · ${seg[2]} human` : "-"],
      ["Checked", new Date().toLocaleString()],
      ["Credits used", cost ? `${cost}` : "0"],
    ];
    const list = $("detect-result-list");
    list.replaceChildren();
    for (const [k, v] of rows) {
      const dt = document.createElement("dt"); dt.textContent = k;
      const dd = document.createElement("dd"); dd.textContent = v;
      list.append(dt, dd);
    }
    $("detect-result-raw").textContent = JSON.stringify(r, null, 2);
    box.hidden = false;
  }

  $("confirm-apply").addEventListener("click", async () => {
    dialog.close();
    const p = pending;
    if (p.tool === "detect") { await runDetect(p); return; }
    const btn = $("review");
    btn.disabled = true;
    btn.textContent = "Working…";
    setBusy(btn, true);
    editor.readOnly = true; // the text can't change while a tool works on it
    try {
      const before = editor.value;
      const { start, end } = p.sel;
      let after;
      let charge;
      if (p.tool === "human") {
        // Real rewrite: the selected text, or the whole draft when nothing is selected.
        const data = await humanizeText(p.scoped ? before.slice(start, end) : before, p.lvl);
        if (typeof data.balance === "number") { balance = data.balance; paintBalance(); }
        after = p.scoped ? before.slice(0, start) + data.text + before.slice(end) : data.text;
        charge = data.cost ? `${data.cost} credits` : "free";
        p.unchanged = Boolean(data.unchanged); // nothing was changed (common on very short text)
        showHumanResult(data.response, data.cost);
      } else {
        // Style and Description are still demos: a small local change, nothing charged.
        await new Promise((ok) => setTimeout(ok, 900));
        charge = p.cost === 0 ? "free" : `${p.cost} credits (not charged)`;
        if (p.tool === "describe") {
          const at = p.scoped ? start : (editor.selectionStart || before.length);
          const stop = p.scoped ? end : at;
          const insert = (at > 0 && !/\s$/.test(before.slice(0, at)) ? "\n\n" : "") + demoTransform(p, "") + "\n\n";
          after = before.slice(0, at) + insert + before.slice(stop);
        } else if (p.scoped) {
          after = before.slice(0, start) + demoTransform(p, before.slice(start, end)) + before.slice(end);
        } else {
          after = demoTransform(p, before);
        }
      }
      previous = analyze(before);
      editor.value = after;
      const by = p.flat ? "" : ` by ${p.doctor.name}`; // flat-rate tools don't use the diagnosis team
      lastChange = { before, label: `${p.name} (${p.option})${by} · ${p.where.toLowerCase()} · ${charge}` };
      $("last-change-text").textContent = `Applied ${lastChange.label}`;
      $("last-change").hidden = false;
      sel = { start: 0, end: 0 };
      scope = "all";
      editor.classList.remove("flash"); void editor.offsetWidth; editor.classList.add("flash");
      markDirty();
      commit(`${p.name} · ${p.option}${p.scoped ? " (selection)" : ""}${p.flat ? "" : ` · ${p.doctor.name}`}`);
      toast(p.tool === "human"
        ? (p.unchanged ? `Done (${charge}). The AI Traits Remover found nothing to change. Try a longer passage or a stronger setting.`
          : `Done. ${p.scoped ? "The selected text" : "Your draft"} was rewritten (${charge}).`)
        : after === before ? "Done. The demo found nothing to change in this text." : "Done. The characteristics now show the change.");
    } catch (e) {
      toast(e.message); // the draft is unchanged
    } finally {
      editor.readOnly = false;
      setBusy(btn, false);
      btn.textContent = reviewLabel();
      refresh(); // also re-enables Review & apply when the draft allows it
    }
  });

  $("undo").addEventListener("click", () => {
    if (!lastChange) return;
    editor.value = lastChange.before;
    lastChange = null;
    previous = null;
    $("last-change").hidden = true;
    markDirty();
    refresh();
    commit("Undo");
    toast("Change undone.");
  });

  let toastTimer = null;
  function toast(text) {
    const t = $("toast");
    t.textContent = text;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 3500);
  }

  // The model's characteristics, without the timestamp and stale flag the server adds.
  const metricsOf = ({ evaluatedAt, stale, ...metrics }) => metrics;
  const hhmm = (ms) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  // Drafts come from the server. A user with no drafts starts with an empty editor; "+ New" creates one.
  async function loadDrafts() {
    const res = await fetch("/api/drafts", { credentials: "same-origin" });
    if (res.status === 401) { location.href = "/login?next=/workspace.html"; return false; }
    if (!res.ok) throw new Error("Your drafts could not be loaded.");
    const { items } = await res.json();
    drafts = items.map((d) => {
      const ev = d.evaluation;
      return {
        ...d,
        savedKey: JSON.stringify([d.title, d.text]),
        evaluation: ev ? metricsOf(ev) : null,
        evaluatedAtMs: ev ? ev.evaluatedAt : null,
        // Same text as the evaluation unless the server says the text changed after it.
        evaluatedText: ev && !ev.stale ? d.text : null,
        onServer: true,
      };
    });
    return true;
  }
  loadDrafts().then((ok) => {
    if (!ok) return;
    if (drafts.length) {
      current = drafts[0].id;
      openDraft(current);
    } else {
      paintDrafts();
      paintRevisions();
      refresh();
    }
    setDirty();
  }).catch((e) => toast(e.message));
  handleCheckoutReturn();
  // Admins get a System link. Only they are told the address; the server checks admin on the page itself.
  fetch("/api/session", { credentials: "same-origin" })
    .then((r) => r.json())
    .then((s) => {
      if (!s.adminUrl) return;
      $("admin-link").href = s.adminUrl;
      $("admin-link").hidden = false;
    })
    .catch(() => {});
})();
