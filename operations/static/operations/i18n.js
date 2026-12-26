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
      "db.unavailable.heading": "PostgreSQL unavailable",
      "db.unavailable.message": "DecisionOps could not reach its configured PostgreSQL 18.7+ database.",
      "db.unavailable.hint": "Open the DecisionOps Windows tray menu and select PostgreSQL 18.7+ Profiles or System Diagnostics to verify the database service and connection profile.",
      "db.unavailable.retry": "Retry connection",
    },
    es: {
      "selector.language": "Idioma",
      "selector.language.aria": "Idioma de la interfaz",
      "selector.theme": "Tema",
      "selector.theme.aria": "Tema de color",
      "theme.auto": "Sistema",
      "theme.light": "Claro",
      "theme.dark": "Oscuro",
      "db.unavailable.heading": "PostgreSQL no disponible",
      "db.unavailable.message": "DecisionOps no pudo conectar con su base de datos PostgreSQL 18.7+ configurada.",
      "db.unavailable.hint": "Abre el menú de bandeja de DecisionOps en Windows y selecciona Perfiles PostgreSQL 18.7+ o Diagnóstico del sistema para verificar el servicio de base de datos y el perfil de conexión.",
      "db.unavailable.retry": "Reintentar conexión",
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
    "Username:": "Usuario:",
    "Administrator username": "Usuario administrador",
    "Administrator username:": "Usuario administrador:",
    "Full name (optional)": "Nombre completo (opcional)",
    "Full name (optional):": "Nombre completo (opcional):",
    "Email (optional)": "Correo electrónico (opcional)",
    "Email (optional):": "Correo electrónico (opcional):",
    "Email": "Correo electrónico",
    "Password": "Contraseña",
    "Password:": "Contraseña:",
    "Confirm password": "Confirmar contraseña",
    "Confirm password:": "Confirmar contraseña:",
    "Confirm new password": "Confirmar nueva contraseña",
    "Confirm new password:": "Confirmar nueva contraseña:",
    "Old password": "Contraseña actual",
    "Old password:": "Contraseña actual:",
    "New password confirmation": "Confirmación de nueva contraseña",
    "New password confirmation:": "Confirmación de nueva contraseña:",
    "Current password": "Contraseña actual",
    "Current password:": "Contraseña actual:",
    "New password": "Nueva contraseña",
    "New password:": "Nueva contraseña:",
    "Create administrator account": "Crear cuenta de administrador",
    "Create administrator & sign in": "Crear administrador e iniciar sesión",
    "Initial Administrator Setup": "Configuración inicial de administrador",
    "No operator accounts exist in this DecisionOps workspace yet. Create the first Administrator account to initialize access control. This setup screen locks automatically once completed.":
      "Aún no existen cuentas de operador en este espacio de trabajo de DecisionOps. Crea la primera cuenta de Administrador para inicializar el control de acceso. Esta pantalla de configuración se bloquea automáticamente al completarse.",
    "User Management": "Gestión de usuarios",
    "User management": "Gestión de usuarios",
    "Manage users": "Gestionar usuarios",
    "My account": "Mi cuenta",
    "Account summary": "Resumen de la cuenta",
    "Enter your current password and choose a strong new password. Your active session remains signed in.":
      "Ingresa tu contraseña actual y elige una contraseña nueva segura. Tu sesión activa permanecerá iniciada.",
    "Update password": "Actualizar contraseña",
    "Create user": "Crear usuario",
    "Create new user": "Crear nuevo usuario",
    "Create account": "Crear cuenta",
    "Create and manage workspace Administrators and Operators. Passwords are validated against Django security rules and stored hashed. Every account change is recorded in the audit log.":
      "Crea y gestiona Administradores y Operadores del espacio de trabajo. Las contraseñas se validan con las reglas de seguridad de Django y se almacenan con hash. Cada cambio de cuenta queda registrado en la auditoría.",
    "Name & email": "Nombre y correo",
    "Last sign-in (UTC)": "Último acceso (UTC)",
    "Never": "Nunca",
    "You": "Tú",
    "Disabled": "Deshabilitado",
    "Activate": "Activar",
    "Deactivate": "Desactivar",
    "Make Administrator": "Hacer Administrador",
    "Set Operator": "Cambiar a Operador",
    "Reset password": "Restablecer contraseña",
    "Confirm": "Confirmar",
    "Account audit trail": "Registro de auditoría de cuentas",
    "Actor": "Actor",
    "Target account": "Cuenta objetivo",
    "No account audit events recorded yet.": "Aún no hay eventos de auditoría de cuentas registrados.",
    "Sign in with your workspace operator or administrator account to manage backlog ingestion, policy simulations and operational queues.":
      "Inicia sesión con tu cuenta de operador o administrador para gestionar la ingesta de pendientes, simulaciones de políticas y colas operativas.",
    "Accounts are managed by workspace Administrators under":
      "Las cuentas son gestionadas por Administradores del espacio de trabajo en",
    ". On a local desktop installation, you can also provision or recover an Administrator account from the DecisionOps system tray menu (":
      ". En una instalación local de escritorio, también puedes crear o recuperar una cuenta de Administrador desde el menú de bandeja de DecisionOps (",
    "User Accounts & Admin": "Cuentas de usuario y administrador",
    "Role": "Rol",
    "Role:": "Rol:",
    "Active": "Activo",
    "Inactive": "Inactivo",
    "Admin": "Administrador",
    "Operator": "Operador",
    "Administrator": "Administrador",
    "Remote Access Verification": "Verificación de acceso remoto",
    "Remote access verification": "Verificación de acceso remoto",
    "Remote access credential": "Credencial de acceso remoto",
    "Enter the 256-bit DecisionOps remote access credential generated in the desktop launcher before signing in with your operator account.":
      "Ingresa la credencial de acceso remoto de 256 bits generada en el lanzador de escritorio antes de iniciar sesión con tu cuenta de operador.",
    "Verify credential": "Verificar credencial",
    "Access key": "Clave de acceso",
    "Continue": "Continuar",
    "Change password": "Cambiar contraseña",

    // System Status, Recovery & Error Pages
    "System Status": "Estado del sistema",
    "System diagnostics": "Diagnóstico del sistema",
    "Back to backlog": "Volver a pendientes",
    "Database status": "Estado de la base de datos",
    "Connected & compatible": "Conectado y compatible",
    "Unavailable": "No disponible",
    "Engine": "Motor",
    "Server version": "Versión del servidor",
    "Endpoint": "Punto de conexión",
    "Database": "Base de datos",
    "Application role": "Rol de aplicación",
    "Minimum required": "Mínimo requerido",
    "Workspace totals": "Totales del espacio de trabajo",
    "total cases": "casos totales",
    "open cases": "casos abiertos",
    "import batches": "lotes de importación",
    "simulations": "simulaciones",
    "published queues": "colas publicadas",
    "Remote access (Cloudflare Tunnel)": "Acceso remoto (Cloudflare Tunnel)",
    "Disabled (loopback only)": "Deshabilitado (solo loopback)",
    "Active HTTPS remote hostname:": "Nombre de host HTTPS remoto activo:",
    ". Protected by DecisionOps 256-bit remote credential and operator login.":
      ". Protegido por credencial remota de 256 bits de DecisionOps e inicio de sesión de operador.",
    "Remote access is opt-in and managed from the DecisionOps Windows tray launcher. Only the local HTTP application port is ever exposed — PostgreSQL remains strictly internal.":
      "El acceso remoto es opcional y se gestiona desde el lanzador de bandeja de DecisionOps en Windows. Solo se expone el puerto HTTP local de la aplicación; PostgreSQL permanece estrictamente interno.",
    "Database unavailable": "Base de datos no disponible",
    "PostgreSQL unavailable": "PostgreSQL no disponible",
    "PostgreSQL is not connected": "PostgreSQL no está conectado",
    "DecisionOps could not reach its configured PostgreSQL 18.7+ database.":
      "DecisionOps no pudo conectar con su base de datos PostgreSQL 18.7+ configurada.",
    "Open the DecisionOps Windows tray menu and select":
      "Abre el menú de bandeja de DecisionOps en Windows y selecciona",
    "Open the DecisionOps Windows tray menu and select PostgreSQL 18.7+ Profiles or System Diagnostics to verify the database service and connection profile.":
      "Abre el menú de bandeja de DecisionOps en Windows y selecciona Perfiles PostgreSQL 18.7+ o Diagnóstico del sistema para verificar el servicio de base de datos y el perfil de conexión.",
    "PostgreSQL 18.7+ Profiles": "Perfiles PostgreSQL 18.7+",
    "System Diagnostics": "Diagnóstico del sistema",
    "or": "o",
    "to verify the database service and connection profile.":
      "para verificar el servicio de base de datos y el perfil de conexión.",
    "Retry connection": "Reintentar conexión",
    "Queue action unavailable": "Acción de cola no disponible",
    "Go back and refresh": "Volver y actualizar",
    "Access denied": "Acceso denegado",
    "You do not have permission to perform this action.": "No tienes permisos para realizar esta acción.",
    "Sign in with an Administrator account or return to the main workspace.":
      "Inicia sesión con una cuenta de Administrador o regresa al espacio de trabajo principal.",
    "Page not found": "Página no encontrada",
    "The requested page or resource does not exist in this workspace.":
      "La página o recurso solicitado no existe en este espacio de trabajo.",
    "Check the address or return to the backlog to continue working.":
      "Verifica la dirección o regresa a pendientes para continuar trabajando.",
    "Unexpected server error": "Error inesperado del servidor",
    "DecisionOps encountered an internal error while processing your request.":
      "DecisionOps encontró un error interno al procesar tu solicitud.",
    "Retry the operation or open the logs folder from the DecisionOps tray menu for technical details.":
      "Reintenta la operación o abre la carpeta de registros desde el menú de bandeja de DecisionOps para consultar los detalles técnicos.",

    // Backend Messages, Validation & Audit Actions
    "Case assigned to you.": "Caso asignado a ti.",
    "Case returned to the queue.": "Caso devuelto a la cola.",
    "Case completed.": "Caso completado.",
    "Case deferred.": "Caso diferido.",
    "Initial setup was already completed. Please sign in.": "La configuración inicial ya se completó. Inicia sesión.",
    "Initial setup has already been completed.": "La configuración inicial ya se ha completado.",
    "Invalid password reset input.": "Datos de restablecimiento de contraseña inválidos.",
    "Unsupported user management action.": "Acción de gestión de usuarios no soportada.",
    "Your password has been updated.": "Tu contraseña ha sido actualizada.",
    "Invalid remote access credential.": "Credencial de acceso remoto inválida.",
    "Administrator privileges are required to manage users.": "Se requieren privilegios de Administrador para gestionar usuarios.",
    "Username is required.": "El nombre de usuario es obligatorio.",
    "Invalid user role.": "Rol de usuario inválido.",
    "Invalid role.": "Rol inválido.",
    "A user with this username already exists.": "Ya existe un usuario con este nombre.",
    "Use a username without spaces.": "Usa un nombre de usuario sin espacios.",
    "Passwords do not match.": "Las contraseñas no coinciden.",
    "You cannot deactivate your own active session.": "No puedes desactivar tu propia sesión activa.",
    "Cannot deactivate the last active administrator.": "No se puede desactivar al último administrador activo.",
    "You cannot remove your own administrator role.": "No puedes quitarte tu propio rol de administrador.",
    "Cannot demote the last active administrator.": "No se puede degradar al último administrador activo.",
    "CSV exceeds the 2 MiB limit.": "El archivo CSV supera el límite de 2 MiB.",
    "CSV header must match the documented column order.": "El encabezado del CSV debe coincidir con el orden de columnas documentado.",
    "CSV exceeds the 10,000 row limit.": "El archivo CSV supera el límite de 10,000 filas.",
    "CSV must be well-formed UTF-8.": "El archivo CSV debe estar codificado correctamente en UTF-8.",
    "Use printable characters.": "Usa caracteres imprimibles.",
    "Choose a reference year between 1900 and 2100.": "Elige un año de referencia entre 1900 y 2100.",
    "Enter the actual effort in minutes.": "Ingresa el esfuerzo real en minutos.",
    "Enter a reason for deferring this case.": "Ingresa un motivo para diferir este caso.",
    "Select a policy and a day within the simulation horizon.": "Selecciona una política y un día dentro del horizonte de simulación.",
    "Select a supported objective.": "Selecciona un objetivo compatible.",
    "This day was already published using another policy.": "Este día ya fue publicado con otra política.",
    "The optimized plan is stale. Create and review a new simulation.": "El plan optimizado está desactualizado. Crea y revisa una nueva simulación.",
    "A selected case is closed or reserved. Create and review a new simulation.": "Un caso seleccionado está cerrado o reservado. Crea y revisa una nueva simulación.",
    "This day has no available open cases to publish.": "Este día no tiene casos abiertos disponibles para publicar.",
    "Day 1 was already published using another policy.": "El día 1 ya fue publicado con otra política.",
    "The selected objective has no feasible cases to publish.": "El objetivo seleccionado no tiene casos viables para publicar.",
    "This work item is no longer active.": "Este elemento de trabajo ya no está activo.",
    "Another operator is working on this case.": "Otro operador está trabajando en este caso.",
    "Refresh the queue before changing this work item.": "Actualiza la cola antes de modificar este elemento de trabajo.",
    "Please enter a correct username and password. Note that both fields may be case-sensitive.":
      "Ingresa un usuario y contraseña correctos. Ten en cuenta que ambos campos distinguen mayúsculas y minúsculas.",
    "This field is required.": "Este campo es obligatorio.",
    "Enter a valid email address.": "Ingresa una dirección de correo electrónico válida.",
    "Your old password was entered incorrectly. Please enter it again.":
      "Tu contraseña actual es incorrecta. Ingrésala nuevamente.",
    "The two password fields didn’t match.": "Los dos campos de contraseña no coinciden.",
    "The two password fields didn't match.": "Los dos campos de contraseña no coinciden.",
    "This password is too common.": "Esta contraseña es demasiado común.",
    "This password is entirely numeric.": "Esta contraseña es completamente numérica.",
    "The password is too similar to the username.": "La contraseña es demasiado similar al nombre de usuario.",
    "The password is too similar to the email address.": "La contraseña es demasiado similar al correo electrónico.",
    "Your password can’t be too similar to your other personal information.":
      "Tu contraseña no puede ser demasiado similar a tu otra información personal.",
    "Your password must contain at least 8 characters.":
      "Tu contraseña debe contener al menos 8 caracteres.",
    "Your password can’t be a commonly used password.":
      "Tu contraseña no puede ser una contraseña de uso común.",
    "Your password can’t be entirely numeric.":
      "Tu contraseña no puede ser completamente numérica.",
    "Queue views": "Vistas de cola",
    "Impact points versus cases finished on time. Values are listed below.":
      "Puntos de impacto frente a casos terminados a tiempo. Los valores se muestran abajo.",
    "Interface language": "Idioma de la interfaz",
    "Color theme": "Tema de color",
    "bootstrap_admin": "Administrador inicial creado",
    "create_user": "Usuario creado",
    "activate_user": "Usuario activado",
    "deactivate_user": "Usuario desactivado",
    "change_role": "Rol actualizado",
    "reset_password": "Contraseña restablecida",
    "change_own_password": "Contraseña propia actualizada",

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
    "Download CSV template": "Descargar plantilla CSV",
    "Load sample backlog": "Cargar backlog de muestra",
    "Export day plan CSV": "Exportar plan diario CSV",
    "Enter as Demo Operator (1 click)": "Entrar como Operador Demo (1 clic)",
    "Public demo sandbox — do not upload confidential operational data.": "Sandbox público de demostración: no subas datos operativos confidenciales.",
    "Quick start guide (3 steps)": "Guía rápida de uso (3 pasos)",
    "Sign in (or open Demo mode) and load a sample backlog in 1 click under Imports.": "Inicia sesión (o abre el modo Demo) y carga un backlog de muestra en 1 clic desde Importaciones.",
    "Open Simulations to compare FIFO, Weighted and SLA-Aware policies on your backlog snapshot.": "Abre Simulaciones para comparar las políticas FIFO, Ponderada y Orientada a SLA sobre tu backlog.",
    "Launch First-day capacity to test live What-If capacity sliders, Monte Carlo risk and CSV export.": "Abre Capacidad del primer día para probar el control What-If en vivo, riesgo Monte Carlo y exportación CSV.",
    "Live What-If capacity slider": "Control deslizante What-If de capacidad",
    "Adjust daily capacity (minutes) without reloading": "Ajusta la capacidad diaria (minutos) sin recargar",
    "Move the slider to evaluate strategies in real time.": "Mueve el control para evaluar estrategias en tiempo real.",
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
    "Historical actual/planned ratios:": "Ratios históricos real/planificado:",
    "Multiple gaps:": "Múltiples huecos:",
    "using default ±20% effort uncertainty (no completed execution history yet).":
      "usando incertidumbre base de ±20% (aún sin historial de ejecución completado).",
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
    [/^System & Database — DecisionOps$/, function () { return "Sistema y base de datos — DecisionOps"; }],
    [/^Database unavailable — DecisionOps$/, function () { return "Base de datos no disponible — DecisionOps"; }],
    [/^User management — DecisionOps$/, function () { return "Gestión de usuarios — DecisionOps"; }],
    [/^Account security — DecisionOps$/, function () { return "Seguridad de cuenta — DecisionOps"; }],
    [/^My account — DecisionOps$/, function () { return "Mi cuenta — DecisionOps"; }],
    [/^Sign in — DecisionOps$/, function () { return "Iniciar sesión — DecisionOps"; }],
    [/^Initial Administrator Setup — DecisionOps$/, function () { return "Configuración inicial de administrador — DecisionOps"; }],
    [/^Remote access verification — DecisionOps$/, function () { return "Verificación de acceso remoto — DecisionOps"; }],
    [/^Queue action — DecisionOps$/, function () { return "Acción de cola — DecisionOps"; }],
    [/^Access denied — DecisionOps$/, function () { return "Acceso denegado — DecisionOps"; }],
    [/^Page not found — DecisionOps$/, function () { return "Página no encontrada — DecisionOps"; }],
    [/^Server error — DecisionOps$/, function () { return "Error del servidor — DecisionOps"; }],

    // System status, Users & Dynamic Backend Messages
    [
      /^Read-only operational status for PostgreSQL ([^+]+)\+ connectivity, workspace totals, and opt-in Cloudflare remote access\. Database credentials are never shown in the browser\.$/,
      function (_, ver) {
        return "Estado operativo de solo lectura para la conectividad con PostgreSQL " + ver + "+, totales del espacio de trabajo y acceso remoto opcional por Cloudflare. Las credenciales de base de datos nunca se muestran en el navegador.";
      },
    ],
    [/^Connected \(([^)]+)\)$/, function (_, ver) { return "Conectado (" + ver + ")"; }],
    [/^Workspace accounts \((\d+)\)$/, function (_, n) { return "Cuentas del espacio de trabajo (" + n + ")"; }],
    [
      /^Administrator account '([^']+)' created\. Welcome to DecisionOps\.$/,
      function (_, u) { return "Cuenta de administrador '" + u + "' creada. Bienvenido a DecisionOps."; },
    ],
    [
      /^Account '([^']+)' created successfully\.$/,
      function (_, u) { return "Cuenta '" + u + "' creada correctamente."; },
    ],
    [
      /^Account '([^']+)' activated\.$/,
      function (_, u) { return "Cuenta '" + u + "' activada."; },
    ],
    [
      /^Account '([^']+)' deactivated\.$/,
      function (_, u) { return "Cuenta '" + u + "' desactivada."; },
    ],
    [
      /^Account '([^']+)' updated to (Administrator|Operator)\.$/,
      function (_, u, r) { return "Cuenta '" + u + "' actualizada a " + (r === "Administrator" ? "Administrador" : "Operador") + "."; },
    ],
    [
      /^Password updated for '([^']+)'\.$/,
      function (_, u) { return "Contraseña actualizada para '" + u + "'."; },
    ],
    [
      /^This password is too short\. It must contain at least (\d+) characters\.$/,
      function (_, n) { return "Esta contraseña es demasiado corta. Debe contener al menos " + n + " caracteres."; },
    ],
    [
      /^This plan overlaps shared capacity in queue (\d+)\.(.*)$/,
      function (_, qid) { return "Este plan se solapa con capacidad compartida en la cola " + qid + "."; },
    ],
    [/^(\d+) to (\d+) UTC \((\d+) min\)$/, function (_, a, b, m) { return a + " a " + b + " UTC (" + m + " min)"; }],
    [/^(.+?) to (.+?) UTC \((\d+) min\)$/, function (_, a, b, m) { return a + " a " + b + " UTC (" + m + " min)"; }],
    [/^(.+?) planned$/, function (_, ts) { return ts + " planificado"; }],
    [/^(.+?) logged$/, function (_, ts) { return ts + " registrado"; }],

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

  function getCsrfToken() {
    var meta = document.querySelector && document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.getAttribute("content") && meta.getAttribute("content") !== "NOTPROVIDED") {
      return meta.getAttribute("content");
    }
    var m = (document.cookie || "").match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function syncLangToServer(lang) {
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
        body: JSON.stringify({ language: lang }),
      }).catch(function () {});
    } catch (e) {}
  }

  function loadLang() {
    var root = document.documentElement;
    var ds = root ? root.dataset || {} : {};
    var serverLang = ds.defaultLang;
    var hasUser = Boolean(ds.user);
    var persisted = ds.prefsPersisted === "1";

    if ((hasUser || persisted) && VALID[serverLang]) {
      return serverLang;
    }
    try {
      var saved = window.localStorage.getItem(STORAGE_KEY);
      if (VALID[saved]) return saved;
    } catch (e) {}
    var cookieMatch = (document.cookie || "").match(/(?:^|;\s*)decisionops_lang=([^;]+)/);
    if (cookieMatch && VALID[decodeURIComponent(cookieMatch[1])]) {
      return decodeURIComponent(cookieMatch[1]);
    }
    if (VALID[serverLang]) return serverLang;
    try {
      var navLang = (window.navigator && window.navigator.language) || "";
      if (navLang.toLowerCase().indexOf("es") === 0) return "es";
    } catch (e) {}
    return "en";
  }

  function saveLang(lang, syncServer) {
    try { window.localStorage.setItem(STORAGE_KEY, lang); } catch (e) {}
    try { document.cookie = "decisionops_lang=" + encodeURIComponent(lang) + "; Path=/; Max-Age=31536000; SameSite=Lax"; } catch (e) {}
    if (syncServer !== false) {
      syncLangToServer(lang);
    }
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

  function applyLanguage(lang, persist, syncServer) {
    var normalized = VALID[lang] ? lang : "en";
    currentLang = normalized;
    document.documentElement.lang = normalized;
    document.documentElement.dataset.lang = normalized;
    if (persist) saveLang(normalized, syncServer);
    if (typeof document.title === "string") {
      if (originalTitle === null) {
        originalTitle = document.title === "Base de datos no disponible — DecisionOps"
          ? "Database unavailable — DecisionOps"
          : document.title;
      }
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
    setLanguage: function (lang, syncServer) { applyLanguage(lang, true, syncServer !== false); },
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
