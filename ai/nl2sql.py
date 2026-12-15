"""Natural-language-to-SQL over the PostgreSQL warehouse using a local Llama model.

Safety layers
  1. Prompt restricts the model to the dw schema and SELECT statements.
  2. `validate_sql` rejects anything that is not a single read-only SELECT/WITH on dw.*.
  3. Execution uses the `library_reader` role (SELECT-only grants, read-only transactions,
     15 s statement timeout) inside a READ ONLY transaction.
  4. Results are capped with LIMIT; every question is audited in audit.nl_query_log.
Routing: the question is first mapped by Llama to a verified query in ai/semantic.py
(reliable even with small models). Only if no intent fits does Llama write SQL itself;
that SQL is checked with EXPLAIN and repaired up to MAX_ATTEMPTS times, with the real
column lists of the referenced tables fed back to the model.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from functools import lru_cache

import pandas as pd
from sqlalchemy import text

import config
from ai import llm, semantic

log = config.get_logger("nl2sql")
MAX_ROWS = 200

GLOSSARY = """Business glossary:
- "checkouts", "loans", "circulation", "borrowing" = rows in dw.fact_loans (physical items).
- "digital borrowing" = dw.fact_digital_activity with event_type IN ('borrow_ebook','stream').
- "active member/borrower" = member with at least one loan in the period.
- "overdue rate" = AVG(is_overdue::int) on fact_loans.  "turnover" = checkouts / copies_owned.
- "holds per copy" = demand indicator; above 4 triggers purchasing (policy POL-004).
- "lapse risk / churn risk" = dw.ml_member_scores.lapse_probability (0..1) and risk_band (Low/Medium/High).
- Dates: join dw.dim_date on the *_date_key columns (YYYYMMDD integers); filter with dim_date.year / month / full_date.
- The data runs from 2024-01-01 to 2026-10-31. "Last year" = 2025, "this year" = 2026.
- Branches are identified by branch_code (BR001..BR008) and branch_name.
- Prefer the ready-made views when they answer the question:
  dw.v_branch_monthly_kpis, dw.v_title_demand, dw.v_member_engagement, dw.v_feedback_summary,
  dw.v_program_performance, dw.mv_monthly_usage_mix."""

FEW_SHOT = [
    ("Which 5 branches had the most checkouts in 2025?",
     "SELECT branch_code, branch_name, SUM(checkouts) AS checkouts FROM dw.v_branch_monthly_kpis "
     "WHERE year = 2025 GROUP BY branch_code, branch_name ORDER BY checkouts DESC LIMIT 5"),
    ("What is the overdue rate by membership type?",
     "SELECT m.membership_type, ROUND(AVG(f.is_overdue::int) * 100, 1) AS overdue_rate_pct, COUNT(*) AS loans "
     "FROM dw.fact_loans f JOIN dw.dim_member m ON m.member_key = f.member_key "
     "GROUP BY m.membership_type ORDER BY overdue_rate_pct DESC"),
    ("Which titles have the longest waiting lists relative to copies?",
     "SELECT title, author, category, copies_owned, holds, holds_per_copy FROM dw.v_title_demand "
     "WHERE copies_owned > 0 ORDER BY holds_per_copy DESC NULLS LAST LIMIT 10"),
]

FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|grant|revoke|truncate|copy|call|do|execute|prepare|"
    r"vacuum|analyze|cluster|reindex|comment|security|set|reset|listen|notify|lock|refresh|"
    r"pg_sleep|pg_read_file|pg_read_binary_file|pg_ls_dir|lo_import|lo_export|dblink|pg_terminate_backend)\b",
    re.I)
BLOCKED_SCHEMAS = re.compile(r"\b(staging|audit|pg_catalog|information_schema|public)\s*\.", re.I)


class UnsafeSQL(ValueError):
    pass


def strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def extract_sql(response: str) -> str:
    """Pull SQL out of a model response (JSON {"sql": ...}, ```sql fences, or raw)."""
    try:
        obj = json.loads(response)
        if isinstance(obj, dict) and obj.get("sql"):
            return obj["sql"].strip()
    except (json.JSONDecodeError, TypeError):
        pass
    m = re.search(r"```(?:sql)?\s*(.+?)```", response, re.S | re.I)
    sql = m.group(1) if m else response
    m = re.search(r"\b(with|select)\b.*", sql, re.S | re.I)
    return (m.group(0) if m else sql).strip()


def validate_sql(sql: str, max_rows: int = MAX_ROWS) -> str:
    """Return a safe, LIMITed version of `sql` or raise UnsafeSQL."""
    s = strip_comments(sql).strip().rstrip(";").strip()
    if not s:
        raise UnsafeSQL("Empty query")
    if ";" in s:
        raise UnsafeSQL("Only a single statement is allowed")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise UnsafeSQL("Only SELECT queries are allowed")
    # ignore string literals when scanning for keywords
    scan = re.sub(r"'(?:[^']|'')*'", "''", s)
    if m := FORBIDDEN.search(scan):
        raise UnsafeSQL(f"Forbidden keyword: {m.group(0)}")
    if m := BLOCKED_SCHEMAS.search(scan):
        raise UnsafeSQL(f"Access to schema '{m.group(1)}' is not allowed")
    if not re.search(r"\bdw\.", scan, re.I):
        raise UnsafeSQL("Query must reference warehouse tables as dw.<table>")
    # Parse every relation, including nested queries and CTEs, not just the first FROM.
    try:
        import sqlglot
        from sqlglot import exp
    except ImportError as exc:
        raise UnsafeSQL("SQL parser unavailable; install requirements.txt") from exc
    try:
        tree = sqlglot.parse_one(s, read="postgres")
    except sqlglot.errors.ParseError as exc:
        raise UnsafeSQL("Invalid SQL syntax") from exc
    if not isinstance(tree, exp.Query) or tree.find(exp.Into):
        raise UnsafeSQL("Only SELECT queries are allowed")
    allowed = {"dim_date", "dim_branch", "dim_member", "dim_title", "dim_program", "fact_loans",
               "fact_fines", "fact_holds", "fact_digital_activity", "fact_feedback", "fact_program_attendance",
               "ml_member_scores", "v_branch_monthly_kpis", "v_title_demand", "v_member_engagement",
               "v_feedback_summary", "v_program_performance", "mv_monthly_usage_mix"}
    ctes = {x.alias_or_name.lower() for x in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not table.db and table.name.lower() in ctes and isinstance(table.this, exp.Identifier):
            continue
        if table.catalog or table.db.lower() != "dw" or table.name.lower() not in allowed or not isinstance(table.this, exp.Identifier):
            raise UnsafeSQL("Only approved dw. relations are allowed")
    limit = re.search(r"\blimit\s+(\d+)\s*$", scan, re.I)
    if not limit or int(limit.group(1)) > max_rows or not tree.args.get("limit"):
        s = f"SELECT * FROM ({s}) AS q LIMIT {max_rows}"
    return s


JOIN_PATHS = """Join paths (fact -> dimension):
- dw.fact_loans: checkout_date_key/return_date_key -> dw.dim_date.date_key; member_key -> dw.dim_member;
  title_key -> dw.dim_title; branch_key -> dw.dim_branch
- dw.fact_fines: assessed_date_key -> dim_date; member_key -> dim_member; branch_key -> dim_branch; loan_id -> fact_loans
- dw.fact_holds: request_date_key -> dim_date; title_key, member_key, branch_key
- dw.fact_digital_activity: date_key -> dim_date; member_key; title_key (nullable)
- dw.fact_feedback: date_key -> dim_date; member_key (nullable); branch_key
- dw.fact_program_attendance: date_key -> dim_date; branch_key; event_id -> dw.dim_program.event_id
- dw.ml_member_scores: member_key -> dim_member
IMPORTANT: views (names starting v_ or mv_) are already aggregated and have NO *_key columns.
Query a view on its own; never join a view to a fact table. Fact tables have no year/month columns:
join dw.dim_date to filter by year."""


@lru_cache(maxsize=1)
def table_columns() -> dict[str, list[str]]:
    """{table_or_view: [columns]} for everything in dw, from the live catalog."""
    eng = config.pg_engine()
    cols = pd.read_sql("""SELECT c.relname AS table_name, a.attname AS column_name
                          FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
                          JOIN pg_namespace n ON n.oid = c.relnamespace
                          WHERE n.nspname = 'dw' AND c.relkind IN ('r', 'v', 'm') AND a.attnum > 0
                            AND NOT a.attisdropped ORDER BY c.relname, a.attnum""", eng)
    return {t: g.column_name.tolist() for t, g in cols.groupby("table_name", sort=False)}


@lru_cache(maxsize=1)
def schema_context() -> str:
    cols = table_columns()
    views = [t for t in cols if t.startswith(("v_", "mv_"))]
    tables = [t for t in cols if t not in views]
    ref = semantic.reference()
    lines = ["VIEWS (pre-aggregated, prefer these):"] + [f"  dw.{t}({', '.join(cols[t])})" for t in views]
    lines += ["TABLES:"] + [f"  dw.{t}({', '.join(cols[t])})" for t in tables]
    lines.append(f"Values: dim_title.category in {ref['categories']}; dim_title.format in "
                 "['PRINT','EBOOK','AUDIOBOOK','DVD']; fact_feedback.topic in "
                 f"{ref['topics']}; dim_member.membership_type in ['ADULT','CHILD','TEEN','SENIOR','STUDENT']; "
                 f"branch codes {list(ref['branches'])}; years {ref['years']}")
    return "\n".join(lines) + "\n\n" + JOIN_PATHS


def build_messages(question: str) -> list[dict]:
    system = ("You are a PostgreSQL expert for a public library analytics warehouse. "
              "Write ONE read-only PostgreSQL SELECT query that answers the user's question.\n"
              "Rules: use ONLY the tables and columns listed below, spelled exactly; always prefix tables with dw.; "
              "use explicit JOINs on the documented keys; round with ROUND(x::numeric, 2); add ORDER BY and "
              "LIMIT for rankings; never modify data. "
              "Respond as JSON: {\"sql\": \"...\", \"explanation\": \"one sentence\"}.\n\n"
              f"SCHEMA:\n{schema_context()}\n\n{GLOSSARY}")
    msgs = [{"role": "system", "content": system}]
    for q, s in FEW_SHOT:
        msgs += [{"role": "user", "content": q},
                 {"role": "assistant", "content": json.dumps({"sql": s, "explanation": "..."})}]
    msgs.append({"role": "user", "content": question})
    return msgs


def repair_hint(sql: str, error: str) -> str:
    """Feedback for a failed query: the DB error plus the real columns of every referenced table."""
    cols = table_columns()
    used = sorted({t for t in re.findall(r"\bdw\.(\w+)", sql or "", re.I) if t in cols})
    unknown = sorted({t for t in re.findall(r"\bdw\.(\w+)", sql or "", re.I)} - set(cols))
    parts = [f"That query failed with this PostgreSQL error: {error}"]
    if unknown:
        parts.append(f"These tables do not exist: {unknown}. Existing tables/views: {sorted(cols)}")
    for t in used:
        parts.append(f"dw.{t} has exactly these columns: {', '.join(cols[t])}")
    parts.append("Remember: views have no *_key columns and must not be joined to fact tables. "
                 'Return a corrected query as JSON {"sql": "..."}.')
    return "\n".join(parts)


@dataclass
class NLResult:
    question: str
    sql: str | None = None
    data: pd.DataFrame = field(default_factory=pd.DataFrame)
    answer: str = ""
    error: str | None = None
    attempts: int = 0
    latency_ms: int = 0
    route: str = ""              # "verified:<intent>" or "generated"
    params: dict = field(default_factory=dict)


def check_sql(sql: str) -> None:
    """Dry-run with EXPLAIN (plans the query without executing it): catches bad columns/joins cheaply."""
    eng = config.pg_engine(reader=True)
    with eng.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        conn.execute(text("EXPLAIN " + sql))


def run_sql(sql: str) -> pd.DataFrame:
    eng = config.pg_engine(reader=True)
    with eng.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        return pd.read_sql(text(sql), conn)


def _db_error(exc: Exception) -> str:
    """Short, model-readable message from a SQLAlchemy/psycopg2/pandas error."""
    orig = getattr(exc, "orig", None)
    msg = str(orig if orig is not None else exc)
    msg = re.sub(r"^Execution failed on sql .*?: ", "", msg, flags=re.S)
    return " ".join(msg.split("\n")[:3]).strip()[:400]


def summarise(question: str, sql: str, df: pd.DataFrame) -> str:
    preview = df.head(25).to_csv(index=False)
    msgs = [{"role": "system", "content":
             "You are a library business analyst. Answer the manager's question in 2-5 plain-English sentences "
             "using ONLY the numbers in the result table. Do not invent figures. Mention the most important values, "
             "and if the result is empty say so."},
            {"role": "user", "content": f"Question: {question}\nSQL used: {sql}\nResult ({len(df)} rows):\n{preview}"}]
    return llm.chat(msgs, temperature=0.2, max_tokens=350)


MAX_ATTEMPTS = 3


def _route(question: str, res: NLResult) -> bool:
    """Try the verified query library. Returns True if it produced data."""
    try:
        intent, params = semantic.parse_route(llm.chat(semantic.router_messages(question), json_mode=True,
                                                       max_tokens=200))
    except llm.LLMUnavailable:
        raise
    except Exception:
        return False
    if not intent:
        return False
    try:
        sql = validate_sql(semantic.build_sql(intent, params))
        res.data = run_sql(sql)
    except Exception as e:                       # should not happen (templates are tested) - fall back
        log.warning("verified query %s failed: %s", intent, e)
        return False
    res.sql, res.route, res.params, res.attempts = sql, f"verified:{intent}", params, 1
    return True


def _generate(question: str, res: NLResult) -> None:
    """Free-form SQL generation with EXPLAIN pre-check and guided repair."""
    msgs = build_messages(question)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        res.attempts = attempt
        raw = llm.chat(msgs, json_mode=True)
        candidate = extract_sql(raw)
        try:
            sql = validate_sql(candidate)
        except UnsafeSQL as e:
            # destructive / out-of-scope requests are refused, never "repaired"
            if FORBIDDEN.search(strip_comments(candidate)) or BLOCKED_SCHEMAS.search(candidate):
                res.error = f"Rejected by SQL guard: {e}"
                return
            error = str(e)
        else:
            try:
                check_sql(sql)
                res.data = run_sql(sql)
                res.sql, res.error, res.route = sql, None, "generated"
                return
            except Exception as e:
                error = _db_error(e)
        res.sql, res.error = candidate, error
        log.info("attempt %d failed: %s", attempt, error)
        msgs += [{"role": "assistant", "content": raw}, {"role": "user", "content": repair_hint(candidate, error)}]
    res.route = "generated"
    res.error = (f"I couldn't build a working query for that question after {MAX_ATTEMPTS} attempts "
                 f"(last database error: {res.error}). Try rephrasing it, e.g. name a branch, year or measure.")


def ask(question: str, explain: bool = True) -> NLResult:
    t0 = time.time()
    res = NLResult(question=question)
    try:
        if not _route(question, res):
            _generate(question, res)
        if res.error is None and explain:
            res.answer = summarise(question, res.sql, res.data)
    except llm.LLMUnavailable as e:
        res.error = str(e)
    res.latency_ms = int((time.time() - t0) * 1000)
    _audit(res)
    return res


def _audit(res: NLResult):
    try:
        with config.pg_engine().begin() as c:
            c.execute(text("INSERT INTO audit.nl_query_log(question, generated_sql, status, row_count, error, latency_ms) "
                           "VALUES (:q, :s, :st, :n, :e, :l)"),
                      dict(q=res.question, s=f"-- {res.route}\n{res.sql}" if res.sql else None,
                           st="OK" if res.error is None else "ERROR",
                           n=len(res.data), e=res.error, l=res.latency_ms))
    except Exception as exc:                        # auditing must never break the user flow
        log.warning("audit failed: %s", exc)
