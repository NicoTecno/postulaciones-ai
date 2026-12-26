"""Persistencia en SQLite (un solo archivo) con búsqueda de texto completo FTS5."""
import json
import os
import sqlite3
from contextlib import contextmanager

from .domain import ENTRY_TYPES, LEVELS

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL DEFAULT 'proyecto',
  title TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  tags TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
  title, content, tags, content='entries', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
  INSERT INTO entries_fts(rowid, title, content, tags) VALUES (new.id, new.title, new.content, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, title, content, tags) VALUES ('delete', old.id, old.title, old.content, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
  INSERT INTO entries_fts(entries_fts, rowid, title, content, tags) VALUES ('delete', old.id, old.title, old.content, old.tags);
  INSERT INTO entries_fts(rowid, title, content, tags) VALUES (new.id, new.title, new.content, new.tags);
END;

CREATE TABLE IF NOT EXISTS skills(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  category TEXT NOT NULL DEFAULT '',
  level TEXT NOT NULL DEFAULT 'ninguno',
  notes TEXT NOT NULL DEFAULT '',
  aliases TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS answers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  question TEXT NOT NULL,
  qtype TEXT NOT NULL DEFAULT 'general',
  company TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT '',
  job_description TEXT NOT NULL DEFAULT '',
  language TEXT NOT NULL DEFAULT 'es',
  draft TEXT NOT NULL DEFAULT '',
  final TEXT NOT NULL DEFAULT '',
  approved INTEGER NOT NULL DEFAULT 0,
  sources TEXT NOT NULL DEFAULT '[]',
  skills TEXT NOT NULL DEFAULT '[]',
  warnings TEXT NOT NULL DEFAULT '[]',
  verifier TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS answers_fts USING fts5(
  question, final, content='answers', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS answers_ai AFTER INSERT ON answers BEGIN
  INSERT INTO answers_fts(rowid, question, final) VALUES (new.id, new.question, new.final);
END;
CREATE TRIGGER IF NOT EXISTS answers_ad AFTER DELETE ON answers BEGIN
  INSERT INTO answers_fts(answers_fts, rowid, question, final) VALUES ('delete', old.id, old.question, old.final);
END;
CREATE TRIGGER IF NOT EXISTS answers_au AFTER UPDATE ON answers BEGIN
  INSERT INTO answers_fts(answers_fts, rowid, question, final) VALUES ('delete', old.id, old.question, old.final);
  INSERT INTO answers_fts(rowid, question, final) VALUES (new.id, new.question, new.final);
END;

CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""

_JSON_COLS = {"sources": "[]", "skills": "[]", "warnings": "[]", "verifier": "{}"}


def _answer(row) -> dict:
    d = dict(row)
    for col, empty in _JSON_COLS.items():
        try:
            d[col] = json.loads(d.get(col) or empty)
        except json.JSONDecodeError:
            d[col] = json.loads(empty)
    d["approved"] = bool(d["approved"])
    return d


class Database:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def init(self) -> None:
        with self.conn() as c:
            c.executescript(SCHEMA)

    # ------------------------------------------------------------------ entries
    def create_entry(self, type: str, title: str, content: str = "", tags: str = "") -> int:
        type = type if type in ENTRY_TYPES else "otro"
        with self.conn() as c:
            cur = c.execute(
                "INSERT INTO entries(type, title, content, tags) VALUES (?,?,?,?)",
                (type, title.strip(), (content or "").strip(), (tags or "").strip()),
            )
            return cur.lastrowid

    def get_entry(self, entry_id: int):
        with self.conn() as c:
            row = c.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
        return dict(row) if row else None

    def update_entry(self, entry_id: int, type: str, title: str, content: str, tags: str) -> bool:
        type = type if type in ENTRY_TYPES else "otro"
        with self.conn() as c:
            cur = c.execute(
                "UPDATE entries SET type=?, title=?, content=?, tags=?, updated_at=datetime('now') WHERE id=?",
                (type, title.strip(), (content or "").strip(), (tags or "").strip(), entry_id),
            )
            return cur.rowcount > 0

    def delete_entry(self, entry_id: int) -> bool:
        with self.conn() as c:
            return c.execute("DELETE FROM entries WHERE id=?", (entry_id,)).rowcount > 0

    def list_entries(self, q: str = "", type: str = "") -> list:
        sql, params = "SELECT * FROM entries WHERE 1=1", []
        if q:
            like = f"%{q}%"
            sql += " AND (title LIKE ? OR content LIKE ? OR tags LIKE ?)"
            params += [like, like, like]
        if type:
            sql += " AND type=?"
            params.append(type)
        sql += " ORDER BY updated_at DESC, id DESC"
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, params)]

    def entries_by_types(self, types, limit: int = 10) -> list:
        types = list(types)
        if not types:
            return []
        marks = ",".join("?" * len(types))
        with self.conn() as c:
            rows = c.execute(
                f"SELECT * FROM entries WHERE type IN ({marks}) ORDER BY updated_at DESC, id DESC LIMIT ?",
                (*types, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def search_entries(self, fts_query: str, limit: int = 5, exclude_types=()) -> list:
        if not fts_query:
            return []
        sql = (
            "SELECT e.*, bm25(entries_fts, 3.0, 1.0, 2.0) AS score FROM entries_fts "
            "JOIN entries e ON e.id = entries_fts.rowid WHERE entries_fts MATCH ?"
        )
        params = [fts_query]
        exclude_types = list(exclude_types)
        if exclude_types:
            sql += " AND e.type NOT IN (%s)" % ",".join("?" * len(exclude_types))
            params += exclude_types
        sql += " ORDER BY score LIMIT ?"
        params.append(limit)
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, params)]

    # ------------------------------------------------------------------- skills
    def upsert_skill(self, name: str, level: str = "ninguno", category: str = "",
                     aliases: str = "", notes: str = "") -> int:
        level = level if level in LEVELS else "ninguno"
        with self.conn() as c:
            c.execute(
                "INSERT INTO skills(name, category, level, notes, aliases) VALUES (?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET category=excluded.category, level=excluded.level, "
                "notes=excluded.notes, aliases=excluded.aliases",
                (name.strip(), (category or "").strip(), level, (notes or "").strip(), (aliases or "").strip()),
            )
            return c.execute("SELECT id FROM skills WHERE name=?", (name.strip(),)).fetchone()["id"]

    def list_skills(self) -> list:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM skills ORDER BY name COLLATE NOCASE")]

    def delete_skill(self, skill_id: int) -> bool:
        with self.conn() as c:
            return c.execute("DELETE FROM skills WHERE id=?", (skill_id,)).rowcount > 0

    # ------------------------------------------------------------------ answers
    def create_answer(self, *, question: str, qtype: str, company: str, role: str,
                      job_description: str, language: str, draft: str,
                      sources, skills, warnings, verifier) -> int:
        with self.conn() as c:
            cur = c.execute(
                "INSERT INTO answers(question, qtype, company, role, job_description, language, draft, final, "
                "sources, skills, warnings, verifier) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (question, qtype, company, role, job_description, language, draft, draft,
                 json.dumps(sources, ensure_ascii=False), json.dumps(skills, ensure_ascii=False),
                 json.dumps(warnings, ensure_ascii=False), json.dumps(verifier, ensure_ascii=False)),
            )
            return cur.lastrowid

    def get_answer(self, answer_id: int):
        with self.conn() as c:
            row = c.execute("SELECT * FROM answers WHERE id=?", (answer_id,)).fetchone()
        return _answer(row) if row else None

    def list_answers(self, approved_only: bool = False, limit: int = 200) -> list:
        sql = "SELECT * FROM answers"
        if approved_only:
            sql += " WHERE approved=1"
        sql += " ORDER BY id DESC LIMIT ?"
        with self.conn() as c:
            return [_answer(r) for r in c.execute(sql, (limit,))]

    def update_answer(self, answer_id: int, final=None, approved=None) -> bool:
        sets, params = [], []
        if final is not None:
            sets.append("final=?")
            params.append(final.strip())
        if approved is not None:
            sets.append("approved=?")
            params.append(1 if approved else 0)
        if not sets:
            return self.get_answer(answer_id) is not None
        sets.append("updated_at=datetime('now')")
        params.append(answer_id)
        with self.conn() as c:
            return c.execute(f"UPDATE answers SET {', '.join(sets)} WHERE id=?", params).rowcount > 0

    def delete_answer(self, answer_id: int) -> bool:
        with self.conn() as c:
            return c.execute("DELETE FROM answers WHERE id=?", (answer_id,)).rowcount > 0

    def search_approved(self, fts_query: str, limit: int = 2) -> list:
        """Respuestas ya aprobadas parecidas a la pregunta: sirven de ejemplo de tu voz."""
        if not fts_query:
            return []
        sql = (
            "SELECT a.*, bm25(answers_fts, 2.0, 1.0) AS score FROM answers_fts "
            "JOIN answers a ON a.id = answers_fts.rowid "
            "WHERE answers_fts MATCH ? AND a.approved=1 AND a.final != '' ORDER BY score LIMIT ?"
        )
        with self.conn() as c:
            return [_answer(r) for r in c.execute(sql, (fts_query, limit))]

    # ----------------------------------------------------------------- settings
    def get_settings(self) -> dict:
        with self.conn() as c:
            return {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM settings")}

    def set_settings(self, updates: dict) -> None:
        """Un valor None o vacío borra la clave (vuelve al valor por defecto del entorno)."""
        with self.conn() as c:
            for key, value in updates.items():
                if value is None or str(value) == "":
                    c.execute("DELETE FROM settings WHERE key=?", (key,))
                else:
                    c.execute(
                        "INSERT INTO settings(key, value) VALUES (?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, str(value)),
                    )

    # ------------------------------------------------------- export / import
    def export_all(self) -> dict:
        return {
            "version": 1,
            "entries": [
                {k: e[k] for k in ("type", "title", "content", "tags")} for e in self.list_entries()
            ],
            "skills": [
                {k: s[k] for k in ("name", "level", "category", "aliases", "notes")}
                for s in self.list_skills()
            ],
            "answers": [
                {"question": a["question"], "final": a["final"], "qtype": a["qtype"],
                 "language": a["language"], "company": a["company"], "role": a["role"]}
                for a in self.list_answers(approved_only=True, limit=10000)
            ],
        }

    def import_all(self, data: dict) -> dict:
        added = {"entries": 0, "skills": 0, "answers": 0}
        existing = {(e["type"], e["title"].lower()) for e in self.list_entries()}
        for e in data.get("entries", []) or []:
            title = (e.get("title") or "").strip()
            if not title:
                continue
            etype = e.get("type") if e.get("type") in ENTRY_TYPES else "otro"
            if (etype, title.lower()) in existing:
                continue
            self.create_entry(etype, title, e.get("content", ""), e.get("tags", ""))
            existing.add((etype, title.lower()))
            added["entries"] += 1
        for s in data.get("skills", []) or []:
            if (s.get("name") or "").strip():
                self.upsert_skill(s["name"], s.get("level", "ninguno"), s.get("category", ""),
                                  s.get("aliases", ""), s.get("notes", ""))
                added["skills"] += 1
        known = {a["question"].strip().lower() for a in self.list_answers(approved_only=True, limit=10000)}
        for a in data.get("answers", []) or []:
            q, final = (a.get("question") or "").strip(), (a.get("final") or "").strip()
            if not q or not final or q.lower() in known:
                continue
            aid = self.create_answer(
                question=q, qtype=a.get("qtype", "general"), company=a.get("company", ""),
                role=a.get("role", ""), job_description="", language=a.get("language", "es"),
                draft=final, sources=[], skills=[], warnings=[], verifier={},
            )
            self.update_answer(aid, final=final, approved=True)
            known.add(q.lower())
            added["answers"] += 1
        return added
