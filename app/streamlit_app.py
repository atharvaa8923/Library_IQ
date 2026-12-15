"""LibraryIQ – business-user interface.

Run:  streamlit run app/streamlit_app.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import config  # noqa: E402
from ai import insights, llm, nl2sql, rag  # noqa: E402

st.set_page_config(page_title="LibraryIQ", page_icon="📚", layout="wide")


@st.cache_data(ttl=600)
def q(sql: str) -> pd.DataFrame:
    return pd.read_sql(sql, config.pg_engine(reader=True))


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("📚 LibraryIQ")
    st.caption("Public Library & Knowledge Management Intelligence")
    ok = llm.is_available()
    st.markdown(f"**Local Llama:** {'🟢 ' + config.LLAMA_MODEL if ok else '🔴 not running'}")
    if not ok:
        st.info(f"Start Ollama and run `ollama pull {config.LLAMA_MODEL}` to enable the AI assistant.")
    st.markdown("---")
    st.caption("Sources: MySQL (ILS) · MongoDB (feedback, digital, programs, documents) · "
               "CSV/Excel (census, publisher catalogue, holidays) → PostgreSQL warehouse")

tabs = st.tabs(["📊 Dashboard", "💬 Ask the data", "📖 Policy & feedback Q&A", "💡 AI insights",
                "👥 Member retention", "🛠 Data pipeline"])

# ------------------------------------------------------------------ dashboard
with tabs[0]:
    yrs = q("SELECT DISTINCT year FROM dw.mv_monthly_usage_mix ORDER BY 1").year.tolist()
    year = st.selectbox("Year", yrs, index=len(yrs) - 1)
    k = q(f"""SELECT SUM(checkouts) loans, SUM(active_borrowers) borrowers_month_sum,
                     ROUND(AVG(overdue_rate_pct),1) overdue FROM dw.v_branch_monthly_kpis WHERE year={int(year)}""")
    dig = q(f"SELECT SUM(digital_borrows) d, SUM(physical_loans) p FROM dw.mv_monthly_usage_mix WHERE year={int(year)}")
    fb = q(f"""SELECT ROUND(AVG(rating),2) r, ROUND(100.0*AVG((sentiment_label='negative')::int),1) neg
               FROM dw.fact_feedback f JOIN dw.dim_date d USING (date_key) WHERE d.year={int(year)}""")
    c = st.columns(4)
    c[0].metric("Physical checkouts", f"{int(k.loans[0]):,}")
    c[1].metric("Digital borrows/streams", f"{int(dig.d[0]):,}",
                f"{100 * dig.d[0] / (dig.d[0] + dig.p[0]):.1f}% of usage")
    c[2].metric("Overdue rate", f"{k.overdue[0]}%")
    c[3].metric("Avg feedback rating", f"{fb.r[0]} / 5", f"{fb.neg[0]}% negative", delta_color="inverse")

    left, right = st.columns(2)
    with left:
        st.subheader("Monthly usage")
        m = q("SELECT make_date(year,month,1) AS month, physical_loans, digital_borrows FROM dw.mv_monthly_usage_mix "
              "ORDER BY 1").set_index("month")
        st.line_chart(m)
    with right:
        st.subheader("Checkouts per 1,000 residents")
        b = q(f"""SELECT branch_code || ' ' || branch_name AS branch, SUM(checkouts_per_1000_residents) per_1000
                  FROM dw.v_branch_monthly_kpis WHERE year={int(year)} GROUP BY 1 ORDER BY 2 DESC""").set_index("branch")
        st.bar_chart(b, horizontal=True)
    left, right = st.columns(2)
    with left:
        st.subheader("Collection pressure (holds per copy)")
        st.dataframe(q("""SELECT category, SUM(copies_owned) copies, SUM(checkouts) checkouts,
                                 ROUND(SUM(holds)::numeric/NULLIF(SUM(copies_owned),0),2) holds_per_copy,
                                 ROUND(SUM(checkouts)::numeric/NULLIF(SUM(copies_owned),0),1) turnover
                          FROM dw.v_title_demand WHERE format IN ('PRINT','DVD')
                          GROUP BY 1 ORDER BY holds_per_copy DESC"""), hide_index=True, use_container_width=True)
    with right:
        st.subheader("Feedback sentiment by branch")
        s = q("""SELECT branch_code, topic, avg_sentiment FROM dw.v_feedback_summary""")
        st.dataframe(s.pivot_table(index="branch_code", columns="topic", values="avg_sentiment")
                     .style.background_gradient(cmap="RdBu", vmin=-1, vmax=1).format("{:.2f}"),
                     use_container_width=True)

# ------------------------------------------------------------------ NL to SQL
with tabs[1]:
    st.subheader("Ask a question about library performance")
    st.caption("Llama maps your question to a verified analytics query (or writes SQL if none fits). "
               "Queries are read-only and audited.")
    examples = ["Which branches had the highest overdue rate in 2026?",
                "Top 10 most borrowed titles in 2025",
                "How many high lapse-risk members does each branch have?",
                "Compare average feedback rating by channel",
                "Which program categories have the lowest fill rate?",
                "Is digital borrowing growing year over year?",
                "What are members complaining about at Eastside?",
                "Which categories need more copies (holds per copy)?",
                "Give me the headline KPIs for 2025"]
    ex = st.selectbox("Examples", [""] + examples)
    with st.form("ask_form"):
        question = st.text_input("Your question", value=ex)
        submitted = st.form_submit_button("Ask", type="primary")
    if submitted and not question.strip():
        st.warning("Type a question first.")
    if submitted and question.strip():
        with st.spinner("Thinking with local Llama…"):
            r = nl2sql.ask(question)
        if r.error:
            st.error(r.error)
            if r.sql:
                with st.expander("Last SQL attempt"):
                    st.code(r.sql, language="sql")
        else:
            st.success(r.answer)
            st.dataframe(r.data, hide_index=True, use_container_width=True)
            num = [c for c in r.data.select_dtypes("number").columns if c != r.data.columns[0]]
            ranked_by = re.findall(r"ORDER BY\s+(\w+)", r.sql or "", re.I)    # chart the measure the answer ranks by
            metric = next((c for c in ranked_by if c in num), num[0] if num else None)
            if 1 < len(r.data) <= 60 and metric:
                try:
                    st.bar_chart(r.data.set_index(r.data.columns[0])[[metric]])
                except Exception:
                    pass                                  # chart is optional; the table is the answer
            how = ("verified query: " + r.route.split(":", 1)[1] + (f" {r.params}" if r.params else "")
                   if r.route.startswith("verified") else f"generated by Llama ({r.attempts} attempt(s))")
            with st.expander(f"How this was answered: {how} · {r.latency_ms} ms"):
                st.code(r.sql, language="sql")

# ------------------------------------------------------------------ RAG
with tabs[2]:
    st.subheader("Ask about policies, procedures and member feedback")
    src = st.radio("Search in", ["All", "Policies & procedures", "Member feedback"], horizontal=True)
    src_map = {"All": None, "Policies & procedures": "knowledge_docs", "Member feedback": "feedback"}
    with st.form("rag_form"):
        qq = st.text_input("Question", placeholder="e.g. Are seniors charged overdue fines?")
        rag_submitted = st.form_submit_button("Search & answer", type="primary")
    if rag_submitted and not qq.strip():
        st.warning("Type a question first.")
    if rag_submitted and qq.strip():
        try:
            with st.spinner("Retrieving documents and generating answer…"):
                r = rag.answer(qq, k=5, source=src_map[src])
            st.markdown(r["answer"])
            if not r["grounded"]:
                st.warning("The answer did not cite the retrieved sources – verify before relying on it.")
            st.caption("Citation membership is not factual verification. Check the passages below.")
            for h in r["sources"]:
                with st.expander(f"[{h['doc_id']}] {h['title']}  (score {h['score']:.2f})"):
                    st.write(h["text"])
        except llm.LLMUnavailable as e:
            st.error(str(e))
            st.write("Top matching passages:")
            for h in rag.retrieve(qq, 3, src_map[src]):
                st.info(f"[{h.doc_id}] {h.text[:500]}")

# ------------------------------------------------------------------ insights
with tabs[3]:
    st.subheader("Evidence-based AI briefing")
    topic = st.selectbox("Topic", list(insights.TOPICS))
    if st.button("Generate briefing", type="primary"):
        try:
            with st.spinner("Computing evidence and drafting briefing…"):
                r = insights.generate(topic)
            st.markdown(r["insight"])
            st.caption("Policies referenced: " + ", ".join(r["policies"]))
            for name, df in r["evidence"].items():
                with st.expander(f"Evidence: {name}"):
                    st.dataframe(df, hide_index=True, use_container_width=True)
        except llm.LLMUnavailable as e:
            st.error(str(e))

# ------------------------------------------------------------------ ML
with tabs[4]:
    p = config.ROOT / "reports" / "ml_summary.json"
    if p.exists():
        s = json.loads(p.read_text())
        st.subheader("Member lapse prediction")
        st.caption(f"Trained on activity up to {s['cutoff']}; label = no activity in the next {s['horizon_days']} days. "
                   f"Best model: **{s['best_model']}**.")
        st.dataframe(pd.DataFrame(s["models"]).T, use_container_width=True)
        c1, c2 = st.columns(2)
        c1.bar_chart(pd.Series(s["top_features"], name="importance"), horizontal=True)
        c2.bar_chart(pd.Series(s["segments"], name="members"))
    br = st.selectbox("Branch", ["All"] + q("SELECT branch_code FROM dw.dim_branch ORDER BY 1").branch_code.tolist())
    where = "" if br == "All" else f"AND home_branch = '{br}'"
    st.subheader("Members most at risk of lapsing")
    st.dataframe(q(f"""SELECT card_number, membership_type, age_band, home_branch, segment, total_loans,
                              last_loan_date, digital_events, ROUND(lapse_probability, 2) AS lapse_probability
                       FROM dw.v_member_engagement WHERE risk_band = 'High' {where}
                       ORDER BY lapse_probability DESC LIMIT 100"""), hide_index=True, use_container_width=True)

# ------------------------------------------------------------------ pipeline / DQ
with tabs[5]:
    st.subheader("ETL runs")
    # audit.* is deliberately not visible to the read-only assistant role, so use the ETL connection here
    st.dataframe(pd.read_sql("SELECT run_id, started_at, finished_at, status, message FROM audit.etl_runs "
                             "ORDER BY run_id DESC LIMIT 10", config.pg_engine()),
                 hide_index=True, use_container_width=True)
    st.subheader("Data quality issues (latest run)")
    st.dataframe(pd.read_sql("""SELECT source, check_name, severity, affected_rows, action_taken FROM audit.dq_issues
                                WHERE run_id = (SELECT MAX(run_id) FROM audit.etl_runs WHERE status='SUCCESS')
                                ORDER BY CASE severity WHEN 'ERROR' THEN 0 WHEN 'WARN' THEN 1 ELSE 2 END,
                                         affected_rows DESC""", config.pg_engine()),
                 hide_index=True, use_container_width=True)
    st.subheader("Assistant query log")
    st.dataframe(pd.read_sql("SELECT asked_at, question, status, row_count, latency_ms FROM audit.nl_query_log "
                             "ORDER BY log_id DESC LIMIT 20", config.pg_engine()),
                 hide_index=True, use_container_width=True)
    if st.button("Run ETL pipeline now"):
        from etl import pipeline
        with st.spinner("Extracting from MySQL, MongoDB and files…"):
            res = pipeline.run()
            from analytics import ml_models
            ml_models.run()
        st.cache_data.clear()
        st.success(f"Run {res['run_id']} loaded: {res['counts']}")
