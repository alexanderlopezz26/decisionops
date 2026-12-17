(function () {
  "use strict";

  var STORAGE_KEY = "decisionops-lang";
  var VALID = { en: true, es: true };

  var DICT = {
    en: {
      "selector.language": "Language",
      "selector.language.aria": "Interface language",
      "selector.theme": "Theme",
      "selector.theme.aria": "Color theme",
      "theme.auto": "System",
      "theme.light": "Light",
      "theme.dark": "Dark",
    },
    es: {
      "selector.language": "Idioma",
      "selector.language.aria": "Idioma de la interfaz",
      "selector.theme": "Tema",
      "selector.theme.aria": "Tema de color",
      "theme.auto": "Sistema",
      "theme.light": "Claro",
      "theme.dark": "Oscuro",
    },
  };

  var PHRASE_MAP = {
    "Skip to content": "Saltar al contenido",
    "Main navigation": "Navegación principal",
    "Backlog": "Pendientes",
    "Imports": "Importaciones",
    "Simulations": "Simulaciones",
    "Work queues": "Colas de trabajo",
    "Users": "Usuarios",
    "System": "Sistema",
    "Sign out": "Cerrar sesión",
    "Sign in": "Iniciar sesión",
    "Account & password settings": "Cuenta y contraseña",
    "Language": "Idioma",
    "Theme": "Tema",
    "Light": "Claro",
    "Dark": "Oscuro",
    "Username": "Usuario",
    "Password": "Contraseña",
    "Confirm password": "Confirmar contraseña",
    "Current password": "Contraseña actual",
    "New password": "Nueva contraseña",
    "Create administrator account": "Crear cuenta de administrador",
    "Initial Administrator Setup": "Configuración inicial de administrador",
    "User Management": "Gestión de usuarios",
    "Create user": "Crear usuario",
    "Role": "Rol",
    "Active": "Activo",
    "Inactive": "Inactivo",
    "Admin": "Administrador",
    "Operator": "Operador",
    "Save": "Guardar",
    "Cancel": "Cancelar",
    "Apply": "Aplicar",
    "Filter": "Filtrar",
    "All": "Todos",
    "Reset": "Restablecer",
    "Status": "Estado",
    "Actions": "Acciones",
    "Details": "Detalles",
    "Search": "Buscar",
    "Upload": "Subir",
    "Import CSV": "Importar CSV",
    "Run simulation": "Ejecutar simulación",
    "Publish plan": "Publicar plan",
    "Day planning": "Planificación diaria",
    "Replan queue": "Replanificar cola",
    "Claim": "Tomar",
    "Release": "Liberar",
    "Complete": "Completar",
    "Defer": "Diferir",
    "System Status": "Estado del sistema",
    "Database unavailable": "Base de datos no disponible",
    "PostgreSQL is not connected": "PostgreSQL no está conectado",
    "Retry connection": "Reintentar conexión",
    "Remote Access Verification": "Verificación de acceso remoto",
    "Access key": "Clave de acceso",
    "Continue": "Continuar",
    "Change password": "Cambiar contraseña",
    "Policy comparison": "Comparación de políticas",
    "First-day capacity": "Capacidad del primer día",
    "Why selected": "Por qué fue seleccionado",
    "Execution risk & capacity sensitivity": "Riesgo de ejecución y sensibilidad de capacidad",
    "Why top cases were excluded (Counterfactuals)": "Por qué se excluyeron casos prioritarios (Contrafactuales)",
    "Low risk": "Riesgo bajo",
    "Moderate risk": "Riesgo moderado",
    "High risk": "Riesgo alto",
    "Breached": "Vencido",
    "At risk": "En riesgo",
    "On track": "A tiempo",
    "Saved capacity": "Capacidad guardada",
    "Alternative capacity": "Capacidad alternativa",
    "Maximum impact": "Impacto máximo",
    "Protect deadlines": "Proteger plazos",
    "Fits budget probability": "Probabilidad de ajuste",
    "P50 / P90 / P95 effort": "Esfuerzo P50 / P90 / P95",
    "Expected on-time (P10 worst)": "Esperados a tiempo (P10 peor)",
    "Capacity": "Capacidad",
    "Delta": "Variación",
    "Impact": "Impacto",
    "Cases": "Casos",
    "On time": "A tiempo",
    "Late": "Tarde",
    "Utilization": "Utilización",
    "Marginal impact / min": "Impacto marginal / min",
    "Reason": "Motivo",
    "What would include it": "Qué lo incluiría",
    "Current": "Actual",
    "Case": "Caso",
    "Minutes": "Minutos",
    "Finish (UTC)": "Fin (UTC)",
    "Timeline": "Línea de tiempo",
    "Effort": "Esfuerzo",
  };

  var originalText = new WeakMap();
  var originalAttrs = new WeakMap();
  var ATTRS = ["title", "aria-label", "placeholder"];
  var currentLang = "en";
  var applying = false;
  var observer = null;

  function loadLang() {
    try {
      var saved = window.localStorage.getItem(STORAGE_KEY);
      if (VALID[saved]) return saved;
    } catch (e) {}
    return "en";
  }

  function saveLang(lang) {
    try { window.localStorage.setItem(STORAGE_KEY, lang); } catch (e) {}
    try { document.cookie = "decisionops_lang=" + encodeURIComponent(lang) + "; Path=/; Max-Age=31536000; SameSite=Lax"; } catch (e) {}
  }

  function t(key, fallback) {
    var table = DICT[currentLang] || DICT.en;
    if (Object.prototype.hasOwnProperty.call(table, key)) return table[key];
    if (Object.prototype.hasOwnProperty.call(DICT.en, key)) return DICT.en[key];
    return fallback !== undefined ? fallback : key;
  }

  function translateText(raw, lang) {
    if (lang !== "es" || !raw) return raw;
    var trimmed = raw.trim();
    if (!trimmed) return raw;
    var out = PHRASE_MAP[trimmed];
    if (!out) return raw;
    var lead = raw.match(/^\s*/)[0];
    var trail = raw.match(/\s*$/)[0];
    return lead + out + trail;
  }

  function translateAttrs(el, lang) {
    if (!(el instanceof Element)) return;
    var saved = originalAttrs.get(el);
    if (!saved) {
      saved = {};
      originalAttrs.set(el, saved);
    }
    for (var i = 0; i < ATTRS.length; i++) {
      var attr = ATTRS[i];
      if (!el.hasAttribute(attr)) continue;
      if (saved[attr] === undefined) saved[attr] = el.getAttribute(attr);
      var next = lang === "en" ? saved[attr] : translateText(saved[attr], lang);
      if (el.getAttribute(attr) !== next) el.setAttribute(attr, next);
    }
  }

  function applyExplicit(root) {
    if (!root || !root.querySelectorAll) return;
    var nodes = root.querySelectorAll("[data-i18n]");
    for (var i = 0; i < nodes.length; i++) {
      var val = t(nodes[i].getAttribute("data-i18n"));
      if (val && nodes[i].textContent !== val) nodes[i].textContent = val;
    }
    var ariaNodes = root.querySelectorAll("[data-i18n-aria-label]");
    for (var j = 0; j < ariaNodes.length; j++) {
      var aVal = t(ariaNodes[j].getAttribute("data-i18n-aria-label"));
      if (aVal && ariaNodes[j].getAttribute("aria-label") !== aVal) ariaNodes[j].setAttribute("aria-label", aVal);
    }
  }

  function walk(root, lang) {
    if (!root) return;
    var skip = { SCRIPT: true, STYLE: true, CODE: true, PRE: true };
    if (root instanceof Element && skip[root.tagName]) return;
    if (root instanceof Element) translateAttrs(root, lang);
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    var node = walker.nextNode();
    while (node) {
      if (node.nodeType === Node.ELEMENT_NODE) {
        if (!skip[node.tagName]) translateAttrs(node, lang);
      } else if (node.nodeType === Node.TEXT_NODE) {
        var p = node.parentElement;
        if (p && !skip[p.tagName] && !p.hasAttribute("data-i18n") && !p.hasAttribute("data-i18n-ignore")) {
          if (!originalText.has(node)) originalText.set(node, node.nodeValue);
          var base = originalText.get(node);
          var next = lang === "en" ? base : translateText(base, lang);
          if (node.nodeValue !== next) node.nodeValue = next;
        }
      }
      node = walker.nextNode();
    }
  }

  function applyLanguage(lang, persist) {
    var normalized = VALID[lang] ? lang : "en";
    currentLang = normalized;
    document.documentElement.lang = normalized;
    document.documentElement.dataset.lang = normalized;
    if (persist) saveLang(normalized);
    var select = document.getElementById("lang-select");
    if (select && select.value !== normalized) select.value = normalized;
    if (document.body) {
      applying = true;
      try {
        applyExplicit(document);
        walk(document.body, normalized);
      } finally {
        applying = false;
      }
    }
  }

  function startObserver() {
    if (observer || !document.body || typeof MutationObserver !== "function") return;
    observer = new MutationObserver(function (mutations) {
      if (applying) return;
      applying = true;
      try {
        for (var i = 0; i < mutations.length; i++) {
          var m = mutations[i];
          if (m.type === "childList") {
            for (var j = 0; j < m.addedNodes.length; j++) {
              var added = m.addedNodes[j];
              if (added.nodeType === Node.ELEMENT_NODE) {
                applyExplicit(added);
                if (currentLang === "es") walk(added, "es");
              }
            }
          }
        }
      } finally {
        applying = false;
      }
    });
    observer.observe(document.body, { childList: true, subtree: true });
  }

  currentLang = loadLang();
  document.documentElement.lang = currentLang;
  document.documentElement.dataset.lang = currentLang;

  window.DecisionOpsI18n = {
    DICT: DICT,
    PHRASE_MAP: PHRASE_MAP,
    getLanguage: function () { return currentLang; },
    setLanguage: function (lang) { applyLanguage(lang, true); },
    t: t,
  };

  document.addEventListener("DOMContentLoaded", function () {
    var select = document.getElementById("lang-select");
    if (select) {
      select.value = currentLang;
      select.addEventListener("change", function () {
        if (!VALID[select.value]) {
          select.value = currentLang;
          return;
        }
        applyLanguage(select.value, true);
      });
    }
    applyLanguage(currentLang, false);
    startObserver();
  });
})();
