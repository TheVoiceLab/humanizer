// System page (admins only): usage totals. Served by the guarded /kylermin.js route, not the public static folder.
(() => {
  const $ = (id) => document.getElementById(id);

  async function api(path) {
    const res = await fetch(path, { credentials: "same-origin" });
    if (res.status === 401) { location.href = "/login?next=/kylermin"; throw new Error("Please sign in again."); }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Something went wrong (${res.status}).`);
    return data;
  }

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  const ACTION_NAMES = {
    evaluate: "Draft evaluation", detect: "AI Detector Report", remove_traits: "AI Traits Remover",
    draft_create: "Draft created", draft_delete: "Draft deleted",
    revision_save: "Revision saved", revision_delete: "Revision deleted",
  };
  const num = (n) => Number(n || 0).toLocaleString();

  // Estimated provider cost, worked out here: words sent × US cents per word, the same rate for every engine.
  // Small amounts keep up to 4 decimals of a dollar.
  const CENTS_PER_WORD = 0.045;
  const cost = (words) => `$${((words * CENTS_PER_WORD) / 100)
    .toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;

  function fill(id, rows, columns) {
    const body = $(id);
    body.replaceChildren();
    if (!rows.length) {
      const cell = el("td", "hint", "Nothing in this period.");
      cell.colSpan = columns;
      const tr = el("tr");
      tr.append(cell);
      body.append(tr);
    }
    for (const row of rows) {
      const tr = el("tr");
      tr.append(...row.map((value) => el("td", "", value)));
      body.append(tr);
    }
  }

  // Gray out the panel that holds this Refresh button, with a spinner, while its figures load.
  function setLoading(buttonId, on) {
    const panel = $(buttonId).closest(".admin-panel");
    panel.classList.toggle("loading", on);
    panel.setAttribute("aria-busy", String(on));
  }

  // Each panel folds down to its title. The choice is remembered in this browser.
  const FOLDS = "essaydoctor.admin.folds.v1";
  let folds = {};
  try { folds = JSON.parse(localStorage.getItem(FOLDS)) || {}; } catch { /* start unfolded */ }
  for (const panel of document.querySelectorAll(".admin-panel")) {
    const title = panel.querySelector(".panel-head h3");
    const button = el("button", "admin-fold");
    button.type = "button";
    const paint = () => {
      const folded = Boolean(folds[title.id]);
      panel.classList.toggle("folded", folded);
      button.textContent = folded ? "▸" : "▾";
      button.setAttribute("aria-expanded", String(!folded));
      button.setAttribute("aria-label", `${folded ? "Unfold" : "Fold"} ${title.textContent}`);
    };
    button.addEventListener("click", () => {
      folds[title.id] = !folds[title.id];
      try { localStorage.setItem(FOLDS, JSON.stringify(folds)); } catch { /* not remembered */ }
      paint();
    });
    const wrap = el("div", "admin-title");
    title.before(wrap);
    wrap.append(button, title);
    paint();
  }

  // Each category inside Operations (Actions, engines, Foundry models, the graph) folds down to its heading too.
  const operations = $("ops-title").closest(".admin-panel");
  operations.querySelectorAll("h4").forEach((heading, i) => {
    const head = heading.closest(".graph-head") || heading;
    const content = []; // everything up to the next category
    for (let n = head.nextElementSibling; n && !n.matches("h4, .graph-head"); n = n.nextElementSibling) content.push(n);
    const menu = head.querySelector?.("select"); // the graph's row menu hides with the graph
    if (menu) content.push(menu);
    const key = `ops-category-${i}`;
    const button = el("button", "admin-fold small");
    button.type = "button";
    const paint = () => {
      const folded = Boolean(folds[key]);
      for (const node of content) node.classList.toggle("sub-folded", folded);
      button.textContent = folded ? "▸" : "▾";
      button.setAttribute("aria-expanded", String(!folded));
      button.setAttribute("aria-label", `${folded ? "Unfold" : "Fold"} ${heading.textContent}`);
    };
    button.addEventListener("click", () => {
      folds[key] = !folds[key];
      try { localStorage.setItem(FOLDS, JSON.stringify(folds)); } catch { /* not remembered */ }
      paint();
    });
    const wrap = el("div", "admin-title");
    heading.before(wrap);
    wrap.append(button, heading);
    paint();
  });

  const searched = { "u-email": "", "p-email": "" }; // the searches in effect
  // The Operations graph: one row of the tables above, chosen in the menu. It follows the panel's period and search.
  const MEASURE = { action: "Times", engine: "Words sent", model: "Input plus response tokens" };
  let graphSeq = 0;
  const itemName = (item) => {
    const [kind, ...rest] = item.split(":");
    const name = rest.join(":");
    return kind === "action" ? ACTION_NAMES[name] || name : `${name} (${kind === "engine" ? "words" : "tokens"})`;
  };
  async function loadGraph() {
    const seq = ++graphSeq;
    const menu = $("o-item");
    const chart = $("o-chart");
    chart.classList.add("loading"); // spinner over the graph while the new figures load
    chart.setAttribute("aria-busy", "true");
    try {
      const [data] = await Promise.all([
        api(`/api/kylermin/series?days=${$("u-days").value}&item=${encodeURIComponent(menu.value)}`
          + `&email=${encodeURIComponent(searched["u-email"])}`),
        new Promise((ok) => setTimeout(ok, 400)), // long enough to see, even when the answer is instant
      ]);
      if (seq !== graphSeq) return;
      const groups = { action: "Actions", engine: "Words sent to engines", model: "Foundry models" };
      menu.replaceChildren(...Object.entries(groups).map(([kind, label]) => {
        const group = el("optgroup");
        group.label = label;
        group.append(...data.items.filter((i) => i.startsWith(`${kind}:`)).map((i) => {
          const option = el("option", "", itemName(i));
          option.value = i;
          return option;
        }));
        return group;
      }).filter((g) => g.children.length));
      menu.value = data.item;
      const measure = MEASURE[data.item.split(":")[0]] || "Per period";
      $("o-unit").textContent = `${measure} per period`;
      const points = data.series.map((s) => ({ end: s.end, total: s.total, active: s.value }));
      drawChart("o-chart", points, data.days, (s) => `${num(s.active)} ${measure.toLowerCase()}, ${num(s.total)} to date`, num, true);
    } catch (e) {
      if (seq !== graphSeq) return;
      $("o-chart").replaceChildren(el("p", "job-error", e.message));
    } finally {
      if (seq === graphSeq) {
        chart.classList.remove("loading");
        chart.setAttribute("aria-busy", "false");
      }
    }
  }
  $("o-item").addEventListener("change", loadGraph);

  let usageSeq = 0;
  async function loadUsage() {
    const seq = ++usageSeq; // a newer request makes this answer stale
    const box = $("u-msg");
    box.hidden = true;
    setLoading("u-refresh", true);
    $("u-refresh").disabled = true;
    try {
      const data = await api(`/api/kylermin/usage?days=${$("u-days").value}&email=${encodeURIComponent(searched["u-email"])}`);
      if (seq !== usageSeq) return;
      fill("u-actions", data.actions.map((a) => [ACTION_NAMES[a.action] || a.action, num(a.times), num(a.failed), num(a.credits), num(a.users)]), 5);
      fill("u-engines", data.engines.map((e) => [e.engine, num(e.calls), num(e.words), num(e.credits), cost(e.words), num(e.users)]), 6);
      loadGraph();
      fill("u-models", data.models.map((m) => [m.model, ACTION_NAMES[m.action] || m.action, num(m.calls), num(m.words), num(m.inputTokens), num(m.outputTokens), num(m.credits), num(m.users)]), 8);
    } catch (e) {
      if (seq !== usageSeq) return;
      box.textContent = e.message;
      box.classList.add("error");
      box.hidden = false;
    } finally {
      if (seq === usageSeq) { $("u-refresh").disabled = false; setLoading("u-refresh", false); }
    }
  }
  // Purchases come from Cosmos, separately, so they still show when the SQL database is unavailable.
  const money = (cents) => `$${(Number(cents || 0) / 100).toFixed(2)}`;
  let purchaseSeq = 0;
  async function loadPurchases() {
    const seq = ++purchaseSeq;
    const box = $("p-msg");
    box.hidden = true;
    setLoading("p-refresh", true);
    $("p-refresh").disabled = true;
    try {
      const withTest = $("p-show-test").checked;
      const data = await api(`/api/kylermin/purchases?days=${$("p-days").value}&test=${withTest}&email=${encodeURIComponent(searched["p-email"])}`);
      if (seq !== purchaseSeq) return;
      const row = (label, t) => [label, num(t.users), num(t.payments), money(t.amountCents), money(t.netCents), num(t.credits)];
      fill("p-totals", [row($("p-days").selectedOptions[0].text, data.period), row("All time", data.allTime)], 6);
      $("p-payers-title").textContent = `Top 5 paying users · ${$("p-days").selectedOptions[0].text}`;
      fill("p-payers", data.payers.map((p) => [p.email, num(p.payments), money(p.amountCents), money(p.netCents), num(p.credits),
        p.last ? new Date(p.last).toLocaleDateString([], { dateStyle: "medium" }) : "-"]), 6);
      const tip = withTest
        ? `The tables include ${num(data.testPayments)} Stripe test payments. No real money was charged for those.`
        : `${num(data.testPayments)} Stripe test payments are left out.`;
      $("p-test").dataset.tip = tip;
      $("p-test").setAttribute("aria-label", tip);
      $("p-test").hidden = !data.testPayments;
      const dollars = data.series.map((s) => ({ end: s.end, total: s.totalCents / 100, active: s.amountCents / 100 }));
      drawChart("p-chart", dollars, data.days, (s) => `$${s.active.toFixed(2)} paid, $${s.total.toFixed(2)} to date`,
        (v) => `$${v.toLocaleString()}`, true);
    } catch (e) {
      if (seq !== purchaseSeq) return;
      box.textContent = e.message;
      box.classList.add("error");
      box.hidden = false;
    } finally {
      if (seq === purchaseSeq) { $("p-refresh").disabled = false; setLoading("p-refresh", false); }
    }
  }
  // Two lines, total and active users per period, oldest on the left. Drawn as SVG, no library.
  const UNITS = { 1: "days", 7: "weeks", 30: "30-day periods", 90: "90-day periods", 365: "years" };
  const svg = (tag, attrs = {}, text) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  // `split` gives each line its own scale: gray read on the left, red on the right.
  function drawChart(id, series, days, describe, format = num, split = false) {
    $(`${id}-title`).textContent = `Last ${series.length} ${UNITS[days] || "periods"}`;
    const W = 640, H = 120, left = 44, right = split ? 44 : 14, top = 10, bottom = 20; // room for "$10,000"
    // The top of the scale is a round even number, so the middle gridline is a whole number too.
    const topOf = (values) => {
      const peak = Math.max(1, ...values);
      const step = 10 ** Math.max(0, Math.floor(Math.log10(peak)));
      const rounded = Math.ceil(peak / step) * step;
      return rounded % 2 ? rounded + 1 : rounded;
    };
    const max = split
      ? { total: topOf(series.map((s) => s.total)), active: topOf(series.map((s) => s.active)) }
      : { total: topOf(series.flatMap((s) => [s.total, s.active])) };
    if (!split) max.active = max.total;
    const x = (i) => left + (i * (W - left - right)) / Math.max(1, series.length - 1);
    const y = (part) => top + (1 - part) * (H - top - bottom); // part: 0 at the bottom, 1 at the top
    const short = (iso) => new Date(iso).toLocaleDateString([], days === 365 ? { year: "numeric" } : { month: "numeric", day: "numeric" });
    const labelled = (i) => (series.length - 1 - i) % 4 === 0; // every fourth, counting back from the newest
    const nodes = [];
    for (const part of [0, 0.5, 1]) {
      nodes.push(svg("line", { class: "grid", x1: left, x2: W - right, y1: y(part), y2: y(part) }),
        svg("text", { class: split ? "axis total" : "axis", x: left - 6, y: y(part) + 3, "text-anchor": "end" },
          format(max.total * part)));
      if (split) {
        nodes.push(svg("text", { class: "axis active", x: W - right + 6, y: y(part) + 3 }, format(max.active * part)));
      }
    }
    for (const kind of ["total", "active"]) {
      nodes.push(svg("polyline", { class: `line ${kind}`, points: series.map((s, i) => `${x(i)},${y(s[kind] / max[kind])}`).join(" ") }));
      series.forEach((s, i) => nodes.push(svg("circle", { class: `dot ${kind}`, cx: x(i), cy: y(s[kind] / max[kind]), r: 2.8 })));
    }
    const column = (W - left - right) / Math.max(1, series.length - 1);
    series.forEach((s, i) => {
      if (labelled(i)) nodes.push(svg("text", { class: "axis", x: x(i), y: H - 6, "text-anchor": i === series.length - 1 ? "end" : "middle" }, short(s.end)));
      // An invisible strip per period: hovering it shows that period's figures.
      const hit = svg("rect", { class: "hit", x: x(i) - column / 2, y: top, width: column, height: H - top - bottom });
      hit.append(svg("title", {}, `Period ending ${new Date(s.end).toLocaleDateString()}: ${describe(s)}`));
      nodes.push(hit);
    });
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}` });
    chart.append(...nodes);
    const last = series[series.length - 1];
    $(id).setAttribute("aria-label", `Latest period: ${describe(last)}`);
    $(id).replaceChildren(chart);
  }

  let userSeq = 0;
  async function loadUsers() {
    const seq = ++userSeq;
    const box = $("s-msg");
    box.hidden = true;
    setLoading("s-refresh", true);
    $("s-refresh").disabled = true;
    try {
      const data = await api(`/api/kylermin/users?days=${$("s-days").value}`);
      if (seq !== userSeq) return;
      $("s-total").textContent = num(data.total);
      fill("s-rows", [[$("s-days").selectedOptions[0].text, num(data.new), num(data.active)]], 3);
      const counts = data.series.map((s) => ({ end: s.end, total: s.new, active: s.active }));
      drawChart("s-chart", counts, data.days, (s) => `${s.total} new users, ${s.active} active`, num, true);
      if (!data.activityIncluded) {
        box.textContent = "The activity log isn't reachable, so active users counts sign-ins only.";
        box.classList.add("error");
        box.hidden = false;
      }
    } catch (e) {
      if (seq !== userSeq) return;
      box.textContent = e.message;
      box.classList.add("error");
      box.hidden = false;
    } finally {
      if (seq === userSeq) { $("s-refresh").disabled = false; setLoading("s-refresh", false); }
    }
  }
  $("s-days").addEventListener("change", loadUsers);
  $("s-refresh").addEventListener("click", loadUsers);
  loadUsers();

  // Each panel has its own period.
  $("u-days").addEventListener("change", loadUsage);
  $("u-refresh").addEventListener("click", loadUsage);
  $("p-days").addEventListener("change", loadPurchases);
  $("p-refresh").addEventListener("click", loadPurchases);
  $("p-show-test").addEventListener("change", loadPurchases);
  // The search runs only on Go (or Enter). Period and Refresh keep using the last search that was run.
  for (const [id, load] of [["u-email", loadUsage], ["p-email", loadPurchases]]) {
    $(`${id}-form`).addEventListener("submit", async (e) => {
      e.preventDefault();
      const email = $(id).value.trim();
      const box = $(id === "u-email" ? "u-msg" : "p-msg");
      const showError = (text) => {
        box.textContent = text;
        box.classList.add("error");
        box.hidden = false;
      };
      if (email) {
        let found;
        try {
          ({ found } = await api(`/api/kylermin/find-email?email=${encodeURIComponent(email)}`));
        } catch (err) {
          showError(err.message);
          return;
        }
        if (!found) {
          // No such account: clear the box and show everyone again, with the reason above the tables.
          $(id).value = "";
          searched[id] = "";
          load(); // hides the old message first, so the error is set after it
          showError(`No user found with an email matching "${email}".`);
          $(id).focus();
          return;
        }
      }
      searched[id] = email;
      load();
    });
  }
  loadUsage();
  loadPurchases();
})();
