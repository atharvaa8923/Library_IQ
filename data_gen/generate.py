"""Generate a realistic, reproducible library dataset and seed all three sources.

    MySQL   library_ops        : branches, members, titles, copies, loans, fines, holds
    MongoDB library_engagement : feedback, digital_sessions, program_events, knowledge_docs
    Files   data/external      : census demographics (CSV), publisher catalogue (XLSX), holidays (CSV)

Deliberate data-quality problems are injected so that the ETL has real work to do:
duplicate member accounts, inconsistent branch codes, ISBN-10 / hyphenated ISBNs,
mixed date formats, string-typed ratings, missing values and duplicate documents.

Usage:  python -m data_gen.generate [--scale 1.0]
"""
from __future__ import annotations

import argparse
import random
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pymysql

import config
from data_gen.knowledge_docs import KNOWLEDGE_DOCS
from etl.sql_runner import run_mysql_script

log = config.get_logger("generate")
SEED = 42
START, END = date(2024, 1, 1), date(2026, 10, 31)       # data window

BRANCHES = [
    ("BR001", "Central Library", "Riverton", "Central", "1998-04-12", 6200, 60),
    ("BR002", "Northgate Branch", "Riverton", "North", "2005-09-01", 1800, 48),
    ("BR003", "Eastside Community Library", "Riverton", "East", "2011-02-15", 1400, 44),
    ("BR004", "Harbourview Branch", "Port Ellis", "South", "2001-06-20", 2100, 48),
    ("BR005", "Millbrook Library", "Millbrook", "West", "1987-11-03", 950, 40),
    ("BR006", "University Quarter Library", "Riverton", "Central", "2016-08-29", 2600, 56),
    ("BR007", "Oakridge Branch", "Oakridge", "North", "2009-03-10", 1100, 42),
    ("BR008", "Lakeside Learning Hub", "Port Ellis", "South", "2021-01-18", 1700, 50),
]
CATEGORIES = {   # category: (audience, weight, popularity multiplier)
    "Fiction": ("ADULT", 18, 1.4), "Mystery & Thriller": ("ADULT", 10, 1.6),
    "Romance": ("ADULT", 6, 1.3), "Science Fiction & Fantasy": ("ADULT", 7, 1.3),
    "Biography": ("ADULT", 6, 0.9), "History": ("ADULT", 6, 0.7),
    "Business & Economics": ("ADULT", 4, 0.6), "Health & Wellbeing": ("ADULT", 5, 0.9),
    "Science & Technology": ("ADULT", 5, 0.7), "Self-Help": ("ADULT", 4, 1.0),
    "Cooking": ("ADULT", 3, 0.8), "Travel": ("ADULT", 3, 0.5),
    "Young Adult": ("TEEN", 7, 1.3), "Graphic Novels": ("TEEN", 4, 1.5),
    "Picture Books": ("CHILDREN", 8, 1.7), "Children's Fiction": ("CHILDREN", 8, 1.5),
    "Local History": ("ADULT", 2, 0.3), "Languages": ("ADULT", 2, 0.5),
}
FIRST = ["James", "Mary", "Aiden", "Priya", "Liam", "Olivia", "Noah", "Emma", "Mohammed", "Sofia",
         "Lucas", "Chloe", "Wei", "Aisha", "Daniel", "Grace", "Mateo", "Zara", "Ethan", "Hannah",
         "Kofi", "Isabella", "Ravi", "Mia", "Samuel", "Leila", "Oscar", "Yuki", "Jack", "Amara",
         "Thomas", "Fatima", "Ben", "Elena", "Arjun", "Ruby", "Leo", "Nadia", "Finn", "Maya"]
LAST = ["Smith", "Patel", "Nguyen", "Brown", "Garcia", "Khan", "Wilson", "Chen", "Okafor", "Taylor",
        "Martin", "Singh", "Lopez", "Murphy", "Kim", "Ali", "Walker", "Rossi", "Hughes", "Mensah",
        "Clarke", "Ahmed", "Novak", "Evans", "Silva", "Ward", "Ito", "Bennett", "Haddad", "Price"]
WORDS = ["Silent", "River", "Shadow", "Garden", "Light", "Winter", "Secret", "Last", "Golden", "Hidden",
         "Echo", "Stone", "Midnight", "Paper", "Wild", "Broken", "Northern", "Glass", "Summer", "Lost",
         "City", "Ocean", "Forest", "Memory", "House", "Star", "Road", "Island", "Fire", "Dream"]
NOUNS = ["Kingdom", "Letters", "Promise", "Journey", "Harbour", "Archive", "Map", "Song", "Clock",
         "Daughter", "Machine", "Library", "Orchard", "Voyage", "Signal", "Theory", "Atlas", "Mirror"]
PUBLISHERS = ["Northwind Press", "Harbour & Hale", "Bluequill Books", "Meridian House", "Lantern Publishing",
              "Copperleaf", "Atlas Academic", "Little Owl Kids", "Redbrick Editions", "Silverline Media",
              "Foxglove Press", "Granite Publishing", "Brightpath Learning", "Orchid Books", "Westway Press",
              "Pioneer Non-Fiction", "Kestrel Comics", "Tidewater Audio", "Summit Science", "Evergreen Editions"]

FEEDBACK_TEMPLATES = {
    "collection": (["Great selection of new releases, found exactly what I wanted.",
                    "Love the graphic novel section, it keeps growing.",
                    "Thank you for buying more books in Spanish, very helpful for my family."],
                   ["The waiting list for popular titles is far too long, I waited two months.",
                    "Not enough copies of book club titles, very frustrating.",
                    "The non-fiction section is outdated, many books are old and worn."]),
    "staff": (["Staff were friendly and incredibly helpful finding research material.",
               "The children's librarian is wonderful, my kids love storytime.",
               "Excellent help from staff setting up the library app."],
              ["Staff at the desk were rude and unhelpful when I asked about my account.",
               "Had to wait a long time at the desk, only one person working."]),
    "facilities": (["Beautiful quiet study space and comfortable seating.",
                    "The renovated children's area is fantastic."],
                   ["The study rooms are always booked and the wifi is slow.",
                    "Toilets were dirty and the heating was broken again.",
                    "Not enough power outlets for laptops, very poor."]),
    "opening_hours": (["Really appreciate the Sunday opening hours.",],
                      ["Please open later in the evening, closing at 5pm is useless for working people.",
                       "The branch was closed without notice, very disappointing."]),
    "digital_services": (["The e-book app is easy to use and works great.",
                          "Love borrowing audiobooks for my commute, excellent service."],
                         ["The app keeps crashing and I cannot download e-books.",
                          "E-book waiting lists are terrible, slow and frustrating.",
                          "Login problems with my PIN, the website is confusing."]),
    "programs": (["The coding club for teens is brilliant, my son loves it.",
                  "Excellent author talk, well organised and inspiring.",
                  "Storytime is the highlight of our week, thank you!"],
                 ["The job seeking workshop was cancelled twice, disappointing.",
                  "Storytime is always full, please run more sessions."]),
    "fines": (["Thank you for making children's books fine-free.",],
              ["I was charged a fine for a book I returned on time, unfair.",
               "Fines are too high and the payment kiosk was broken."]),
    "noise": (["Quiet zone is respected, good atmosphere."],
              ["Too noisy in the reading room, people on phones constantly.",
               "Groups talking loudly in the quiet area, staff did nothing."]),
}
PROGRAMS = [("Baby Rhyme Time", "Early Literacy", "0-3"), ("Toddler Storytime", "Early Literacy", "2-5"),
            ("Kids Coding Club", "STEM", "8-12"), ("Teen Game Design", "STEM", "13-17"),
            ("Homework Help", "Learning Support", "8-17"), ("Digital Skills for Seniors", "Digital Inclusion", "65+"),
            ("Job Seekers Workshop", "Employment", "18+"), ("English Conversation Café", "Adult Learning", "18+"),
            ("Author Talk", "Culture", "18+"), ("Book Club", "Culture", "18+"),
            ("Mindfulness Morning", "Wellbeing", "18+"), ("Summer Reading Challenge", "Early Literacy", "5-12")]
SEARCH_TERMS = ["mystery", "cookbook", "python programming", "history of rome", "fantasy series", "self help",
                "dinosaurs", "romance", "biography", "travel guide", "climate change", "graphic novel",
                "learn spanish", "mindfulness", "true crime", "space", "local history", "business strategy"]


# ---------------------------------------------------------------- helpers
def isbn13_check(prefix12: str) -> str:
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(prefix12))
    return prefix12 + str((10 - total % 10) % 10)


def isbn13_to_isbn10(isbn13: str) -> str | None:
    if not isbn13.startswith("978"):
        return None
    core = isbn13[3:12]
    s = sum((10 - i) * int(d) for i, d in enumerate(core))
    chk = (11 - s % 11) % 11
    return core + ("X" if chk == 10 else str(chk))


def hyphenate(isbn13: str) -> str:
    return f"{isbn13[:3]}-{isbn13[3]}-{isbn13[4:8]}-{isbn13[8:12]}-{isbn13[12]}"


def rand_date(rng, a: date, b: date) -> date:
    return a + timedelta(days=int(rng.integers(0, max((b - a).days, 1))))


# ---------------------------------------------------------------- builders
def build_operational(rng: np.random.Generator, scale: float):
    n_members, n_titles = int(3000 * scale), int(900 * scale)
    branches = pd.DataFrame(BRANCHES, columns=["branch_code", "name", "city", "region", "opened_date",
                                               "floor_area_sqm", "weekly_hours"])
    branches["branch_id"] = range(1, len(branches) + 1)
    branch_w = np.array([0.24, 0.13, 0.11, 0.13, 0.06, 0.15, 0.08, 0.10])

    # ---- members (with lapse behaviour for ML)
    mtypes = rng.choice(["ADULT", "CHILD", "TEEN", "SENIOR", "STUDENT"], n_members, p=[.5, .15, .1, .15, .1])
    by = {"ADULT": (1962, 2007), "CHILD": (2014, 2022), "TEEN": (2009, 2013),
          "SENIOR": (1935, 1960), "STUDENT": (1995, 2008)}
    members = []
    for i in range(n_members):
        fn, ln, mt = rng.choice(FIRST), rng.choice(LAST), mtypes[i]
        join = rand_date(rng, date(2015, 1, 1), END - timedelta(days=60)) if rng.random() < .8 \
            else rand_date(rng, START, END - timedelta(days=30))
        members.append(dict(
            member_id=i + 1, card_number=f"2{1000000 + i:07d}{rng.integers(100, 999)}"[:14],
            first_name=fn, last_name=ln,
            email=None if rng.random() < .07 else f"{fn.lower()}.{ln.lower()}{rng.integers(1, 999)}@example.com",
            phone=None if rng.random() < .2 else f"+1-555-{rng.integers(100, 999)}-{rng.integers(1000, 9999)}",
            birth_year=int(rng.integers(*by[mt])), home_branch_id=int(rng.choice(branches.branch_id, p=branch_w)),
            membership_type=mt, join_date=join, status="ACTIVE"))
    members = pd.DataFrame(members)
    # activity propensity & lapse date (hidden ground truth driving the churn model)
    members["propensity"] = rng.gamma(1.5, 1.0, n_members) * np.where(members.membership_type == "CHILD", 1.4, 1.0)
    lapse = []
    for _, m in members.iterrows():
        p_lapse = 0.45 if m.propensity < 0.8 else 0.2
        start = max(m.join_date, START)
        lapse.append(rand_date(rng, start + timedelta(days=30), END + timedelta(days=200))
                     if rng.random() < p_lapse else date(2099, 1, 1))
    members["lapse_date"] = lapse

    # ---- duplicate member accounts (data-quality issue: same person registered twice)
    dup_src = members.sample(int(70 * scale), random_state=SEED)
    dups = dup_src.copy()
    dups["member_id"] = range(n_members + 1, n_members + 1 + len(dups))
    dups["card_number"] = [f"29{rng.integers(10**10, 10**11)}"[:14] for _ in range(len(dups))]
    dups["email"] = dups.email.str.upper()               # trigger lower-cases it
    dups["first_name"] = dups.first_name.str.upper()
    dups["join_date"] = [min(END - timedelta(days=5), d + timedelta(days=int(rng.integers(30, 600))))
                         for d in dups.join_date]
    dups["propensity"] = 0.2
    members = pd.concat([members, dups], ignore_index=True)
    expired = members.sample(frac=.05, random_state=1).index
    members.loc[expired, "status"] = "EXPIRED"
    members.loc[members.sample(frac=.01, random_state=2).index, "status"] = "SUSPENDED"

    # ---- authors, publishers, titles
    authors = pd.DataFrame({"author_id": range(1, 221),
                            "full_name": list({f"{rng.choice(FIRST)} {rng.choice(LAST)}" for _ in range(600)})[:220]})
    authors["author_id"] = range(1, len(authors) + 1)
    authors["country"] = rng.choice(["USA", "UK", "Canada", "Australia", "India", "Nigeria", "Ireland", "Japan"],
                                    len(authors))
    publishers = pd.DataFrame({"publisher_id": range(1, len(PUBLISHERS) + 1), "name": PUBLISHERS})
    cats, cw = list(CATEGORIES), np.array([v[1] for v in CATEGORIES.values()], float)
    titles, used = [], set()
    for i in range(n_titles):
        cat = rng.choice(cats, p=cw / cw.sum())
        aud = CATEGORIES[cat][0]
        while True:
            isbn = isbn13_check("978" + "".join(str(d) for d in rng.integers(0, 10, 9)))
            if isbn not in used:
                used.add(isbn)
                break
        fmt = rng.choice(["PRINT", "EBOOK", "AUDIOBOOK", "DVD"], p=[.68, .18, .1, .04])
        name = f"The {rng.choice(WORDS)} {rng.choice(NOUNS)}" if rng.random() < .6 else \
            f"{rng.choice(WORDS)} {rng.choice(NOUNS)}{rng.choice(['', ' Rising', ': A Novel', ' Returns', ' of Tomorrow'])}"
        titles.append(dict(title_id=i + 1, isbn13=isbn, title=name, author_id=int(rng.integers(1, len(authors) + 1)),
                           publisher_id=int(rng.integers(1, len(PUBLISHERS) + 1)), category=cat, audience=aud,
                           format=fmt, pub_year=int(rng.integers(1990, 2027)),
                           language=rng.choice(["English", "Spanish", "French", "Mandarin"], p=[.88, .06, .03, .03]),
                           list_price=round(float(rng.uniform(8, 45)), 2)))
    titles = pd.DataFrame(titles)
    # popularity: category multiplier x heavy-tailed title effect x recency
    titles["popularity"] = [CATEGORIES[c][2] for c in titles.category] * rng.lognormal(0, .8, len(titles)) * \
        np.where(titles.pub_year >= 2023, 1.8, 1.0)

    # ---- copies (physical only; e-formats circulate via the digital platform)
    phys = titles[titles.format.isin(["PRINT", "DVD"])]
    copies, cid = [], 1
    for _, t in phys.iterrows():
        n = int(np.clip(round(t.popularity * 2.2 + rng.integers(0, 2)), 1, 12))
        for _ in range(n):
            copies.append(dict(copy_id=cid, title_id=t.title_id, branch_id=int(rng.choice(branches.branch_id, p=branch_w)),
                               barcode=f"3{cid:010d}", acquired_date=max(date(t.pub_year, 1, 1), date(2010, 1, 1))
                               if t.pub_year < 2024 else rand_date(rng, date(t.pub_year, 1, 1), date(t.pub_year, 12, 28)),
                               status="AVAILABLE", unit_cost=round(t.list_price * .62, 2),
                               popularity=t.popularity, fmt=t.format))
            cid += 1
    copies = pd.DataFrame(copies)
    copies["acquired_date"] = [min(d, END - timedelta(days=10)) for d in copies.acquired_date]

    # ---- loans: simulate each copy's timeline so loans never overlap
    seasonal = {1: 1.05, 2: 1.0, 3: 1.0, 4: .95, 5: .9, 6: 1.05, 7: 1.3, 8: 1.25, 9: .95, 10: 1.0, 11: .95, 12: .85}
    mem_arr = members[members.member_id <= n_members]
    join_ord = np.array([d.toordinal() for d in mem_arr.join_date])
    lapse_ord = np.array([d.toordinal() for d in mem_arr.lapse_date])
    prop = mem_arr.propensity.to_numpy()
    mids, mtype_arr = mem_arr.member_id.to_numpy(), mem_arr.membership_type.to_numpy()
    home = mem_arr.home_branch_id.to_numpy()
    aud_ok = {"CHILDREN": {"CHILD", "ADULT", "SENIOR"}, "TEEN": {"TEEN", "STUDENT", "ADULT"}}
    title_aud = titles.set_index("title_id").audience.to_dict()
    loans, lid = [], 1
    end_ord = END.toordinal()
    for _, c in copies.iterrows():
        mean_gap = max(3, 40 / c.popularity)
        t = max(c.acquired_date, START).toordinal() + int(rng.uniform(0, 2 * mean_gap + 21))
        aud = title_aud[c.title_id]
        while t < end_ord:
            day = date.fromordinal(t)
            elig = (join_ord <= t) & (lapse_ord > t)
            if aud in aud_ok:
                elig &= np.isin(mtype_arr, list(aud_ok[aud]))
            w = prop * elig * np.where(home == c.branch_id, 3.0, 0.4)
            if w.sum() == 0 or rng.random() > seasonal[day.month] / 1.3:
                t += int(rng.exponential(mean_gap)) + 1
                continue
            k = rng.choice(len(w), p=w / w.sum())
            loan_len = 7 if c.fmt == "DVD" else 21
            renew = int(rng.choice([0, 0, 0, 1, 1, 2, 3]))
            due = day + timedelta(days=loan_len * (1 + renew))
            kept = int(rng.normal(loan_len * (1 + renew) * .75, 6))
            if rng.random() < .14:
                kept = loan_len * (1 + renew) + int(rng.exponential(9)) + 1      # overdue return
            kept = max(1, kept)
            ret = day + timedelta(days=kept)
            hour = int(rng.choice(range(9, 20)))
            loans.append(dict(loan_id=lid, copy_id=c.copy_id, member_id=int(mids[k]),
                              branch_id=int(c.branch_id if rng.random() < .85 else rng.choice(branches.branch_id)),
                              checkout_date=datetime(day.year, day.month, day.day, hour, int(rng.integers(0, 60))),
                              due_date=due, return_date=None if ret > END else
                              datetime(ret.year, ret.month, ret.day, int(rng.integers(9, 20)), int(rng.integers(0, 60))),
                              renewals=renew, channel=rng.choice(["DESK", "SELF_CHECK", "ONLINE"], p=[.35, .55, .1])))
            lid += 1
            t = ret.toordinal() + int(rng.exponential(mean_gap)) + 1
    loans = pd.DataFrame(loans)

    # copy statuses
    open_copies = set(loans[loans.return_date.isna()].copy_id)
    copies.loc[copies.copy_id.isin(open_copies), "status"] = "ON_LOAN"
    idle = copies[~copies.copy_id.isin(open_copies)].sample(frac=.04, random_state=3).index
    copies.loc[idle, "status"] = rng.choice(["LOST", "DAMAGED", "WITHDRAWN"], len(idle))

    # ---- fines (historic; new ones come from the MySQL trigger)
    mt = members.set_index("member_id").membership_type.to_dict()
    fines, fid = [], 1
    for _, l in loans.dropna(subset=["return_date"]).iterrows():
        days = (l.return_date.date() - l.due_date).days
        if days <= 0:
            continue
        fine_free = mt[l.member_id] in ("CHILD", "SENIOR") and l.checkout_date.date() >= date(2024, 7, 1)
        if fine_free:
            continue
        amt = min(days * .25, 10.0)
        assessed = l.return_date.date()
        waived = rng.random() < .08
        paid = None if waived or rng.random() < .25 else min(END, assessed + timedelta(days=int(rng.exponential(12))))
        fines.append(dict(fine_id=fid, loan_id=l.loan_id, member_id=l.member_id, amount=round(amt, 2),
                          reason="OVERDUE", assessed_date=assessed, paid_date=paid, waived=waived))
        fid += 1
    for cid_ in copies[copies.status == "LOST"].copy_id:
        lost = loans[loans.copy_id == cid_]
        if len(lost):
            l = lost.iloc[-1]
            cost = float(copies.loc[copies.copy_id == cid_, "unit_cost"].iloc[0]) / .62 + 5
            fines.append(dict(fine_id=fid, loan_id=l.loan_id, member_id=l.member_id, amount=round(cost, 2),
                              reason="LOST", assessed_date=l.due_date + timedelta(days=45), paid_date=None, waived=False))
            fid += 1
    fines = pd.DataFrame(fines)
    fines["assessed_date"] = [min(d, END) for d in fines.assessed_date]

    # ---- holds (driven by popularity)
    holds = []
    pw = titles.popularity.to_numpy() ** 2
    hot_idx = rng.choice(len(titles), int(5000 * scale), p=pw / pw.sum())
    for hid, ti in enumerate(hot_idx, start=1):
        t = titles.iloc[ti]
        k = int(rng.integers(0, n_members))
        req = rand_date(rng, max(START, mem_arr.join_date.iloc[k]), END)
        wait = int(rng.gamma(2, 4 + t.popularity * 3))
        status = rng.choice(["FULFILLED", "CANCELLED", "EXPIRED"], p=[.82, .1, .08])
        ful = req + timedelta(days=wait) if status == "FULFILLED" else None
        if ful and ful > END:
            ful, status = None, "WAITING"
        holds.append(dict(hold_id=hid, title_id=int(t.title_id), member_id=int(mids[k]),
                          pickup_branch_id=int(home[k]), request_date=req, fulfilled_date=ful, status=status))
    holds = pd.DataFrame(holds)
    return branches, members, authors, publishers, titles, copies, loans, fines, holds


def build_documents(rng, members, titles, branches, loans, scale: float):
    """MongoDB documents with nested structures and deliberate inconsistencies."""
    active = members[members.member_id <= members.member_id.max()]
    cards = active.card_number.to_numpy()
    codes = branches.branch_code.tolist()

    def messy_code(code: str) -> str:            # BR003 -> br-003 / Br3 / BR003
        r = rng.random()
        if r < .12:
            return f"br-{code[2:]}"
        if r < .2:
            return f"Br{int(code[2:])}"
        return code

    # ---- feedback
    feedback = []
    topic_w = {"collection": .22, "staff": .14, "facilities": .14, "opening_hours": .08,
               "digital_services": .16, "programs": .1, "fines": .06, "noise": .1}
    branch_neg = {"BR003": .6, "BR005": .55, "BR007": .5}   # some branches struggle (insight to discover)
    for i in range(int(2600 * scale)):
        topic = rng.choice(list(topic_w), p=list(topic_w.values()))
        bcode = rng.choice(codes)
        neg = rng.random() < branch_neg.get(bcode, .32) + (.15 if topic == "digital_services" else 0)
        text = rng.choice(FEEDBACK_TEMPLATES[topic][1 if neg else 0])
        rating = int(rng.integers(1, 3)) if neg else int(rng.integers(4, 6))
        ts = datetime.combine(rand_date(rng, START, END), datetime.min.time()) + timedelta(hours=int(rng.integers(8, 21)))
        doc = {"feedback_id": f"FB{i + 1:06d}",
               "member": {"card_number": str(rng.choice(cards)), "anonymous": False},
               "branch_code": messy_code(bcode),
               "channel": rng.choice(["web_form", "app", "email", "comment_card", "in_person"]),
               "submitted_at": ts if rng.random() > .1 else ts.strftime("%d/%m/%Y %H:%M"),   # mixed types
               "rating": rating if rng.random() > .08 else str(rating),                       # string-typed
               "topic": topic, "text": text,
               "tags": [topic] + (["urgent"] if neg and rng.random() < .1 else []),
               "response": None}
        if rng.random() < .05:
            doc["rating"] = None
        if rng.random() < .04:
            doc["member"] = {"card_number": None, "anonymous": True}
        if rng.random() < .8:
            hrs = float(rng.gamma(2, 30 if bcode not in branch_neg else 70))
            doc["response"] = {"status": "resolved" if rng.random() < .85 else "in_progress",
                               "staff_id": f"S{rng.integers(100, 160)}",
                               "responded_at": ts + timedelta(hours=hrs)}
        feedback.append(doc)
    feedback += [dict(d, _dup=True) for d in rng.choice(feedback, int(40 * scale), replace=False)]  # duplicates

    # ---- digital sessions (nested event arrays)
    digital = titles[titles.format.isin(["EBOOK", "AUDIOBOOK"])]
    d_isbn, d_w = digital.isbn13.to_numpy(), digital.popularity.to_numpy()
    sessions = []
    for i in range(int(9000 * scale)):
        day = rand_date(rng, START, END)
        growth = 1 + (day - START).days / 1000            # digital usage grows over time
        if rng.random() > growth / 2.1:
            continue
        start = datetime.combine(day, datetime.min.time()) + timedelta(hours=int(rng.integers(6, 24)),
                                                                       minutes=int(rng.integers(0, 60)))
        evs, t = [], start
        for _ in range(int(rng.integers(1, 6))):
            et = rng.choice(["search", "borrow_ebook", "read", "stream", "place_hold"], p=[.35, .25, .2, .12, .08])
            t += timedelta(minutes=int(rng.integers(1, 15)))
            ev = {"type": et, "ts": t}
            if et == "search":
                ev["query"] = rng.choice(SEARCH_TERMS)
            else:
                ev["isbn"] = str(rng.choice(d_isbn, p=d_w / d_w.sum()))
            if et in ("read", "stream"):
                ev["duration_min"] = round(float(rng.gamma(2, 15)), 1)
            evs.append(ev)
        card = str(rng.choice(cards))
        sessions.append({"session_id": f"DS{i + 1:07d}",
                         "card_number": card if rng.random() > .05 else f" {card.lower()} ",
                         "started_at": start,
                         "platform": {"type": rng.choice(["mobile_app", "web", "kiosk"], p=[.6, .35, .05]),
                                      "device": rng.choice(["ios", "android", "windows", "macos", "chromeos"]),
                                      "app_version": f"5.{rng.integers(0, 9)}.{rng.integers(0, 20)}"},
                         "geo": {"branch_wifi": messy_code(rng.choice(codes)) if rng.random() < .2 else None},
                         "events": evs})

    # ---- program events
    programs = []
    for i in range(int(700 * scale)):
        title, cat, age = PROGRAMS[int(rng.integers(0, len(PROGRAMS)))]
        bcode = rng.choice(codes)
        cap = int(rng.choice([15, 20, 25, 30, 40, 60]))
        reg = int(min(cap, rng.poisson(cap * (.95 if cat == "Early Literacy" else .7))))
        att = int(rng.binomial(reg, .82 if cat != "Employment" else .6)) if reg else 0
        d = rand_date(rng, START, END)
        programs.append({"event_id": f"EV{i + 1:05d}", "branch_code": messy_code(bcode), "title": title,
                         "category": cat, "age_group": age,
                         "schedule": {"date": d.isoformat(), "start_time": f"{rng.integers(9, 19)}:00",
                                      "duration_min": int(rng.choice([45, 60, 90, 120]))},
                         "delivery": rng.choice(["in_person", "online", "hybrid"], p=[.8, .12, .08]),
                         "capacity": cap,
                         "attendance": {"registered": reg, "attended": att, "waitlist": max(0, int(rng.poisson(cap * .2)) if reg == cap else 0)},
                         "survey": {"responses": int(att * .4),
                                    "avg_score": round(float(np.clip(rng.normal(4.4 if cat in ('Early Literacy', 'STEM') else 3.9, .4), 1, 5)), 2)
                                    if att else None},
                         "cost": round(float(rng.uniform(40, 400)), 2),
                         "presenters": [{"name": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
                                         "type": rng.choice(["staff", "volunteer", "partner"])}]})
    return feedback, sessions, programs


def build_external_files(rng, branches, titles):
    config.EXTERNAL_DIR.mkdir(parents=True, exist_ok=True)
    # Census-style demographics per branch catchment, with inconsistent branch IDs and formats
    rows = []
    pops = [182000, 64000, 71000, 88000, 23000, 52000, 39000, 58000]
    incomes = [61000, 74000, 41000, 55000, 47000, 38000, 69000, 52000]
    nonet = [6.5, 4.2, 21.3, 12.1, 17.8, 9.4, 5.1, 14.6]
    for (code, name, *_), p, inc, nn in zip(BRANCHES, pops, incomes, nonet):
        fmt = rng.choice(["{c}", "{lc}", "BR-{n}"])
        rows.append({"Branch ID": fmt.format(c=code, lc=code.lower(), n=code[2:]),
                     "Catchment Area": name.replace(" Library", "").replace(" Branch", ""),
                     "Population (2025 est.)": f"{p:,}", "Median Household Income": f"${inc:,}",
                     "% Aged 0-14": round(float(rng.uniform(12, 22)), 1), "% Aged 65+": round(float(rng.uniform(11, 26)), 1),
                     "% Households Without Internet": nn, "Survey Year": 2025})
    rows.append(dict(rows[2]))           # duplicate row in the external file
    pd.DataFrame(rows).to_csv(config.EXTERNAL_DIR / "census_branch_demographics.csv", index=False)

    # Publisher metadata catalogue: mixed ISBN-10 / hyphenated ISBN-13, duplicates, blanks
    cat_rows = []
    for _, t in titles.sample(frac=.85, random_state=5).iterrows():
        r = rng.random()
        isbn = isbn13_to_isbn10(t.isbn13) if r < .2 else hyphenate(t.isbn13) if r < .5 else t.isbn13
        cat_rows.append({"ISBN": isbn, "Title": t.title.upper() if rng.random() < .1 else t.title,
                         "Pages": None if rng.random() < .06 else int(rng.integers(32, 720)),
                         "Subjects": "; ".join(rng.choice(["Family", "Adventure", "Crime", "Friendship", "Science",
                                                           "War", "Love", "Identity", "Nature", "Technology",
                                                           "Leadership", "Food", "Animals", "Space"], 2, replace=False)),
                         "Award Winner": rng.choice(["Y", "N", "yes", "no", ""], p=[.05, .6, .03, .27, .05]),
                         "Publication Date": rng.choice([f"{t.pub_year}-03-15", f"15/03/{t.pub_year}", str(t.pub_year)])})
    cat = pd.DataFrame(cat_rows)
    cat = pd.concat([cat, cat.sample(25, random_state=6)])
    cat.to_excel(config.EXTERNAL_DIR / "publisher_catalog.xlsx", index=False, sheet_name="catalog")

    hol = [("2024-01-01", "New Year's Day"), ("2024-04-01", "Easter Monday"), ("2024-05-27", "Memorial Day"),
           ("2024-07-04", "Independence Day"), ("2024-09-02", "Labor Day"), ("2024-11-28", "Thanksgiving"),
           ("2024-12-25", "Christmas Day"), ("2025-01-01", "New Year's Day"), ("2025-04-21", "Easter Monday"),
           ("2025-05-26", "Memorial Day"), ("2025-07-04", "Independence Day"), ("2025-09-01", "Labor Day"),
           ("2025-11-27", "Thanksgiving"), ("2025-12-25", "Christmas Day"), ("2026-01-01", "New Year's Day"),
           ("2026-04-06", "Easter Monday"), ("2026-05-25", "Memorial Day"), ("2026-07-04", "Independence Day"),
           ("2026-09-07", "Labor Day")]
    pd.DataFrame(hol, columns=["date", "holiday"]).to_csv(config.EXTERNAL_DIR / "public_holidays.csv", index=False)


# ---------------------------------------------------------------- seeding
def _insert(cur, table: str, df: pd.DataFrame, cols: list[str], batch: int = 2000):
    sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join(['%s'] * len(cols))})"
    data = df[cols].astype(object).where(df[cols].notna(), None).values.tolist()
    for i in range(0, len(data), batch):
        cur.executemany(sql, data[i:i + batch])


def seed_mysql(branches, members, authors, publishers, titles, copies, loans, fines, holds):
    run_mysql_script(config.ROOT / "sql/mysql/01_schema.sql")
    run_mysql_script(config.ROOT / "sql/mysql/02_routines.sql", database="library_ops")
    conn = pymysql.connect(**config.MYSQL, autocommit=False)
    with conn.cursor() as cur:
        _insert(cur, "branches", branches, ["branch_id", "branch_code", "name", "city", "region", "opened_date",
                                            "floor_area_sqm", "weekly_hours"])
        _insert(cur, "members", members, ["member_id", "card_number", "first_name", "last_name", "email", "phone",
                                          "birth_year", "home_branch_id", "membership_type", "join_date", "status"])
        _insert(cur, "authors", authors, ["author_id", "full_name", "country"])
        _insert(cur, "publishers", publishers, ["publisher_id", "name"])
        _insert(cur, "titles", titles, ["title_id", "isbn13", "title", "author_id", "publisher_id", "category",
                                        "audience", "format", "pub_year", "language", "list_price"])
        _insert(cur, "copies", copies, ["copy_id", "title_id", "branch_id", "barcode", "acquired_date", "status",
                                        "unit_cost"])
        _insert(cur, "loans", loans, ["loan_id", "copy_id", "member_id", "branch_id", "checkout_date", "due_date",
                                      "return_date", "renewals", "channel"])
        _insert(cur, "fines", fines, ["fine_id", "loan_id", "member_id", "amount", "reason", "assessed_date",
                                      "paid_date", "waived"])
        _insert(cur, "holds", holds, ["hold_id", "title_id", "member_id", "pickup_branch_id", "request_date",
                                      "fulfilled_date", "status"])
    conn.commit()
    conn.close()


def seed_mongo(feedback, sessions, programs):
    db = config.mongo_db()
    for c in ["feedback", "digital_sessions", "program_events", "knowledge_docs", "kb_chunks"]:
        db[c].drop()
    for d in feedback:
        d.pop("_id", None)
        d.pop("_dup", None)
    db.feedback.insert_many([dict(d) for d in feedback])
    db.digital_sessions.insert_many(sessions)
    db.program_events.insert_many(programs)
    db.knowledge_docs.insert_many([dict(d, updated_at=datetime(2025, 6, 1)) for d in KNOWLEDGE_DOCS])
    # indexes
    db.feedback.create_index([("branch_code", 1), ("submitted_at", -1)])
    db.feedback.create_index([("text", "text"), ("topic", "text")], name="feedback_text")
    db.digital_sessions.create_index("card_number")
    db.digital_sessions.create_index([("started_at", -1)])
    db.digital_sessions.create_index("events.isbn")
    db.program_events.create_index("event_id", unique=True)
    db.knowledge_docs.create_index("doc_id", unique=True)
    db.knowledge_docs.create_index([("title", "text"), ("body", "text")], name="kb_text")


def main(scale: float = 1.0):
    rng = np.random.default_rng(SEED)
    random.seed(SEED)
    log.info("Building operational dataset (scale=%s)", scale)
    ops = build_operational(rng, scale)
    branches, members, authors, publishers, titles, copies, loans, fines, holds = ops
    log.info("members=%d titles=%d copies=%d loans=%d fines=%d holds=%d", len(members), len(titles),
             len(copies), len(loans), len(fines), len(holds))
    seed_mysql(*ops)
    log.info("MySQL seeded")
    fb, ss, pr = build_documents(rng, members, titles, branches, loans, scale)
    seed_mongo(fb, ss, pr)
    log.info("MongoDB seeded: feedback=%d sessions=%d programs=%d docs=%d", len(fb), len(ss), len(pr),
             len(KNOWLEDGE_DOCS))
    build_external_files(rng, branches, titles)
    log.info("External files written to %s", config.EXTERNAL_DIR)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=float, default=1.0)
    main(ap.parse_args().scale)
