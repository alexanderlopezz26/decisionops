(function () {
  var STORAGE_KEY = "decisionops-theme";
  var MODES = ["auto", "light", "dark"];
  var LABELS = { auto: "Theme: Auto", light: "Theme: Light", dark: "Theme: Dark" };

  function applyTheme(mode) {
    var root = document.documentElement;
    if (mode === "light" || mode === "dark") {
      root.setAttribute("data-theme", mode);
    } else {
      root.removeAttribute("data-theme");
      mode = "auto";
    }
    var btn = document.getElementById("theme-toggle");
    if (btn) {
      btn.textContent = LABELS[mode];
      btn.setAttribute("data-mode", mode);
    }
  }

  function readStored() {
    try {
      var v = window.localStorage.getItem(STORAGE_KEY);
      return MODES.indexOf(v) >= 0 ? v : "auto";
    } catch (e) {
      return "auto";
    }
  }

  applyTheme(readStored());

  document.addEventListener("DOMContentLoaded", function () {
    applyTheme(readStored());
    var btn = document.getElementById("theme-toggle");
    if (!btn) return;
    btn.addEventListener("click", function () {
      var current = readStored();
      var next = MODES[(MODES.indexOf(current) + 1) % MODES.length];
      try {
        window.localStorage.setItem(STORAGE_KEY, next);
      } catch (e) {}
      applyTheme(next);
    });
  });
})();
