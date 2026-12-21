/* Light / dark theme. Loaded in <head> so the right colours show before the page paints.
   Follows the browser's setting until the visitor presses a [data-theme-toggle] button;
   that choice is then remembered on this device. */
(() => {
  const KEY = "essay-doctor-theme";
  const root = document.documentElement;
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  let chosen = null; // this visit's choice, used even when storage is blocked

  const saved = () => {
    try {
      const value = localStorage.getItem(KEY);
      return value === "light" || value === "dark" ? value : null;
    } catch {
      return null; // storage blocked: fall back to the browser setting
    }
  };
  const current = () => chosen || saved() || (media.matches ? "dark" : "light");

  const apply = () => {
    const theme = current();
    root.setAttribute("data-theme", theme);
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      const dark = theme === "dark";
      button.setAttribute("aria-pressed", String(dark));
      button.setAttribute("aria-label", dark ? "Switch to light mode" : "Switch to dark mode");
      button.title = dark ? "Switch to light mode" : "Switch to dark mode";
    });
  };

  apply();
  media.addEventListener("change", () => {
    if (!chosen && !saved()) apply();
  });
  document.addEventListener("DOMContentLoaded", () => {
    apply();
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.addEventListener("click", () => {
        const next = current() === "dark" ? "light" : "dark";
        chosen = next;
        try {
          localStorage.setItem(KEY, next);
        } catch {
          /* private mode: the choice lasts until the page closes */
        }
        apply();
      });
    });
  });
})();
