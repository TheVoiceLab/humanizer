// System page (admins only). Served by the guarded /admin.js route, not the public static folder.
(() => {
  const $ = (id) => document.getElementById(id);
  const fmt = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "-");

  async function api(path, options = {}) {
    const res = await fetch(path, { credentials: "same-origin", ...options });
    if (res.status === 401) { location.href = "/login?next=/admin"; throw new Error("Please sign in again."); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Something went wrong (${res.status}).`);
    return data;
  }

  function msg(text, error = false) {
    const box = $("r-msg");
    box.textContent = text;
    box.classList.toggle("error", error);
    box.hidden = !text;
  }

  // Engines connect (+1) and disconnect (-1) themselves; the admin can only reset a stale count to 0.
  const resetBtn = $("r-engine-reset");

  function paintEngine(engine) {
    const count = Number(engine.engines) || 0;
    const label = document.createElement("span");
    label.className = `eng ${count > 0 ? "on" : "off"}`;
    label.textContent = String(count);
    $("r-engine").replaceChildren(label);
    $("r-engine-changed").textContent = engine.updatedAt
      ? `${fmt(engine.updatedAt)}${engine.updatedBy ? ` by ${engine.updatedBy}` : ""}`
      : "Never";
    resetBtn.textContent = "Reset to 0";
    resetBtn.disabled = count === 0;
  }

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  // Copy button for a text box. Falls back to select + execCommand where the Clipboard API is blocked.
  function copyButton(box) {
    const button = el("button", "button secondary small", "Copy");
    button.type = "button";
    let timer = null;
    button.addEventListener("click", async () => {
      let ok = false;
      try {
        await navigator.clipboard.writeText(box.value);
        ok = true;
      } catch {
        box.select();
        ok = document.execCommand("copy");
        box.setSelectionRange(0, 0);
      }
      button.textContent = ok ? "Copied" : "Copy failed";
      clearTimeout(timer);
      timer = setTimeout(() => { button.textContent = "Copy"; }, 1500);
    });
    return button;
  }

  let pendingTotal = 0;
  function setCount(n) {
    pendingTotal = n;
    $("r-count").textContent = n ? String(n) : "";
    $("r-empty").hidden = n > 0;
  }

  // Unfolded body: the user's input (read-only) and the result box with Save.
  async function loadBody(body, item, li) {
    body.replaceChildren(el("p", "hint", "Loading…"));
    let detail;
    try {
      detail = await api(`/api/admin/reconstructor/requests/${encodeURIComponent(item.id)}`);
    } catch (e) {
      body.replaceChildren(el("p", "job-error", e.message));
      return;
    }
    const inputWrap = el("div", "fold-block");
    const inputHead = el("div", "fold-head");
    inputHead.append(el("span", "", `User input · ${item.words.toLocaleString()} words`));
    const input = el("textarea");
    input.readOnly = true;
    input.value = detail.input || "";
    if (input.value) inputHead.append(copyButton(input));
    inputWrap.append(inputHead, input);

    const resultWrap = el("div", "fold-block");
    const resultHead = el("div", "fold-head");
    resultHead.append(el("span", "", "Result"));
    const result = el("textarea");
    result.value = detail.result || "";
    result.placeholder = "Write or paste the reconstructed text…";
    resultWrap.append(resultHead, result);

    const note = el("p", "form-msg");
    note.hidden = true;
    const save = el("button", "button", "Save result and mark done");
    save.type = "button";
    save.addEventListener("click", async () => {
      if (!result.value.trim()) {
        note.textContent = "Write the result before saving.";
        note.classList.add("error");
        note.hidden = false;
        return;
      }
      save.disabled = true;
      save.textContent = "Saving…";
      note.hidden = true;
      try {
        await api(`/api/admin/reconstructor/requests/${encodeURIComponent(item.id)}/result`, {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ result: result.value }),
        });
        li.remove(); // done, so it's no longer pending
        setCount(Math.max(0, pendingTotal - 1));
        msg(`Saved "${item.title || "Untitled request"}". The user can see the result now.`);
      } catch (e) {
        note.textContent = e.message;
        note.classList.add("error");
        note.hidden = false;
        save.disabled = false;
        save.textContent = "Save result and mark done";
      }
    });
    const actions = el("div", "form-actions");
    actions.append(save);
    body.replaceChildren(inputWrap, resultWrap, note, actions);
  }

  function paintPending(items, total) {
    const list = $("r-list");
    list.replaceChildren();
    setCount(total);
    for (const item of items) {
      const li = el("li", "job");
      const fold = el("details", "job-fold");
      const summary = el("summary");
      const top = el("div", "job-top");
      const badge = el("span", `status ${item.status}`, item.status);
      top.append(el("span", "job-title", item.title || "Untitled request"), badge);
      const meta = el("div", "job-meta",
        `${item.userId} · ${item.words.toLocaleString()} words · created ${fmt(item.createdAt)}`
        + (item.updatedAt ? ` · updated ${fmt(item.updatedAt)}` : ""));
      summary.append(top, meta);
      const body = el("div", "fold-body");
      fold.append(summary, body);
      let loaded = false;
      fold.addEventListener("toggle", () => {
        if (fold.open && !loaded) { loaded = true; loadBody(body, item, li); }
      });
      li.append(fold);
      list.append(li);
    }
    if (total > items.length) msg(`Showing the oldest ${items.length} of ${total} pending requests.`);
  }

  async function load() {
    $("r-refresh").disabled = true;
    msg("");
    try {
      const data = await api("/api/admin/reconstructor");
      paintEngine(data.engine);
      paintPending(data.items, data.total);
    } catch (e) {
      msg(e.message, true);
    } finally {
      $("r-refresh").disabled = false;
    }
  }

  resetBtn.addEventListener("click", async () => {
    if (!confirm("Set the number of Reconstructor engines to 0? Only do this if no engine is really running.")) return;
    resetBtn.disabled = true;
    resetBtn.textContent = "Resetting…";
    msg("");
    try {
      const engine = await api("/api/admin/reconstructor/engine/reset", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      paintEngine(engine);
      msg("Number of Reconstructor engines reset to 0.");
    } catch (e) {
      msg(e.message, true);
      resetBtn.disabled = false;
      resetBtn.textContent = "Reset to 0";
    }
  });

  $("r-refresh").addEventListener("click", load);
  load();
})();
