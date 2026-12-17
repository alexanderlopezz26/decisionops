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

  var STRATEGY_ES = {
    "FIFO": "FIFO",
    "Weighted": "Ponderada",
    "SLA-Aware": "Orientada a SLA",
    "Maximum impact": "Impacto máximo",
    "Protect deadlines": "Proteger plazos",
  };

  function trStrategy(name) {
    return STRATEGY_ES[name] || name;
  }

  var PHRASE_MAP = {
    // Navigation & Chrome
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
    "Previous": "Anterior",
    "Next": "Siguiente",
    "Pagination": "Paginación",

    // Auth, Setup & Users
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
    "Administrator": "Administrador",
    "Remote Access Verification": "Verificación de acceso remoto",
    "Access key": "Clave de acceso",
    "Continue": "Continuar",
    "Change password": "Cambiar contraseña",

    // Common actions & labels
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
    "Upload CSV": "Subir CSV",
    "Import cases": "Importar casos",
    "Run simulation": "Ejecutar simulación",
    "Compare policies": "Comparar políticas",
    "Publish plan": "Publicar plan",
    "Day planning": "Planificación diaria",
    "Replan queue": "Replanificar cola",
    "Claim": "Tomar",
    "Release": "Liberar",
    "Complete": "Completar",
    "Defer": "Diferir",
    "Take case": "Tomar caso",
    "Return to queue": "Devolver a la cola",
    "Defer case": "Diferir caso",
    "Actual minutes": "Minutos reales",
    "Deferral reason": "Motivo de diferimiento",
    "System Status": "Estado del sistema",
    "Database unavailable": "Base de datos no disponible",
    "PostgreSQL is not connected": "PostgreSQL no está conectado",
    "Retry connection": "Reintentar conexión",

    // Backlog & Forms
    "Category": "Categoría",
    "Created (UTC)": "Creado (UTC)",
    "Due (UTC)": "Vence (UTC)",
    "Effort (min)": "Esfuerzo (min)",
    "All statuses": "Todos los estados",
    "Open": "Abierto",
    "Closed": "Cerrado",
    "Overdue": "Vencido",
    "Due before": "Vence antes de",
    "No cases match these filters.": "Ningún caso coincide con estos filtros.",
    "CSV file": "Archivo CSV",
    "Status:": "Estado:",
    "Category:": "Categoría:",
    "Due before:": "Vence antes de:",
    "CSV file:": "Archivo CSV:",
    "Reference time (UTC):": "Hora de referencia (UTC):",
    "Capacity per day (minutes):": "Capacidad por día (minutos):",
    "Horizon (days):": "Horizonte (días):",
    "Alternative minutes:": "Minutos alternativos:",
    "Objective:": "Objetivo:",
    "Resume time (UTC):": "Hora de reanudación (UTC):",
    "Strategy:": "Estrategia:",
    "Use multiple free gaps:": "Usar múltiples huecos libres:",
    "Use multiple free gaps": "Usar múltiples huecos libres",
    "Exact preview for Maximum impact or Protect deadlines.": "Vista previa exacta para Impacto máximo o Proteger plazos.",

    // Imports
    "Upload UTF-8 CSV case batches up to 2 MiB and 10,000 rows. Duplicate files reuse the existing batch safely.":
      "Sube lotes CSV en UTF-8 de hasta 2 MiB y 10,000 filas. Los archivos duplicados reutilizan el lote existente de forma segura.",
    "Import history": "Historial de importaciones",
    "File": "Archivo",
    "Imported (UTC)": "Importado (UTC)",
    "Accepted": "Aceptados",
    "Rejected": "Rechazados",
    "No imports yet.": "Aún no hay importaciones.",
    "All imports": "Todas las importaciones",
    "Import summary": "Resumen de importación",
    "Imported": "Importado",
    "Rejected rows": "Filas rechazadas",
    "CSV line": "Línea CSV",
    "No rejected rows.": "No hay filas rechazadas.",

    // Simulations & Policy Comparison
    "Freeze an immutable backlog snapshot at a reference time to compare FIFO and Weighted policies across your horizon.":
      "Congela una instantánea inmutable de pendientes en una hora de referencia para comparar las políticas FIFO, Ponderada y Orientada a SLA en tu horizonte.",
    "Freeze an immutable backlog snapshot at a reference time to compare FIFO, Weighted and SLA-Aware policies across your horizon.":
      "Congela una instantánea inmutable de pendientes en una hora de referencia para comparar las políticas FIFO, Ponderada y Orientada a SLA en tu horizonte.",
    "Comparison history": "Historial de comparaciones",
    "Reference time (UTC)": "Hora de referencia (UTC)",
    "Daily capacity (min)": "Capacidad diaria (min)",
    "Horizon (days)": "Horizonte (días)",
    "No comparisons yet.": "Aún no hay comparaciones.",
    "Policy comparison": "Comparación de políticas",
    "All simulations": "Todas las simulaciones",
    "Simulation parameters": "Parámetros de simulación",
    "Reference": "Referencia",
    "Daily capacity": "Capacidad diaria",
    "Horizon": "Horizonte",
    "Outcomes": "Resultados",
    "Explore first-day capacity": "Explorar capacidad del primer día",
    "Metric": "Métrica",
    "Ranked backlog": "Pendientes priorizados",
    "Download work queue": "Descargar cola de trabajo",
    "Ranking policy": "Política de priorización",
    "Weighted": "Ponderada",
    "SLA-Aware": "Orientada a SLA",
    "Simulation day": "Día de simulación",
    "Published days": "Días publicados",
    "Published queues": "Colas publicadas",
    "Rank": "Posición",
    "Allocation": "Asignación",
    "Priority explanation": "Explicación de prioridad",
    "Ineligible": "No elegible",
    "Pending": "Pendiente",
    "No open cases existed at the reference time.": "No existían casos abiertos en la hora de referencia.",

    // Metric Labels
    "Cases processed": "Casos procesados",
    "SLA met (%)": "SLA cumplido (%)",
    "Completed late": "Completados tarde",
    "Overdue at close": "Vencidos al cierre",
    "Total delay (min)": "Retraso total (min)",
    "Impact processed": "Impacto procesado",
    "Capacity used (%)": "Capacidad usada (%)",
    "Mean wait (min)": "Espera media (min)",
    "P95 wait (min)": "Espera P95 (min)",
    "Over daily capacity": "Superan capacidad diaria",
    "Pending at close": "Pendientes al cierre",
    "Long eligible cases pending": "Casos largos elegibles pendientes",

    // Factor labels in <dl>
    "urgency": "urgencia",
    "sla_rescue": "rescate SLA",
    "impact": "impacto",
    "value_density": "densidad de valor",
    "age": "antigüedad",
    "effort_efficiency": "eficiencia de esfuerzo",

    // Day Planning, Explainability, Sensitivity & Monte Carlo
    "First-day capacity": "Capacidad del primer día",
    "Back to comparison": "Volver a la comparación",
    "Compare capacity": "Comparar capacidad",
    "Saved capacity": "Capacidad guardada",
    "Alternative capacity": "Capacidad alternativa",
    "Cases on time": "Casos a tiempo",
    "Impact points": "Puntos de impacto",
    "Numbers identify strategies in the table. Both charts use the same scale.":
      "Los números identifican las estrategias en la tabla. Ambos gráficos usan la misma escala.",
    "Strategy": "Estrategia",
    "Cases": "Casos",
    "On time": "A tiempo",
    "Late": "Tarde",
    "Minutes used": "Minutos usados",
    "Maximum impact": "Impacto máximo",
    "Protect deadlines": "Proteger plazos",
    "All selected cases finish by their deadline in this simulation. The plan maximizes their count, then impact, then prefers less effort. Cases run in earliest-deadline order.":
      "Todos los casos seleccionados terminan antes de su plazo en esta simulación. El plan maximiza la cantidad, luego el impacto y prefiere menor esfuerzo. Los casos se ejecutan por fecha límite más próxima.",
    "The plan maximizes total impact, then prefers less effort. Cases run in FIFO order and may finish after their deadlines.":
      "El plan maximiza el impacto total y luego prefiere menor esfuerzo. Los casos se ejecutan en orden FIFO y pueden terminar después de su plazo.",
    "Case": "Caso",
    "Impact": "Impacto",
    "Minutes": "Minutos",
    "Finish (UTC)": "Fin (UTC)",
    "Why selected": "Por qué fue seleccionado",
    "Timeline": "Línea de tiempo",
    "No case can finish by its deadline within this budget.":
      "Ningún caso puede terminar antes de su plazo con este presupuesto.",
    "No positive-impact case fits this budget.":
      "Ningún caso con impacto positivo cabe en este presupuesto.",
    "Save a new simulation at the alternative capacity to publish its selection.":
      "Guarda una nueva simulación con la capacidad alternativa para publicar su selección.",
    "Execution risk & capacity sensitivity": "Riesgo de ejecución y sensibilidad de capacidad",
    "Execution risk summary": "Resumen de riesgo de ejecución",
    "Low risk": "Riesgo bajo",
    "Moderate risk": "Riesgo moderado",
    "High risk": "Riesgo alto",
    "Fits budget probability": "Probabilidad de ajuste",
    "P50 / P90 / P95 effort": "Esfuerzo P50 / P90 / P95",
    "Expected on-time (P10 worst)": "Esperados a tiempo (P10 peor)",
    "Capacity": "Capacidad",
    "Delta": "Variación",
    "Utilization": "Utilización",
    "Marginal impact / min": "Impacto marginal / min",
    "Current": "Actual",
    "Why top cases were excluded (Counterfactuals)": "Por qué se excluyeron casos prioritarios (Contrafactuales)",
    "Effort": "Esfuerzo",
    "Reason": "Motivo",
    "What would include it": "Qué lo incluiría",
    "Zero impact points; solver minimizes minutes used on ties.":
      "Cero puntos de impacto; el solver minimiza los minutos usados en empates.",
    "Assign positive business impact if this case must be prioritized.":
      "Asigna impacto de negocio positivo si este caso debe priorizarse.",
    "Breached": "Vencido",
    "At risk": "En riesgo",
    "On track": "A tiempo",

    // Work Queues & Replanning
    "Open simulations": "Abrir simulaciones",
    "Queue": "Cola",
    "Policy": "Política",
    "Completed": "Completados",
    "Published (UTC)": "Publicado (UTC)",
    "Publish a day from a policy comparison to create a queue.":
      "Publica un día desde una comparación de políticas para crear una cola.",
    "All work queues": "Todas las colas de trabajo",
    "Queue metadata": "Metadatos de la cola",
    "Day": "Día",
    "Source comparison": "Comparación de origen",
    "Execution": "Ejecución",
    "Preview replanning": "Vista previa de replanificación",
    "completed": "completados",
    "completed by SLA": "completados en SLA",
    "completed late": "completados tarde",
    "active past due": "activos vencidos",
    "planned for completed cases": "planificados para casos completados",
    "logged for completed cases": "registrados para casos completados",
    "logged versus planned": "registrados frente a planificados",
    "Scheduled work": "Trabajo programado",
    "All cases": "Todos los casos",
    "Available": "Disponibles",
    "My work": "Mi trabajo",
    "In progress": "En progreso",
    "Deferred": "Diferido",
    "Planned effort": "Esfuerzo planificado",
    "No cases match this view.": "Ningún caso coincide con esta vista.",
    "Recent activity": "Actividad reciente",
    "Time (UTC)": "Hora (UTC)",
    "Action": "Acción",
    "No queue activity recorded yet.": "Aún no hay actividad registrada en esta cola.",
    "Published queue": "Cola publicada",
    "Took case": "Caso tomado",
    "Returned case": "Caso devuelto",
    "Completed case": "Caso completado",
    "Deferred case": "Caso diferido",
    "Back to published queue": "Volver a la cola publicada",
    "Resume within the published day": "Reanudar dentro del día publicado",
    "Compare with published plan": "Comparar con el plan publicado",
    "free whole minutes across all gaps": "minutos libres enteros en todos los huecos",
    "eligible cases proposed": "casos elegibles propuestos",
    "proposed effort": "esfuerzo propuesto",
    "impact points": "puntos de impacto",
    "projected on time": "proyectados a tiempo",
    "No gap has a full minute available.": "Ningún hueco tiene un minuto completo disponible.",
    "Published finish (UTC)": "Fin publicado (UTC)",
    "Logged finish (UTC)": "Fin registrado (UTC)",
    "Alternative": "Alternativa",
    "SLA outlook": "Perspectiva de SLA",
    "Proposed": "Propuesto",
    "Reservation retained": "Reserva retenida",
    "Case closed": "Caso cerrado",
    "Reserved in another queue": "Reservado en otra cola",
    "Case arrives after resume time": "El caso llega tras la hora de reanudación",
    "Projected on time": "Proyectado a tiempo",
    "Projected late": "Proyectado tarde",
    "Already overdue": "Ya vencido",
    "No free slot before deadline": "Sin hueco libre antes del plazo",
    "No finish proposed": "Sin finalización propuesta",
    "Review retained work": "Revisar trabajo retenido",
  };

  // Dynamic pattern translations for sentences with numbers, timestamps, or strategy names.
  var REGEX_RULES = [
    // Titles
    [/^Backlog — DecisionOps$/, function () { return "Pendientes — DecisionOps"; }],
    [/^Imports — DecisionOps$/, function () { return "Importaciones — DecisionOps"; }],
    [/^Import detail — DecisionOps$/, function () { return "Detalle de importación — DecisionOps"; }],
    [/^Simulations — DecisionOps$/, function () { return "Simulaciones — DecisionOps"; }],
    [/^Comparison — DecisionOps$/, function () { return "Comparación — DecisionOps"; }],
    [/^First-day capacity — DecisionOps$/, function () { return "Capacidad del primer día — DecisionOps"; }],
    [/^Work queues — DecisionOps$/, function () { return "Colas de trabajo — DecisionOps"; }],
    [/^Queue (\d+) — DecisionOps$/, function (_, id) { return "Cola " + id + " — DecisionOps"; }],
    [/^Replan queue (\d+) — DecisionOps$/, function (_, id) { return "Replanificar cola " + id + " — DecisionOps"; }],
    [/^System status — DecisionOps$/, function () { return "Estado del sistema — DecisionOps"; }],
    [/^User management — DecisionOps$/, function () { return "Gestión de usuarios — DecisionOps"; }],
    [/^Account security — DecisionOps$/, function () { return "Seguridad de cuenta — DecisionOps"; }],

    // Day planning summary & lead paragraphs
    [
      /^Simulated from (\d+) open cases at ([^.]+) UTC\. Each case needs one uninterrupted slot in a single shared day\.$/,
      function (_, n, ts) {
        return "Simulado con " + n + " casos abiertos al " + ts + " UTC. Cada caso requiere un bloque continuo en una única jornada compartida.";
      },
    ],
    [
      /^Changing the capacity changes the maximum impact by$/,
      function () { return "Cambiar la capacidad modifica el impacto máximo en"; },
    ],
    [
      /^(-?\d+) points$/,
      function (_, pts) { return pts + " puntos"; },
    ],
    [
      /^Maximizing impact gains (-?\d+) points over FIFO\. Clearing every case needs (\d+) additional minutes at this capacity\. (\d+) cases individually exceed the budget\.$/,
      function (_, gain, short, over) {
        return "Maximizar el impacto gana " + gain + " puntos sobre FIFO. Completar todos los casos requiere " + short + " minutos adicionales con esta capacidad. " + over + " casos superan individualmente el presupuesto.";
      },
    ],
    [
      /^For more on-time completions among these plans, consider (.+?) \((\d+) on time, (\d+) impact points\)\.$/,
      function (_, strat, onTime, imp) {
        return "Para más casos completados a tiempo entre estos planes, considera " + trStrategy(strat) + " (" + onTime + " a tiempo, " + imp + " puntos de impacto).";
      },
    ],
    [
      /^(\d+)\. (FIFO|Weighted|SLA-Aware|Maximum impact|Protect deadlines)$/,
      function (_, num, strat) { return num + ". " + trStrategy(strat); },
    ],
    [
      /^Review the (\d+) selected cases before creating the day-one work queue\.$/,
      function (_, n) { return "Revisa los " + n + " casos seleccionados antes de crear la cola de trabajo del día 1."; },
    ],
    [
      /^Publish (Maximum impact|Protect deadlines)$/,
      function (_, strat) { return "Publicar " + trStrategy(strat); },
    ],
    [
      /^Publish ([A-Z_]+) day$/,
      function (_, pol) { return "Publicar día " + pol; },
    ],

    // Monte Carlo & Sensitivity & Counterfactuals
    [
      /^Deterministic Monte Carlo stress test \((\d+) runs, seed (\d+)\)\s+calibrated from (\d+) completed work items\.$/,
      function (_, runs, seed, hist) {
        return "Prueba de estrés Monte Carlo determinista (" + runs + " corridas, semilla " + seed + ") calibrada con " + hist + " elementos de trabajo completados.";
      },
    ],
    [
      /^Deterministic Monte Carlo stress test \((\d+) runs, seed (\d+)\)\s+using default ±20% effort uncertainty \(no completed execution history yet\)\.$/,
      function (_, runs, seed) {
        return "Prueba de estrés Monte Carlo determinista (" + runs + " corridas, semilla " + seed + ") usando incertidumbre base de ±20% (aún sin historial de ejecución completado).";
      },
    ],
    [
      /^Showing the highest-impact cases not selected in (.+?), the exact solver constraint that excluded them, and what would change the decision\.$/,
      function (_, strat) {
        return "Mostrando los casos de mayor impacto no seleccionados en " + trStrategy(strat) + ", la restricción exacta del solver que los excluyó y qué cambiaría la decisión.";
      },
    ],
    [
      /^(\d+) excluded total$/,
      function (_, n) { return n + " excluidos en total"; },
    ],
    [
      /^Historical actual\/planned ratios: (.+)\.$/,
      function (_, rest) { return "Ratios históricos real/planificado: " + rest + "."; },
    ],

    // Solver explanations (Why selected)
    [
      /^Earliest-deadline optimal subset \(\+([0-9.]+) min SLA margin\)$/,
      function (_, m) { return "Subconjunto óptimo por plazo más cercano (+" + m + " min de margen SLA)"; },
    ],
    [
      /^Optimal impact packing \(([0-9.]+) pts\/min; \+([0-9.]+) min before SLA\)$/,
      function (_, d, m) { return "Empaquetado óptimo de impacto (" + d + " pts/min; +" + m + " min antes del SLA)"; },
    ],
    [
      /^Optimal impact packing \(([0-9.]+) pts\/min; ([0-9.]+) min past SLA\)$/,
      function (_, d, m) { return "Empaquetado óptimo de impacto (" + d + " pts/min; " + m + " min tras el SLA)"; },
    ],
    [
      /^Top factor: ([a-z_]+) \(score ([0-9.]+)\)$/,
      function (_, f, s) { return "Factor principal: " + (PHRASE_MAP[f] || f) + " (puntaje " + s + ")"; },
    ],
    [
      /^FIFO arrival order \(([0-9.]+) pts\/min\)$/,
      function (_, d) { return "Orden de llegada FIFO (" + d + " pts/min)"; },
    ],

    // Counterfactual reasons & actions
    [
      /^Effort \((\d+) min\) exceeds daily budget \((\d+) min\)\.$/,
      function (_, e, b) { return "El esfuerzo (" + e + " min) supera el presupuesto diario (" + b + " min)."; },
    ],
    [
      /^Increase daily capacity by at least \+(\d+) min\.$/,
      function (_, x) { return "Aumenta la capacidad diaria en al menos +" + x + " min."; },
    ],
    [
      /^Cannot finish before deadline even if started immediately \(short by (\d+) min\)\.$/,
      function (_, x) { return "No puede terminar antes del plazo incluso iniciando de inmediato (faltan " + x + " min)."; },
    ],
    [
      /^Extend deadline by \+(\d+) min or reduce effort by -(\d+) min\.$/,
      function (_, a, b) { return "Amplía el plazo en +" + a + " min o reduce el esfuerzo en -" + b + " min."; },
    ],
    [
      /^Displaced by higher-density packing \(([0-9.]+) pts\/min vs plan avg ([0-9.]+) pts\/min\)\.$/,
      function (_, d, avg) { return "Desplazado por empaquetado de mayor densidad (" + d + " pts/min vs promedio del plan " + avg + " pts/min)."; },
    ],
    [
      /^Displaced by cases that fit more on-time completions within (\d+) min \(([0-9.]+) pts\/min vs plan avg ([0-9.]+)\)\.$/,
      function (_, cap, d, avg) { return "Desplazado por casos que logran más entregas a tiempo en " + cap + " min (" + d + " pts/min vs promedio " + avg + ")."; },
    ],
    [
      /^Add \+(\d+) min capacity \(or free (\d+) min\) to include without displacing current plan\.$/,
      function (_, a, b) { return "Añade +" + a + " min de capacidad (o libera " + b + " min) para incluirlo sin desplazar el plan actual."; },
    ],

    // Simulation detail, backlog, queues & replanning dynamic strings
    [/^(\d+) matching cases$/, function (_, n) { return n + " casos coincidentes"; }],
    [/^(\d+) accepted$/, function (_, n) { return n + " aceptados"; }],
    [/^(\d+) rejected$/, function (_, n) { return n + " rechazados"; }],
    [/^(\d+) minutes per day$/, function (_, n) { return n + " minutos por día"; }],
    [/^(\d+) days$/, function (_, n) { return n + " días"; }],
    [/^Day (\d+)$/, function (_, d) { return "Día " + d; }],
    [/^Day (\d+) \((.+)\)$/, function (_, d, p) { return "Día " + d + " (" + p + ")"; }],
    [/^Queue (\d+)$/, function (_, id) { return "Cola " + id; }],
    [/^Replan queue (\d+)$/, function (_, id) { return "Replanificar cola " + id; }],
    [/^Score ([0-9.]+)$/, function (_, s) { return "Puntaje " + s; }],
    [/^Created (.+)$/, function (_, ts) { return "Creado " + ts; }],
    [/^Tie-break (.+)$/, function (_, id) { return "Desempate " + id; }],
    [/^Page (\d+) of (\d+)$/, function (_, a, b) { return "Página " + a + " de " + b; }],
    [/^(\d+) of (\d+)$/, function (_, a, b) { return a + " de " + b; }],
    [/^(FIFO|Weighted|SLA-Aware) v(\d+)$/, function (_, p, v) { return trStrategy(p) + " v" + v; }],
    [/^(.+) alternative$/, function (_, strat) { return "Alternativa " + trStrategy(strat); }],
    [/^(\d+) min planned$/, function (_, m) { return m + " min planificados"; }],
    [/^(\d+) min logged$/, function (_, m) { return m + " min registrados"; }],
    [/^Due (.+) UTC$/, function (_, ts) { return "Vence " + ts + " UTC"; }],
    [
      /^(\d+) planned cases were already closed, unavailable or reserved when published\.$/,
      function (_, n) { return n + " casos planificados ya estaban cerrados, no disponibles o reservados al publicar."; },
    ],
    [
      /^completed cases changed position\. Order compares only completed cases, using planned and logged finish times\.$/,
      function () { return "casos completados cambiaron de posición. El orden compara solo casos completados usando las horas de fin planificadas y registradas."; },
    ],
    [
      /^Order (\d+) planned \/ (\d+) logged$/,
      function (_, a, b) { return "Orden " + a + " planificado / " + b + " registrado"; },
    ],
    [
      /^Largest usable gap starts at (.+?) UTC and provides (\d+) minutes through (.+?) UTC\.$/,
      function (_, s, cap, e) { return "El mayor hueco utilizable inicia a las " + s + " UTC y ofrece " + cap + " minutos hasta las " + e + " UTC."; },
    ],
    [
      /^Largest gap only: (\d+) proposed, (\d+) impact, (\d+) projected on time\.$/,
      function (_, p, i, o) { return "Solo mayor hueco: " + p + " propuestos, " + i + " impacto, " + o + " proyectados a tiempo."; },
    ],
    [
      /^(Multiple gaps: )?(\d+) of (\d+) eligible cases proposed, using (\d+) minutes\. (\d+) impact, (\d+) projected on time\.$/,
      function (_, multi, sel, el, min, imp, on) {
        return (multi ? "Múltiples huecos: " : "") + sel + " de " + el + " casos elegibles propuestos, usando " + min + " minutos. " + imp + " impacto, " + on + " proyectados a tiempo.";
      },
    ],
    [
      /^Published window \(UTC\) (.+?) to (.+?)\. Enter a resume time to preview open, deferred cases from this queue using their current estimates\. The preview uses the latest recorded status, preserves existing bookings, and saves no changes\.$/,
      function (_, s, e) {
        return "Ventana publicada (UTC) de " + s + " a " + e + ". Ingresa una hora de reanudación para previsualizar casos abiertos diferidos de esta cola con sus estimaciones actuales. La vista previa usa el estado más reciente, conserva reservas existentes y no guarda cambios.";
      },
    ],
    [
      /^(\d+) min$/,
      function (_, m) { return m + " min"; },
    ],
  ];

  var originalText = new WeakMap();
  var originalAttrs = new WeakMap();
  var originalTitle = null;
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
    var normalized = trimmed.replace(/\s+/g, " ");
    var out = PHRASE_MAP[trimmed] || PHRASE_MAP[normalized];
    if (!out) {
      for (var i = 0; i < REGEX_RULES.length; i++) {
        var rule = REGEX_RULES[i];
        if (rule[0].test(normalized)) {
          out = normalized.replace(rule[0], rule[1]);
          break;
        }
      }
    }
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
    if (typeof document.title === "string") {
      if (originalTitle === null) originalTitle = document.title;
      document.title = normalized === "en" ? originalTitle : translateText(originalTitle, normalized);
    }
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
    translateText: translateText,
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
