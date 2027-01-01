import json
import sqlite3
import threading

SCHEMA = """
create table if not exists incidents (
  id integer primary key,
  name text not null,
  scope text not null,
  severity text not null,
  state text not null,
  attempts integer not null default 0,
  alerts text not null,
  created real not null,
  finished real,
  missing_since real,
  closed real,
  host text,
  message text,
  thread text,
  announced integer not null default 0,
  result text,
  up integer not null default 0,
  down integer not null default 0
);
create table if not exists subjects (subject text not null, incident integer not null, primary key (subject, incident));
create table if not exists posts (id text primary key, linked real not null);
create table if not exists replies (id text primary key, incident integer not null, content text, created text);
"""

ADDED = {
    "parent": "integer",
    "previous": "integer",
    "solo": "integer not null default 0",
    "fires": "integer not null default 1",
    "last_fired": "real",
    "tally": "text",
    "tally_text": "text",
}


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        present = {r["name"] for r in self.db.execute("pragma table_info(incidents)")}
        for column, kind in ADDED.items():
            if column not in present:
                self.db.execute(f"alter table incidents add column {column} {kind}")

    def rows(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def run(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).lastrowid

    def update(self, incident, **values):
        self.run(f"update incidents set {', '.join(k + ' = ?' for k in values)} where id = ?", *values.values(), incident)

    def add(self, name, scope, severity, alerts, subjects, now):
        with self.lock:
            marks = ", ".join("?" * len(subjects))
            previous = self.db.execute("select max(i.id) from subjects s join incidents i on i.id = s.incident "
                                       f"where i.state != 'skipped' and s.subject in ({marks})", subjects).fetchone()[0]
            self.db.execute("begin")
            incident = self.db.execute("insert into incidents (name, scope, severity, state, alerts, created, previous) values (?, ?, ?, 'queued', ?, ?, ?)",
                                       (name, scope, severity, json.dumps(alerts), now, previous)).lastrowid
            self.db.executemany("insert into subjects values (?, ?)", [(s, incident) for s in subjects])
            self.db.execute("commit")
            return incident

    def known(self, reopen_after):
        return {r["subject"]: r["incident"] for r in self.rows(
            "select s.subject, s.incident from subjects s join incidents i on i.id = s.incident "
            "where i.state != 'skipped' and (i.closed is null or i.closed > ?) order by i.id", reopen_after)}
