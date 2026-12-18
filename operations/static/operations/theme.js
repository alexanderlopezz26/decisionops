(function () {
  "use strict";

  var STORAGE_KEY = "decisionops-theme";
  var MODES = ["auto", "light", "dark"];
  var currentMode = "auto";

  function normalize(value) {
    var v = String(value || "").trim().toLowerCase();
    if (v === "system") return "auto";
    return MODES.indexOf(v) >= 0 ? v : "auto";
  }

  function getCsrfToken() {
    var meta = document.querySelector && document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.getAttribute("content") && meta.getAttribute("content") !== "NOTPROVIDED") {
      return meta.getAttribute("content");
    }
    var m = (document.cookie || "").match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function syncThemeToServer(mode) {
    if (typeof window.fetch !== "function") return;
    var token = getCsrfToken();
    if (!token) return;
    try {
      window.fetch("/api/v1/ui-preferences/", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": token,
        },
        body: JSON.stringify({ theme: mode === "auto" ? "system" : mode }),
      }).catch(function () {});
    } catch (e) {}
  }

  function applyTheme(mode, persist, syncServer) {
    var normalized = normalize(mode);
    currentMode = normalized;
    var root = document.documentElement;
    if (normalized === "light" || normalized === "dark") {
      root.setAttribute("data-theme", normalized);
    } else {
      root.removeAttribute("data-theme");
    }
    var select = document.getElementById("theme-select");
    if (select && select.value !== normalized) {
      select.value = normalized;
    }
    if (persist) {
      try {
        window.localStorage.setItem(STORAGE_KEY, normalized);
      } catch (e) {}
      if (syncServer !== false) {
        syncThemeToServer(normalized);
      }
    }
  }

  function readInitialTheme() {
    var root = document.documentElement;
    var ds = root ? root.dataset || {} : {};
    var serverTheme = ds.defaultTheme;
    var hasUser = Boolean(ds.user);
    var persisted = ds.prefsPersisted === "1";

    if ((hasUser || persisted) && serverTheme) {
      return normalize(serverTheme);
    }
    try {
      var v = window.localStorage.getItem(STORAGE_KEY);
      if (v) return normalize(v);
    } catch (e) {}
    return serverTheme ? normalize(serverTheme) : "auto";
  }

  applyTheme(readInitialTheme(), false, false);

  window.DecisionOpsTheme = {
    getTheme: function () { return currentMode; },
    setTheme: function (mode, syncServer) { applyTheme(mode, true, syncServer !== false); },
  };

  document.addEventListener("DOMContentLoaded", function () {
    applyTheme(currentMode, false, false);
    var select = document.getElementById("theme-select");
    if (!select) return;
    select.value = currentMode;
    select.addEventListener("change", function () {
      applyTheme(select.value, true, true);
    });
  });
})();
