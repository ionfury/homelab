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
  message text,
  thread text,
  announced integer not null default 0,
  result text,
  up integer not null default 0,
  down integer not null default 0,
  last_reply text
);
create table if not exists subjects (subject text not null, incident integer not null, primary key (subject, incident));
create table if not exists replies (id text primary key, incident integer not null, author text, content text, created text);
"""


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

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
            self.db.execute("begin")
            incident = self.db.execute("insert into incidents (name, scope, severity, state, alerts, created) values (?, ?, ?, 'queued', ?, ?)",
                                       (name, scope, severity, json.dumps(alerts), now)).lastrowid
            self.db.executemany("insert into subjects values (?, ?)", [(s, incident) for s in subjects])
            self.db.execute("commit")
            return incident

    def known(self, reopen_after):
        return {r["subject"]: r["incident"] for r in self.rows(
            "select s.subject, s.incident from subjects s join incidents i on i.id = s.incident "
            "where i.state != 'skipped' and (i.closed is null or i.closed > ?) order by i.id", reopen_after)}
