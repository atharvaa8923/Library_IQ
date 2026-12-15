"""Evidence-based AI insights: compute facts with SQL, then let Llama explain them.

The model never sees raw tables it could misread; it receives a compact, verified
evidence pack (numbers computed in PostgreSQL + relevant policy passages from RAG)
and must reference that evidence. This keeps the narrative factual and auditable.
"""
from __future__ import annotations

import json

import pandas as pd

import config
from ai import llm, rag

EVIDENCE_QUERIES = {
    "branch_performance": """
        SELECT b.branch_code, b.branch_name, SUM(k.checkouts) AS checkouts_2026,
               ROUND(SUM(k.checkouts)::numeric * 1000 / MAX(b.service_population), 1) AS per_1000_residents,
               ROUND(AVG(k.overdue_rate_pct), 1) AS overdue_rate_pct, b.pct_no_home_internet
        FROM dw.v_branch_monthly_kpis k JOIN dw.dim_branch b USING (branch_code)
        WHERE k.year = 2026 GROUP BY b.branch_code, b.branch_name, b.pct_no_home_internet
        ORDER BY per_1000_residents DESC""",
    "yoy_circulation": """
        SELECT year, SUM(physical_loans) AS physical, SUM(digital_borrows) AS digital
        FROM dw.mv_monthly_usage_mix WHERE month <= 10 GROUP BY year ORDER BY year""",
    "collection_pressure": """
        SELECT category, SUM(copies_owned) copies, SUM(checkouts) checkouts,
               ROUND(SUM(holds)::numeric / NULLIF(SUM(copies_owned), 0), 2) AS holds_per_copy,
               ROUND(SUM(checkouts)::numeric / NULLIF(SUM(copies_owned), 0), 2) AS turnover
        FROM dw.v_title_demand WHERE format IN ('PRINT','DVD') GROUP BY category
        ORDER BY holds_per_copy DESC LIMIT 6""",
    "feedback_hotspots": """
        SELECT branch_code, topic, submissions, avg_rating, avg_sentiment, pct_negative, avg_response_hours
        FROM dw.v_feedback_summary WHERE submissions >= 10 ORDER BY avg_sentiment ASC LIMIT 6""",
    "lapse_risk": """
        SELECT m.membership_type, COUNT(*) AS members,
               SUM((s.risk_band = 'High')::int) AS high_risk,
               ROUND(AVG(s.lapse_probability), 3) AS avg_lapse_prob
        FROM dw.ml_member_scores s JOIN dw.dim_member m USING (member_key)
        GROUP BY m.membership_type ORDER BY avg_lapse_prob DESC""",
    "programs": """
        SELECT program_category, SUM(sessions) sessions, SUM(total_attendance) attendance,
               ROUND(AVG(avg_fill_rate_pct), 1) fill_rate_pct, ROUND(AVG(avg_survey_score), 2) survey,
               ROUND(AVG(cost_per_attendee), 2) cost_per_attendee
        FROM dw.v_program_performance GROUP BY program_category ORDER BY fill_rate_pct ASC""",
}

TOPICS = {
    "Executive summary": list(EVIDENCE_QUERIES),
    "Collection & purchasing": ["collection_pressure", "yoy_circulation"],
    "Branch performance": ["branch_performance", "feedback_hotspots"],
    "Member retention": ["lapse_risk", "yoy_circulation"],
    "Programs & engagement": ["programs", "feedback_hotspots"],
}
POLICY_QUERY = {
    "Collection & purchasing": "purchase triggers holds per copy turnover budget allocation",
    "Branch performance": "feedback response standards opening hours digital inclusion",
    "Member retention": "membership renewal fines barriers fine-free digital library",
    "Programs & engagement": "program attendance capacity survey score standards",
    "Executive summary": "service standards holds purchase program attendance targets",
}


def evidence_pack(keys: list[str]) -> dict[str, pd.DataFrame]:
    eng = config.pg_engine(reader=True)
    return {k: pd.read_sql(EVIDENCE_QUERIES[k], eng) for k in keys}


def generate(topic: str = "Executive summary") -> dict:
    ev = evidence_pack(TOPICS[topic])
    policies = rag.retrieve(POLICY_QUERY[topic], k=3, source="knowledge_docs")
    evidence_txt = "\n\n".join(f"EVIDENCE {k}:\n{df.to_csv(index=False)}" for k, df in ev.items())
    policy_txt = "\n".join(f"[{p.doc_id}] {p.text[:600]}" for p in policies)
    prompt = (f"Topic: {topic}\n\n{evidence_txt}\n\nRELEVANT POLICY:\n{policy_txt}\n\n"
              "Write a briefing for the library leadership team with these sections:\n"
              "1. Key findings (3-5 bullets, each quoting the specific numbers and naming the evidence table)\n"
              "2. Likely explanations (label clearly as hypotheses)\n"
              "3. Recommended actions (3 bullets, referencing policy ids where relevant)\n"
              "Use only the evidence given. Do not invent numbers.")
    text = llm.chat([{"role": "system", "content": "You are a senior analyst for a public library service. "
                      "You are precise, evidence-driven and write for non-technical managers."},
                     {"role": "user", "content": prompt}], temperature=0.3, max_tokens=900)
    return {"topic": topic, "insight": text, "evidence": ev, "policies": [p.doc_id for p in policies]}


if __name__ == "__main__":
    r = generate()
    print(r["insight"])
    print(json.dumps({k: v.to_dict("records") for k, v in r["evidence"].items()}, indent=1, default=str)[:2000])
