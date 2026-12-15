"""Unit tests for the SQL guard, SQL extraction and RAG chunking (no LLM or databases needed)."""
import pytest

from ai.nl2sql import UnsafeSQL, extract_sql, validate_sql
from ai.rag import chunk_text


@pytest.mark.parametrize("sql", [
    "SELECT branch_code FROM dw.dim_branch",
    "WITH x AS (SELECT * FROM dw.fact_loans) SELECT COUNT(*) FROM x",
    "select title from dw.v_title_demand order by checkouts desc limit 5;",
    "SELECT 'drop table' AS label, branch_code FROM dw.dim_branch",     # keyword inside a string literal
])
def test_guard_accepts_read_only(sql):
    out = validate_sql(sql)
    assert out.lower().startswith(("select", "with"))
    assert "limit" in out.lower()


@pytest.mark.parametrize("sql,reason", [
    ("DELETE FROM dw.fact_loans", "SELECT"),
    ("SELECT 1 FROM dw.dim_date; DROP TABLE dw.dim_date", "single statement"),
    ("SELECT * FROM staging.stg_mysql_members", "staging"),
    ("SELECT * FROM audit.etl_runs", "audit"),
    ("SELECT pg_sleep(100) FROM dw.dim_date", "pg_sleep"),
    ("SELECT * FROM pg_catalog.pg_user", "pg_catalog"),
    ("WITH d AS (DELETE FROM dw.fact_loans RETURNING *) SELECT * FROM d", "delete"),
    ("SELECT 1", "dw."),
    ("", "Empty"),
])
def test_guard_rejects_unsafe(sql, reason):
    with pytest.raises(UnsafeSQL, match=f"(?i){reason}"):
        validate_sql(sql)


def test_guard_adds_limit_when_missing():
    assert validate_sql("SELECT * FROM dw.dim_branch").endswith("LIMIT 200")
    assert validate_sql("SELECT * FROM dw.dim_branch LIMIT 5") == "SELECT * FROM dw.dim_branch LIMIT 5"


def test_extract_sql_formats():
    assert extract_sql('{"sql": "SELECT 1 FROM dw.x", "explanation": "e"}') == "SELECT 1 FROM dw.x"
    assert extract_sql("Here you go:\n```sql\nSELECT a FROM dw.t\n```") == "SELECT a FROM dw.t"
    assert extract_sql("Sure! SELECT a FROM dw.t") == "SELECT a FROM dw.t"


def test_chunking_respects_size_and_keeps_all_words():
    text = "\n\n".join(" ".join(f"w{p}_{i}" for i in range(50)) for p in range(6))
    chunks = chunk_text(text, size=120, overlap=30)
    assert all(len(c.split()) <= 120 for c in chunks)
    joined = " ".join(chunks)
    assert all(f"w{p}_49" in joined for p in range(6))


def test_long_paragraph_split_with_overlap():
    words = [f"x{i}" for i in range(300)]
    chunks = chunk_text(" ".join(words), size=100, overlap=20)
    assert len(chunks) >= 3
    assert chunks[1].split()[0] == "x80"           # 100 - 20 overlap


def test_guard_caps_explicit_large_limit():
    assert validate_sql('SELECT * FROM dw.dim_branch LIMIT 100000').endswith('LIMIT 200')


def test_guard_rejects_unapproved_join():
    with pytest.raises(UnsafeSQL):
        validate_sql('SELECT * FROM dw.dim_branch CROSS JOIN other.secret')


def test_rag_abstains_without_hits(monkeypatch):
    from ai import rag
    monkeypatch.setattr(rag, 'retrieve', lambda *a, **k: [])
    assert not rag.answer('unrelated')['grounded']


def test_parse_route_tolerates_fences_and_rejects_unknown():
    from ai.semantic import parse_route
    assert parse_route('```json\n{"intent": "top_titles", "params": {"year": 2025}}\n```') == ("top_titles", {"year": 2025})
    assert parse_route('{"intent": "made_up", "params": {}}')[0] is None
    assert parse_route('{"intent": "usage_trend", "params": "bad"}') == ("usage_trend", {})
    assert parse_route("no json here") == (None, {})


def test_hybrid_retrieval_returns_hits_with_rank_fused_scores(monkeypatch):
    """Regression: fused RRF scores (~0.03) must not be compared with a cosine threshold."""
    import numpy as np
    from ai import llm, rag
    r = rag._Retriever.__new__(rag._Retriever)
    r.rows = [{"chunk_id": f"c{i}", "doc_id": d, "title": d, "source": "knowledge_docs", "text": t}
              for i, (d, t) in enumerate([("POL-002", "overdue fines are 0.25 per day"),
                                          ("POL-004", "holds are kept for 7 days"),
                                          ("POL-013", "meeting rooms can be booked")])]
    r.dense, r._tfidf = True, None
    r.matrix = np.eye(3, dtype=np.float32)
    monkeypatch.setattr(llm, "embed", lambda texts: [[0.9, 0.1, 0.0]])
    hits = r.search("overdue fines per day", k=2, source=None)
    assert hits and hits[0].doc_id == "POL-002"
    monkeypatch.setattr(llm, "embed", lambda texts: [[0.0, 0.0, 0.1]])     # weak embedding, no keyword overlap
    assert r.search("orbital mechanics", k=2, source=None) == [] or \
        all(h.doc_id == "POL-013" for h in r.search("orbital mechanics", k=2, source=None))
