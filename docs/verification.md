# LibraryIQ upgrade and verification guide

## Scope and architecture
Theme 29: public library intelligence. Stakeholders are branch managers, circulation staff and collection planners. The objective is to improve retention, circulation and digital engagement using synthetic data. MySQL operational records, MongoDB engagement documents and three external datasets feed Python staging and PostgreSQL facts/dimensions. The application exposes KPIs, ML, local Llama SQL and policy retrieval. See architecture.md for the existing model and data inventory.

## Incremental design
The pipeline reads authoritative full snapshots because source timestamps are incomplete. It applies source-key deltas to the warehouse, writing only changed rows, retaining dimension keys, deleting absent facts and committing the warehouse as a transaction. Digital events use session ID plus array position; arrays must be append-only or treated as positional snapshots. Historical dimensions are retained. This is incremental loading, not CDC or incremental extraction. Staging is still refreshed in full. A failed staging run may leave partial staging but should not replace the warehouse. Do not run concurrent source generation and ETL. Back up before the one-time legacy rebuild.

## Verification results

Executed on 2026-11-30 on fresh Docker volumes (MySQL 8.0, MongoDB 7, PostgreSQL 16) with Python 3.13 and
Python 3.9 / pandas 2.3. The LLM was **not** live in this run: the environment could not download models, so AI checks
used mocks or a stand-in Ollama HTTP server. Rows marked *Pending (live)* must be run on the demo machine.

| Test | Expected | Actual |
|---|---|---|
| Fresh `run_all.py` | All three sources loaded; reports and index built | PASS: 47,206 loans, 7,243 fines, 5,000 holds, 19,645 digital events reconciled source = target; 14 DQ issues logged; ML and index built |
| Repeat ETL, sources unchanged | Zero changed rows | PASS: `inserted/updated=0` for all 11 warehouse tables |
| Change sources, then re-run ETL | Only affected rows change; counts reconcile | PASS with a caveat: the edited hold and feedback each changed exactly 1 row and the new loan was inserted. However, the new checkout moved the as-of date (see below), so 1,493 open/overdue loan rows and 2,573 member tenure values were legitimately recomputed |
| Data-quality rules | Issues detected and logged | PASS: 14 checks in `audit.dq_issues` (duplicate members merged, ISBN repair, branch codes, dates, ratings, duplicates) |
| MySQL procedures, functions, triggers | Checkout, then late return, then automatic fine | PASS (integration tests) |
| MySQL/Mongo CRUD (`python -m evaluation.crud`) | Insert/read/update and cleanup | PASS: rows created, read, updated and removed in both stores |
| Business SQL (`03_business_queries.sql`, `05_business_queries.sql`) | All execute | PASS: 7 MySQL statements (join, nested and correlated subquery, UNION ALL) and 10 PostgreSQL queries |
| Query plans (`06_query_performance.sql`) | Index faster than sequential scan | PASS: member lookup on 122 rows took 3.8 ms with a sequential scan vs 0.6 ms with `ix_loans_member`; month range uses `ix_loans_date` |
| SQL safety | Unsafe SQL rejected; at most 200 rows | PASS: guard tests (DDL/DML, multiple statements, blocked schemas, unapproved relations via sqlglot, LIMIT capped at 200); read-only role cannot write or read `audit` |
| NL→SQL pipeline (mocked LLM) | Routing, repair, refusal | PASS: all 17 verified intents pass the sqlglot guard and execute; a wrong join is repaired using column hints; the assistant gives up cleanly after 3 attempts; destructive SQL is refused |
| RAG retrieval | Expected policy retrieved | PASS (retrieval only): keyword-only retrieval finds the expected policy in the top 5 for 9/10 questions, and hybrid retrieval with embeddings for 10/10 |
| Dashboard | All pages render; ETL refresh updates ML | PASS: browser test of all 6 tabs, including "Run ETL pipeline now", with 0 exceptions |
| Automated tests | All pass | PASS: 68 passed on Python 3.13 and on Python 3.9 |
| Live NL→SQL accuracy (`python -m ai.evaluate`, `python -m evaluation.live`) | Record pass rate | *Pending (live)* |
| Live RAG grounding and abstention | Cites the correct policy; abstains on off-topic questions | *Pending (live)*, plus a human review of every factual claim |
| Dense-embedding threshold `RAG_MIN_DENSE` | Calibrated for nomic-embed-text | *Pending (live)*: 0.35 is an initial heuristic |

### Why one new loan updates many rows
Days overdue (for open loans) and member tenure are measured to the warehouse **as-of date**, which is the latest
checkout date in the data. This keeps results reproducible on synthetic data. A checkout made today moves the as-of date
forward, so every open loan's `days_overdue` and every member's `tenure_years` really do change, and the delta load
correctly rewrites those rows. A same-day change to a returned loan, a hold or a feedback document changes only that row.
In production, you would compute time-dependent measures in views at query time to keep deltas minimal.

### RAG relevance gate (calibration evidence)
Keyword (TF-IDF) top scores were measured for 14 answerable and 6 off-topic questions. Answerable questions scored
0.041–0.237. Off-topic questions scored 0 except "orbital period of Neptune" (0.088, via "loan period") and
"stock price of Apple" (0.121, via "list price"). Because the ranges overlap, no keyword threshold can separate them. The
gate therefore only requires some keyword overlap or an embedding cosine of at least `RAG_MIN_DENSE`. Off-topic questions
that share a word are handled by the grounded prompt ("say you could not find it") and are checked by the abstention case in
`ai/evaluate.py`. Thresholds are applied to raw similarities, never to the fused (rank-based) hybrid score.

To reproduce: `python -m evaluation.crud`, `python -m ai.evaluate`, `python -m evaluation.live` and `pytest -q` after initialization. Execute the two business SQL files and performance script in the appropriate database client. Save actual outputs and timestamps. For RAG, review every factual claim against the cited passage; document-level precision/recall in the evaluation script uses a single expected document and unique retrieved IDs, not exhaustive chunk relevance labels. Thresholds are initial heuristics requiring calibration. TF-IDF fallback is lexical, not proof of semantic retrieval. Demonstrate dense Ollama embeddings. Never label citation membership as verified factual faithfulness.

## Defense (20–25 minutes)
2 min business problem; 3 min source systems; 4 min ETL and second-run delta; 3 min warehouse and plans; 3 min analytics and ML; 3 min live NL2SQL and rejection; 3 min RAG and unsupported question; 2 min combined insights; 2 min limitations and questions.

## Limitations and troubleshooting
Synthetic data cannot establish real-world model accuracy. Random holdout may overestimate future performance; validate on a later time period before operational use. Risk scores are decision support, not automatic decisions. SQL parser and read-only permissions are defense in depth, not a security proof. MongoDB is unauthenticated in the local-only development compose profile; enable authentication before shared deployment. If Ollama is unavailable, restart it and pull both models; do not present mocked results as live. If ports conflict, change host ports and .env together. Use unique local passwords and never submit .env. Existing reports are from the original submission, not rerun by this upgrade. Record actual versions and your own progress log; do not invent hours.
