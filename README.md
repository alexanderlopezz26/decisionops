# DecisionOps — Planificación Operativa, Simulación SLA y Auditoría de Ejecución

[![DecisionOps CI](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml/badge.svg)](https://github.com/alexanderlopezz26/decisionops/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/alexanderlopezz26/decisionops)](https://github.com/alexanderlopezz26/decisionops/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.15](https://img.shields.io/badge/Python-3.15.2-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows x64](https://img.shields.io/badge/Portable-Windows%20x64-0078D6?logo=windows&logoColor=white)](https://github.com/alexanderlopezz26/decisionops/releases/latest)

**Idioma / Language:** [Español](README.md) · [English](README.en.md)

**DecisionOps** es una plataforma *local-first* construida con **Django** y **PostgreSQL 18** que ayuda a coordinadores de operaciones a decidir qué casos caben en una jornada con capacidad limitada, simular políticas de priorización (`FIFO`, `weighted` y `sla_aware`), explicar determinísticamente cada inclusión/exclusión (*contrafactuales*), publicar colas de trabajo compartidas y auditar la ejecución real del equipo. Incluye **interfaz bilingüe completa (Español / English)** y distribución portable autocontenida para Windows x64.

---

## Capacidades principales

| Módulo | Descripción |
| --- | --- |
| **Ingesta CSV auditable** | Importación idempotente (hasta 2 MiB / 10,000 filas) con validación fila a fila y registro detallado de rechazos (`invalid_impact`, etc.). |
| **Simulación de políticas** | Comparación determinista de `FIFO`, `weighted` y **`sla_aware` v1** (distingue casos rescatables de vencidos), más métricas de volumen, SLA cumplido e impacto. |
| **Optimización exacta y replanificación** | Selección exacta de jornada (mochila 0/1) y replanificación multi-ventana mediante **Branch-and-Bound** (**0.24 ms p95** en 12 casos × 4 ventanas vs. 96.58 ms por fuerza bruta). |
| **Explicabilidad y análisis de riesgo** | Contrafactuales deterministas por caso excluido, sensibilidad de capacidad (`-20 %` a `+20 %`) y prueba de estrés **Monte Carlo LogNormal** calibrada con tiempos reales históricos. |
| **Cola compartida y trazabilidad** | Publicación transaccional por día (con bloqueos en PostgreSQL), toma/devolución/aplazamiento/cierre de `WorkItem`, y respaldo verificado mediante `recovery_manifest`. |
| **Portable Windows x64 (ES / EN)** | Paquete `DecisionOps-Portable-Windows-x64.zip` con CPython 3.15.2 embebido y lanzador nativo de bandeja (`DecisionOps.exe` + WebView2). |

---

## Arquitectura

```mermaid
flowchart LR
    Launcher["Windows Tray Launcher\n(DecisionOps.exe + WebView2)"] --> Django["Django Web UI & /api/v1/\n(ES/EN + CSRF + CSP)"]
    Browser["Browser / App Window"] <--> Django
    Django --> Engine["Scheduling & Optimization\ndecision.py · day_planning.py · multi_window.py"]
    Django --> Analytics["Explainability & Risk\nanalytics.py (Counterfactuals + Monte Carlo)"]
    Django --> Queue["Execution & Audit\ningestion.py · work_queue.py · replanning.py"]
    Engine & Analytics & Queue <--> PG[("PostgreSQL 18\nTransactions, Locks & Audit")]
```

Consulta la arquitectura detallada en [ARCHITECTURE.md](ARCHITECTURE.md) *(en inglés)*, el mapa navegable offline en [architecture-map.html](architecture-map.html), el benchmark multi-ventana en [docs/MULTI_WINDOW_BENCHMARK.md](docs/MULTI_WINDOW_BENCHMARK.md) *(en inglés)*, el manifiesto de datasets en [docs/DATASETS.md](docs/DATASETS.md) *(en inglés)* y las características técnicas en [docs/PRODUCT_RESEARCH_AND_FEATURES.md](docs/PRODUCT_RESEARCH_AND_FEATURES.md) *(en inglés)*.

---

## Resultados empíricos verificados

Validado sobre escenarios sintéticos reproducibles y sobre **24,918 incidentes reales de ServiceNow** (UCI #498, CC BY 4.0):

| Benchmark | Política `weighted` | Política `sla_aware` v1 | Mejora |
| --- | ---: | ---: | ---: |
| **Sintético `normal` (seed 7)** — SLA cumplido | 4.12 % | **22.00 %** | **5.3×** |
| **Sintético `long_cases` (seed 7)** — SLA cumplido | 0.00 % | **26.83 %** | **+26.8 pp** |
| **UCI ServiceNow real (752 abiertos)** — SLA cumplido | 1.90 % | **20.00 %** | **18× casos a tiempo** |
| **UCI ServiceNow real** — Impacto total | 4,070 | **5,445** | **+33.8 %** |
| **Replanificación multi-ventana (p95)** | 96.58 ms (8×3 fuerza bruta) | **0.24 ms (12×4 Branch-and-Bound)** | **100 % óptimo exacto** |

---

## Uso rápido — Portable para Windows (sin instalación)

1. Descarga **`DecisionOps-Portable-Windows-x64.zip`** y su archivo `.sha256` desde [GitHub Releases](https://github.com/alexanderlopezz26/decisionops/releases/latest).
2. Extrae la carpeta completa y ejecuta **`DecisionOps.exe`**.
3. Configura tu conexión local o remota de PostgreSQL 18 desde el asistente inicial (credenciales cifradas por usuario con DPAPI).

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

Para generar un lote de demostración y probar la suite offline en SQLite:

```powershell
.\.venv\Scripts\python.exe manage.py generate_cases data/demo-cases.csv --seed 7
.\scripts\verify.ps1 -OfflineTests
```

---

## API REST (`/api/v1/`)

Autenticada con sesión Django y `X-CSRFToken` en escrituras (listas paginadas de 25 elementos):

| Método | Ruta | Propósito |
| --- | --- | --- |
| `GET` | `/api/v1/cases/` y `/api/v1/cases/{id}/` | Backlog y detalle (filtros `status`, `category`, `due_before`) |
| `GET`, `POST` | `/api/v1/imports/` y `/api/v1/imports/{id}/` | Historial, subida CSV idempotente y rechazos paginados |
| `GET`, `POST` | `/api/v1/simulations/` y `/api/v1/simulations/{id}/` | Comparaciones de políticas, métricas y versiones |
| `GET` | `/api/v1/simulations/{id}/results/` y `/export/` | Rankings y descarga CSV (`?policy=fifo`, `weighted`, `sla_aware`) |
| `GET` | `/api/v1/simulations/{id}/day-plan/` | Plan diario óptimo, explicabilidad, sensibilidad y riesgo |
| `GET`, `POST` | `/api/v1/ui-preferences/` | Preferencias locales de idioma (ES/EN) y tema |

---

## Pruebas, respaldo y CI

- **CI (`.github/workflows/ci.yml`)**: ejecuta **Ruff**, `pip check`, compilación Python, parseo PowerShell, chequeos/migraciones sobre **PostgreSQL 18**, suite `pytest` con **cobertura ≥ 80 %** (incluyendo pruebas de concurrencia), benchmark determinista de políticas y smoke test del paquete portable Windows x64.
- **Respaldo verificado**: utiliza `pg_dump --format=custom` junto con `manage.py recovery_manifest` para confirmar conteos y digests de tablas antes y después de restaurar.
- **Despliegue web / Docker con HTTPS**: detrás de un proxy TLS (Render, AWS ALB, Nginx o Cloudflare), configura `DECISIONOPS_HTTPS_ONLY=1`, `DECISIONOPS_ALLOWED_HOSTS=<tu-dominio>` y `DATABASE_URL=postgresql://...` (soporta `${PORT:-8000}`; mantiene `0` por defecto en local). Incluye `manage.py bootstrap_web --seed-sample`, slider What-If en vivo (`/api/v1/simulations/{id}/day-plan/what-if/`), plantilla CSV (`/imports/template/`), Bandit SAST en CI y `.github/workflows/deploy-web.yml`.

Consulta [CHANGELOG.md](CHANGELOG.md) *(en inglés)* y [SECURITY.md](SECURITY.md) *(en inglés)*. Licencia [MIT](LICENSE).
