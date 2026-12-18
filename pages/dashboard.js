// Dashboard mock: all data lives in this file. Nothing is sent to the server.
(() => {
  const $ = (id) => document.getElementById(id);
  const words = (t) => (t.trim() ? t.trim().split(/\s+/).length : 0);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const TASK_STAGES = ["Received", "Analyzing style", "Editing", "Quality checks", "Done"];
  const EDITOR_STAGES = ["Queued", "Drafting", "Measuring", "Revising", "Final checks", "Done"];
  // name and model are shown to users; deployment is the Foundry model that actually does the work.
  const EDITORS = [
    { key: "fey", name: "Fable", model: "Claude Fable", deployment: "DeepSeek-V4-Pro" },
    { key: "adalyn", name: "Astra", model: "GPT-6.3 Astra", deployment: "gpt-6-luna" },
  ];

  // [label, key, format, optional]
  const METRICS = [
    ["Average sentence length", "avg", "n"],
    ["Sentence variance (std dev)", "sd", "n"],
    ["Short sentences (≤8 words)", "short", "%"],
    ["Long sentences (≥25 words)", "long", "%"],
    ["Sentences per paragraph", "spp", "n"],
    ["Word density (content words)", "density", "%"],
    ["Rare-word rate", "rare", "%", true],
    ["Word count", "words", "i"],
    ["Wording changed from original", "changed", "%"],
  ];

  const fmt = (v, f) => (v == null ? "–" : f === "%" ? `${Math.round(v * 100)}%` : f === "i" ? v.toLocaleString() : v.toFixed(1));

  const now = Date.now();
  const tasks = [
    {
      id: "t3", title: "The night at the ER", genre: "Personal narrative", created: now - 2 * 60e3, words: 1840, status: "running", stage: 2,
      original: "(your original text)",
      editors: [
        { ...EDITORS[0], status: "running", stage: 3, times: ["0:00", "0:04", "1:12", "1:13"] },
        { ...EDITORS[1], status: "running", stage: 1, times: ["0:00", "0:05"] },
      ],
      metrics: {
        original: { avg: 9.0, sd: 6.4, short: 0.58, long: 0.03, spp: 1.2, density: 0.56, rare: 0.035, words: 1840, changed: 0 },
        target: { avg: 12.4, sd: 5.9, short: 0.26, long: 0.03, spp: 5.2, density: 0.52, rare: 0.095 },
        fey: { avg: 9.1, sd: 6.6, short: 0.57, long: 0.03, spp: 3.2, density: 0.56, rare: 0.04, words: 1822, changed: 0.12 },
      },
    },
    {
      id: "t2", title: "Christmas at Laolao's", genre: "Memoir", created: now - 3 * 3600e3, words: 2310, status: "done", stage: 4,
      original: "(your original text)",
      editors: [
        { ...EDITORS[0], status: "done", stage: 5, times: ["0:00", "0:03", "1:20", "1:21", "2:40", "2:41"] },
        { ...EDITORS[1], status: "done", stage: 5, times: ["0:00", "0:04", "1:51", "1:52", null, "1:53"], skipped: [3] },
      ],
      feedback: {}, credited: false,
      metrics: {
        original: { avg: 9.0, sd: 6.4, short: 0.58, long: 0.03, spp: 1.2, density: 0.56, rare: 0.035, words: 2310, changed: 0 },
        target: { avg: 12.4, sd: 5.9, short: 0.26, long: 0.03, spp: 5.2, density: 0.52, rare: 0.095 },
        fey: { avg: 11.2, sd: 6.9, short: 0.41, long: 0.03, spp: 2.4, density: 0.56, rare: 0.04, words: 2284, changed: 0.31 },
        adalyn: { avg: 12.0, sd: 6.1, short: 0.30, long: 0.04, spp: 4.6, density: 0.53, rare: 0.05, words: 2350, changed: 0.42 },
      },
    },
    {
      id: "t1", title: "First day at Madison", genre: "Personal essay", created: now - 26 * 3600e3, words: 960, status: "done", stage: 4,
      original: "(your original text)",
      editors: [
        { ...EDITORS[0], status: "done", stage: 5, times: ["0:00", "0:02", "0:48", "0:49", null, "0:50"], skipped: [3] },
        { ...EDITORS[1], status: "failed", stage: 4, times: ["0:00", "0:03", "1:05", "1:06", "2:10"], error: "Lost content: 2 names missing" },
      ],
      feedback: { fey: null }, credited: true,
      metrics: {
        original: { avg: 10.2, sd: 5.1, short: 0.44, long: 0.02, spp: 2.0, density: 0.54, rare: 0.03, words: 960, changed: 0 },
        target: { avg: 12.4, sd: 5.9, short: 0.26, long: 0.03, spp: 5.2, density: 0.52, rare: 0.095 },
        fey: { avg: 12.1, sd: 6.0, short: 0.29, long: 0.03, spp: 4.8, density: 0.52, rare: 0.06, words: 948, changed: 0.38 },
      },
    },
  ];

  // Up to 10 seats. A new user has 1 free seat. A task uses 1 seat; feedback for every editor returns it.
  const CREDITS_TOTAL = 10;
  const FREE_SEATS = 1;
  // Donating: under $5 gives 10 seats; $5 or more removes the seat limit (and feedback) for a month.
  const UNLIMITED_FROM = 5;
  const credits = { left: FREE_SEATS, unlimitedUntil: null }; // mock: shows what a new user starts with
  const isUnlimited = () => credits.unlimitedUntil && credits.unlimitedUntil > Date.now();

  const finished = (t) => t.editors.filter((e) => e.status === "done");
  const uploadedCount = (t) => finished(t).filter((e) => t.feedback[e.key]).length;

  function renderCredits() {
    if (isUnlimited()) {
      const until = new Date(credits.unlimitedUntil).toLocaleDateString(undefined, { month: "long", day: "numeric" });
      $("credits").innerHTML = `<div class="unlimited"><strong>No seat limit until ${esc(until)}.</strong>
        No feedback needed. Thank you for supporting children with special needs!</div>`;
      $("start").disabled = false;
      $("start").textContent = "Start task";
      return;
    }
    $("credits").innerHTML = `<span><strong>${credits.left}</strong> out of ${CREDITS_TOTAL} seats left</span>
      <div class="credit-bar">${Array.from({ length: CREDITS_TOTAL }, (_, i) => `<span class="${i < credits.left ? "left" : ""}"></span>`).join("")}</div>
      <div class="credit-rules">
        <p>You start with one free seat. Each writing you submit uses a seat, and at least two editors work on it for you. When they finish, check each editor's draft with the GPTZero AI detector (<button class="link-button" type="button" popovertarget="detectors">see accepted detectors</button>) and upload a screenshot of the result. Once every draft has one, your seat comes back.</p>
        <p>Need more? A donation under $5 gets you 10 seats. Give $5 or more and you can submit as much as you like for a month, with no feedback needed. All donations go to the <a href="https://www.asnv.org/" target="_blank" rel="noopener">Autism Society of Northern Virginia</a>, a nonprofit organization that helps children with special needs.</p>
        <p>Or become a volunteer and help autistic children grow. We'd love to remove the seat limit for you.</p>
      </div>
      <div class="seat-actions">
        <button class="button small secondary" type="button" id="open-donate">Donate for more seats</button>
        <a class="button small secondary" href="https://hopeinsteps.org/contact.html" target="_blank" rel="noopener">Become a volunteer</a>
      </div>`;
    $("start").disabled = credits.left <= 0;
    $("start").textContent = credits.left > 0 ? "Start task" : "No seats left";
  }

  function feedbackState(t) {
    if (t.status !== "done") return "";
    if (t.credited) return '<span class="feedback-state credited">✓ Seat returned</span>';
    if (isUnlimited()) return '<span class="feedback-state">Feedback optional</span>';
    return `<span class="feedback-state">Feedbacks: ${uploadedCount(t)} of ${finished(t).length}</span>`;
  }

  function ago(t) {
    const m = Math.round((Date.now() - t) / 60e3);
    if (m < 1) return "just now";
    if (m < 60) return `${m} min ago`;
    const h = Math.round(m / 60);
    return h < 24 ? `${h} h ago` : `${Math.round(h / 24)} d ago`;
  }

  function stepper(stages, current, status) {
    return `<ol class="stepper" style="--steps:${stages.length}">${stages.map((s, i) => {
      const cls = status === "done" || i < current ? "done" : i === current ? "active" : "";
      return `<li class="${cls}">${esc(s)}</li>`;
    }).join("")}</ol>`;
  }

  function editorLabel(e) {
    if (e.status === "done") return "Done";
    if (e.status === "failed") return "Failed,";
    return EDITOR_STAGES[e.stage];
  }

  // Features extracted from the original writing.
  function features(t) {
    if (!t.genre) return '<div class="features"><span class="hint">Analyzing your writing…</span></div>';
    const m = t.metrics.original;
    const items = [
      ["Genre", t.genre],
      ["Avg sentence length", `${m.avg.toFixed(1)} words`],
      ["Sentence variation", m.sd.toFixed(1)],
      ["Word density", `${Math.round(m.density * 100)}%`],
      ["Rare-word rate", `${(m.rare * 100).toFixed(1)}%`],
      ["Sentences / paragraph", m.spp.toFixed(1)],
    ];
    return `<div class="features">${items.map(([k, v]) =>
      `<div class="feature"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("")}</div>`;
  }

  // One small progress bar per editor.
  function editorRow(e, t) {
    const last = EDITOR_STAGES.length - 1;
    const pct = e.status === "done" ? 100 : Math.round((e.stage / last) * 100);
    return `<div class="editor-row">
      <span class="editor-name"><span class="dot ${e.status}"></span>${esc(e.name)} <span class="hint">${esc(e.model)}</span></span>
      <span class="mini-bar ${e.status}"><span style="width:${pct}%"></span></span>
      <span class="editor-stage ${e.status}">${esc(editorLabel(e))}${e.status === "failed"
        ? ` <button class="retry" type="button" data-retry="${t.id}:${e.key}" title="Retry ${esc(e.name)}" aria-label="Retry ${esc(e.name)}">↻</button> Retry`
        : ""}</span>
    </div>`;
  }

  // Title search: case-insensitive, every typed word must appear in the title.
  function titleMatches(title, query) {
    const t = title.toLowerCase();
    return query.toLowerCase().split(/\s+/).filter(Boolean).every((w) => t.includes(w));
  }

  function highlight(title, query) {
    const terms = query.split(/\s+/).filter(Boolean).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    if (!terms.length) return esc(title);
    const re = new RegExp(`(${terms.join("|")})`, "gi");
    return title.split(re).map((part, i) => (i % 2 ? `<mark>${esc(part)}</mark>` : esc(part))).join("");
  }

  function render() {
    const query = $("search").value.trim();
    const shown = tasks.filter((t) => titleMatches(t.title, query));
    $("task-count").textContent = query
      ? `${shown.length} of ${tasks.length}`
      : `${tasks.length} task${tasks.length === 1 ? "" : "s"}`;
    if (!shown.length) {
      $("tasks").innerHTML = `<p class="empty">${query ? "No task titles match your search." : "No tasks yet."}</p>`;
      return;
    }
    $("tasks").innerHTML = shown.map((t) => {
      const action = t.status === "done"
        ? `<button class="button small" data-feedback="${t.id}">Download &amp; give feedback</button>${feedbackState(t)}`
        : `<span class="hint">Download opens when all editors finish.</span>`;
      return `<article class="task">
        <div class="task-top">
          <h3 class="task-title">${highlight(t.title, query)}</h3>
          <span class="badge ${t.status}">${t.status === "running" ? "In progress" : t.status === "done" ? "Finished" : "Failed"}</span>
          <span class="task-meta">${t.words.toLocaleString()} words · ${ago(t.created)}</span>
        </div>
        <div class="editor-progress">${t.editors.map((e) => editorRow(e, t)).join("")}</div>
        <div class="task-actions">
          ${action}
          <span class="spacer"></span>
          <button class="button small secondary" data-details="${t.id}">Writing characteristics &amp; editor progress</button>
        </div>
      </article>`;
    }).join("");
  }

  function openDetails(id) {
    const t = tasks.find((x) => x.id === id);
    $("d-title").textContent = t.title;
    $("d-meta").textContent = `${t.genre || "Genre pending"} · ${t.words.toLocaleString()} words · started ${ago(t.created)}`;

    $("d-features").innerHTML = features(t);
    $("d-editors").innerHTML = t.editors.map((e) => {
      const rows = EDITOR_STAGES.map((s, i) => {
        const skipped = (e.skipped || []).includes(i);
        const cls = skipped ? "skipped" : e.status === "done" || i < e.stage ? "done" : i === e.stage && e.status === "running" ? "active" : "";
        const time = skipped ? "not needed" : e.times[i] || "";
        return `<li class="${cls}"><span>${esc(s)}</span><span>${esc(time)}</span></li>`;
      }).join("");
      const action = e.status === "failed" ? `<p class="notice error">${esc(e.error)}</p>` : "";
      return `<div class="editor-card"><h4><span class="dot ${e.status}"></span>${esc(e.name)} <span class="hint">${esc(e.model)}</span></h4>
        <ol class="timeline">${rows}</ol>${action}</div>`;
    }).join("");

    const cols = t.editors.filter((e) => t.metrics[e.key]);
    const head = `<thead><tr><th>Metric</th><th>Original</th><th>Style target</th>${cols.map((e) => `<th>${esc(e.name)}</th>`).join("")}</tr></thead>`;
    const body = METRICS.map(([label, key, f, optional]) => {
      const o = t.metrics.original[key], target = t.metrics.target[key];
      const cells = cols.map((e) => {
        const v = t.metrics[e.key][key];
        let delta = "";
        if (v != null && o != null && key !== "changed") {
          const diff = v - o;
          const better = target == null ? null : Math.abs(v - target) < Math.abs(o - target) - 1e-9;
          const cls = Math.abs(diff) < 1e-9 ? "same" : better == null ? "same" : better ? "better" : "worse";
          const arrow = diff > 0 ? "▲" : diff < 0 ? "▼" : "•";
          const amount = f === "%" ? `${Math.round(Math.abs(diff) * 100)} pts` : f === "i" ? Math.abs(diff).toLocaleString() : Math.abs(diff).toFixed(1);
          delta = `<span class="delta ${cls}">${arrow} ${amount}</span>`;
        }
        return `<td>${fmt(v, f)}${delta}</td>`;
      }).join("");
      return `<tr><td>${esc(label)}${optional ? ' <span class="opt">(nice to have)</span>' : ""}</td><td>${fmt(o, f)}</td><td class="target">${fmt(target, f)}</td>${cells}</tr>`;
    }).join("");
    $("d-metrics").innerHTML = head + `<tbody>${body}</tbody>`;
    $("details").showModal();
  }

  // One file per editor draft.
  function downloadDraft(t, e) {
    const text = `${t.title}\nEdited by ${e.name} (${e.model})\n\n(Mock file. ${e.name}'s edited draft will be here.)\n`;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = `${t.title} - ${e.name}.txt`;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function downloadAll(t) {
    // Small delay between files so browsers don't drop the second download.
    finished(t).forEach((e, i) => setTimeout(() => downloadDraft(t, e), i * 400));
  }

  let feedbackTask = null;

  function renderFeedback() {
    const t = feedbackTask;
    const editors = finished(t);
    $("f-title").textContent = t.title;
    $("f-downloads").innerHTML = editors.map((e) =>
      `<button class="button small" type="button" data-draft="${e.key}">${esc(e.name)}'s draft</button>`).join("") +
      (editors.length > 1 ? '<button class="button small secondary" type="button" data-draft="all">Download all</button>' : "");
    $("f-editors").innerHTML = editors.map((e) => {
      const shot = t.feedback[e.key];
      const preview = shot
        ? `<img class="shot" src="${shot}" alt="GPTZero screenshot for ${esc(e.name)}">`
        : t.credited ? '<div class="shot-placeholder">Screenshot received</div>'
        : '<div class="shot-placeholder">No screenshot yet</div>';
      const input = t.credited ? "" :
        `<label class="hint" for="shot-${e.key}">${shot ? "Replace screenshot" : "Upload AI detector screenshot"}</label>
         <input id="shot-${e.key}" type="file" accept="image/*" data-shot="${e.key}">`;
      return `<div class="editor-card upload"><h4><span class="dot ${shot || t.credited ? "done" : ""}"></span>${esc(e.name)} <span class="hint">${esc(e.model)}</span></h4>
        ${preview}${input}</div>`;
    }).join("");

    const done = uploadedCount(t), need = editors.length;
    const status = $("f-status");
    if (t.credited) {
      status.className = "notice success";
      status.textContent = "Thank you! Your seat for this task has been returned.";
    } else if (isUnlimited()) {
      status.className = "notice success";
      status.textContent = "No feedback needed this month, thanks to your donation. Screenshots are still welcome.";
      $("f-submit").hidden = true;
      return;
    } else {
      status.className = "notice";
      status.textContent = done < need
        ? `${done} of ${need} screenshots uploaded. Upload ${need - done} more to get your seat back.`
        : "All screenshots uploaded. Submit to get your seat back.";
    }
    $("f-submit").hidden = t.credited;
    $("f-submit").disabled = done < need;
  }

  function openFeedback(id) {
    feedbackTask = tasks.find((x) => x.id === id);
    renderFeedback();
    $("feedback").showModal();
  }

  $("f-editors").addEventListener("change", (ev) => {
    const input = ev.target.closest("[data-shot]");
    const file = input && input.files[0];
    if (!file) return;
    if (!file.type.startsWith("image/")) { alert("Please upload an image file."); return; }
    if (file.size > 5 * 1024 * 1024) { alert("Screenshots must be under 5 MB."); return; }
    const reader = new FileReader();
    reader.onload = () => { feedbackTask.feedback[input.dataset.shot] = reader.result; renderFeedback(); render(); };
    reader.readAsDataURL(file);
  });
  $("f-downloads").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-draft]");
    if (!b) return;
    if (b.dataset.draft === "all") downloadAll(feedbackTask);
    else downloadDraft(feedbackTask, finished(feedbackTask).find((e) => e.key === b.dataset.draft));
  });
  $("f-submit").addEventListener("click", () => {
    const t = feedbackTask;
    if (t.credited || uploadedCount(t) < finished(t).length) return;
    t.credited = true;
    credits.left = Math.min(CREDITS_TOTAL, credits.left + 1);
    renderFeedback();
    renderCredits();
    render();
  });
  $("f-close").addEventListener("click", () => $("feedback").close());
  $("feedback").addEventListener("click", (ev) => { if (ev.target === $("feedback")) $("feedback").close(); });

  document.addEventListener("click", (ev) => {
    const d = ev.target.closest("[data-details]");
    if (d) openDetails(d.dataset.details);
    const f = ev.target.closest("[data-feedback]");
    if (f) openFeedback(f.dataset.feedback);
    const r = ev.target.closest("[data-retry]");
    if (r) retry(r.dataset.retry);
  });

  // Retry a failed editor: it starts again from Queued and (in this mock) finishes after a few steps.
  function retry(spec) {
    const [id, key] = spec.split(":");
    const t = tasks.find((x) => x.id === id);
    const e = t.editors.find((x) => x.key === key);
    if (!e || e.status !== "failed") return;
    Object.assign(e, { status: "running", stage: 0, times: ["0:00"], skipped: [], error: null });
    t.status = "running";
    render();
    const timer = setInterval(() => {
      e.stage += 1;
      e.times.push(`0:${String(e.stage * 3).padStart(2, "0")}`);
      if (e.stage >= EDITOR_STAGES.length - 1) {
        e.status = "done";
        t.metrics[e.key] = t.metrics[e.key] || { avg: 12.2, sd: 5.9, short: 0.28, long: 0.03, spp: 4.7, density: 0.52, rare: 0.055, words: t.words, changed: 0.41 };
        if (t.editors.every((x) => x.status !== "running")) t.status = "done";
        clearInterval(timer);
      }
      render();
    }, 1200);
  }
  $("d-close").addEventListener("click", () => $("details").close());
  $("details").addEventListener("click", (ev) => { if (ev.target === $("details")) $("details").close(); });

  $("search").addEventListener("input", render);

  $("new-text").addEventListener("input", () => { $("new-count").textContent = `${words($("new-text").value)} words`; });

  // New task: added to the top and walked through the stages on a timer, to show the flow.
  $("new-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (!isUnlimited()) {
      if (credits.left <= 0) return;
      credits.left -= 1;
    }
    renderCredits();
    const text = $("new-text").value;
    const n = words(text);
    const id = `t${Date.now()}`;
    const task = {
      id, title: $("new-title").value.trim() || text.trim().split(/\s+/).slice(0, 6).join(" ") + "…",
      created: Date.now(), words: n, status: "running", stage: 0, original: text,
      editors: EDITORS.map((e) => ({ ...e, status: "running", stage: 0, times: ["0:00"] })),
      feedback: {}, credited: false,
      metrics: {
        original: { avg: 9.5, sd: 6.0, short: 0.5, long: 0.03, spp: 1.5, density: 0.55, rare: 0.035, words: n, changed: 0 },
        target: { avg: 12.4, sd: 5.9, short: 0.26, long: 0.03, spp: 5.2, density: 0.52, rare: 0.095 },
      },
    };
    tasks.unshift(task);
    ev.target.reset();
    $("new-count").textContent = "0 words";
    render();

    let tick = 0;
    const timer = setInterval(() => {
      tick += 1;
      task.stage = Math.min(tick, 2);
      if (tick >= 1) task.genre = "Personal narrative";
      task.editors.forEach((e, i) => {
        if (e.status !== "running" || tick < 2 + i) return;
        e.stage += 1;
        e.times.push(`0:${String(tick * 3).padStart(2, "0")}`);
        if (e.stage >= 5) {
          e.status = "done";
          task.metrics[e.key] = i === 0
            ? { avg: 11.8, sd: 6.2, short: 0.33, long: 0.03, spp: 4.1, density: 0.53, rare: 0.05, words: Math.round(n * 0.99), changed: 0.36 }
            : { avg: 12.3, sd: 5.8, short: 0.28, long: 0.04, spp: 4.9, density: 0.52, rare: 0.06, words: Math.round(n * 1.02), changed: 0.44 };
        }
      });
      if (task.editors.every((e) => e.status !== "running")) {
        task.stage = 4;
        task.status = "done";
        clearInterval(timer);
      } else if (task.editors.some((e) => e.stage >= 4)) {
        task.stage = 3;
      }
      render();
      if ($("details").open && $("d-title").textContent === task.title) openDetails(task.id);
    }, 1500);
  });

  // Donate dialog (mock: no payment).
  function amount() { return Math.max(0, Math.floor(Number($("g-amount").value) || 0)); }

  function renderDonate() {
    const a = amount();
    const unlimited = a >= UNLIMITED_FROM;
    $("tier-seats").classList.toggle("active", a > 0 && !unlimited);
    $("tier-unlimited").classList.toggle("active", unlimited);
    $("g-result").textContent = a <= 0 ? "Enter an amount of at least $1."
      : unlimited ? `$${a}: no seat limit and no feedback needed for one month.`
      : `$${a}: you get 10 seats.`;
    $("g-submit").disabled = a <= 0;
    $("g-submit").textContent = a > 0 ? `Donate $${a}` : "Donate";
  }

  document.addEventListener("click", (ev) => {
    if (ev.target.closest("#open-donate")) { renderDonate(); $("donate").showModal(); }
  });
  $("g-amounts").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-amount]");
    if (b) { $("g-amount").value = b.dataset.amount; renderDonate(); }
  });
  $("g-amount").addEventListener("input", renderDonate);
  $("g-submit").addEventListener("click", () => {
    const a = amount();
    if (a <= 0) return;
    if (a >= UNLIMITED_FROM) {
      const until = new Date();
      until.setMonth(until.getMonth() + 1);
      credits.unlimitedUntil = until.getTime();
    } else {
      credits.left = CREDITS_TOTAL;
    }
    $("donate").close();
    renderCredits();
    render();
  });
  $("g-close").addEventListener("click", () => $("donate").close());
  $("donate").addEventListener("click", (ev) => { if (ev.target === $("donate")) $("donate").close(); });

  renderCredits();
  render();
})();
