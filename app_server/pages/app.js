(() => {
  const $ = (id) => document.getElementById(id);
  const words = (t) => (t.trim() ? t.trim().split(/\s+/).length : 0);
  const BATCH = new Set(["reconstructor", "evaluator"]);
  const TOOLS = ["reconstructor", "stylizer", "descriptioner", "evaluator"];
  const RESULT_TITLES = { stylizer: "Stylized text", descriptioner: "Description" };
  const BATCH_LABELS = { reconstructor: "Reconstructor", evaluator: "Evaluator" };

  let current = "reconstructor";
  let batchOnline = null; // null until the first status check
  let nextBatch = null;   // ISO time of the next scheduled batch
  let stats = null;       // {reconstructor: {completed, pending}, evaluator: {...}}
  let jobs = [];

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
  const formData = (form) => Object.fromEntries(new FormData(form).entries());
  const fmt = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

  function message(form, text, isError) {
    const box = form.querySelector(".form-msg");
    box.textContent = text;
    box.classList.toggle("error", !!isError);
    box.hidden = !text;
  }

  // ---- tool switching ----
  function select(tool, focus = false) {
    if (!TOOLS.includes(tool)) tool = "reconstructor";
    current = tool;
    for (const card of document.querySelectorAll(".tool-card")) {
      const on = card.dataset.tool === tool;
      card.setAttribute("aria-selected", String(on));
      card.tabIndex = on ? 0 : -1;
      if (on && focus) card.focus();
    }
    for (const form of document.querySelectorAll(".tool-form")) form.hidden = form.dataset.tool !== tool;
    const batch = BATCH.has(tool);
    $("side-batch").hidden = !batch;
    $("side-instant").hidden = batch;
    if (batch) {
      $("requests-title").textContent = `Your ${BATCH_LABELS[tool]} requests`;
      renderJobs();
    } else {
      $("result-title").textContent = RESULT_TITLES[tool];
      $("result").value = "";
    }
    history.replaceState(null, "", `#${tool}`);
  }

  for (const card of document.querySelectorAll(".tool-card")) {
    card.addEventListener("click", () => select(card.dataset.tool));
    card.addEventListener("keydown", (e) => {
      const i = TOOLS.indexOf(card.dataset.tool);
      if (e.key === "ArrowRight" || e.key === "ArrowDown") { e.preventDefault(); select(TOOLS[(i + 1) % TOOLS.length], true); }
      if (e.key === "ArrowLeft" || e.key === "ArrowUp") { e.preventDefault(); select(TOOLS[(i + TOOLS.length - 1) % TOOLS.length], true); }
    });
  }

  // ---- word counters ----
  for (const el of document.querySelectorAll("[data-count-for]")) {
    const source = $(el.dataset.countFor);
    source.addEventListener("input", () => { el.textContent = `${words(source.value)} words`; });
  }

  // ---- batch service flag ----
  // "19:00 tomorrow (EST)": the next batch in the visitor's own time zone.
  function whenLabel(iso) {
    const d = new Date(iso);
    const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    const startOfDay = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
    const days = Math.round((startOfDay(d) - startOfDay(new Date())) / 86400000);
    const day = days === 0 ? "today" : days === 1 ? "tomorrow" : d.toLocaleDateString([], { weekday: "long" });
    const zone = new Intl.DateTimeFormat([], { timeZoneName: "short" }).formatToParts(d).find((p) => p.type === "timeZoneName");
    return `${time} ${day}${zone ? ` (${zone.value})` : ""}`;
  }

  function paintService() {
    for (const note of document.querySelectorAll("[data-batch-note]")) {
      note.classList.toggle("online", batchOnline === true);
      note.classList.toggle("offline", batchOnline === false);
      note.textContent =
        batchOnline === null ? ""
        : batchOnline ? "The engine is on, so your request is processed as soon as it reaches the front of the queue."
        : "The engine is off right now. You can still submit: your request waits in the queue and is processed in the next batch, within 24 hours.";
    }
    for (const panel of document.querySelectorAll("[data-status-panel]")) {
      const engine = panel.querySelector('[data-field="engine"]');
      engine.replaceChildren();
      const label = document.createElement("span");
      label.className = `eng ${batchOnline === true ? "on" : batchOnline === false ? "off" : ""}`;
      label.textContent = batchOnline === null ? "Checking..." : batchOnline ? "On" : "Off";
      engine.append(label);
      panel.querySelector('[data-field="next"]').textContent = nextBatch ? whenLabel(nextBatch) : "-";
      const mine = stats && stats[panel.dataset.statusPanel];
      panel.querySelector('[data-field="counts"]').textContent =
        mine ? `${mine.completed} completed · ${mine.pending} pending` : "-";
    }
  }

  async function refreshStatus() {
    try {
      const s = await api("/api/service-status");
      batchOnline = s.batchOnline;
      nextBatch = s.nextBatch;
      stats = s.stats;
    } catch { /* keep the last known values */ }
    paintService();
  }

  // ---- batch requests list ----
  function renderJobs() {
    const list = $("jobs");
    list.replaceChildren();
    const mine = jobs.filter((j) => j.tool === current);
    $("requests-count").textContent = mine.length ? `${mine.length}` : "";
    $("requests-empty").hidden = mine.length > 0;
    for (const job of mine) {
      const li = document.createElement("li");
      li.className = "job";

      const top = document.createElement("div");
      top.className = "job-top";
      const title = document.createElement("span");
      title.className = "job-title";
      title.textContent = job.title || "Untitled request";
      const badge = document.createElement("span");
      badge.className = `status ${job.status}`;
      badge.textContent = job.status;
      top.append(title, badge);

      const meta = document.createElement("div");
      meta.className = "job-meta";
      const waiting = job.status === "queued" || job.status === "processing";
      meta.textContent = `${job.words} words · sent ${fmt(job.createdAt)}` + (waiting ? ` · expected by ${fmt(job.expectedBy)}` : "");
      li.append(top, meta);

      if (job.status === "failed" && job.error) {
        const err = document.createElement("p");
        err.className = "job-error";
        err.textContent = job.error;
        li.append(err);
      }
      if (job.status === "done" && job.result) {
        const view = document.createElement("button");
        view.type = "button";
        view.className = "button secondary small";
        view.textContent = job.tool === "evaluator" ? "View report" : "View result";
        view.addEventListener("click", () => openResult(job));
        li.append(view);
      }
      list.append(li);
    }
  }

  async function refreshJobs() {
    try { jobs = await api("/api/jobs"); } catch { return; }
    if (BATCH.has(current)) renderJobs();
  }

  function openResult(job) {
    $("job-dialog-title").textContent = job.title || (job.tool === "evaluator" ? "Craft improvement report" : "Reconstructed text");
    $("job-dialog-meta").textContent = `${BATCH_LABELS[job.tool]} · sent ${fmt(job.createdAt)}`;
    $("job-dialog-text").value = job.result;
    $("job-dialog").showModal();
  }
  $("job-dialog-close").addEventListener("click", () => $("job-dialog").close());

  // ---- forms ----
  function bindCopy(button, source) {
    button.addEventListener("click", async () => {
      await navigator.clipboard.writeText(source().value);
      const label = button.textContent;
      button.textContent = "Copied";
      setTimeout(() => (button.textContent = label), 1500);
    });
  }
  bindCopy($("copy"), () => $("result"));
  bindCopy($("job-dialog-copy"), () => $("job-dialog-text"));

  async function submit(form, work) {
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    message(form, "", false);
    try { await work(); } catch (e) { message(form, e.message, true); } finally { button.disabled = false; }
  }

  for (const form of document.querySelectorAll(".tool-form")) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const tool = form.dataset.tool;
      const data = formData(form);

      if (BATCH.has(tool)) {
        submit(form, async () => {
          const job = await postJSON("/api/jobs", { tool, ...data });
          form.reset();
          for (const c of form.querySelectorAll("[data-count-for]")) c.textContent = "0 words";
          jobs = [job, ...jobs];
          renderJobs();
          refreshStatus(); // the pending count just went up
          message(form, job.queuedWhileOffline
            ? "Added to the queue. The engine is off, so it will be processed in the next batch, within 24 hours."
            : "Added to the queue. It will be processed shortly.", false);
        });
        return;
      }

      const path = tool === "stylizer" ? "/api/stylize" : "/api/describe";
      submit(form, async () => {
        $("result").value = "";
        const out = await postJSON(path, data);
        $("result").value = out.text || "";
      });
    });
  }

  // ---- start ----
  fetch("/api/session")
    .then((r) => r.json())
    .then((s) => { if (s.signedIn) $("user-name").textContent = s.firstName || ""; })
    .catch(() => {});

  select(location.hash.slice(1));
  refreshStatus();
  refreshJobs();
  setInterval(() => { if (!document.hidden) { refreshStatus(); refreshJobs(); } }, 30000);
})();
