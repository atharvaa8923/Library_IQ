"""Central configuration and database connection helpers (single source of truth)."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

MYSQL = dict(
    host=os.getenv("MYSQL_HOST", "127.0.0.1"),
    port=int(os.getenv("MYSQL_PORT", 3306)),
    user=os.getenv("MYSQL_USER", "library"),
    password=os.getenv("MYSQL_PASSWORD", ""),
    database=os.getenv("MYSQL_DB", "library_ops"),
)
MONGO_URI = os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017")
MONGO_DB = os.getenv("MONGO_DB", "library_engagement")
PG = dict(
    host=os.getenv("PG_HOST", "127.0.0.1"),
    port=int(os.getenv("PG_PORT", 5432)),
    user=os.getenv("PG_USER", "library"),
    password=os.getenv("PG_PASSWORD", ""),
    dbname=os.getenv("PG_DB", "library_dw"),
)
PG_READER = dict(PG, user=os.getenv("PG_READER_USER", "library_reader"),
                 password=os.getenv("PG_READER_PASSWORD", ""))

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
LLAMA_MODEL = os.getenv("LLAMA_MODEL", "llama3.2:3b")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")

EXTERNAL_DIR = ROOT / "data" / "external"
FIG_DIR = ROOT / "reports" / "figures"
LOG_DIR = ROOT / "logs"


def mysql_url() -> str:
    m = MYSQL
    from sqlalchemy.engine import URL
    return URL.create("mysql+pymysql", username=m["user"], password=m["password"], host=m["host"], port=m["port"], database=m["database"])


def pg_url(reader: bool = False) -> str:
    p = PG_READER if reader else PG
    from sqlalchemy.engine import URL
    return URL.create("postgresql+psycopg2", username=p["user"], password=p["password"], host=p["host"], port=p["port"], database=p["dbname"])


def mysql_engine():
    from sqlalchemy import create_engine
    return create_engine(mysql_url(), pool_pre_ping=True)


def pg_engine(reader: bool = False):
    from sqlalchemy import create_engine
    return create_engine(pg_url(reader), pool_pre_ping=True)


def mongo_db():
    from pymongo import MongoClient
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)[MONGO_DB]


def get_logger(name: str) -> logging.Logger:
    LOG_DIR.mkdir(exist_ok=True)
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        for h in (logging.StreamHandler(), logging.FileHandler(LOG_DIR / "libraryiq.log")):
            h.setFormatter(fmt)
            logger.addHandler(h)
    return logger
