/* Synchronous pre-paint Modern Field Atlas theme boot loader (CSP script-src 'self' compliant) */
(function () {
  try {
    document.documentElement.setAttribute("data-theme-id", "atlas");
    var mode = "dark";
    var accent = "";
    var raw = localStorage.getItem("lifecurriculum_active_theme_cache_v1");
    if (raw) {
      var cached = JSON.parse(raw);
      if (cached && typeof cached === "object") {
        if (cached.mode === "light" || cached.mode === "dark") {
          mode = cached.mode;
        }
        if (cached.accent && /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(cached.accent)) {
          accent = cached.accent;
        }
      }
    }
    document.documentElement.setAttribute("data-theme", mode);
    if (accent) {
      document.documentElement.style.setProperty("--accent", accent);
    }
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute("content", mode === "light" ? "#F4F0E6" : "#0B111A");
    }
    var link = document.createElement("link");
    link.id = "activeThemeStylesheet";
    link.rel = "stylesheet";
    link.href = "/themes/atlas/theme.css?v=45";
    document.head.appendChild(link);
  } catch (e) {}
})();
