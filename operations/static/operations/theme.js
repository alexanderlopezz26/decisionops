(function () {
  "use strict";

  var STORAGE_KEY = "decisionops-theme";
  var MODES = ["auto", "light", "dark"];
  var INDEX_MAP = { auto: 0, light: 1, dark: 2 };
  var media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var reducedMotion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var currentMode = "auto";

  function normalize(value) {
    var v = String(value || "").trim().toLowerCase();
    if (v === "system") return "auto";
    return MODES.indexOf(v) >= 0 ? v : "auto";
  }

  function effectiveMode(mode) {
    if (mode === "light" || mode === "dark") return mode;
    return media && media.matches ? "dark" : "light";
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

  function applyThemeDom(normalized) {
    currentMode = normalized;
    var root = document.documentElement;
    if (normalized === "light" || normalized === "dark") {
      root.setAttribute("data-theme", normalized);
    } else {
      root.removeAttribute("data-theme");
    }
    var meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) {
      meta.setAttribute("content", normalized === "auto" ? "light dark" : normalized);
    }
    var select = document.getElementById("theme-select");
    if (select && select.value !== normalized) {
      select.value = normalized;
    }
    var groups = document.querySelectorAll(".theme-segmented");
    for (var g = 0; g < groups.length; g++) {
      groups[g].setAttribute("data-active-index", String(INDEX_MAP[normalized] || 0));
    }
    var btns = document.querySelectorAll("button[data-theme-option]");
    for (var b = 0; b < btns.length; b++) {
      btns[b].setAttribute("aria-pressed", btns[b].getAttribute("data-theme-option") === normalized ? "true" : "false");
    }
  }

  function applyTheme(mode, persist, syncServer, originEvent, originEl) {
    var normalized = normalize(mode);
    var prevEffective = effectiveMode(currentMode);
    var nextEffective = effectiveMode(normalized);
    var canTransition =
      prevEffective !== nextEffective &&
      (originEvent || originEl) &&
      typeof document.startViewTransition === "function" &&
      !(reducedMotion && reducedMotion.matches);

    if (canTransition) {
      var x, y;
      if (originEvent && typeof originEvent.clientX === "number" && originEvent.detail > 0) {
        x = originEvent.clientX;
        y = originEvent.clientY;
      } else if (originEl && typeof originEl.getBoundingClientRect === "function") {
        var r = originEl.getBoundingClientRect();
        x = r.left + r.width / 2;
        y = r.top + r.height / 2;
      } else {
        x = window.innerWidth / 2;
        y = 32;
      }
      var endRadius = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
      document.documentElement.classList.add("theme-transitioning");
      try {
        var vt = document.startViewTransition(function () { applyThemeDom(normalized); });
        vt.ready.then(function () {
          document.documentElement.animate(
            { clipPath: ["circle(0px at " + x + "px " + y + "px)", "circle(" + endRadius + "px at " + x + "px " + y + "px)"] },
            { duration: 420, easing: "cubic-bezier(0.22, 1, 0.36, 1)", pseudoElement: "::view-transition-new(root)" }
          );
        }).catch(function () {});
        vt.finished.finally(function () { document.documentElement.classList.remove("theme-transitioning"); });
      } catch (e) {
        document.documentElement.classList.remove("theme-transitioning");
        applyThemeDom(normalized);
      }
    } else {
      applyThemeDom(normalized);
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

  applyThemeDom(readInitialTheme());

  window.DecisionOpsTheme = {
    getTheme: function () { return currentMode; },
    setTheme: function (mode, syncServer) { applyTheme(mode, true, syncServer !== false); },
  };

  if (media && media.addEventListener) {
    media.addEventListener("change", function () {
      if (currentMode === "auto") applyThemeDom("auto");
    });
  }

  window.addEventListener("storage", function (ev) {
    if (ev.key === STORAGE_KEY && ev.newValue) {
      applyThemeDom(normalize(ev.newValue));
    }
  });

  document.addEventListener("DOMContentLoaded", function () {
    applyThemeDom(currentMode);
    var select = document.getElementById("theme-select");
    if (select) {
      select.value = currentMode;
      select.addEventListener("change", function () {
        applyTheme(select.value, true, true, null, select);
      });
    }
    var btns = document.querySelectorAll("button[data-theme-option]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function (ev) {
        var btn = ev.currentTarget;
        applyTheme(btn.getAttribute("data-theme-option"), true, true, ev, btn);
      });
    }
  });
})();
