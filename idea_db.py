# Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
# or distribute this software without written permission.

"""The saved IdeaExchange list as one SQLite file with full-text search (issue #119). Offline, standard library only.

`ideas` holds one row per idea, every value as the text the exports gave, so moving a list in or out changes nothing.
`ideas_fts` is the word index over title and text. import_ideaexchange.py decides what goes in; this file only
stores and finds."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

SUFFIX = ".db"


def _fill(conn: sqlite3.Connection, rows: list[dict], columns: list[str]) -> None:
    """Replace everything with `rows`, in their order. One transaction: a reader sees the old list or the new one.
    The tables stay, because dropping them breaks a search that is just opening the index."""
    names = ", ".join(columns)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"CREATE TABLE IF NOT EXISTS ideas (id INTEGER PRIMARY KEY, {', '.join(c + ' TEXT NOT NULL' for c in columns)})")
        # porter: "reports", "reported" and "report" are one word.
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS ideas_fts USING fts5(title, text, content='ideas', content_rowid='id', "
                     "tokenize='porter unicode61')")
        conn.execute("DELETE FROM ideas")
        conn.executemany(f"INSERT INTO ideas ({names}) VALUES ({', '.join('?' * len(columns))})",
                         ([r.get(c) or "" for c in columns] for r in rows))
        conn.execute("INSERT INTO ideas_fts (ideas_fts) VALUES ('rebuild')")


def connect(path: Path) -> sqlite3.Connection:
    """Open an existing list to read it. sqlite3.connect would quietly make an empty file for a missing one."""
    if not path.exists():
        raise FileNotFoundError(f"{path} not found")
    conn = _ready(sqlite3.connect(path, timeout=30))
    conn.execute("BEGIN")  # everything read through this connection comes from one version of the list
    return conn


def memory(rows: list[dict], columns: list[str]) -> sqlite3.Connection:
    """The same database in memory, for a list that is not in the file: the starter CSV, or new exports."""
    conn = _ready(sqlite3.connect(":memory:"))
    _fill(conn, rows, columns)
    return conn


def _ready(conn: sqlite3.Connection) -> sqlite3.Connection:
    # SQLite's own lower() knows A to Z only.
    conn.create_function("lower_all", 1, str.lower, deterministic=True)
    return conn


def write(path: Path, rows: list[dict], columns: list[str]) -> None:
    """Replace the list. A new file goes through create(), so a write that fails never leaves an empty database."""
    if not path.exists():
        create(path, rows, columns)
        return
    with closing(sqlite3.connect(path, timeout=30)) as conn:
        _fill(conn, rows, columns)


def change(path: Path, url: str, edit) -> None:
    """Replace one idea by edit(its row), in the word index too, without writing the rest of the list."""
    with closing(sqlite3.connect(path, timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        found = conn.execute("SELECT id FROM ideas WHERE url = ?", (url,)).fetchone()
        if not found:
            raise ValueError(f"{path.name} no longer holds {url}")
        old = _dicts(conn.execute("SELECT * FROM ideas WHERE id = ?", found))[0]
        edited = edit(dict(old))
        new = {c: edited.get(c) or "" for c in old}
        # The index keeps no copy of the words, so it must be told the old ones to forget them.
        conn.execute("INSERT INTO ideas_fts (ideas_fts, rowid, title, text) VALUES ('delete', ?, ?, ?)",
                     (*found, old["title"], old["text"]))
        conn.execute(f"UPDATE ideas SET {', '.join(c + ' = ?' for c in new)} WHERE id = ?", (*new.values(), *found))
        conn.execute("INSERT INTO ideas_fts (rowid, title, text) VALUES (?, ?, ?)", (*found, new["title"], new["text"]))


def create(path: Path, rows: list[dict], columns: list[str]) -> None:
    """Build a new file beside `path`, read it back, and only then give it its name. Raises ValueError when a row
    came back different, and FileExistsError when another command made `path` in the meantime: its list may already
    hold newer ideas, so it is never replaced."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with closing(sqlite3.connect(tmp)) as conn:
            _fill(conn, rows, columns)
        if read(tmp) != [{c: r.get(c) or "" for c in columns} for r in rows]:
            raise ValueError(f"{path.name}: the new database does not match the list it was made from")
        # Neither call replaces an existing file. (os.rename would, outside Windows.)
        (os.rename if os.name == "nt" else os.link)(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read(path: Path) -> list[dict]:
    """Every idea, in the order it was saved."""
    with closing(connect(path)) as conn:
        return _dicts(conn.execute("SELECT * FROM ideas ORDER BY id"))


def count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT count(*) FROM ideas").fetchone()[0]


def kinds(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """Every (category, status, substatus) in use, so a filter can say what there is to choose from."""
    return conn.execute("SELECT DISTINCT category, status, substatus FROM ideas").fetchall()


TITLE, TEXT, PART = "title", "text", "part of a title word"


def find(conn: sqlite3.Connection, words: list[str]) -> list[dict]:
    """The ideas that hold every word in the title or the text, in saved order; no words: every idea. Each row gets
    `matched_in`: TITLE when the title holds them all, TEXT when at least one is only in the text, and PART when one
    is only inside a longer word of the title ("flow" in "Workflow"), which searches have always counted."""
    if not words:
        return [{**r, "matched_in": TITLE} for r in _dicts(conn.execute("SELECT * FROM ideas ORDER BY id"))]
    # The index drops signs, so "c#" would find every lone "c". Such a word must also be there as it is typed.
    exact = [w.lower().lstrip("\"'(").rstrip("\"',.;:?!)") for w in words]
    exact = [w for w in exact if "#" in w or "+" in w or w.startswith(".")]
    quoted = ['"' + w.replace('"', '""') + '"' for w in words]
    index = "id IN (SELECT rowid FROM ideas_fts WHERE ideas_fts MATCH ?)"
    all_words = " AND ".join(quoted)
    each = " AND ".join(f"({index} OR instr(lower_all(title), ?))" for _ in words)
    typed_title = " AND instr(lower_all(title), ?)" * len(exact)
    typed = " AND instr(lower_all(title || ' ' || text), ?)" * len(exact)
    values = [f"{{title}} : ({all_words})", *exact, TITLE, all_words, TEXT, PART]
    values += [v for q, w in zip(quoted, words) for v in (q, w.lower())] + exact
    return _dicts(conn.execute(f"SELECT *, CASE WHEN {index}{typed_title} THEN ? WHEN {index} THEN ? ELSE ? END "
                               f"AS matched_in FROM ideas WHERE {each}{typed} ORDER BY id", values))


def _dicts(cursor: sqlite3.Cursor) -> list[dict]:
    names = [c[0] for c in cursor.description]
    skip = names.index("id")
    names.pop(skip)
    return [dict(zip(names, row[:skip] + row[skip + 1:])) for row in cursor]
