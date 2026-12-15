"""Execute .sql script files against MySQL (DELIMITER-aware) and PostgreSQL."""
from __future__ import annotations

import re
from pathlib import Path

import psycopg2
import pymysql

import config


def split_mysql_script(text: str) -> list[str]:
    """Split a MySQL script into statements, honouring DELIMITER directives."""
    statements, buf, delim = [], [], ";"
    for line in text.splitlines():
        stripped = line.strip()
        m = re.match(r"(?i)^DELIMITER\s+(\S+)\s*$", stripped)
        if m:
            delim = m.group(1)
            continue
        if not buf and (stripped.startswith("--") or not stripped):
            continue
        buf.append(line)
        if stripped.endswith(delim):
            stmt = "\n".join(buf).rstrip()
            stmt = stmt[: -len(delim)].strip()
            if stmt:
                statements.append(stmt)
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def run_mysql_script(path: Path, database: str | None = None) -> int:
    conn = pymysql.connect(host=config.MYSQL["host"], port=config.MYSQL["port"],
                           user="root", password=_mysql_root_pw(),
                           database=database, autocommit=True)
    n = 0
    with conn.cursor() as cur:
        for stmt in split_mysql_script(Path(path).read_text()):
            cur.execute(stmt)
            n += 1
    conn.close()
    return n


def run_pg_script(path: Path) -> None:
    conn = psycopg2.connect(**config.PG)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(Path(path).read_text())
    conn.close()


def _mysql_root_pw() -> str:
    import os
    return os.environ["MYSQL_ROOT_PASSWORD"]
