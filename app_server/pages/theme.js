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
      button.textContent = dark ? "☀" : "☾";
    });
  };

  const persist = (theme) => {
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      /* private mode: the choice lasts until the page closes */
    }
  };

  const switchTheme = (next, button) => {
    chosen = next;
    persist(next);

    // View Transitions let the new theme wipe outward from the circular toggle.
    if (!document.startViewTransition || !button || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      apply();
      return;
    }
    const rect = button.getBoundingClientRect();
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    root.style.setProperty("--theme-x", `${x}px`);
    root.style.setProperty("--theme-y", `${y}px`);
    root.style.setProperty("--theme-radius", `${radius}px`);
    document.startViewTransition(() => apply());
  };

  apply();
  media.addEventListener("change", () => {
    if (!chosen && !saved()) apply();
  });
  document.addEventListener("DOMContentLoaded", () => {
    apply();
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.addEventListener("click", () => {
        switchTheme(current() === "dark" ? "light" : "dark", button);
      });
    });
  });
})();
