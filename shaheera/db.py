import sqlite3
from contextlib import contextmanager
from pathlib import Path

from flask import current_app, g

import sample_data


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], isolation_level=None, timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


def close_db(_=None):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def query(sql, *args):
    return get_db().execute(sql, args).fetchall()


def one(sql, *args):
    return get_db().execute(sql, args).fetchone()


def run(sql, *args):
    return get_db().execute(sql, args)


@contextmanager
def transaction():
    """كل العمليات داخلها تنجح معاً أو تُلغى معاً."""
    conn = get_db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def init_db():
    get_db().executescript(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
    columns = {row["name"] for row in query("PRAGMA table_info(product_media)")}
    if "storage_id" not in columns:
        run("ALTER TABLE product_media ADD COLUMN storage_id TEXT")
    for c in sample_data.CATEGORIES:
        run("INSERT OR IGNORE INTO categories(slug,name) VALUES(?,?)", c["slug"], c["name"])


def notify(user_id, message, link):
    run("INSERT INTO notifications(user_id,message,link) VALUES(?,?,?)", user_id, message, link)
