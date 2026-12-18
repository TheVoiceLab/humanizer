(() => {
  const $ = (id) => document.getElementById(id);
  const words = (t) => (t.trim() ? t.trim().split(/\s+/).length : 0);

  fetch("/api/session")
    .then((r) => r.json())
    .then((s) => { if (s.signedIn) $("user-name").textContent = s.firstName || ""; })
    .catch(() => {});

  for (const id of ["source", "sample"]) {
    $(id).addEventListener("input", () => {
      $(`${id}-count`).textContent = `${words($(id).value)} words`;
    });
  }

  function status(text, isError = false) {
    const box = $("status");
    box.textContent = text;
    box.className = isError ? "notice error" : "notice";
    box.hidden = !text;
  }

  $("rewrite").addEventListener("click", async () => {
    const source = $("source").value.trim();
    const sample = $("sample").value.trim();
    if (!source || !sample) {
      status("Paste both your text and a style sample.", true);
      return;
    }
    $("rewrite").disabled = true;
    status("Rewriting... this can take a minute.");
    try {
      const res = await fetch("/api/rewrite", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source, sample, model: $("model").value }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
      $("result").value = data.text || "";
      status("");
    } catch (e) {
      status(e.message, true);
    } finally {
      $("rewrite").disabled = false;
    }
  });

  $("copy").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("result").value);
    $("copy").textContent = "Copied";
    setTimeout(() => ($("copy").textContent = "Copy"), 1500);
  });
})();
