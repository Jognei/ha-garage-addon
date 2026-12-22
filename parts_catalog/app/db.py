"""SQLite storage: data/garage.db, with uploaded files in data/documents/."""
import json
import os
import sqlite3
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("PARTS_CATALOG_DATA") or os.path.join(ROOT, "data")
DB_PATH = os.path.join(DATA_DIR, "garage.db")
DOC_DIR = os.path.join(DATA_DIR, "documents")

STATUSES = ["Needed", "Check", "Ordered", "On hand", "Installed"]
KINDS = ["Car", "Truck", "Motorcycle", "Other"]
DOC_KINDS = ["Manual", "Receipt", "Part photo", "Photo", "Other"]  # "Photo" = what a vehicle's own picture is saved as
UPLOAD_DOC_KINDS = [k for k in DOC_KINDS if k not in ("Photo", "Part photo")]  # part photos live on the part
PROJECT_STATUSES = ["Planned", "In progress", "Done"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS cars (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT DEFAULT 'Car',
  year INTEGER, make TEXT, model TEXT, engine TEXT, transmission TEXT,
  vin TEXT, plate TEXT,
  mileage INTEGER, mileage_date TEXT,
  sort_order INTEGER, archived INTEGER DEFAULT 0, photo_id INTEGER,
  notes TEXT DEFAULT '',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS mileage_log (
  id INTEGER PRIMARY KEY,
  car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,
  date TEXT NOT NULL,
  mileage INTEGER NOT NULL,
  source TEXT DEFAULT 'manual'
);
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  car_id INTEGER REFERENCES cars(id) ON DELETE SET NULL,
  kind TEXT DEFAULT 'Other',
  title TEXT NOT NULL,
  filename TEXT NOT NULL,
  original_name TEXT,
  size INTEGER,
  notes TEXT DEFAULT '',
  uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS schedules (
  id INTEGER PRIMARY KEY,
  car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  interval_miles INTEGER,
  interval_months INTEGER,
  last_date TEXT,
  last_mileage INTEGER,
  base_date TEXT,      -- "last done" entered by hand; logged services override it
  base_mileage INTEGER,
  doc_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
  doc_page INTEGER,
  notes TEXT DEFAULT '',
  active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS services (
  id INTEGER PRIMARY KEY,
  car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,
  date TEXT NOT NULL,
  mileage INTEGER,
  title TEXT NOT NULL,
  notes TEXT DEFAULT '',
  cost REAL,
  done_by TEXT DEFAULT 'DIY',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS service_schedules (
  service_id INTEGER NOT NULL REFERENCES services(id) ON DELETE CASCADE,
  schedule_id INTEGER NOT NULL REFERENCES schedules(id) ON DELETE CASCADE,
  PRIMARY KEY (service_id, schedule_id)
);
CREATE TABLE IF NOT EXISTS parts (
  id INTEGER PRIMARY KEY,
  car_id INTEGER REFERENCES cars(id) ON DELETE SET NULL,
  name TEXT NOT NULL,
  category TEXT DEFAULT '',
  part_number TEXT DEFAULT '',
  brand TEXT DEFAULT '',
  qty INTEGER DEFAULT 1,
  status TEXT DEFAULT 'Needed',
  supplier TEXT DEFAULT '',
  price REAL,
  url TEXT DEFAULT '',
  order_ref TEXT DEFAULT '',
  purchased_date TEXT,
  location TEXT DEFAULT '',
  installed_mileage INTEGER,
  installed_date TEXT,
  service_id INTEGER REFERENCES services(id) ON DELETE SET NULL,
  document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
  notes TEXT DEFAULT '',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS tags (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS part_tags (
  part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  PRIMARY KEY (part_id, tag_id)
);
CREATE INDEX IF NOT EXISTS ix_part_tags_tag ON part_tags(tag_id);
CREATE TABLE IF NOT EXISTS part_photos (
  id INTEGER PRIMARY KEY,
  part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,          -- in documents/parts/
  source TEXT DEFAULT 'own',       -- own (taken or uploaded by hand) / web (this part, found online) / similar (same kind of part)
  source_url TEXT DEFAULT '',      -- where a web picture was downloaded from
  page_url TEXT DEFAULT '',        -- the page it was found on
  sort INTEGER DEFAULT 0,          -- lowest first = the part's main photo
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_part_photos_part ON part_photos(part_id);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY,
  car_id INTEGER NOT NULL REFERENCES cars(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  notes TEXT DEFAULT '',
  status TEXT DEFAULT 'Planned',
  target_date TEXT,
  done_date TEXT,
  sort_order INTEGER,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS project_tasks (
  id INTEGER PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  done INTEGER DEFAULT 0,
  sort_order INTEGER,
  notes TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_parts_car ON parts(car_id);
CREATE INDEX IF NOT EXISTS ix_services_car ON services(car_id);
"""

_local = threading.local()


def connect():
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        _local.conn = conn
    return conn


def apply_pending_restore():
    """Swap in data/restore-pending/ (written by /api/restore) before any database is opened."""
    import shutil
    shutil.rmtree(os.path.join(DATA_DIR, "restore-staging"), ignore_errors=True)  # a restore upload cut short
    pending = os.path.join(DATA_DIR, "restore-pending")
    if not os.path.exists(os.path.join(pending, "garage.db")):
        return False
    theirs = os.path.join(pending, "settings.json")
    if os.path.exists(theirs):  # the backup's card layout, quick services and catalog switch, over this install's settings
        ours = os.path.join(DATA_DIR, "settings.json")
        try:
            with open(ours, encoding="utf-8") as f:
                s = json.load(f)
        except (OSError, ValueError):
            s = {}
        with open(theirs, encoding="utf-8") as f:
            s.update(json.load(f))
        with open(ours + ".part", "w", encoding="utf-8") as f:  # replaced whole, so a start cut short never leaves half
            json.dump(s, f, indent=2)
        os.replace(ours + ".part", ours)
    # garage.db goes last: while it is still pending, the next start finishes a swap that was cut short
    for name, live in (("documents", [DOC_DIR]), ("epc", [os.path.join(DATA_DIR, "epc")]),
                       ("garage.db", [DB_PATH, DB_PATH + "-wal", DB_PATH + "-shm"])):
        src = os.path.join(pending, name)
        if not os.path.exists(src):
            continue  # moved in by the start that was cut short
        for p in live:
            if os.path.isdir(p):
                shutil.rmtree(p)
            elif os.path.exists(p):
                os.remove(p)
        shutil.move(src, os.path.join(DATA_DIR, name))
    shutil.rmtree(pending, ignore_errors=True)
    return True


def init():
    os.makedirs(DOC_DIR, exist_ok=True)
    conn = connect()
    had_tags = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tags'").fetchone()
    conn.executescript(SCHEMA)
    add_missing_columns(conn)
    if not had_tags:  # first start with tags: turn the parts' categories into tags, once
        from .part_media import seed_tags
        seed_tags(conn)
    conn.commit()


def add_missing_columns(conn):
    """Columns added after a database was created (CREATE TABLE IF NOT EXISTS won't add them)."""
    have = {r[1] for r in conn.execute("PRAGMA table_info(parts)")}
    if "category" not in have:
        conn.execute("ALTER TABLE parts ADD COLUMN category TEXT DEFAULT ''")
    if "project_id" not in have:
        conn.execute("ALTER TABLE parts ADD COLUMN project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL")
    if "split_from" not in have:  # the row a partly used part was taken from
        conn.execute("ALTER TABLE parts ADD COLUMN split_from INTEGER REFERENCES parts(id) ON DELETE SET NULL")
    have = {r[1] for r in conn.execute("PRAGMA table_info(schedules)")}
    # manual order; "dismissed until" date; the day it was marked "needed now"
    for col, ddl in (("sort_order", "INTEGER"), ("snoozed_until", "TEXT"), ("needed_since", "TEXT")):
        if col not in have:
            conn.execute(f"ALTER TABLE schedules ADD COLUMN {col} {ddl}")
    have = {r[1] for r in conn.execute("PRAGMA table_info(cars)")}
    for col, ddl in (("sort_order", "INTEGER"), ("archived", "INTEGER DEFAULT 0"),
                     ("photo_id", "INTEGER REFERENCES documents(id) ON DELETE SET NULL"), ("ha_slug", "TEXT"),
                     ("purchased_date", "TEXT"), ("purchased_mileage", "INTEGER"), ("purchase_price", "REAL"),
                     ("purchased_from", "TEXT DEFAULT ''"), ("own_miles", "INTEGER DEFAULT 0")):  # own_miles: count from the purchase
        if col not in have:
            conn.execute(f"ALTER TABLE cars ADD COLUMN {col} {ddl}")
    if "notes" not in {r[1] for r in conn.execute("PRAGMA table_info(project_tasks)")}:  # each step's own notes
        conn.execute("ALTER TABLE project_tasks ADD COLUMN notes TEXT DEFAULT ''")


def insert(conn, table, values):
    cols = ",".join(values)
    return conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({','.join('?' * len(values))})",
                        list(values.values())).lastrowid


def rows(sql, args=()):
    return [dict(r) for r in connect().execute(sql, args).fetchall()]


def row(sql, args=()):
    r = connect().execute(sql, args).fetchone()
    return dict(r) if r else None


def execute(sql, args=()):
    conn = connect()
    cur = conn.execute(sql, args)
    conn.commit()
    return cur
