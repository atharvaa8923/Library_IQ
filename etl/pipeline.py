"""End-to-end ETL: MySQL + MongoDB + files  ->  PostgreSQL staging  ->  dw star schema.

Usage:
    python -m etl.pipeline            # snapshot-delta incremental warehouse load
    python -m etl.pipeline --rebuild  # drop & recreate the warehouse DDL first
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import date

import pandas as pd
from sqlalchemy import text

import config
from etl import extract, transform as T
from etl.sql_runner import run_pg_script

log = config.get_logger("pipeline")
SQL = config.ROOT / "sql" / "postgres"

LOAD_ORDER = ["dim_date", "dim_branch", "dim_member", "dim_title", "dim_program",
              "fact_loans", "fact_fines", "fact_holds", "fact_digital_activity", "fact_feedback",
              "fact_program_attendance"]


def ensure_schema(eng, rebuild: bool):
    run_pg_script(SQL / "01_staging.sql")
    with eng.connect() as c:
        exists = c.execute(text("SELECT to_regclass('dw.dim_date')")).scalar()
    if exists and not rebuild:
        with eng.connect() as c:
            if not c.execute(text("SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='dw' AND table_name='fact_digital_activity' AND column_name='source_event_key')")).scalar():
                raise RuntimeError("Legacy warehouse: run python -m etl.pipeline --rebuild once to migrate")
    if rebuild or not exists:
        log.info("Creating warehouse schema")
        run_pg_script(SQL / "02_warehouse.sql")
    run_pg_script(SQL / "03_views.sql")
    run_pg_script(SQL / "04_security.sql")
    import psycopg2
    from psycopg2 import sql
    if config.PG_READER["user"] != "library_reader":
        raise ValueError("PG_READER_USER must be library_reader")
    with psycopg2.connect(**config.PG) as conn:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("ALTER ROLE library_reader PASSWORD {} ").format(sql.Literal(config.PG_READER["password"])))


def stage(eng, frames: dict[str, pd.DataFrame], prefix: str):
    """Persist raw extracts to staging.* (nested values serialised to JSON text)."""
    for name, df in frames.items():
        df = df.copy()
        for col in df.columns:
            if df[col].map(lambda v: isinstance(v, (dict, list))).any():
                df[col] = df[col].map(lambda v: json.dumps(v, default=str) if isinstance(v, (dict, list)) else v)
            if df[col].dtype == object:
                df[col] = df[col].map(lambda v: None if v is None else str(v))
        df.to_sql(f"stg_{prefix}_{name}", eng, schema="staging", if_exists="replace", index=False, chunksize=5000)


def transform_all(src: dict, dq: T.DQLog) -> dict[str, pd.DataFrame]:
    my, mg, fl = src["mysql"], src["mongo"], src["files"]
    as_of = pd.to_datetime(my["loans"].checkout_date).max().date()

    survivors, member_map = T.dedupe_members(my["members"], dq)
    dim_branch = T.build_dim_branch(my["branches"], fl["census"], dq)
    dim_member = T.build_dim_member(survivors, dim_branch, as_of)
    dim_title = T.build_dim_title(my["titles"], my["copies"], fl["catalog"], dq)
    cards = T.card_lookup(my["members"], member_map, dim_member)

    fact_loans = T.build_fact_loans(my["loans"], my["copies"], member_map, dim_member, dim_title, dim_branch, as_of)
    fact_fines = T.build_fact_fines(my["fines"], my["loans"], member_map, dim_member, dim_branch)
    fact_holds = T.build_fact_holds(my["holds"], member_map, dim_member, dim_title, dim_branch)
    fact_digital = T.build_fact_digital(mg["digital_events"], cards, dim_title, dq)
    fact_feedback = T.build_fact_feedback(mg["feedback"], cards, dim_branch, dq)
    dim_program, fact_program = T.build_program(mg["program_events"], dim_branch, dq)

    # date dimension spans every date key used by any fact
    keys = pd.concat([f[c].dropna() for f, c in [(fact_loans, "checkout_date_key"), (fact_loans, "return_date_key"),
                                                  (fact_fines, "assessed_date_key"), (fact_holds, "request_date_key"),
                                                  (fact_digital, "date_key"), (fact_feedback, "date_key"),
                                                  (fact_program, "date_key")]]).astype(int)
    d0 = pd.to_datetime(str(keys.min())).date().replace(month=1, day=1)
    d1 = pd.to_datetime(str(keys.max())).date().replace(month=12, day=31)
    dim_date = T.build_dim_date(d0, d1, fl["holidays"])

    # referential checks before load
    for name, df, col in [("fact_loans", fact_loans, "member_key"), ("fact_loans", fact_loans, "title_key"),
                          ("fact_fines", fact_fines, "member_key"), ("fact_holds", fact_holds, "title_key")]:
        n = int(df[col].isna().sum())
        dq.add(name, f"orphan_{col}", n, "rows dropped", "ERROR")
    fact_loans = fact_loans.dropna(subset=["member_key", "title_key", "branch_key"])
    fact_fines = fact_fines[fact_fines.loan_id.isin(fact_loans.loan_id)].dropna(subset=["member_key"])
    fact_holds = fact_holds.dropna(subset=["title_key", "member_key", "branch_key"])
    fact_feedback = fact_feedback.dropna(subset=["branch_key"])

    return {"dim_date": dim_date, "dim_branch": dim_branch, "dim_member": dim_member, "dim_title": dim_title,
            "dim_program": dim_program, "fact_loans": fact_loans, "fact_fines": fact_fines,
            "fact_holds": fact_holds, "fact_digital_activity": fact_digital, "fact_feedback": fact_feedback,
            "fact_program_attendance": fact_program}


def load_dw(eng, tables: dict[str, pd.DataFrame]) -> dict[str, int]:
    """Snapshot-delta ETL: stable natural-key mapping, changed-row upserts and fact deletion.

    Sources are scanned in full because not all have update timestamps. Only changed
    warehouse rows are written. All warehouse changes commit together.
    """
    dims = {"dim_branch": ("branch_id", "branch_key"), "dim_member": ("member_id", "member_key"),
            "dim_title": ("title_id", "title_key"), "dim_program": ("event_id", "program_key")}
    keys = {"dim_date":"date_key", "fact_loans":"loan_id", "fact_fines":"fine_id",
            "fact_holds":"hold_id", "fact_digital_activity":"source_event_key",
            "fact_feedback":"feedback_id", "fact_program_attendance":"event_id"}
    tables = {t: f.copy() for t, f in tables.items()}
    counts = {}
    with eng.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(6393)"))
        for t, (natural, surrogate) in dims.items():
            frame = tables[t]
            existing = dict(c.execute(text(f"SELECT {natural}, {surrogate} FROM dw.{t}")).all())
            next_key = max(existing.values(), default=0) + 1
            remap = {}
            for old, nk in zip(frame[surrogate], frame[natural]):
                if nk not in existing:
                    existing[nk] = next_key
                    next_key += 1
                remap[old] = existing[nk]
            for other in tables.values():
                if surrogate in other.columns:
                    other[surrogate] = other[surrogate].map(remap).astype("Int64")
            if surrogate == "branch_key":
                tables["dim_member"]["home_branch_key"] = tables["dim_member"]["home_branch_key"].map(remap).astype("Int64")
            keys[t] = surrogate
        for t in LOAD_ORDER:
            frame = tables[t]
            key = keys[t]
            if frame[key].isna().any() or frame[key].duplicated().any():
                raise ValueError(f"Invalid or duplicate warehouse key: {t}.{key}")
            temp = f"delta_{t}"
            c.execute(text(f"CREATE TEMP TABLE {temp} (LIKE dw.{t} INCLUDING DEFAULTS) ON COMMIT DROP"))
            if t == "fact_digital_activity":
                c.execute(text(f"ALTER TABLE {temp} ALTER COLUMN activity_id DROP DEFAULT"))
                c.execute(text(f"ALTER TABLE {temp} ALTER COLUMN activity_id DROP NOT NULL"))
            frame.to_sql(temp, c, if_exists="append", index=False, chunksize=1000, method="multi")
            cols = list(frame.columns)
            names = ', '.join(cols)
            updates = [x for x in cols if x != key]
            assignments = ', '.join(f"{x}=EXCLUDED.{x}" for x in updates)
            changed = ' OR '.join(f"target.{x} IS DISTINCT FROM EXCLUDED.{x}" for x in updates)
            result = c.execute(text(f"INSERT INTO dw.{t} AS target ({names}) SELECT {names} FROM {temp} "
                                    f"ON CONFLICT ({key}) DO UPDATE SET {assignments} WHERE {changed}"))
            log.info("dw.%s inserted/updated=%d snapshot=%d", t, result.rowcount, len(frame))
        # Delete facts missing from the authoritative snapshot, children first.
        for t in reversed(LOAD_ORDER):
            if t.startswith("fact_"):
                key = keys[t]
                result = c.execute(text(f"DELETE FROM dw.{t} d WHERE NOT EXISTS "
                                        f"(SELECT 1 FROM delta_{t} s WHERE s.{key}=d.{key})"))
                log.info("dw.%s deleted=%d", t, result.rowcount)
        # Retain historical dimensions to preserve surrogate keys and ML references.
        for t in LOAD_ORDER:
            counts[t] = c.execute(text(f"SELECT COUNT(*) FROM dw.{t}")).scalar_one()
        for t, (_, pk) in dims.items():
            c.execute(text(f"SELECT setval(pg_get_serial_sequence('dw.{t}', '{pk}'), "
                           f"COALESCE((SELECT MAX({pk}) FROM dw.{t}),1))"))
        c.execute(text("REFRESH MATERIALIZED VIEW dw.mv_monthly_usage_mix"))
        c.execute(text("ANALYZE"))
    return counts


def reconcile(src: dict, counts: dict, dq: T.DQLog):
    """Source-to-target reconciliation recorded as DQ items."""
    checks = [("loans", len(src["mysql"]["loans"]), counts["fact_loans"]),
              ("fines", len(src["mysql"]["fines"]), counts["fact_fines"]),
              ("holds", len(src["mysql"]["holds"]), counts["fact_holds"]),
              ("digital_events", len(src["mongo"]["digital_events"]), counts["fact_digital_activity"])]
    for name, s, t in checks:
        dq.add("reconciliation", f"{name}_source_vs_target", abs(s - t),
               f"source={s} target={t}", "ERROR" if abs(s - t) else "INFO")
        log.info("reconcile %-15s source=%d target=%d %s", name, s, t, "OK" if s == t else "MISMATCH")


def run(rebuild: bool = False) -> dict:
    t0 = time.time()
    eng = config.pg_engine()
    ensure_schema(eng, rebuild)
    with eng.begin() as c:
        run_id = c.execute(text("INSERT INTO audit.etl_runs DEFAULT VALUES RETURNING run_id")).scalar()
    dq = T.DQLog()
    try:
        src = {"mysql": extract.extract_mysql(), "mongo": extract.extract_mongo(), "files": extract.extract_files()}
        for k, frames in src.items():
            stage(eng, frames, k)
        tables = transform_all(src, dq)
        counts = load_dw(eng, tables)
        reconcile(src, counts, dq)
        extracted = {f"{k}.{n}": len(df) for k, fr in src.items() for n, df in fr.items()}
        issues = dq.frame().assign(run_id=run_id)
        issues.to_sql("dq_issues", eng, schema="audit", if_exists="append", index=False)
        with eng.begin() as c:
            c.execute(text("UPDATE audit.etl_runs SET finished_at=now(), status='SUCCESS', rows_extracted=:e, "
                           "rows_loaded=:l, message=:m WHERE run_id=:r"),
                      dict(e=json.dumps(extracted), l=json.dumps(counts),
                           m=f"{len(issues)} DQ issues; {time.time() - t0:.1f}s", r=run_id))
        log.info("ETL run %d finished in %.1fs, %d DQ issues logged", run_id, time.time() - t0, len(issues))
        return {"run_id": run_id, "counts": counts, "dq": issues}
    except Exception as exc:
        with eng.begin() as c:
            c.execute(text("UPDATE audit.etl_runs SET finished_at=now(), status='FAILED', message=:m WHERE run_id=:r"),
                      dict(m=str(exc)[:1000], r=run_id))
        log.exception("ETL run %d failed", run_id)
        raise


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true")
    res = run(ap.parse_args().rebuild)
    print(res["dq"][["source", "check_name", "severity", "affected_rows", "action_taken"]].to_string(index=False))
