(function () {
  var STORAGE_KEY = "decisionops-theme";
  var MODES = ["auto", "light", "dark"];

  function applyTheme(mode) {
    var root = document.documentElement;
    if (mode === "light" || mode === "dark") {
      root.setAttribute("data-theme", mode);
    } else {
      root.removeAttribute("data-theme");
      mode = "auto";
    }
    var select = document.getElementById("theme-select");
    if (select && select.value !== mode) {
      select.value = mode;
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
    var select = document.getElementById("theme-select");
    if (!select) return;
    select.value = readStored();
    select.addEventListener("change", function () {
      var next = MODES.indexOf(select.value) >= 0 ? select.value : "auto";
      try {
        window.localStorage.setItem(STORAGE_KEY, next);
      } catch (e) {}
      applyTheme(next);
    });
  });
})();
