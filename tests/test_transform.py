"""Unit tests for cleaning / standardisation / dedup logic (no databases needed)."""
from datetime import date

import pandas as pd
import pytest

from etl import transform as T


@pytest.mark.parametrize("raw,expected", [
    ("BR003", "BR003"), ("br-003", "BR003"), ("Br3", "BR003"), ("BR-012", "BR012"), (" br_7 ", "BR007"),
    ("XX01", None), (None, None), (float("nan"), None)])
def test_normalize_branch_code(raw, expected):
    assert T.normalize_branch_code(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("9780306406157", "9780306406157"),          # valid ISBN-13
    ("978-0-306-40615-7", "9780306406157"),      # hyphenated
    ("0306406152", "9780306406157"),             # ISBN-10 converted
    ("9780306406158", None),                     # bad check digit
    ("abc", None), (None, None)])
def test_normalize_isbn(raw, expected):
    assert T.normalize_isbn(raw) == expected


def test_parse_mixed_date():
    assert T.parse_mixed_date("15/03/2025 14:30") == pd.Timestamp("2025-03-15 14:30")
    assert T.parse_mixed_date("2025-03-15") == pd.Timestamp("2025-03-15")
    assert T.parse_mixed_date(date(2025, 3, 15)) == pd.Timestamp("2025-03-15")
    assert T.parse_mixed_date("not a date") is None
    assert T.parse_mixed_date(None) is None


@pytest.mark.parametrize("raw,expected", [(4, 4), ("5", 5), ("3.0", 3), (None, None), ("x", None), (9, None)])
def test_to_rating(raw, expected):
    assert T.to_rating(raw) == expected


def test_parse_money_and_bool():
    assert T.parse_money("$61,000") == 61000.0
    assert T.parse_money("182,000") == 182000.0
    assert T.parse_bool("Y") and T.parse_bool("yes") and not T.parse_bool("") and not T.parse_bool("N")


def test_age_band():
    assert T.age_band(2020, 2026) == "0-12"
    assert T.age_band(1950, 2026) == "65+"
    assert T.age_band(None, 2026) == "Unknown"


def test_sentiment():
    s, label = T.sentiment("Staff were friendly and incredibly helpful")
    assert s > 0 and label == "positive"
    s, label = T.sentiment("The app keeps crashing and the wifi is slow, very poor")
    assert s < 0 and label == "negative"
    assert T.sentiment("") == (0.0, "neutral")


def test_dedupe_members_merges_case_variant_email_and_keeps_oldest():
    m = pd.DataFrame({
        "member_id": [1, 2, 3, 4, 5],
        "first_name": ["Ann", "ANN", "Bob", "Cy", "CY"],
        "last_name": ["Lee", "Lee", "Ray", "Ng", "Ng"],
        "email": ["ann@x.com", "ann@x.com", "bob@x.com", None, None],
        "birth_year": [1990, 1990, 1980, 2000, 2000],
        "home_branch_id": [1, 1, 2, 3, 3],
        "join_date": [date(2020, 1, 1), date(2022, 1, 1), date(2021, 1, 1), date(2023, 5, 1), date(2019, 5, 1)],
    })
    dq = T.DQLog()
    survivors, mapping = T.dedupe_members(m, dq)
    assert sorted(survivors.member_id) == [1, 3, 5]
    assert mapping[2] == 1                 # later duplicate -> oldest account
    assert mapping[4] == 5                 # matched on name + birth year + branch when no email
    assert dq.issues[0]["affected_rows"] == 2


def test_build_dim_date_flags_holidays_and_weekends():
    hol = pd.DataFrame({"date": ["2025-12-25"], "holiday": ["Christmas Day"]})
    d = T.build_dim_date(date(2025, 12, 1), date(2025, 12, 31), hol)
    xmas = d[d.date_key == 20251225].iloc[0]
    assert xmas.is_holiday and xmas.holiday_name == "Christmas Day"
    assert d[d.date_key == 20251227].iloc[0].is_weekend        # Saturday
    assert len(d) == 31


def test_fact_loans_overdue_logic():
    loans = pd.DataFrame({"loan_id": [1, 2], "copy_id": [10, 10], "member_id": [1, 1], "branch_id": [1, 1],
                          "checkout_date": pd.to_datetime(["2025-01-01 10:00", "2025-02-01 10:00"]),
                          "due_date": [date(2025, 1, 22), date(2025, 2, 22)],
                          "return_date": pd.to_datetime(["2025-01-20 12:00", None]),
                          "renewals": [0, 0], "channel": ["DESK", "ONLINE"]})
    copies = pd.DataFrame({"copy_id": [10], "title_id": [100]})
    dm = pd.DataFrame({"member_id": [1], "member_key": [7]})
    dt = pd.DataFrame({"title_id": [100], "title_key": [3]})
    db = pd.DataFrame({"branch_id": [1], "branch_key": [1]})
    f = T.build_fact_loans(loans, copies, {1: 1}, dm, dt, db, as_of=date(2025, 3, 1))
    assert list(f.is_overdue) == [False, True]
    assert f.days_overdue.iloc[1] == 7                         # open loan measured to as-of date
    assert f.member_key.iloc[0] == 7 and f.title_key.iloc[0] == 3
