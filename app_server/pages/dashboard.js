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

  // ---------------------------------------------------------------------------------------
  // Tools. Each tool has its own working panel (fields) and its own task history.
  // To add a tool, add an entry here: a tab, a form and a filtered history appear automatically.
  //   key       id used in tasks and the URL (#plot)
  //   fields()  HTML for the working panel; the main text box must have id="new-text"
  //   read()    returns { title, text, options: [[label, value], ...] } from the form
  //   metrics   true if the style metrics table applies to its results
  // ---------------------------------------------------------------------------------------
  const TECHNIQUES = [
    ["Kishōtenketsu", "Four parts: introduction, development, twist, reconciliation. No central conflict needed."],
    ["Three-act structure", "Setup, confrontation, resolution."],
    ["Hero's journey", "Call to adventure, trials, transformation, return."],
    ["In medias res", "Open in the middle of the action, then fill in what came before."],
    ["Nonlinear / flashback", "Tell events out of order to build meaning."],
    ["Freytag's pyramid", "Exposition, rising action, climax, falling action, resolution."],
    ["Fichtean curve", "A run of rising crises from the very first page."],
    ["Frame story", "A story told inside another story."],
    ["Circular ending", "End where you began, but changed."],
    ["Seven-point structure", "Hook, turns, pinches, midpoint, resolution."],
  ];

  const TOOLS = [
    {
      key: "line", name: "Line Editor", icon: "✎", tagline: "Make your writing sound human",
      blurb: "Paste your draft. Our editors rewrite it so it reads naturally and vividly, keeping all of your content.",
      start: "Start task", metrics: true,
      fields: () => `
        <input id="nt-title" class="input" placeholder="Title (optional)" maxlength="120">
        <textarea id="new-text" placeholder="Paste your writing here..." required></textarea>`,
      read: () => ({ title: $("nt-title").value.trim(), text: $("new-text").value, options: [] }),
    },
    {
      key: "plot", name: "Plot Maker", icon: "⟲", tagline: "Reshape a story with a plot technique",
      blurb: "Paste your story and pick a plot technique. Our editors restructure it with that technique, keeping your characters and events.",
      start: "Start task", metrics: false,
      fields: () => `
        <input id="nt-title" class="input" placeholder="Title (optional)" maxlength="120">
        <textarea id="new-text" placeholder="Paste your story here..." required></textarea>
        <fieldset class="choices"><legend>Plot technique</legend>
          <div class="technique-grid">${TECHNIQUES.map(([name, desc], i) => `
            <label class="technique"><input type="radio" name="nt-technique" value="${esc(name)}"${i === 0 ? " checked" : ""}>
              <span><strong>${esc(name)}</strong><small>${esc(desc)}</small></span></label>`).join("")}
          </div></fieldset>`,
      read: () => ({
        title: $("nt-title").value.trim(), text: $("new-text").value,
        options: [["Technique", document.querySelector('input[name="nt-technique"]:checked').value]],
      }),
    },
    {
      key: "describe", name: "Description Generator", icon: "✦", tagline: "Turn a target or scene into vivid prose",
      blurb: "Describe a target or scene in a few words. Our editors write a vivid, human description of it.",
      start: "Generate", metrics: false,
      fields: () => `
        <textarea id="new-text" class="short" maxlength="600" required
          placeholder="A target or scene, e.g. a rainy night outside a hospital emergency room"></textarea>
        <div class="option-row">
          <label>Tone<select id="nt-tone" class="input">
            ${["Calm", "Tense", "Joyful", "Eerie", "Nostalgic", "Melancholy"].map((o) => `<option>${o}</option>`).join("")}</select></label>
          <label>Point of view<select id="nt-pov" class="input">
            ${["First person", "Third person", "Second person"].map((o) => `<option>${o}</option>`).join("")}</select></label>
          <label>Length<select id="nt-length" class="input">
            <option>Short (~100 words)</option><option selected>Medium (~250 words)</option><option>Long (~500 words)</option></select></label>
        </div>
        <fieldset class="choices"><legend>Senses to focus on</legend>
          <div class="sense-row">${["Sight", "Sound", "Smell", "Touch", "Taste"].map((s, i) => `
            <label class="sense"><input type="checkbox" name="nt-sense" value="${s}"${i < 2 ? " checked" : ""}> ${s}</label>`).join("")}
          </div></fieldset>`,
      read: () => {
        const text = $("new-text").value;
        const senses = [...document.querySelectorAll('input[name="nt-sense"]:checked')].map((c) => c.value);
        return {
          title: text.trim().replace(/\s+/g, " ").slice(0, 70) + (text.trim().length > 70 ? "…" : ""), text,
          options: [["Tone", $("nt-tone").value], ["Point of view", $("nt-pov").value],
                    ["Length", $("nt-length").value], ["Senses", senses.join(", ") || "Any"]],
        };
      },
    },
  ];
  const toolOf = (key) => TOOLS.find((t) => t.key === key) || TOOLS[0];
  let activeTool = toolOf(location.hash.slice(1)).key;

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

  // The tasks above are Line Editor tasks; these show the other tools' histories.
  tasks.forEach((t) => { t.tool = t.tool || "line"; t.options = t.options || []; });
  tasks.push(
    {
      id: "p1", tool: "plot", title: "Christmas at Laolao's", options: [["Technique", "Kishōtenketsu"]],
      created: now - 5 * 3600e3, words: 2310, status: "done", stage: 4,
      editors: [
        { ...EDITORS[0], status: "done", stage: 5, times: ["0:00", "0:04", "1:40", "1:41", "3:02", "3:03"] },
        { ...EDITORS[1], status: "done", stage: 5, times: ["0:00", "0:05", "2:10", "2:11", null, "2:12"], skipped: [3] },
      ],
      feedback: {}, credited: false, metrics: {},
    },
    {
      id: "d1", tool: "describe", title: "A rainy night outside a hospital emergency room",
      options: [["Tone", "Tense"], ["Point of view", "First person"], ["Length", "Medium (~250 words)"], ["Senses", "Sight, Sound, Smell"]],
      created: now - 60e3, words: 250, status: "running", stage: 2,
      editors: [
        { ...EDITORS[0], status: "running", stage: 2, times: ["0:00", "0:03", "0:31"] },
        { ...EDITORS[1], status: "running", stage: 4, times: ["0:00", "0:02", "0:25", "0:26", "0:40"] },
      ],
      feedback: {}, credited: false, metrics: {},
    },
  );

  // Up to 10 seats. A new user has 1 free seat. A task uses 1 seat; feedback for every editor returns it.
  const CREDITS_TOTAL = 10;
  const FREE_SEATS = 1;
  // Membership: $1.99 a month removes the seat limit and the need for feedback. Renews monthly.
  const MEMBER_PRICE = "$1.99";
  const credits = { left: FREE_SEATS, member: false }; // mock: shows what a new user starts with
  const isUnlimited = () => credits.member;

  const finished = (t) => t.editors.filter((e) => e.status === "done");
  const uploadedCount = (t) => finished(t).filter((e) => t.feedback[e.key]).length;

  function renderCredits() {
    if (isUnlimited()) {
      const when = billing.endsOn ? `Your membership ends on ${esc(billing.endsOn)}.`
        : billing.renewsOn ? `Renews on ${esc(billing.renewsOn)}.` : `${MEMBER_PRICE}/month, cancel anytime.`;
      $("credits").innerHTML = `<div class="unlimited"><strong>You're a member.</strong>
        No seat limit and no feedback needed. ${when}</div>
        ${billing.live ? '<div class="seat-actions"><button class="button small secondary" type="button" id="manage-membership">Manage or cancel membership</button></div>' : ""}`;
      $("start").disabled = false;
      $("start").textContent = toolOf(activeTool).start;
      return;
    }
    $("credits").innerHTML = `<span><strong>${credits.left}</strong> out of ${CREDITS_TOTAL} seats left</span>
      <div class="credit-bar">${Array.from({ length: CREDITS_TOTAL }, (_, i) => `<span class="${i < credits.left ? "left" : ""}"></span>`).join("")}</div>
      <div class="credit-rules">
        <p>You start with one free seat. Each writing you submit uses a seat, and at least two editors work on it for you. When they finish, check each editor's draft with the GPTZero AI detector (<button class="link-button" type="button" popovertarget="detectors">see accepted detectors</button>) and upload a screenshot of the result. Once every draft has one, your seat comes back.</p>
        <p>Want more? Become a member for ${MEMBER_PRICE} a month: no seat limit and no feedback needed. Cancel anytime.</p>
      </div>
      <div class="seat-actions">
        <button class="button small secondary" type="button" id="open-membership">Become a member, ${MEMBER_PRICE}/month</button>
      </div>`;
    $("start").disabled = credits.left <= 0;
    $("start").textContent = credits.left > 0 ? toolOf(activeTool).start : "No seats left";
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

  // Tabs and the working panel for the active tool.
  function renderTools() {
    $("tools").innerHTML = TOOLS.map((tool) => {
      const running = tasks.filter((t) => t.tool === tool.key && t.status === "running").length;
      const selected = tool.key === activeTool;
      return `<button class="tool-tab" role="tab" type="button" data-tool="${tool.key}" aria-selected="${selected}">
        <span class="tool-icon" aria-hidden="true">${tool.icon}</span>
        <span class="tool-text"><strong>${esc(tool.name)}</strong><small>${esc(tool.tagline)}</small></span>
        ${running ? `<span class="tool-badge" title="${running} running">${running}</span>` : ""}
      </button>`;
    }).join("");
  }

  function renderPanel() {
    const tool = toolOf(activeTool);
    $("tool-title").textContent = `New ${tool.name} task`;
    $("tool-blurb").textContent = tool.blurb;
    $("tool-fields").innerHTML = tool.fields();
    $("history-title").textContent = `${tool.name} history`;
    $("new-count").textContent = "0 words";
    renderCredits();
  }

  function selectTool(key) {
    activeTool = toolOf(key).key;
    history.replaceState(null, "", `#${activeTool}`);
    $("search").value = "";
    renderTools();
    renderPanel();
    render();
  }

  $("tools").addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-tool]");
    if (b) selectTool(b.dataset.tool);
  });

  function render() {
    renderTools();
    const query = $("search").value.trim();
    const mine = tasks.filter((t) => t.tool === activeTool);
    const shown = mine.filter((t) => titleMatches(t.title, query));
    $("task-count").textContent = query
      ? `${shown.length} of ${mine.length}`
      : `${mine.length} task${mine.length === 1 ? "" : "s"}`;
    if (!shown.length) {
      $("tasks").innerHTML = `<p class="empty">${query ? "No task titles match your search."
        : `No ${esc(toolOf(activeTool).name)} tasks yet. Start one on the left.`}</p>`;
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
        ${t.options.length ? `<div class="task-options">${t.options.map(([k, v]) =>
          `<span class="opt-chip"><span>${esc(k)}</span> ${esc(v)}</span>`).join("")}</div>` : ""}
        <div class="editor-progress">${t.editors.map((e) => editorRow(e, t)).join("")}</div>
        <div class="task-actions">
          ${action}
          <span class="spacer"></span>
          <button class="button small secondary" data-details="${t.id}">${toolOf(t.tool).metrics
            ? "Writing characteristics &amp; editor progress" : "Task details &amp; editor progress"}</button>
        </div>
      </article>`;
    }).join("");
  }

  function openDetails(id) {
    const t = tasks.find((x) => x.id === id);
    const tool = toolOf(t.tool);
    $("d-title").textContent = t.title;
    $("d-meta").textContent = `${tool.name} · ${tool.metrics ? `${t.genre || "Genre pending"} · ` : ""}${t.words.toLocaleString()} words · started ${ago(t.created)}`;

    $("d-request-section").hidden = !t.options.length;
    $("d-request").innerHTML = `<div class="features">${t.options.map(([k, v]) =>
      `<div class="feature"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("")}</div>`;
    $("d-features-section").hidden = !tool.metrics;
    $("d-metrics-section").hidden = !tool.metrics;
    if (!tool.metrics) {
      $("d-editors").innerHTML = editorCards(t);
      $("details").showModal();
      return;
    }

    $("d-features").innerHTML = features(t);
    $("d-editors").innerHTML = editorCards(t);
    metricsTable(t);
    $("details").showModal();
  }

  function editorCards(t) {
    return t.editors.map((e) => {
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
  }

  function metricsTable(t) {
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
      status.textContent = "As a member, you don't need to send feedback. Screenshots are still welcome.";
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

  // The fields are rebuilt per tool, so listen on the form.
  $("new-form").addEventListener("input", (ev) => {
    if (ev.target.id === "new-text") $("new-count").textContent = `${words(ev.target.value)} words`;
  });

  // New task: added to the top and walked through the stages on a timer, to show the flow.
  $("new-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (!isUnlimited()) {
      if (credits.left <= 0) return;
      credits.left -= 1;
    }
    renderCredits();
    const tool = toolOf(activeTool);
    const req = tool.read();
    const text = req.text;
    const n = tool.key === "describe" ? ({ Short: 100, Medium: 250, Long: 500 }[$("nt-length").value.split(" ")[0]] || 250) : words(text);
    const id = `t${Date.now()}`;
    const task = {
      id, tool: tool.key, options: req.options,
      title: req.title || text.trim().split(/\s+/).slice(0, 6).join(" ") + "…",
      created: Date.now(), words: n, status: "running", stage: 0, original: text,
      editors: EDITORS.map((e) => ({ ...e, status: "running", stage: 0, times: ["0:00"] })),
      feedback: {}, credited: false,
      metrics: {
        original: { avg: 9.5, sd: 6.0, short: 0.5, long: 0.03, spp: 1.5, density: 0.55, rare: 0.035, words: n, changed: 0 },
        target: { avg: 12.4, sd: 5.9, short: 0.26, long: 0.03, spp: 5.2, density: 0.52, rare: 0.095 },
      },
    };
    tasks.unshift(task);
    renderPanel();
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

  // Membership. When the server has Stripe set up and the user is signed in, the buttons use
  // real Stripe Checkout and the Stripe Customer Portal; otherwise they stay a mock.
  const billing = { live: false, testMode: false, renewsOn: null, endsOn: null };

  async function loadMembership() {
    try {
      const res = await fetch("/api/membership", { credentials: "same-origin" });
      if (!res.ok) return; // 401 not signed in, 503 Stripe not set up: keep the mock
      const m = await res.json();
      Object.assign(billing, { live: true, testMode: m.testMode, renewsOn: m.renewsOn, endsOn: m.endsOn });
      credits.member = m.member;
      $("m-note").textContent = (m.testMode ? "Stripe test mode: use card 4242 4242 4242 4242." : "Payments are handled securely by Stripe.")
        + (m.mockCustomer ? ` Testing as ${m.mockCustomer}.` : "");
      if (m.mockCustomer) $("user-name").textContent = `${m.mockCustomer} (test)`;
      renderCredits();
      render();
    } catch (e) { /* offline or no server: keep the mock */ }
  }

  async function goToStripe(path, button) {
    const label = button.textContent;
    button.disabled = true;
    button.textContent = "Opening Stripe…";
    try {
      const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.url) throw new Error(data.detail || "Something went wrong. Please try again.");
      location.href = data.url;
    } catch (e) {
      alert(e.message);
      button.disabled = false;
      button.textContent = label;
    }
  }

  document.addEventListener("click", (ev) => {
    if (ev.target.closest("#open-membership")) $("membership").showModal();
    const manage = ev.target.closest("#manage-membership");
    if (manage) goToStripe("/api/membership/portal", manage);
  });
  $("m-submit").addEventListener("click", () => {
    if (billing.live) { goToStripe("/api/membership/checkout", $("m-submit")); return; }
    credits.member = true; // mock
    $("membership").close();
    renderCredits();
    render();
  });

  // Back from Stripe Checkout.
  const back = new URLSearchParams(location.search).get("membership");
  if (back) {
    history.replaceState(null, "", location.pathname + location.hash);
    if (back === "success") alert("Welcome! Your membership is active.");
  }
  loadMembership();
  $("m-close").addEventListener("click", () => $("membership").close());
  $("membership").addEventListener("click", (ev) => { if (ev.target === $("membership")) $("membership").close(); });

  renderPanel();
  render();
})();
