"""Machine learning on the warehouse.

1. Member lapse (churn) prediction  - supervised classification
   Features are computed strictly *before* a cutoff date; the label is
   "no physical or digital activity in the 120 days after the cutoff".
   Logistic Regression and Random Forest are compared on a held-out test set.
2. Member segmentation              - KMeans clustering on usage behaviour.

Scores and segments are written back to dw.ml_member_scores so they can be
queried in SQL and through the Llama assistant.

Usage:  python -m analytics.ml_models
"""
from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, roc_auc_score, confusion_matrix, silhouette_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sqlalchemy import text

import config

log = config.get_logger("ml")
HORIZON = 120
NUMERIC = ["loans_90d", "loans_365d", "days_since_last_loan", "tenure_years", "digital_90d", "digital_365d",
           "overdue_rate", "fines_total", "holds_365d", "avg_rating"]
CATEGORICAL = ["membership_type", "age_band"]


def load_activity(eng):
    q = lambda s: pd.read_sql(s, eng)
    members = q("SELECT member_key, membership_type, age_band, join_date, status FROM dw.dim_member")
    loans = q("""SELECT f.member_key, d.full_date, f.is_overdue FROM dw.fact_loans f
                 JOIN dw.dim_date d ON d.date_key = f.checkout_date_key""")
    digital = q("""SELECT f.member_key, d.full_date FROM dw.fact_digital_activity f
                   JOIN dw.dim_date d ON d.date_key = f.date_key WHERE f.member_key IS NOT NULL""")
    fines = q("""SELECT f.member_key, d.full_date, f.amount FROM dw.fact_fines f
                 JOIN dw.dim_date d ON d.date_key = f.assessed_date_key""")
    holds = q("""SELECT f.member_key, d.full_date FROM dw.fact_holds f
                 JOIN dw.dim_date d ON d.date_key = f.request_date_key""")
    fb = q("""SELECT f.member_key, d.full_date, f.rating FROM dw.fact_feedback f
              JOIN dw.dim_date d ON d.date_key = f.date_key WHERE f.member_key IS NOT NULL""")
    for df in (members, loans, digital, fines, holds, fb):
        for c in ("full_date", "join_date"):
            if c in df:
                df[c] = pd.to_datetime(df[c])
    return members, loans, digital, fines, holds, fb


def build_features(cutoff: pd.Timestamp, members, loans, digital, fines, holds, fb) -> pd.DataFrame:
    """Behavioural features using only events strictly before `cutoff` (no leakage)."""
    def window(df, days):
        return df[(df.full_date < cutoff) & (df.full_date >= cutoff - timedelta(days=days))]

    prior_loans = loans[loans.full_date < cutoff]
    f = members[members.join_date < cutoff].set_index("member_key")[["membership_type", "age_band", "join_date"]].copy()
    f["tenure_years"] = (cutoff - f.join_date).dt.days / 365.25
    f["loans_90d"] = window(loans, 90).groupby("member_key").size()
    f["loans_365d"] = window(loans, 365).groupby("member_key").size()
    f["days_since_last_loan"] = (cutoff - prior_loans.groupby("member_key").full_date.max()).dt.days
    f["digital_90d"] = window(digital, 90).groupby("member_key").size()
    f["digital_365d"] = window(digital, 365).groupby("member_key").size()
    f["overdue_rate"] = window(loans, 365).groupby("member_key").is_overdue.mean()
    f["fines_total"] = window(fines, 365).groupby("member_key").amount.sum()
    f["holds_365d"] = window(holds, 365).groupby("member_key").size()
    f["avg_rating"] = window(fb, 365).groupby("member_key").rating.mean()
    fill = {c: 0 for c in NUMERIC}
    fill.update(days_since_last_loan=730, avg_rating=f.avg_rating.mean())
    return f.fillna(fill).drop(columns="join_date")


def label(cutoff, horizon, loans, digital) -> pd.Series:
    end = cutoff + timedelta(days=horizon)
    act = pd.concat([loans[["member_key", "full_date"]], digital[["member_key", "full_date"]]])
    active = set(act[(act.full_date >= cutoff) & (act.full_date < end)].member_key)
    return lambda idx: pd.Series([0 if k in active else 1 for k in idx], index=idx, name="lapsed")


def make_models():
    pre = ColumnTransformer([("num", StandardScaler(), NUMERIC),
                             ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL)])
    return {
        "logistic_regression": Pipeline([("pre", pre), ("clf", LogisticRegression(max_iter=2000, class_weight="balanced"))]),
        "random_forest": Pipeline([("pre", pre), ("clf", RandomForestClassifier(
            n_estimators=300, min_samples_leaf=5, class_weight="balanced", random_state=42, n_jobs=-1))]),
    }


def segment(features: pd.DataFrame, k: int = 4) -> pd.Series:
    X = np.log1p(features[["loans_365d", "digital_365d", "holds_365d", "days_since_last_loan"]])
    km = KMeans(n_clusters=k, n_init=10, random_state=42).fit(StandardScaler().fit_transform(X))
    prof = features.assign(c=km.labels_).groupby("c")[["loans_365d", "digital_365d", "days_since_last_loan"]].mean()
    # assign each cluster a distinct, business-readable name based on its centroid profile
    names, remaining = {}, list(prof.index)
    for label_, key, fn in [("Dormant", "days_since_last_loan", max),
                            ("Heavy readers", "loans_365d", max),
                            ("Digital-first", "digital_ratio", max)]:
        p = prof.loc[remaining].assign(digital_ratio=lambda x: x.digital_365d / (x.loans_365d + 1))
        c = fn(remaining, key=lambda i: p.loc[i, key])
        names[c] = label_
        remaining.remove(c)
    for c in remaining:
        names[c] = "Occasional users"
    return pd.Series(km.labels_, index=features.index).map(names)


def run() -> dict:
    eng = config.pg_engine()
    data = load_activity(eng)
    members, loans, digital = data[0], data[1], data[2]
    as_of = loans.full_date.max()
    cutoff = as_of - timedelta(days=HORIZON)

    # ---- training set: members active (any loan) in the year before cutoff
    X = build_features(cutoff, *data)
    X = X[X.loans_365d + X.digital_365d > 0]
    y = label(cutoff, HORIZON, loans, digital)(X.index)
    log.info("Training rows=%d, lapse rate=%.1f%%", len(X), 100 * y.mean())
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.25, stratify=y, random_state=42)

    results, models = {}, make_models()
    for name, model in models.items():
        model.fit(X_tr, y_tr)
        p = model.predict_proba(X_te)[:, 1]
        rep = classification_report(y_te, (p >= .5).astype(int), output_dict=True, zero_division=0)
        results[name] = {"roc_auc": round(roc_auc_score(y_te, p), 3),
                         "precision_lapsed": round(rep["1"]["precision"], 3),
                         "recall_lapsed": round(rep["1"]["recall"], 3), "accuracy": round(rep["accuracy"], 3),
                         "confusion_matrix": confusion_matrix(y_te, (p >= .5).astype(int), labels=[0,1]).tolist()}
        log.info("%s: %s", name, results[name])
    best = max(results, key=lambda k: results[k]["roc_auc"])
    best_model = models[best]

    rf = models["random_forest"]
    names = list(rf.named_steps["pre"].get_feature_names_out())
    importance = (pd.Series(rf.named_steps["clf"].feature_importances_, index=names)
                  .sort_values(ascending=False).head(10).round(4))

    # ---- score current members (features as of the latest date) and segment them
    now_X = build_features(as_of + timedelta(days=1), *data)
    proba = best_model.predict_proba(now_X)[:, 1]
    scores = pd.DataFrame({"member_key": now_X.index, "lapse_probability": proba.round(4),
                           "risk_band": pd.cut(proba, [-.01, .4, .7, 1.0], labels=["Low", "Medium", "High"]).astype(str),
                           "segment": segment(now_X).values})
    with eng.begin() as c:
        c.execute(text("TRUNCATE dw.ml_member_scores"))
        scores.to_sql("ml_member_scores", c, schema="dw", if_exists="append", index=False, method="multi", chunksize=2000)

    summary = {"as_of": str(as_of.date()), "cutoff": str(cutoff.date()), "horizon_days": HORIZON,
               "train_rows": len(X), "lapse_rate": round(float(y.mean()), 3), "models": results, "best_model": best,
               "top_features": importance.to_dict(),
               "risk_bands": scores.risk_band.value_counts().to_dict(),
               "segments": scores.segment.value_counts().to_dict(),
               "silhouette": float(silhouette_score(StandardScaler().fit_transform(np.log1p(now_X[["loans_365d", "digital_365d", "holds_365d", "days_since_last_loan"]])), scores.segment))}
    (config.ROOT / "reports").mkdir(exist_ok=True)
    (config.ROOT / "reports" / "ml_summary.json").write_text(json.dumps(summary, indent=2))
    log.info("Best model=%s; scored %d members", best, len(scores))
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
