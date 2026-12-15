"""Extract from MySQL (SQL), MongoDB (aggregation pipelines) and external files (CSV/XLSX)."""
from __future__ import annotations

import pandas as pd

import config

log = config.get_logger("extract")

MYSQL_QUERIES = {
    "branches": "SELECT * FROM branches",
    "members": "SELECT * FROM members",
    # Denormalise author / publisher names at extract time (join in the source system)
    "titles": """SELECT t.*, a.full_name AS author, p.name AS publisher
                 FROM titles t JOIN authors a ON a.author_id = t.author_id
                 JOIN publishers p ON p.publisher_id = t.publisher_id""",
    "copies": "SELECT * FROM copies",
    "loans": "SELECT * FROM loans",
    "fines": "SELECT * FROM fines",
    "holds": "SELECT * FROM holds",
}


def extract_mysql() -> dict[str, pd.DataFrame]:
    eng = config.mysql_engine()
    out = {}
    with eng.connect() as conn:
        for name, sql in MYSQL_QUERIES.items():
            out[name] = pd.read_sql(sql, conn)
            log.info("mysql.%s: %d rows", name, len(out[name]))
    return out


# ---------------------------------------------------------------- MongoDB pipelines
FEEDBACK_PIPELINE = [
    {"$project": {"_id": 0, "feedback_id": 1, "branch_code": 1, "channel": 1, "submitted_at": 1,
                  "rating": 1, "topic": 1, "text": 1,
                  "card_number": "$member.card_number",
                  "response_status": "$response.status",
                  "responded_at": "$response.responded_at",
                  "tag_count": {"$size": {"$ifNull": ["$tags", []]}}}},
]

# Flatten the nested events[] array: one output row per event
DIGITAL_EVENTS_PIPELINE = [
    {"$unwind": {"path": "$events", "includeArrayIndex": "event_index"}},
    {"$project": {"_id": 0, "session_id": 1, "event_index": 1, "card_number": 1,
                  "platform": "$platform.type", "device": "$platform.device",
                  "type": "$events.type", "ts": "$events.ts", "isbn": "$events.isbn",
                  "query": "$events.query", "duration_min": "$events.duration_min"}},
]

PROGRAM_PIPELINE = [
    {"$project": {"_id": 0, "event_id": 1, "branch_code": 1, "title": 1, "category": 1, "age_group": 1,
                  "delivery": 1, "capacity": 1, "cost": 1,
                  "date": "$schedule.date", "registered": "$attendance.registered",
                  "attended": "$attendance.attended", "avg_score": "$survey.avg_score",
                  "presenter_count": {"$size": {"$ifNull": ["$presenters", []]}}}},
]


def extract_mongo() -> dict[str, pd.DataFrame]:
    db = config.mongo_db()
    out = {
        "feedback": pd.DataFrame(list(db.feedback.aggregate(FEEDBACK_PIPELINE))),
        "digital_events": pd.DataFrame(list(db.digital_sessions.aggregate(DIGITAL_EVENTS_PIPELINE, allowDiskUse=True))),
        "program_events": pd.DataFrame(list(db.program_events.aggregate(PROGRAM_PIPELINE))),
    }
    for k, v in out.items():
        log.info("mongo.%s: %d rows", k, len(v))
    return out


def extract_files() -> dict[str, pd.DataFrame]:
    d = config.EXTERNAL_DIR
    out = {
        "census": pd.read_csv(d / "census_branch_demographics.csv"),
        "catalog": pd.read_excel(d / "publisher_catalog.xlsx", sheet_name="catalog", dtype={"ISBN": str}),
        "holidays": pd.read_csv(d / "public_holidays.csv"),
    }
    for k, v in out.items():
        log.info("file.%s: %d rows", k, len(v))
    return out
