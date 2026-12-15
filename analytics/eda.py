"""Exploratory data analysis on the warehouse -> PNG figures + eda_summary.json in reports/.

Usage:  python -m analytics.eda
"""
from __future__ import annotations

import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

import config  # noqa: E402

log = config.get_logger("eda")
BLUE, ORANGE, GREY = "#2a6fdb", "#e8833a", "#8a8f98"

QUERIES = {
    "monthly_mix": "SELECT make_date(year, month, 1) AS month, physical_loans, digital_borrows "
                   "FROM dw.mv_monthly_usage_mix ORDER BY 1",
    "branch_kpis": """SELECT branch_code, branch_name, SUM(checkouts) AS checkouts,
                             ROUND(SUM(checkouts)::numeric * 1000 / MAX(b.service_population), 1) AS per_1000
                      FROM dw.v_branch_monthly_kpis k JOIN dw.dim_branch b USING (branch_code, branch_name)
                      GROUP BY branch_code, branch_name ORDER BY per_1000 DESC""",
    "category_turnover": """SELECT category, SUM(checkouts) AS checkouts, SUM(copies_owned) AS copies,
                                   ROUND(SUM(checkouts)::numeric / NULLIF(SUM(copies_owned), 0), 2) AS turnover,
                                   ROUND(SUM(holds)::numeric / NULLIF(SUM(copies_owned), 0), 2) AS holds_per_copy
                            FROM dw.v_title_demand WHERE format IN ('PRINT','DVD')
                            GROUP BY category ORDER BY turnover DESC""",
    "sentiment": """SELECT branch_code, topic, avg_sentiment, submissions FROM dw.v_feedback_summary""",
    "weekday": """SELECT d.day_name, d.day_of_week, COUNT(*) AS checkouts FROM dw.fact_loans f
                  JOIN dw.dim_date d ON d.date_key = f.checkout_date_key GROUP BY 1, 2 ORDER BY 2""",
    "programs": """SELECT program_category, SUM(total_attendance) attendance, ROUND(AVG(avg_fill_rate_pct),1) fill,
                          ROUND(AVG(avg_survey_score),2) score, ROUND(AVG(cost_per_attendee),2) cost_pp
                   FROM dw.v_program_performance GROUP BY 1 ORDER BY attendance DESC""",
    "digital_vs_internet": """SELECT b.branch_code, b.pct_no_home_internet,
                                     COUNT(*) FILTER (WHERE f.event_type IN ('borrow_ebook','stream'))::numeric
                                       / NULLIF(COUNT(DISTINCT m.member_key), 0) AS digital_per_member
                              FROM dw.dim_member m JOIN dw.dim_branch b ON b.branch_key = m.home_branch_key
                              LEFT JOIN dw.fact_digital_activity f ON f.member_key = m.member_key
                              GROUP BY 1, 2 ORDER BY 1""",
}


def _style(ax, title):
    ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", alpha=.25)


def run() -> dict:
    config.FIG_DIR.mkdir(parents=True, exist_ok=True)
    eng = config.pg_engine()
    d = {k: pd.read_sql(q, eng) for k, q in QUERIES.items()}

    fig, ax = plt.subplots(figsize=(10, 4))
    m = d["monthly_mix"]
    ax.plot(m.month, m.physical_loans, color=BLUE, lw=2, label="Physical loans")
    ax.plot(m.month, m.digital_borrows, color=ORANGE, lw=2, label="Digital borrows/streams")
    ax.legend(frameon=False)
    _style(ax, "Monthly usage: physical vs digital")
    fig.tight_layout(); fig.savefig(config.FIG_DIR / "01_monthly_usage_mix.png", dpi=150); plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 4))
    b = d["branch_kpis"]
    ax.bar(b.branch_code, b.per_1000, color=BLUE)
    _style(ax, "Checkouts per 1,000 residents by branch")
    fig.tight_layout(); fig.savefig(config.FIG_DIR / "02_branch_per_capita.png", dpi=150); plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 5))
    c = d["category_turnover"].sort_values("turnover")
    ax.barh(c.category, c.turnover, color=[ORANGE if h > 1 else BLUE for h in c.holds_per_copy])
    _style(ax, "Collection turnover (checkouts per copy); orange = holds/copy > 1")
    ax.grid(axis="x", alpha=.25)
    fig.tight_layout(); fig.savefig(config.FIG_DIR / "03_category_turnover.png", dpi=150); plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 5))
    s = d["sentiment"].pivot_table(index="branch_code", columns="topic", values="avg_sentiment")
    im = ax.imshow(s.values, cmap="RdBu", vmin=-1, vmax=1, aspect="auto")
    ax.set_xticks(range(len(s.columns)), s.columns, rotation=35, ha="right")
    ax.set_yticks(range(len(s.index)), s.index)
    fig.colorbar(im, ax=ax, label="avg sentiment (-1..1)")
    ax.set_title("Feedback sentiment by branch and topic", loc="left", fontsize=12, fontweight="bold")
    fig.tight_layout(); fig.savefig(config.FIG_DIR / "04_sentiment_heatmap.png", dpi=150); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 3.5))
    w = d["weekday"]
    ax.bar(w.day_name.str[:3], w.checkouts, color=GREY)
    _style(ax, "Checkouts by day of week")
    fig.tight_layout(); fig.savefig(config.FIG_DIR / "05_weekday.png", dpi=150); plt.close(fig)

    summary = {
        "total_physical_loans": int(m.physical_loans.sum()), "total_digital": int(m.digital_borrows.sum()),
        "digital_share_first_6m": round(float(m.head(6).digital_borrows.sum() /
                                              (m.head(6).physical_loans.sum() + m.head(6).digital_borrows.sum())), 3),
        "digital_share_last_6m": round(float(m.tail(6).digital_borrows.sum() /
                                             (m.tail(6).physical_loans.sum() + m.tail(6).digital_borrows.sum())), 3),
        "top_branch_per_capita": b.iloc[0].to_dict(), "bottom_branch_per_capita": b.iloc[-1].to_dict(),
        "highest_turnover_category": d["category_turnover"].iloc[0].to_dict(),
        "lowest_turnover_category": d["category_turnover"].iloc[-1].to_dict(),
        "most_negative_branch": d["sentiment"].groupby("branch_code").avg_sentiment.mean().idxmin(),
        "programs": d["programs"].to_dict("records"),
        "corr_no_internet_vs_digital_use": round(float(d["digital_vs_internet"][["pct_no_home_internet",
                                                                                 "digital_per_member"]].astype(float)
                                                       .corr().iloc[0, 1]), 3),
    }
    (config.ROOT / "reports" / "eda_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    log.info("EDA figures written to %s", config.FIG_DIR)
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, default=str))
