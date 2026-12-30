(() => {
  const $ = (id) => document.getElementById(id);
  const words = (t) => (t.trim() ? t.trim().split(/\s+/).length : 0);
  const BATCH = new Set(["reconstructor", "evaluator"]);
  const TOOLS = ["reconstructor", "stylizer", "descriptioner", "evaluator", "earn-credit"];
  const RESULT_TITLES = { stylizer: "Stylized text", descriptioner: "Description", "earn-credit": "Credit-back review" };
  const BATCH_LABELS = { reconstructor: "Reconstructor", evaluator: "Evaluator" };

  let current = "reconstructor";
  let batchOnline = null; // null until the first status check
  let engines = null;     // {reconstructor: true|false, evaluator: ...}
  let nextBatch = null;   // ISO time of the next scheduled batch
  let stats = null;       // {reconstructor: {completed, pending}, evaluator: {...}}
  let jobs = [];          // Evaluator requests (local queue)
  // Reconstructor requests (Azure SQL): paged summaries; results are fetched when opened.
  // status: "" (all), "queued" (queued or processing) or "completed" (done).
  const recon = { items: [], next: null, total: 0, loaded: false, error: "", q: "", status: "", seq: 0 };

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

  // ---- credits and Stripe checkout ----
  const creditDialog = $("credit-dialog");
  const creditMsg = $("credit-msg");
  const creditBalance = $("credit-balance");
  function showCreditMessage(text, error = false) {
    if (!creditMsg) return;
    creditMsg.textContent = text;
    creditMsg.classList.toggle("error", error);
    creditMsg.hidden = !text;
  }
  async function refreshCredits() {
    try {
      const data = await api("/api/credits");
      if (typeof data.balance === "number") creditBalance.textContent = data.balance.toLocaleString();
    } catch {
      if (creditBalance) creditBalance.textContent = "—";
    }
  }
  $("credit-buy")?.addEventListener("click", () => {
    showCreditMessage("");
    creditDialog.showModal();
  });
  $("credit-dialog-close")?.addEventListener("click", () => creditDialog.close());
  for (const packageButton of document.querySelectorAll(".credit-package")) {
    packageButton.addEventListener("click", async () => {
      const amountCents = Number(packageButton.dataset.amountCents);
      packageButton.disabled = true;
      showCreditMessage("Opening secure checkout…");
      try {
        // Only the package amount is sent; the server decides how many credits it buys.
        const data = await postJSON("/api/credits/checkout", { amountCents });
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
    if (!box) return;
    $("credit-notice-text").textContent = text;
    box.classList.toggle("error", kind === "error");
    box.classList.toggle("ok", kind === "ok");
    box.hidden = !text;
  }
  $("credit-notice-close")?.addEventListener("click", () => { $("credit-notice").hidden = true; });
  async function handleCheckoutReturn() {
    const params = new URLSearchParams(location.search);
    const outcome = params.get("credits");
    if (!outcome) return;
    const sessionId = params.get("session_id");
    history.replaceState(null, "", location.pathname + location.hash); // don't re-run on refresh
    if (outcome === "cancelled") {
      creditNotice("Checkout was cancelled. You weren't charged.", "info");
      return;
    }
    if (outcome !== "success" || !sessionId) return;
    creditNotice("Confirming your payment…", "info");
    for (let attempt = 0; attempt < 5; attempt++) {
      try {
        const r = await postJSON("/api/credits/confirm", { sessionId });
        if (typeof r.balance === "number") creditBalance.textContent = r.balance.toLocaleString();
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

  // Tool form messages. Finished messages get a × to dismiss them; "working" ones don't.
  function message(form, text, isError, working = false) {
    const box = form.querySelector(".form-msg");
    box.replaceChildren();
    box.classList.toggle("error", !!isError);
    box.classList.toggle("working", working);
    box.classList.add("dismissible");
    box.hidden = !text;
    if (!text) return;
    const span = document.createElement("span");
    span.textContent = text;
    box.append(span);
    if (working) return;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "notice-close";
    close.setAttribute("aria-label", "Dismiss message");
    close.title = "Dismiss";
    close.textContent = "×";
    close.addEventListener("click", () => { box.hidden = true; });
    box.append(close);
  }

  // ---- sliding highlight behind the selected tab ----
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

  // ---- tool switching ----
  function select(tool, focus = false) {
    if (!TOOLS.includes(tool)) tool = "reconstructor";
    current = tool;
    for (const card of document.querySelectorAll(".tool-tab")) {
      const on = card.dataset.tool === tool;
      card.setAttribute("aria-selected", String(on));
      card.tabIndex = on ? 0 : -1;
      if (on && focus) card.focus();
      if (on && card.parentElement.scrollWidth > card.parentElement.clientWidth) card.scrollIntoView({ block: "nearest", inline: "center" });
    }
    for (const form of document.querySelectorAll(".tool-form")) form.hidden = form.dataset.tool !== tool;
    const batch = BATCH.has(tool);
    const review = tool === "earn-credit";
    $("side-batch").hidden = !batch;
    $("side-instant").hidden = batch || review;
    if (batch) {
      $("requests-title").textContent = `Your ${BATCH_LABELS[tool]} requests`;
      renderJobs();
    } else {
      $("result-title").textContent = RESULT_TITLES[tool];
      $("result").value = "";
    }
    placeIndicator();
    history.replaceState(null, "", `#${tool}`);
  }

  for (const card of document.querySelectorAll(".tool-tab")) {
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

  // Reconstructor: how many engines (workers) are connected right now, refreshed every 30 s.
  function paintEngineCount(count) {
    const box = $("r-engines");
    if (!box) return;
    const label = document.createElement("span");
    if (typeof count !== "number") {
      label.className = "eng";
      label.textContent = "Engines connected: unknown";
    } else {
      label.className = `eng ${count > 0 ? "on" : "off"}`;
      label.textContent = `Engines connected: ${count}`;
    }
    const note = document.createElement("span");
    note.className = "engine-note";
    note.textContent = typeof count !== "number" ? ""
      : count > 0 ? "Your request is processed as soon as it reaches the front of the queue." : "";
    box.replaceChildren(label, note);
  }

  // Each batch tool has its own engine switch; fall back to the shared flag if the server didn't say.
  const engineFor = (tool) => (engines && tool in engines ? engines[tool] : batchOnline);

  function paintService() {
    for (const note of document.querySelectorAll("[data-batch-note]")) {
      const on = engineFor(note.closest("[data-tool]")?.dataset.tool);
      note.classList.toggle("online", on === true);
      note.classList.toggle("offline", on === false);
      note.textContent =
        on === null ? ""
        : on ? "The engine is on, so your request is processed as soon as it reaches the front of the queue."
        : "The engine is off right now. You can still submit: your request waits in the queue and is processed in the next batch, within 24 hours.";
    }
    for (const panel of document.querySelectorAll("[data-status-panel]")) {
      const on = engineFor(panel.dataset.statusPanel);
      const engine = panel.querySelector('[data-field="engine"]');
      engine.replaceChildren();
      const label = document.createElement("span");
      label.className = `eng ${on === true ? "on" : on === false ? "off" : ""}`;
      label.textContent = on === null ? "Checking..." : on ? "On" : "Off";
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
      engines = s.engines || null;
      paintEngineCount(s.engineCounts ? s.engineCounts.reconstructor : undefined);
      nextBatch = s.nextBatch;
      stats = s.stats;
    } catch { /* keep the last known values */ }
    paintService();
  }

  // ---- batch requests list ----
  function renderJobs() {
    const list = $("jobs");
    list.replaceChildren();
    const isRecon = current === "reconstructor";
    const mine = isRecon ? recon.items : jobs.filter((j) => j.tool === current);
    const total = isRecon ? recon.total : mine.length;
    $("requests-count").textContent = total ? `${total}` : "";
    $("requests-empty").hidden = mine.length > 0 || (isRecon && (!recon.loaded || !!recon.error));
    const which = { queued: "queued ", processing: "processing ", completed: "completed " }[recon.status] || "";
    $("requests-empty").textContent = isRecon && recon.q
      ? `No ${which}requests with "${recon.q}" in the title.`
      : isRecon && recon.status
        ? `No ${which}requests.`
        : "No requests yet. Submit one and it shows up here.";
    // Filter and search show once there is something to narrow, and stay while either is active.
    $("jobs-search-wrap").hidden = !(isRecon && (recon.q || recon.status || recon.total > 0));
    for (const chip of document.querySelectorAll(".filter-chip")) {
      chip.setAttribute("aria-pressed", String(chip.dataset.status === recon.status));
    }
    $("jobs-more").hidden = !(isRecon && recon.next);
    $("jobs-error").hidden = !(isRecon && recon.error);
    $("jobs-error").textContent = isRecon ? recon.error : "";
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
      // Created and last updated (equal until the status first changes).
      meta.textContent = `${job.words} words · created ${fmt(job.createdAt)}`
        + (job.updatedAt ? ` · updated ${fmt(job.updatedAt)}` : "");
      if (job.tool === "reconstructor") {
        li.append(reconFold(job, top, meta));
        list.append(li);
        continue;
      }
      li.append(top, meta);

      if (job.status === "failed" && job.error) {
        const err = document.createElement("p");
        err.className = "job-error";
        err.textContent = job.error;
        li.append(err);
      }
      if (job.status === "done" && (job.tool === "reconstructor" || job.result)) {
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

  // A Reconstructor request unfolds to show the input and the output. Texts are fetched on first unfold.
  const reconOpen = new Set();     // ids unfolded, kept across re-renders
  const reconDetail = new Map();   // id -> {input, result}

  function textBlock(label, value, placeholder) {
    const wrap = document.createElement("div");
    wrap.className = "fold-block";
    const head = document.createElement("div");
    head.className = "fold-head";
    const name = document.createElement("span");
    name.textContent = label;
    head.append(name);
    const box = document.createElement("textarea");
    box.readOnly = true;
    box.value = value || "";
    box.placeholder = placeholder || "";
    if (value) {
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "button secondary small";
      copy.textContent = "Copy";
      bindCopy(copy, () => box);
      head.append(copy);
    }
    wrap.append(head, box);
    return wrap;
  }

  function fillFold(body, job, detail) {
    body.replaceChildren();
    if (job.status === "failed" && job.error) {
      const err = document.createElement("p");
      err.className = "job-error";
      err.textContent = job.error;
      body.append(err);
    }
    const waiting = job.status === "queued" || job.status === "processing";
    body.append(
      textBlock("Your input", detail.input),
      textBlock("Output", detail.result, waiting ? "Not ready yet. The output appears here when it's done." : "No output."),
    );
  }

  async function loadFold(body, job) {
    let detail = reconDetail.get(job.id);
    if (!detail) {
      body.replaceChildren(Object.assign(document.createElement("p"), { className: "hint", textContent: "Loading…" }));
      try {
        detail = await api(`/api/reconstructor/requests/${encodeURIComponent(job.id)}`);
        reconDetail.set(job.id, detail);
      } catch (e) {
        body.replaceChildren(Object.assign(document.createElement("p"), { className: "job-error", textContent: e.message }));
        return;
      }
    }
    fillFold(body, job, detail);
  }

  function reconFold(job, top, meta) {
    const fold = document.createElement("details");
    fold.className = "job-fold";
    const summary = document.createElement("summary");
    summary.append(top, meta);
    const body = document.createElement("div");
    body.className = "fold-body";
    fold.append(summary, body);
    fold.addEventListener("toggle", () => {
      if (fold.open) { reconOpen.add(job.id); loadFold(body, job); } else reconOpen.delete(job.id);
    });
    if (reconOpen.has(job.id)) { fold.open = true; }
    return fold;
  }

  async function loadRecon(more = false) {
    const button = $("jobs-more");
    button.disabled = true;
    const ticket = ++recon.seq; // a newer search makes this response stale
    const params = new URLSearchParams();
    if (more && recon.next) params.set("before", recon.next);
    if (recon.q) params.set("q", recon.q);
    if (recon.status) params.set("status", recon.status);
    try {
      const query = params.toString();
      const page = await api(`/api/reconstructor/requests${query ? `?${query}` : ""}`);
      if (ticket !== recon.seq) return;
      recon.items = more ? [...recon.items, ...page.items] : page.items;
      recon.next = page.next;
      if (typeof page.total === "number") recon.total = page.total; // Load more pages don't count
      recon.loaded = true;
      recon.error = "";
    } catch (e) {
      if (ticket !== recon.seq) return;
      recon.error = e.message;
    } finally {
      if (ticket === recon.seq) button.disabled = false;
    }
    if (current === "reconstructor") renderJobs();
  }
  $("jobs-more").addEventListener("click", () => loadRecon(true));

  for (const chip of document.querySelectorAll(".filter-chip")) {
    chip.addEventListener("click", () => {
      if (chip.dataset.status === recon.status) return;
      recon.status = chip.dataset.status;
      $("jobs-scroll").scrollTop = 0;
      renderJobs(); // move the highlight right away; the list follows when it loads
      loadRecon();
    });
  }

  let searchTimer = null;
  $("jobs-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      const typed = e.target.value.trim();
      const q = typed.length >= 2 ? typed : ""; // 1 character: show the full list, no search query
      if (q === recon.q) return;
      recon.q = q;
      $("jobs-scroll").scrollTop = 0;
      loadRecon();
    }, 300);
  });

  // Only unfinished requests are polled; finished ones never change.
  async function pollRecon() {
    if (!recon.loaded) return loadRecon();
    const open = recon.items.filter((j) => j.status === "queued" || j.status === "processing").map((j) => j.id);
    if (!open.length) return;
    let fresh;
    try { fresh = await api(`/api/reconstructor/requests/status?ids=${open.join(",")}`); } catch { return; }
    const byId = new Map(fresh.map((j) => [j.id, j]));
    let changed = false;
    recon.items = recon.items.map((j) => {
      const f = byId.get(j.id);
      if (!f || f.status === j.status) return j;
      changed = true;
      reconDetail.delete(j.id); // the output may be there now
      return f;
    });
    // With a status filter on, a request that changed may now belong in another view: reload.
    if (changed && recon.status) return loadRecon();
    if (changed && current === "reconstructor") renderJobs();
  }

  async function refreshJobs() {
    pollRecon();
    try { jobs = await api("/api/jobs?tool=evaluator"); } catch { return; }
    if (current === "evaluator") renderJobs();
  }

  async function openResult(job) {
    $("job-dialog-title").textContent = job.title || (job.tool === "evaluator" ? "Craft improvement report" : "Reconstructed text");
    $("job-dialog-meta").textContent = `${BATCH_LABELS[job.tool]} · sent ${fmt(job.createdAt)}`;
    const box = $("job-dialog-text");
    if (job.tool !== "reconstructor") {
      box.value = job.result;
      $("job-dialog").showModal();
      return;
    }
    box.value = "Loading…";
    $("job-dialog").showModal();
    try {
      const detail = await api(`/api/reconstructor/requests/${encodeURIComponent(job.id)}`);
      box.value = detail.result || "";
    } catch (e) {
      box.value = e.message;
    }
  }
  $("job-dialog-close").addEventListener("click", () => $("job-dialog").close());

  // ---- Earn Credit review submission ----
  $("earn-credit-submit")?.addEventListener("click", async () => {
    const screenshot = $("detector-result").files[0];
    const box = $("earn-credit-msg");
    const button = $("earn-credit-submit");
    const show = (text, error = false) => {
      box.textContent = text;
      box.classList.toggle("error", error);
      box.hidden = !text;
    };
    if (!screenshot) {
      show("Upload the AI detector screenshot before submitting.", true);
      return;
    }
    button.disabled = true;
    show("Submitting your screenshots for review…");
    const body = new FormData();
    body.append("screenshot", screenshot);
    try {
      const res = await fetch("/api/credits/refund-request", { method: "POST", credentials: "same-origin", body });
      const data = await res.json().catch(() => ({}));
      if (res.status === 401) { location.href = "/login?next=/app.html"; return; }
      if (!res.ok) throw new Error(data.detail || "We could not submit the review request.");
      show("Submitted. We will review the screenshots and refund the credit if the request qualifies.");
      $("detector-result").value = "";
    } catch (e) {
      show(e.message, true);
    } finally {
      button.disabled = false;
    }
  });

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

  async function submit(form, work, busyLabel = "Working…", busyText = "Working on it…") {
    const button = form.querySelector('button[type="submit"]');
    const label = button.textContent;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    button.textContent = busyLabel;
    message(form, busyText, false, true);
    try { await work(); } catch (e) { message(form, e.message, true); } finally {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      button.textContent = label;
    }
  }

  // Reconstructor cost, same rule as the server: 15 cents (credits) per 1,000 words, rounded up, at least 1.
  const reconCost = (n) => (n > 0 ? Math.max(1, Math.ceil((n * 15) / 1000)) : 0);
  const paintReconCost = () => {
    const n = reconCost(words($("r-text").value));
    $("r-cost").textContent = `${n.toLocaleString()} credit${n === 1 ? "" : "s"}`;
  };
  $("r-text").addEventListener("input", paintReconCost);

  // Reconstructor: "Add to queue" saves the request as queued; the worker processes it later.
  async function queueReconstruct() {
    const form = $("panel-reconstructor");
    const button = $("queue-reconstructor");
    if (button.disabled) return; // already sending
    const text = form.querySelector('[name="text"]').value.trim();
    if (!text) {
      message(form, "Paste the text you want reconstructed.", true);
      return;
    }

    const label = button.textContent;
    button.disabled = true;
    button.setAttribute("aria-busy", "true");
    button.textContent = "Adding…";
    message(form, "Adding your request to the queue…", false, true);
    try {
      const job = await postJSON("/api/reconstructor/requests", {
        title: form.querySelector('[name="title"]').value,
        text,
      });
      if (!job || !job.id) throw new Error("The queue returned an invalid response.");
      form.reset();
      for (const c of form.querySelectorAll("[data-count-for]")) c.textContent = "0 words";
      paintReconCost();
      if (typeof job.balance === "number") creditBalance.textContent = job.balance.toLocaleString();
      if (recon.q || (recon.status && recon.status !== "queued")) {
        // Clear the search and filter so the new (queued) request is visible at the top.
        recon.q = "";
        recon.status = "";
        $("jobs-search").value = "";
        await loadRecon();
      } else {
        recon.items = [job, ...recon.items];
        recon.total += 1;
        renderJobs();
      }
      const used = typeof job.creditsCharged === "number" ? ` ${job.creditsCharged.toLocaleString()} credits used.` : "";
      message(form, (job.queuedWhileOffline
        ? "Added to the queue. The engine is off, so it will be processed in the next batch, within 24 hours."
        : "Added to the queue. It will be processed shortly.") + used, false);
    } catch (e) {
      message(form, e.message, true);
      refreshCredits(); // if adding failed, the credits were given back
    } finally {
      button.disabled = false;
      button.removeAttribute("aria-busy");
      button.textContent = label;
    }
  }

  for (const form of document.querySelectorAll(".tool-form")) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const tool = form.dataset.tool;
      const data = formData(form);

      if (tool === "reconstructor") {
        queueReconstruct();
        return;
      }

      if (BATCH.has(tool)) { // Evaluator: still queued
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
        }, "Adding…", "Adding your request to the queue…");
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
    .then((s) => {
      if (!s.signedIn) return;
      $("user-email").textContent = s.email || "";
      // Names are never asked for (they can be "unknown"), so the avatar uses the email's first letter.
      const initial = (s.email || "").charAt(0).toUpperCase();
      if (initial) $("avatar-initial").textContent = initial;
      $("admin-link").hidden = !s.isAdmin; // display only; the server checks admin on /admin itself
    })
    .catch(() => {});

  // ---- payment history ----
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
      if (!items.length) {
        status.textContent = "No purchases yet. Credits you buy will show up here.";
        return;
      }
      for (const item of items) {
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
      status.textContent = `${items.length} purchase${items.length === 1 ? "" : "s"}`;
      table.hidden = false;
    } catch (e) {
      status.textContent = e.message;
    }
  }
  $("history-close").addEventListener("click", () => historyDialog.close());

  // ---- account menu ----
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

  select(location.hash.slice(1));
  refreshStatus();
  refreshJobs();
  refreshCredits();
  handleCheckoutReturn();
  setInterval(() => { if (!document.hidden) { refreshStatus(); refreshJobs(); refreshCredits(); } }, 30000);
})();
