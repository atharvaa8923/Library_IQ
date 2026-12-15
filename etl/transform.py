"""Cleaning, validation, standardisation, deduplication and dimensional modelling.

All functions here are pure (DataFrame in -> DataFrame out) so they can be unit-tested
without databases. Data-quality findings are appended to a shared `DQLog`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np
import pandas as pd


# ------------------------------------------------------------------ DQ log
@dataclass
class DQLog:
    issues: list[dict] = field(default_factory=list)

    def add(self, source: str, check: str, n: int, action: str, severity: str = "WARN"):
        if n:
            self.issues.append(dict(source=source, check_name=check, severity=severity,
                                    affected_rows=int(n), action_taken=action))

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.issues, columns=["source", "check_name", "severity", "affected_rows", "action_taken"])


# ------------------------------------------------------------------ field-level standardisers
def normalize_branch_code(raw) -> str | None:
    """'br-003', 'Br3', 'BR-003', 'br003', 'BR003' -> 'BR003'."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return None
    m = re.match(r"^\s*br[\s\-_]*0*(\d{1,3})\s*$", str(raw), re.I)
    return f"BR{int(m.group(1)):03d}" if m else None


def isbn13_valid(isbn: str) -> bool:
    if not re.fullmatch(r"\d{13}", isbn or ""):
        return False
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(isbn[:12]))
    return (10 - total % 10) % 10 == int(isbn[12])


def normalize_isbn(raw) -> str | None:
    """Return a valid ISBN-13 (hyphens removed, ISBN-10 converted) or None if invalid."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return None
    s = re.sub(r"[\s\-]", "", str(raw)).upper()
    if re.fullmatch(r"\d{9}[\dX]", s):                       # ISBN-10 -> ISBN-13
        core = "978" + s[:9]
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(core))
        s = core + str((10 - total % 10) % 10)
    return s if isbn13_valid(s) else None


_DATE_FORMATS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%d/%m/%Y", "%Y"]


def parse_mixed_date(raw) -> pd.Timestamp | None:
    """Parse datetimes / ISO strings / dd/mm/yyyy strings / bare years."""
    if raw is None or (isinstance(raw, float) and np.isnan(raw)) or raw is pd.NaT:
        return None
    if isinstance(raw, (datetime, date, pd.Timestamp)):
        return pd.Timestamp(raw)
    s = str(raw).strip()
    for fmt in _DATE_FORMATS:
        try:
            return pd.Timestamp(datetime.strptime(s, fmt))
        except ValueError:
            continue
    return None


def to_rating(raw) -> int | None:
    try:
        v = int(float(raw))
    except (TypeError, ValueError):
        return None
    return v if 1 <= v <= 5 else None


def parse_money(raw) -> float | None:
    if raw is None or (isinstance(raw, float) and np.isnan(raw)):
        return None
    s = re.sub(r"[^\d.\-]", "", str(raw))
    return float(s) if s else None


def parse_bool(raw) -> bool:
    return str(raw).strip().lower() in {"y", "yes", "true", "1"}


def age_band(birth_year, ref_year: int) -> str:
    if pd.isna(birth_year):
        return "Unknown"
    age = ref_year - int(birth_year)
    for upper, label in [(12, "0-12"), (17, "13-17"), (24, "18-24"), (34, "25-34"), (49, "35-49"), (64, "50-64")]:
        if age <= upper:
            return label
    return "65+"


# ------------------------------------------------------------------ sentiment (lexicon, explainable)
POS = {"great", "love", "excellent", "friendly", "helpful", "wonderful", "fantastic", "brilliant", "beautiful",
       "comfortable", "easy", "appreciate", "thank", "inspiring", "highlight", "good", "respected", "growing",
       "well", "loves", "incredibly"}
NEG = {"long", "frustrating", "outdated", "worn", "rude", "unhelpful", "wait", "slow", "dirty", "broken", "poor",
       "useless", "disappointing", "crashing", "cannot", "terrible", "confusing", "problems", "cancelled",
       "unfair", "high", "noisy", "loudly", "nothing", "full", "closed", "not", "too"}


def sentiment(text: str | None) -> tuple[float, str]:
    if not text:
        return 0.0, "neutral"
    tokens = re.findall(r"[a-z']+", text.lower())
    pos = sum(t in POS for t in tokens)
    neg = sum(t in NEG for t in tokens)
    if pos + neg == 0:
        return 0.0, "neutral"
    score = round((pos - neg) / (pos + neg), 3)
    return score, "positive" if score > 0.2 else "negative" if score < -0.2 else "neutral"


# ------------------------------------------------------------------ deduplication
def dedupe_members(members: pd.DataFrame, dq: DQLog) -> tuple[pd.DataFrame, dict[int, int]]:
    """Merge duplicate accounts. Match on normalised email, else on name + birth year + home branch.
    Survivor = earliest join date (policy POL-003). Returns survivors and {member_id: survivor_id}."""
    m = members.copy()
    m["email_n"] = m.email.str.strip().str.lower()
    m["name_key"] = (m.first_name.str.strip().str.lower() + "|" + m.last_name.str.strip().str.lower() + "|" +
                     m.birth_year.astype(str) + "|" + m.home_branch_id.astype(str))
    m = m.sort_values(["join_date", "member_id"])
    m["match_key"] = np.where(m.email_n.notna(), "e:" + m.email_n.fillna(""), "n:" + m.name_key)
    m["survivor_id"] = m.groupby("match_key").member_id.transform("first")
    mapping = dict(zip(m.member_id, m.survivor_id))
    dups = m[m.member_id != m.survivor_id]
    survivors = m[m.member_id == m.survivor_id].copy()
    survivors["is_duplicate_merged"] = survivors.member_id.isin(set(dups.survivor_id))
    dq.add("mysql.members", "duplicate_member_accounts", len(dups), "merged into earliest account")
    return survivors.drop(columns=["email_n", "name_key", "match_key", "survivor_id"]), mapping


# ------------------------------------------------------------------ dimensions
def build_dim_date(start: date, end: date, holidays: pd.DataFrame) -> pd.DataFrame:
    d = pd.DataFrame({"full_date": pd.date_range(start, end, freq="D")})
    hol = holidays.assign(date=pd.to_datetime(holidays["date"])).set_index("date")["holiday"]
    d["date_key"] = d.full_date.dt.strftime("%Y%m%d").astype(int)
    d["year"], d["quarter"], d["month"] = d.full_date.dt.year, d.full_date.dt.quarter, d.full_date.dt.month
    d["month_name"] = d.full_date.dt.month_name()
    d["week_of_year"] = d.full_date.dt.isocalendar().week.astype(int)
    d["day_of_week"] = d.full_date.dt.dayofweek + 1
    d["day_name"] = d.full_date.dt.day_name()
    d["is_weekend"] = d.day_of_week >= 6
    d["holiday_name"] = d.full_date.map(hol)
    d["is_holiday"] = d.holiday_name.notna()
    d["is_school_term"] = ~d.month.isin([7, 8]) & ~((d.month == 12) & (d.full_date.dt.day > 20))
    d["full_date"] = d.full_date.dt.date
    return d


def build_dim_branch(branches: pd.DataFrame, census: pd.DataFrame, dq: DQLog) -> pd.DataFrame:
    c = census.copy()
    c["branch_code"] = c["Branch ID"].map(normalize_branch_code)
    dq.add("file.census", "nonstandard_branch_codes",
           int((c["Branch ID"].astype(str) != c.branch_code).sum()), "standardised to BRnnn", "INFO")
    before = len(c)
    c = c.dropna(subset=["branch_code"]).drop_duplicates("branch_code")
    dq.add("file.census", "duplicate_rows", before - len(c), "dropped")
    c = pd.DataFrame({
        "branch_code": c.branch_code,
        "service_population": c["Population (2025 est.)"].map(parse_money).astype("Int64"),
        "median_household_income": c["Median Household Income"].map(parse_money),
        "pct_children": c["% Aged 0-14"], "pct_seniors": c["% Aged 65+"],
        "pct_no_home_internet": c["% Households Without Internet"]})
    b = branches.rename(columns={"name": "branch_name"}).merge(c, on="branch_code", how="left")
    dq.add("file.census", "branches_without_demographics", int(b.service_population.isna().sum()), "left null")
    b = b.sort_values("branch_id").reset_index(drop=True)
    b["branch_key"] = b.index + 1
    return b[["branch_key", "branch_id", "branch_code", "branch_name", "city", "region", "floor_area_sqm",
              "weekly_hours", "service_population", "median_household_income", "pct_children", "pct_seniors",
              "pct_no_home_internet"]]


def build_dim_member(survivors: pd.DataFrame, dim_branch: pd.DataFrame, as_of: date) -> pd.DataFrame:
    m = survivors.sort_values("member_id").reset_index(drop=True)
    bk = dict(zip(dim_branch.branch_id, dim_branch.branch_key))
    out = pd.DataFrame({
        "member_key": m.index + 1, "member_id": m.member_id, "card_number": m.card_number,
        "membership_type": m.membership_type,
        "age_band": [age_band(y, as_of.year) for y in m.birth_year],
        "home_branch_key": m.home_branch_id.map(bk), "join_date": pd.to_datetime(m.join_date).dt.date,
        "tenure_years": ((pd.Timestamp(as_of) - pd.to_datetime(m.join_date)).dt.days / 365.25).round(1),
        "status": m.status, "has_email": m.email.notna(), "is_duplicate_merged": m.is_duplicate_merged})
    return out


def build_dim_title(titles: pd.DataFrame, copies: pd.DataFrame, catalog: pd.DataFrame, dq: DQLog) -> pd.DataFrame:
    cat = catalog.copy()
    cat["isbn13"] = cat["ISBN"].map(normalize_isbn)
    dq.add("file.publisher_catalog", "isbn_reformatted",
           int((cat["ISBN"].astype(str) != cat.isbn13).sum()), "hyphens removed / ISBN-10 converted", "INFO")
    dq.add("file.publisher_catalog", "invalid_isbn", int(cat.isbn13.isna().sum()), "row rejected", "ERROR")
    before = len(cat)
    cat = cat.dropna(subset=["isbn13"]).drop_duplicates("isbn13")
    dq.add("file.publisher_catalog", "duplicate_isbn_rows", before - len(cat), "kept first")
    dq.add("file.publisher_catalog", "missing_page_count", int(cat.Pages.isna().sum()), "left null", "INFO")
    cat = pd.DataFrame({"isbn13": cat.isbn13, "page_count": cat.Pages.astype("Int64"),
                        "subjects": cat.Subjects, "award_winner": cat["Award Winner"].map(parse_bool)})
    owned = copies[~copies.status.isin(["WITHDRAWN", "LOST"])].groupby("title_id").size().rename("copies_owned")
    t = titles.merge(cat, on="isbn13", how="left").merge(owned, on="title_id", how="left")
    dq.add("mysql.titles", "titles_not_in_publisher_catalog", int(t.subjects.isna().sum()),
           "enrichment fields null", "INFO")
    t["copies_owned"] = t.copies_owned.fillna(0).astype(int)
    t["award_winner"] = t.award_winner.fillna(False).astype(bool)
    t = t.sort_values("title_id").reset_index(drop=True)
    t["title_key"] = t.index + 1
    return t[["title_key", "title_id", "isbn13", "title", "author", "publisher", "category", "audience", "format",
              "pub_year", "language", "list_price", "page_count", "subjects", "award_winner", "copies_owned"]]


# ------------------------------------------------------------------ facts
def date_key(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s).dt.strftime("%Y%m%d").astype("Int64")


def build_fact_loans(loans, copies, member_map, dim_member, dim_title, dim_branch, as_of: date) -> pd.DataFrame:
    mk = dict(zip(dim_member.member_id, dim_member.member_key))
    tk = dict(zip(dim_title.title_id, dim_title.title_key))
    bk = dict(zip(dim_branch.branch_id, dim_branch.branch_key))
    l = loans.merge(copies[["copy_id", "title_id"]], on="copy_id", how="left")
    co, ret = pd.to_datetime(l.checkout_date), pd.to_datetime(l.return_date)
    due = pd.to_datetime(l.due_date)
    end = ret.fillna(pd.Timestamp(as_of)).dt.normalize()
    overdue_days = (end - due).dt.days.clip(lower=0)
    return pd.DataFrame({
        "loan_id": l.loan_id, "checkout_date_key": date_key(co), "return_date_key": date_key(ret),
        "member_key": l.member_id.map(member_map).map(mk), "title_key": l.title_id.map(tk),
        "branch_key": l.branch_id.map(bk), "channel": l.channel,
        "loan_days": (end - co.dt.normalize()).dt.days, "days_overdue": overdue_days,
        "renewals": l.renewals, "is_returned": ret.notna(), "is_overdue": overdue_days > 0})


def build_fact_fines(fines, loans, member_map, dim_member, dim_branch) -> pd.DataFrame:
    mk = dict(zip(dim_member.member_id, dim_member.member_key))
    bk = dict(zip(dim_branch.branch_id, dim_branch.branch_key))
    f = fines.merge(loans[["loan_id", "branch_id"]], on="loan_id", how="left")
    paid = pd.to_datetime(f.paid_date)
    waived = f.waived.astype(bool)
    return pd.DataFrame({
        "fine_id": f.fine_id, "loan_id": f.loan_id, "assessed_date_key": date_key(f.assessed_date),
        "member_key": f.member_id.map(member_map).map(mk), "branch_key": f.branch_id.map(bk),
        "reason": f.reason, "amount": f.amount.astype(float),
        "amount_paid": np.where(paid.notna() & ~waived, f.amount.astype(float), 0.0), "is_waived": waived,
        "days_to_pay": (paid - pd.to_datetime(f.assessed_date)).dt.days.astype("Int64")})


def build_fact_holds(holds, member_map, dim_member, dim_title, dim_branch) -> pd.DataFrame:
    mk = dict(zip(dim_member.member_id, dim_member.member_key))
    tk = dict(zip(dim_title.title_id, dim_title.title_key))
    bk = dict(zip(dim_branch.branch_id, dim_branch.branch_key))
    return pd.DataFrame({
        "hold_id": holds.hold_id, "request_date_key": date_key(holds.request_date),
        "title_key": holds.title_id.map(tk), "member_key": holds.member_id.map(member_map).map(mk),
        "branch_key": holds.pickup_branch_id.map(bk), "status": holds.status,
        "wait_days": (pd.to_datetime(holds.fulfilled_date) - pd.to_datetime(holds.request_date)).dt.days.astype("Int64")})


def card_lookup(members: pd.DataFrame, member_map: dict, dim_member: pd.DataFrame) -> dict[str, int]:
    """card_number (any account, incl. merged duplicates) -> surviving member_key."""
    mk = dict(zip(dim_member.member_id, dim_member.member_key))
    return {str(c).strip(): mk.get(member_map.get(mid)) for c, mid in zip(members.card_number, members.member_id)}


def build_fact_digital(events: pd.DataFrame, cards: dict, dim_title: pd.DataFrame, dq: DQLog) -> pd.DataFrame:
    e = events.copy()
    e["card_clean"] = e.card_number.astype(str).str.strip()
    dq.add("mongo.digital_sessions", "card_number_whitespace_or_case",
           int((e.card_number.astype(str) != e.card_clean).sum()), "trimmed")
    e["member_key"] = e.card_clean.map(cards)
    dq.add("mongo.digital_sessions", "unmatched_card_numbers", int(e.member_key.isna().sum()), "member_key null")
    tk = dict(zip(dim_title.isbn13, dim_title.title_key))
    ts = e.ts.map(parse_mixed_date)
    return pd.DataFrame({
        "source_event_key": e.session_id.astype(str) + ":" + e.get("event_index", e.groupby("session_id").cumcount()).astype(str),
        "session_id": e.session_id, "date_key": date_key(ts), "member_key": e.member_key.astype("Int64"),
        "title_key": e.isbn.map(tk).astype("Int64") if "isbn" in e else pd.NA, "event_type": e.type,
        "platform": e.platform, "device": e.device, "search_query": e.get("query"),
        "duration_min": e.get("duration_min")})


def build_fact_feedback(fb: pd.DataFrame, cards: dict, dim_branch: pd.DataFrame, dq: DQLog) -> pd.DataFrame:
    f = fb.copy()
    before = len(f)
    f = f.drop_duplicates("feedback_id")
    dq.add("mongo.feedback", "duplicate_documents", before - len(f), "removed")
    f["ts"] = f.submitted_at.map(parse_mixed_date)
    dq.add("mongo.feedback", "string_dates", int(f.submitted_at.map(lambda x: isinstance(x, str)).sum()),
           "parsed dd/mm/yyyy", "INFO")
    bad = f.ts.isna().sum()
    dq.add("mongo.feedback", "unparseable_dates", int(bad), "row rejected", "ERROR")
    f = f[f.ts.notna()]
    f["rating_n"] = f.rating.map(to_rating)
    dq.add("mongo.feedback", "string_typed_ratings", int(f.rating.map(lambda x: isinstance(x, str)).sum()),
           "cast to int", "INFO")
    dq.add("mongo.feedback", "missing_rating", int(f.rating_n.isna().sum()), "left null")
    f["bcode"] = f.branch_code.map(normalize_branch_code)
    dq.add("mongo.feedback", "nonstandard_branch_codes", int((f.branch_code != f.bcode).sum()), "standardised", "INFO")
    bk = dict(zip(dim_branch.branch_code, dim_branch.branch_key))
    sent = f.text.map(sentiment)
    resp_at = f.responded_at.map(parse_mixed_date) if "responded_at" in f else pd.Series(pd.NaT, index=f.index)
    return pd.DataFrame({
        "feedback_id": f.feedback_id, "date_key": date_key(f.ts),
        "member_key": f.card_number.map(lambda c: cards.get(str(c).strip()) if c else None).astype("Int64"),
        "branch_key": f.bcode.map(bk).astype("Int64"), "channel": f.channel, "topic": f.topic,
        "rating": f.rating_n.astype("Int64"), "sentiment_score": sent.map(lambda x: x[0]),
        "sentiment_label": sent.map(lambda x: x[1]), "is_resolved": f.response_status.eq("resolved"),
        "response_hours": ((pd.to_datetime(resp_at) - pd.to_datetime(f.ts)).dt.total_seconds() / 3600).round(1),
        "comment_text": f.text})


def build_program(pe: pd.DataFrame, dim_branch: pd.DataFrame, dq: DQLog) -> tuple[pd.DataFrame, pd.DataFrame]:
    p = pe.copy()
    p["bcode"] = p.branch_code.map(normalize_branch_code)
    dq.add("mongo.program_events", "nonstandard_branch_codes", int((p.branch_code != p.bcode).sum()),
           "standardised", "INFO")
    dim = pd.DataFrame({"program_key": range(1, len(p) + 1), "event_id": p.event_id, "program_title": p.title,
                        "program_category": p.category, "age_group": p.age_group, "delivery_mode": p.delivery})
    bk = dict(zip(dim_branch.branch_code, dim_branch.branch_key))
    fact = pd.DataFrame({
        "event_id": p.event_id, "date_key": date_key(p.date.map(parse_mixed_date)), "branch_key": p.bcode.map(bk),
        "capacity": p.capacity, "registered": p.registered, "attended": p.attended,
        "attendance_rate": (p.attended / p.capacity.replace(0, np.nan)).round(3),
        "avg_survey_score": p.avg_score, "cost": p.cost})
    return dim, fact
