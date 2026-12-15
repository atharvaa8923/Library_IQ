"""Semantic layer: verified, parameterised business queries for the NL assistant.

Small local models (e.g. Llama 3.2 3B) are unreliable at writing free-form SQL against
an unfamiliar schema: they invent columns and join tables incorrectly. They are,
however, good at *classifying* a question and extracting a few parameters.

So the assistant first asks Llama to map the question to one of the intents below
(JSON: {"intent": ..., "params": {...}}). Every parameter is validated against a
whitelist or the live database before it is placed into a tested SQL template, so
the resulting query is always valid and safe. Only questions that fit no intent fall
back to free-form SQL generation (see ai/nl2sql.py).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache

import pandas as pd

import config

# ------------------------------------------------------------------ reference data (live, cached)


@lru_cache(maxsize=1)
def reference() -> dict:
    eng = config.pg_engine(reader=True)
    b = pd.read_sql("SELECT branch_code, branch_name FROM dw.dim_branch ORDER BY 1", eng)
    years = pd.read_sql("SELECT DISTINCT d.year FROM dw.fact_loans f JOIN dw.dim_date d "
                        "ON d.date_key = f.checkout_date_key ORDER BY 1", eng).year.astype(int).tolist()
    cats = pd.read_sql("SELECT DISTINCT category FROM dw.dim_title ORDER BY 1", eng).category.tolist()
    topics = pd.read_sql("SELECT DISTINCT topic FROM dw.fact_feedback ORDER BY 1", eng).topic.tolist()
    return {"branches": dict(zip(b.branch_code, b.branch_name)), "years": years, "categories": cats,
            "topics": topics}


# ------------------------------------------------------------------ parameter validators
def _year(v):
    years = reference()["years"]
    try:
        y = int(str(v).strip()[:4])
    except (TypeError, ValueError):
        return None
    return y if y in years else None


def _branch(v):
    if not v:
        return None
    from etl.transform import normalize_branch_code
    code = normalize_branch_code(v)
    br = reference()["branches"]
    if code in br:
        return code
    s = str(v).strip().lower()
    for code, name in br.items():                       # match on name: "Millbrook", "central library"
        n = name.lower()
        if s and (s in n or n.replace(" library", "").replace(" branch", "") in s):
            return code
    return None


def _category(v):
    if not v:
        return None
    s = str(v).strip().lower()
    for c in reference()["categories"]:
        if s == c.lower() or s in c.lower():
            return c
    return None


def _topic(v):
    if not v:
        return None
    s = str(v).strip().lower().replace(" ", "_")
    return next((t for t in reference()["topics"] if s == t or s in t), None)


def _limit(v, default=10):
    try:
        return max(1, min(50, int(v)))
    except (TypeError, ValueError):
        return default


def _enum(v, options, default):
    s = str(v or "").strip().lower().replace(" ", "_")
    return s if s in options else default


def _order(v):
    return "ASC" if str(v or "").strip().lower() in {"asc", "ascending", "lowest", "bottom", "least"} else "DESC"


def _q(s: str) -> str:                                  # quote a *validated* string literal
    return "'" + s.replace("'", "''") + "'"


def _where(*conds) -> str:
    c = [x for x in conds if x]
    return ("WHERE " + " AND ".join(c)) if c else ""


# ------------------------------------------------------------------ intents
@dataclass
class Intent:
    name: str
    description: str
    params: str          # shown to the model
    build: callable      # params(dict) -> (sql, description)


def _branch_ranking(p):
    metric = _enum(p.get("metric"), {"checkouts", "overdue_rate", "active_borrowers", "checkouts_per_1000",
                                     "avg_loan_days"}, "checkouts")
    col = {"checkouts": "checkouts", "overdue_rate": "overdue_rate_pct", "active_borrowers": "active_borrowers",
           "checkouts_per_1000": "checkouts_per_1000_residents", "avg_loan_days": "avg_loan_days"}[metric]
    y = _year(p.get("year"))
    return f"""SELECT b.branch_code, b.branch_name, COUNT(*) AS checkouts,
       COUNT(DISTINCT f.member_key) AS active_borrowers,
       ROUND(AVG(f.is_overdue::int) * 100, 1) AS overdue_rate_pct,
       ROUND(COUNT(*) * 1000.0 / NULLIF(b.service_population, 0), 1) AS checkouts_per_1000_residents,
       ROUND(AVG(f.loan_days), 1) AS avg_loan_days
FROM dw.fact_loans f
JOIN dw.dim_branch b ON b.branch_key = f.branch_key
JOIN dw.dim_date d ON d.date_key = f.checkout_date_key
{_where(y and f"d.year = {y}")}
GROUP BY b.branch_code, b.branch_name, b.service_population
ORDER BY {col} {_order(p.get("order"))}
LIMIT {_limit(p.get("limit"), 8)}"""


def _top_titles(p):
    metric = _enum(p.get("metric"), {"checkouts", "holds"}, "checkouts")
    y, cat, br = _year(p.get("year")), _category(p.get("category")), _branch(p.get("branch"))
    lim = _limit(p.get("limit"))
    if metric == "holds":
        return f"""SELECT t.title, t.author, t.category, t.format, t.copies_owned, COUNT(*) AS holds,
       ROUND(AVG(h.wait_days), 1) AS avg_wait_days
FROM dw.fact_holds h
JOIN dw.dim_title t ON t.title_key = h.title_key
JOIN dw.dim_date d ON d.date_key = h.request_date_key
JOIN dw.dim_branch b ON b.branch_key = h.branch_key
{_where(y and f"d.year = {y}", cat and f"t.category = {_q(cat)}", br and f"b.branch_code = {_q(br)}")}
GROUP BY t.title, t.author, t.category, t.format, t.copies_owned
ORDER BY holds DESC
LIMIT {lim}"""
    return f"""SELECT t.title, t.author, t.category, t.format, COUNT(*) AS checkouts
FROM dw.fact_loans f
JOIN dw.dim_title t ON t.title_key = f.title_key
JOIN dw.dim_date d ON d.date_key = f.checkout_date_key
JOIN dw.dim_branch b ON b.branch_key = f.branch_key
{_where(y and f"d.year = {y}", cat and f"t.category = {_q(cat)}", br and f"b.branch_code = {_q(br)}")}
GROUP BY t.title, t.author, t.category, t.format
ORDER BY checkouts DESC
LIMIT {lim}"""


def _category_performance(p):
    metric = _enum(p.get("metric"), {"turnover", "holds_per_copy", "checkouts", "copies"}, "turnover")
    return f"""SELECT category, SUM(copies_owned) AS copies, SUM(checkouts) AS checkouts, SUM(holds) AS holds,
       ROUND(SUM(checkouts)::numeric / NULLIF(SUM(copies_owned), 0), 2) AS turnover,
       ROUND(SUM(holds)::numeric / NULLIF(SUM(copies_owned), 0), 2) AS holds_per_copy
FROM dw.v_title_demand
WHERE format IN ('PRINT', 'DVD')
GROUP BY category
ORDER BY {metric} {_order(p.get("order"))} NULLS LAST
LIMIT {_limit(p.get("limit"), 20)}"""


def _usage_trend(p):
    y = _year(p.get("year"))
    if _enum(p.get("granularity"), {"month", "year"}, "month") == "year":
        return """SELECT year, SUM(physical_loans) AS physical_loans, SUM(digital_borrows) AS digital_borrows,
       ROUND(100.0 * SUM(digital_borrows) / NULLIF(SUM(physical_loans + digital_borrows), 0), 1) AS digital_share_pct
FROM dw.mv_monthly_usage_mix GROUP BY year ORDER BY year"""
    return f"""SELECT year, month, physical_loans, digital_borrows,
       ROUND(100.0 * digital_borrows / NULLIF(physical_loans + digital_borrows, 0), 1) AS digital_share_pct
FROM dw.mv_monthly_usage_mix
{_where(y and f"year = {y}")}
ORDER BY year, month"""


def _lapse_risk(p):
    g = _enum(p.get("group_by"), {"branch", "membership_type", "segment", "age_band"}, "branch")
    col = {"branch": "b.branch_code", "membership_type": "m.membership_type", "segment": "s.segment",
           "age_band": "m.age_band"}[g]
    return f"""SELECT {col} AS {g}, COUNT(*) AS members,
       SUM((s.risk_band = 'High')::int) AS high_risk,
       SUM((s.risk_band = 'Medium')::int) AS medium_risk,
       ROUND(100.0 * AVG((s.risk_band = 'High')::int), 1) AS pct_high_risk,
       ROUND(AVG(s.lapse_probability), 3) AS avg_lapse_probability
FROM dw.ml_member_scores s
JOIN dw.dim_member m ON m.member_key = s.member_key
LEFT JOIN dw.dim_branch b ON b.branch_key = m.home_branch_key
GROUP BY {col}
ORDER BY high_risk DESC"""


def _at_risk_members(p):
    br = _branch(p.get("branch"))
    return f"""SELECT card_number, membership_type, age_band, home_branch, segment, total_loans, last_loan_date,
       digital_events, ROUND(lapse_probability, 2) AS lapse_probability
FROM dw.v_member_engagement
{_where("risk_band = 'High'", br and f"home_branch = {_q(br)}")}
ORDER BY lapse_probability DESC
LIMIT {_limit(p.get("limit"), 20)}"""


def _feedback_analysis(p):
    g = _enum(p.get("group_by"), {"branch", "topic", "channel"}, "branch")
    col = {"branch": "b.branch_code", "topic": "f.topic", "channel": "f.channel"}[g]
    y, br, tp = _year(p.get("year")), _branch(p.get("branch")), _topic(p.get("topic"))
    return f"""SELECT {col} AS {g}, COUNT(*) AS submissions, ROUND(AVG(f.rating), 2) AS avg_rating,
       ROUND(AVG(f.sentiment_score), 3) AS avg_sentiment,
       ROUND(100.0 * AVG((f.sentiment_label = 'negative')::int), 1) AS pct_negative,
       ROUND(AVG(f.response_hours), 1) AS avg_response_hours
FROM dw.fact_feedback f
JOIN dw.dim_branch b ON b.branch_key = f.branch_key
JOIN dw.dim_date d ON d.date_key = f.date_key
{_where(y and f"d.year = {y}", br and f"b.branch_code = {_q(br)}", tp and f"f.topic = {_q(tp)}")}
GROUP BY {col}
ORDER BY avg_sentiment {_order(p.get("order") or "asc")}"""


def _feedback_comments(p):
    br, tp = _branch(p.get("branch")), _topic(p.get("topic"))
    s = _enum(p.get("sentiment"), {"negative", "positive", "neutral", "any"}, "any")
    return f"""SELECT b.branch_code, f.topic, f.rating, f.sentiment_label, f.comment_text, COUNT(*) AS times_said
FROM dw.fact_feedback f
JOIN dw.dim_branch b ON b.branch_key = f.branch_key
{_where(br and f"b.branch_code = {_q(br)}", tp and f"f.topic = {_q(tp)}", s != "any" and f"f.sentiment_label = {_q(s)}")}
GROUP BY b.branch_code, f.topic, f.rating, f.sentiment_label, f.comment_text
ORDER BY times_said DESC
LIMIT {_limit(p.get("limit"), 15)}"""


def _program_performance(p):
    g = _enum(p.get("group_by"), {"category", "branch", "age_group"}, "category")
    col = {"category": "p.program_category", "branch": "b.branch_code", "age_group": "p.age_group"}[g]
    metric = _enum(p.get("metric"), {"fill_rate_pct", "attendance", "survey_score", "cost_per_attendee"},
                   "attendance")
    y = _year(p.get("year"))
    return f"""SELECT {col} AS {g}, COUNT(*) AS sessions, SUM(a.attended) AS attendance,
       ROUND(AVG(a.attendance_rate) * 100, 1) AS fill_rate_pct,
       ROUND(AVG(a.avg_survey_score), 2) AS survey_score,
       ROUND(SUM(a.cost) / NULLIF(SUM(a.attended), 0), 2) AS cost_per_attendee
FROM dw.fact_program_attendance a
JOIN dw.dim_program p ON p.event_id = a.event_id
JOIN dw.dim_branch b ON b.branch_key = a.branch_key
JOIN dw.dim_date d ON d.date_key = a.date_key
{_where(y and f"d.year = {y}")}
GROUP BY {col}
ORDER BY {metric} {_order(p.get("order"))} NULLS LAST"""


def _fines_summary(p):
    g = _enum(p.get("group_by"), {"branch", "membership_type", "month", "reason", "year"}, "branch")
    col = {"branch": "b.branch_code", "membership_type": "m.membership_type",
           "month": "TO_CHAR(d.full_date, 'YYYY-MM')", "reason": "f.reason", "year": "d.year"}[g]
    y = _year(p.get("year"))
    return f"""SELECT {col} AS {g}, COUNT(*) AS fines, ROUND(SUM(f.amount), 2) AS total_assessed,
       ROUND(SUM(f.amount_paid), 2) AS total_paid, SUM(f.is_waived::int) AS waived,
       ROUND(SUM(f.amount) - SUM(f.amount_paid) - SUM(CASE WHEN f.is_waived THEN f.amount ELSE 0 END), 2) AS outstanding
FROM dw.fact_fines f
JOIN dw.dim_member m ON m.member_key = f.member_key
LEFT JOIN dw.dim_branch b ON b.branch_key = f.branch_key
JOIN dw.dim_date d ON d.date_key = f.assessed_date_key
{_where(y and f"d.year = {y}")}
GROUP BY {col}
ORDER BY {"1" if g in ("month", "year") else "total_assessed DESC"}"""


def _overdue_analysis(p):
    g = _enum(p.get("group_by"), {"membership_type", "branch", "category", "channel", "age_band"}, "membership_type")
    col = {"membership_type": "m.membership_type", "branch": "b.branch_code", "category": "t.category",
           "channel": "f.channel", "age_band": "m.age_band"}[g]
    y = _year(p.get("year"))
    return f"""SELECT {col} AS {g}, COUNT(*) AS loans, SUM(f.is_overdue::int) AS overdue_loans,
       ROUND(AVG(f.is_overdue::int) * 100, 1) AS overdue_rate_pct,
       ROUND(AVG(NULLIF(f.days_overdue, 0)), 1) AS avg_days_late
FROM dw.fact_loans f
JOIN dw.dim_member m ON m.member_key = f.member_key
JOIN dw.dim_branch b ON b.branch_key = f.branch_key
JOIN dw.dim_title t ON t.title_key = f.title_key
JOIN dw.dim_date d ON d.date_key = f.checkout_date_key
{_where(y and f"d.year = {y}")}
GROUP BY {col}
ORDER BY overdue_rate_pct {_order(p.get("order"))}"""


def _member_profile(p):
    g = _enum(p.get("group_by"), {"membership_type", "age_band", "home_branch", "segment", "status"},
              "membership_type")
    col = {"membership_type": "m.membership_type", "age_band": "m.age_band", "home_branch": "b.branch_code",
           "segment": "s.segment", "status": "m.status"}[g]
    return f"""SELECT {col} AS {g}, COUNT(*) AS members, ROUND(AVG(m.tenure_years), 1) AS avg_tenure_years,
       ROUND(100.0 * AVG(m.has_email::int), 1) AS pct_with_email
FROM dw.dim_member m
LEFT JOIN dw.dim_branch b ON b.branch_key = m.home_branch_key
LEFT JOIN dw.ml_member_scores s ON s.member_key = m.member_key
GROUP BY {col}
ORDER BY members DESC"""


def _digital_usage(p):
    g = _enum(p.get("group_by"), {"platform", "device", "event_type", "month", "home_branch"}, "event_type")
    col = {"platform": "f.platform", "device": "f.device", "event_type": "f.event_type",
           "month": "TO_CHAR(d.full_date, 'YYYY-MM')", "home_branch": "b.branch_code"}[g]
    y = _year(p.get("year"))
    return f"""SELECT {col} AS {g}, COUNT(*) AS events, COUNT(DISTINCT f.session_id) AS sessions,
       COUNT(DISTINCT f.member_key) AS members, ROUND(SUM(f.duration_min) / 60, 1) AS hours_used
FROM dw.fact_digital_activity f
JOIN dw.dim_date d ON d.date_key = f.date_key
LEFT JOIN dw.dim_member m ON m.member_key = f.member_key
LEFT JOIN dw.dim_branch b ON b.branch_key = m.home_branch_key
{_where(y and f"d.year = {y}")}
GROUP BY {col}
ORDER BY {"1" if g == "month" else "events DESC"}"""


def _top_searches(p):
    y = _year(p.get("year"))
    return f"""SELECT f.search_query, COUNT(*) AS searches
FROM dw.fact_digital_activity f JOIN dw.dim_date d ON d.date_key = f.date_key
{_where("f.event_type = 'search'", y and f"d.year = {y}")}
GROUP BY f.search_query ORDER BY searches DESC LIMIT {_limit(p.get("limit"))}"""


def _holds_wait(p):
    g = _enum(p.get("group_by"), {"category", "branch", "format"}, "category")
    col = {"category": "t.category", "branch": "b.branch_code", "format": "t.format"}[g]
    y = _year(p.get("year"))
    return f"""SELECT {col} AS {g}, COUNT(*) AS holds, ROUND(AVG(h.wait_days), 1) AS avg_wait_days,
       ROUND(100.0 * AVG((h.wait_days <= 21)::int), 1) AS pct_filled_within_21_days
FROM dw.fact_holds h
JOIN dw.dim_title t ON t.title_key = h.title_key
JOIN dw.dim_branch b ON b.branch_key = h.branch_key
JOIN dw.dim_date d ON d.date_key = h.request_date_key
{_where(y and f"d.year = {y}")}
GROUP BY {col}
ORDER BY avg_wait_days DESC NULLS LAST"""


def _time_pattern(p):
    g = _enum(p.get("group_by"), {"day_of_week", "month", "quarter", "holiday"}, "day_of_week")
    y = _year(p.get("year"))
    col, order = {"day_of_week": ("d.day_name", "MIN(d.day_of_week)"), "month": ("d.month_name", "MIN(d.month)"),
                  "quarter": ("d.quarter", "d.quarter"), "holiday": ("d.is_holiday", "d.is_holiday")}[g]
    return f"""SELECT {col} AS {g}, COUNT(*) AS checkouts,
       ROUND(COUNT(*)::numeric / COUNT(DISTINCT d.full_date), 1) AS avg_checkouts_per_day
FROM dw.fact_loans f JOIN dw.dim_date d ON d.date_key = f.checkout_date_key
{_where(y and f"d.year = {y}")}
GROUP BY {col} ORDER BY {order}"""


def _kpi_overview(p):
    y = _year(p.get("year")) or reference()["years"][-1]
    return f"""SELECT {y} AS year,
  (SELECT COUNT(*) FROM dw.fact_loans f JOIN dw.dim_date d ON d.date_key = f.checkout_date_key WHERE d.year = {y}) AS physical_checkouts,
  (SELECT COUNT(DISTINCT f.member_key) FROM dw.fact_loans f JOIN dw.dim_date d ON d.date_key = f.checkout_date_key WHERE d.year = {y}) AS active_borrowers,
  (SELECT COUNT(*) FROM dw.fact_digital_activity f JOIN dw.dim_date d ON d.date_key = f.date_key WHERE d.year = {y} AND f.event_type IN ('borrow_ebook','stream')) AS digital_borrows,
  (SELECT ROUND(AVG(f.is_overdue::int) * 100, 1) FROM dw.fact_loans f JOIN dw.dim_date d ON d.date_key = f.checkout_date_key WHERE d.year = {y}) AS overdue_rate_pct,
  (SELECT ROUND(SUM(f.amount), 2) FROM dw.fact_fines f JOIN dw.dim_date d ON d.date_key = f.assessed_date_key WHERE d.year = {y}) AS fines_assessed,
  (SELECT ROUND(AVG(f.rating), 2) FROM dw.fact_feedback f JOIN dw.dim_date d ON d.date_key = f.date_key WHERE d.year = {y}) AS avg_feedback_rating,
  (SELECT SUM(a.attended) FROM dw.fact_program_attendance a JOIN dw.dim_date d ON d.date_key = a.date_key WHERE d.year = {y}) AS program_attendance"""


INTENTS = [
    Intent("branch_ranking", "rank/compare branches by circulation performance",
           'metric: checkouts|overdue_rate|active_borrowers|checkouts_per_1000|avg_loan_days; year; order: desc|asc; limit',
           _branch_ranking),
    Intent("top_titles", "most borrowed or most requested (holds) individual book titles",
           "metric: checkouts|holds; year; category; branch; limit", _top_titles),
    Intent("category_performance", "collection categories/genres: turnover, holds per copy, demand vs copies",
           "metric: turnover|holds_per_copy|checkouts|copies; order; limit", _category_performance),
    Intent("usage_trend", "physical vs digital usage over time, monthly or yearly trend, digital share",
           "granularity: month|year; year", _usage_trend),
    Intent("lapse_risk", "members at risk of lapsing/churn, counted by a grouping",
           "group_by: branch|membership_type|segment|age_band", _lapse_risk),
    Intent("at_risk_members", "list individual high-risk members", "branch; limit", _at_risk_members),
    Intent("feedback_analysis", "feedback ratings, sentiment, complaints volume, response times",
           "group_by: branch|topic|channel; year; branch; topic; order", _feedback_analysis),
    Intent("feedback_comments", "what members actually said: example comments",
           "branch; topic; sentiment: negative|positive|any; limit", _feedback_comments),
    Intent("program_performance", "library programs/events: attendance, fill rate, survey scores, cost",
           "group_by: category|branch|age_group; metric: attendance|fill_rate_pct|survey_score|cost_per_attendee; "
           "year; order", _program_performance),
    Intent("fines_summary", "fines and fees assessed, paid, waived, outstanding",
           "group_by: branch|membership_type|month|reason|year; year", _fines_summary),
    Intent("overdue_analysis", "overdue/late returns broken down by a grouping",
           "group_by: membership_type|branch|category|channel|age_band; year; order", _overdue_analysis),
    Intent("member_profile", "how many members, membership mix, demographics",
           "group_by: membership_type|age_band|home_branch|segment|status", _member_profile),
    Intent("digital_usage", "e-library usage by platform, device, activity type, month or branch",
           "group_by: platform|device|event_type|month|home_branch; year", _digital_usage),
    Intent("top_searches", "most common e-library search terms", "year; limit", _top_searches),
    Intent("holds_wait", "hold/reservation waiting times", "group_by: category|branch|format; year", _holds_wait),
    Intent("time_pattern", "busiest days of week, months, seasonality, holidays",
           "group_by: day_of_week|month|quarter|holiday; year", _time_pattern),
    Intent("kpi_overview", "headline KPIs / overall summary for a year", "year", _kpi_overview),
]
BY_NAME = {i.name: i for i in INTENTS}

ROUTER_EXAMPLES = [
    ("Which branches had the highest overdue rate in 2026?",
     {"intent": "branch_ranking", "params": {"metric": "overdue_rate", "year": 2026, "order": "desc"}}),
    ("Top 5 most requested books in Mystery & Thriller",
     {"intent": "top_titles", "params": {"metric": "holds", "category": "Mystery & Thriller", "limit": 5}}),
    ("What are people complaining about at Eastside?",
     {"intent": "feedback_comments", "params": {"branch": "Eastside", "sentiment": "negative"}}),
    ("Is digital borrowing growing?", {"intent": "usage_trend", "params": {"granularity": "year"}}),
    ("Which librarian has the best hair?", {"intent": "none", "params": {}}),
]


def router_messages(question: str) -> list[dict]:
    ref = reference()
    menu = "\n".join(f"- {i.name}: {i.description}. params: {i.params}" for i in INTENTS)
    system = (
        "You route library managers' questions to a pre-built analytics query. Pick the ONE intent that answers "
        "the question and fill its params. Omit params the question does not mention. If no intent fits, "
        'return {"intent": "none", "params": {}}.\n'
        'Reply ONLY with JSON: {"intent": "<name>", "params": {...}}\n\n'
        f"INTENTS:\n{menu}\n\n"
        f"Data years: {ref['years']} (latest = {ref['years'][-1]}, 'this year' = {ref['years'][-1]}, "
        f"'last year' = {ref['years'][-2]}).\n"
        f"Branches: {', '.join(f'{c} {n}' for c, n in ref['branches'].items())}.\n"
        f"Categories: {', '.join(ref['categories'])}.\nFeedback topics: {', '.join(ref['topics'])}.")
    msgs = [{"role": "system", "content": system}]
    for q, a in ROUTER_EXAMPLES:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a)}]
    msgs.append({"role": "user", "content": question})
    return msgs


def parse_route(raw: str) -> tuple[str | None, dict]:
    """Parse the router's reply; tolerate fences / extra text. Returns (intent or None, params)."""
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None, {}
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None, {}
    name = str(obj.get("intent", "")).strip()
    params = obj.get("params") or {}
    if not isinstance(params, dict):
        params = {}
    return (name if name in BY_NAME else None), params


def build_sql(intent: str, params: dict) -> str:
    return BY_NAME[intent].build(params).strip()
