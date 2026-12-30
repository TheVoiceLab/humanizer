(async () => {
  const params = new URLSearchParams(location.search);
  const next = params.get("next") || "/workspace.html";
  const error = params.get("error");
  if (error) {
    const box = document.getElementById("error");
    box.textContent = error;
    box.hidden = false;
  }

  const list = document.getElementById("providers");
  try {
    const res = await fetch("/api/providers");
    const providers = await res.json();
    if (!providers.length) {
      list.innerHTML = '<p class="notice">Sign-in is not configured yet.</p>';
      return;
    }
    providers.forEach((p, i) => {
      const a = document.createElement("a");
      a.className = i === 0 ? "button" : "button secondary";
      a.href = `/login/${encodeURIComponent(p.key)}?next=${encodeURIComponent(next)}`;
      a.textContent = p.label;
      list.appendChild(a);
    });
  } catch {
    list.innerHTML = '<p class="notice error">Could not load sign-in options.</p>';
  }
})();
