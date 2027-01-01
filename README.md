# DecisionOps — Planificación Operativa, Optimización con Recursos e Inteligencia de Decisiones

[![DecisionOps CI](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/alexanderlopezz26/decisionops)](https://github.com/alexanderlopezz26/decisionops/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.15](https://img.shields.io/badge/Python-3.15.2-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows x64](https://img.shields.io/badge/Portable-Windows%20x64-0078D6?logo=windows&logoColor=white)](https://github.com/alexanderlopezz26/decisionops/releases/latest)

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DecisionOps** es una plataforma *local-first* construida con **Django** y **PostgreSQL 18** que ayuda a coordinadores de operaciones a planificar trabajo real bajo restricciones de capacidad, tiempo, recursos humanos, competencias, turnos, dependencias y compromisos SLA. Permite comparar políticas y optimizadores, simular escenarios de estrés, calibrar incertidumbre con backtesting cronológico, conectar fuentes operativas, aprobar planes, distribuir trabajo y auditar la ejecución real frente a lo planificado. Incluye **interfaz bilingüe completa (Español / English)** y distribución portable autocontenida para Windows x64.

---

## Capacidades principales

| Módulo | Descripción |
| --- | --- |
| **Modelo configurable y perfiles** | Perfiles de dominio (`itsm-operations`, `field-service`, `backoffice-claims` y perfiles personalizados creables en UI), alta/edición dinámica de casos (`/cases/new/`, `/cases/{id}/`), equipos (`Team`), edición completa de recursos (`Resource` con turno, capacidad, carga máxima, habilidades, coste/hora, días laborales, bloqueos y exclusiones) y filtros de backlog por prioridad, tipo y habilidad. |
| **Planificación con recursos y conflictos** | Motor determinista que separa **restricciones duras** (habilidades, turnos, bloqueos, capacidad, dependencias DAG con detección de ciclos, SLA estricto opcional) de **preferencias blandas ajustables** (impacto, SLA, balance de carga, coste y preferencia). Incluye línea temporal visual multi-recurso, plan parcial siempre válido (`hard_violations = 0`), diagnóstico exacto de conflictos y **alternativas hipotéticas explícitas** sin relajar silenciosamente reglas duras. |
| **Comparación de políticas y optimizadores** | Conserva `FIFO`, `weighted`, `sla_aware` v1, mochila 0/1 exacta y replanificación multi-ventana **Branch-and-Bound** (**0.24 ms p95** en 12×4), y añade `exact_bnb`, `heuristic_ls` y adaptador opcional **Google OR-Tools CP-SAT** (`operations/cpsat_adapter.py`). |
| **Laboratorio de escenarios y What-If** | Preajustes rápidos de 1 clic, grupos ordenados de parámetros y **escenarios guardados persistentes (`SavedScenario`)** para comparar lado a lado ausencias de personal, cambios de turno, variación de duración, ráfagas de tareas, plazos, costes y restricciones; estabilidad del plan, pruebas de estrés (`lognormal`, `gamma`, `triangular`, `uniform` + llegadas Poisson) e integración directa del slider What-If. |
| **Calibración de incertidumbre y backtesting** | Evaluación cronológica *walk-forward* sin fuga futura (`lognormal`, `gamma`, `empirical`, `simple_moving_avg`, `simple_planned`) con Pinball P90, cobertura e IC 95 % de Wilson, Brier SLA y separación estricta entre `real_operations` y `dataset_benchmark`. |
| **Conectores operativos** | Importación **CSV y Excel (`.xlsx`)** con creación de mapeos reutilizables (`ColumnMappingPreset`), plantilla `.xlsx` descargable (`/decision-center/connectors/sample.xlsx`) y vista previa en simulación; conectores **REST API**, **Webhooks HMAC-SHA256**, **ServiceNow** y **Jira** con reintentos exponenciales acotados (`429/502/503/504`), prueba de conexión, sincronización remota de solo lectura, cursor incremental, visor de diffs `change_log`, idempotencia y bloqueo estricto de escrituras externas por defecto. |
| **Gestión operativa y Centro de Decisiones** | Flujo integrado en `/decision-center/` (importar → recursos → comparar solvers → escenarios → aprobar y publicar → medir ejecución) con resumen KPI entre colas (SLA real, tiempo medio de resolución, estabilidad, variación de esfuerzo), exportación CSV de ejecución (`/work-queues/{id}/export/`), aprobación de colas, reasignación de operador/recurso, comentarios e incidencias (`WorkItemLog`) y motivos de incumplimiento (`breach_reason`). |
| **Portable Windows x64 y arranque PG 18.7** | Paquete `DecisionOps-Portable-Windows-x64.zip` con CPython 3.15.2 embebido, lanzador nativo (`DecisionOps.exe` + WebView2), recuperación robusta de arranque en frío de PostgreSQL 18.7 (`CREATE_NEW_PROCESS_GROUP` + `CREATE_BREAKAWAY_FROM_JOB`, `pg_isready`, migraciones diferidas) y clasificación explícita de errores de infraestructura (`service_stopped`, `starting_up`, `invalid_credentials`, `unreachable_timeout`, `incompatible_version`). |

---

## Arquitectura

```mermaid
flowchart LR
    Launcher["Windows Tray Launcher\n(DecisionOps.exe + WebView2)"] --> Django["Django Web UI, Decision Center & /api/v1/\n(ES/EN + CSRF + CSP)"]
    Browser["Browser / App Window"] <--> Django
    Django --> Engine["Optimization & Resource Planning\ndecision.py · day_planning.py · multi_window.py · resource_planner.py"]
    Django --> Lab["Scenarios, Explainability & Calibration\nanalytics.py · scenario_lab.py · calibration.py"]
    Django --> Ops["Connectors, Execution Queue & Audit\ningestion.py · connectors.py · work_queue.py · replanning.py"]
    Engine & Lab & Ops <--> PG[("PostgreSQL 18.7+\nTransactions, Locks & Audit")]
```

Consulta la documentación técnica detallada:
- [ARCHITECTURE.md](ARCHITECTURE.md) *(en inglés)* y mapa offline [architecture-map.html](architecture-map.html)
- Comparación de políticas y solvers (incluyendo análisis de OR-Tools CP-SAT): [docs/SOLVER_COMPARISON.md](docs/SOLVER_COMPARISON.md) *(en inglés)*
- Calibración de incertidumbre, backtesting y supuestos SLA: [docs/UNCERTAINTY_CALIBRATION.md](docs/UNCERTAINTY_CALIBRATION.md) *(en inglés)*
- Benchmark multi-ventana: [docs/MULTI_WINDOW_BENCHMARK.md](docs/MULTI_WINDOW_BENCHMARK.md) *(en inglés)*
- Manifiesto de datasets y resultados UCI ServiceNow: [docs/DATASETS.md](docs/DATASETS.md) *(en inglés)*
- Investigación de producto y capacidades: [docs/PRODUCT_RESEARCH_AND_FEATURES.md](docs/PRODUCT_RESEARCH_AND_FEATURES.md) *(en inglés)*

---

## Resultados empíricos verificados

Validado sobre escenarios sintéticos reproducibles, benchmarks multi-recurso (`manage.py benchmark_solvers --seed 42`) y **24,918 incidentes reales de ServiceNow** (UCI #498, CC BY 4.0):

| Benchmark | Referencia | Resultado medido | Nota metodológica |
| --- | ---: | ---: | --- |
| **Sintético `normal` (seed 7)** — SLA cumplido | 4.12 % (`weighted`) | **22.00 %** (`sla_aware` v1) | +17.9 pp en 1,000 casos sintéticos |
| **Sintético `long_cases` (seed 7)** — SLA cumplido | 0.00 % (`weighted`) | **26.83 %** (`sla_aware` v1) | +26.8 pp bajo esfuerzos largos |
| **UCI ServiceNow (752 abiertos)** — SLA cumplido | 1 / 53 (1.9 %, `weighted`) | **18 / 90 (20.0 %, `sla_aware`)** | Ratio 18× (`1 → 18`) sensible a denominador pequeño y 100 % SLA imputado por prioridades ITIL; **no es una promesa comercial general** |
| **UCI ServiceNow** — Impacto total | 4,070 (`weighted`) | **5,445** (`sla_aware` v1) | +33.8 % en el mismo horizonte de 10 días × 480 min |
| **Multi-recurso `large_200x12` (seed 42)** | 58 a tiempo (`fifo`) | **89 a tiempo** (`heuristic_ls`, 308 ms) | +53 % en SLA cumplido, 0 violaciones duras, 100 % reproducible |
| **Replanificación multi-ventana (p95)** | 96.58 ms (8×3 fuerza bruta) | **0.24 ms** (12×4 Branch-and-Bound) | 100 % óptimo exacto verificado contra oráculo |
| **Backtesting cronológico UCI (970 casos)** | 31.74 Pinball P90 (`simple_planned`) | **12.12–13.10** (`empirical`/`gamma`/`lognormal`) | Reducción de 58.7–61.8 % en pérdida Pinball P90; cobertura empírica 79–84 % (no garantía) |

---

## Uso rápido — Portable para Windows (sin instalación)

1. Descarga **`DecisionOps-Portable-Windows-x64.zip`** y su archivo `.sha256` desde [GitHub Releases](https://github.com/alexanderlopezz26/decisionops/releases/latest).
2. Extrae la carpeta completa y ejecuta **`DecisionOps.exe`**.
3. Configura tu conexión local o remota de PostgreSQL 18.7+ desde el asistente inicial (credenciales cifradas por usuario con DPAPI).

---

## Inicio rápido para desarrollo (código fuente)

Requiere **CPython 3.15** y **PostgreSQL 18.7+** (ver [.env.example](.env.example)):

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip --isolated install --only-binary=:all: --require-hashes -r requirements-windows.lock
.\.venv\Scripts\python.exe manage.py check_local_database
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Comandos reproducibles de verificación y benchmarks:

```powershell
.\scripts\verify.ps1 -OfflineTests
.\.venv\Scripts\python.exe manage.py benchmark_solvers --settings=config.test_sqlite
.\.venv\Scripts\python.exe manage.py calibrate_uncertainty --dataset --settings=config.test_sqlite
.\.venv\Scripts\python.exe manage.py evaluate_real_dataset --settings=config.test_sqlite
```

---

## API REST (`/api/v1/`)

Autenticada con sesión Django y `X-CSRFToken` en escrituras (o firma `X-DecisionOps-Signature` HMAC-SHA256 en webhooks entrantes):

| Método | Ruta | Propósito |
| --- | --- | --- |
| `GET` | `/api/v1/cases/` y `/api/v1/cases/{id}/` | Backlog y detalle (`status`, `category`, `due_before`) |
| `GET`, `POST` | `/api/v1/imports/` y `/api/v1/imports/{id}/` | Historial, subida CSV idempotente y rechazos paginados |
| `GET`, `POST` | `/api/v1/simulations/` y `/api/v1/simulations/{id}/` | Comparaciones de políticas, métricas y versiones |
| `GET` | `/api/v1/simulations/{id}/results/` y `/export/` | Rankings y descarga CSV (`?policy=fifo`, `weighted`, `sla_aware`) |
| `GET` | `/api/v1/simulations/{id}/day-plan/` y `/what-if/` | Plan diario óptimo, contrafactuales, sensibilidad, riesgo y What-If en vivo |
| `GET`, `POST` | `/api/v1/resources/` | Gestión de recursos humanos, turnos, habilidades y costes |
| `POST` | `/api/v1/resource-plan/` | Planificación multi-recurso con restricciones duras/blandas y diagnóstico de conflictos |
| `POST` | `/api/v1/scenario-lab/` | Comparación Base vs Escenario, estabilidad y prueba de estrés estocástica |
| `GET` | `/api/v1/calibration/` | Backtesting cronológico de operaciones reales (`data_source=real_operations`) |
| `POST` | `/api/v1/connectors/{id}/webhook/` | Recepción idempotente de webhooks verificados con HMAC-SHA256 |
| `GET`, `POST` | `/api/v1/ui-preferences/` | Preferencias persistidas de idioma (ES/EN) y tema |

---

## Pruebas, respaldo y CI

- **CI (`.github/workflows/ci.yml`)**: ejecuta **Ruff**, **Bandit SAST (`-lll -q`)**, `pip check`, compilación Python, parseo PowerShell, chequeos/migraciones sobre **PostgreSQL 18**, suite completa `pytest` con **cobertura ≥ 80 %** (incluyendo pruebas de concurrencia), benchmark determinista de políticas y smoke test del paquete portable Windows x64.
- **Respaldo verificado**: utiliza `pg_dump --format=custom` junto con `manage.py recovery_manifest` para confirmar conteos y digests de tablas antes y después de restaurar.
- **Despliegue web / Docker con HTTPS**: detrás de un proxy TLS (Render, AWS ALB, Nginx o Cloudflare), configura `DECISIONOPS_HTTPS_ONLY=1`, `DECISIONOPS_ALLOWED_HOSTS=<tu-dominio>` y `DATABASE_URL=postgresql://...` (soporta `${PORT:-8000}`; mantiene `0` por defecto en local).

Consulta [CHANGELOG.md](CHANGELOG.md) *(en inglés)* y [SECURITY.md](SECURITY.md) *(en inglés)*. Licencia [MIT](LICENSE).
