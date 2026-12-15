"""End-to-end integration tests across MySQL, MongoDB, PostgreSQL and the AI layer.

Requires the docker-compose databases to be running and seeded + ETL executed.
The LLM is mocked so these tests are deterministic and do not require Ollama.
Skipped automatically when the databases are unreachable.
"""
import pandas as pd
import pymysql
import pytest
from sqlalchemy import text

import config


def _dbs_up() -> bool:
    try:
        pymysql.connect(**config.MYSQL, connect_timeout=2).close()
        config.mongo_db().command("ping")
        with config.pg_engine().connect() as c:
            return c.execute(text("SELECT COUNT(*) FROM dw.fact_loans")).scalar() > 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _dbs_up(), reason="databases not running / not loaded")


@pytest.fixture(scope="module")
def mysql_conn():
    conn = pymysql.connect(**config.MYSQL, autocommit=False)
    yield conn
    conn.rollback()
    conn.close()


# ------------------------------------------------------------------ MySQL business logic
def test_overdue_fine_function(mysql_conn):
    with mysql_conn.cursor() as cur:
        cur.execute("SELECT fn_overdue_fine('2025-01-01', '2025-01-11', 'ADULT'), "
                    "fn_overdue_fine('2025-01-01', '2025-06-01', 'ADULT'), "
                    "fn_overdue_fine('2025-01-01', '2025-01-11', 'CHILD')")
        assert [float(x) for x in cur.fetchone()] == [2.5, 10.0, 0.0]   # 0.25/day, cap 10, children fine-free


def _cleanup_loan(conn, loan_id, copy_id):
    """sp_checkout COMMITs internally, so test data must be removed explicitly."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM fines WHERE loan_id=%s", (loan_id,))
        cur.execute("DELETE FROM audit_log WHERE table_name='loans' AND record_id=%s", (loan_id,))
        cur.execute("DELETE FROM loans WHERE loan_id=%s", (loan_id,))
        cur.execute("UPDATE copies SET status='AVAILABLE' WHERE copy_id=%s", (copy_id,))
    conn.commit()


def test_checkout_and_return_triggers(mysql_conn):
    with mysql_conn.cursor() as cur:
        cur.execute("SELECT c.copy_id, c.branch_id FROM copies c WHERE c.status='AVAILABLE' LIMIT 1")
        copy_id, branch_id = cur.fetchone()
        cur.execute("""SELECT m.member_id FROM members m WHERE status='ACTIVE' AND membership_type='ADULT'
                       AND (SELECT COUNT(*) FROM loans l WHERE l.member_id=m.member_id AND return_date IS NULL) < 5
                       LIMIT 1""")
        member_id = cur.fetchone()[0]
        cur.execute("CALL sp_checkout(%s, %s, %s, @loan)", (copy_id, member_id, branch_id))
        cur.execute("SELECT @loan")
        loan_id = cur.fetchone()[0]
    try:
        with mysql_conn.cursor() as cur:
            cur.execute("SELECT status FROM copies WHERE copy_id=%s", (copy_id,))
            assert cur.fetchone()[0] == "ON_LOAN"                  # AFTER INSERT trigger
            # simulate a late return: due date in the past, then return
            cur.execute("UPDATE loans SET due_date = DATE_SUB(CURDATE(), INTERVAL 8 DAY), "
                        "checkout_date = DATE_SUB(NOW(), INTERVAL 30 DAY) WHERE loan_id=%s", (loan_id,))
            cur.execute("CALL sp_return(%s)", (loan_id,))
            cur.execute("SELECT status FROM copies WHERE copy_id=%s", (copy_id,))
            assert cur.fetchone()[0] == "AVAILABLE"                # AFTER UPDATE trigger
            cur.execute("SELECT amount FROM fines WHERE loan_id=%s", (loan_id,))
            assert float(cur.fetchone()[0]) == 2.0                 # 8 days x 0.25 fine auto-assessed
    finally:
        mysql_conn.rollback()
        _cleanup_loan(mysql_conn, loan_id, copy_id)


def test_checkout_rejects_unavailable_copy(mysql_conn):
    with mysql_conn.cursor() as cur:
        cur.execute("SELECT copy_id FROM copies WHERE status='ON_LOAN' LIMIT 1")
        copy_id = cur.fetchone()[0]
        with pytest.raises(pymysql.err.OperationalError, match="not available"):
            cur.execute("CALL sp_checkout(%s, 1, 1, @loan)", (copy_id,))
    mysql_conn.rollback()


def test_member_email_trigger_validates(mysql_conn):
    with mysql_conn.cursor() as cur, pytest.raises(pymysql.err.OperationalError, match="Invalid email"):
        cur.execute("INSERT INTO members(card_number, first_name, last_name, email, birth_year, home_branch_id, "
                    "join_date) VALUES ('T0000001', 'T', 'T', 'not-an-email', 1990, 1, CURDATE())")
    mysql_conn.rollback()


# ------------------------------------------------------------------ MongoDB
def test_mongo_indexes_and_aggregation():
    db = config.mongo_db()
    assert "feedback_text" in db.feedback.index_information()
    res = list(db.feedback.aggregate([{"$match": {"$text": {"$search": "crashing"}}}, {"$count": "n"}]))
    assert res and res[0]["n"] > 0
    unwound = list(db.digital_sessions.aggregate([{"$unwind": "$events"}, {"$count": "n"}]))[0]["n"]
    with config.pg_engine().connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM dw.fact_digital_activity")).scalar() == unwound


# ------------------------------------------------------------------ warehouse reconciliation
def test_source_to_warehouse_reconciliation():
    my = config.mysql_engine()
    pg = config.pg_engine()
    for src, tgt in [("loans", "fact_loans"), ("fines", "fact_fines"), ("holds", "fact_holds"),
                     ("titles", "dim_title"), ("branches", "dim_branch")]:
        n_src = pd.read_sql(f"SELECT COUNT(*) n FROM {src}", my).n[0]
        n_tgt = pd.read_sql(f"SELECT COUNT(*) n FROM dw.{tgt}", pg).n[0]
        assert n_src == n_tgt, f"{src}: {n_src} vs {tgt}: {n_tgt}"
    # duplicates were merged: fewer members in dw than in MySQL, but no loans lost
    assert pd.read_sql("SELECT COUNT(*) n FROM dw.dim_member", pg).n[0] < \
        pd.read_sql("SELECT COUNT(*) n FROM members", my).n[0]


def test_no_orphan_facts_and_branch_enrichment():
    pg = config.pg_engine()
    assert pd.read_sql("SELECT COUNT(*) n FROM dw.fact_loans WHERE member_key IS NULL OR title_key IS NULL", pg).n[0] == 0
    assert pd.read_sql("SELECT COUNT(*) n FROM dw.dim_branch WHERE service_population IS NULL", pg).n[0] == 0


def test_reader_role_is_read_only():
    with config.pg_engine(reader=True).connect() as c:
        with pytest.raises(Exception):
            c.execute(text("DELETE FROM dw.dim_branch"))
    with config.pg_engine(reader=True).connect() as c:
        with pytest.raises(Exception):
            c.execute(text("SELECT * FROM audit.etl_runs"))


# ------------------------------------------------------------------ AI layer (LLM mocked)
NONE = '{"intent": "none", "params": {}}'


def _mock_llm(monkeypatch, replies):
    from ai import llm
    it = iter(replies)
    monkeypatch.setattr(llm, "chat", lambda *a, **k: next(it))


def test_routed_question_uses_verified_query(monkeypatch):
    from ai import nl2sql
    _mock_llm(monkeypatch, ['{"intent": "branch_ranking", "params": {"metric": "overdue_rate", "year": 2026, '
                            '"order": "desc", "limit": 3}}', "BR00x had the highest overdue rate."])
    r = nl2sql.ask("Which branches had the highest overdue rate in 2026?")
    assert r.error is None and r.route == "verified:branch_ranking" and r.attempts == 1
    assert len(r.data) == 3
    assert list(r.data.overdue_rate_pct) == sorted(r.data.overdue_rate_pct, reverse=True)


def test_router_garbage_falls_back_to_generation(monkeypatch):
    from ai import nl2sql
    _mock_llm(monkeypatch, ["I think you want branches!",                       # unparseable router reply
                            '{"sql": "SELECT COUNT(*) AS n FROM dw.dim_branch"}', "There are 8 branches."])
    r = nl2sql.ask("How many branches?")
    assert r.route == "generated" and r.error is None and r.data.n[0] == 8


def test_router_invalid_params_are_sanitised(monkeypatch):
    from ai import nl2sql
    _mock_llm(monkeypatch, ['{"intent": "top_titles", "params": {"year": "1999; DROP TABLE x", '
                            '"category": "nonsense", "limit": 9999}}', "ok"])
    r = nl2sql.ask("top titles")
    assert r.error is None and len(r.data) == 50                # limit clamped, bad year/category ignored
    assert "DROP" not in r.sql and "1999" not in r.sql


def test_generation_self_corrects_with_column_hints(monkeypatch):
    from ai import llm, nl2sql
    seen = []
    replies = iter([NONE,
                    '{"sql": "SELECT b.branch_code FROM dw.v_branch_monthly_kpis v JOIN dw.fact_loans f '
                    'ON v.branch_key = f.branch_key JOIN dw.dim_branch b ON b.branch_key = f.branch_key LIMIT 1"}',
                    '{"sql": "SELECT COUNT(*) AS n FROM dw.dim_branch"}', "8 branches."])

    def fake(msgs, **k):
        seen.append(msgs[-1]["content"])
        return next(replies)
    monkeypatch.setattr(llm, "chat", fake)
    r = nl2sql.ask("How many branches are there?")
    assert r.attempts == 2 and r.error is None and r.data.n[0] == 8
    assert "branch_key does not exist" in seen[2]
    assert "dw.v_branch_monthly_kpis has exactly these columns" in seen[2]


def test_generation_gives_up_with_friendly_error(monkeypatch):
    from ai import nl2sql
    _mock_llm(monkeypatch, [NONE] + ['{"sql": "SELECT nope FROM dw.dim_branch"}'] * nl2sql.MAX_ATTEMPTS)
    r = nl2sql.ask("something odd")
    assert r.attempts == nl2sql.MAX_ATTEMPTS and r.error.startswith("I couldn't build a working query")


def test_nl2sql_blocks_destructive_sql(monkeypatch):
    from ai import nl2sql
    _mock_llm(monkeypatch, [NONE, '{"sql": "DROP TABLE dw.fact_loans"}'])
    r = nl2sql.ask("delete everything")
    assert r.error and "guard" in r.error and r.attempts == 1
    with config.pg_engine().connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM dw.fact_loans")).scalar() > 0


def test_every_verified_intent_executes():
    from ai import nl2sql, semantic
    for intent in semantic.INTENTS:
        df = nl2sql.run_sql(nl2sql.validate_sql(semantic.build_sql(intent.name, {})))
        assert len(df) > 0, intent.name


def test_rag_retrieves_correct_policy_and_checks_citations(monkeypatch):
    from ai import llm, rag
    hits = rag.retrieve("What is the overdue fine per day for adults?", k=3)
    assert hits[0].doc_id == "POL-002"
    monkeypatch.setattr(llm, "chat", lambda *a, **k: "Adults pay 0.25 per day, capped at 10.00 [POL-002].")
    r = rag.answer("What is the overdue fine per day for adults?")
    assert r["grounded"] and r["cited"] == ["POL-002"]


def test_rag_routes_policy_vs_feedback_questions():
    from ai import rag
    policy = rag.retrieve("Are seniors charged overdue fines?", k=5)
    assert policy[0].source == "knowledge_docs" and "POL-002" in [h.doc_id for h in policy]
    opinion = rag.retrieve("What are members complaining about at BR003?", k=5)
    assert opinion[0].source == "feedback" and opinion[0].doc_id == "FEEDBACK-BR003"


def test_rag_citation_check_accepts_unbracketed_ids(monkeypatch):
    from ai import llm, rag
    monkeypatch.setattr(llm, "chat", lambda *a, **k: "Seniors are fine-free (see POL-002).")
    r = rag.answer("Are seniors charged overdue fines?")
    assert r["cited"] == ["POL-002"] and r["grounded"]
    monkeypatch.setattr(llm, "chat", lambda *a, **k: "Per POL-999 there is no fine.")
    assert not rag.answer("Are seniors charged overdue fines?")["grounded"]


def test_rag_survives_embedding_outage(monkeypatch):
    from ai import llm, rag

    def down(*a, **k):
        raise llm.LLMUnavailable("down")
    monkeypatch.setattr(llm, "embed", down)
    rag._Retriever.cache = None
    assert rag.retrieve("How many items can a child member borrow?", k=3)[0].doc_id == "POL-001"
