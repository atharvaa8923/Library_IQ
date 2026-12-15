# LibraryIQ: Architecture, Data Model and Demo Guide

## 1. Business problem

A public library network of 8 branches stores its data in separate places:

* the **Integrated Library System** (MySQL) holds circulation transactions,
* the **engagement platform** (MongoDB) holds feedback, e-library logs, programs and policy documents,
* **external files** hold census demographics, publisher metadata and holidays.

Managers currently combine spreadsheets by hand. They cannot easily answer questions like these:

* Which branches under-perform relative to their catchment population?
* Where should the materials budget go? Which categories have holds-per-copy above the purchase trigger?
* Which members are about to lapse, and what do members complain about?
* What does policy say about X?

## 2. Source systems

### MySQL `library_ops` (3NF)
`branches` 1–* `members`, `copies`, `loans`; `authors`/`publishers` 1–* `titles` 1–* `copies` 1–* `loans` 1–* `fines`;
`titles` 1–* `holds`; `audit_log` (filled by triggers).

| Object | Purpose |
|---|---|
| `fn_overdue_fine(due, returned, type)` | 0.25 per day, capped at 10.00. Child and Senior members are fine-free (POL-002). |
| `fn_member_borrow_limit(member)` | 10, 15 or 30 items depending on membership type (POL-001). |
| `sp_checkout` | Transactional checkout. Checks that the copy is available, the member is active and under the borrowing limit. Raises `SIGNAL` errors otherwise. |
| `sp_return` | Marks a loan as returned. This fires the return trigger. |
| `trg_loans_after_insert` / `trg_loans_after_return` | Update the copy status, assess the overdue fine and write an audit entry. |
| `trg_members_before_insert` | Normalises and validates the email address. |

### MongoDB `library_engagement`
| Collection | Shape | Indexes |
|---|---|---|
| `feedback` | `{feedback_id, member:{card_number, anonymous}, branch_code, channel, submitted_at, rating, topic, text, tags[], response:{status, staff_id, responded_at}}` | compound (branch, date), text |
| `digital_sessions` | `{session_id, card_number, started_at, platform:{type, device, app_version}, geo:{branch_wifi}, events:[{type, ts, isbn?, query?, duration_min?}]}` | card, date, multikey `events.isbn` |
| `program_events` | `{event_id, branch_code, title, category, age_group, schedule:{}, attendance:{registered, attended, waitlist}, survey:{}, presenters:[]}` | unique event_id |
| `knowledge_docs` | 14 policies, procedures and FAQs | unique doc_id, text |
| `kb_chunks` | RAG chunks plus embedding vectors | doc_id, source |

### External files
`census_branch_demographics.csv` (population, income, age mix, % without internet; branch IDs in mixed formats),
`publisher_catalog.xlsx` (ISBN-10 and hyphenated ISBNs, page counts, subjects, award flags, duplicates),
`public_holidays.csv`.

## 3. Warehouse (PostgreSQL `library_dw`)

**Star schema `dw`**

| Table | Grain / content | Key sources |
|---|---|---|
| `dim_date` | one row per day; holiday, weekend and school-term flags | generated + holidays CSV |
| `dim_branch` | branch plus catchment demographics | MySQL + census CSV |
| `dim_member` | one row per *deduplicated* person; age band, tenure (no names or contact details, per POL-008) | MySQL |
| `dim_title` | title plus author/publisher, page count, subjects, award flag, copies owned | MySQL + publisher XLSX |
| `dim_program` | library program session | MongoDB |
| `fact_loans` | one row per loan: loan days, days overdue, renewals | MySQL |
| `fact_fines` | one row per fine: amount, amount paid, waived, days to pay | MySQL |
| `fact_holds` | one row per hold: wait days | MySQL |
| `fact_digital_activity` | one row per e-library event (from the `$unwind` of `events[]`) | MongoDB |
| `fact_feedback` | one row per feedback item: rating, sentiment, response hours | MongoDB |
| `fact_program_attendance` | one row per program session: fill rate, survey score, cost | MongoDB |
| `ml_member_scores` | lapse probability, risk band, segment | ML |

**Views:** `v_branch_monthly_kpis` (includes checkouts per 1,000 residents), `v_title_demand` (holds per copy, turnover,
`RANK() OVER (PARTITION BY category)`), `v_member_engagement` (360° view of a member), `v_feedback_summary`,
`v_program_performance`, and the materialized view `mv_monthly_usage_mix`.

**Other schemas:** `staging.stg_*` stores the raw extracts for each run, so they can be traced and audited.
`audit.etl_runs`, `audit.dq_issues` and `audit.nl_query_log` hold the run history, data-quality log and AI query log.

## 4. Key design decisions

* **Surrogate keys** are assigned in the ETL. Natural keys (`member_id`, `isbn13`, `branch_code`) are kept for lineage.
* **Dedup survivorship:** the earliest join date wins. All facts, including MongoDB card numbers that belong to merged
  accounts, are re-pointed to the surviving account, so no activity is lost. The test suite checks this.
* **As-of date:** overdue days for open loans are measured to the last transaction date, not the wall-clock date, so results can be reproduced.
* **Explainable sentiment:** a lexicon score was chosen instead of a black-box model, so the result is transparent to non-technical users.
* **The LLM never writes to the database and never computes numbers.** SQL computes the figures; Llama translates questions and explains results.
* **Semantic layer before free-form SQL.** In testing with Llama 3.2 3B, free-form SQL generation produced plausible-looking
  but invalid queries. For example, it joined the pre-aggregated view `v_branch_monthly_kpis` to `fact_loans` on a
  non-existent `branch_key` and invented a `loan_date_key` column. Common business questions are therefore answered by 17 verified,
  parameterised queries (`ai/semantic.py`). Llama only selects the intent and extracts the parameters, which is a classification task
  small models do reliably. Free-form generation remains as the fallback, with an `EXPLAIN` pre-check and column-aware repair.
* **Hybrid retrieval with query routing.** Feedback chunks share everyday vocabulary ("fines", "copies") with policies and
  crowded them out under keyword search. Routing opinion questions to feedback, and everything else to policies, raised
  keyword-only top-5 retrieval on the benchmark from 8/10 to 9/10. Embedding and keyword rankings are fused with RRF.
* **Retrieval fallback:** if the embedding model is unavailable, RAG switches to a TF-IDF index, so the system still works offline.

## 5. Insights the data supports (examples to show in the demo)

* Digital share of usage grew from about 9.5% to about 16% over the period. Physical loans peak in July and August.
* BR003 (Eastside) and BR005 (Millbrook) have the most negative feedback, driven by digital services. BR003 also has the
  highest share of households without internet (21%). This links to the digital-inclusion actions in POL-011.
* Graphic Novels and Picture Books have the highest holds per copy, which supports POL-004 purchase triggers and POL-005 budget review.
* Central Library has the lowest checkouts per 1,000 residents even though it has the highest total. A smaller branch (Millbrook) has the highest per-capita use.
* About 700 members are high lapse risk. Days since the last loan is the strongest predictor.

## 6. Suggested 20–25-minute demo script

1. `docker compose ps` shows the three databases running. In MySQL, `CALL sp_checkout(...)` then `CALL sp_return(...)` show the triggers and the automatic fine.
2. In MongoDB, show a nested `digital_sessions` document and a `$text` search on feedback.
3. Run `python -m etl.pipeline` and show the log, the reconciliation and the DQ table in the app's **Data pipeline** tab.
4. **Dashboard** tab: KPIs, usage mix, per-capita circulation, collection pressure and sentiment heatmap.
5. **Ask the data:** *"Which branches had the highest overdue rate in 2026?"*. Open "How this was answered" to show the
   verified intent and its parameters. Then ask something outside the library, such as *"average list price of titles by format"*,
   to show Llama-generated SQL. Finally try *"delete all loans"* to show the guard blocking it.
6. **Policy & feedback Q&A:** *"Are seniors charged overdue fines?"* returns a cited answer [POL-002].
   *"What do members say about digital services at BR003?"* returns a feedback summary.
7. **AI insights:** generate the *Collection & purchasing* briefing and open the evidence tables.
8. **Member retention:** model comparison, feature importance and the high-risk member list.
9. Run `pytest` and `python -m ai.evaluate`, and show the recorded results (see `docs/verification.md`).
