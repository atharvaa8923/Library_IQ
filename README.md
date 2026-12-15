# LibraryIQ: Public Library & Knowledge Management Intelligence

[![Tests](https://github.com/atharvaa8923/Library_IQ/actions/workflows/tests.yml/badge.svg)](https://github.com/atharvaa8923/Library_IQ/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![Stack](https://img.shields.io/badge/stack-MySQL%20%C2%B7%20MongoDB%20%C2%B7%20PostgreSQL%20%C2%B7%20Llama-informational)

An enterprise-style data engineering and AI analytics prototype for a multi-branch public library service.
It brings together the operational library system (**MySQL**), engagement and knowledge documents (**MongoDB**)
and external files (**CSV/Excel**). These are combined into a **PostgreSQL** star-schema warehouse using **Python**
ETL. Managers can then ask questions in plain English through a **locally hosted Llama** model (Ollama):
natural-language-to-SQL through a verified semantic layer, hybrid RAG over policies and feedback,
and evidence-based briefings.

```
 MySQL library_ops          MongoDB library_engagement        data/external
 (ILS: members, titles,     (feedback, digital_sessions,      census_branch_demographics.csv
  copies, loans, fines,      program_events, knowledge_docs,  publisher_catalog.xlsx
  holds + views, procs,      kb_chunks vector index)          public_holidays.csv
  functions, triggers)               │                               │
        │  SQL joins                 │ aggregation pipelines         │ pandas readers
        └──────────────┬─────────────┴───────────────┬───────────────┘
                       ▼  Python ETL (etl/)          ▼
          validate · standardise · deduplicate · enrich · reconcile · log DQ issues
                       ▼
        PostgreSQL library_dw:  staging.* → dw.* star schema → analytical views
                       │                  audit.* (ETL runs, DQ issues, AI query log)
       ┌───────────────┼────────────────────────┬─────────────────────────┐
       ▼               ▼                        ▼                         ▼
  EDA (matplotlib)  ML (scikit-learn):    Llama via Ollama:          Streamlit app
  reports/figures   lapse prediction,     NL→SQL (guarded,           for managers
                    segmentation →        read-only role), RAG,
                    dw.ml_member_scores   AI insight briefings
```

![LibraryIQ dashboard](reports/screenshots/01_dashboard.png)

> Capstone project for *Advanced Database with AI for Data Analytics* (theme 29). All data is synthetic and generated
> reproducibly (seed 42). The final report and presentation are in [`submission/`](submission/).

## Quick start

Prerequisites: Docker, Python 3.9+ (tested on 3.9 and 3.13), and [Ollama](https://ollama.com) installed natively. The
`ollama` service in `docker-compose.yml` is an optional alternative.

```bash
git clone https://github.com/atharvaa8923/Library_IQ.git && cd Library_IQ
```

```bash
cp .env.example .env
# Edit .env and replace every CHANGE_ME value with a unique local password.
```

```bash
docker compose up -d mysql mongo postgres
```

```bash
python3 -m venv .venv && source .venv/bin/activate
```

```bash
pip install --upgrade pip && pip install -r requirements.txt
```

```bash
ollama pull llama3.2:3b && ollama pull nomic-embed-text
```

```bash
python run_all.py
```

```bash
streamlit run app/streamlit_app.py
```

`run_all.py` seeds all sources, runs the ETL, the EDA and the ML models, and builds the RAG index. Runtime depends on hardware and model availability.
You can also run each stage on its own:

| Stage | Command |
|---|---|
| Generate & seed MySQL / MongoDB / files | `python -m data_gen.generate` |
| ETL to PostgreSQL (use `--rebuild` to recreate the DDL) | `python -m etl.pipeline` |
| EDA figures → `reports/figures` | `python -m analytics.eda` |
| ML models → `dw.ml_member_scores` | `python -m analytics.ml_models` |
| Build RAG index | `python -m ai.rag --index` |
| Ask a document question from the CLI | `python -m ai.rag "Are seniors charged overdue fines?"` |
| Benchmark the assistant against real Llama → `reports/assistant_eval.csv` | `python -m ai.evaluate` |
| Scalar NL→SQL accuracy vs reference SQL → `reports/live_ai_evaluation.json` | `python -m evaluation.live` |
| MySQL + MongoDB CRUD demonstration (cleans up after itself) | `python -m evaluation.crud` |
| Tests | `pytest` |

A larger model gives better SQL. If your hardware allows it, set `LLAMA_MODEL=llama3.1:8b` in `.env`.

## How each technology is used

| Technology | Role in this project | Where |
|---|---|---|
| **MySQL** | Operational ILS with 10 tables, PKs/FKs, CHECK and UNIQUE constraints and ENUMs. Views: `v_open_loans`, `v_branch_monthly_circulation`, `v_member_outstanding_fines`. Functions: `fn_overdue_fine`, `fn_member_borrow_limit`. Procedures: `sp_checkout` (transaction with business-rule checks), `sp_return`, `sp_branch_report`. Triggers: email validation, copy status changes, automatic overdue fines, audit log. | `sql/mysql/` |
| **MongoDB** | Nested JSON documents: feedback (embedded member and response), digital sessions (an `events[]` array), program events (schedule, attendance, survey and presenters sub-documents), knowledge docs. Uses CRUD, aggregation pipelines (`$unwind`, `$project`, `$group`, `$text`), compound/text/multikey/unique indexes, and stores RAG chunk vectors. | `data_gen/generate.py`, `etl/extract.py`, `ai/rag.py` |
| **PostgreSQL** | `staging` (raw extracts), `dw` star schema (5 dimensions, 6 facts, plus the ML scores table), analytical views using CTEs and window functions (`RANK() OVER`), a materialized view, indexes, an `audit` schema, and a read-only `library_reader` role for the AI. | `sql/postgres/` |
| **Python** | Connectors, ETL, validation, deduplication, logging, reconciliation, EDA, ML, the Llama integration and the UI | `etl/`, `analytics/`, `ai/`, `app/` |
| **Llama** | NL→SQL in two stages: (1) Llama routes the question to one of 17 verified, parameterised queries (the semantic layer); (2) if none fits, Llama writes SQL, which is checked with `EXPLAIN` and repaired up to 3 times using the real column lists. Hybrid RAG with citations and a grounding check. Insight briefings built from SQL-computed evidence. | `ai/` |

## Data-quality problems handled by the ETL

The generator deliberately injects realistic issues. The pipeline detects and fixes each one, and logs it to `audit.dq_issues`:

* **Duplicate member accounts** (same person, email in different case): merged into the oldest account, as policy POL-003 requires. Facts are re-pointed to the surviving account.
* **Inconsistent branch codes** (`br-003`, `Br3`, `BR-003`): standardised to `BR003`.
* **ISBN formats** (hyphenated, ISBN-10): converted to ISBN-13 with check-digit validation.
* **Mixed date types** (BSON dates and `dd/mm/yyyy` strings) and **string-typed ratings**: parsed and cast.
* **Duplicate MongoDB documents and duplicate rows in the Excel/CSV files**: removed.
* **Card numbers with stray whitespace**: trimmed before matching.
* **Missing values**: left null and counted.
* **Source-to-target reconciliation** of row counts on every run.

## Machine learning

* **Member lapse prediction.** Features are built only from data before the cutoff date (no leakage). The label is "no physical or
  digital activity in the next 120 days". Logistic Regression and Random Forest are compared on a stratified hold-out set.
  Current results: ROC-AUC about **0.78** for both models; Random Forest is slightly ahead (exact values vary a little
  between scikit-learn versions). The main drivers are days since the last loan,
  loans in the last 365 days, and tenure.
* **Segmentation.** KMeans (k=4) groups members as Heavy readers, Digital-first, Occasional users and Dormant.
* Scores are written back to `dw.ml_member_scores`, so managers can query them through the assistant
  (e.g. *"how many high-risk members does each branch have?"*).

## AI safety & governance

* All inference runs locally (Ollama), so no library data is sent to an external API. This is consistent with policy POL-008.
* **Why a semantic layer?** Small local models such as Llama 3.2 3B often invent columns or join tables incorrectly when
  they write SQL from scratch. They are good at *classifying* a question and pulling out a few parameters. So Llama
  first picks one of 17 verified intents in `ai/semantic.py` (for example `branch_ranking` with `metric=overdue_rate`, `year=2026`).
  Each parameter is validated against whitelists or live database values (years, branch codes or names, categories,
  topics, limits) before it is placed into a tested template. Free-form SQL is the fallback for anything else. The app
  shows which path answered each question.
* NL→SQL has several layers of protection: prompt rules → a `validate_sql` guard (single SELECT/WITH only, forbidden keywords
  blocked, only the `dw` schema allowed, LIMIT enforced) → an `EXPLAIN` dry run → the `library_reader` role (SELECT-only,
  read-only by default, 15 s timeout) → a READ ONLY transaction. Destructive requests are refused, never "repaired".
  Every question is logged to `audit.nl_query_log`, together with the path that answered it.
* RAG retrieval is **hybrid**: nomic embeddings and TF-IDF keyword rankings are combined with reciprocal-rank fusion.
  Questions about opinions ("complain", "say", "feedback") search member feedback first; other questions search policies
  first. If the embedding model is unavailable, TF-IDF alone is used.
* RAG answers must cite their source documents (e.g. POL-002). The UI warns when an answer cites a document it did not
  retrieve. Citation membership is not a factual entailment test, so a human still checks claims against the passages.
* Insight briefings receive numbers that have already been computed in SQL, and are told to use only that evidence.

## Tests

* `tests/test_transform.py` covers cleaning, ISBN/branch/date standardisation, dedup, the date dimension and overdue logic.
* `tests/test_ai_units.py` covers the SQL guard (accept/reject cases), SQL extraction from model output, and RAG chunking.
* `tests/test_integration.py` covers the MySQL function, procedures and triggers (checkout → late return → automatic fine), MongoDB
  text search and aggregation, source-to-warehouse reconciliation and the read-only role. It also covers the AI layer: every
  verified intent executes, routing works, bad router output falls back, injected parameters are sanitised, a wrong
  join is repaired using column hints, the assistant gives up cleanly after 3 failed attempts, destructive SQL is blocked,
  RAG routes between policy and feedback, unbracketed citations are recognised, and retrieval survives an embedding outage.
  The LLM is mocked so the tests are deterministic.
* `python -m ai.evaluate` is the *live* check against your real Llama model: 23 NL→SQL questions, 4 unsafe requests that
  must not execute anything harmful, and 11 RAG questions (including one off-topic question where it must abstain).
  Include its summary table in your report.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `cd: no such file or directory: Library_IQ` | Clone the repository first; all commands run inside the `Library_IQ` folder. |
| `no such service: mysql` | You are in a different folder that has its own `docker-compose.yml`. `cd Library_IQ` first. |
| `port is already allocated` | Another MySQL/Postgres/Mongo is using 3306/5432/27017. Stop it (`docker ps`, then `docker stop <name>`, or `brew services stop mysql`). |
| Sidebar shows "Local Llama: not running" | Open the Ollama app or run `ollama serve`, then check `ollama list` shows `llama3.2:3b`. |
| An answer says "couldn't build a working query" | The question fell outside the verified queries and the model's SQL failed 3 times. Rephrase it with a branch, year or measure, or try `LLAMA_MODEL=llama3.1:8b`. |
| RAG answers seem off after changing the embedding model | Rebuild the index: `python -m ai.rag --index`. |

See `docs/architecture.md` for the data model, design decisions and a demo script.

## Submission documents

The `submission/` folder holds the final report covering every Section 9 deliverable
(`LibraryIQ_Final_Report.docx` and `.pdf`) and the 8-slide presentation (`LibraryIQ_Presentation.pptx`).
App screenshots are in `reports/screenshots/`. To re-capture them from your running app with Ollama on:

```bash
pip install playwright && python -m playwright install chromium
```

```bash
python scripts/capture_screenshots.py
```

## Project structure

```
├── sql/mysql/        operational schema, routines, business queries
├── sql/postgres/     staging, warehouse, views, security, business queries, query plans
├── data_gen/         synthetic data generator and policy documents
├── data/external/    census CSV, publisher catalogue XLSX, holidays CSV
├── etl/              extract, transform, incremental pipeline
├── analytics/        EDA and ML models
├── ai/               Llama client, semantic layer, NL-to-SQL, RAG, insights, live evaluation
├── evaluation/       CRUD demo and live accuracy checks
├── app/              Streamlit application
├── scripts/          screenshot capture
├── tests/            unit and integration tests
├── reports/          figures, screenshots, KPI and ML summaries
├── docs/             architecture, design diagrams, verification
└── submission/       final report (DOCX/PDF) and presentation (PPTX)
```

## Upgrade verification
See `docs/verification.md`. For a legacy warehouse, back up data and run `python -m etl.pipeline --rebuild` once; subsequent runs use snapshot-delta upserts. Run `python -m analytics.ml_models` after the migration.
