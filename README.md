# SocietyTwin — AI-Powered Digital Society Twin for Türkiye

SocietyTwin is an Engineering Design II research project that aims to build a synthetic population of Türkiye from official statistics and use it for controlled, reproducible experiments with AI-powered personas. It is meant for population-level exploration and hypothesis generation, not for predicting individual behaviour.

## Project Status

- The Türkiye-only, large-scale direction comes from the latest instructor feedback; the v2 architecture was drafted in response ([docs/](docs/)).
- **Implemented:** a national pipeline in [`src/societytwin/national/`](src/societytwin/national/) with an API (`/api/v2`) and web UI: one Türkiye-wide generator (province is a dimension), source-fit validation, cohorts, personas, experiments with a stub and a MatrAIx backend, structured weighted results. See [National pipeline](#national-pipeline) and [docs/national-pipeline.md](docs/national-pipeline.md).
- **Data:** the team's TÜİK province package (33 province-level datasets, TÜİK Veri Portalı) is integrated locally under `data/raw/tuik_package/` (git-ignored, never committed). All 81 provinces have official control tables for age group × sex, marital status, education and settlement type (2025), plus 472–497 province context indicators each. Labour status and household attributes have no person-level province table and stay unavailable. The package's own documentation overstates its counts (431,071 rows and 568 indicators in the data vs 411,132 and 577 claimed); see [docs/national-pipeline.md §3](docs/national-pipeline.md#3-data).
- The first proof of concept is kept unchanged in [experiments/matraix_simulation/](experiments/matraix_simulation/): a 1,000-resident synthetic Ankara population with two personas run through a MatrAIx survey, including run3 (see [MatrAIx Simulation Experiment](#matraix-simulation-experiment)).
- Architecture decisions still require instructor and team review.

## Why Türkiye

- The instructor asked for a project focused only on Türkiye.
- TÜİK (Turkish Statistical Institute) publishes official population statistics every year down to district level (2025: 86,092,168 residents), plus survey statistics on education, employment, households, and internet use.
- Every synthetic record belongs to one of Türkiye's 81 provinces and uses TÜİK's official categories, so results can be compared with Turkish statistics.

## Core Idea

```mermaid
flowchart LR
    A["Türkiye official statistics<br/>TÜİK"] --> B["Synthetic population"]
    B --> C["Cohort sampling"]
    C --> D["Personas"]
    D --> E["Selected AI agents"]
    E --> F["Controlled experiments"]
    F --> G["Analysis and validation"]
```

Related attributes, such as age, education, and employment, are generated together so that they stay consistent with published TÜİK tables. The population is validated against official statistics before it is used.

SocietyTwin is inspired by architectural ideas from large-scale synthetic-persona systems such as MatrAIx, but it is a separate Türkiye-specific academic project.

## Population Records, Personas and AI Agents

| Level | What it is | Uses an LLM? |
|---|---|---|
| **Population record** | A lightweight synthetic record of a fictional resident of Türkiye (for example province, sex, age, education, employment status) | No |
| **Persona** | A richer description constructed from a sampled record | No |
| **Active AI agent** | A selected persona temporarily connected to an LLM for one experiment | Yes |

Population size is not the same as the number of LLM agents. A population can contain 100,000 or more records, but each experiment turns only a small, budget-limited sample into AI agents.

## Proposed MVP

The MVP aims to show one complete path from data to results:

- ingest selected official Türkiye data (TÜİK);
- generate a synthetic population with dependency-aware generation;
- build benchmark populations of 10K and 100K records;
- validate the population statistically against official tables;
- sample cohorts and construct personas;
- run a small, controlled AI experiment;
- analyse results by subgroup;
- provide a basic dashboard / playground;
- make every run reproducible (seeds, configurations, versions).

A 1M-record build is an optional scalability benchmark if time allows; the final required population scale is still an open decision. Stretch goals and the roadmap are in the [architecture report](docs/societytwin-v2-architecture.md#29-mvp).

## National Pipeline

```mermaid
flowchart LR
    A["Official TÜİK tables<br/>(standard control store)"] --> B["National generator<br/>province × age × sex root,<br/>IPF / conditional attributes,<br/>raked weights"]
    B --> C["Source-fit validation"]
    B --> D["Cohorts<br/>(seeded samples)"]
    D --> E["Personas<br/>(visible vs hidden attributes)"]
    E --> F["Scenario + task + environment<br/>reviewed plan, budget guard"]
    F --> G["Stub or MatrAIx runner"]
    G --> H["Structured responses,<br/>weighted aggregates"]
```

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-api.lock && .venv/bin/pip install -e . --no-deps
(cd frontend && npm ci)
PYTHONPATH=src .venv/bin/python -m societytwin.national build-controls
PYTHONPATH=src .venv/bin/python -m societytwin.national build-age-seeds --download   # national age calibration (public Eurostat/TÜİK data)
PYTHONPATH=src .venv/bin/python -m societytwin.national age-seeds-status             # expect "available"
PYTHONPATH=src .venv/bin/python -m societytwin.national generate --seed 42           # 100,000 records by default
./scripts/dev.sh   # http://127.0.0.1:3000
```

The TÜİK province package is not committed: copy it into `data/raw/tuik_package/` from the team branch `data-turkey`
first (commands in [data/README.md](data/README.md#setting-up-the-data-package-locally-teammates)); without it only
Ankara has source data.

Windows commands, the data workflow (how to add the TÜİK package and map indicators), the dependency model, weights,
validation tolerances, experiment execution and limitations: [docs/national-pipeline.md](docs/national-pipeline.md).

What the current data supports: for all 81 provinces, the 2025 population by age group × sex (root), marital status × sex
(15+), education × sex (15+) and settlement type × sex; the national 100K build represents 86,092,168 residents with
0 constraint violations and national record shares within sampling noise.

**Calibrated and uncalibrated populations.**
- **Why calibration is needed:** marital status and education are published per province by sex only.
- **Calibrated (default when the seed exists):** with the national age seed, the generator fits them from the national
  age × sex structure (2023 only; later years are kept for evaluation) and still matches every province margin exactly.
- **Uncalibrated:** without the seed, the former generator runs (marital status and education independent of age
  within sex).
- **The mode is always shown:** a badge in the population bar, a warning on the Population and Validation pages and in
  experiment plans, and `calibration` in the API.
- **Size:** 100,000 records is the default and recommended size (about 6 s); smaller builds lose province-level age
  patterns.
- **Further reading:** method, data roles and reproducibility in
  [statistical-accuracy-and-validation.md](docs/statistical-accuracy-and-validation.md). Labour status, household size and type have no
person-level table; socioeconomic status, income and district are not modelled. No model has been called: the stub
backend and MatrAIx's fake transport test the pipeline only, and live provider runs are off when no provider key is
configured (or when `SOCIETYTWIN_ENABLE_LIVE_EXECUTION=0`).

## MatrAIx Simulation Experiment

> Historical proof of concept, kept unchanged for reproducibility. In the UI it is **Historical Run3** in the Experiments group, and the dashboard features it as a recorded experiment.

[experiments/matraix_simulation/](experiments/matraix_simulation/) is the first working end-to-end path from TÜİK data to persona-conditioned AI responses. It uses MatrAIx as an external framework (not vendored) and tracks only SocietyTwin-specific code and small fixtures.

```mermaid
flowchart LR
    A["TÜİK Ankara 2025<br/>age × sex, marital status × sex"] --> B["1,000 synthetic Ankara residents<br/>(seed 42)"]
    B --> C["Persona adapter<br/>MatrAIx persona YAML"]
    C --> D["MatrAIx survey agent"]
    D --> E["Structured answers,<br/>tokens and cost"]
```

| Folder | Contents |
|---|---|
| `src/data_processing/` | Extraction/validation of Ankara TÜİK-derived controls |
| `src/synthetic_population/` | Deterministic Ankara population sampler and marital-status enrichment |
| `src/persona_adapter/` | Converts a synthetic resident to a MatrAIx persona YAML |
| `src/runtime/` | Smoke runner (no API calls) and two-persona A/B runner |
| `processed/`, `synthetic/`, `personas/` | Small reproducibility fixtures |

Quick start (Windows, Python 3.12, MatrAIx in a separate venv from the API per [docs/research-workbench.md](docs/research-workbench.md#optional-the-matraix-runtime)):

```powershell
py -3.12 -m venv ..\matraix-runtime
..\matraix-runtime\Scripts\python -m pip install -r experiments\matraix_simulation\requirements.txt
$env:MATRAIX_ROOT = (Resolve-Path ..\MatrAIx-Persona-8B).Path
..\matraix-runtime\Scripts\python -m pip install -e "$env:MATRAIX_ROOT" -e "$env:MATRAIX_ROOT\packages\playground"

# No API calls: verify persona/task wiring
..\matraix-runtime\Scripts\python experiments\matraix_simulation\src\runtime\run_matraix_smoke.py --matraix-root "$env:MATRAIX_ROOT"

# Prepare the A/B run (no calls); add --execute for exactly two live calls
..\matraix-runtime\Scripts\python experiments\matraix_simulation\src\runtime\run_matraix_ab.py --matraix-root "$env:MATRAIX_ROOT" --model <provider/model>
```

Live runs need a provider key in `experiments/matraix_simulation/.env` (copy `.env.example`; the file is git-ignored). Full setup, model selection, and verification notes: [experiments/matraix_simulation/README.md](experiments/matraix_simulation/README.md).

Current limitations of this experiment:

- Only the two fixed test personas (`ANK2025_000001`, `ANK2025_000183`) can be run.
- Marital status is sampled by sex only, not jointly with age; sex is not shown to the model.
- The survey is MatrAIx's example product-feedback task, not a Türkiye-specific instrument.
- Two trials are a pipeline proof-of-concept; they do not establish causality or behavioural realism.

## Research Workbench

The local web UI and API. The main pages (Dashboard, Population, Cohorts, Personas, New Experiment, University Sim, Experiments, Results, Validation, Data Sources, Settings) serve the national pipeline and placement simulator through `/api/v2`, while the **University Simulation** explorer subpages (`/university/programs`, `/candidates`, `/scenarios`, `/results`, `/compare`) run on the SQLite registry API (`/api/v2/university-registry/*`) and registry-backed placement runs, with the browser fixture kept as a labelled demo (`?source=fixture`); the Dashboard is the Türkiye-wide overview (summary, province coverage map, population snapshot, university track card, pipeline status). The original Ankara workbench (fixture builds, two fixture personas, recorded MatrAIx runs including run3) is kept under **Historical Run3** through `/api/v1`, as an experiment detail and reproducibility page. Everything works offline; MatrAIx-backed runs need an external runtime; live provider runs require a configured key (and `SOCIETYTWIN_ENABLE_LIVE_EXECUTION` unset or `1`).

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-api.lock && .venv/bin/pip install -e . --no-deps
(cd frontend && npm ci)
./scripts/dev.sh   # http://127.0.0.1:3000
```

Setup, configuration, what is implemented versus gated, and known limits: [docs/research-workbench.md](docs/research-workbench.md).

## Technology

In use: Python 3.12, FastAPI, Pydantic, PyArrow/Parquet, SQLite (registry), Next.js, TypeScript, Recharts,
pytest, Vitest, Playwright, GitHub Actions. Proposed but not adopted yet: NumPy/pandas, DuckDB, PostgreSQL, Docker.

Details and justifications: [docs/architecture.md](docs/architecture.md).

## Documentation

| Document | What it covers |
|---|---|
| [v2 architecture report](docs/societytwin-v2-architecture.md) | Full design, decisions, MVP, roadmap, open questions |
| [v2.1 technical architecture](docs/societytwin-v2.1-architecture.md) | Proposed revision of v2 (reproducibility, validation, behaviour engines) |
| [MatrAIx findings and roadmap](docs/matraix-findings-and-implementation-roadmap.md) | MatrAIx benchmark findings and implementation plan |
| [Architecture reference](docs/architecture.md) | Modules, interfaces, technology |
| [Project overview](docs/project-overview.md) | Problem, research questions, scope |
| [Persona schema](docs/persona-schema.md) | Attributes, data sources, dependencies |
| [Data strategy](docs/data-strategy.md) | TÜİK and other sources, access, licences |
| [Validation strategy](docs/validation-strategy.md) | How the population and experiments are validated |
| [Statistical accuracy and validation](docs/statistical-accuracy-and-validation.md) | Age-seeded population fitting, held-out benchmarks, survey baselines, hybrid estimator, confidence intervals, pre-registration |
| [Experiment system](docs/experiment-system.md) | Playground workflow and experiment types |
| [Ethics and limitations](docs/ethics-and-limitations.md) | Privacy, bias, and limits |
| [Methodology](docs/methodology.md) | Research methodology |
| [Sources](docs/sources.md) | Literature, reference systems, and data sources |
| [Migration plan](docs/migration-plan.md) | Changes from the earlier v1 design ([archived](docs/archive/architecture-v1-demographic.md)) |
| [Team responsibilities](docs/team-responsibilities.md) and [research integration](docs/research-integration.md) | Research roles and how they fit together |
| [Data handling](data/README.md) | Rules for the data folder |
| [National pipeline](docs/national-pipeline.md) | Türkiye-wide generator, data workflow, validation, cohorts, personas, experiments, API, limitations |
| [Research workbench](docs/research-workbench.md) | Local UI and API setup, configuration, the historical Ankara workbench, gated execution |
| [University simulation UI](docs/university-simulation-ui.md) | University program, candidate, scenario, results and comparison dashboard on the registry and placement APIs (fixture demo optional) |
| [Nationwide ÖSYM 2025 registry](docs/university-national-dataset.md) | Local-only national import, startup, simulation workflow, data-quality analysis, licensing limits |
| [Full system flow and confidence report](docs/system-overview-and-confidence-report.md) | End-to-end data, candidate, university, experiment, training and uncertainty explanation; distinguishes measured evidence from assumptions |
| [MatrAIx simulation experiment](experiments/matraix_simulation/README.md) | Setup and running of the Ankara proof-of-concept experiment |
| [Experiment results](experiments/matraix_simulation/EXPERIMENT_RESULTS.md) | Results of the two-persona A/B run (gpt-4o) |

## Team

Current research-phase responsibilities:

| Team member | Responsibility |
|---|---|
| Bejan | Project Manager / System Architect |
| Sam | Environment + Scenario/Task (previously Literature Research) |
| Pakhlavon | Technical Architecture / Technologies |
| Azra | Existing Systems / Similar Projects |
| Koray | Data + Population + Simulation Research |

Ownership of SocietyTwin v2 implementation modules has not yet been assigned.

## Data, Privacy and Limitations

- The MVP is designed to use official aggregate statistics, primarily from TÜİK, as its main data foundation. No real-person records or personally identifiable information are used.
- Synthetic personas are fictional and identified by codes, not names. SocietyTwin does not reconstruct or represent real Turkish citizens.
- SocietyTwin is for population-level research only; its results are not guaranteed predictions of real human behaviour.
- The sensitive categories defined in Türkiye's data protection law (KVKK Article 6), such as ethnic origin, religion, political opinion, and health, are excluded from the persona schema.
- No raw dataset or experiment result is committed to this repository. The only committed data are small derived fixtures for the MatrAIx experiment (processed Ankara TÜİK controls, a 1,000-record synthetic Ankara population, and two persona YAMLs) and clearly artificial test fixtures under `tests/fixtures/`; control tables, generated populations and run outputs are git-ignored.
- Source-fit validation (does the population reproduce the official tables?) is separate from behavioural validation (do AI responses resemble people?). Passing the first says nothing about the second.
- Held-out accuracy (Validation page, *Accuracy benchmarks*) is generated locally with `python -m societytwin.survey report` and is not committed. It reports each metric with its evidence type and uncertainty; there is no overall "accuracy %".
- Survey estimates combine persona responses with statistical baselines:
  - small-area model and post-stratification;
  - persona-clustered confidence intervals;
  - split-conformal prediction intervals for real values;
  - an adoption gate: persona-based estimates are used only if they beat the statistical baseline on development data.
- **Real AI survey accuracy is not established.** No real model has been evaluated. A staged, pre-registered evaluation (`python -m societytwin.survey prereg`) is ready and needs approval for paid calls or a local model.

More detail: [ethics and limitations](docs/ethics-and-limitations.md) and [data/README.md](data/README.md).
