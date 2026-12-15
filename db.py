"""Persistenzschicht.
Lokal: SQLite (data/capa.db). Cloud: Postgres (z. B. Supabase), aktiviert über die
Umgebungsvariable bzw. das Root-Secret DATABASE_URL. Die übrige App merkt keinen Unterschied."""
from __future__ import annotations

DB_STAND = "v104"  # app.py lädt das Modul neu, wenn ein älterer Stand im Speicher liegt

import base64
import datetime as dt
import difflib
import os
import random
import re
import sqlite3
import threading
from contextlib import contextmanager

import pandas as pd

import logic

DB_PATH = os.environ.get(
    "CAPA_DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "capa.db")
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS consultants(
  id {PK},
  name TEXT NOT NULL UNIQUE,
  kuerzel TEXT,
  vollname TEXT,
  rolle TEXT,
  sort INTEGER DEFAULT 0,
  aktiv INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS clients(
  id {PK},
  name TEXT NOT NULL UNIQUE,
  domain TEXT,
  aliases TEXT DEFAULT '',
  logo TEXT,
  aktiv INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS projects(
  id {PK},
  client_id INTEGER NOT NULL REFERENCES clients(id),
  name TEXT NOT NULL,
  budget_tage REAL DEFAULT 0,
  start TEXT,
  ende TEXT,
  aktiv INTEGER DEFAULT 1,
  UNIQUE(client_id, name));
CREATE TABLE IF NOT EXISTS bookings(
  consultant_id INTEGER NOT NULL REFERENCES consultants(id),
  tag TEXT NOT NULL,
  art TEXT NOT NULL,
  project_id INTEGER REFERENCES projects(id),
  notiz TEXT,
  updated_by TEXT,
  updated_at TEXT,
  PRIMARY KEY(consultant_id, tag));
CREATE INDEX IF NOT EXISTS ix_bookings_tag ON bookings(tag);
CREATE INDEX IF NOT EXISTS ix_bookings_project ON bookings(project_id);
CREATE TABLE IF NOT EXISTS entries(
  id {PK},
  consultant_id INTEGER NOT NULL REFERENCES consultants(id),
  tag TEXT NOT NULL,
  slot TEXT NOT NULL,
  art TEXT NOT NULL,
  project_id INTEGER REFERENCES projects(id),
  stunden REAL NOT NULL DEFAULT 8,
  notiz TEXT,
  updated_by TEXT,
  updated_at TEXT,
  UNIQUE(consultant_id, tag, slot));
CREATE INDEX IF NOT EXISTS ix_entries_tag ON entries(tag);
CREATE INDEX IF NOT EXISTS ix_entries_project ON entries(project_id);
CREATE TABLE IF NOT EXISTS project_members(
  project_id INTEGER NOT NULL REFERENCES projects(id),
  consultant_id INTEGER NOT NULL REFERENCES consultants(id),
  budget_tage REAL DEFAULT 0,
  PRIMARY KEY(project_id, consultant_id));
CREATE TABLE IF NOT EXISTS val(
  id {PK},
  consultant_id INTEGER NOT NULL REFERENCES consultants(id),
  monat TEXT NOT NULL,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  tage REAL NOT NULL DEFAULT 0,
  updated_by TEXT,
  updated_at TEXT,
  UNIQUE(consultant_id, monat, project_id));
CREATE INDEX IF NOT EXISTS ix_val_monat ON val(monat);
CREATE TABLE IF NOT EXISTS val_sonst(
  id {PK},
  consultant_id INTEGER NOT NULL REFERENCES consultants(id),
  monat TEXT NOT NULL,
  art TEXT NOT NULL,
  tage REAL NOT NULL DEFAULT 0,
  updated_by TEXT,
  updated_at TEXT,
  UNIQUE(consultant_id, monat, art));
CREATE TABLE IF NOT EXISTS akquise(
  id {PK},
  kunde TEXT NOT NULL,
  thema TEXT,
  stufe TEXT,
  val_tage REAL,
  mt_tage REAL,
  wahrscheinlichkeit REAL,
  von TEXT,
  bis TEXT,
  team TEXT,
  aktiv INTEGER DEFAULT 1,
  updated_by TEXT,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS spielregeln(
  id {PK},
  text TEXT NOT NULL,
  sort INTEGER DEFAULT 0,
  updated_by TEXT,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS montagsthemen(
  id {PK},
  text TEXT NOT NULL,
  von TEXT,
  erstellt TEXT,
  erledigt INTEGER DEFAULT 0,
  erledigt_am TEXT);
CREATE TABLE IF NOT EXISTS firmenfeiertage(
  tag TEXT PRIMARY KEY,
  name TEXT,
  updated_by TEXT);
CREATE TABLE IF NOT EXISTS pp_phasen(
  id {PK},
  project_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  von TEXT,
  bis TEXT,
  sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS pp_meilensteine(
  id {PK},
  project_id INTEGER NOT NULL,
  typ TEXT NOT NULL,
  datum TEXT NOT NULL,
  titel TEXT);
CREATE TABLE IF NOT EXISTS pp_themen(
  id {PK},
  project_id INTEGER NOT NULL,
  woche TEXT NOT NULL,
  thema TEXT NOT NULL,
  typ TEXT,
  verantwortlich_id INTEGER,
  teilnehmer TEXT,
  sort INTEGER DEFAULT 0,
  updated_by TEXT,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS pp_vorort(
  project_id INTEGER NOT NULL,
  consultant_id INTEGER NOT NULL,
  woche TEXT NOT NULL,
  tage REAL DEFAULT 0,
  updated_by TEXT,
  PRIMARY KEY(project_id, consultant_id, woche));
CREATE TABLE IF NOT EXISTS pp_todos(
  id {PK},
  project_id INTEGER NOT NULL,
  aufgabe TEXT NOT NULL,
  berater TEXT,
  faellig TEXT,
  erledigt INTEGER DEFAULT 0,
  sort INTEGER DEFAULT 0,
  updated_by TEXT,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS pp_kunden_team(
  id {PK},
  project_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  funktion TEXT,
  email TEXT,
  sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS pp_bloecke(
  id {PK},
  project_id INTEGER NOT NULL,
  woche TEXT NOT NULL,
  tag INTEGER,
  zeit TEXT,
  thema TEXT NOT NULL,
  format TEXT,
  consultant_id INTEGER,
  teilnehmer TEXT,
  ort TEXT,
  status TEXT DEFAULT 'offen',
  herkunft_id INTEGER,
  sort INTEGER DEFAULT 0,
  updated_by TEXT,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS einstellungen(
  schluessel TEXT PRIMARY KEY,
  wert TEXT);
CREATE TABLE IF NOT EXISTS positionswechsel(
  id {PK},
  consultant_id INTEGER NOT NULL,
  ab TEXT NOT NULL,
  rolle TEXT NOT NULL,
  rolle_alt TEXT,
  angewendet INTEGER DEFAULT 0,
  updated_by TEXT);
CREATE TABLE IF NOT EXISTS reisezeiten(
  consultant_id INTEGER NOT NULL,
  project_id INTEGER NOT NULL,
  stunden REAL NOT NULL,
  PRIMARY KEY(consultant_id, project_id));
CREATE TABLE IF NOT EXISTS positionen(
  name TEXT PRIMARY KEY,
  tagessatz REAL,
  sort INTEGER DEFAULT 0)
"""
# Hierarchie von oben nach unten; bestimmt jede Sortierung von Personen in der App
POSITIONEN = ["Managing Partner", "Partner", "Mitglied der Geschäftsleitung", "Senior Manager", "Manager",
              "Senior Consultant", "Consultant", "Werkstudent/in", "Praktikant/in"]
# Support-Rollen: planen keine Tage, zählen nicht in Auslastung; in der Gesamtübersicht nur mit Zeitraum
SUPPORT_ROLLEN = ("Werkstudent/in", "Praktikant/in")
# Bereiche: der erste ist der Standard und steht in allen Auswertungen vorne
BEREICHE = ["Operational Excellence", "Service Excellence"]
PK ={"sqlite": "INTEGER PRIMARY KEY AUTOINCREMENT",
      "pg": "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"}


def _secret_url() -> str:
    """DATABASE_URL aus den Streamlit-Secrets, egal ob ganz oben oder versehentlich unter einem [Abschnitt]."""
    try:
        import streamlit as st
        sec = st.secrets
        for k in ("DATABASE_URL", "database_url"):
            if k in sec and isinstance(sec[k], str):
                return sec[k]
        for name in list(sec.keys()):
            sub = sec[name]
            if hasattr(sub, "keys"):
                for k in ("DATABASE_URL", "database_url", "url"):
                    if k in sub and isinstance(sub[k], str) and sub[k].startswith(("postgres://", "postgresql://")):
                        return sub[k]
    except Exception:
        pass
    return ""


def db_url() -> str:
    return (os.environ.get("DATABASE_URL", "").strip() or _secret_url()).strip()


def is_pg() -> bool:
    return db_url().startswith(("postgres://", "postgresql://"))


def backend() -> str:
    return "Postgres" if is_pg() else "SQLite (lokal)"


class _Conn:
    """Dünner Adapter: einheitliche ?-Platzhalter und Dict-Zeilen für beide Backends."""

    def __init__(self, raw, pg: bool):
        self.raw, self.pg = raw, pg
        self.wrote = False

    def _q(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.pg else sql

    def _mark(self, sql: str) -> None:
        if not sql.lstrip().upper().startswith(("SELECT", "PRAGMA")):
            self.wrote = True
            _bump()

    def execute(self, sql: str, params=()):
        self._mark(sql)
        if self.pg:
            cur = self.raw.cursor()
            cur.execute(self._q(sql), params)
            return cur
        return self.raw.execute(sql, params)

    def executemany(self, sql: str, seq):
        self._mark(sql)
        seq = list(seq)
        if not seq:
            return None
        if self.pg:
            cur = self.raw.cursor()
            cur.executemany(self._q(sql), seq)
            return cur
        return self.raw.executemany(sql, seq)

    def insert_id(self, sql: str, params=()) -> int:
        return self.execute(sql + " RETURNING id", params).fetchone()["id"]

    def script(self, sql: str) -> None:
        for stmt in (x.strip() for x in sql.split(";")):
            if stmt:
                self.execute(stmt)


_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
            # prepare_threshold=None: kompatibel mit Supabase Pooler
            _pool = ConnectionPool(db_url(), min_size=1, max_size=5, open=True, timeout=20,
                                   kwargs={"row_factory": dict_row, "prepare_threshold": None,
                                           "connect_timeout": 10})
        return _pool


@contextmanager
def connect():
    if is_pg():
        with _get_pool().connection() as raw:  # Commit bei Erfolg, Rollback bei Fehler
            c = _Conn(raw, True)
            yield c
        if c.wrote:
            _bump()  # nach dem Commit nochmals invalidieren
        return
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    c = _Conn(con, False)
    try:
        yield c
        con.commit()
    finally:
        con.close()
        if c.wrote:
            _bump()


# ---------------------------------------------------------------- Lese-Cache
# Jede Seite liest dieselben Tabellen mehrfach; jede Abfrage nach Supabase kostet ~100 ms.
# Lesezugriffe werden deshalb im Serverprozess zwischengespeichert. Jede Schreiboperation (egal von wem)
# erhöht die Version und macht den Cache sofort ungültig. Alle Nutzer teilen sich denselben Prozess.
_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()
_VERSION = [0]
CACHE_TTL = float(os.environ.get("CACHE_TTL", "300"))  # Sicherheitsnetz für Änderungen außerhalb der App
_STATS = {"hit": 0, "miss": 0}


def _bump() -> None:
    with _CACHE_LOCK:
        _VERSION[0] += 1
        _CACHE.clear()


def _df(sql: str, params=()) -> pd.DataFrame:
    key = (sql, tuple(params))
    now = __import__("time").monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        ver = _VERSION[0]
    if hit is not None and hit[0] == ver and now - hit[1] < CACHE_TTL:
        _STATS["hit"] += 1
        return hit[2].copy()
    _STATS["miss"] += 1
    with connect() as con:
        cur = con.execute(sql, params)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
    df = pd.DataFrame([tuple(r.values()) if isinstance(r, dict) else tuple(r) for r in rows], columns=cols)
    with _CACHE_LOCK:
        if _VERSION[0] == ver:  # nur cachen, wenn zwischendurch niemand geschrieben hat
            if len(_CACHE) > 400:
                _CACHE.clear()
            _CACHE[key] = (ver, now, df)
    return df.copy()


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def demo_enabled() -> bool:
    return os.environ.get("DEMO_DATEN", "true").strip().lower() in ("1", "true", "ja", "yes")


def _add_col(con, table: str, col: str, typ: str) -> None:
    if con.pg:
        con.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {typ}")
    else:
        cols = [r["name"] for r in con.execute(f"PRAGMA table_info({table})").fetchall()]
        if col not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")


def _migrate(con) -> None:
    """Nachträgliche Spalten und Übernahme der alten Tagesbuchungen (8 h je Tag)."""
    _add_col(con, "consultants", "vollname", "TEXT")
    _add_col(con, "consultants", "tagessatz", "REAL")
    _add_col(con, "consultants", "bereich", "TEXT")
    _add_col(con, "consultants", "austritt", "TEXT")
    _add_col(con, "consultants", "eintritt", "TEXT")
    _add_col(con, "akquise", "bereich", "TEXT")
    # Ort umbenannt: Vor Ort heißt On-Site, Remote heißt Off-Site
    for alt, neu in ART_ALT.items():
        con.execute("UPDATE entries SET art=? WHERE art=?", (neu, alt))
        con.execute("UPDATE bookings SET art=? WHERE art=?", (neu, alt))
    # Bereich umbenannt: Sales Excellence heißt Service Excellence
    for t in ("consultants", "akquise"):
        con.execute(f"UPDATE {t} SET bereich=? WHERE bereich=?", ("Service Excellence", "Sales Excellence"))
    _add_col(con, "positionen", "zielauslastung", "REAL")
    _add_col(con, "projects", "leiter_id", "INTEGER")
    _add_col(con, "pp_bloecke", "berater", "TEXT")
    _add_col(con, "pp_bloecke", "uhrzeit", "TEXT")  # echte Uhrzeit eines Termins, z. B. 09:00–12:00 (für Outlook)
    _add_col(con, "projects", "budget_teur", "REAL")  # Honorarbudget des Projekts in TEUR  # mehrere Verantwortliche je Thema: "3,7"
    n_new = con.execute("SELECT COUNT(*) AS n FROM entries").fetchone()["n"]
    n_old = con.execute("SELECT COUNT(*) AS n FROM bookings").fetchone()["n"]
    if n_new or not n_old:
        return
    con.execute("""INSERT INTO entries(consultant_id, tag, slot, art, project_id, stunden, updated_by, updated_at)
                   SELECT consultant_id, tag,
                          CASE WHEN project_id IS NULL THEN art ELSE 'p' || project_id END,
                          art, project_id, 8, updated_by, updated_at
                   FROM bookings""")
    # Budget je Berater: Projektbudget anteilig nach bisher gebuchten Tagen verteilen
    pairs = con.execute("""SELECT b.project_id AS pid, b.consultant_id AS cid, COUNT(*) AS n,
                                  COALESCE(p.budget_tage, 0) AS budget
                           FROM bookings b JOIN projects p ON p.id = b.project_id
                           WHERE b.project_id IS NOT NULL
                           GROUP BY b.project_id, b.consultant_id, p.budget_tage""").fetchall()
    total = {}
    for r in pairs:
        total[r["pid"]] = total.get(r["pid"], 0) + r["n"]
    for r in pairs:
        b = r["budget"] * r["n"] / total[r["pid"]] if r["budget"] else r["n"]
        con.execute("INSERT INTO project_members(project_id, consultant_id, budget_tage) VALUES(?,?,?) "
                    "ON CONFLICT(project_id, consultant_id) DO NOTHING", (r["pid"], r["cid"], round(b * 2) / 2))


def init_db(seed: bool | None = None, team: list[str] | None = None) -> None:
    """team: Kürzel des echten Teams; werden beim allerersten Start angelegt."""
    seed = demo_enabled() if seed is None else seed
    with connect() as con:
        con.script(SCHEMA.replace("{PK}", PK["pg" if con.pg else "sqlite"]))
        _migrate(con)
        # alte Bezeichnungen vereinheitlichen
        con.execute("UPDATE consultants SET rolle='Mitglied der Geschäftsleitung' WHERE rolle='Geschäftsleitung'")
        for i, n in enumerate(POSITIONEN):
            con.execute("INSERT INTO positionen(name, sort) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET sort=excluded.sort",
                        (n, i))
        if con.execute("SELECT COUNT(*) AS n FROM spielregeln").fetchone()["n"] == 0:
            for i, t in enumerate([
                    "Planungsziel: 4 Tage beim Kunden vor Ort, 1 Tag remote bzw. im Büro.",
                    "Wir planen in Blockwochen: 9 bis 12 Uhr und 13 bis 17 Uhr beim Kunden, in dieser Zeit nicht "
                    "für andere Themen verfügbar."]):
                con.execute("INSERT INTO spielregeln(text, sort, updated_by, updated_at) VALUES(?,?,?,?)",
                            (t, i, "system", _now()))
        # nicht mehr verwendete Standardpositionen ohne Personen entfernen
        for alt in ("Projektleiter/in", "Geschäftsleitung"):
            if con.execute("SELECT COUNT(*) AS n FROM consultants WHERE rolle=?", (alt,)).fetchone()["n"] == 0:
                con.execute("DELETE FROM positionen WHERE name=?", (alt,))
        empty = con.execute("SELECT COUNT(*) AS n FROM consultants").fetchone()["n"] == 0
    if not empty:
        return
    if seed:
        seed_demo(team)
    elif team:
        for k in team:
            create_consultant(k)


# ---------------------------------------------------------------- Lesen
def consultants(active_only: bool = True, support: bool = False) -> pd.DataFrame:
    """Mitarbeiter inkl. wirksamem Tagessatz: individueller Satz, sonst Satz der Position.
    active_only: aktive Mitarbeiter; Gekündigte bleiben bis zum Ende ihres Austrittsjahres sichtbar
    (Spalte austritt), danach erscheinen sie nur noch unter Ehemalige."""
    where = "WHERE c.aktiv=1" if active_only else ""
    df = _df(f"""SELECT c.*, p.tagessatz AS satz_position, p.zielauslastung AS ziel_position FROM consultants c
                 LEFT JOIN positionen p ON p.name = c.rolle {where}
                 ORDER BY CASE WHEN COALESCE(c.bereich, '') IN ('', ?) THEN 0 ELSE 1 END,
                          COALESCE(p.sort, 999), COALESCE(c.vollname, c.name)""", (BEREICHE[0],))
    df["bereich"] = df["bereich"].fillna("").replace("", BEREICHE[0]) if "bereich" in df else BEREICHE[0]
    ind = pd.to_numeric(df.get("tagessatz"), errors="coerce") if "tagessatz" in df else pd.Series(dtype=float)
    pos = pd.to_numeric(df["satz_position"], errors="coerce")
    df["tagessatz_eff"] = ind.where(ind > 0, pos) if len(ind) else pos
    for sp in ("austritt", "eintritt"):
        roh = pd.to_datetime(df[sp], errors="coerce") if sp in df else pd.Series(pd.NaT, index=df.index)
        df[sp] = pd.Series([None if pd.isna(x) else x.date() for x in roh], index=df.index, dtype=object)
    df["support"] = df["rolle"].isin(SUPPORT_ROLLEN) if "rolle" in df else False
    if active_only and len(df):
        jahr = dt.date.today().year
        df = df[[a is None or a.year >= jahr for a in df["austritt"]]].reset_index(drop=True)
        if not support:
            # Praktikanten und Werkstudenten nur dort, wo ausdrücklich gewünscht (Team, Gesamtübersicht)
            df = df[~df["support"]].reset_index(drop=True)
    return df


def austritte(spalte: str = "austritt") -> dict:
    """{consultant_id: letzter Arbeitstag} aller Mitarbeiter mit Austrittsdatum (spalte='eintritt': erster Tag)."""
    try:
        df = _df(f"SELECT id, {spalte} AS d FROM consultants WHERE {spalte} IS NOT NULL AND {spalte} <> ''")
    except Exception:
        return {}
    out = {}
    for i, a in zip(df["id"], df["d"]):
        d = pd.to_datetime(a, errors="coerce")
        if pd.notna(d):
            out[int(i)] = d.date()
    return out


def eintritte() -> dict:
    """{consultant_id: erster Arbeitstag} aller Mitarbeiter mit Eintrittsdatum."""
    return austritte("eintritt")


def set_eintritt(cid: int, eintritt: dt.date | None) -> None:
    with connect() as con:
        con.execute("UPDATE consultants SET eintritt=? WHERE id=?",
                    (eintritt.isoformat() if eintritt else None, int(cid)))


# ---------------------------------------------------------------- Positionswechsel mit Stichtag
def poswechsel(cid: int | None = None) -> pd.DataFrame:
    try:
        df = _df("SELECT * FROM positionswechsel" + (" WHERE consultant_id=?" if cid is not None else "")
                 + " ORDER BY consultant_id, ab", (int(cid),) if cid is not None else ())
    except Exception:
        return pd.DataFrame(columns=["id", "consultant_id", "ab", "rolle", "rolle_alt", "angewendet"])
    df["ab"] = pd.to_datetime(df["ab"], errors="coerce").dt.date
    return df


def add_poswechsel(cid: int, ab: dt.date, rolle: str, user: str) -> None:
    """Positionswechsel ab Stichtag. rolle_alt = Position direkt vor dem Wechsel (für die Historie)."""
    alt = poswechsel(cid)
    vorher = alt[alt["ab"] < ab]
    with connect() as con:
        if not vorher.empty:
            rolle_alt = vorher.iloc[-1]["rolle"]
        else:
            r = con.execute("SELECT rolle FROM consultants WHERE id=?", (int(cid),)).fetchone()
            rolle_alt = (r["rolle"] if r else None) or None
        con.execute("DELETE FROM positionswechsel WHERE consultant_id=? AND ab=?", (int(cid), ab.isoformat()))
        con.execute("INSERT INTO positionswechsel(consultant_id, ab, rolle, rolle_alt, angewendet, updated_by) "
                    "VALUES(?,?,?,?,0,?)", (int(cid), ab.isoformat(), rolle, rolle_alt, user))


def delete_poswechsel(wid: int) -> None:
    with connect() as con:
        con.execute("DELETE FROM positionswechsel WHERE id=? AND angewendet=0", (int(wid),))


def apply_poswechsel(today: dt.date) -> int:
    """Fällige Wechsel übernehmen: die aktuelle Position wird zum Stichtag automatisch umgestellt."""
    df = poswechsel()
    if df.empty:
        return 0
    faellig = df[(df["angewendet"].fillna(0).astype(int) == 0) & (df["ab"] <= today)].sort_values("ab")
    if faellig.empty:
        return 0
    with connect() as con:
        for r in faellig.itertuples():
            con.execute("UPDATE consultants SET rolle=? WHERE id=?", (r.rolle, int(r.consultant_id)))
            con.execute("UPDATE positionswechsel SET angewendet=1 WHERE id=?", (int(r.id),))
    return len(faellig)


def rolle_am(cons: pd.DataFrame, wechsel: pd.DataFrame):
    """Funktion (consultant_id, datum) -> Position an diesem Tag, berücksichtigt alle Wechsel."""
    akt = dict(zip(cons["id"], cons["rolle"]))
    hist = {}
    if not wechsel.empty:
        for c, g in wechsel.sort_values("ab").groupby("consultant_id"):
            hist[int(c)] = list(zip(g["ab"], g["rolle"], g["rolle_alt"]))

    def f(cid: int, d: dt.date):
        h = hist.get(int(cid))
        if not h:
            return akt.get(cid)
        gueltig = [r for a, r, _ in h if a <= d]
        if gueltig:
            return gueltig[-1]
        return h[0][2] or akt.get(cid)
    return f


# ---------------------------------------------------------------- Austritt
def set_austritt(cid: int, austritt: dt.date | None, loesche_danach: bool = True) -> int:
    """Austrittsdatum setzen oder entfernen. loesche_danach: Planungseinträge nach dem Austritt löschen,
    damit diese Tage im Projektbudget wieder als Restbudget erscheinen. Rückgabe: Anzahl gelöschter Einträge."""
    n = 0
    with connect() as con:
        con.execute("UPDATE consultants SET austritt=? WHERE id=?",
                    (austritt.isoformat() if austritt else None, int(cid)))
        if austritt and loesche_danach:
            n = con.execute("DELETE FROM entries WHERE consultant_id=? AND tag>?",
                            (int(cid), austritt.isoformat())).rowcount or 0
    return n


def positionen() -> pd.DataFrame:
    df = _df("SELECT name, tagessatz, zielauslastung, sort FROM positionen ORDER BY sort, name")
    df["tagessatz"] = pd.to_numeric(df["tagessatz"], errors="coerce")
    df["zielauslastung"] = pd.to_numeric(df["zielauslastung"], errors="coerce")
    return df


def save_position(name: str, tagessatz: float | None, sort: int | None = None,
                  ziel: float | None = None) -> None:
    """ziel: Zielauslastung als Anteil (0,8 = 80 %), None = Standard."""
    name = name.strip()
    if not name:
        return
    with connect() as con:
        if sort is None:
            sort = con.execute("SELECT COALESCE(MAX(sort), -1) + 1 AS n FROM positionen").fetchone()["n"]
        con.execute("INSERT INTO positionen(name, tagessatz, zielauslastung, sort) VALUES(?,?,?,?) "
                    "ON CONFLICT(name) DO UPDATE SET tagessatz=excluded.tagessatz, "
                    "zielauslastung=excluded.zielauslastung",
                    (name, tagessatz if tagessatz else None, ziel if ziel else None, sort))


def update_consultant(cid: int, name: str, vollname: str, rolle: str, tagessatz: float | None,
                      aktiv: bool = True, bereich: str | None = None) -> None:
    """Stammdaten eines Mitarbeiters. tagessatz None = Satz der Position. bereich None = unverändert."""
    with connect() as con:
        con.execute("UPDATE consultants SET name=?, vollname=?, rolle=?, tagessatz=?, aktiv=? WHERE id=?",
                    (name.strip(), vollname.strip() or None, rolle or None, tagessatz if tagessatz else None,
                     1 if aktiv else 0, int(cid)))
        if bereich:
            con.execute("UPDATE consultants SET bereich=? WHERE id=?", (bereich, int(cid)))


def clients(active_only: bool = True) -> pd.DataFrame:
    where = "WHERE aktiv=1" if active_only else ""
    return _df(f"SELECT * FROM clients {where} ORDER BY LOWER(name)")


def projects(active_only: bool = True) -> pd.DataFrame:
    where = "WHERE p.aktiv=1 AND c.aktiv=1" if active_only else ""
    df = _df(
        f"""SELECT p.*, c.name AS kunde, c.domain, c.logo
            FROM projects p JOIN clients c ON c.id=p.client_id {where}
            ORDER BY LOWER(c.name), p.name""")
    df["label"] = [k if n == k else f"{k} | {n}" for k, n in zip(df["kunde"], df["name"])]
    for col in ("start", "ende"):
        df[col] = pd.to_datetime(df[col], errors="coerce").dt.date
    return df


def entries(start: dt.date | None = None, end: dt.date | None = None, consultant_id: int | None = None,
            project_id: int | None = None, project_only: bool = False) -> pd.DataFrame:
    """Planungseinträge (mehrere je Tag möglich, in Stunden)."""
    cond, params = [], []
    if start:
        cond.append("e.tag >= ?"); params.append(start.isoformat())
    if end:
        cond.append("e.tag <= ?"); params.append(end.isoformat())
    if consultant_id is not None:
        cond.append("e.consultant_id = ?"); params.append(int(consultant_id))
    if project_id is not None:
        cond.append("e.project_id = ?"); params.append(int(project_id))
    if project_only:
        cond.append("e.project_id IS NOT NULL")
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    df = _df(f"""SELECT e.*, k.name FROM entries e
                 JOIN consultants k ON k.id = e.consultant_id {where}""", params)
    df["tag"] = pd.to_datetime(df["tag"]).dt.date
    df["stunden"] = pd.to_numeric(df["stunden"]).astype(float)
    return df


bookings = entries  # Rückwärtskompatibilität


def members(project_id: int | None = None) -> pd.DataFrame:
    where, params = ("WHERE m.project_id = ?", (int(project_id),)) if project_id is not None else ("", ())
    df = _df(f"""SELECT m.project_id, m.consultant_id, m.budget_tage, k.name
                 FROM project_members m JOIN consultants k ON k.id = m.consultant_id {where}""", params)
    df["budget_tage"] = pd.to_numeric(df["budget_tage"]).fillna(0).astype(float)
    return df


def recent_changes(n: int = 15) -> pd.DataFrame:
    return _df("""SELECT e.updated_at AS zeitpunkt, e.updated_by AS von, k.name AS berater,
                         e.tag, e.art, e.stunden, c.name AS kunde
                  FROM entries e JOIN consultants k ON k.id = e.consultant_id
                  LEFT JOIN projects p ON p.id = e.project_id
                  LEFT JOIN clients c ON c.id = p.client_id
                  ORDER BY e.updated_at DESC NULLS LAST LIMIT ?""", (n,))


# ---------------------------------------------------------------- Schreiben: Einträge
ART_ALT = {"Vor Ort": "On-Site", "Remote": "Off-Site"}


def norm_art(art: str) -> str:
    """Alte Bezeichnungen (z. B. aus älteren Excel-Dateien) auf die aktuellen abbilden."""
    return ART_ALT.get(art, art)


def _slot(art: str, project_id) -> str:
    art = norm_art(art)
    return f"p{int(project_id)}" if project_id is not None and art in logic.PROJEKT_ARTEN else art


GESPERRT = 0  # Zahl der beim letzten upsert_entries verworfenen Einträge (nach Austritt)


def upsert_entries(rows: list[tuple], user: str) -> int:
    """rows: (consultant_id, tag, art, project_id | None, stunden[, notiz]). Gleiches Projekt am gleichen Tag
    wird aktualisiert (Ort, Stunden), andere Einträge des Tages bleiben bestehen. notiz z. B. Name eines
    Team-Termins."""
    global GESPERRT
    ts = _now()
    data = []
    aus = austritte()
    ein = eintritte()
    GESPERRT = 0
    for r in rows:
        c, t, a, p, h = r[:5]
        td = t.date() if isinstance(t, dt.datetime) else t
        if (int(c) in aus and td > aus[int(c)]) or (int(c) in ein and td < ein[int(c)]):
            GESPERRT += 1
            continue  # vor dem Eintritt und nach dem Austritt wird nicht geplant
        a = norm_art(a)
        notiz = r[5] if len(r) > 5 else None
        data.append((int(c), t.isoformat(), _slot(a, p), a, None if p is None else int(p), float(h), notiz, user, ts))
    if not data:
        return 0
    with connect() as con:
        con.executemany(
            """INSERT INTO entries(consultant_id, tag, slot, art, project_id, stunden, notiz, updated_by, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(consultant_id, tag, slot) DO UPDATE SET
                 art=excluded.art, project_id=excluded.project_id, stunden=excluded.stunden, notiz=excluded.notiz,
                 updated_by=excluded.updated_by, updated_at=excluded.updated_at""", data)
    return len(data)


def set_week_target(cid: int, ws: dt.date, art: str, project_id, target_days: float, ort: str, user: str,
                    min_day: dt.date | None = None) -> int:
    """Setzt für eine Person und Woche die Tage eines Projekts bzw. einer Abwesenheit auf einen Zielwert.
    Verteilt auf freie Arbeitstage (Feiertage ausgenommen), baut bei Reduktion von Freitag her ab.
    min_day: nur Tage ab diesem Datum verändern (z. B. beim Verteilen ab heute)."""
    days = [ws + dt.timedelta(days=i) for i in range(5)]
    days = [d for d in days if not logic.feiertag_name(d) and (min_day is None or d >= min_day)]
    if not days:
        return 0
    slot = _slot(art, project_id) if project_id is None else f"p{int(project_id)}"
    e = entries(days[0], days[-1], consultant_id=cid)
    mine = e[e["slot"] == slot] if not e.empty else e
    other = e[e["slot"] != slot] if not e.empty else e
    m = mine.groupby("tag")["stunden"].sum().to_dict() if not mine.empty else {}
    o = other.groupby("tag")["stunden"].sum().to_dict() if not other.empty else {}
    arts = dict(zip(mine["tag"], mine["art"])) if not mine.empty else {}
    plan = logic.week_fill_plan(float(target_days) * logic.TAG_H, m, o, days)
    ups, dels = [], []
    for d, h in plan.items():
        if h <= 1e-9:
            dels.append((int(cid), d.isoformat(), slot))
        else:
            a = arts.get(d, ort if project_id is not None else art)
            ups.append((cid, d, a, project_id, h))
    if ups:
        upsert_entries(ups, user)
    if dels:
        with connect() as con:
            con.executemany("DELETE FROM entries WHERE consultant_id=? AND tag=? AND slot=?", dels)
    return len(plan)


def distribute_open(cid: int, project_id: int, tage: float, ab: dt.date, pro_woche: float, ort: str,
                    user: str, dry_run: bool = False) -> list[tuple[dt.date, float]]:
    """Verteilt offene Beratertage ab einer Woche mit x Tagen pro Woche. Rückgabe: [(montag, tage_neu_gesamt)]."""
    plan, rest, ws = [], float(tage), logic.monday(ab)
    e = entries(ab, ws + dt.timedelta(weeks=60), consultant_id=cid, project_id=project_id)
    cur = e.groupby(e["tag"].map(logic.monday))["stunden"].sum().to_dict() if not e.empty else {}
    for _ in range(60):
        if rest <= 1e-9:
            break
        cap = len([1 for i in range(5) if not logic.feiertag_name(ws + dt.timedelta(days=i))
                   and ws + dt.timedelta(days=i) >= ab])
        have = cur.get(ws, 0.0) / logic.TAG_H   # nur Tage ab 'ab' zählen
        put = min(max(min(pro_woche, cap) - have, 0.0), rest)
        if put > 1e-9:
            plan.append((ws, have, put))
            rest -= put
        ws += dt.timedelta(weeks=1)
    if not dry_run:
        for w, have, put in plan:
            set_week_target(cid, w, ort, project_id, have + put, ort, user, min_day=ab)
    return plan


def set_ort(cid: int, project_id: int, start: dt.date, end: dt.date, ort: str, user: str) -> int:
    """Stellt alle Tage eines Projekts im Zeitraum auf On-Site bzw. Off-Site um."""
    with connect() as con:
        return con.execute("UPDATE entries SET art=?, updated_by=?, updated_at=? WHERE consultant_id=? AND "
                           "project_id=? AND tag BETWEEN ? AND ? AND art<>?",
                           (ort, user, _now(), int(cid), int(project_id), start.isoformat(), end.isoformat(),
                            ort)).rowcount


def update_project_core(project_id: int, client_id: int, name: str, budget: float | None) -> None:
    with connect() as con:
        con.execute("UPDATE projects SET client_id=?, name=?, budget_tage=? WHERE id=?",
                    (int(client_id), name.strip(), float(budget or 0), int(project_id)))


def update_project_teur(project_id: int, teur: float | None) -> None:
    with connect() as con:
        con.execute("UPDATE projects SET budget_teur=? WHERE id=?",
                    (float(teur) if teur else None, int(project_id)))


def update_client(client_id: int, name: str | None = None, domain: str | None = None) -> None:
    with connect() as con:
        if name:
            con.execute("UPDATE clients SET name=? WHERE id=?", (name.strip(), int(client_id)))
        if domain is not None:
            con.execute("UPDATE clients SET domain=? WHERE id=?", (domain.strip(), int(client_id)))


def import_startdaten(team: list[dict], projekte: list[dict], budgets: list[dict], planung: list[dict],
                      user: str, replace: bool = True, val_rows: list[dict] | None = None,
                      positionen_neu: list[dict] | None = None) -> dict:
    """Übernimmt Startdaten (Team, Projekte, Budgets, Tageseinträge). replace=True löscht vorher alle
    Planungsdaten inkl. Testdaten; Mitarbeiter, die nicht im Team stehen, werden deaktiviert."""
    if replace:
        reset_planning()
    kz_ids = {}
    for i, t in enumerate(team):
        cid_, _ = create_consultant(t["kuerzel"], t.get("name") or "", t.get("rolle") or "")
        with connect() as con:
            con.execute("UPDATE consultants SET sort=? WHERE id=?", (i, cid_))
        kz_ids[t["kuerzel"].lower()] = cid_
    if replace and kz_ids:
        with connect() as con:
            for r in con.execute("SELECT id, name FROM consultants").fetchall():
                if r["name"].lower() not in kz_ids:
                    con.execute("UPDATE consultants SET aktiv=0 WHERE id=?", (r["id"],))
    allc = consultants(active_only=False)
    kz_ids.update({str(n).lower(): int(i) for n, i in zip(allc["name"], allc["id"])})
    clients_ = {}
    pids = {}
    for p in projekte:
        k = p["kunde"].strip()
        if k not in clients_:
            hit = match_client(k)
            clients_[k] = int(hit["id"]) if hit is not None and hit["name"] == k else create_client(k, p.get("website") or "")
        pid = ensure_project(clients_[k], p["projekt"])
        lid = kz_ids.get(str(p.get("leitung") or "").lower())
        update_project_meta(pid, start=p.get("start"), ende=p.get("ende"), leiter_id=lid, aktiv=True)
        with connect() as con:
            con.execute("UPDATE projects SET budget_tage=? WHERE id=?", (float(p.get("budget") or 0), pid))
        pids[(k, p["projekt"].strip())] = pid
    for b in budgets:
        pid = pids.get((b["kunde"].strip(), b["projekt"].strip()))
        cid_ = kz_ids.get(b["kuerzel"].lower())
        if pid and cid_:
            with connect() as con:
                con.execute("INSERT INTO project_members(project_id, consultant_id, budget_tage) VALUES(?,?,?) "
                            "ON CONFLICT(project_id, consultant_id) DO UPDATE SET budget_tage=excluded.budget_tage",
                            (pid, cid_, float(b["budget"] or 0)))
    rows, skipped = [], 0
    for e in planung:
        cid_ = kz_ids.get(e["kuerzel"].lower())
        pid = pids.get(((e.get("kunde") or "").strip(), (e.get("projekt") or "").strip())) if e.get("kunde") else None
        if not cid_ or (e.get("kunde") and not pid):
            skipped += 1
            continue
        rows.append((cid_, e["datum"], e["art"], pid, float(e["stunden"])))
    # gleiche Person/Tag/Slot zusammenfassen
    agg = {}
    for c, d, a, p, h in rows:
        k_ = (c, d, _slot(a, p))
        agg[k_] = (c, d, a, p, agg.get(k_, (0, 0, 0, 0, 0))[4] + h)
    upsert_entries(list(agg.values()), user)
    for p in positionen_neu or []:
        save_position(p["name"], p.get("tagessatz"), None, p.get("ziel"))
    n_val = 0
    if val_rows:
        ts = _now()
        with connect() as con:
            for v in val_rows:
                cid_ = kz_ids.get(str(v["kuerzel"]).lower())
                pid = pids.get((v["kunde"].strip(), v["projekt"].strip()))
                if not cid_ or not pid:
                    continue
                con.execute("INSERT INTO val(consultant_id, monat, project_id, tage, updated_by, updated_at) "
                            "VALUES(?,?,?,?,?,?) ON CONFLICT(consultant_id, monat, project_id) DO UPDATE SET "
                            "tage=excluded.tage", (cid_, v["monat"].replace(day=1).isoformat(), pid,
                                                   float(v["tage"] or 0), user, ts))
                n_val += 1
    return {"team": len(team), "projekte": len(pids), "budgets": len(budgets), "eintraege": len(agg),
            "uebersprungen": skipped, "val": n_val}


def delete_entry(entry_id: int) -> None:
    with connect() as con:
        con.execute("DELETE FROM entries WHERE id = ?", (int(entry_id),))


# ---------------------------------------------------------------- VAL (verrechenbare Arbeitsleistung, Ist je Monat)
def val(von: dt.date | None = None, bis: dt.date | None = None, consultant_id: int | None = None) -> pd.DataFrame:
    """Gebuchte VAL-Tage je Mitarbeiter, Monat (1. des Monats) und Projekt."""
    cond, params = [], []
    if von:
        cond.append("monat >= ?"); params.append(von.replace(day=1).isoformat())
    if bis:
        cond.append("monat <= ?"); params.append(bis.replace(day=1).isoformat())
    if consultant_id is not None:
        cond.append("consultant_id = ?"); params.append(int(consultant_id))
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    df = _df(f"SELECT consultant_id, monat, project_id, tage, updated_by, updated_at FROM val {where}", params)
    df["monat"] = pd.to_datetime(df["monat"]).dt.date
    df["tage"] = pd.to_numeric(df["tage"]).astype(float)
    return df


def save_val(consultant_id: int, monat: dt.date, rows: list[tuple[int, float]], user: str) -> int:
    """Ersetzt die VAL-Buchung eines Mitarbeiters für einen Monat. Auch 0 wird gespeichert (= gemeldet)."""
    m = monat.replace(day=1).isoformat()
    ts = _now()
    with connect() as con:
        con.execute("DELETE FROM val WHERE consultant_id = ? AND monat = ?", (int(consultant_id), m))
        con.executemany("INSERT INTO val(consultant_id, monat, project_id, tage, updated_by, updated_at) "
                        "VALUES(?,?,?,?,?,?)",
                        [(int(consultant_id), m, int(p), float(t), user, ts) for p, t in rows])
    return len(rows)


# ---------------------------------------------------------------- Firmenweite Feiertage
def firmenfeiertage() -> dict:
    """{datum: name} aller vom Admin gesetzten freien Tage (gelten für alle)."""
    df = _df("SELECT tag, name FROM firmenfeiertage ORDER BY tag")
    return {pd.Timestamp(t).date(): (n or "Firmenfeiertag") for t, n in zip(df["tag"], df["name"])}


def add_firmenfeiertage(tage: list[dt.date], name: str, user: str) -> int:
    """Legt freie Tage für alle an und entfernt bestehende Einträge an diesen Tagen. Rückgabe: gelöschte Einträge."""
    n = 0
    with connect() as con:
        for d in tage:
            con.execute("INSERT INTO firmenfeiertage(tag, name, updated_by) VALUES(?,?,?) ON CONFLICT(tag) DO UPDATE "
                        "SET name=excluded.name, updated_by=excluded.updated_by", (d.isoformat(), name, user))
            n += con.execute("DELETE FROM entries WHERE tag = ?", (d.isoformat(),)).rowcount
    return n


def delete_firmenfeiertag(tag: dt.date) -> None:
    with connect() as con:
        con.execute("DELETE FROM firmenfeiertage WHERE tag = ?", (tag.isoformat(),))


# ---------------------------------------------------------------- Team-Termine (für mehrere Mitarbeiter)
def add_team_termin(cids: list[int], tage: list[dt.date], stunden: float, name: str, user: str,
                    projekte_raus: bool = False) -> int:
    """Plant einen Termin (Art 'Intern', Notiz = Name) für alle gewählten Mitarbeiter ein.
    projekte_raus: an diesen Tagen bestehende Projekttage der Teilnehmer entfernen."""
    if projekte_raus:
        with connect() as con:
            for c in cids:
                for d in tage:
                    con.execute("DELETE FROM entries WHERE consultant_id=? AND tag=? AND project_id IS NOT NULL",
                                (int(c), d.isoformat()))
    return upsert_entries([(c, d, "Intern", None, stunden, name.strip()) for c in cids for d in tage], user)


AUSZEIT_ARTEN = ("Elternzeit", "Sabbatical", "Krank")


def set_auszeit(cid: int, von: dt.date, bis: dt.date, user: str, art: str = "Elternzeit") -> tuple[int, float]:
    """Längere Auszeit von bis eintragen: an allen Arbeitstagen (ohne Feiertage) ganztägig die Art.
    Alles, was an diesen Tagen geplant war, wird ersetzt; Projekttage gehen so ins Restbudget zurück.
    Rückgabe: (Anzahl Elternzeittage, ersetzte Projekttage)."""
    tage = [d for d in logic.workdays(von, bis) if not logic.feiertag_name(d)]
    if not tage:
        return 0, 0.0
    e = entries(tage[0], tage[-1], consultant_id=cid)
    e = e[e["tag"].isin(tage)] if not e.empty else e
    proj_tage = float(e.loc[e["project_id"].notna(), "stunden"].sum()) / logic.TAG_H if not e.empty else 0.0
    with connect() as con:
        con.executemany("DELETE FROM entries WHERE consultant_id=? AND tag=?",
                        [(int(cid), d.isoformat()) for d in tage])
    n = upsert_entries([(cid, d, art, None, logic.TAG_H) for d in tage], user)
    return n, proj_tage


set_elternzeit = set_auszeit


def auszeiten(cid: int, min_tage: dict | None = None) -> list[tuple[str, dt.date, dt.date, int]]:
    """Zusammenhängende Blöcke längerer Auszeiten: [(art, von, bis, Arbeitstage)], nach Beginn sortiert.
    min_tage: Mindestlänge je Art (z. B. Krank erst ab 5 Tagen, damit einzelne Krankheitstage nicht erscheinen)."""
    min_tage = {"Krank": 5} if min_tage is None else min_tage
    out = []
    for art in AUSZEIT_ARTEN:
        out += [(art, v, b, n) for v, b, n in elternzeiten(cid, art) if n >= min_tage.get(art, 1)]
    return sorted(out, key=lambda x: x[1])


def elternzeiten(cid: int, art: str = "Elternzeit") -> list[tuple[dt.date, dt.date, int]]:
    """Zusammenhängende Blöcke einer Abwesenheitsart: [(von, bis, Arbeitstage)].
    Wochenenden und Feiertage unterbrechen einen Block nicht."""
    e = entries(consultant_id=cid)
    if e.empty:
        return []
    tage = sorted(set(e.loc[e["art"] == art, "tag"]))
    bloecke = []
    for d in tage:
        if bloecke:
            lv, lb, n = bloecke[-1]
            zwischen = [x for x in logic.workdays(lb + dt.timedelta(days=1), d - dt.timedelta(days=1))
                        if not logic.feiertag_name(x)]
            if not zwischen:
                bloecke[-1] = (lv, d, n + 1)
                continue
        bloecke.append((d, d, 1))
    return bloecke


def delete_elternzeit(cid: int, von: dt.date, bis: dt.date, art: str = "Elternzeit") -> int:
    with connect() as con:
        return con.execute("DELETE FROM entries WHERE consultant_id=? AND art=? AND tag BETWEEN ? AND ?",
                           (int(cid), art, von.isoformat(), bis.isoformat())).rowcount or 0


# ---------------------------------------------------------------- Projektplanung (Wochenagenda je Projekt)
PP_TYPEN = ["Kick-off", "Workshop/Schulung", "Analyse vor Ort", "Abstimmung", "Off-Site-Arbeit"]
PP_MEILENSTEINE = ["Kick-off", "Lenkungsausschuss", "Abschlusspräsentation"]


def _pp_df(sql: str, params: tuple, datum_spalten: tuple) -> pd.DataFrame:
    try:
        df = _df(sql, params)
    except Exception:
        return pd.DataFrame()
    for sp in datum_spalten:
        if sp in df:
            werte = []
            for x in df[sp]:
                try:
                    d = dt.date.fromisoformat(str(x)[:10])
                    werte.append(d if 2000 <= d.year <= 2100 else None)
                except (ValueError, TypeError):
                    werte.append(None)
            df[sp] = pd.Series(werte, index=df.index, dtype=object)
    return df


def pp_phasen(pid: int) -> pd.DataFrame:
    return _pp_df("SELECT * FROM pp_phasen WHERE project_id=? ORDER BY sort, von, id", (int(pid),), ("von", "bis"))


def pp_meilensteine(pid: int) -> pd.DataFrame:
    return _pp_df("SELECT * FROM pp_meilensteine WHERE project_id=? ORDER BY datum, id", (int(pid),), ("datum",))


def pp_kunden_team(pid: int) -> pd.DataFrame:
    """Projektteam auf Kundenseite: Name, Funktion, E-Mail (für Teilnehmer und Outlook-Einladungen)."""
    return _pp_df("SELECT * FROM pp_kunden_team WHERE project_id=? ORDER BY sort, id", (int(pid),), ())


def save_pp_kunden_team(pid: int, rows: list) -> None:
    with connect() as con:
        con.execute("DELETE FROM pp_kunden_team WHERE project_id=?", (int(pid),))
        if rows:
            con.executemany("INSERT INTO pp_kunden_team(project_id, name, funktion, email, sort) VALUES(?,?,?,?,?)",
                            [(int(pid), r["name"], r.get("funktion") or None, r.get("email") or None, i)
                             for i, r in enumerate(rows)])


def pp_todos(pid: int) -> pd.DataFrame:
    """Einfache To-dos je Projekt (z. B. Protokoll verschicken): nur Aufgabe, wer, bis wann, erledigt."""
    return _pp_df("SELECT * FROM pp_todos WHERE project_id=? ORDER BY erledigt, faellig, sort, id", (int(pid),),
                  ("faellig",))


def save_pp_todos(pid: int, rows: list, user: str) -> None:
    ts = _now()
    with connect() as con:
        con.execute("DELETE FROM pp_todos WHERE project_id=?", (int(pid),))
        if rows:
            con.executemany(
                "INSERT INTO pp_todos(project_id, aufgabe, berater, faellig, erledigt, sort, updated_by, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                [(int(pid), r["aufgabe"], r.get("berater") or None,
                  r["faellig"].isoformat() if r.get("faellig") else None, 1 if r.get("erledigt") else 0, i,
                  r.get("updated_by") or user, r.get("updated_at") or ts) for i, r in enumerate(rows)])


def pp_bloecke_alle(von: dt.date, bis: dt.date) -> pd.DataFrame:
    """Alle Themenblöcke aller Projekte in einem Zeitraum (für den Outlook-Export je Person)."""
    return _pp_df("SELECT * FROM pp_bloecke WHERE woche>=? AND woche<=? ORDER BY woche, tag, zeit, sort, id",
                  (von.isoformat(), bis.isoformat()), ("woche",))


def pp_themen(pid: int) -> pd.DataFrame:
    return _pp_df("SELECT * FROM pp_themen WHERE project_id=? ORDER BY woche, sort, id", (int(pid),), ("woche",))


def pp_vorort(pid: int | None = None, consultant_id: int | None = None) -> pd.DataFrame:
    w, p = [], []
    if pid is not None:
        w.append("project_id=?"); p.append(int(pid))
    if consultant_id is not None:
        w.append("consultant_id=?"); p.append(int(consultant_id))
    return _pp_df("SELECT * FROM pp_vorort" + (" WHERE " + " AND ".join(w) if w else "") + " ORDER BY woche",
                  tuple(p), ("woche",))


def _iso(d) -> str | None:
    if isinstance(d, dt.datetime):
        return d.date().isoformat()
    return d.isoformat() if isinstance(d, dt.date) else (str(d)[:10] if d else None)


def save_pp(pid: int, phasen: list[dict], meilensteine: list[dict], themen: list[dict], vorort: list[dict] | None,
            user: str) -> None:
    """Projektplanung eines Projekts komplett speichern (ersetzt den bisherigen Stand in einem Schritt)."""
    ts = _now()
    pid = int(pid)
    with connect() as con:
        for t in ("pp_phasen", "pp_meilensteine", "pp_themen") + (("pp_vorort",) if vorort is not None else ()):
            con.execute(f"DELETE FROM {t} WHERE project_id=?", (pid,))
        if phasen:
            con.executemany("INSERT INTO pp_phasen(project_id, name, von, bis, sort) VALUES(?,?,?,?,?)",
                            [(pid, r["name"], _iso(r.get("von")), _iso(r.get("bis")), i)
                             for i, r in enumerate(phasen)])
        if meilensteine:
            con.executemany("INSERT INTO pp_meilensteine(project_id, typ, datum, titel) VALUES(?,?,?,?)",
                            [(pid, r["typ"], _iso(r["datum"]), _txt_n(r.get("titel"))) for r in meilensteine])
        if themen:
            con.executemany("INSERT INTO pp_themen(project_id, woche, thema, typ, verantwortlich_id, teilnehmer, sort, "
                            "updated_by, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                            [(pid, _iso(r["woche"]), r["thema"], _txt_n(r.get("typ")),
                              _int_n(r.get("verantwortlich_id")), _txt_n(r.get("teilnehmer")), i, user, ts) for i, r in enumerate(themen)])
        eindeutig = {(int(r["consultant_id"]), _iso(r["woche"])): float(r["tage"]) for r in (vorort or [])
                     if r.get("tage")}
        if eindeutig:
            con.executemany("INSERT INTO pp_vorort(project_id, consultant_id, woche, tage, updated_by) "
                            "VALUES(?,?,?,?,?)", [(pid, c, w, t, user) for (c, w), t in eindeutig.items()])


# ---------------------------------------------------------------- Detailplan: Themenblöcke je Woche
# Blockgrößen: Halbtag = 3 h Thema + 1 h Nacharbeit, Tag = 6 h Thema + 2 h Nacharbeit
PP_ZEITEN = {"VM": "Vormittag", "NM": "Nachmittag", "Tag": "Ganzer Tag"}
PP_ZEIT_STD = {"VM": (3, 1), "NM": (3, 1), "Tag": (6, 2)}
PP_FORMATE = ["Vor Ort", "Remote", "W&P intern"]
PP_STATUS = ["offen", "erledigt", "entfällt"]


def pp_bloecke(pid: int, von: dt.date | None = None, bis: dt.date | None = None) -> pd.DataFrame:
    sql, par = "SELECT * FROM pp_bloecke WHERE project_id=?", [int(pid)]
    if von is not None:
        sql += " AND woche>=?"; par.append(von.isoformat())
    if bis is not None:
        sql += " AND woche<=?"; par.append(bis.isoformat())
    df = _pp_df(sql + " ORDER BY woche, tag, sort, id", tuple(par), ("woche",))
    if df.empty:
        return pd.DataFrame(columns=["id", "project_id", "woche", "tag", "zeit", "thema", "format", "consultant_id",
                                     "teilnehmer", "ort", "status", "herkunft_id", "sort"])
    return df


def pp_offen_vor(pid: int, woche: dt.date) -> pd.DataFrame:
    """Offene Themen aus früheren Wochen, die noch nicht weitergeschoben wurden: Vorschläge für diese Woche."""
    df = _pp_df("SELECT * FROM pp_bloecke WHERE project_id=? AND woche<? AND status='offen' ORDER BY woche, tag, id",
                (int(pid), woche.isoformat()), ("woche",))
    return df


def save_pp_woche(pid: int, woche: dt.date, rows: list[dict], verschoben: list[int], user: str) -> int:
    """Detailplan einer Woche speichern (ersetzt die Woche). Übernommene offene Themen aus Vorwochen werden dort
    als 'verschoben' markiert, damit sie nicht erneut vorgeschlagen werden."""
    ts = _now()
    with connect() as con:
        con.execute("DELETE FROM pp_bloecke WHERE project_id=? AND woche=?", (int(pid), woche.isoformat()))
        if rows:
            con.executemany(
                "INSERT INTO pp_bloecke(project_id, woche, tag, zeit, thema, format, consultant_id, berater, teilnehmer, "
                "ort, status, herkunft_id, sort, updated_by, updated_at, uhrzeit) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(int(pid), woche.isoformat(), r.get("tag"), r.get("zeit"), r["thema"], r.get("format"),
                  _erster(r), _berater_txt(r), r.get("teilnehmer") or None,
                  r.get("ort") or None, r.get("status") or "offen",
                  _int_n(r.get("herkunft_id")), i, user, ts, _txt_n(r.get("uhrzeit")))
                 for i, r in enumerate(rows)])
        if verschoben:
            con.executemany("UPDATE pp_bloecke SET status='verschoben' WHERE id=? AND status='offen'",
                            [(int(i),) for i in verschoben])
    return len(rows)


_BLOCK_FELDER = ("woche", "tag", "zeit", "thema", "format", "consultant_id", "teilnehmer", "ort", "status",
                 "uhrzeit")


def _int_n(v) -> int | None:
    """Ganzzahl oder None; leere Werte und NaN aus pandas werden zu None (NaN ist in Python 'wahr')."""
    try:
        return None if v is None or v == "" or pd.isna(v) else int(v)
    except (TypeError, ValueError):
        return None


def _txt_n(v) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    v = str(v).strip()
    return v or None


def berater_ids(r) -> list[int]:
    """Verantwortliche eines Themenblocks (Zeile als dict oder namedtuple): Spalte berater, sonst consultant_id."""
    get = r.get if isinstance(r, dict) else (lambda k, d=None: getattr(r, k, d))
    b = get("berater")
    if isinstance(b, (list, tuple)):
        return [int(x) for x in b]
    if isinstance(b, str) and b.strip():
        return [int(x) for x in b.split(",") if x.strip().isdigit()]
    c = get("consultant_id")
    return [int(c)] if c is not None and not pd.isna(c) else []


def _erster(r) -> int | None:
    ids = berater_ids(r)
    return ids[0] if ids else None


def _berater_txt(r) -> str | None:
    ids = berater_ids(r)
    return ",".join(str(i) for i in ids) if ids else None


def pp_block_speichern(pid: int, daten: dict, user: str, bid: int | None = None) -> None:
    """Einen Themenblock anlegen (bid None) oder ändern. Wird sofort gespeichert."""
    d = {k: daten.get(k) for k in _BLOCK_FELDER}
    d["woche"] = _iso(d["woche"])
    d["berater"] = _berater_txt(daten)
    d["consultant_id"] = _erster(daten)
    d["status"] = d.get("status") or "offen"
    ts = _now()
    with connect() as con:
        if bid is None:
            con.execute("INSERT INTO pp_bloecke(project_id, woche, tag, zeit, thema, format, consultant_id, berater, "
                        "teilnehmer, ort, status, updated_by, updated_at, uhrzeit) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (int(pid), d["woche"], d["tag"], d["zeit"], d["thema"], d["format"], d["consultant_id"],
                         d["berater"], d["teilnehmer"] or None, d["ort"] or None, d["status"], user, ts,
                         _txt_n(d.get("uhrzeit"))))
        else:
            con.execute("UPDATE pp_bloecke SET woche=?, tag=?, zeit=?, thema=?, format=?, consultant_id=?, berater=?, "
                        "teilnehmer=?, ort=?, status=?, updated_by=?, updated_at=?, uhrzeit=? WHERE id=?",
                        (d["woche"], d["tag"], d["zeit"], d["thema"], d["format"], d["consultant_id"], d["berater"],
                         d["teilnehmer"] or None, d["ort"] or None, d["status"], user, ts, _txt_n(d.get("uhrzeit")),
                         int(bid)))


def pp_block_status(bid: int, status: str) -> None:
    with connect() as con:
        con.execute("UPDATE pp_bloecke SET status=? WHERE id=?", (status, int(bid)))


def pp_block_weiter(bid: int, user: str) -> None:
    """Offenes Thema in die Folgewoche: gleicher Wochentag, bleibt offen, Original bleibt als 'verschoben' stehen."""
    with connect() as con:
        r = con.execute("SELECT woche, tag FROM pp_bloecke WHERE id=?", (int(bid),)).fetchone()
    if not r:
        return
    w = dt.date.fromisoformat(str(r["woche"])[:10]) + dt.timedelta(weeks=1)
    pp_block_uebertragen(bid, w, r["tag"], user)


def pp_block_uebertragen(bid: int, woche: dt.date, tag: int | None, user: str) -> None:
    """Offenes Thema neu einplanen (Woche/Tag oder Backlog bei tag None). Hatte es schon einen Termin, bleibt das
    Original als 'verschoben' in seiner Woche stehen (Historie) und es entsteht eine Kopie mit Verweis darauf."""
    ts = _now()
    with connect() as con:
        r = con.execute("SELECT * FROM pp_bloecke WHERE id=?", (int(bid),)).fetchone()
        if not r:
            return
        if r["tag"] is None:  # Backlog-Eintrag: einfach verschieben
            con.execute("UPDATE pp_bloecke SET woche=?, tag=?, status='offen', updated_by=?, updated_at=? WHERE id=?",
                        (woche.isoformat(), tag, user, ts, int(bid)))
            return
        con.execute("UPDATE pp_bloecke SET status='verschoben', updated_by=?, updated_at=? WHERE id=?",
                    (user, ts, int(bid)))
        con.execute("INSERT INTO pp_bloecke(project_id, woche, tag, zeit, thema, format, consultant_id, berater, "
                    "teilnehmer, ort, status, herkunft_id, sort, updated_by, updated_at, uhrzeit) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (r["project_id"], woche.isoformat(), tag, r["zeit"], r["thema"], r["format"], r["consultant_id"],
                     r["berater"],
                     r["teilnehmer"], r["ort"], "offen", int(bid), 99, user, ts, r["uhrzeit"]))


def pp_backlog(pid: int, ab: dt.date) -> pd.DataFrame:
    """Backlog: offene Themen ohne Termin und nicht abgeschlossene Themen aus Wochen vor 'ab'."""
    return pp_speicher(pid, ab)


def pp_block_loeschen(bid: int) -> None:
    with connect() as con:
        con.execute("DELETE FROM pp_bloecke WHERE id=?", (int(bid),))


def pp_speicher(pid: int, ab: dt.date) -> pd.DataFrame:
    """Themenspeicher: offene Themen ohne Termin und offene Themen aus Wochen vor 'ab' (noch nicht erledigt)."""
    return _pp_df("SELECT * FROM pp_bloecke WHERE project_id=? AND status='offen' AND (tag IS NULL OR woche<?) "
                  "ORDER BY woche, id", (int(pid), ab.isoformat()), ("woche",))


def set_projekt_vorort(pid: int, plan: dict, ueberschreiben: bool, user: str) -> dict:
    """Vor-Ort-Planung durch das Projektteam direkt in die Kapazitätsplanung schreiben.
    plan = {(consultant_id, tag): True/False} für die angezeigten Tage.
    True: ganztägig On-Site für dieses Projekt. Belegte Tage (anderes Projekt, Abwesenheit) nur mit ueberschreiben.
    False: On-Site dieses Projekts an dem Tag entfernen (andere Einträge bleiben unberührt)."""
    out = {"gesetzt": 0, "entfernt": 0, "konflikt": [], "gesperrt": 0}
    if not plan:
        return out
    tage = sorted({t for _, t in plan})
    e = entries(tage[0], tage[-1])
    belegt = {}
    for c, t, a, p in zip(e.get("consultant_id", []), e.get("tag", []), e.get("art", []), e.get("project_id", [])):
        belegt.setdefault((int(c), t), []).append((a, None if pd.isna(p) else int(p)))
    neu, loeschen = [], []
    aus, ein = austritte(), eintritte()
    for (c, t), an in plan.items():
        if an and ((c in aus and t > aus[c]) or (c in ein and t < ein[c])):
            out["gesperrt"] += 1  # vor Eintritt / nach Austritt: nichts löschen, nichts setzen
            continue
        b = belegt.get((c, t), [])
        hier = any(a == "On-Site" and p == int(pid) for a, p in b)
        if an and not hier:
            fremd = [x for x in b if not (x[1] == int(pid))]
            if fremd and not ueberschreiben:
                out["konflikt"].append((c, t, fremd))
                continue
            neu.append((c, t))
        elif not an and hier:
            loeschen.append((c, t))
    with connect() as con:
        if neu:
            con.executemany("DELETE FROM entries WHERE consultant_id=? AND tag=?", [(c, t.isoformat()) for c, t in neu])
        if loeschen:
            out["entfernt"] = len(loeschen)
            con.executemany("DELETE FROM entries WHERE consultant_id=? AND tag=? AND art='On-Site' AND project_id=?",
                            [(c, t.isoformat(), int(pid)) for c, t in loeschen])
    if neu:
        out["gesetzt"] = upsert_entries([(c, t, "On-Site", int(pid), logic.TAG_H) for c, t in neu], user)
        out["gesperrt"] += GESPERRT
    return out


def set_vorort_tage(cid: int, pid: int, tage: list[dt.date], user: str) -> int:
    """Vor-Ort-Wunsch in die eigene Planung übernehmen: gewählte Tage werden ganztägig On-Site für das Projekt
    (bisherige Einträge an diesen Tagen werden ersetzt). Nur durch die Person selbst ausgelöst."""
    if not tage:
        return 0
    with connect() as con:
        con.executemany("DELETE FROM entries WHERE consultant_id=? AND tag=?",
                        [(int(cid), d.isoformat()) for d in tage])
    return upsert_entries([(int(cid), d, "On-Site", int(pid), logic.TAG_H) for d in tage], user)


def einstellung(schluessel: str, default: str | None = None) -> str | None:
    try:
        df = _df("SELECT wert FROM einstellungen WHERE schluessel=?", (schluessel,))
    except Exception:
        return default
    return df["wert"].iloc[0] if len(df) else default


def set_einstellung(schluessel: str, wert: str | None) -> None:
    with connect() as con:
        con.execute("DELETE FROM einstellungen WHERE schluessel=?", (schluessel,))
        if wert:
            con.execute("INSERT INTO einstellungen(schluessel, wert) VALUES(?,?)", (schluessel, wert))


def team_termine(ab: dt.date) -> pd.DataFrame:
    """Geplante Team-Termine ab Datum: je Tag und Name die Zahl der Teilnehmer."""
    df = _df("""SELECT e.tag, e.notiz, COUNT(*) AS n, MAX(e.stunden) AS stunden FROM entries e
                WHERE e.art='Intern' AND e.notiz IS NOT NULL AND e.notiz <> '' AND e.tag >= ?
                GROUP BY e.tag, e.notiz ORDER BY e.tag""", (ab.isoformat(),))
    df["tag"] = pd.to_datetime(df["tag"]).dt.date
    return df


def delete_team_termin(tag: dt.date, name: str) -> int:
    with connect() as con:
        return con.execute("DELETE FROM entries WHERE art='Intern' AND tag=? AND notiz=?",
                           (tag.isoformat(), name)).rowcount


VAL_SONST = ["Allgemeine Tätigkeit", "Akquise"]


def val_sonst(von: dt.date | None = None, bis: dt.date | None = None, consultant_id: int | None = None) -> pd.DataFrame:
    """Gebuchte Tage ohne Projekt (Allgemeine Tätigkeit, Akquise) je Mitarbeiter und Monat."""
    cond, params = [], []
    if von:
        cond.append("monat >= ?"); params.append(von.replace(day=1).isoformat())
    if bis:
        cond.append("monat <= ?"); params.append(bis.replace(day=1).isoformat())
    if consultant_id is not None:
        cond.append("consultant_id = ?"); params.append(int(consultant_id))
    where = ("WHERE " + " AND ".join(cond)) if cond else ""
    df = _df(f"SELECT consultant_id, monat, art, tage FROM val_sonst {where}", params)
    df["monat"] = pd.to_datetime(df["monat"]).dt.date
    df["tage"] = pd.to_numeric(df["tage"]).astype(float)
    return df


def save_val_sonst(consultant_id: int, monat: dt.date, rows: list[tuple[str, float]], user: str) -> None:
    m = monat.replace(day=1).isoformat()
    ts = _now()
    with connect() as con:
        con.execute("DELETE FROM val_sonst WHERE consultant_id = ? AND monat = ?", (int(consultant_id), m))
        con.executemany("INSERT INTO val_sonst(consultant_id, monat, art, tage, updated_by, updated_at) "
                        "VALUES(?,?,?,?,?,?)", [(int(consultant_id), m, a, float(t), user, ts) for a, t in rows])


def gemeldet_set() -> set:
    """(consultant_id, monat) mit VAL-Meldung, egal ob Projekt oder Allgemeine Tätigkeit/Akquise."""
    a, b = val(), val_sonst()
    return set(zip(a["consultant_id"].astype(int), a["monat"])) | set(zip(b["consultant_id"].astype(int), b["monat"]))


# ---------------------------------------------------------------- Akquise-Pipeline
AKQUISE_STUFEN = ["Lead", "Opportunity", "Angebot"]


def akquise() -> pd.DataFrame:
    df = _df("SELECT * FROM akquise WHERE aktiv=1 ORDER BY id")
    for c in ("von", "bis"):
        df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
    for c in ("val_tage", "mt_tage", "wahrscheinlichkeit"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["bereich"] = df["bereich"].fillna("").replace("", BEREICHE[0]) if "bereich" in df else BEREICHE[0]
    return df


def save_akquise(rows: list[dict], user: str) -> None:
    """rows: id (None = neu), kunde, thema, stufe, val_tage, mt_tage, wahrscheinlichkeit, von, bis, team (Liste Kürzel).
    Zeilen, die nicht mehr vorkommen, werden archiviert."""
    ts = _now()

    def d(v):
        return v.isoformat() if isinstance(v, dt.date) else None

    def f(v):
        try:
            return None if v is None or pd.isna(v) else float(v)
        except (TypeError, ValueError):
            return None
    keep = set()
    with connect() as con:
        for r in rows:
            vals = (str(r["kunde"]).strip(), r.get("thema") or None, r.get("stufe") or None, f(r.get("val_tage")),
                    f(r.get("mt_tage")), f(r.get("wahrscheinlichkeit")), d(r.get("von")), d(r.get("bis")),
                    ",".join(r.get("team") or []), user, ts)
            if r.get("id"):
                con.execute("UPDATE akquise SET kunde=?, thema=?, stufe=?, val_tage=?, mt_tage=?, wahrscheinlichkeit=?, "
                            "von=?, bis=?, team=?, updated_by=?, updated_at=?, aktiv=1 WHERE id=?",
                            vals + (int(r["id"]),))
                keep.add(int(r["id"]))
            else:
                keep.add(int(con.insert_id("INSERT INTO akquise(kunde, thema, stufe, val_tage, mt_tage, "
                                           "wahrscheinlichkeit, von, bis, team, updated_by, updated_at) "
                                           "VALUES(?,?,?,?,?,?,?,?,?,?,?)", vals)))
        for r in con.execute("SELECT id FROM akquise WHERE aktiv=1").fetchall():
            if int(r["id"]) not in keep:
                con.execute("UPDATE akquise SET aktiv=0, updated_by=?, updated_at=? WHERE id=?", (user, ts, r["id"]))


def upsert_akquise(r: dict, user: str) -> int:
    """Ein Akquise-Thema anlegen (id None) oder ändern. Rückgabe: id."""
    ts = _now()

    def d(v):
        return v.isoformat() if isinstance(v, dt.date) else None

    vals = (str(r["kunde"]).strip(), r.get("thema") or None, r.get("stufe") or None, r.get("val_tage"),
            r.get("mt_tage"), r.get("wahrscheinlichkeit"), d(r.get("von")), d(r.get("bis")),
            ",".join(r.get("team") or []), r.get("bereich") or BEREICHE[0], user, ts)
    with connect() as con:
        if r.get("id"):
            con.execute("UPDATE akquise SET kunde=?, thema=?, stufe=?, val_tage=?, mt_tage=?, wahrscheinlichkeit=?, "
                        "von=?, bis=?, team=?, bereich=?, updated_by=?, updated_at=?, aktiv=1 WHERE id=?",
                        vals + (int(r["id"]),))
            return int(r["id"])
        return int(con.insert_id("INSERT INTO akquise(kunde, thema, stufe, val_tage, mt_tage, wahrscheinlichkeit, "
                                 "von, bis, team, bereich, updated_by, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                                 vals))


def set_akquise_stufe(aid: int, stufe: str, user: str) -> None:
    with connect() as con:
        con.execute("UPDATE akquise SET stufe=?, updated_by=?, updated_at=? WHERE id=?", (stufe, user, _now(), int(aid)))


def archive_akquise(aid: int, user: str) -> None:
    with connect() as con:
        con.execute("UPDATE akquise SET aktiv=0, updated_by=?, updated_at=? WHERE id=?", (user, _now(), int(aid)))


# ---------------------------------------------------------------- Reisezeiten (je Mitarbeiter und Projekt, für Outlook)
def reisezeiten(consultant_id: int) -> dict:
    try:
        df = _df("SELECT project_id, stunden FROM reisezeiten WHERE consultant_id=?", (int(consultant_id),))
    except Exception:  # Tabelle noch nicht angelegt: Standard verwenden
        return {}
    return {int(p): float(h) for p, h in zip(df["project_id"], df["stunden"])}


def save_reisezeit(consultant_id: int, project_id: int, stunden: float) -> None:
    with connect() as con:
        con.execute("INSERT INTO reisezeiten(consultant_id, project_id, stunden) VALUES(?,?,?) "
                    "ON CONFLICT(consultant_id, project_id) DO UPDATE SET stunden=excluded.stunden",
                    (int(consultant_id), int(project_id), float(stunden)))


# ---------------------------------------------------------------- Datensicherung (Excel-Backup)
# Reihenfolge: erst Stammdaten, dann abhängige Tabellen (Fremdschlüssel)
BACKUP_TABELLEN = ["positionen", "consultants", "clients", "projects", "project_members", "entries", "val",
                   "val_sonst", "akquise", "firmenfeiertage", "spielregeln", "montagsthemen", "reisezeiten",
                   "positionswechsel",
                   "pp_phasen", "pp_meilensteine", "pp_themen", "pp_vorort", "pp_bloecke", "pp_kunden_team",
                   "pp_todos", "einstellungen"]


def dump_tables() -> dict:
    """Alle Tabellen vollständig (inkl. archivierter Datensätze) als {tabelle: DataFrame}."""
    out = {}
    with connect() as con:
        for t in BACKUP_TABELLEN:
            cur = con.execute(f"SELECT * FROM {t}")
            rows = cur.fetchall()
            cols = [d[0] for d in cur.description]
            out[t] = pd.DataFrame([tuple(r.values()) if isinstance(r, dict) else tuple(r) for r in rows],
                                  columns=cols)
    return out


def _spalten(con, t: str) -> list[str]:
    if con.pg:
        return [r["column_name"] for r in con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name=? AND table_schema='public'",
            (t,)).fetchall()]
    return [r["name"] for r in con.execute(f"PRAGMA table_info({t})").fetchall()]


def restore_tables(daten: dict) -> dict:
    """Ersetzt den kompletten Datenstand durch die Sicherung (gleiche IDs, damit alle Bezüge stimmen).
    Läuft in einer Transaktion: schlägt etwas fehl, bleibt der alte Stand erhalten."""
    def wert(v):
        if v is None:
            return None
        if isinstance(v, float) and pd.isna(v):
            return None
        if isinstance(v, (dt.datetime, pd.Timestamp)):
            return v.date().isoformat() if v.time() == dt.time(0) else v.isoformat()
        if isinstance(v, dt.date):
            return v.isoformat()
        return v.item() if hasattr(v, "item") else v

    n = {}
    try:  # Einstellungen, die zu groß für Excel sind (z. B. Folienmaster), bleiben beim Wiederherstellen erhalten
        alt_einst = dict(zip(*[_df("SELECT schluessel, wert FROM einstellungen")[c] for c in ("schluessel", "wert")]))
    except Exception:
        alt_einst = {}
    e_df = daten.get("einstellungen")
    if e_df is not None and not e_df.empty and "wert" in e_df:
        e_df = e_df.copy()
        e_df["wert"] = [alt_einst.get(k) if (w is None or (isinstance(w, float) and pd.isna(w))) else w
                        for k, w in zip(e_df["schluessel"], e_df["wert"])]
        e_df = e_df[e_df["wert"].notna()]
        daten = {**daten, "einstellungen": e_df}
    with connect() as con:
        con.execute("DELETE FROM bookings")
        for t in reversed(BACKUP_TABELLEN):
            con.execute(f"DELETE FROM {t}")
        for t in BACKUP_TABELLEN:
            df = daten.get(t)
            if df is None or df.empty:
                n[t] = 0
                continue
            cols = [c for c in df.columns if c in set(_spalten(con, t))]
            sql = f"INSERT INTO {t}({','.join(cols)}) VALUES({','.join('?' * len(cols))})"
            con.executemany(sql, [tuple(wert(v) for v in r) for r in df[cols].itertuples(index=False)])
            n[t] = len(df)
            if con.pg and "id" in cols:  # Zähler für neue IDs hinter die höchste ID setzen
                con.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                            f"(SELECT COALESCE(MAX(id), 0) + 1 FROM {t}), false)")
    return n


# ---------------------------------------------------------------- Spielregeln & Montagsrunde
def spielregeln() -> pd.DataFrame:
    return _df("SELECT id, text FROM spielregeln ORDER BY sort, id")


def add_spielregel(text: str, user: str) -> None:
    with connect() as con:
        n = con.execute("SELECT COALESCE(MAX(sort), 0) + 1 AS n FROM spielregeln").fetchone()["n"]
        con.execute("INSERT INTO spielregeln(text, sort, updated_by, updated_at) VALUES(?,?,?,?)",
                    (text.strip(), n, user, _now()))


def delete_spielregel(rid: int) -> None:
    with connect() as con:
        con.execute("DELETE FROM spielregeln WHERE id=?", (int(rid),))


def montagsthemen(offen: bool = True) -> pd.DataFrame:
    return _df("SELECT * FROM montagsthemen WHERE erledigt=? ORDER BY erstellt DESC" if offen else
               "SELECT * FROM montagsthemen WHERE erledigt=? ORDER BY erledigt_am DESC", (0 if offen else 1,))


def add_montagsthema(text: str, user: str) -> None:
    with connect() as con:
        con.execute("INSERT INTO montagsthemen(text, von, erstellt) VALUES(?,?,?)", (text.strip(), user, _now()))


def erledige_montagsthema(tid: int, erledigt: bool = True) -> None:
    with connect() as con:
        con.execute("UPDATE montagsthemen SET erledigt=?, erledigt_am=? WHERE id=?",
                    (1 if erledigt else 0, _now() if erledigt else None, int(tid)))


def delete_montagsthema(tid: int) -> None:
    with connect() as con:
        con.execute("DELETE FROM montagsthemen WHERE id=?", (int(tid),))


def delete_slots(consultant_id: int, items: list[tuple[dt.date, str]]) -> int:
    """Einzelne Einträge löschen: (tag, slot) mit slot = 'p{project_id}' oder Art (Urlaub, Intern ...)."""
    with connect() as con:
        n = 0
        for d, slot in items:
            n += con.execute("DELETE FROM entries WHERE consultant_id = ? AND tag = ? AND slot = ?",
                             (int(consultant_id), d.isoformat(), slot)).rowcount
        return n


def clear_days(consultant_id: int, days: list[dt.date]) -> int:
    with connect() as con:
        n = 0
        for d in days:
            n += con.execute("DELETE FROM entries WHERE consultant_id = ? AND tag = ?",
                             (int(consultant_id), d.isoformat())).rowcount
        return n


def delete_project_days(consultant_id: int, project_id: int | None, start: dt.date, end: dt.date) -> int:
    """Löscht Einträge eines Mitarbeiters im Zeitraum; mit project_id nur die Tage dieses Projekts."""
    sql = "DELETE FROM entries WHERE consultant_id = ? AND tag BETWEEN ? AND ?"
    params = [int(consultant_id), start.isoformat(), end.isoformat()]
    if project_id is not None:
        sql += " AND project_id = ?"
        params.append(int(project_id))
    with connect() as con:
        return con.execute(sql, params).rowcount


def clear_range(consultant_ids, start: dt.date, end: dt.date) -> int:
    with connect() as con:
        n = 0
        for c in consultant_ids:
            n += con.execute("DELETE FROM entries WHERE consultant_id = ? AND tag BETWEEN ? AND ?",
                             (int(c), start.isoformat(), end.isoformat())).rowcount
        return n


def set_members(project_id: int, rows: list[tuple[int, float]]) -> None:
    """Team und Budget (Beratertage) eines Projekts komplett setzen."""
    with connect() as con:
        con.execute("DELETE FROM project_members WHERE project_id = ?", (int(project_id),))
        con.executemany("INSERT INTO project_members(project_id, consultant_id, budget_tage) VALUES(?,?,?)",
                        [(int(project_id), int(c), float(b or 0)) for c, b in rows])


def add_member(project_id: int, consultant_id: int) -> None:
    with connect() as con:
        con.execute("INSERT INTO project_members(project_id, consultant_id, budget_tage) VALUES(?,?,0) "
                    "ON CONFLICT(project_id, consultant_id) DO NOTHING", (int(project_id), int(consultant_id)))


# ---------------------------------------------------------------- Kundenerkennung & Logos
_RECHTSFORMEN = r"\b(gmbh|ag|se|kg|kgaa|co|mbh|holding|group|gruppe|international|deutschland)\b"
_UML = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def _norm(s: str) -> str:
    s = (s or "").lower().translate(_UML)
    s = re.sub(_RECHTSFORMEN, " ", s)
    return re.sub(r"[^a-z0-9]", "", s)


def match_client(name: str, cutoff: float = 0.8):
    """Erkennt bestehende Kunden trotz Tippfehlern, Rechtsform oder Alias.
    Rückgabe: Zeile (pd.Series) oder None."""
    df = clients(active_only=False)
    n = _norm(name)
    if not n or df.empty:
        return None
    keys: dict[str, int] = {}
    for r in df.itertuples():
        for k in [r.name] + [a for a in (r.aliases or "").split(",") if a.strip()]:
            keys[_norm(k)] = r.id
    hit = keys.get(n)
    if hit is None and len(n) >= 4:
        hit = next((cid for k, cid in keys.items() if len(k) >= 4 and (n in k or k in n)), None)
    if hit is None:
        m = difflib.get_close_matches(n, list(keys), n=1, cutoff=cutoff)
        hit = keys[m[0]] if m else None
    return None if hit is None else df[df["id"] == hit].iloc[0]


def guess_domain(name: str) -> str:
    return f"{_norm(name)}.de" if _norm(name) else ""


def initials_svg(name: str, bg: str = "#6688BB") -> str:
    words = re.findall(r"[A-Za-zÄÖÜäöü0-9]+", name or "?")
    ini = "".join(w[0] for w in words[:2]).upper() or "?"
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'>"
           f"<rect width='64' height='64' rx='12' fill='{bg}'/>"
           f"<text x='50%' y='54%' dominant-baseline='middle' text-anchor='middle' "
           f"font-family='Calibri,Arial' font-size='26' font-weight='700' fill='#fff'>{ini}</text></svg>")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def logo_src(name: str, domain: str | None, logo: str | None, token: str | None = None) -> str:
    """Priorität: hochgeladenes Logo > logo.dev (Token) > Favicon-Dienst > Initialen."""
    if isinstance(logo, str) and logo:
        return logo
    if isinstance(domain, str) and domain.strip():
        d = domain.strip().replace("https://", "").replace("http://", "").strip("/")
        if token:
            return f"https://img.logo.dev/{d}?token={token}&size=64&format=png"
        return f"https://www.google.com/s2/favicons?domain={d}&sz=64"
    return initials_svg(name)


def create_client(name: str, domain: str | None = None, aliases: str = "") -> int:
    with connect() as con:
        return con.insert_id("INSERT INTO clients(name, domain, aliases) VALUES(?,?,?)",
                             (name.strip(), (domain or guess_domain(name)).strip(), (aliases or "").strip()))


def ensure_project(client_id: int, name: str) -> int:
    name = (name or "Projekt").strip()
    with connect() as con:
        row = con.execute("SELECT id FROM projects WHERE client_id=? AND name=?", (client_id, name)).fetchone()
        if row:
            return row["id"]
        return con.insert_id("INSERT INTO projects(client_id, name) VALUES(?,?)", (client_id, name))


def _pnorm(s: str) -> list[str]:
    """Personennamen normalisieren: Kleinschrift, Umlaute, Satzzeichen weg, Reihenfolge egal."""
    s = s if isinstance(s, str) else ""
    s = s.lower().translate(_UML).replace(",", " ")
    return sorted(t for t in re.split(r"[^a-z0-9]+", s) if t)


def find_consultant(text: str):
    """Findet einen aktiven Mitarbeiter über 'Vorname Nachname', 'Nachname, Vorname' oder Kürzel."""
    q = _pnorm(text)
    if not q:
        return None
    for r in consultants().to_dict("records"):
        if q == _pnorm(r.get("name")) or q == _pnorm(r.get("vollname")):
            return r
    return None


def suggest_kuerzel(vollname: str) -> str:
    """Muster: 1. Buchstabe Vorname + 2 Buchstaben Nachname (z. B. Max Mustermann = mmu)."""
    t = [x for x in re.split(r"[^a-z]+", (vollname or "").lower().translate(_UML)) if x]
    base = (t[0][0] + t[-1][:2]) if len(t) >= 2 else (t[0][:3] if t else "neu")
    taken = {str(x).lower() for x in consultants(active_only=False)["name"]}
    k, i = base, 2
    while k in taken:
        k, i = f"{base}{i}", i + 1
    return k


def create_consultant(name: str, vollname: str = "", rolle: str = "",
                      tagessatz: float | None = None) -> tuple[int, bool]:
    """Legt einen Mitarbeiter an oder reaktiviert ihn. Rückgabe: (id, neu_angelegt)."""
    name = name.strip()
    ts = float(tagessatz) if tagessatz else None
    with connect() as con:
        row = con.execute("SELECT id FROM consultants WHERE LOWER(name)=LOWER(?)", (name,)).fetchone()
        if row:
            con.execute("UPDATE consultants SET aktiv=1, vollname=COALESCE(NULLIF(?, ''), vollname), "
                        "rolle=COALESCE(NULLIF(?, ''), rolle), tagessatz=COALESCE(?, tagessatz) WHERE id=?",
                        (vollname, rolle, ts, row["id"]))
            return row["id"], False
        nxt = con.execute("SELECT COALESCE(MAX(sort), -1) + 1 AS n FROM consultants").fetchone()["n"]
        return con.insert_id("INSERT INTO consultants(name, vollname, rolle, tagessatz, sort) VALUES(?,?,?,?,?)",
                             (name, vollname or None, rolle or None, ts, nxt)), True


def update_project_meta(project_id: int, start: dt.date | None = None, ende: dt.date | None = None,
                        leiter_id: int | None = None, aktiv: bool | None = None) -> None:
    sets, params = [], []
    for col, v in (("start", start), ("ende", ende)):
        if v is not None:
            sets.append(f"{col}=?"); params.append(v.isoformat())
    if leiter_id is not None:
        sets.append("leiter_id=?"); params.append(int(leiter_id))
    if aktiv is not None:
        sets.append("aktiv=?"); params.append(1 if aktiv else 0)
    if sets:
        with connect() as con:
            con.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id=?", params + [int(project_id)])


def reset_planning() -> None:
    """Löscht alle Buchungen, Projekte und Kunden. Das Team bleibt erhalten."""
    with connect() as con:
        for t in ("val", "val_sonst", "entries", "bookings", "project_members", "projects", "clients"):
            con.execute(f"DELETE FROM {t}")


def set_logo(client_id: int, data_uri: str | None) -> None:
    with connect() as con:
        con.execute("UPDATE clients SET logo=? WHERE id=?", (data_uri, client_id))


# ---------------------------------------------------------------- Stammdaten speichern
def _isnew(v) -> bool:
    return v is None or (isinstance(v, float) and pd.isna(v))


def save_table(table: str, cols: list[str], edited: pd.DataFrame, original: pd.DataFrame) -> None:
    """Upsert geänderter Zeilen, entfernte Zeilen werden deaktiviert (Soft Delete)."""
    def val(v):
        if isinstance(v, (dt.date, dt.datetime)):
            return v.isoformat()[:10]
        if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NaT:
            return None
        return v.item() if hasattr(v, "item") else v

    with connect() as con:
        for _, r in edited.iterrows():
            values = [val(r.get(c)) for c in cols]
            if _isnew(r.get("id")):
                if not values[0]:
                    continue
                con.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})", values)
            else:
                sets = ",".join(f"{c}=?" for c in cols)
                con.execute(f"UPDATE {table} SET {sets} WHERE id=?", values + [int(r['id'])])
        removed = set(original["id"].dropna().astype(int)) - set(edited["id"].dropna().astype(int))
        for rid in removed:
            con.execute(f"UPDATE {table} SET aktiv=0 WHERE id=?", (rid,))


# ---------------------------------------------------------------- Demo-Daten
def seed_demo(team_kuerzel: list[str] | None = None) -> None:
    today = dt.date.today()
    team = [("Max", "", "Senior Consultant"), ("Anna", "", "Projektleiterin"),
            ("Ben", "", "Consultant"), ("Clara", "", "Senior Consultant"),
            ("David", "", "Consultant"), ("Eva", "", "Projektleiterin"),
            ("Felix", "", "Consultant"), ("Hannah", "", "Senior Consultant"),
            ("Jonas", "", "Consultant"), ("Lena", "", "Consultant")]
    # Fiktive Demo-Kunden (keine echten Mandanten)
    kunden = [("Alpenwerk Maschinenbau", "", "Alpenwerk", "S&OP Einführung"),
              ("Isartal Chemie", "", "ITC", "Footprint Analyse"),
              ("Brennerhof Möbel", "", "BHM", "Baukasten Portfolio"),
              ("Donaumetall", "", "DM", "Szenarien Produktion"),
              ("Nordstern Logistik", "", "", "Lageroptimierung"),
              ("Bergmann Medizintechnik", "", "BMT", "OpEx Programm"),
              ("Kessler Antriebe", "", "", "Supply Chain")]
    if team_kuerzel:
        team = [(k, "", "") for k in team_kuerzel]
    rng = random.Random(42)
    with connect() as con:
        for i, (n, v, r) in enumerate(team):
            con.execute("INSERT INTO consultants(name,vollname,rolle,sort) VALUES(?,?,?,?)",
                        (n, v or None, r or None, i))
        pids = []
        for name, dom, ali, proj in kunden:
            cid = con.insert_id("INSERT INTO clients(name,domain,aliases) VALUES(?,?,?)", (name, dom, ali))
            pids.append(con.insert_id("INSERT INTO projects(client_id,name) VALUES(?,?)", (cid, proj)))
        cons = [r["id"] for r in con.execute("SELECT id FROM consultants ORDER BY id").fetchall()]

    start = logic.monday(today) - dt.timedelta(weeks=8)
    end = logic.month_end(today, 5)
    days = logic.workdays(start, end)
    rows = []
    for cid in cons:
        cur = start
        while cur < end:
            # Pipeline wird nach hinten dünner: realistische Kapazitätslücke ab ca. 8 Wochen
            if cur > today + dt.timedelta(weeks=8) and rng.random() < 0.45:
                cur += dt.timedelta(weeks=rng.randint(2, 5))
                continue
            pid = rng.choice(pids)
            stop = cur + dt.timedelta(weeks=rng.randint(4, 10))
            for d in (x for x in days if cur <= x < stop):
                if d.weekday() <= 3:
                    art = "On-Site" if rng.random() > 0.1 else "Off-Site"
                    if rng.random() < 0.12:  # geteilter Tag: 4 h hier, 4 h anderes Projekt remote
                        rows.append((cid, d, art, pid, 4.0))
                        rows.append((cid, d, "Off-Site", rng.choice([p for p in pids if p != pid]), 4.0))
                    else:
                        rows.append((cid, d, art, pid, 8.0))
                else:
                    art = rng.choice(["Off-Site", "Intern", "Off-Site", "Akquise"])
                    rows.append((cid, d, art, pid if art in logic.PROJEKT_ARTEN else None, 8.0))
            cur = stop
        urlaub = logic.monday(today) + dt.timedelta(weeks=rng.randint(1, 14))
        for d in (x for x in days if urlaub <= x < urlaub + dt.timedelta(days=5)):
            rows = [r for r in rows if not (r[0] == cid and r[1] == d)]
            rows.append((cid, d, "Urlaub", None, 8.0))
    upsert_entries(rows, "Demo")

    with connect() as con:
        for pid in pids:
            row = con.execute("SELECT MIN(tag) AS s, MAX(tag) AS e FROM entries WHERE project_id=?", (pid,)).fetchone()
            per = con.execute("""SELECT consultant_id AS cid, SUM(stunden) AS h FROM entries
                                 WHERE project_id=? GROUP BY consultant_id ORDER BY SUM(stunden) DESC""",
                              (pid,)).fetchall()
            for i, r in enumerate(per):
                budget = round(r["h"] / 8 * rng.uniform(0.85, 1.25) * 2) / 2
                con.execute("INSERT INTO project_members(project_id, consultant_id, budget_tage) VALUES(?,?,?)",
                            (pid, r["cid"], budget))
            con.execute("UPDATE projects SET start=?, ende=?, leiter_id=? WHERE id=?",
                        (row["s"], row["e"], per[0]["cid"] if per else None, pid))

