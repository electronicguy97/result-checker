"""Rules and check history in one SQLite file. File contents are never stored."""

import json
import os
import sqlite3
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta

DEFAULT_BANNED = ['"$schema"', '"properties"', "PENDING_DELIVERY_NOTICE"]


@dataclass
class Rule:
    name: str
    folder: str
    pattern: str
    example: str = ""
    kind: str = "file"  # file | csv | excel
    opaque: bool = False  # content cannot be read (PDF, image, ...)
    sheet: str = ""  # "" means the first sheet
    days: list = field(default_factory=lambda: list(range(7)))  # Monday is 0
    time: str = "09:00"
    hours: int | None = None  # look only at the last N hours before the deadline
    check_new: bool = True
    allow_same: bool = False
    check_nonempty: bool = True
    min_rows: int | None = None
    columns: list = field(default_factory=list)
    words: list = field(default_factory=list)
    banned: list = field(default_factory=lambda: list(DEFAULT_BANNED))
    source: str = ""
    source_sheet: str = ""
    push: bool = False
    baseline_at: str = ""  # files up to this moment were there before the rule and never count as new
    skipped: str = ""  # a deadline that is not judged because its result was out before saving
    deleted_at: str = ""
    id: int | None = None
    created_at: datetime | None = None
    schedule_from: datetime | None = None  # deadlines up to here are not checked


_COLUMNS = {"id", "created_at", "schedule_from"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY, data TEXT NOT NULL, created_at TEXT NOT NULL, schedule_from TEXT NOT NULL,
  waiting TEXT NOT NULL DEFAULT '', waiting_at TEXT);
CREATE TABLE IF NOT EXISTS known (
  rule_id INTEGER NOT NULL, sha TEXT NOT NULL, name TEXT NOT NULL, accepted_at TEXT,
  PRIMARY KEY (rule_id, sha));
CREATE TABLE IF NOT EXISTS results (
  id INTEGER PRIMARY KEY, rule_id INTEGER NOT NULL, deadline TEXT NOT NULL, state TEXT NOT NULL,
  reason TEXT NOT NULL, checked TEXT NOT NULL, checked_at TEXT NOT NULL, file TEXT, row_count INTEGER,
  sha TEXT, banned_found TEXT, late INTEGER NOT NULL, late_file TEXT, false_alarm_at TEXT, UNIQUE (rule_id, deadline));
CREATE TABLE IF NOT EXISTS log (at TEXT NOT NULL, rule_id INTEGER, what TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def _dt(text):
    return datetime.fromisoformat(text) if text else None


class Store:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data_dir, "data.db"), timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)

    def close(self):
        self.db.close()

    # rules

    def rules(self):
        rules = (self._rule(r) for r in self.db.execute("SELECT * FROM rules ORDER BY id"))
        return [r for r in rules if not r.deleted_at]

    def rule(self, rule_id):
        return self._rule(self.db.execute("SELECT * FROM rules WHERE id=?", (rule_id,)).fetchone())

    @staticmethod
    def _rule(row):
        names = {f.name for f in fields(Rule)}
        data = {k: v for k, v in json.loads(row["data"]).items() if k in names}
        return Rule(**data, id=row["id"], created_at=_dt(row["created_at"]), schedule_from=_dt(row["schedule_from"]))

    def save_rule(self, rule, now, baseline):
        """Insert or update a rule. baseline is [(sha, name)] of files that already exist."""
        data = json.dumps({k: v for k, v in asdict(rule).items() if k not in _COLUMNS}, ensure_ascii=False)
        with self.db:
            if rule.id is None:
                rule.created_at = rule.schedule_from = now
                rule.id = self.db.execute(
                    "INSERT INTO rules (data, created_at, schedule_from) VALUES (?,?,?)",
                    (data, now.isoformat(), now.isoformat()),
                ).lastrowid
                self._log(now, rule.id, "규칙 만듦", data)
            else:
                self.db.execute(
                    "UPDATE rules SET data=?, schedule_from=?, waiting='' WHERE id=?",
                    (data, rule.schedule_from.isoformat(), rule.id),
                )
                self._log(now, rule.id, "규칙 수정", data)
            self.db.executemany(
                "INSERT OR IGNORE INTO known (rule_id, sha, name) VALUES (?,?,?)",
                [(rule.id, sha, name) for sha, name in baseline],
            )
        return rule.id

    def delete_rule(self, rule_id, now):
        """Stop using a rule. Its row, results and log stay for the 7-day review."""
        with self.db:
            row = self.db.execute("SELECT data FROM rules WHERE id=?", (rule_id,)).fetchone()
            data = json.dumps({**json.loads(row["data"]), "deleted_at": now.isoformat()}, ensure_ascii=False)
            self.db.execute("UPDATE rules SET data=?, waiting='' WHERE id=?", (data, rule_id))
            self._log(now, rule_id, "규칙 삭제", data)

    def set_waiting(self, rule_id, text, now):
        with self.db:
            self.db.execute("UPDATE rules SET waiting=?, waiting_at=? WHERE id=?", (text, now.isoformat(), rule_id))

    def waiting(self, rule_id):
        return self.db.execute("SELECT waiting FROM rules WHERE id=?", (rule_id,)).fetchone()[0]

    # fingerprints

    def known(self, rule_id):
        """{sha: (name, accepted_at or None)}"""
        rows = self.db.execute("SELECT * FROM known WHERE rule_id=?", (rule_id,))
        return {r["sha"]: (r["name"], _dt(r["accepted_at"])) for r in rows}

    # results

    def add_result(self, rule_id, deadline, state, verdict, now):
        """Record one deadline once. Returns False if another run already recorded it."""
        with self.db:
            added = self.db.execute(
                "INSERT OR IGNORE INTO results (rule_id, deadline, state, reason, checked, checked_at, file,"
                " row_count, sha, banned_found, late) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (rule_id, deadline.isoformat(), state, verdict.reason, ", ".join(verdict.checked), now.isoformat(),
                 verdict.file, verdict.rows, verdict.sha, ", ".join(verdict.banned_found), verdict.late),
            ).rowcount
            if added and state == "정상" and verdict.sha:
                self._accept(rule_id, verdict, now)
        return bool(added)

    def _accept(self, rule_id, verdict, now, keep_later=False):
        self.db.execute(
            "INSERT INTO known VALUES (?,?,?,?) ON CONFLICT DO UPDATE SET name=excluded.name,"
            " accepted_at=excluded.accepted_at" + " WHERE accepted_at IS NULL OR accepted_at<excluded.accepted_at" * keep_later,
            (rule_id, verdict.sha, verdict.file, now.isoformat()),
        )

    def unsaid(self, now):
        """The problems and unknown results of checks that did not get to their end, and so perhaps to their notifications:
        only the end of a check sets last_check. Not more than half an hour back from the last sign of one, for a clock that
        was wrong for a while, or checks that are always stopped, would bring back everything."""
        latest = self.db.execute(
            "SELECT max(at) FROM (SELECT waiting_at AS at FROM rules UNION ALL SELECT checked_at FROM results) WHERE at<=?",
            (now.isoformat(),)).fetchone()[0]
        return self.db.execute(
            "SELECT * FROM results WHERE checked_at>? AND checked_at BETWEEN ? AND ? AND state<>'정상'"
            " AND false_alarm_at IS NULL ORDER BY deadline, id",
            (self.get("last_check", ""), (_dt(latest) - timedelta(minutes=30)).isoformat(), latest)).fetchall() if latest else []

    def note_late(self, result_id, rule_id, reason, verdict, now):
        with self.db:
            self.db.execute("UPDATE results SET reason=?, late_file=? WHERE id=?", (reason, verdict.file, result_id))
            self._accept(rule_id, verdict, now)

    def second_look(self, last, now, state, reason, verdict=None):
        """Record what the look after the deadline found, once for each deadline and never for an earlier one than
        before. Without a verdict on a file only the reason may change. Returns False if another run already did it, or if
        the rule was deleted, perhaps while its file was read."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")  # so that nobody deletes it between this look and the writing
            if self.rule(last["rule_id"]).deleted_at or not self.db.execute(
                    "INSERT INTO settings VALUES (?,?) ON CONFLICT (key) DO UPDATE SET value=excluded.value"
                    " WHERE value<excluded.value",
                    (f"second_look_{last['rule_id']}", last["deadline"].isoformat())).rowcount:
                return False
            if verdict is None:
                self.db.execute("UPDATE results SET reason=? WHERE id=?", (reason, last["id"]))
                return True
            # A problem keeps the fingerprint that had passed: that content may still come late (engine._note_late).
            self.db.execute(
                "UPDATE results SET state=?, reason=?, checked=?, checked_at=?, file=?, row_count=?, sha=?,"
                " banned_found=? WHERE id=?",
                (state, reason, ", ".join(verdict.checked), now.isoformat(), verdict.file, verdict.rows,
                 verdict.sha if state == "정상" else last["sha"], ", ".join(verdict.banned_found), last["id"]))
            if state == "정상":
                # When the next deadline passed first, this one still comes before it.
                overtaken = self.last_result(last["rule_id"])["id"] != last["id"]
                self._accept(last["rule_id"], verdict, last["checked_at"] if overtaken else now, keep_later=overtaken)
        return True

    def second_look_at(self, rule_id):
        """The deadline whose second look is done."""
        return _dt(self.get(f"second_look_{rule_id}"))

    def last_result(self, rule_id, until=datetime.max):
        """The result of the latest deadline, or of the latest one up to a moment."""
        row = self.db.execute(
            "SELECT * FROM results WHERE rule_id=? AND deadline<=? ORDER BY deadline DESC LIMIT 1",
            (rule_id, until.isoformat())).fetchone()
        if row is None:
            return None
        return {**dict(row), "deadline": _dt(row["deadline"]), "checked_at": _dt(row["checked_at"])}

    def ever_normal(self, rule_id):
        return self.db.execute(
            "SELECT 1 FROM results WHERE rule_id=? AND state='정상' LIMIT 1", (rule_id,)).fetchone() is not None

    def toggle_false_alarm(self, result_id, now, was=None):
        """Mark a result, or take the mark back. was: whether the user saw it marked; if it is not so, nothing changes."""
        with self.db:
            row = self.db.execute("SELECT rule_id, false_alarm_at FROM results WHERE id=?", (result_id,)).fetchone()
            was = bool(row["false_alarm_at"]) if was is None else was
            changed = self.db.execute(
                "UPDATE results SET false_alarm_at=? WHERE id=? AND (false_alarm_at IS NOT NULL)=?",
                (None if was else now.isoformat(), result_id, was)).rowcount
            if changed:
                self._log(now, row["rule_id"], "잘못된 경보 표시 취소" if was else "잘못된 경보 표시", str(result_id))

    # settings and log

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def log(self, now, rule_id, what, detail):
        with self.db:
            self._log(now, rule_id, what, detail)

    def _log(self, now, rule_id, what, detail):
        self.db.execute("INSERT INTO log VALUES (?,?,?,?)", (now.isoformat(), rule_id, what, detail))
