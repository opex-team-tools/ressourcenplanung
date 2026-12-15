"""Ressourcenplanung | Operations Team
Start: streamlit run app.py
"""
from __future__ import annotations

import base64
import datetime as dt
import hmac
import html
import io
import os
import re
import time

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import streamlit.components.v1 as components

import db
import export
import logic

import importlib  # noqa: E402

# Streamlit hält beim Aktualisieren über GitHub alte Module im Speicher: dann gezielt neu laden
if getattr(db, "DB_STAND", None) != "v104":
    db = importlib.reload(db)
if getattr(logic, "LOGIC_STAND", None) != "v92":
    logic = importlib.reload(logic)
if getattr(export, "EXPORT_STAND", None) != "v102":
    export = importlib.reload(export)

st.set_page_config(page_title="Ressourcenplanung", page_icon="📅", layout="wide")

BASE = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(BASE, "assets", "wp_logo.png")

# Farbcode (Corporate Design)
WP = dict(navy="#000055", mid="#6688BB", light="#BBCCEE", lilac="#E4E4F6",
          grey="#999999", lgrey="#D2D2D2", xlgrey="#EBEBEB", dark="#00295F", alert="#B3261E")
SERIES = ["#000055", "#6688BB", "#BBCCEE", "#999999", "#00295F", "#63686A",
          "#D2D2D2", "#8FA6CF", "#4D4D8F", "#B8B8B8"]
FONT = "Calibri, Carlito, 'Segoe UI', Arial, sans-serif"


def secret(section: str, key: str, default=None):
    try:
        return st.secrets[section][key]
    except Exception:
        return default


ZIEL = float(secret("app", "zielauslastung", 0.80))
LOGO_TOKEN = secret("app", "logo_dev_token", None) or None
# Markenname nur in den Secrets, nicht im (ggf. öffentlichen) Code
MARKE = secret("app", "marke", "Ressourcenplanung")
EXPORT_TITEL = secret("app", "export_titel", "AUSLASTUNG")


def _list_secret(section: str, key: str) -> list[str]:
    v = secret(section, key, None)
    if isinstance(v, str):
        v = [v]
    return [str(x).strip() for x in (v or []) if str(x).strip()]


TEAM_PW = secret("auth", "team_passwort", None)
SELBSTREG = str(secret("auth", "selbstregistrierung", "false")).lower() in ("1", "true", "ja", "yes")
ADMINS = {a.lower() for a in _list_secret("auth", "admins")}
# Zusätzlich berechtigt, VAL für alle zu buchen (Kürzel, in den Secrets unter [auth] val_alle)
VAL_ALLE = {a.lower() for a in _list_secret("auth", "val_alle")}
TEAM_SEED = _list_secret("app", "team")
ROLLEN = ["Managing Partner", "Partner", "Mitglied der Geschäftsleitung", "Senior Manager", "Manager",
          "Senior Consultant", "Consultant", "Werkstudent/in", "Praktikant/in"]


def is_admin() -> bool:
    """Ohne konfigurierte Admins (Demo) darf jeder alles."""
    if not ADMINS:
        return True
    return str(st.session_state.get("user", "")).lower() in ADMINS


def _s(v) -> str:
    return "" if v is None or (not isinstance(v, str) and pd.isna(v)) else str(v)


@st.cache_data(ttl=7 * 24 * 3600, show_spinner=False)
def _fetch_logo(url: str, name: str) -> str:
    """Logo serverseitig laden und als Data URI cachen (schnell, kein Tracking pro Aufruf).
    Fallback: Initialen-Badge im Mittelblau."""
    if url.startswith("data:"):
        return url
    try:
        import urllib.request
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=4) as r:
            data = r.read()
            mime = r.headers.get_content_type() or "image/png"
        if len(data) < 200 or not mime.startswith("image/"):
            raise ValueError("kein brauchbares Logo")
        return f"data:{mime};base64,{base64.b64encode(data).decode()}"
    except Exception:
        return db.initials_svg(name)


def logo(name, domain, logo_blob) -> str:
    return _fetch_logo(db.logo_src(name, domain, logo_blob, LOGO_TOKEN), name)


def _db_stand() -> str:
    """Fingerabdruck von db.py: ändert sich die Datei (neue Tabellen, Umbenennungen), läuft die Einrichtung neu,
    auch ohne Neustart der App."""
    import hashlib
    try:
        with open(db.__file__, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except Exception:
        return "0"


@st.cache_resource(show_spinner="Datenbank wird vorbereitet ...")
def init_once(stand: str = "") -> bool:
    """Schema, Umbenennungen und ggf. Demo-Daten einmal je Serverprozess und Stand von db.py."""
    db.init_db(team=TEAM_SEED or None)
    return True


def heute() -> dt.date:
    return dt.date.today()


# ====================================================================== Styling
if not hasattr(db, "_upsert_orig"):
    db._upsert_orig = db.upsert_entries  # Original einmalig merken (app.py läuft bei jedem Rerun neu)


def _upsert_mit_hinweis(rows: list[tuple], user: str) -> int:
    """Wie db.upsert_entries, meldet aber, wenn Tage nach einem Austritt verworfen wurden."""
    n = db._upsert_orig(rows, user)
    if db.GESPERRT:
        st.toast(f"{db.GESPERRT} {'Tag liegt' if db.GESPERRT == 1 else 'Tage liegen'} nach dem Austritt "
                 "und wurden nicht gespeichert.", icon="⛔")
    return n


db.upsert_entries = _upsert_mit_hinweis


# Dezentes Symbol für gekündigte Mitarbeiter (Pfeil aus der Tür, grau)
ICON_AUS = ("<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.2' stroke-linecap='round' "
            "stroke-linejoin='round'><path d='M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4'/><path d='M16 17l5-5-5-5'/>"
            "<path d='M21 12H9'/></svg>")


ICON_EIN = ("<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.2' stroke-linecap='round' "
            "stroke-linejoin='round'><path d='M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4'/><path d='M10 17l5-5-5-5'/>"
            "<path d='M15 12H3'/></svg>")


def _datum(r, sp: str):
    a = r.get(sp) if hasattr(r, "get") else getattr(r, sp, None)
    return a if a is not None and pd.notna(a) else None


def im_team(cons: pd.DataFrame, ab: dt.date) -> pd.DataFrame:
    """Nur Mitarbeiter, die am Stichtag noch da sind (kein Austritt oder Austritt ab Stichtag)."""
    if cons.empty or "austritt" not in cons:
        return cons
    return cons[[a is None or pd.isna(a) or a >= ab for a in cons["austritt"]]].reset_index(drop=True)


def austritt_txt(r) -> str:
    a = r.get("austritt") if hasattr(r, "get") else getattr(r, "austritt", None)
    return f"Austritt {a:%d.%m.%Y}" if a is not None and pd.notna(a) else ""


def inject_css() -> None:
    st.markdown(f"""
<style>
html, body, [class*="css"], .stMarkdown, .stDataFrame {{ font-family: {FONT}; }}
h1, h2, h3, h4 {{ color: {WP['navy']}; font-family: {FONT}; }}
.wp-title {{ font-size: 1.55rem; color: {WP['navy']}; margin: 0 0 .15rem 0; }}
.wp-title b {{ font-weight: 700; }}
.wp-line {{ border: 0; border-top: 2px solid {WP['navy']}; margin: .2rem 0 1rem 0; }}
.wp-sub {{ font-style: italic; color: {WP['mid']}; border-bottom: 1px solid {WP['mid']};
          padding-bottom: 2px; margin: 1.2rem 0 .6rem 0; font-size: 1.05rem; }}
.wp-wordmark {{ font-family: 'Goudy Old Style', Garamond, Georgia, serif; color: {WP['navy']};
               font-size: 1.25rem; line-height: 1.15; padding: .2rem 0 .8rem 0; }}
.wp-wordmark small {{ display:block; font-family:{FONT}; font-size:.75rem; color:{WP['mid']};
                     letter-spacing:.06em; text-transform:uppercase; margin-top:.25rem; }}
div[data-testid="stMetric"] {{ background: #F5F6FB; border-left: 4px solid {WP['navy']};
                               padding: .6rem .9rem; border-radius: 2px; }}
div[data-testid="stMetricLabel"] p {{ color: {WP['mid']}; font-size: .85rem; }}
div[data-testid="stMetricValue"] {{ color: {WP['navy']}; }}

table.wpm {{ width: 100%; border-collapse: separate; border-spacing: 4px; table-layout: fixed; }}
table.wpm th {{ color: {WP['navy']}; font-weight: 600; font-size: .85rem; text-align: center;
               padding: 4px 2px; border-bottom: 2px solid {WP['navy']}; }}
table.wpm th.today {{ background: {WP['navy']}; color: #fff; border-radius: 3px 3px 0 0; }}
table.wpm th.name, table.wpm td.name {{ text-align: left; width: 13%; }}
table.wpm th.util, table.wpm td.util {{ width: 11%; }}
table.wpm td {{ height: 62px; vertical-align: middle; text-align: center; border-radius: 4px;
               font-size: .78rem; color: {WP['navy']}; padding: 3px; overflow: hidden; }}
table.wpm td.name {{ font-weight: 600; font-size: .92rem; background: transparent; }}
table.wpm td.name span {{ display:block; font-weight:400; font-size:.72rem; color:{WP['grey']}; }}
td.c-onsite {{ background: {WP['lilac']}; border: 1px solid {WP['light']}; }}
td.c-remote {{ background: #FFFFFF; border: 1px dashed {WP['mid']}; }}
td.c-intern {{ background: {WP['xlgrey']}; color: #555 !important; }}
td.c-absent {{ background: repeating-linear-gradient(45deg,#F2F2F2,#F2F2F2 6px,#E6E6E6 6px,#E6E6E6 12px);
              color: {WP['grey']} !important; }}
td.c-free {{ background: #FFFFFF; border: 1px solid {WP['xlgrey']}; color: {WP['lgrey']} !important; }}
td.c-hol {{ background: {WP['xlgrey']}; color: {WP['grey']} !important; font-style: italic; }}
td.today-col {{ box-shadow: inset 0 0 0 2px {WP['navy']}; }}
td img.lg {{ height: 26px; max-width: 70%; object-fit: contain; display:block; margin: 0 auto 2px auto; }}
td .cl {{ display:block; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
td .pj {{ display:block; font-size:.68rem; color:{WP['mid']}; white-space:nowrap; overflow:hidden;
         text-overflow:ellipsis; }}
.ubar {{ background:{WP['xlgrey']}; height: 8px; border-radius: 4px; overflow:hidden; margin-top:4px; }}
.ubar > div {{ height: 100%; background:{WP['navy']}; }}
.legend span {{ display:inline-block; padding: 2px 10px; margin-right: 8px; border-radius: 3px;
               font-size: .78rem; color:{WP['navy']}; }}
</style>""", unsafe_allow_html=True)


def header(titel: str, kernsatz: str) -> None:
    st.markdown(f"<div class='wp-title'><b>{html.escape(titel)}</b> | {html.escape(kernsatz)}</div>"
                f"<hr class='wp-line'>", unsafe_allow_html=True)


def sub(text: str) -> None:
    st.markdown(f"<div class='wp-sub'>{html.escape(text)}</div>", unsafe_allow_html=True)


def branding() -> None:
    if os.path.exists(LOGO_PATH):
        st.logo(LOGO_PATH, size="large")
    else:
        st.sidebar.markdown(f"<div class='wp-wordmark'>{html.escape(MARKE)}"
                            "<small>Ressourcenplanung Operations</small></div>", unsafe_allow_html=True)


def plotly_layout(fig: go.Figure, height: int = 380, pct: bool = False) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=10, r=10, t=30, b=10), plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF", font=dict(family=FONT, color=WP["navy"], size=13),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
        hoverlabel=dict(font_family=FONT))
    fig.update_xaxes(showgrid=False, linecolor=WP["lgrey"])
    fig.update_yaxes(gridcolor=WP["xlgrey"], zeroline=False)
    if pct:
        fig.update_yaxes(tickformat=".0%")
    return fig


def fmt_pct(v) -> str:
    return "n/a" if v is None or pd.isna(v) else f"{v:.0%}"


# ====================================================================== Login
def users() -> dict:
    try:
        return dict(st.secrets["users"])
    except Exception:
        return {}


def login_gate() -> bool:
    if st.session_state.get("user"):
        return True
    # Vor der Anmeldung keine Seitenleiste und keine Hinweise auf Team oder Inhalt
    st.markdown("<style>[data-testid=stSidebar],[data-testid=stSidebarCollapsedControl]{display:none}</style>",
                unsafe_allow_html=True)
    header("Ressourcenplanung", "Anmeldung")
    names = db.consultants()["name"].tolist()
    if TEAM_PW:
        with st.form("login"):
            vn = st.text_input("Vor- und Nachname", placeholder="z. B. Max Mustermann")
            pw = st.text_input("Team-Passwort", type="password")
            if st.form_submit_button("Anmelden", type="primary"):
                ok = bool(vn.strip()) and hmac.compare_digest(str(TEAM_PW), pw)
                person = db.find_consultant(vn) if ok else None
                if ok and person is None and SELBSTREG and len(vn.split()) >= 2:
                    kz = db.suggest_kuerzel(vn)
                    db.create_consultant(kz, vn.strip())
                    person = db.find_consultant(vn)
                if person is not None:
                    st.session_state.user = person["name"]
                    st.session_state.user_label = _s(person.get("vollname")) or person["name"]
                    st.rerun()
                time.sleep(1.5)  # bremst Durchprobieren
                if ok:
                    st.error("Name nicht im Team gefunden. Bitte Schreibweise prüfen oder den Admin bitten, "
                             "dich anzulegen.")
                else:
                    st.error("Name oder Passwort falsch.")
        return False
    u = users()
    if not u:
        st.info("Demo-Modus: kein Passwort in den Secrets hinterlegt. Name wählen genügt.")
        name = st.selectbox("Wer bist du?", names, index=None)
        if st.button("Weiter", type="primary", disabled=not name):
            st.session_state.user = name
            st.rerun()
        return False
    with st.form("login"):
        eingabe = st.text_input("Benutzername")
        pw = st.text_input("Passwort", type="password")
        if st.form_submit_button("Anmelden", type="primary"):
            # Groß/Kleinschreibung und Leerzeichen beim Benutzernamen egal
            name = next((k for k in u if k.strip().lower() == eingabe.strip().lower()), None)
            kz, soll = login_eintrag(name, u.get(name)) if name else (None, None)
            if kz and soll is not None and hmac.compare_digest(str(soll), pw):
                st.session_state.user = kz
                st.session_state.login_name = name
                st.rerun()
            time.sleep(1.5)
            st.error("Benutzername oder Passwort falsch.")
    return False


def login_eintrag(name: str, wert) -> tuple[str | None, str | None]:
    """Secrets [users]: entweder  kürzel = "passwort"  (alt)  oder
    "vorname.nachname" = { kuerzel = "abc", passwort = "..." }  (neu, eigener Login je Person)."""
    if hasattr(wert, "get") and not isinstance(wert, str):
        return str(wert.get("kuerzel") or name).strip(), wert.get("passwort")
    return name, wert


# ====================================================================== Gemeinsame Bausteine
SONST = ["Urlaub", "Intern", "Akquise", "Krank"]
ORT_ICON = {"On-Site": "🏢", "Off-Site": "🏠"}
ART_ICON = {"Urlaub": "🌴", "Intern": "🏛️", "Akquise": "🎯", "Krank": "🤒", "Elternzeit": "👶", "Sabbatical": "⛵",
            "Löschen": "🧽"}
H = logic.TAG_H


def extra_css() -> None:
    st.markdown(f"""
<style>
.dh {{ display:flex; justify-content:space-between; align-items:center; font-weight:700; color:{WP['navy']};
      font-size:.88rem; margin-bottom:4px; }}
.dh.today > span:first-child {{ background:{WP['navy']}; color:#fff; padding:1px 7px; border-radius:4px; }}
.hb {{ font-size:.72rem; padding:1px 7px; border-radius:10px; font-weight:600; white-space:nowrap; }}
.hb.ok {{ background:{WP['lilac']}; color:{WP['navy']}; }}
.hb.low {{ background:#F2F2F2; color:{WP['grey']}; }}
.hb.over {{ background:#FBE3E1; color:{WP['alert']}; }}
.ent2 {{ display:flex; gap:6px; align-items:center; font-size:.76rem; line-height:1.2; color:{WP['navy']};
        padding:4px 5px; border-radius:4px; overflow:hidden; }}
.ent2 > div {{ overflow:hidden; min-width:0; }}
.ent2 b, .ent2 small, .ent2 i {{ display:block; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.ent2 small {{ color:{WP['navy']}; font-size:.72rem; }}
.ent2 i {{ color:{WP['mid']}; font-size:.68rem; font-style:normal; }}
.ent2 img {{ height:20px; width:20px; object-fit:contain; flex:0 0 20px; }}
.ent2.onsite {{ background:{WP['lilac']}; border-left:4px solid {WP['navy']}; }}
.ent2.remote {{ background:#FFFFFF; border:1px dashed {WP['mid']}; border-left:4px dashed {WP['mid']}; }}
.ent2.intern {{ background:{WP['xlgrey']}; }}
.ent2.absent {{ background:repeating-linear-gradient(45deg,#F4F4F4,#F4F4F4 6px,#EAEAEA 6px,#EAEAEA 12px); color:#777; }}
.brush {{ background:{WP['lilac']}; border:1px solid {WP['light']}; border-radius:6px; padding:8px 12px;
         color:{WP['navy']}; margin:4px 0 8px 0; }}
.brush b {{ font-size:1.02rem; }}
.wk {{ color:{WP['mid']}; font-size:.85rem; }}
.kpis {{ display:flex; gap:22px; flex-wrap:wrap; }}
.ppcs {{ display:grid; grid-template-columns:repeat(5, minmax(0,1fr)); gap:10px; margin:.35rem 0 .9rem; }}
.ppc {{ border:1px solid {WP['light']}; border-radius:8px; padding:10px 14px; background:#fff; min-width:0; }}
.ppc span {{ display:block; font-size:.68rem; letter-spacing:.05em; text-transform:uppercase; color:{WP['mid']}; }}
.ppc b {{ display:block; font-size:1.15rem; color:{WP['navy']}; line-height:1.3; white-space:nowrap; overflow:hidden;
         text-overflow:ellipsis; }}
.ppc b.rot {{ color:{WP['alert']}; }}
.ppc small {{ display:block; font-size:.74rem; color:#666; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
.pp-intro {{ font-size:.84rem; color:#555; margin:.5rem 0 .7rem; }}
@media (max-width: 900px) {{ .ppcs {{ grid-template-columns:repeat(2, minmax(0,1fr)); }} }}
.kpis div b {{ display:block; font-size:1.3rem; color:{WP['navy']}; line-height:1.1; }}
.kpis div span {{ font-size:.74rem; color:{WP['mid']}; }}
.kpis div b.neg {{ color:{WP['alert']}; }}
.bar {{ height:9px; background:{WP['xlgrey']}; border-radius:5px; overflow:hidden; display:flex; margin-top:8px; }}
.bar .g {{ background:{WP['navy']}; }} .bar .p {{ background:{WP['mid']}; }} .bar .o {{ background:{WP['alert']}; }}
.bar .v {{ background:repeating-linear-gradient(45deg,{WP['light']},{WP['light']} 4px,#fff 4px,#fff 7px); }}
.ptitle b {{ font-size:1.05rem; color:{WP['navy']}; }} .ptitle span {{ color:{WP['mid']}; font-size:.85rem; }}
td .ent {{ display:flex; align-items:center; justify-content:center; gap:4px; font-size:.7rem; white-space:nowrap;
          overflow:hidden; text-overflow:ellipsis; line-height:1.25; }}
td .ent img {{ height:16px; width:16px; object-fit:contain; }}
td.over {{ box-shadow: inset 0 0 0 2px {WP['alert']} !important; }}
.legend2 span {{ display:inline-block; padding:2px 10px; margin-right:8px; border-radius:3px; font-size:.78rem;
               color:{WP['navy']}; }}
/* Mein Bereich: Projektkarten */
.pc-h {{ display:flex; gap:10px; align-items:center; }}
.pc-h img {{ width:42px; height:42px; object-fit:contain; flex:0 0 42px; }}
.pc-h > div {{ min-width:0; flex:1; }}
.pc-h b {{ display:block; font-size:1.02rem; color:{WP['navy']}; white-space:nowrap; overflow:hidden;
          text-overflow:ellipsis; }}
.pc-h span {{ display:block; font-size:.78rem; color:{WP['mid']}; white-space:nowrap; overflow:hidden;
             text-overflow:ellipsis; min-height:1.1em; }}
.ort {{ font-style:normal; font-size:.72rem; padding:2px 9px; border-radius:10px; white-space:nowrap;
       color:{WP['navy']}; font-weight:600; }}
.ort.onsite {{ background:{WP['lilac']}; }} .ort.remote {{ border:1px dashed {WP['mid']}; }}
.ort.mixed {{ background:#F5F6FB; border:1px solid {WP['light']}; }}
.ort.none {{ background:#F2F2F2; color:{WP['grey']}; font-weight:400; }}
.pc-n {{ display:flex; gap:14px; flex-wrap:wrap; font-size:.74rem; color:{WP['mid']}; margin-top:7px;
        align-items:baseline; }}
.pc-n b {{ color:{WP['navy']}; font-size:1rem; }} .pc-n b.neg {{ color:{WP['alert']}; }}
.pc-n .von {{ margin-left:auto; color:{WP['grey']}; }}
.pc-f {{ font-size:.75rem; color:{WP['grey']}; margin:5px 0 2px 0; }} .pc-f b {{ color:{WP['navy']}; }}
.pc-add {{ min-height:118px; display:flex; flex-direction:column; justify-content:center; gap:4px;
          color:{WP['mid']}; font-size:.8rem; }}
.pc-add > b {{ color:{WP['navy']}; font-size:1.02rem; }}
/* Akquise-Board */
.aq-col {{ display:flex; justify-content:space-between; align-items:center; background:#F5F6FB; padding:8px 12px;
          border-radius:4px; color:{WP['navy']}; margin-bottom:6px; }}
.aq-col b {{ font-size:1.02rem; }} .aq-col span {{ background:#fff; border-radius:10px; padding:0 9px; font-size:.8rem; }}
.aq-h {{ display:flex; gap:10px; align-items:center; }}
.aq-h img {{ width:36px; height:36px; object-fit:contain; flex:0 0 36px; }}
.aq-h b {{ display:block; color:{WP['navy']}; font-size:1rem; }}
.aq-h span {{ display:block; color:{WP['mid']}; font-size:.8rem; }}
.aq-n {{ display:flex; gap:14px; margin-top:8px; font-size:.74rem; color:{WP['mid']}; }}
.aq-n b {{ color:{WP['navy']}; font-size:.95rem; }}
.aq-w {{ height:6px; background:{WP['xlgrey']}; border-radius:3px; margin-top:8px; overflow:hidden; }}
.aq-w > div {{ height:100%; background:{WP['navy']}; }}
.aq-wl {{ font-size:.7rem; color:{WP['grey']}; margin-top:3px; }}
.aq-t {{ margin-top:8px; display:flex; flex-wrap:wrap; gap:4px; }}
.aq-t i {{ font-size:.72rem; color:{WP['grey']}; }}
.aq-p {{ background:{WP['lilac']}; color:{WP['navy']}; border-radius:10px; padding:1px 8px; font-size:.72rem;
        font-weight:600; }}
/* Team-Board */
.regel {{ border-left:3px solid {WP['navy']}; background:#F5F6FB; padding:7px 12px; border-radius:3px;
         color:{WP['navy']}; font-size:.95rem; }}
.mt-t {{ color:{WP['navy']}; font-size:.95rem; white-space:pre-wrap; }}
.mt-m {{ color:{WP['grey']}; font-size:.75rem; margin-top:2px; }}
/* Gesamtübersicht: Kurzfrist 3 Wochen */
.kfw {{ overflow-x:auto; }}
table.kf {{ width:100%; border-collapse:separate; border-spacing:2px; table-layout:fixed; min-width:980px; }}
table.kf th {{ font-size:.68rem; color:{WP['navy']}; font-weight:600; text-align:center; padding:2px 0;
              border-bottom:1px solid {WP['light']}; white-space:nowrap; overflow:hidden; }}
table.kf th.wk {{ background:{WP['navy']}; color:#fff; border-radius:3px; font-size:.72rem; border:0; }}
table.kf th.td {{ background:{WP['lilac']}; border-radius:3px; }}
table.kf th.nm, table.kf td.nm {{ width:96px; text-align:left; }}
table.kf td.nm b {{ font-size:.76rem; color:{WP['navy']}; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;
                   display:block; }}
table.kf td {{ height:40px; vertical-align:middle; text-align:center; border-radius:3px; padding:1px;
              background:#fff; border:1px solid {WP['xlgrey']}; overflow:hidden; }}
table.kf td.nm {{ border:0; background:transparent; }}
table.kf tr.grp td {{ height:auto; text-align:left; font-size:.72rem; font-weight:700; letter-spacing:.04em;
              text-transform:uppercase; background:{WP['lilac']}; border:0; border-radius:2px; padding:3px 8px; }}
table.kf.gross tr.grp td {{ height:auto; }}
table.kf td.fr {{ background:#fff; }}
table.kf td.ho {{ background:{WP['xlgrey']}; color:{WP['grey']}; font-size:.6rem; font-style:italic; }}
table.kf th.nm, table.kf td.nm {{ position:sticky; left:0; z-index:2; background:#fff !important; }}
table.kf td.weg {{ background:#F3F4F7; border-color:transparent; }}
table.kf tr.gek td.nm b {{ color:{WP['grey']}; font-weight:600; }}
table.kf .aus {{ display:inline-flex; align-items:center; gap:2px; margin-left:4px; vertical-align:middle;
  color:{WP['grey']}; font-size:.62rem; font-weight:400; }}
table.kf .aus svg {{ width:11px; height:11px; }}
table.kf td.td {{ box-shadow: inset 0 0 0 1.5px {WP['navy']}; }}
table.kf td.ov {{ box-shadow: inset 0 0 0 2px {WP['alert']}; }}
table.kf th.au, table.kf td.au {{ width:58px; font-size:.66rem; font-weight:700; border:0; }}
table.kf .k {{ display:inline-flex; align-items:center; gap:3px; font-size:.72rem; color:{WP['navy']};
              border-radius:3px; padding:1px 3px; margin:1px 0; line-height:26px; white-space:nowrap; font-weight:600; }}
table.kf .k i {{ width:26px; height:26px; display:inline-block; background-size:contain;
                background-repeat:no-repeat; background-position:center; }}
table.kf.gross td {{ height:50px; }}
table.kf.gross .k {{ font-size:.8rem; line-height:32px; }}
table.kf.gross .k i {{ width:34px; height:32px; }}
table.kf .k.bl {{ opacity:.35; }}
table.kf th.ex, table.kf td.ex {{ width:62px; border:0; background:transparent; font-size:.95rem; }}
table.kf td.ex .vn {{ font-size:.62rem; color:{WP['grey']}; font-weight:400; }}
table.kf .k.on {{ background:{WP['lilac']}; border-left:2px solid {WP['navy']}; }}
table.kf .k.re {{ background:#fff; border:1px dashed {WP['mid']}; }}
table.kf .k.in {{ background:{WP['xlgrey']}; }}
table.kf .k.ab {{ background:repeating-linear-gradient(45deg,#F4F4F4,#F4F4F4 4px,#EAEAEA 4px,#EAEAEA 8px); color:#777; }}
/* Mein Bereich: 12-Wochen-Kalender */
.calh {{ font-size:.8rem; color:{WP['navy']}; font-weight:700; border-bottom:2px solid {WP['navy']};
        padding:0 4px 2px 4px; }}
.calkw b {{ display:block; color:{WP['navy']}; font-size:.92rem; }} .calkw span {{ font-size:.68rem; color:{WP['grey']}; }}
.calu {{ background:#F5F6FB; border-radius:6px; padding:6px 8px; font-size:.7rem; color:{WP['mid']}; }}
.calu b {{ font-size:1rem; }}
.cday {{ min-height:52px; }}
.cday .dn {{ font-size:.64rem; color:{WP['grey']}; margin-bottom:2px; }}
.cday .frei {{ font-size:.72rem; color:{WP['lgrey']}; }}
div[class*="st-key-calday_"] {{ position:relative; padding:4px 6px !important; gap:0 !important;
                               transition: background .12s, border-color .12s; }}
div[class*="st-key-calday_"]:hover {{ background:#F5F6FB; border-color:{WP['mid']} !important; cursor:pointer; }}
div[class*="st-key-calday_"][class*="_today"] {{ box-shadow: inset 0 0 0 2px {WP['navy']}; }}
div[class*="st-key-calday_"][class*="_over"] {{ box-shadow: inset 0 0 0 2px {WP['alert']}; }}
div[class*="st-key-calday_"][class*="_past"] .cday {{ opacity:.55; }}
div[class*="st-key-calday_"][class*="_hol"] {{ background:{WP['xlgrey']}; }}
div[class*="st-key-calday_"][class*="_aus"] {{ background:repeating-linear-gradient(45deg,#F2F2F2,#F2F2F2 6px,
  #E8E8E8 6px,#E8E8E8 12px); cursor:not-allowed; }}
div[class*="st-key-calday_"][class*="_aus"]:hover {{ border-color:inherit !important; }}
div[class*="st-key-calday_"][class*="_aus"] .frei {{ color:{WP['grey']}; font-weight:600; }}
div[class*="st-key-calbtn_"] {{ position:absolute !important; inset:0; z-index:3; margin:0 !important; }}
div[class*="st-key-calbtn_"] div {{ height:100%; width:100%; }}
div[class*="st-key-calbtn_"] button {{ width:100%; height:100%; opacity:0; cursor:pointer; }}
table.cal {{ width:100%; border-collapse:separate; border-spacing:4px; table-layout:fixed; }}
table.cal th {{ font-size:.8rem; color:{WP['navy']}; font-weight:700; text-align:left; padding:2px 6px;
               border-bottom:2px solid {WP['navy']}; }}
table.cal th.kw, table.cal td.kw {{ width:96px; }}
table.cal th.u, table.cal td.u {{ width:104px; }}
table.cal td {{ vertical-align:top; border-radius:6px; padding:3px 4px; background:#fff;
               border:1px solid {WP['xlgrey']}; height:50px; overflow:hidden; }}
table.cal td.kw {{ border:0; background:transparent; vertical-align:middle; }}
table.cal td.kw b {{ display:block; color:{WP['navy']}; font-size:.92rem; }}
table.cal td.kw span {{ font-size:.68rem; color:{WP['grey']}; }}
table.cal td.hol {{ background:{WP['xlgrey']}; color:{WP['grey']}; font-style:italic; font-size:.72rem; }}
table.cal td.today {{ box-shadow: inset 0 0 0 2px {WP['navy']}; }}
table.cal td.over {{ box-shadow: inset 0 0 0 2px {WP['alert']}; }}
table.cal td.past {{ opacity:.55; }}
table.cal td.u {{ border:0; background:#F5F6FB; vertical-align:middle; font-size:.7rem; color:{WP['mid']}; }}
table.cal td.u b {{ font-size:1rem; }}
table.cal .dn {{ font-size:.64rem; color:{WP['grey']}; margin-bottom:2px; }}
table.cal .frei {{ font-size:.72rem; color:{WP['lgrey']}; }}
.chip {{ display:flex; align-items:center; gap:5px; border-radius:4px; padding:2px 5px; margin-bottom:2px;
        font-size:.74rem; color:{WP['navy']}; overflow:hidden; white-space:nowrap; }}
.chip i {{ width:16px; height:16px; flex:0 0 16px; background-size:contain; background-repeat:no-repeat;
          background-position:center; }}
.chip b {{ overflow:hidden; text-overflow:ellipsis; font-weight:600; }}
.chip small {{ color:{WP['mid']}; font-size:.64rem; margin-left:auto; padding-left:3px; }}
.chip.onsite {{ background:{WP['lilac']}; border-left:3px solid {WP['navy']}; }}
.chip.remote {{ background:#fff; border:1px dashed {WP['mid']}; }}
.chip.intern {{ background:{WP['xlgrey']}; }}
.chip.absent {{ background:repeating-linear-gradient(45deg,#F4F4F4,#F4F4F4 6px,#EAEAEA 6px,#EAEAEA 12px); color:#666; }}
</style>""", unsafe_allow_html=True)


def teur_txt(eur: float) -> str:
    """Euro als TEUR mit deutschem Format: 12,5 TEUR"""
    return f"{eur / 1000:,.1f} TEUR".replace(",", "X").replace(".", ",").replace("X", ".")


def bt(v) -> str:
    """Beratertage hübsch: 12 / 12,5"""
    v = round(float(v or 0), 1)
    return f"{v:g}".replace(".", ",")


def hh(v) -> str:
    return f"{float(v):g}".replace(".", ",") + " h"


def client_logo_map(proj_all: pd.DataFrame) -> dict:
    return {r.id: logo(r.kunde, r.domain, r.logo) for r in proj_all.itertuples()}


def week_days(ws: dt.date) -> list[dt.date]:
    return [ws + dt.timedelta(days=i) for i in range(5)]


def person_label(cons: pd.DataFrame) -> dict:
    return {r.name: (f"{_s(r.vollname)} ({r.name})" if _s(r.vollname) else r.name) for r in cons.itertuples()}


def art_label(e) -> str:
    """Anzeige für Nicht-Projekt-Einträge: Team-Termine mit ihrem Namen."""
    n = getattr(e, "notiz", None)
    if e.art == "Intern" and isinstance(n, str) and n.strip():
        return f"📌 {n.strip()}"
    return f"{ART_ICON.get(e.art, '')} {e.art}"


def entry_html(e, projn: pd.DataFrame, logos: dict) -> str:
    h = hh(e.stunden)
    if pd.notna(e.project_id) and int(e.project_id) in projn.index:
        pid = int(e.project_id)
        p = projn.loc[pid]
        cls = "onsite" if e.art == "On-Site" else "remote"
        return (f"<div class='ent2 {cls}' title='{html.escape(p['label'])} · {e.art} · {h}'>"
                f"<img src='{logos[pid]}'><div><b>{html.escape(p['kunde'])}</b>"
                f"<small>{ORT_ICON.get(e.art, '')} {e.art} · {h}</small><i>{html.escape(p['name'])}</i></div></div>")
    cls = "absent" if e.art in logic.ABWESEND_ARTEN else "intern"
    return (f"<div class='ent2 {cls}'><div><b>{html.escape(art_label(e))}</b>"
            f"<small>{h}</small></div></div>")


def day_header_html(d: dt.date, tot: float, today: dt.date, abw: float = 0.0) -> str:
    t = " today" if d == today else ""
    if logic.feiertag_name(d):
        badge = ""
    elif abw > 0 and tot - abw <= 0:
        badge = "<span class='hb low'>abwesend</span>"
    elif tot <= 0:
        badge = "<span class='hb low'>frei</span>"
    elif tot > H:
        badge = f"<span class='hb over'>⚠ {hh(tot)}</span>"
    elif tot < H:
        badge = f"<span class='hb low'>{hh(tot)} · {hh(H - tot)} frei</span>"
    else:
        badge = "<span class='hb ok'>8 h ✓</span>"
    return f"<div class='dh{t}'><span>{logic.WOTAG[d.weekday()]} {d:%d.%m.}</span>{badge}</div>"


# ====================================================================== Seite: Mein Kalender
def current_brush():
    """('p', project_id) | ('a', 'Urlaub' ...) | ('a', 'Löschen') | None"""
    ss = st.session_state
    other = ss.get("k_other")
    if other and other in ss.get("k_other_map", {}):
        return ("p", int(ss["k_other_map"][other]))
    b = ss.get("k_brush")
    if not b:
        return None
    return ("p", int(b[1:])) if b.startswith("p") else ("a", b)


def _valid_days(days) -> list[dt.date]:
    return [d for d in days if d.weekday() < 5 and not logic.feiertag_name(d)]


def apply_brush(cid: int, days: list[dt.date]) -> None:
    ss = st.session_state
    br = current_brush()
    days = _valid_days(days)
    if br is None:
        st.toast("Bitte zuerst oben auswählen, was eingetragen werden soll.")
        return
    if not days:
        return
    if br == ("a", "Löschen"):
        n = db.clear_days(cid, days)
        st.toast(f"🧽 {n} Einträge entfernt")
        return
    h = float(ss.get("k_h") or H)
    if br[0] == "p":
        ort = ss.get("k_ort") or "On-Site"
        rows = [(cid, d, ort, br[1], h) for d in days]
        db.add_member(br[1], cid)  # taucht damit unter "Meine Projekte" auf
    else:
        rows = [(cid, d, br[1], None, h) for d in days]
    db.upsert_entries(rows, ss.get("user", ""))
    e = db.entries(min(days), max(days), consultant_id=cid)
    tot = e.groupby("tag")["stunden"].sum() if not e.empty else pd.Series(dtype=float)
    over = [d for d in days if tot.get(d, 0) > H]
    msg = f"✓ {len(rows)} Tag{'e' if len(rows) != 1 else ''} eingetragen"
    if over:
        msg += " · ⚠ überbucht am " + ", ".join(f"{d:%d.%m.}" for d in over[:5])
    st.toast(msg)


def del_entry_cb(entry_id: int) -> None:
    db.delete_entry(entry_id)
    st.toast("Eintrag entfernt")


def clear_range_cb(cid: int, von: dt.date, bis: dt.date) -> None:
    n = db.clear_range([cid], von, bis)
    st.toast(f"🧽 {n} Einträge im Zeitraum entfernt")


def _shift_k(n: int) -> None:
    st.session_state.k_off = 0 if n == 0 else st.session_state.get("k_off", 0) + n


def _clear_other() -> None:
    st.session_state.k_other = None


def kalender_body(cid: int, cons: pd.DataFrame) -> None:
    """Tagesansicht: Pinsel wählen, Tage anklicken (wird in 'Mein Bereich' eingebettet)."""
    today = heute()
    ss = st.session_state
    proj = db.projects()
    pmap = proj.set_index("id")
    mem = db.members()
    ms = logic.member_stats(db.entries(consultant_id=cid, project_only=True),
                            mem[mem["consultant_id"] == cid], today).set_index("project_id")
    mine = [pid for pid in pmap.index if pid in ms.index]
    others = [pid for pid in pmap.index if pid not in ms.index]

    # ---------------- 1 | Pinsel
    sub("1 | Was trage ich ein?")

    def lab(o: str) -> str:
        if o.startswith("p"):
            pid = int(o[1:])
            t = pmap.at[pid, "label"]
            if pid in ms.index:
                b = ms.loc[pid]
                t += f"  ({bt(b['offen'])} von {bt(b['budget'])} BT Restbudget)" if b["budget"] > 0 else "  (kein Budget)"
            return t
        return f"{ART_ICON.get(o, '')} {o}"

    opts = [f"p{p}" for p in mine] + SONST + ["Löschen"]
    if ss.get("k_brush") not in opts:
        ss.k_brush = opts[0]
    st.pills("Meine Projekte und Abwesenheiten", opts, format_func=lab, key="k_brush",
             selection_mode="single", on_change=_clear_other)
    other_map = {pmap.at[p, "label"]: p for p in others}
    ss["k_other_map"] = other_map
    cc = st.columns([3, 2, 2])
    cc[0].selectbox("… oder ein anderes Projekt", list(other_map), index=None, key="k_other",
                    placeholder="Projekt suchen, bei dem ich noch nicht eingeplant bin")
    br = current_brush()
    is_p = br is not None and br[0] == "p"
    cc[1].segmented_control("Ort", ["On-Site", "Off-Site"], default="On-Site", key="k_ort",
                            format_func=lambda x: f"{ORT_ICON[x]} {x}", disabled=not is_p)
    cc[2].segmented_control("Stunden pro Tag", [2, 4, 6, 8], default=8, key="k_h",
                            format_func=lambda x: f"{x} h", disabled=br == ("a", "Löschen"))
    h_sel = float(ss.get("k_h") or H)
    if br is None:
        st.markdown("<div class='brush'>Bitte oben auswählen, was eingetragen werden soll.</div>",
                    unsafe_allow_html=True)
        short = "eintragen"
    elif br == ("a", "Löschen"):
        st.markdown("<div class='brush'>🧽 <b>Radiergummi</b>: angeklickte Tage werden geleert.</div>",
                    unsafe_allow_html=True)
        short = "🧽 leeren"
    elif is_p:
        ort = ss.get("k_ort") or "On-Site"
        p = pmap.loc[br[1]]
        st.markdown(f"<div class='brush'>Pinsel: <b>{ORT_ICON[ort]} {html.escape(p['kunde'])}</b> · "
                    f"{html.escape(p['name'])} · {ort} · {hh(h_sel)} pro Tag</div>", unsafe_allow_html=True)
        short = f"＋ {p['kunde'][:14]}"
    else:
        st.markdown(f"<div class='brush'>Pinsel: <b>{ART_ICON.get(br[1], '')} {br[1]}</b> · {hh(h_sel)} pro Tag</div>",
                    unsafe_allow_html=True)
        short = f"＋ {br[1]}"

    # ---------------- 2 | Kalender
    sub("2 | Tage anklicken")
    ss.setdefault("k_off", 0)
    nb = st.columns([1.2, 1, 1.2, 2, 3])
    nb[0].button("◀ Früher", on_click=_shift_k, args=(-1,), width="stretch")
    nb[1].button("Heute", on_click=_shift_k, args=(0,), width="stretch")
    nb[2].button("Später ▶", on_click=_shift_k, args=(1,), width="stretch")
    n_w = nb[3].selectbox("Wochen", [2, 3, 4, 6], index=1, key="k_nw", label_visibility="collapsed",
                          format_func=lambda x: f"{x} Wochen anzeigen")
    start = logic.monday(today) + dt.timedelta(weeks=ss.k_off)
    weeks = [start + dt.timedelta(weeks=i) for i in range(n_w)]
    end = weeks[-1] + dt.timedelta(days=4)
    ent = db.entries(start, end, consultant_id=cid)
    projn = db.projects(active_only=False).set_index("id")
    logos = client_logo_map(projn.reset_index())
    by_day = {d: g for d, g in ent.groupby("tag")} if not ent.empty else {}
    st.markdown("<div class='legend2'><span style='background:#E4E4F6;border-left:4px solid #000055'>🏢 On-Site</span>"
                "<span style='border:1px dashed #6688BB'>🏠 Off-Site</span>"
                "<span style='background:#FBE3E1;color:#B3261E'>⚠ mehr als 8 h = überbucht</span></div>",
                unsafe_allow_html=True)

    for ws in weeks:
        wd = week_days(ws)
        we = ent[ent["tag"].isin(wd)] if not ent.empty else ent
        f = logic.build_fact(ws, wd[-1], cons[cons["id"] == cid], we)
        hc = st.columns([4, 1.3, 1.3], vertical_alignment="bottom")
        hc[0].markdown(f"**KW {ws.isocalendar().week:02d}** &nbsp; {ws:%d.%m.} bis {wd[-1]:%d.%m.} &nbsp; "
                       f"<span class='wk'>{hh(f['gebucht'].sum())} geplant von {hh(f['kapazitaet'].sum())}</span>",
                       unsafe_allow_html=True)
        hc[1].button("Mo bis Do", key=f"w4_{cid}_{ws}", on_click=apply_brush, args=(cid, wd[:4]),
                     disabled=br is None, width="stretch", help="Auswahl für Mo bis Do dieser Woche eintragen")
        hc[2].button("Mo bis Fr", key=f"w5_{cid}_{ws}", on_click=apply_brush, args=(cid, wd),
                     disabled=br is None, width="stretch", help="Auswahl für die ganze Woche eintragen")
        cols = st.columns(5, gap="small")
        for i, d in enumerate(wd):
            with cols[i].container(border=True):
                es = by_day.get(d)
                tot = float(es["stunden"].sum()) if es is not None else 0.0
                abw = float(es.loc[es["art"].isin(logic.ABWESEND_ARTEN), "stunden"].sum()) if es is not None else 0.0
                st.markdown(day_header_html(d, tot, today, abw), unsafe_allow_html=True)
                hol = logic.feiertag_name(d)
                if hol:
                    st.caption(f"Feiertag: {hol}")
                    continue
                if es is not None:
                    for e in es.sort_values(["project_id", "art"]).itertuples():
                        ec = st.columns([6, 1], vertical_alignment="center", gap="small")
                        ec[0].markdown(entry_html(e, projn, logos), unsafe_allow_html=True)
                        ec[1].button("✕", key=f"del_{e.id}", on_click=del_entry_cb, args=(int(e.id),),
                                     type="tertiary", help="Eintrag entfernen")
                st.button(short, key=f"add_{cid}_{d}", on_click=apply_brush, args=(cid, [d]),
                          disabled=br is None, width="stretch")
        st.write("")

    with st.expander("Serie eintragen (z. B. Mo bis Do jede Woche bis Projektende) oder Zeitraum leeren"):
        s1, s2, s3, s4 = st.columns(4)
        von = s1.date_input("Von", today, format="DD.MM.YYYY", key="k_s_von")
        bis = s2.date_input("Bis", today + dt.timedelta(weeks=8), format="DD.MM.YYYY", key="k_s_bis")
        wt = s3.multiselect("Wochentage", logic.WOTAG[:5], default=logic.WOTAG[:4], key="k_s_wt")
        rh = s4.selectbox("Rhythmus", list(logic.RHYTHMEN), key="k_s_rh")
        sdays = logic.plan_days(von, bis, wt, logic.RHYTHMEN[rh])
        st.caption(f"{len(sdays)} Tage mit der aktuellen Auswahl oben ({short.replace('＋ ', '')}, {hh(h_sel)}). "
                   "Bestehende Einträge anderer Projekte bleiben erhalten, Feiertage werden übersprungen.")
        b1, b2, _ = st.columns([1, 1, 3])
        b1.button("Serie eintragen", type="primary", on_click=apply_brush, args=(cid, sdays),
                  disabled=not sdays or br is None, key="k_s_go")
        b2.button("Zeitraum leeren", on_click=clear_range_cb, args=(cid, von, bis), disabled=von > bis,
                  key="k_s_clear", help="Löscht alle Einträge dieser Person zwischen Von und Bis")



def member_projects_table(cid: int) -> None:
    """Projekte eines Beraters mit Budget, gebucht, geplant und offenen Beratertagen."""
    today = heute()
    cons = db.consultants(active_only=False)
    mem = db.members()
    ms = logic.member_stats(db.entries(consultant_id=cid, project_only=True),
                            mem[mem["consultant_id"] == cid], today).set_index("project_id")
    if ms.empty:
        st.caption("Noch keinem Projekt zugeordnet.")
        return
    projn = db.projects(active_only=False).set_index("id")
    logos = client_logo_map(projn.reset_index())
    lmap = dict(zip(cons["id"], cons["name"]))
    rows = []
    for pid, b in ms.iterrows():
        if pid not in projn.index or not projn.at[pid, "aktiv"]:
            continue
        p = projn.loc[pid]
        rows.append({"logo": logos[pid], "Projekt": p["label"], "Budget BT": b["budget"], "VAL gebucht": b["gebucht"],
                     "VAL ausstehend": b["verg"], "Geplant": b["geplant"], "Restbudget": b["offen"], "Ende": p["ende"],
                     "Leitung": lmap.get(int(p["leiter_id"]), "") if pd.notna(p.get("leiter_id")) else ""})
    if not rows:
        st.caption("Keine aktiven Projekte.")
        return
    df = pd.DataFrame(rows).sort_values("Restbudget")
    st.dataframe(df.style.map(lambda v: f"color:{WP['alert']};font-weight:700" if v < -0.01 else "",
                              subset=["Restbudget"]),
                 hide_index=True, width="stretch", column_config={
                     "logo": st.column_config.ImageColumn("", width="small"),
                     "Budget BT": st.column_config.NumberColumn(format="%.1f"),
                     "VAL gebucht": st.column_config.NumberColumn(format="%.1f", help=HLP_GEB),
                     "VAL ausstehend": st.column_config.NumberColumn(format="%.1f", help=HLP_AUS),
                     "Geplant": st.column_config.NumberColumn(format="%.1f", help=HLP_GEP),
                     "Restbudget": st.column_config.NumberColumn("Restbudget BT", format="%.1f", help=HLP_REST),
                     "Ende": st.column_config.DateColumn(format="DD.MM.YYYY")})
    st.caption("Restbudget = Budget minus VAL gebucht, VAL ausstehend und Geplant. Negativ (rot) = mehr geplant als budgetiert. "
               "Budget anpassen unter **Projekte > Team & Budget**.")


def week_readonly(cid: int, ws: dt.date) -> None:
    """Woche eines Beraters zum Ansehen (Meeting): je Tag Logos, Ort und Stunden."""
    today = heute()
    wd = week_days(ws)
    ent = db.entries(wd[0], wd[-1], consultant_id=cid)
    projn = db.projects(active_only=False).set_index("id")
    logos = client_logo_map(projn.reset_index())
    by_day = {d: g for d, g in ent.groupby("tag")} if not ent.empty else {}
    cols = st.columns(5, gap="small")
    for i, d in enumerate(wd):
        with cols[i].container(border=True):
            es = by_day.get(d)
            tot = float(es["stunden"].sum()) if es is not None else 0.0
            abw = float(es.loc[es["art"].isin(logic.ABWESEND_ARTEN), "stunden"].sum()) if es is not None else 0.0
            st.markdown(day_header_html(d, tot, today, abw), unsafe_allow_html=True)
            hol = logic.feiertag_name(d)
            if hol:
                st.caption(f"Feiertag: {hol}")
            elif es is None:
                st.caption("nichts geplant")
            else:
                st.markdown("".join(entry_html(e, projn, logos) + "<div style='height:4px'></div>"
                                    for e in es.sort_values(["project_id", "art"]).itertuples()),
                            unsafe_allow_html=True)


# ====================================================================== Seite: Team (Wochenmatrix)
def render_matrix(ws: dt.date) -> str:
    today = heute()
    days = week_days(ws)
    cons = im_team(db.consultants(), ws)
    ent = db.entries(days[0], days[-1])
    projn = db.projects(active_only=False).set_index("id")
    logos = client_logo_map(projn.reset_index())
    by = {k: g for k, g in ent.groupby(["consultant_id", "tag"])} if not ent.empty else {}
    fact = logic.build_fact(days[0], days[-1], cons, ent)

    head = "<tr><th class='name'>Berater</th>"
    for d in days:
        head += f"<th{' class=today' if d == today else ''}>{logic.day_label(d)}</th>"
    head += "<th class='util'>Auslastung KW</th></tr>"
    rows = ""
    for c in cons.itertuples():
        rows += (f"<tr><td class='name'>{html.escape(c.name)}"
                 f"<span>{html.escape(_s(c.vollname) or _s(c.rolle))}</span></td>")
        for d in days:
            tc = " today-col" if d == today else ""
            hol = logic.feiertag_name(d)
            g = by.get((c.id, d))
            if g is None:
                rows += (f"<td class='c-hol{tc}'>{html.escape(hol)}</td>" if hol
                         else f"<td class='c-free{tc}'>frei</td>")
                continue
            tot = float(g["stunden"].sum())
            arts = set(g["art"])
            cls = ("c-onsite" if "On-Site" in arts else "c-remote" if "Off-Site" in arts
                   else "c-absent" if arts <= set(logic.ABWESEND_ARTEN) else "c-intern")
            over = " over" if tot > H else ""
            inner = ""
            for e in g.sort_values("stunden", ascending=False).head(2).itertuples():
                if pd.notna(e.project_id) and int(e.project_id) in projn.index:
                    p = projn.loc[int(e.project_id)]
                    inner += (f"<div class='ent' title='{html.escape(p['label'])} · {e.art} · {hh(e.stunden)}'>"
                              f"<img src='{logos[int(e.project_id)]}'>{ORT_ICON.get(e.art, '')} "
                              f"<b>{html.escape(p['kunde'][:16])}</b>&nbsp;{hh(e.stunden)}</div>")
                else:
                    inner += f"<div class='ent'>{html.escape(art_label(e))} {hh(e.stunden)}</div>"
            if len(g) > 2:
                inner += f"<div class='ent'>+ {len(g) - 2} weitere</div>"
            if tot > H:
                inner += f"<div class='ent' style='color:{WP['alert']};font-weight:700'>⚠ {hh(tot)}</div>"
            rows += f"<td class='{cls}{tc}{over}'>{inner}</td>"
        fc = fact[fact["consultant_id"] == c.id]
        u = logic.kpi(fc)
        w = 0 if u is None else min(u, 1) * 100
        rows += (f"<td class='util'><b>{fmt_pct(u)}</b><div class='ubar'><div style='width:{w:.0f}%'></div></div>"
                 "</td></tr>")
    legend = (f"<div class='legend'><span style='background:{WP['lilac']};border:1px solid {WP['light']}'>🏢 On-Site</span>"
              f"<span style='border:1px dashed {WP['mid']}'>🏠 Off-Site</span>"
              f"<span style='background:{WP['xlgrey']}'>Intern / Akquise</span>"
              f"<span style='background:#EEE'>Urlaub / Krank</span>"
              f"<span style='box-shadow: inset 0 0 0 2px {WP['alert']}'>⚠ überbucht</span></div>")
    return f"<table class='wpm'>{head}{rows}</table>{legend}"


@st.fragment(run_every=60)
def matrix_live(ws: dt.date) -> None:
    st.markdown(render_matrix(ws), unsafe_allow_html=True)
    st.caption(f"Live-Ansicht, aktualisiert {dt.datetime.now():%H:%M:%S} (automatisch jede Minute)")


def shift_week(n: int) -> None:
    st.session_state.kw_offset = 0 if n == 0 else st.session_state.get("kw_offset", 0) + n


def team_week() -> None:
    today = heute()
    st.session_state.setdefault("kw_offset", 0)
    ws = logic.monday(today) + dt.timedelta(weeks=st.session_state.kw_offset)
    we = ws + dt.timedelta(days=4)
    cons = im_team(db.consultants(), ws)
    ent_w = db.entries(ws, we)
    f_week = logic.build_fact(ws, we, cons, ent_w)
    m0 = logic.monday(today)
    e4 = m0 + dt.timedelta(days=27)
    f_4w = logic.build_fact(m0, e4, cons, db.entries(m0, e4))
    e_today = db.entries(today, today)
    vor_ort_heute = e_today.loc[e_today["art"] == "On-Site", "consultant_id"].nunique() if not e_today.empty else 0
    u_w, u_4 = logic.kpi(f_week), logic.kpi(f_4w)
    over_days = int((f_4w.assign(t=f_4w["gebucht"] + (H - f_4w["kapazitaet"]))["t"] > H).sum()) if not f_4w.empty else 0

    zt = team_ziel(cons)
    k = st.columns(5)
    k[0].metric("Auslastung KW", fmt_pct(u_w),
                None if u_w is None else f"{(u_w - zt) * 100:+.0f} pp vs. Ziel {zt:.0%}",
                help="Ziel = Durchschnitt der Zielauslastungen der Positionen im Team")
    k[1].metric("Heute On-Site", f"{vor_ort_heute} / {len(cons)}")
    k[2].metric("Auslastung 4 Wochen", fmt_pct(u_4),
                None if u_4 is None else f"{(u_4 - zt) * 100:+.0f} pp vs. Ziel")
    k[3].metric("Frei 4 Wochen (BT)", bt(f_4w["frei"].sum() / H) if not f_4w.empty else "0")
    k[4].metric("Überbucht 4 Wochen", f"{over_days} Tage")

    n = st.columns([1, 1, 1, 7])
    n[0].button("◀ Woche", on_click=shift_week, args=(-1,), width="stretch")
    n[1].button("Heute", on_click=shift_week, args=(0,), width="stretch")
    n[2].button("Woche ▶", on_click=shift_week, args=(1,), width="stretch")
    n[3].markdown(f"**KW {ws.isocalendar().week:02d}** &nbsp; {ws:%d.%m.} bis {we:%d.%m.%Y}")
    matrix_live(ws)

    c1, c2 = st.columns([3, 2])
    with c1:
        sub("Kundenpräsenz dieser Woche (Beratertage)")
        pe = ent_w[ent_w["art"].isin(logic.PROJEKT_ARTEN) & ent_w["project_id"].notna()] if not ent_w.empty else ent_w
        if pe.empty:
            st.caption("Keine Projekttage in dieser Woche.")
        else:
            projn = db.projects(active_only=False).set_index("id")
            pe = pe.assign(kunde=pe["project_id"].astype(int).map(projn["kunde"]),
                           vo=pe["stunden"].where(pe["art"] == "On-Site", 0) / H,
                           re=pe["stunden"].where(pe["art"] == "Off-Site", 0) / H)
            g = pe.groupby("kunde")[["vo", "re"]].sum().reset_index()
            g = g.assign(t=g["vo"] + g["re"]).sort_values("t")
            fig = go.Figure([
                go.Bar(y=g["kunde"], x=g["vo"], name="🏢 On-Site", orientation="h", marker_color=WP["navy"]),
                go.Bar(y=g["kunde"], x=g["re"], name="🏠 Off-Site", orientation="h", marker_color=WP["light"])])
            fig.update_layout(barmode="stack")
            st.plotly_chart(plotly_layout(fig, height=60 + 32 * len(g)), width="stretch")
    with c2:
        sub("Letzte Änderungen")
        ch = db.recent_changes(12)
        if not ch.empty:
            ch["zeitpunkt"] = pd.to_datetime(ch["zeitpunkt"]).dt.strftime("%d.%m. %H:%M")
            ch["eintrag"] = ch["kunde"].fillna(ch["art"]) + " · " + ch["stunden"].map(lambda v: hh(v))
            st.dataframe(ch[["zeitpunkt", "von", "berater", "tag", "eintrag"]], hide_index=True,
                         width="stretch", height=300,
                         column_config={"tag": st.column_config.DateColumn("Tag", format="DD.MM.")})


# ====================================================================== Seite: Projekte
HLP_GEB = "Tage, für die ein VAL gebucht ist."
HLP_AUS = "Geplante Tage in der Vergangenheit, für die noch kein VAL gebucht ist."
HLP_GEP = "Eingeplante Tage ab heute."
HLP_REST = "Budgettage, die noch nicht verplant sind: Budget minus VAL gebucht, VAL ausstehend und Geplant."


def kpi_html(budget: float, gebucht: float, geplant: float, offen: float, verg: float = 0.0) -> str:
    """Budget, VAL gebucht, VAL ausstehend (geplant, vergangen), Geplant (ab heute), Restbudget."""
    neg = " class='neg'" if offen < -0.01 else ""
    belegt = gebucht + verg + geplant
    tot = max(budget, belegt, 0.01)
    over = max(belegt - budget, 0)
    w_g = min(gebucht, budget or gebucht)
    w_v = max(min(verg, (budget or belegt) - w_g), 0)
    w_p = max(min(geplant, (budget or belegt) - w_g - w_v), 0)
    return (f"<div class='kpis'><div><b>{bt(budget)}</b><span>Budget BT</span></div>"
            f"<div title='{HLP_GEB}'><b>{bt(gebucht)}</b><span>VAL gebucht</span></div>"
            f"<div title='{HLP_AUS}'><b>{bt(verg)}</b><span>VAL ausstehend</span></div>"
            f"<div title='{HLP_GEP}'><b>{bt(geplant)}</b><span>Geplant</span></div>"
            f"<div title='{HLP_REST}'><b{neg}>{bt(offen)}</b><span>{'Restbudget' if offen >= -0.01 else 'über Budget'}</span></div></div>"
            f"<div class='bar'><div class='g' style='width:{w_g / tot * 100:.1f}%'></div>"
            f"<div class='v' style='width:{w_v / tot * 100:.1f}%'></div>"
            f"<div class='p' style='width:{w_p / tot * 100:.1f}%'></div>"
            f"<div class='o' style='width:{over / tot * 100:.1f}%'></div></div>")


def auswertung_projekte() -> None:
    today = heute()
    proj = db.projects()
    stats = logic.project_stats(proj, db.entries(project_only=True), db.members(), today)
    if stats.empty:
        st.info("Noch keine Projekte angelegt.")
        return
    k = st.columns(5)
    k[0].metric("Budget gesamt", f"{bt(stats['budget'].sum())} BT")
    k[1].metric("VAL gebucht", f"{bt(stats['gebucht'].sum())} BT", help=HLP_GEB)
    k[2].metric("VAL ausstehend", f"{bt(stats['verg'].sum())} BT", help=HLP_AUS)
    k[3].metric("Geplant", f"{bt(stats['geplant'].sum())} BT", help=HLP_GEP)
    k[4].metric("Restbudget", f"{bt(stats['offen'].clip(lower=0).sum())} BT",
                f"{bt(-stats['offen'].clip(upper=0).sum())} BT über Budget", delta_color="inverse", help=HLP_REST)
    s = stats.sort_values("offen")
    fig = go.Figure([
        go.Bar(y=s["label"], x=s["gebucht"], name="VAL gebucht", orientation="h", marker_color=WP["navy"]),
        go.Bar(y=s["label"], x=s["verg"], name="VAL ausstehend", orientation="h",
               marker_color=WP["light"], marker_pattern_shape="/"),
        go.Bar(y=s["label"], x=s["geplant"], name="Geplant", orientation="h", marker_color=WP["mid"]),
        go.Bar(y=s["label"], x=s["offen"].clip(lower=0), name="Restbudget", orientation="h", marker_color=WP["light"]),
        go.Bar(y=s["label"], x=-s["offen"].clip(upper=0), name="Über Budget", orientation="h",
               marker_color=WP["alert"])])
    fig.update_layout(barmode="stack", xaxis_title="Beratertage")
    st.plotly_chart(plotly_layout(fig, 80 + 38 * len(s)), width="stretch")

    staffing_verlauf(today)


def staffing_verlauf(today: dt.date) -> None:
    """Staffing je Projekt über einen frei wählbaren Zeitraum, Vergangenheit und Zukunft, in Beratertagen."""
    sub("Staffing je Projekt: wer war wann wie geplant (Beratertage)")
    projn = db.projects(active_only=False)
    m0 = logic.monday(today)
    starts = pd.to_datetime(projn["start"], errors="coerce").dropna()
    frueh = min(starts.min().date(), m0 - dt.timedelta(weeks=12)) if len(starts) else m0 - dt.timedelta(weeks=12)
    c1, c2, c3, c4 = st.columns([1.6, 1.0, 2.2, 1.2], vertical_alignment="bottom")
    zr = c1.date_input("Zeitraum", (m0 - dt.timedelta(weeks=12), m0 + dt.timedelta(weeks=12) - dt.timedelta(days=1)),
                       min_value=logic.monday(frueh) - dt.timedelta(weeks=52), format="DD.MM.YYYY", key="stf_zr",
                       help="Standard: 12 Wochen zurück bis 12 Wochen voraus. Beliebig erweiterbar.")
    raster = c2.segmented_control("Raster", ["Woche", "Monat"], default="Woche", key="stf_raster") or "Woche"
    wahl = c3.multiselect("Projekte", projn["label"].tolist(), key="stf_proj", placeholder="Alle Projekte")
    je_berater = c4.toggle("je Berater", key="stf_ber", help="Zeilen zusätzlich nach Berater aufteilen")
    if not isinstance(zr, (tuple, list)) or len(zr) != 2:
        st.caption("Bitte Start und Ende des Zeitraums wählen.")
        return
    von, bis = zr
    e = db.entries(von, bis, project_only=True)
    e = e[e["art"].isin(logic.PROJEKT_ARTEN)] if not e.empty and "art" in e else e
    if e.empty:
        st.caption("Im gewählten Zeitraum ist nichts geplant.")
        return
    lab = projn.set_index("id")["label"]
    e = e.assign(projekt=e["project_id"].astype(int).map(lab), bt=e["stunden"] / H)
    if wahl:
        e = e[e["projekt"].isin(wahl)]
        if e.empty:
            st.caption("Für die gewählten Projekte ist im Zeitraum nichts geplant.")
            return
    if raster == "Monat":
        e["periode"] = [dt.date(d.year, d.month, 1) for d in e["tag"]]
        name = lambda d: f"{['Jan', 'Feb', 'Mär', 'Apr', 'Mai', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dez'][d.month - 1]} {d:%y}"
        vorbei = lambda d: (d.year, d.month) < (today.year, today.month)
    else:
        e["periode"] = [logic.monday(d) for d in e["tag"]]
        name = lambda d: f"KW {d.isocalendar().week:02d}/{d:%y}"
        vorbei = lambda d: d < m0
    idx = ["projekt"]
    if je_berater:
        cons = db.consultants(active_only=False, support=True)
        e["berater"] = e["consultant_id"].astype(int).map(dict(zip(cons["id"], cons["name"])))
        idx.append("berater")
    pv = e.pivot_table(index=idx, columns="periode", values="bt", aggfunc="sum").fillna(0.0)
    perioden = sorted(pv.columns)
    pv = pv[perioden]
    spalten = [name(p) for p in perioden]
    vergangen = {name(p) for p in perioden if vorbei(p)}
    pv.columns = spalten
    pv.insert(0, "Summe", pv.sum(axis=1))
    if not je_berater:  # Budget und Gesamtstand je Projekt daneben
        stats = logic.project_stats(projn, db.entries(project_only=True), db.members(), today).set_index("label")
        pv.insert(0, "Budget", [float(stats.at[p, "budget"]) if p in stats.index else 0.0 for p in pv.index])
    pv = pv.sort_index()
    pv.index = pv.index.set_names(["Projekt", "Berater"][:pv.index.nlevels])
    mx = max(float(pv[spalten].values.max()), 1.0)

    def farbe(v, col):
        if not v:
            return "color:#BBB"
        if col in vergangen:
            g = int(245 - min(v / mx, 1) * 90)
            return f"background-color:rgb({g},{g},{g + 4});color:#000055"
        return util_css(v / mx * 1.1)
    sty = pv.style.format("{:.1f}")
    for col in spalten:
        sty = sty.map(lambda v, c=col: farbe(v, c), subset=[col])
    sty = sty.set_properties(subset=["Summe"], **{"font-weight": "700"})
    st.dataframe(sty, width="stretch", height=min(700, 38 + 35 * len(pv)),
                 column_config={c: st.column_config.Column(pinned=True) for c in ("Budget", "Summe") if c in pv})
    st.caption(f"Grau = vergangen (geplante bzw. gebuchte Tage laut Planung), blau = Zukunft. "
               f"Zeitraum {von:%d.%m.%Y} bis {bis:%d.%m.%Y}, Summe {bt(pv['Summe'].sum())} BT. "
               "Spalten scrollen seitlich, Summe und Budget bleiben vorne.")


# ====================================================================== Wiederverwendete Bausteine
def client_picker(prefix: str):
    """Kunde tippen: bestehende Kunden werden erkannt, neue mit Logo-Vorschau angelegt.
    Rückgabe: (client_id | None, neuer_name | None, domain | None)."""
    cl = db.clients()
    kunde = st.selectbox("Kunde", cl["name"].tolist(), index=None, accept_new_options=True,
                         placeholder="Kundenname tippen", key=f"{prefix}_kunde")
    if not kunde:
        return None, None, None
    exact = cl[cl["name"] == kunde]
    if not exact.empty:
        r = exact.iloc[0]
    else:
        r = db.match_client(kunde)
    if r is not None:
        c1, c2 = st.columns([1, 12])
        c1.image(logo(r["name"], r["domain"], r["logo"]), width=36)
        if r["name"] != kunde:
            c2.success(f"Erkannt als **{r['name']}**")
        if not r["aktiv"]:
            db.save_table("clients", ["aktiv"], pd.DataFrame([{"id": r["id"], "aktiv": 1}]), pd.DataFrame({"id": []}))
        return int(r["id"]), None, None
    st.warning(f"Neuer Kunde: **{kunde}**. Domain prüfen, das Logo wird daraus gezogen.")
    c1, c2 = st.columns([1, 8])
    dom = c2.text_input("Website / Domain", db.guess_domain(kunde), key=f"{prefix}_dom")
    c1.image(logo(kunde, dom, None), width=36)
    return None, kunde, dom
STOPS = [(0.0, (255, 255, 255)), (0.5, (228, 228, 246)), (0.8, (187, 204, 238)),
         (1.0, (102, 136, 187)), (1.2, (0, 0, 85))]
def styled_pct(df: pd.DataFrame, na_text: str = "abwesend", weg: pd.DataFrame | None = None):
    """Prozent-Tabelle als Text (leere Werte = na_text), Farben aus den Zahlen.
    weg: gleich geformte Maske, True = nach dem Austritt (Anzeige „ausgeschieden“)."""
    disp = df.apply(lambda col: [fmt_pct(v) if v is not None and v == v else na_text for v in col])
    if weg is not None:
        w = weg.reindex_like(disp).fillna("")
        disp = disp.mask(w != "", w)
    return disp.style.apply(lambda col: [util_css(df.at[i, col.name]) for i in col.index], axis=0)


def util_css(v) -> str:
    if v is None or pd.isna(v):
        return f"background-color:#F7F7F7;color:{WP['grey']}"
    v = max(0.0, min(float(v), 1.2))
    for (a, ca), (b, cb) in zip(STOPS, STOPS[1:]):
        if v <= b:
            t = (v - a) / (b - a) if b > a else 0
            rgb = tuple(int(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))
            break
    txt = "#FFFFFF" if v >= 0.95 else WP["navy"]
    return f"background-color:rgb{rgb};color:{txt}"
def _aw_pick(key: str, order: list[str]) -> None:
    rows = st.session_state[key].selection.rows
    st.session_state.aw_sel = order[rows[0]] if rows else None


def _aw_step(order: list[str], step: int) -> None:
    cur = st.session_state.get("aw_sel")
    i = order.index(cur) if cur in order else -1
    st.session_state.aw_sel = order[(i + step) % len(order)] if i >= 0 or step > 0 else order[-1]
    st.session_state.aw_ver = st.session_state.get("aw_ver", 0) + 1


def _aw_all() -> None:
    st.session_state.aw_sel = None
    st.session_state.aw_ver = st.session_state.get("aw_ver", 0) + 1


def ziel_von(cons: pd.DataFrame) -> dict:
    """Zielauslastung je Mitarbeiter (Kürzel) aus seiner Position, sonst Standard aus den Secrets."""
    z = pd.to_numeric(cons["ziel_position"], errors="coerce") if "ziel_position" in cons else pd.Series(dtype=float)
    return {n: (float(v) if pd.notna(v) and v > 0 else ZIEL) for n, v in zip(cons["name"], z)} if len(z) \
        else {n: ZIEL for n in cons["name"]}


def team_ziel(cons: pd.DataFrame) -> float:
    z = list(ziel_von(cons).values())
    return sum(z) / len(z) if z else ZIEL


BER_FARBE = {db.BEREICHE[0]: WP["navy"], db.BEREICHE[1]: WP["mid"]}
BER_KURZ = {db.BEREICHE[0]: "OpEx", db.BEREICHE[1]: "ServiceEx"}


def bereiche_von(cons: pd.DataFrame) -> list[str]:
    """Vorhandene Bereiche in fester Reihenfolge (Operational Excellence zuerst)."""
    da = list(dict.fromkeys(cons["bereich"])) if "bereich" in cons and not cons.empty else []
    return [b for b in db.BEREICHE if b in da] + [b for b in da if b not in db.BEREICHE]


def ber_farbe(b: str) -> str:
    return BER_FARBE.get(b, WP["grey"])


def _kurzname(cons_row) -> str:
    v = _s(cons_row.vollname)
    return v if v else cons_row.name


def team_small_multiples(pers: pd.DataFrame, order: list[str], names: dict, periods: list[str],
                         avg: dict, ziele: dict) -> None:
    """Auslastung je Mitarbeiter über die Zeit: eine Kachel pro Person, gleiche Achsen, nach Position."""
    ncol = 3
    nrow = -(-len(order) // ncol)
    titles = [f"<b>{html.escape(names.get(n, n))}</b>  Ø {fmt_pct(avg[n])} · Ziel {ziele.get(n, ZIEL):.0%}"
              for n in order]
    fig = make_subplots(rows=nrow, cols=ncol, shared_xaxes=True, shared_yaxes=True, subplot_titles=titles,
                        vertical_spacing=0.32 / max(nrow, 1) + 0.03, horizontal_spacing=0.035)
    ymax = 1.2
    for i, nm in enumerate(order):
        d = pers[pers["name"] == nm].set_index("p_label").reindex(periods)
        y = d["auslastung"]
        if y.notna().any():
            ymax = max(ymax, float(y.max()) + 0.1)
        r, c = i // ncol + 1, i % ncol + 1
        fig.add_trace(go.Scatter(
            x=periods, y=y, mode="lines+markers", showlegend=False, connectgaps=False,
            line=dict(color=WP["navy"], width=2), fill="tozeroy", fillcolor="rgba(187,204,238,0.35)",
            marker=dict(size=7, color=[WP["alert"] if (v == v and v > 1.0001) else WP["navy"] for v in y],
                        line=dict(color="#FFFFFF", width=1.5)),
            hovertemplate=f"<b>{html.escape(names.get(nm, nm))}</b><br>%{{x}}: %{{y:.0%}}<extra></extra>"),
            row=r, col=c)
        fig.add_hline(y=1.0, line_color=WP["alert"], line_width=1, line_dash="dot", row=r, col=c)
        fig.add_hline(y=ziele.get(nm, ZIEL), line_color=WP["grey"], line_width=1, line_dash="dash", row=r, col=c)
    fig.update_yaxes(tickformat=".0%", range=[0, ymax], gridcolor=WP["xlgrey"], zeroline=False,
                     tickfont=dict(size=10), nticks=4)
    fig.update_xaxes(showgrid=False, linecolor=WP["lgrey"], tickfont=dict(size=10), tickangle=0, nticks=6)
    fig.update_annotations(font=dict(size=13, color=WP["navy"], family=FONT))
    for a in fig.layout.annotations:
        a.update(x=a.x - (1 / ncol) / 2 + 0.01, xanchor="left")
    fig.update_layout(height=60 + 205 * nrow, margin=dict(l=10, r=10, t=40, b=10), plot_bgcolor="#FFFFFF",
                      paper_bgcolor="#FFFFFF", font=dict(family=FONT, color=WP["navy"], size=12),
                      hoverlabel=dict(font_family=FONT))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption("Eine Kachel je Mitarbeiter, sortiert nach Position, gleiche Skala. Gestrichelt grau = "
               "Zielauslastung der Position, gepunktet rot = 100 %, rote Punkte = überbucht. Zeile in der Tabelle unten anklicken "
               "für die Einzelansicht.")


def satz_am(cons: pd.DataFrame):
    """Funktion (consultant_id, datum) -> Tagessatz an diesem Tag. Individueller Satz gilt immer,
    sonst der Satz der Position, die an dem Tag galt (Positionswechsel mit Stichtag)."""
    pos = db.positionen()
    psatz = dict(zip(pos["name"], pd.to_numeric(pos["tagessatz"], errors="coerce")))
    ind = dict(zip(cons["id"], pd.to_numeric(cons.get("tagessatz"), errors="coerce")))
    eff = dict(zip(cons["id"], pd.to_numeric(cons["tagessatz_eff"], errors="coerce").fillna(0.0)))
    rolle = db.rolle_am(cons, db.poswechsel())

    def f(cid, d) -> float:
        i = ind.get(cid)
        if i is not None and pd.notna(i) and i > 0:
            return float(i)
        d = d.date() if isinstance(d, dt.datetime) else d
        s_ = psatz.get(rolle(int(cid), d))
        return float(s_) if s_ is not None and pd.notna(s_) else float(eff.get(cid, 0.0))
    return f


def umsatz_auswertung(nur_team: bool = False) -> None:
    """Umsatz je Mitarbeiter und Monat = Projekttage × Tagessatz. Ist = gemeldete VAL, sonst Plan."""
    today = heute()
    cons = db.consultants()
    if pd.to_numeric(cons["tagessatz_eff"], errors="coerce").fillna(0).sum() <= 0:
        st.info("Noch keine Tagessätze hinterlegt. Im Reiter **Team** unter Positionen und Tagessätze eintragen.")
        return
    c1, c2 = st.columns([2, 3])
    bis_m = c1.slider("Monate voraus", 1, 12, 3, key="um_mon")
    start = dt.date(today.year, 1, 1)
    end = logic.month_end(today, bis_m - 1)
    ts = dict(zip(cons["id"], pd.to_numeric(cons["tagessatz_eff"], errors="coerce").fillna(0.0)))
    satz = satz_am(cons)
    akt = logic.month_start(today)
    # Ist = gemeldete VAL; Monate ohne Meldung: Plan (Vergangenheit = "VAL ausstehend")
    v = db.val(start, end)
    v = v[v["consultant_id"].isin(ts)] if not v.empty else v
    gemeldet = (set(zip(v["consultant_id"], v["monat"])) if not v.empty else set()) | logic.GEMELDET
    e = db.entries(start, end, project_only=True)
    e = e[e["art"].isin(logic.PROJEKT_ARTEN) & e["consultant_id"].isin(ts)] if not e.empty else e
    teile = []
    if not v.empty:
        teile.append(pd.DataFrame({"consultant_id": v["consultant_id"], "monat": v["monat"], "status": "VAL gebucht",
                                   "umsatz": [t * satz(c, m_) for t, c, m_ in
                                              zip(v["tage"], v["consultant_id"], v["monat"])]}))
    if not e.empty:
        e = e.assign(monat=e["tag"].map(logic.month_start))
        e = e[[(c, m_) not in gemeldet for c, m_ in zip(e["consultant_id"], e["monat"])]]
        teile.append(pd.DataFrame({"consultant_id": e["consultant_id"], "monat": e["monat"],
                                   "status": ["VAL ausstehend" if m_ < akt else "Plan" for m_ in e["monat"]],
                                   "umsatz": [h / H * satz(c, d) for h, c, d in
                                              zip(e["stunden"], e["consultant_id"], e["tag"])]}))
    if not teile:
        st.info("Keine Projekttage im Zeitraum.")
        return
    e = pd.concat(teile, ignore_index=True)
    months = []
    m = start
    while m <= end:
        months.append(m)
        m = logic.month_start(m, 1)
    mkurz = [logic.MONATE[x.month - 1] + ("" if x.year == start.year else f" {x:%y}") for x in months]
    names = {r.id: _kurzname(r) for r in cons.itertuples()}
    farbe = {"VAL gebucht": WP["navy"], "VAL ausstehend": WP["light"], "Plan": WP["mid"]}
    stati = ("VAL gebucht", "VAL ausstehend", "Plan")

    # Team gesamt, bei mehreren Bereichen je Monat ein Balken je Bereich (Operational Excellence zuerst)
    bers = bereiche_von(cons)
    gruppiert = len(bers) > 1
    e = e.assign(bereich=e["consultant_id"].map(dict(zip(cons["id"], cons["bereich"]))) if gruppiert else "")
    idx = pd.MultiIndex.from_product([months, bers if gruppiert else [""]], names=["monat", "bereich"])
    g = e.groupby(["monat", "bereich", "status"])["umsatz"].sum().unstack(fill_value=0.0).reindex(idx, fill_value=0.0)
    if gruppiert:
        xs = [[logic.month_label(m_) for m_, _ in g.index], [BER_KURZ.get(b, b) for _, b in g.index]]
    else:
        xs = [logic.month_label(m_) for m_, _ in g.index]
    fig = go.Figure()
    for stt in stati:
        if stt in g:
            fig.add_trace(go.Bar(x=xs, y=g[stt], name=stt, marker_color=farbe[stt],
                                 marker_pattern_shape="/" if stt == "VAL ausstehend" else "",
                                 hovertemplate=f"{stt} %{{x}}: %{{y:,.0f}} €<extra></extra>"))
    tot = g.sum(axis=1)
    fig.add_trace(go.Scatter(x=xs, y=tot, mode="text", text=[f"{v / 1000:,.0f} T€" if v else "" for v in tot],
                             textposition="top center", showlegend=False, hoverinfo="skip",
                             textfont=dict(color=WP["navy"], size=11 if gruppiert else 12)))
    if gruppiert:
        teil = " · ".join(f"{BER_KURZ.get(b, b)} {tot.xs(b, level='bereich').sum() / 1000:,.0f} T€" for b in bers)
        titel = f"Umsatz je Monat und Bereich · {teil}".replace(",", ".")
    else:
        titel = f"Umsatz Team je Monat · Σ {tot.sum() / 1000:,.0f} T€".replace(",", ".")
    fig.update_layout(barmode="stack", bargap=0.25 if gruppiert else 0.35, title=dict(text=titel, x=0, font=dict(size=15)))
    fig.update_yaxes(tickformat=",.0f", ticksuffix=" €", rangemode="tozero")
    fig = plotly_layout(fig, 340)
    fig.update_layout(separators=",.", legend=dict(x=1, xanchor="right", y=1.08, traceorder="normal"))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    if nur_team:
        st.caption("Umsatz = Projekttage × Tagessatz der Position. **VAL gebucht** = gemeldete VAL, **VAL ausstehend** = "
                   "vergangener Monat ohne Meldung (mit Plan bewertet), **Plan** = laufender und künftige Monate. "
                   "Interne Tage, Akquise und Abwesenheit erzeugen keinen Umsatz.")
        return
    # Je Mitarbeiter (Kacheln)
    per = e.groupby(["consultant_id", "monat", "status"])["umsatz"].sum()
    summe = e.groupby("consultant_id")["umsatz"].sum().reindex(list(names), fill_value=0.0)
    order = [c for c in cons["id"] if c in summe.index]  # Reihenfolge nach Position
    ncol = 3
    nrow = -(-len(order) // ncol)
    titles = [f"<b>{html.escape(names[c])}</b>  Σ {summe[c] / 1000:,.0f} T€".replace(",", ".") for c in order]
    sf = make_subplots(rows=nrow, cols=ncol, shared_xaxes=True, shared_yaxes=True, subplot_titles=titles,
                       vertical_spacing=0.32 / max(nrow, 1) + 0.03, horizontal_spacing=0.035)
    for i, cid in enumerate(order):
        r, c = i // ncol + 1, i % ncol + 1
        for stt in stati:
            y = [float(per.get((cid, mo, stt), 0.0)) for mo in months]
            sf.add_trace(go.Bar(x=mkurz, y=y, name=stt, marker_color=farbe[stt], showlegend=(i == 0),
                                marker_pattern_shape="/" if stt == "VAL ausstehend" else "",
                                legendgroup=stt, hovertemplate=f"<b>{html.escape(names[cid])}</b><br>{stt} "
                                                               "%{x}: %{y:,.0f} €<extra></extra>"), row=r, col=c)
    sf.update_layout(barmode="stack", bargap=0.3, height=80 + 200 * nrow, margin=dict(l=10, r=10, t=60, b=10),
                     plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF",
                     font=dict(family=FONT, color=WP["navy"], size=12),
                     legend=dict(orientation="h", yanchor="bottom", y=1.03, x=1, xanchor="right",
                                 traceorder="normal"), separators=",.",
                     title=dict(text="Umsatz je Mitarbeiter und Monat", x=0, font=dict(size=15)))
    sf.update_yaxes(tickformat="~s", ticksuffix=" €", gridcolor=WP["xlgrey"], zeroline=False,
                    tickfont=dict(size=10), nticks=4)
    sf.update_xaxes(showgrid=False, linecolor=WP["lgrey"], tickfont=dict(size=10), tickangle=0)
    sf.update_annotations(font=dict(size=13, color=WP["navy"], family=FONT))
    for a in sf.layout.annotations:
        a.update(x=a.x - (1 / ncol) / 2 + 0.01, xanchor="left")
    st.plotly_chart(sf, width="stretch", config={"displayModeBar": False})
    st.caption("Umsatz = Projekttage × Tagessatz. **VAL gebucht** = gemeldete VAL-Tage (Reiter VAL buchen). "
               "**VAL ausstehend** = vergangener Monat ohne VAL-Meldung, vorläufig mit Plan bewertet. **Plan** = laufender "
               "und künftige Monate. Interne Tage, Urlaub usw. erzeugen keinen Umsatz. Nur für Admins sichtbar.")


def auswertung_auslastung() -> None:
    """Meeting-Modus: das Team in Reihenfolge der Position durchgehen."""
    today = heute()
    ss = st.session_state
    c1, c2 = st.columns([3, 2])
    gran = c1.radio("Granularität", list(logic.GRANULARITAETEN), format_func=logic.GRANULARITAETEN.get,
                    horizontal=True, key="aw_gran")
    monate = c2.slider("Horizont (Monate)", 1, 6, 3, key="aw_mon")
    start = logic.monday(today) if gran != "Monat" else logic.month_start(today)
    end = logic.month_end(today, monate - 1)
    cons = db.consultants()
    fact = logic.build_fact(start, end, cons, db.entries(start, end))
    if fact.empty:
        st.info("Keine Daten im Zeitraum.")
        return
    team = logic.aggregate(fact, gran, today, by_consultant=False)
    pers = logic.aggregate(fact, gran, today, by_consultant=True)
    periods = team["p_label"].tolist()
    plab = person_label(cons)
    avg = {n: logic.kpi(fact[fact["name"] == n]) for n in cons["name"]}
    order = list(cons["name"])  # Reihenfolge nach Position (Hierarchie)
    sel = ss.get("aw_sel") if ss.get("aw_sel") in order else None

    # ---------------- Navigation durch das Team
    n = st.columns([1.3, 1.3, 1.3, 5], vertical_alignment="center")
    n[0].button("◀ Vorherige/r", on_click=_aw_step, args=(order, -1), width="stretch")
    n[1].button("Nächste/r ▶", on_click=_aw_step, args=(order, 1), type="primary", width="stretch")
    n[2].button("Ganzes Team", on_click=_aw_all, disabled=sel is None, width="stretch")
    if sel:
        n[3].markdown(f"**{html.escape(plab.get(sel, sel))}** · Platz {order.index(sel) + 1} von {len(order)} · "
                      f"Ø {fmt_pct(avg[sel])}")
    else:
        n[3].markdown("**Team gesamt** · Zeile in der Tabelle anklicken oder mit **Nächste/r** der Hierarchie "
                      "nach durchgehen")

    # ---------------- Liniendiagramm: ganzes Team als Kacheln, sonst die ausgewählte Person
    if not sel:
        team_small_multiples(pers, order, {r.name: _kurzname(r) for r in cons.itertuples()}, periods, avg,
                             ziel_von(cons))
    fig = go.Figure()
    if sel:
        d = pers[pers["name"] == sel]
        y, name = d["auslastung"], plab.get(sel, sel)
        x = d["p_label"]
    else:
        y, name, x = team["auslastung"], "Team", team["p_label"]
    fig.add_trace(go.Scatter(x=x, y=y, name=name, mode="lines+markers+text",
                             text=[fmt_pct(v) for v in y], textposition="top center",
                             line=dict(color=WP["navy"], width=4), marker=dict(size=9),
                             textfont=dict(color=WP["navy"], size=12)))
    fig.add_hline(y=1.0, line_color=WP["alert"], line_width=1, line_dash="dot",
                  annotation_text="100 %", annotation_font_color=WP["alert"])
    z_ = ziel_von(cons).get(sel, ZIEL) if sel else team_ziel(cons)
    fig.add_hline(y=z_, line_dash="dash", line_color=WP["grey"],
                  annotation_text=f"Ziel {z_:.0%}", annotation_font_color=WP["grey"])
    fig.update_xaxes(categoryorder="array", categoryarray=periods)
    fig.update_yaxes(rangemode="tozero")
    fig.update_layout(showlegend=False, title=dict(text=f"Auslastung {name}", x=0, font=dict(size=15)))
    if sel:
        st.plotly_chart(plotly_layout(fig, 360, pct=True), width="stretch")

    # ---------------- Matrix (anklickbar)
    sub("Auslastung je Berater, nach Position (Zeile anklicken)")
    pv = pers.pivot(index="name", columns="p_label", values="auslastung").reindex(index=order, columns=periods)
    pv.insert(0, "Ø", [avg[x] for x in order])
    pv.index = [plab.get(x, x) for x in order]
    pv.index.name = "Berater"
    sel_lab = plab.get(sel, sel) if sel else None
    sty = styled_pct(pv).apply(
        lambda r: ["font-weight:800; text-decoration:underline" if r.name == sel_lab else ""] * len(r), axis=1)
    key = f"aw_df_{ss.get('aw_ver', 0)}"
    st.dataframe(sty, width="stretch", height=38 + 35 * len(pv), key=key, on_select=lambda: _aw_pick(key, order),
                 selection_mode="single-row")

    # ---------------- Detail des ausgewählten Beraters
    if not sel:
        return
    cid = int(cons.loc[cons["name"] == sel, "id"].iloc[0])
    sub(f"{plab.get(sel, sel)}: Was steht an?")
    wk = st.segmented_control("Woche", ["Diese Woche", "Nächste Woche", "Übernächste Woche"],
                              default="Diese Woche", key="aw_wk", label_visibility="collapsed")
    off = {"Nächste Woche": 1, "Übernächste Woche": 2}.get(wk or "", 0)
    ws = logic.monday(today) + dt.timedelta(weeks=off)
    st.caption(f"KW {ws.isocalendar().week:02d} · {ws:%d.%m.} bis {ws + dt.timedelta(days=4):%d.%m.%Y}")
    week_readonly(cid, ws)
    sub(f"{plab.get(sel, sel)}: Projekte und offene Beratertage")
    member_projects_table(cid)


def master_view() -> None:
    """W&P-Folienmaster für den PowerPoint-Export: liegt in der Datenbank, nicht im öffentlichen Repository."""
    sub("E-Mail-Adressen W&P für Outlook-Einladungen")
    c1, c2 = st.columns([1, 2], vertical_alignment="bottom")
    dom = c1.text_input("E-Mail-Domain", value=_s(db.einstellung("wp_mail_domain")), key="wp_dom",
                        placeholder="firma.de", help="Adressen werden als vorname.nachname@domain aus dem vollen "
                                                     "Namen im Reiter Team gebildet.")
    if c2.button("Domain speichern", key="wp_dom_ok"):
        db.set_einstellung("wp_mail_domain", dom.strip().lstrip("@"))
        st.toast("✓ Domain gespeichert")
    st.caption("Ohne Domain stehen W&P-Kollegen nur mit Namen im Termin, nicht als eingeladene Teilnehmer.")
    sub("W&P-Folienmaster für PowerPoint-Exporte")
    akt = db.einstellung("pp_master")
    c1, c2 = st.columns([1, 3], vertical_alignment="center")
    c1.markdown("✓ Master hinterlegt" if akt else "Noch kein Master hinterlegt")
    up = c2.file_uploader("Folienmaster (.pptx)", type=["pptx"], key="pp_master_up")
    if up is not None and st.button("Master übernehmen", key="pp_master_save", type="primary"):
        try:
            from pptx import Presentation
            Presentation(io.BytesIO(up.getvalue()))
        except Exception:
            st.error("Die Datei ist keine gültige PowerPoint-Datei.")
            return
        db.set_einstellung("pp_master", "data:application/pptx;base64," + base64.b64encode(up.getvalue()).decode())
        st.rerun()
    if akt and st.button("Master entfernen", key="pp_master_del", type="tertiary"):
        db.set_einstellung("pp_master", None)
        st.rerun()


def wp_logo_view() -> None:
    """W&P-Logo für PDF-Exporte (Projektplan): einmal hochladen, liegt in der Datenbank, nicht im Code."""
    sub("W&P-Logo für PDF-Exporte")
    akt = db.einstellung("wp_logo")
    c1, c2 = st.columns([1, 3], vertical_alignment="center")
    if akt:
        c1.markdown(f"<img src='{akt}' style='max-height:48px;max-width:100%'>", unsafe_allow_html=True)
    else:
        c1.caption("Noch kein Logo. Im PDF steht dann der Schriftzug.")
    up = c2.file_uploader("PNG oder JPG, möglichst mit transparentem Hintergrund", type=["png", "jpg", "jpeg"],
                          key="wp_logo_up")
    if up is not None and st.button("Logo übernehmen", key="wp_logo_save", type="primary"):
        mime = "image/png" if up.name.lower().endswith("png") else "image/jpeg"
        db.set_einstellung("wp_logo", f"data:{mime};base64,{base64.b64encode(up.getvalue()).decode()}")
        st.rerun()
    if akt and st.button("Logo entfernen", key="wp_logo_del", type="tertiary"):
        db.set_einstellung("wp_logo", None)
        st.rerun()


def kunden_logos() -> None:
    cl = db.clients(active_only=False)
    cl.insert(1, "vorschau", [logo(r.name, r.domain, r.logo) for r in cl.itertuples()])
    cl["aktiv"] = cl["aktiv"].astype(bool)
    ed = st.data_editor(cl.drop(columns=["logo"]), hide_index=True, width="stretch",
                        num_rows="dynamic", key="ed_clients", column_config={
                            "id": None,
                            "vorschau": st.column_config.ImageColumn("Logo", width="small"),
                            "name": st.column_config.TextColumn("Kunde", required=True),
                            "domain": st.column_config.TextColumn("Domain (für Logo)"),
                            "aliases": st.column_config.TextColumn("Aliasse (Komma getrennt)"),
                            "aktiv": st.column_config.CheckboxColumn("Aktiv")},
                        disabled=["vorschau"])
    if st.button("Kunden speichern", type="primary"):
        db.save_table("clients", ["name", "domain", "aliases", "aktiv"],
                      ed.assign(aktiv=ed["aktiv"].fillna(True).astype(int)), cl)
        st.session_state.pop("ed_clients", None)
        st.rerun()

    sub("Eigenes Logo hochladen (überschreibt automatisches Logo)")
    c1, c2 = st.columns(2)
    wahl = c1.selectbox("Kunde", cl["name"].tolist(), index=None, key="logo_kunde")
    up = c2.file_uploader("PNG, JPG oder SVG", type=["png", "jpg", "jpeg", "svg"])
    b1, b2 = st.columns([1, 5])
    if b1.button("Logo setzen", disabled=not (wahl and up)):
        mime = "image/svg+xml" if up.name.lower().endswith(".svg") else up.type
        db.set_logo(int(cl[cl["name"] == wahl]["id"].iloc[0]),
                    f"data:{mime};base64,{base64.b64encode(up.getvalue()).decode()}")
        st.rerun()
    if b2.button("Automatisches Logo wiederherstellen", disabled=not wahl):
        db.set_logo(int(cl[cl["name"] == wahl]["id"].iloc[0]), None)
        st.rerun()


def anlegen_mitarbeiter() -> None:
    cons_all = db.consultants(active_only=False)
    if not is_admin():
        admins = ", ".join(sorted(ADMINS)) or "Admin"
        st.info(f"Neue Mitarbeiter legt der Admin an ({admins}).")
        st.dataframe(db.consultants()[["name", "vollname", "rolle"]].map(_s), hide_index=True, width="stretch",
                     column_config={"name": "Kürzel", "vollname": "Name", "rolle": "Rolle"})
        return
    sub("Neuen Mitarbeiter anlegen")
    c1, c2, c3 = st.columns([1, 2, 2])
    kz = c1.text_input("Kürzel (Login)", key="nm_kz", max_chars=12, placeholder="z. B. abc")
    vn = c2.text_input("Vollständiger Name", key="nm_vn")
    ro = c3.selectbox("Rolle", ROLLEN, index=0, accept_new_options=True, key="nm_ro")
    exists = kz.strip().lower() in {str(x).lower() for x in cons_all["name"]}
    if exists:
        st.caption("Kürzel existiert bereits. Anlegen reaktiviert bzw. aktualisiert den Eintrag.")
    if st.button("Mitarbeiter anlegen", type="primary", disabled=not kz.strip(), key="nm_go"):
        _, neu = db.create_consultant(kz, vn.strip(), ro or "")
        for k in ("nm_kz", "nm_vn"):
            st.session_state.pop(k, None)
        st.session_state["nm_done"] = (f"**{kz.strip()}** {'angelegt' if neu else 'reaktiviert'}. "
                                       "Login ab sofort mit dem Team-Passwort möglich.")
        st.rerun()
    if st.session_state.get("nm_done"):
        st.success(st.session_state.pop("nm_done"))

    sub("Team bearbeiten")
    team_editor()

    with st.expander("Admin: Planungsdaten zurücksetzen (z. B. Demo-Daten vor dem Echtstart löschen)"):
        st.warning("Löscht **alle Buchungen, Projekte und Kunden** unwiderruflich. Das Team bleibt erhalten.")
        ok = st.text_input("Zur Bestätigung LÖSCHEN eintippen", key="reset_ok")
        if st.button("Alles zurücksetzen", disabled=ok != "LÖSCHEN", key="reset_go"):
            db.reset_planning()
            st.session_state.pop("reset_ok", None)
            st.success("Planungsdaten gelöscht.")
def team_editor() -> None:
    c = db.consultants(active_only=False)
    c["aktiv"] = c["aktiv"].astype(bool)
    c = c[["id", "name", "vollname", "rolle", "sort", "aktiv"]]
    for col in ("vollname", "rolle"):
        c[col] = c[col].map(_s)
    ed = st.data_editor(c, hide_index=True, width="stretch", num_rows="dynamic", key="ed_team",
                        column_config={"id": None,
                                       "name": st.column_config.TextColumn("Kürzel (Login)", required=True),
                                       "vollname": "Name",
                                       "rolle": st.column_config.SelectboxColumn("Rolle", options=ROLLEN),
                                       "sort": st.column_config.NumberColumn("Reihenfolge", step=1),
                                       "aktiv": st.column_config.CheckboxColumn("Aktiv")})
    if st.button("Team speichern", type="primary", key="team_save"):
        db.save_table("consultants", ["name", "vollname", "rolle", "sort", "aktiv"],
                      ed.assign(aktiv=ed["aktiv"].fillna(True).astype(int)), c)
        st.session_state.pop("ed_team", None)
        st.rerun()


def _eur(v) -> str:
    return f"{float(v):,.0f} €".replace(",", ".")


def _pos_liste() -> list[str]:
    return db.positionen()["name"].tolist()


@st.dialog("Mitarbeiter", width="medium")
def ma_dialog(cid: int | None) -> None:
    """Anlegen (cid None) oder bearbeiten. Tagessatz kommt aus der Position, optional individuell."""
    ss = st.session_state
    pos = db.positionen()
    satz = dict(zip(pos["name"], pos["tagessatz"]))
    zmap = dict(zip(pos["name"], pos["zielauslastung"]))
    plist = pos["name"].tolist()
    r = None
    if cid is not None:
        cons = db.consultants(active_only=False)
        r = cons[cons["id"] == cid].iloc[0]
    k = f"{cid or 'neu'}"
    vn = st.text_input("Vor- und Nachname", _s(r["vollname"]) if r is not None else "", key=f"ma_vn_{k}")
    vorschlag = db.suggest_kuerzel(vn) if (r is None and vn.strip()) else ""
    kz = st.text_input("Kürzel (Login)", r["name"] if r is not None else vorschlag, key=f"ma_kz_{k}_{vorschlag}",
                       max_chars=12, help="Mit diesem Kürzel meldet sich die Person an.")
    rolle_alt = _s(r["rolle"]) if r is not None else "Consultant"
    if rolle_alt and rolle_alt not in plist:
        plist = plist + [rolle_alt]
    rolle = st.selectbox("Position", plist, index=plist.index(rolle_alt) if rolle_alt in plist else 0,
                         key=f"ma_ro_{k}",
                         format_func=lambda p: p + (f"  ·  {_eur(satz[p])}" if pd.notna(satz.get(p)) else "")
                         + (f"  ·  Ziel {zmap[p]:.0%}" if pd.notna(zmap.get(p)) else ""))
    ber_alt = _s(r.get("bereich")) if r is not None else ""
    ber_alt = ber_alt or db.BEREICHE[0]
    blist = db.BEREICHE + ([ber_alt] if ber_alt not in db.BEREICHE else [])
    bereich = st.segmented_control("Bereich", blist, default=ber_alt, key=f"ma_be_{k}") or ber_alt
    ind_alt = float(r["tagessatz"]) if r is not None and pd.notna(r.get("tagessatz")) and r["tagessatz"] else None
    abw = st.toggle("Abweichender Tagessatz", value=ind_alt is not None, key=f"ma_abw_{k}")
    ind = None
    if abw:
        ind = st.number_input("Individueller Tagessatz (€)", min_value=0, step=50,
                              value=int(ind_alt or satz.get(rolle) or 0), key=f"ma_ts_{k}")
    else:
        s_ = satz.get(rolle)
        st.caption(f"Tagessatz laut Position: **{_eur(s_)}**" if pd.notna(s_) else
                   "Für diese Position ist noch kein Tagessatz hinterlegt (unten unter Positionen).")
    ein_alt = _datum(r, "eintritt") if r is not None else None
    aus_alt = r.get("austritt") if r is not None else None
    aus_alt = aus_alt if aus_alt is not None and pd.notna(aus_alt) else None
    austritt, loeschen = aus_alt, False
    support = rolle in db.SUPPORT_ROLLEN
    if support:
        # Praktikanten und Werkstudenten: nur der Zeitraum, keine Planung, keine Auswertungen
        st.caption("Praktikanten und Werkstudenten planen keine Tage. In der Gesamtübersicht steht nur, "
                   "wer von wann bis wann dabei ist.")
        c1, c2 = st.columns(2)
        eintritt = c1.date_input("Von", value=ein_alt, format="DD.MM.YYYY", key=f"ma_ein_{k}")
        austritt = c2.date_input("Bis", value=aus_alt, format="DD.MM.YYYY", key=f"ma_aus_s_{k}",
                                 min_value=eintritt if eintritt else None)
    else:
        eintritt = st.date_input("Eintritt (optional, für Neueinsteiger)", value=ein_alt, format="DD.MM.YYYY",
                                 key=f"ma_ein_{k}",
                                 help="Erster Arbeitstag. Die Person erscheint sofort im Team, planbar und in der "
                                      "Auslastung erst ab diesem Tag. Leer lassen bei bestehenden Mitarbeitern.")
    if cid is not None and not support:
        gek = st.toggle("Gekündigt", value=aus_alt is not None, key=f"ma_gek_{k}",
                        help="Ab dem Tag nach dem Austritt wird nicht mehr geplant und die Person zählt in keiner "
                             "Auslastung mehr. Bis Jahresende bleibt sie in Team und Auswertungen sichtbar, danach "
                             "steht sie unter Ehemalige. Gelöscht wird nichts.")
        if gek:
            austritt = st.date_input("Letzter Arbeitstag", value=aus_alt or heute(), format="DD.MM.YYYY",
                                     key=f"ma_aus_{k}")
            e_nach = db.entries(austritt + dt.timedelta(days=1), dt.date(2100, 1, 1), consultant_id=cid)
            if len(e_nach):
                loeschen = True
                tage = float(e_nach["stunden"].sum()) / H
                st.caption(f"Nach dem Austritt sind noch **{bt(tage)} Tage** eingeplant. Sie werden beim Speichern "
                           "entfernt und stehen in den Projekten wieder als Restbudget zur Verfügung.")
        else:
            austritt = None
    st.write("")
    b1, b2 = st.columns(2)
    if b1.button("Speichern", type="primary", width="stretch", disabled=not kz.strip(), key=f"ma_save_{k}"):
        alle = db.consultants(active_only=False)
        dup = alle[(alle["name"].str.lower() == kz.strip().lower()) & (alle["id"] != (cid or -1))]
        if not dup.empty:
            st.error(f"Kürzel **{kz.strip()}** ist schon vergeben.")
            return
        if cid is None:
            neu_id, _ = db.create_consultant(kz, vn.strip(), rolle, None)
            db.update_consultant(neu_id, kz, vn, rolle, ind, True, bereich)
            db.set_eintritt(neu_id, eintritt)
            if support and austritt:
                db.set_austritt(neu_id, austritt, False)
            hinweis = "" if TEAM_PW or support else (f" Login: in den Streamlit-Secrets unter [users] die Zeile "
                                          f"`{kz.strip()} = \"Passwort\"` ergänzen.")
            ss["team_msg"] = f"✓ {vn.strip() or kz.strip()} angelegt.{hinweis}"
        else:
            db.update_consultant(cid, kz, vn, rolle, ind, True, bereich)
            if eintritt != ein_alt:
                db.set_eintritt(cid, eintritt)
            n_del = db.set_austritt(cid, austritt, loeschen) if austritt != aus_alt or loeschen else 0
            zus = (f" Austritt {austritt:%d.%m.%Y}" + (f", {n_del} geplante Tage danach entfernt und zurück ins "
                                                       "Restbudget" if n_del else "") + "." if austritt else "")
            if support:
                zus = (f" Zeitraum {eintritt:%d.%m.%Y} bis {austritt:%d.%m.%Y}." if eintritt and austritt else "")
            ss["team_msg"] = f"✓ {vn.strip() or kz.strip()} gespeichert.{zus}"
        st.rerun()
    if b2.button("Abbrechen", width="stretch", key=f"ma_cancel_{k}"):
        st.rerun()
    if cid is not None:
        st.divider()
        if not support:
            poswechsel_block(cid, r, k, plist, satz, zmap)
            st.divider()
            auszeit_block(cid, r, k)
            st.divider()
        if st.button("Sofort aus der Anzeige entfernen", type="tertiary", key=f"ma_deact_{k}",
                     help="Für Fälle ohne Austrittsdatum: verschwindet sofort aus Auswahl und Auswertungen. "
                          "Die Historie bleibt erhalten, Reaktivieren unter Ehemalige."):
            db.update_consultant(cid, r["name"], _s(r["vollname"]), _s(r["rolle"]), ind_alt, False)
            ss["team_msg"] = f"{_s(r['vollname']) or r['name']} deaktiviert."
            st.rerun()


AUSZEIT_LABEL = {"Elternzeit": "👶 Elternzeit", "Sabbatical": "⛵ Sabbatical", "Krank": "🤒 Längere Krankheit"}


def auszeit_block(cid: int, r, k: str) -> None:
    """Längere Auszeiten im Mitarbeiter-Dialog: Elternzeit, Sabbatical, längere Krankheit von bis."""
    ss = st.session_state
    name = _s(r["vollname"]) or r["name"]
    st.markdown("**Längere Auszeit** <span style='color:#888'>· Elternzeit, Sabbatical, längere Krankheit</span>",
                unsafe_allow_html=True)
    for i, (art, von, bis, n) in enumerate(db.auszeiten(cid)):
        c1, c2 = st.columns([4, 1.3], vertical_alignment="center")
        c1.markdown(f"{AUSZEIT_LABEL.get(art, art)} · {von:%d.%m.%Y} bis {bis:%d.%m.%Y} "
                    f"<span style='color:{WP['grey']}'>· {n} Arbeitstage</span>", unsafe_allow_html=True)
        if c2.button("Entfernen", key=f"ez_del_{k}_{i}", type="tertiary", width="stretch"):
            db.delete_elternzeit(cid, von, bis, art)
            ss["team_msg"] = f"✓ {AUSZEIT_LABEL.get(art, art)} {von:%d.%m.%Y} bis {bis:%d.%m.%Y} bei {name} entfernt."
            st.rerun()
    art = st.segmented_control("Art", list(db.AUSZEIT_ARTEN), default="Elternzeit", key=f"ez_art_{k}",
                               format_func=lambda a: AUSZEIT_LABEL.get(a, a)) or "Elternzeit"
    c1, c2 = st.columns(2)
    von = c1.date_input("Von", value=None, format="DD.MM.YYYY", key=f"ez_von_{k}")
    bis = c2.date_input("Bis", value=None, format="DD.MM.YYYY", key=f"ez_bis_{k}",
                        min_value=von if von else None)
    if von and bis and bis >= von:
        tage = logic.workdays(von, bis)
        e = db.entries(von, bis, consultant_id=cid)
        pt = float(e.loc[e["project_id"].notna(), "stunden"].sum()) / H if not e.empty else 0.0
        st.caption(f"**{len(tage)} Arbeitstage** ohne Feiertage. Alles, was in dem Zeitraum geplant ist, wird ersetzt"
                   + (f": **{bt(pt)} Projekttage** gehen ins Restbudget der Projekte zurück." if pt > 0.01 else "."))
    if st.button(f"{AUSZEIT_LABEL.get(art, art)} eintragen", key=f"ez_add_{k}",
                 disabled=not (von and bis and bis >= von), width="stretch"):
        n, pt = db.set_auszeit(cid, von, bis, ss.user, art)
        ss["team_msg"] = (f"✓ {AUSZEIT_LABEL.get(art, art)} {von:%d.%m.%Y} bis {bis:%d.%m.%Y} bei {name} eingetragen "
                          f"({n} Tage)." + (f" {bt(pt)} Projekttage zurück ins Restbudget." if pt > 0.01 else ""))
        st.rerun()


def poswechsel_block(cid: int, r, k: str, plist: list[str], satz: dict, zmap: dict) -> None:
    """Positionswechsel mit Stichtag: ab dem Tag gelten neue Position, Tagessatz und Zielauslastung."""
    ss = st.session_state
    name = _s(r["vollname"]) or r["name"]
    st.markdown("**📈 Positionswechsel**", unsafe_allow_html=True)
    w = db.poswechsel(cid)
    for x in w.itertuples():
        c1, c2 = st.columns([4, 1.3], vertical_alignment="center")
        status = "übernommen" if int(x.angewendet or 0) else "geplant"
        c1.markdown(f"ab {x.ab:%d.%m.%Y}: {html.escape(_s(x.rolle_alt) or 'ohne Position')} → "
                    f"**{html.escape(x.rolle)}** <span style='color:{WP['grey']}'>· {status}</span>",
                    unsafe_allow_html=True)
        if not int(x.angewendet or 0) and c2.button("Entfernen", key=f"pw_del_{k}_{x.id}", type="tertiary",
                                                     width="stretch"):
            db.delete_poswechsel(int(x.id))
            ss["team_msg"] = f"✓ Geplanter Positionswechsel bei {name} entfernt."
            st.rerun()
    akt = _s(r["rolle"])
    ziele = [p for p in plist if p != akt]
    if not ziele:
        st.caption("Unter Positionen ist noch keine weitere Position angelegt.")
        return
    c1, c2 = st.columns([1.6, 1])
    neu = c1.selectbox("Neue Position", ziele, key=f"pw_ro_{k}",
                       format_func=lambda p: p + (f"  ·  {_eur(satz[p])}" if pd.notna(satz.get(p)) else "")
                       + (f"  ·  Ziel {zmap[p]:.0%}" if pd.notna(zmap.get(p)) else ""))
    ab = c2.date_input("Gültig ab", value=None, format="DD.MM.YYYY", key=f"pw_ab_{k}")
    st.caption("Bis zum Stichtag gelten alte Position, Tagessatz und Zielauslastung, ab dann die neuen. Der Umsatz "
               "vergangener Monate bleibt mit dem alten Tagessatz bewertet.")
    if st.button("Positionswechsel speichern", key=f"pw_add_{k}", disabled=ab is None, width="stretch"):
        db.add_poswechsel(cid, ab, neu, ss.user)
        db.apply_poswechsel(heute())
        ss["team_msg"] = f"✓ {name}: ab {ab:%d.%m.%Y} {neu}."
        st.rerun()


def page_team() -> None:
    """Team pflegen: einfache Karten, Bearbeiten per Klick, Tagessätze je Position."""
    header("Team", "Mitarbeiter, Positionen und Tagessätze")
    ss = st.session_state
    if ss.get("team_msg"):
        st.success(ss.pop("team_msg"))
    cons = db.consultants(support=True)
    pw_all = db.poswechsel()
    sub(f"Aktives Team ({len(cons)})")
    open_id = "x"
    gruppen = [(b, list(cons[cons["bereich"] == b].itertuples())) for b in bereiche_von(cons)] or [("", [])]
    gruppen[-1][1].append("neu")
    for b, karten in gruppen:
        if b:
            st.markdown(f"<div style='margin:.6rem 0 .3rem;font-weight:700;color:{ber_farbe(b)}'>{html.escape(b)} "
                        f"<span style='color:{WP['grey']};font-weight:400'>· "
                        f"{sum(1 for x in karten if x != 'neu')}</span></div>", unsafe_allow_html=True)
        for i in range(0, len(karten), 3):
            cols = st.columns(3)
            for col, r in zip(cols, karten[i:i + 3]):
                with col.container(border=True):
                    if r == "neu":
                        st.markdown("<div class='pc-add' style='min-height:74px'><b>＋ Neuer Mitarbeiter</b>"
                                    "<span>Name, Position, fertig.</span></div>", unsafe_allow_html=True)
                        if st.button("Anlegen", key="ma_new", width="stretch", type="primary"):
                            open_id = None
                        continue
                    ind = pd.notna(r.tagessatz) and r.tagessatz
                    satz = (f"{_eur(r.tagessatz_eff)} <span style='color:{WP['grey']}'>"
                            f"({'individuell' if ind else 'Position'})</span>" if pd.notna(r.tagessatz_eff)
                            else f"<span style='color:{WP['grey']}'>kein Tagessatz</span>")
                    zl = r.ziel_position if pd.notna(r.ziel_position) and r.ziel_position else ZIEL
                    aus = (f" <span style='color:{WP['grey']};font-weight:600;font-size:.8rem'>· gekündigt, "
                           f"{austritt_txt(r)}</span>" if austritt_txt(r) and not r.support else "")
                    hinw = []
                    ein = _datum(r, "eintritt")
                    if r.support:
                        a_ = _datum(r, "austritt")
                        hinw.append("🎓 " + (f"{ein:%d.%m.%y} bis {a_:%d.%m.%y}" if ein and a_ else
                                             f"ab {ein:%d.%m.%y}" if ein else f"bis {a_:%d.%m.%y}" if a_ else
                                             "Zeitraum fehlt"))
                    elif ein and ein > heute():
                        hinw.append(f"👋 Start am {ein:%d.%m.%y}")
                    ez = next(((a_, v, b_) for a_, v, b_, _ in db.auszeiten(int(r.id)) if b_ >= heute()), None)
                    if ez:
                        hinw.append(f"{AUSZEIT_LABEL.get(ez[0], ez[0])} {ez[1]:%d.%m.%y} bis {ez[2]:%d.%m.%y}")
                    pw = pw_all[(pw_all["consultant_id"] == r.id) & (pw_all["angewendet"].fillna(0).astype(int) == 0)]
                    if not pw.empty:
                        hinw.append(f"📈 ab {pw.iloc[0]['ab']:%d.%m.%y} {html.escape(pw.iloc[0]['rolle'])}")
                    hinw_html = "".join(f"<span style='color:{WP['mid']};font-size:.78rem;margin-top:2px'>{h_}</span>"
                                        for h_ in hinw)
                    st.markdown(f"<div class='pc-h'><div><b>{html.escape(_s(r.vollname) or r.name)}</b>{aus}"
                                f"<span>{html.escape(r.name)} · {html.escape(_s(r.rolle) or 'ohne Position')}</span>"
                                f"{hinw_html}</div></div><div class='pc-f' style='font-size:.85rem'>Tagessatz {satz} · "
                                f"Ziel {zl:.0%}</div>", unsafe_allow_html=True)
                    if st.button("✏️ Bearbeiten", key=f"ma_ed_{r.id}", width="stretch"):
                        open_id = int(r.id)
    if open_id != "x":
        ma_dialog(open_id)

    # ---------------- Positionen & Tagessätze
    sub("Positionen: Tagessatz und Zielauslastung")
    st.caption("Tagessatz und Zielauslastung hängen an der Position. Wer eine abweichende Vereinbarung beim "
               "Tagessatz hat, bekommt beim Mitarbeiter einen individuellen Satz. Die Zielauslastung erscheint als "
               f"gestrichelte Linie in den Auslastungsdiagrammen (ohne Eintrag: Standard {ZIEL:.0%}).")
    pos = db.positionen()
    n_per = {p: int((cons["rolle"] == p).sum()) for p in pos["name"]}
    with st.form("pos_form", border=True):
        h = st.columns([2.2, 1.4, 1.4])
        h[0].markdown("**Position**")
        h[1].markdown("**Tagessatz (€)**")
        h[2].markdown("**Zielauslastung (%)**")
        werte = {}
        for p in pos.itertuples():
            c = st.columns([2.2, 1.4, 1.4], vertical_alignment="center")
            c[0].markdown(f"{html.escape(p.name)} <span style='color:{WP['grey']}'>· {n_per.get(p.name, 0)} "
                          f"{'Person' if n_per.get(p.name, 0) == 1 else 'Personen'}</span>", unsafe_allow_html=True)
            ts = c[1].number_input("Tagessatz", min_value=0, step=50, label_visibility="collapsed",
                                   value=int(p.tagessatz) if pd.notna(p.tagessatz) else 0, key=f"pos_{p.name}")
            zl = c[2].number_input("Ziel", min_value=0, max_value=150, step=5, label_visibility="collapsed",
                                   value=int(round(p.zielauslastung * 100)) if pd.notna(p.zielauslastung)
                                   else int(round(ZIEL * 100)), key=f"posz_{p.name}")
            werte[p.name] = (ts, zl)
        st.write("")
        c = st.columns([2.2, 1.4, 1.4])
        neu_n = c[0].text_input("Neue Position (optional)", key="pos_new_n", placeholder="z. B. Principal")
        neu_s = c[1].number_input("Tagessatz", min_value=0, step=50, value=0, key="pos_new_s")
        neu_z = c[2].number_input("Zielauslastung", min_value=0, max_value=150, step=5,
                                  value=int(round(ZIEL * 100)), key="pos_new_z")
        if st.form_submit_button("Speichern", type="primary"):
            for p in pos.itertuples():
                ts, zl = werte[p.name]
                db.save_position(p.name, float(ts) or None, int(p.sort), (zl / 100) or None)
            if neu_n.strip():
                db.save_position(neu_n, float(neu_s) or None, None, (neu_z / 100) or None)
            ss["team_msg"] = "✓ Positionen gespeichert."
            st.rerun()

    # ---------------- Ehemalige
    alle = db.consultants(active_only=False)
    weg = alle[~alle["id"].isin(cons["id"])]
    if not weg.empty:
        with st.expander(f"Ehemalige Mitarbeiter ({len(weg)})"):
            for r in weg.itertuples():
                c1, c2 = st.columns([4, 1], vertical_alignment="center")
                c1.markdown(f"{html.escape(_s(r.vollname) or r.name)} · {html.escape(r.name)} · "
                            f"{html.escape(_s(r.rolle))}" + (f" · {austritt_txt(r)}" if austritt_txt(r) else ""))
                if c2.button("Reaktivieren", key=f"ma_re_{r.id}", width="stretch"):
                    db.update_consultant(int(r.id), r.name, _s(r.vollname), _s(r.rolle),
                                         r.tagessatz if pd.notna(r.tagessatz) else None, True)
                    db.set_austritt(int(r.id), None)
                    st.rerun()


MONATE_LANG = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
               "November", "Dezember"]


def _monat_lang(m: dt.date) -> str:
    return f"{MONATE_LANG[m.month - 1]} {m.year}"


def _val_keep() -> None:
    ss = st.session_state
    if not ss.get("val_wer"):
        ss.val_wer = ss.get("val_last")


def page_val() -> None:
    """VAL (verrechenbare Arbeitsleistung) je Projekt und Monat für ein ganzes Jahr, wie im CRM."""
    today = heute()
    ss = st.session_state
    header("VAL buchen", "Gebuchte verrechenbare Tage je Projekt und Monat")
    cons = db.consultants()
    if cons.empty:
        st.info("Noch keine Mitarbeiter angelegt.")
        return
    names = cons["name"].tolist()
    lab = {r.name: _vorname_label(r) for r in cons.itertuples()}
    c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
    if is_admin() or str(ss.get("user", "")).lower() in VAL_ALLE:
        if ss.get("val_wer") not in names:
            ss.val_wer = ss.user if ss.user in names else names[0]
        with c1:
            st.pills("Mitarbeiter", names, format_func=lambda n: lab.get(n, n), key="val_wer",
                     selection_mode="single", on_change=_val_keep)
    else:
        if ss.user not in names:
            st.warning(f"Dein Kürzel **{ss.user}** ist im Team nicht angelegt. Bitte den Admin ansprechen.")
            return
        ss.val_wer = ss.user
        c1.markdown(f"**{html.escape(lab.get(ss.user, ss.user))}**")
    jahr = c2.selectbox("Jahr", [today.year - 1, today.year, today.year + 1], index=1, key="val_jahr")
    wer = ss.val_wer
    ss.val_last = wer
    cid = int(cons.loc[cons["name"] == wer, "id"].iloc[0])
    monate = [dt.date(jahr, m, 1) for m in range(1, 13)]
    mcol = {m: logic.MONATE[m.month - 1] for m in monate}

    projn = db.projects(active_only=False).set_index("id")
    vdf = db.val(monate[0], monate[-1], consultant_id=cid)
    ent = db.entries(monate[0], logic.month_end(monate[-1]), consultant_id=cid, project_only=True)
    mem = db.members()
    mine = set(mem.loc[mem["consultant_id"] == cid, "project_id"].astype(int))
    im_jahr = {p for p in mine if p in projn.index
               and (pd.isna(projn.at[p, "start"]) or projn.at[p, "start"] <= monate[-1].replace(month=12, day=31))
               and (pd.isna(projn.at[p, "ende"]) or projn.at[p, "ende"] >= monate[0])}
    extra = set(ss.get(f"val_extra_{cid}_{jahr}", []))
    pids = (im_jahr | set(vdf["project_id"].astype(int)) | set(ent["project_id"].dropna().astype(int)) | extra) \
        if not ent.empty or not vdf.empty else (im_jahr | extra)
    pids = sorted([int(p) for p in pids if p in projn.index], key=lambda p: projn.at[p, "label"].lower())
    werte = {(int(r.project_id), r.monat): float(r.tage) for r in vdf.itertuples()} if not vdf.empty else {}
    sdf = db.val_sonst(monate[0], monate[-1], consultant_id=cid)
    werte.update({(r.art, r.monat): float(r.tage) for r in sdf.itertuples()} if not sdf.empty else {})
    gemeldet = (set(vdf["monat"]) if not vdf.empty else set()) | (set(sdf["monat"]) if not sdf.empty else set())
    SONST_ICON = {"Allgemeine Tätigkeit": "🏛️", "Akquise": "🎯"}

    rows = []
    for p in list(pids) + db.VAL_SONST:
        r = {"pid": str(p), "Projekt": projn.at[p, "label"] if isinstance(p, int) else f"{SONST_ICON.get(p, '')} {p}"}
        for m in monate:
            v = werte.get((p, m))
            r[mcol[m]] = bt(v) if v is not None and m in gemeldet else LEER
        rows.append(r)
    original = pd.DataFrame(rows, columns=["pid", "Projekt"] + list(mcol.values()))
    cfg = {"pid": None, "Projekt": st.column_config.TextColumn("Projekt", disabled=True, width="medium", pinned=True)}
    for m, c in mcol.items():
        cfg[c] = st.column_config.TextColumn(c, width=54, help=f"VAL-Tage {MONATE_LANG[m.month - 1]} {jahr}")
    st.caption("Je Projekt die gebuchten Tage pro Monat eintragen, z. B. 9 oder 9,5. Listen aus dem CRM lassen sich "
               "direkt einfügen: erste Zelle anklicken, **Strg+V**. Ein Monat gilt als gemeldet, sobald dort "
               "mindestens ein Wert steht (0 ist erlaubt). Leere Monate rechnen weiter mit der Planung. "
               "Allgemeine Tätigkeit und Akquise erzeugen keinen Umsatz und zählen nicht als Auslastung.")
    key = f"val_ed2_{cid}_{jahr}_{len(pids)}"
    left, right = st.columns([12, 1.1], gap="small")
    with left:
        ed = st.data_editor(original, hide_index=True, width="stretch", num_rows="fixed", key=key,
                            height=38 + 35 * max(len(original), 1), column_config=cfg)
    summen = [sum(_num(v) for v in ed.loc[i, list(mcol.values())]) for i in ed.index] if not ed.empty else []
    with right:
        st.dataframe(pd.DataFrame({"Σ Jahr": [bt(x) for x in summen]}), hide_index=True, width="stretch",
                     height=38 + 35 * max(len(original), 1),
                     column_config={"Σ Jahr": st.column_config.TextColumn("Σ Jahr")})
    if not ed.empty:
        msum = {c: sum(_num(v) for v in ed[c]) for c in mcol.values()}
        tot = pd.DataFrame([{"Projekt": "Σ Monat", **{c: bt(v) if v else "" for c, v in msum.items()},
                             "Σ Jahr": bt(sum(msum.values()))}])
        st.dataframe(tot, hide_index=True, width="stretch",
                     column_config={"Projekt": st.column_config.TextColumn("", width="medium", pinned=True),
                                    **{c: st.column_config.TextColumn(c, width=54) for c in mcol.values()}})
    b1, b2, _ = st.columns([1.3, 1.8, 3])
    if b1.button("Speichern", type="primary", width="stretch", key="val_save", disabled=ed.empty):
        n_m = 0
        for m, c in mcol.items():
            belegt = [i for i in ed.index if str(ed.at[i, c] or "").strip()]
            proj = [(int(ed.at[i, "pid"]), max(_num(ed.at[i, c]), 0.0)) for i in belegt if ed.at[i, "pid"].isdigit()]
            sonst = [(ed.at[i, "pid"], max(_num(ed.at[i, c]), 0.0)) for i in belegt if not ed.at[i, "pid"].isdigit()]
            if belegt or m in gemeldet:
                db.save_val(cid, m, proj, ss.user)
                db.save_val_sonst(cid, m, sonst, ss.user)
                n_m += 1 if belegt else 0
        ss.pop(key, None)
        ss["val_msg"] = f"✓ Gespeichert: {n_m} Monat{'e' if n_m != 1 else ''} mit VAL für {lab.get(wer, wer)}."
        st.rerun()
    with b2.popover("＋ Projekt hinzufügen", width="stretch"):
        art = st.segmented_control("Projekt", ["Bestehendes", "Neues"], default="Bestehendes", key=f"val_art_{cid}",
                                   label_visibility="collapsed")
        if art == "Neues":
            kl = db.clients()["name"].tolist()
            kunde = st.selectbox("Kunde", kl, index=None, accept_new_options=True, key=f"val_nk_{cid}",
                                 placeholder="Kunde wählen oder neu eintippen")
            pname = st.text_input("Projektname (optional)", key=f"val_np_{cid}",
                                  placeholder="leer = Projekt heißt wie der Kunde")
            if st.button("Anlegen und hinzufügen", disabled=not kunde, key=f"val_new_go_{cid}", type="primary"):
                hit = db.clients(active_only=False)
                hit = hit[hit["name"].str.lower() == str(kunde).strip().lower()]
                kid = int(hit["id"].iloc[0]) if not hit.empty else db.create_client(str(kunde).strip(), "")
                pid_neu = db.ensure_project(kid, pname.strip() or str(kunde).strip())
                db.add_member(pid_neu, cid)
                ss[f"val_extra_{cid}_{jahr}"] = list(extra) + [pid_neu]
                ss["val_msg"] = f"✓ Projekt angelegt. Logo und Budget bei Bedarf unter **Projekt anlegen** ergänzen."
                st.rerun()
        else:
            rest = db.projects()
            rest = rest[~rest["id"].isin(pids)]
            wahl = st.selectbox("Projekt", rest["label"].tolist(), index=None, key=f"val_add_{cid}",
                                placeholder="Projekt suchen")
            if st.button("Hinzufügen", disabled=not wahl, key=f"val_add_go_{cid}", type="primary"):
                ss[f"val_extra_{cid}_{jahr}"] = list(extra) + [int(rest.loc[rest["label"] == wahl, "id"].iloc[0])]
                st.rerun()
    if ss.get("val_msg"):
        st.toast(ss.pop("val_msg"))


def _guete_css(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return f"color:{WP['grey']}"
    if v >= 0.9:
        return f"background-color:{WP['lilac']};color:{WP['navy']};font-weight:600"
    if v >= 0.75:
        return f"color:{WP['navy']}"
    return f"color:{WP['alert']};font-weight:700"


def planungsguete_view() -> None:
    """Gesamtübersicht: Wie gut war die Planung? VAL ÷ Plan je Monat, Team und Mitarbeiter."""
    today = heute()
    cons = db.consultants()
    c1, _ = st.columns([2, 3])
    n_m = c1.slider("Monate zurück", 3, 12, 6, key="pg_n")
    von = logic.month_start(today, -n_m)
    bis = logic.month_end(today)
    pv = logic.plan_val(db.entries(von, bis, project_only=True), db.val(von, bis))
    gm = logic.guete_matrix(pv)
    vdf_all = db.val()
    erster = min(vdf_all["monat"]) if not vdf_all.empty else logic.month_start(today, -1)
    monate = [m for m in (logic.month_start(today, -i) for i in range(n_m, -1, -1)) if m >= erster]
    if gm.empty:
        st.info("Noch keine Daten. VAL-Tage meldet jeder Mitarbeiter im Reiter **VAL buchen**.")
        return
    pvg = pv[pv["gemeldet"]]
    vor = logic.month_start(today, -1)
    jan = dt.date(today.year, 1, 1)
    bers = bereiche_von(cons)
    gruppiert = len(bers) > 1
    gruppen = [(b, set(cons.loc[cons["bereich"] == b, "id"])) for b in bers] if gruppiert \
        else [("Team", set(cons["id"]))]

    def _gesamt(df: pd.DataFrame):
        """Gesamt-Planungsgüte: nur Summe geplant gegen Summe gebucht, ohne Projektbezug."""
        if df is None or df.empty:
            return None, 0.0, 0.0
        p_, v_ = float(df["plan"].sum()), float(df["val"].sum())
        return logic.guete(p_, v_), p_, v_

    # ---------------- Kennzahlen je Bereich: projektgenau und gesamt
    for nm, ids in gruppen:
        pb = pvg[pvg["consultant_id"].isin(ids)]
        gb = gm[gm["consultant_id"].isin(ids)]
        if gruppiert:
            st.markdown(f"<div style='margin:.4rem 0 .2rem;font-weight:700;color:{ber_farbe(nm)}'>"
                        f"{html.escape(nm)}</div>", unsafe_allow_html=True)
        k = st.columns(5)
        m_p = logic.guete_agg(pb[pb["monat"] == vor])
        m_g, m_pl, m_va = _gesamt(pb[pb["monat"] == vor])
        j_p = logic.guete_agg(pb[pb["monat"] >= jan])
        j_g, j_pl, j_va = _gesamt(pb[pb["monat"] >= jan])
        k[0].metric(f"{_monat_lang(vor)} projektgenau", fmt_pct(m_p) if m_p is not None else "n/a",
                    help="Je Projekt gerechnet: Abweichungen zwischen Projekten heben sich nicht auf.")
        k[1].metric(f"{_monat_lang(vor)} gesamt", fmt_pct(m_g) if m_g is not None else "n/a",
                    f"{bt(m_pl)} geplant · {bt(m_va)} gebucht", delta_color="off", delta_arrow="off",
                    help="Nur Summe geplanter gegen Summe gebuchter Projekttage (VAL), egal auf welchem Projekt.")
        k[2].metric(f"{today.year} bisher projektgenau", fmt_pct(j_p) if j_p is not None else "n/a")
        k[3].metric(f"{today.year} bisher gesamt", fmt_pct(j_g) if j_g is not None else "n/a",
                    f"{bt(j_pl)} geplant · {bt(j_va)} gebucht", delta_color="off", delta_arrow="off")
        n_gem = int(gb[(gb["monat"] == vor) & gb["gemeldet"]]["consultant_id"].nunique())
        n_soll = int(gb[(gb["monat"] == vor) & ((gb["plan"] > 0) | gb["gemeldet"])]["consultant_id"].nunique())
        k[4].metric(f"VAL gemeldet {_monat_lang(vor)}", f"{n_gem} von {n_soll}",
                    help="Mitarbeiter mit Planung oder Meldung im Monat")

    # ---------------- Verlauf: je Bereich projektgenau (durchgezogen) und gesamt (gestrichelt)
    x = [logic.month_label(m) for m in monate]
    fig = go.Figure()
    fig.add_hrect(y0=0.9, y1=1.0, fillcolor=WP["lilac"], opacity=0.6, line_width=0, layer="below")
    fig.add_hline(y=1.0, line_color=WP["navy"], line_width=1, line_dash="dot")
    for i, (nm, ids) in enumerate(gruppen):
        pb = pvg[pvg["consultant_id"].isin(ids)]
        farbe = ber_farbe(nm) if gruppiert else WP["navy"]
        kurz = BER_KURZ.get(nm, nm)
        y_p = [logic.guete_agg(pb[pb["monat"] == m]) for m in monate]
        y_g = [_gesamt(pb[pb["monat"] == m])[0] for m in monate]
        fig.add_trace(go.Scatter(x=x, y=y_p, mode="lines+markers+text", name=f"{kurz} projektgenau",
                                 text=[fmt_pct(v) if v is not None and v == v else "" for v in y_p],
                                 textposition="bottom center", line=dict(color=farbe, width=3), marker=dict(size=9),
                                 textfont=dict(color=farbe, size=11),
                                 hovertemplate=f"{html.escape(kurz)} projektgenau %{{x}}: %{{y:.0%}}<extra></extra>"))
        fig.add_trace(go.Scatter(x=x, y=y_g, mode="lines+markers+text", name=f"{kurz} gesamt",
                                 text=[fmt_pct(v) if v is not None and v == v else "" for v in y_g],
                                 textposition="top center", line=dict(color=farbe, width=2, dash="dash"),
                                 marker=dict(size=7, symbol="circle-open"), textfont=dict(color=farbe, size=10),
                                 hovertemplate=f"{html.escape(kurz)} gesamt %{{x}}: %{{y:.0%}}<extra></extra>"))
    fig.update_yaxes(range=[0, 1.12])
    fig.update_layout(title=dict(text="Planungsgüte " + ("je Bereich" if gruppiert else "Team")
                                 + ": projektgenau und gesamt (100 % = exakt wie geplant)", x=0, font=dict(size=15)))
    fig = plotly_layout(fig, 370, pct=True)
    fig.update_layout(showlegend=True, legend=dict(orientation="h", x=0, xanchor="left", y=-0.14, yanchor="top"),
                      margin=dict(b=40))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption("Planungsgüte = 1 minus Abweichung zwischen Plan und VAL, bezogen auf den größeren Wert (0 bis 100 %). "
               "Beispiel: 10 geplant, 9 gebucht = 90 %; 9 geplant, 10 gebucht = 90 %. Lila Band = 90 bis 100 %. "
               "Durchgezogen = projektgenau (Abweichungen je Projekt, heben sich nicht auf). Gestrichelt = gesamt "
               "(nur Summe geplant gegen Summe gebucht). Nur Monate, für die VAL gemeldet wurde.")

    sub("Planungsgüte je Mitarbeiter und Monat")
    rows = []
    for r in cons.itertuples():
        row = ({"Bereich": BER_KURZ.get(r.bereich, r.bereich)} if gruppiert else {}) | {"Mitarbeiter": _kurzname(r)}
        for m in monate:
            z = gm[(gm["consultant_id"] == r.id) & (gm["monat"] == m)]
            if z.empty:
                row[logic.month_label(m)] = None
            elif not bool(z["gemeldet"].iat[0]):
                row[logic.month_label(m)] = "offen"
            else:
                g_, d_ = z["guete"].iat[0], z["richtung"].iat[0]
                row[logic.month_label(m)] = (g_, d_)
        rows.append(row)
    raw = pd.DataFrame(rows).set_index(["Bereich", "Mitarbeiter"] if gruppiert else "Mitarbeiter")

    def _txt(v):
        if isinstance(v, str):
            return v
        if not isinstance(v, tuple) or v[0] is None or v[0] != v[0]:
            return ""
        pfeil = " ↑" if v[1] > 0.01 else " ↓" if v[1] < -0.01 else ""
        return f"{v[0]:.0%}{pfeil}"
    df = raw.map(_txt)
    raw = raw.map(lambda v: v[0] if isinstance(v, tuple) else v)
    css = raw.map(lambda v: f"color:{WP['grey']};font-style:italic" if v == "offen" else _guete_css(v))
    sty = df.style.apply(lambda _: css, axis=None)
    st.dataframe(sty, width="stretch", height=38 + 35 * len(df))
    st.caption("↑ = mehr gebucht als geplant, ↓ = weniger gebucht als geplant · offen = Planung vorhanden, VAL noch "
               "nicht gemeldet · leer = weder Plan noch VAL. Lila = 90 % und besser, rot = unter 75 %.")

    # ---------------- VAL nach Tätigkeit
    sub("Gebuchte Tage nach Tätigkeit (VAL)")
    v_p = db.val(von, bis)
    v_s = db.val_sonst(von, bis)
    teile = []
    if not v_p.empty:
        teile.append(v_p.assign(art="Projekte")[["consultant_id", "monat", "art", "tage"]])
    if not v_s.empty:
        teile.append(v_s[["consultant_id", "monat", "art", "tage"]])
    if not teile:
        st.caption("Noch keine VAL gemeldet.")
        return
    va = pd.concat(teile, ignore_index=True)
    arten = ["Projekte", "Allgemeine Tätigkeit", "Akquise"]
    farbe = {"Projekte": WP["navy"], "Allgemeine Tätigkeit": WP["light"], "Akquise": WP["mid"]}
    va = va.assign(bereich=va["consultant_id"].map(dict(zip(cons["id"], cons["bereich"]))) if gruppiert else "")
    va = va[va["bereich"].notna()]
    idx = pd.MultiIndex.from_product([monate, bers if gruppiert else [""]], names=["monat", "bereich"])
    g = va.groupby(["monat", "bereich", "art"])["tage"].sum().unstack(fill_value=0.0).reindex(idx, fill_value=0.0)
    xs = ([[logic.month_label(m_) for m_, _ in g.index], [BER_KURZ.get(b, b) for _, b in g.index]] if gruppiert
          else [logic.month_label(m_) for m_, _ in g.index])
    fig = go.Figure()
    for a in arten:
        if a in g:
            fig.add_trace(go.Bar(x=xs, y=g[a], name=a, marker_color=farbe[a],
                                 hovertemplate=f"{a} %{{x}}: %{{y:.1f}} BT<extra></extra>"))
    anteil = (g.get("Projekte", 0) / g.sum(axis=1).where(g.sum(axis=1) > 0)).tolist()
    fig.add_trace(go.Scatter(x=xs, y=g.sum(axis=1), mode="text",
                             text=[f"{a_:.0%} Projekt" if a_ == a_ else "" for a_ in anteil], textposition="top center",
                             showlegend=False, hoverinfo="skip", textfont=dict(color=WP["navy"], size=11)))
    fig.update_layout(barmode="stack", bargap=0.35, separators=",.",
                      title=dict(text="VAL-Tage je Monat nach Tätigkeit" + (" und Bereich" if gruppiert else ""),
                                 x=0, font=dict(size=15)))
    fig = plotly_layout(fig, 320)
    fig.update_layout(legend=dict(x=1, xanchor="right", y=1.1, traceorder="normal"))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    pm = va.groupby(["consultant_id", "art"])["tage"].sum().unstack(fill_value=0.0)
    rows = []
    for r in cons.itertuples():
        if r.id not in pm.index:
            continue
        z = pm.loc[r.id]
        ges = float(z.sum())
        rows.append({**({"Bereich": BER_KURZ.get(r.bereich, r.bereich)} if gruppiert else {}),
                     "Mitarbeiter": _kurzname(r), **{a: bt(z.get(a, 0.0)) for a in arten}, "Gesamt": bt(ges),
                     "Anteil Projekte": fmt_pct(z.get("Projekte", 0.0) / ges) if ges else ""})
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("Summen im gewählten Zeitraum, nur gemeldete Monate. Allgemeine Tätigkeit und Akquise erzeugen "
                   "keinen Umsatz und zählen nicht als Auslastung.")


# ====================================================================== Reiter: Mein Bereich
def _mb_shift(n: int) -> None:
    st.session_state.mb_off = 0 if n == 0 else st.session_state.get("mb_off", 0) + n


def _num(v) -> float:
    """'1,5' / 1.5 / '' / None -> float"""
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return 0.0
    try:
        return float(str(v).replace(",", ".").strip() or 0)
    except ValueError:
        return 0.0


def _kw_col(ws: dt.date) -> str:
    return f"KW {ws.isocalendar().week:02d} · {ws:%d.%m.}"


LEER = " "  # leere Auswahl in Editoren (wird sonst als "None" angezeigt)
WOCHEN_HORIZONT = 12


def _mb_keep() -> None:
    """Pills lassen sich abwählen: dann bleibt die zuletzt gewählte Person aktiv."""
    ss = st.session_state
    if not ss.get("mb_wer"):
        ss.mb_wer = ss.get("mb_last")


def _vorname_label(r) -> str:
    v = _s(r.vollname)
    return f"{v.split()[0]} · {r.name}" if v else r.name


def page_mein_bereich() -> None:
    ss = st.session_state
    alle = db.consultants()
    cons = im_team(alle, heute())
    if ss.user in set(alle["name"]) - set(cons["name"]):
        # Selbst schon ausgeschieden: eigene Ansicht bleibt bis Jahresende erreichbar
        cons = pd.concat([cons, alle[alle["name"] == ss.user]], ignore_index=True)
    header("Mein Bereich", "Meine Projekte und meine nächsten 12 Wochen")
    if cons.empty:
        st.info("Noch keine Mitarbeiter angelegt.")
        return
    names = cons["name"].tolist()
    lab = {r.name: _vorname_label(r) for r in cons.itertuples()}
    if not is_admin():
        # Jeder plant nur für sich selbst; nur Admins sehen und bearbeiten alle
        if ss.user not in names:
            st.warning(f"Dein Kürzel **{ss.user}** ist im Team nicht angelegt. Bitte den Admin ansprechen.")
            return
        st.markdown(f"**{html.escape(lab.get(ss.user, ss.user))}**")
        mein_bereich_body(int(cons.loc[cons["name"] == ss.user, "id"].iloc[0]), cons)
        return
    if ss.get("mb_wer") not in names:
        ss.mb_wer = ss.user if ss.user in names else names[0]
    st.pills("Wessen Planung? (nur Admin)", names, format_func=lambda n: lab.get(n, n), key="mb_wer",
             selection_mode="single", on_change=_mb_keep,
             help="Als Admin kannst du für jeden planen. Alle anderen sehen nur ihre eigene Planung.")
    wer = ss.mb_wer
    ss.mb_last = wer
    if wer != ss.user:
        st.caption(f"Du siehst und bearbeitest gerade die Planung von **{lab.get(wer, wer)}**.")
    cid = int(cons.loc[cons["name"] == wer, "id"].iloc[0])
    mein_bereich_body(cid, cons)


def _ort_badge(n_vo: int, n_re: int) -> str:
    if n_vo and n_re:
        return f"<em class='ort mixed'>🏢 {n_vo} · 🏠 {n_re}</em>"
    if n_vo:
        return "<em class='ort onsite'>🏢 On-Site</em>"
    if n_re:
        return "<em class='ort remote'>🏠 Off-Site</em>"
    return "<em class='ort none'>nicht eingeplant</em>"


def project_card_html(p, b, logo_src: str, n_vo: int, n_re: int, naechster, letzter) -> str:
    budget, geb, gep, offen = float(b["budget"]), float(b["gebucht"]), float(b["geplant"]), float(b["offen"])
    ver = float(b.get("verg", 0.0) or 0.0)
    basis = max(budget, geb + ver + gep, 0.01)
    w_g, w_v, w_p = 100 * geb / basis, 100 * ver / basis, 100 * gep / basis
    over = "<div class='o' style='width:%.1f%%'></div>" % (100 * -offen / basis) if offen < -0.01 else ""
    unter = _s(p["name"]) if _s(p["name"]) != _s(p["kunde"]) else ""
    if not unter and pd.notna(p.get("start")) and pd.notna(p.get("ende")):
        unter = f"{p['start']:%d.%m.%y} bis {p['ende']:%d.%m.%y}"
    if budget > 0.01:
        o_txt = (f"<span title='{HLP_REST}'><b>{bt(offen)}</b> Restbudget</span>" if offen > 0.01 else
                 f"<span title='{HLP_REST}'><b>0</b> Restbudget</span>" if offen > -0.01 else
                 f"<span><b class='neg'>{bt(-offen)}</b> über Budget</span>")
        zahlen = (f"<span title='{HLP_GEB}'><b>{bt(geb)}</b> VAL gebucht</span>"
                  + (f"<span title='{HLP_AUS}'><b>{bt(ver)}</b> VAL ausstehend</span>"
                     if ver > 0.01 else "")
                  + f"<span title='{HLP_GEP}'><b>{bt(gep)}</b> geplant</span>{o_txt}"
                  f"<span class='von'>von {bt(budget)} BT</span>")
    else:
        zahlen = (f"<span title='{HLP_GEB}'><b>{bt(geb)}</b> VAL gebucht</span>"
                  + (f"<span title='{HLP_AUS}'><b>{bt(ver)}</b> VAL ausstehend</span>" if ver > 0.01 else "")
                  + f"<span><b>{bt(gep)}</b> geplant</span>"
                  "<span class='von'>kein Budget hinterlegt</span>")
    if naechster is not None:
        fuss = f"Nächster Einsatz <b>{logic.WOTAG[naechster.weekday()]} {naechster:%d.%m.}</b>"
        if letzter is not None:
            fuss += f" · geplant bis KW {letzter.isocalendar().week:02d}"
    else:
        fuss = "Keine Tage in den nächsten 12 Wochen"
    return (f"<div class='pc'><div class='pc-h'><img src='{logo_src}'><div><b title='{html.escape(p['label'])}'>"
            f"{html.escape(p['kunde'])}</b><span>{html.escape(unter)}</span></div>{_ort_badge(n_vo, n_re)}</div>"
            f"<div class='bar'><div class='g' style='width:{w_g:.1f}%'></div>"
            f"<div class='v' style='width:{w_v:.1f}%'></div>"
            f"<div class='p' style='width:{w_p:.1f}%'></div>{over}</div>"
            f"<div class='pc-n'>{zahlen}</div><div class='pc-f'>{fuss}</div></div>")


def plan_popover(cid: int, pid: int, b, projn: pd.DataFrame, ort_jetzt: str) -> None:
    """Offene Tage pauschal verteilen und Ort umstellen."""
    today = heute()
    ss = st.session_state
    user = ss.user
    offen = float(b["offen"])
    k = f"{cid}_{pid}"
    st.markdown(f"**{html.escape(projn.at[pid, 'label'])}**")
    st.caption("Restbudget pauschal auf die Wochen verteilen. Bereits geplante Tage bleiben erhalten.")
    a, b_ = st.columns(2)
    start = projn.at[pid, "start"]
    ab = a.date_input("Ab", max(today, start) if pd.notna(start) else today, format="DD.MM.YYYY", key=f"pp_ab_{k}")
    menge = b_.number_input("Tage", min_value=0.0, step=0.5, value=max(round(offen * 2) / 2, 0.0), key=f"pp_n_{k}")
    pw = st.segmented_control("Tage pro Woche", [1, 2, 3, 4, 5], default=4 if offen > 0 else 2, key=f"pp_pw_{k}")
    ort = st.segmented_control("Ort", ["On-Site", "Off-Site"], default=ort_jetzt, key=f"pp_ort_{k}",
                               format_func=lambda x: f"{ORT_ICON[x]} {x}")
    plan = db.distribute_open(cid, pid, menge, ab, float(pw or 4), ort or "On-Site", user, dry_run=True)
    if plan:
        st.caption("Vorschau: " + " · ".join(f"KW {w.isocalendar().week:02d} +{bt(p_)}" for w, _h, p_ in plan[:8])
                   + (f" … bis KW {plan[-1][0].isocalendar().week:02d}" if len(plan) > 8 else ""))
    if st.button(f"{bt(menge)} Tage verteilen", type="primary", disabled=not plan or menge <= 0, key=f"pp_go_{k}",
                 width="stretch"):
        db.distribute_open(cid, pid, menge, ab, float(pw or 4), ort or "On-Site", user)
        ss["mb_msg"] = f"✓ {bt(menge)} Tage für {projn.at[pid, 'label']} verteilt."
        st.rerun()
    st.divider()
    st.caption("Ort für alle künftigen Tage dieses Projekts umstellen")
    neu = st.segmented_control("Neuer Ort", ["On-Site", "Off-Site"], key=f"pp_ort2_{k}", label_visibility="collapsed",
                               format_func=lambda x: f"{ORT_ICON[x]} alle auf {x}")
    if st.button("Ort übernehmen", disabled=not neu, key=f"pp_ortgo_{k}", width="stretch"):
        n = db.set_ort(cid, pid, today, today + dt.timedelta(days=730), neu, user)
        ss["mb_msg"] = f"✓ {n} Tage auf {neu} umgestellt." if n else "Keine Tage umzustellen."
        st.rerun()
    st.divider()
    st.caption("Planung dieses Projekts löschen")
    c1, c2 = st.columns(2)
    von = c1.date_input("Ab", today, format="DD.MM.YYYY", key=f"pp_del_von_{k}")
    bis = c2.date_input("Bis", today + dt.timedelta(days=365), format="DD.MM.YYYY", key=f"pp_del_bis_{k}")
    n_del = len(db.entries(von, bis, consultant_id=cid, project_id=pid)) if von <= bis else 0
    ok = st.checkbox(f"Ja, {n_del} geplante Tage löschen", key=f"pp_del_ok_{k}", disabled=n_del == 0)
    if st.button("🗑 Tage löschen", disabled=not ok, key=f"pp_del_go_{k}", width="stretch"):
        n = db.delete_project_days(cid, pid, von, bis)
        ss["mb_msg"] = f"🗑 {n} Tage von {projn.at[pid, 'label']} gelöscht."
        st.rerun()


def austritt_banner(aus: dt.date, today: dt.date) -> str:
    """Deutlicher Hinweis in Mein Bereich, dass nach dem Austritt nicht mehr geplant werden kann."""
    ab = aus + dt.timedelta(days=1)
    if aus < today:
        kopf = f"Ausgeschieden zum {aus:%d.%m.%Y}"
        text = "Planung ist nicht mehr möglich. Die Ansicht bleibt bis Jahresende für den Rückblick und das VAL."
    else:
        kopf = f"Gekündigt · letzter Arbeitstag {logic.WOTAG[aus.weekday()]} {aus:%d.%m.%Y}"
        text = (f"Ab {ab:%d.%m.%Y} kann nicht mehr geplant werden. Einträge nach diesem Datum werden nicht "
                "gespeichert. Bereits geplante Tage danach sind entfernt und stehen den Projekten wieder als "
                "Restbudget zur Verfügung.")
    return (f"<div style='border-left:5px solid {WP['alert']};background:#FBEFEF;padding:.75rem 1rem;"
            f"border-radius:6px;margin:.2rem 0 1rem'><b style='color:{WP['alert']}'>⛔ {kopf}</b><br>"
            f"<span style='color:{WP['navy']}'>{text}</span></div>")


def vom_team_hinweis(cid: int, projn: pd.DataFrame, today: dt.date) -> None:
    """Vor-Ort-Tage der nächsten 6 Wochen, die das Projektteam (nicht man selbst) eingeplant hat."""
    e = db.entries(today, today + dt.timedelta(weeks=6), consultant_id=cid)
    if e.empty or "updated_by" not in e:
        return
    ich = str(st.session_state.get("user", "")).lower()
    e = e[(e["art"] == "On-Site") & e["project_id"].notna()
          & (e["updated_by"].fillna("").str.lower() != ich) & (e["updated_by"].fillna("") != "")]
    if e.empty:
        return
    teile = []
    for (pid_, von), g in e.groupby(["project_id", "updated_by"]):
        pid_ = int(pid_)
        if pid_ not in projn.index:
            continue
        tage = ", ".join(f"{logic.WOTAG[t.weekday()]} {t:%d.%m.}" for t in sorted(g["tag"]))
        teile.append(f"<b>{html.escape(projn.at[pid_, 'label'])}</b>: {tage} <span style='color:#888'>"
                     f"(eingeplant von {html.escape(str(von))})</span>")
    if teile:
        st.markdown(f"<div style='border-left:5px solid {WP['mid']};background:#EEF3FA;padding:.6rem 1rem;"
                    f"border-radius:6px;margin:.6rem 0 .3rem;color:{WP['navy']};font-size:.88rem'>"
                    f"<b>📍 Vom Projektteam vor Ort eingeplant</b><br>" + "<br>".join(teile[:8])
                    + "<br><span style='color:#666;font-size:.8rem'>Ändern kannst du die Tage wie gewohnt in deiner "
                    "Planung. Bei Konflikten bitte kurz mit der Projektleitung abstimmen.</span></div>",
                    unsafe_allow_html=True)


def vorort_hinweis(cid: int, projn: pd.DataFrame, today: dt.date) -> None:
    """Hinweis: Das Projektteam möchte dich in einer Woche vor Ort haben, die eigene Planung hat das noch nicht.
    Übernahme nur durch die Person selbst, nie automatisch."""
    w = db.pp_vorort(consultant_id=cid)
    if w.empty:
        return
    w = w[(w["woche"] >= logic.monday(today)) & (w["tage"] > 0)]
    if w.empty:
        return
    e = db.entries(w["woche"].min(), w["woche"].max() + dt.timedelta(days=4), consultant_id=cid)
    offen = []
    for r in w.itertuples():
        if r.project_id not in projn.index or not projn.at[r.project_id, "aktiv"]:
            continue
        tage = logic.workdays(r.woche, r.woche + dt.timedelta(days=4))
        ee = e[(e["tag"].isin(tage)) & (e["project_id"] == r.project_id) & (e["art"] == "On-Site")] if not e.empty else e
        ist = float(ee["stunden"].sum()) / H if not ee.empty else 0.0
        if ist + 1e-9 < r.tage:
            offen.append((r, ist, tage))
    if not offen:
        return
    st.markdown(f"<div style='border-left:5px solid {WP['mid']};background:#EEF3FA;padding:.6rem 1rem;"
                f"border-radius:6px;margin:.6rem 0 .3rem'><b style='color:{WP['navy']}'>📍 Vor-Ort-Wünsche aus der "
                f"Projektplanung</b><br><span style='color:{WP['navy']};font-size:.88rem'>Das Projektteam plant dich in "
                f"diesen Wochen vor Ort ein. Deine eigene Planung hat das noch nicht. Übernehmen geht mit einem Klick, "
                f"ändern kannst du danach wie gewohnt.</span></div>", unsafe_allow_html=True)
    for i, (r, ist, tage) in enumerate(offen[:8]):
        c1, c2 = st.columns([5, 1.4], vertical_alignment="center")
        c1.markdown(f"**KW {r.woche.isocalendar().week:02d}** ({r.woche:%d.%m.} bis "
                    f"{r.woche + dt.timedelta(days=4):%d.%m.}) · {html.escape(projn.at[r.project_id, 'label'])} · "
                    f"Wunsch **{bt(r.tage)} T** vor Ort, geplant {bt(ist)} T")
        with c2.popover("Einplanen", width="stretch"):
            belegt = {}
            if not e.empty:
                for t, a, pp in zip(e["tag"], e["art"], e["project_id"]):
                    if t in tage:
                        belegt.setdefault(t, []).append(a if pd.isna(pp) else projn.at[int(pp), "label"]
                                                        if int(pp) in projn.index else a)
            frei = [t for t in tage if t not in belegt]
            vorschlag = (frei + [t for t in tage if t in belegt])[:int(round(r.tage))]
            wahl = st.pills("Tage vor Ort", tage, default=vorschlag, selection_mode="multi", key=f"vo_p_{cid}_{i}",
                            format_func=lambda t: f"{logic.WOTAG[t.weekday()]} {t:%d.%m.}")
            ueber = [t for t in (wahl or []) if t in belegt]
            if ueber:
                st.caption("Wird ersetzt: " + "; ".join(f"{logic.WOTAG[t.weekday()]} {', '.join(belegt[t])}"
                                                         for t in ueber))
            if st.button("Übernehmen", type="primary", key=f"vo_go_{cid}_{i}", disabled=not wahl, width="stretch"):
                db.set_vorort_tage(cid, int(r.project_id), sorted(wahl), st.session_state.user)
                st.session_state["mb_msg"] = f"✓ {len(wahl)} Tage On-Site für {projn.at[r.project_id, 'label']} eingeplant."
                st.rerun()


def mein_bereich_body(cid: int, cons: pd.DataFrame) -> None:
    today = heute()
    ss = st.session_state
    r_ = cons[cons["id"] == cid]
    aus = r_["austritt"].iloc[0] if len(r_) and "austritt" in r_ else None
    if aus is not None and pd.notna(aus):
        st.markdown(austritt_banner(aus, today), unsafe_allow_html=True)
    ein = r_["eintritt"].iloc[0] if len(r_) and "eintritt" in r_ else None
    if ein is not None and pd.notna(ein) and ein > today:
        st.markdown(f"<div style='border-left:5px solid {WP['mid']};background:#EEF3FA;padding:.75rem 1rem;"
                    f"border-radius:6px;margin:.2rem 0 1rem'><b style='color:{WP['navy']}'>👋 Start am "
                    f"{logic.WOTAG[ein.weekday()]} {ein:%d.%m.%Y}</b><br><span style='color:{WP['navy']}'>"
                    "Planung ist ab diesem Tag möglich. Die Tage davor sind gesperrt und zählen nicht in die "
                    "Auslastung.</span></div>", unsafe_allow_html=True)
    m0 = logic.monday(today)
    projn = db.projects(active_only=False).set_index("id")
    mem = db.members()
    ent_p = db.entries(consultant_id=cid, project_only=True)
    ms = logic.member_stats(ent_p, mem[mem["consultant_id"] == cid], today).set_index("project_id")
    h_end = m0 + dt.timedelta(weeks=WOCHEN_HORIZONT, days=-3)
    fut = ent_p[(ent_p["tag"] >= today) & (ent_p["tag"] <= h_end)] if not ent_p.empty else ent_p
    fut_any = ent_p[ent_p["tag"] >= today] if not ent_p.empty else ent_p
    pids_all = [p for p in ms.index if p in projn.index and projn.at[p, "aktiv"]]

    def relevant(p: int) -> bool:
        ende = projn.at[p, "ende"]
        return (ms.at[p, "offen"] > 0.01 or (pd.notna(ende) and ende >= today)
                or (not fut_any.empty and (fut_any["project_id"] == p).any()))

    nxt = fut.groupby("project_id")["tag"].min().to_dict() if not fut.empty else {}
    lst = fut_any.groupby("project_id")["tag"].max().to_dict() if not fut_any.empty else {}
    arts = fut.groupby(["project_id", "art"]).size().to_dict() if not fut.empty else {}
    zeige_alle = ss.get("mb_past", False)
    pids = [p for p in pids_all if zeige_alle or relevant(p)]
    pids.sort(key=lambda p: (nxt.get(p, dt.date.max), 0 if ms.at[p, "offen"] > 0.01 else 1,
                             projn.at[p, "label"].lower()))

    # ---------------- Kennzahlen
    f4 = logic.build_fact(m0, m0 + dt.timedelta(days=27), cons[cons["id"] == cid],
                          db.entries(m0, m0 + dt.timedelta(days=27), consultant_id=cid))
    f12 = logic.build_fact(today, h_end, cons[cons["id"] == cid], db.entries(today, h_end, consultant_id=cid))
    offen_sum = float(ms.loc[pids, "offen"].clip(lower=0).sum()) if pids else 0.0
    k = st.columns(4)
    k[0].metric("Laufende Projekte", len([p for p in pids_all if relevant(p)]))
    k[1].metric("Restbudget", bt(offen_sum), help=HLP_REST + " Summe über alle Projekte.")
    u4 = logic.kpi(f4)
    zp = ziel_von(cons[cons["id"] == cid]).get(cons.loc[cons["id"] == cid, "name"].iloc[0], ZIEL)
    k[2].metric("Auslastung 4 Wochen", fmt_pct(u4),
                None if u4 is None else f"{(u4 - zp) * 100:+.0f} pp vs. Ziel {zp:.0%}")
    k[3].metric("Freie Tage 12 Wochen", bt(f12["frei"].sum() / H) if not f12.empty else "0",
                help="Arbeitstage ohne Projekt, Intern oder Abwesenheit, Feiertage ausgenommen")

    vom_team_hinweis(cid, projn, today)

    # ---------------- Projektkarten
    sub("Meine Projekte")
    logos = client_logo_map(projn.reset_index())
    for i in range(0, len(pids), 3):
        cols = st.columns(3)
        for col, pid in zip(cols, pids[i:i + 3]):
            with col.container(border=True):
                b = ms.loc[pid]
                n_vo, n_re = arts.get((pid, "On-Site"), 0), arts.get((pid, "Off-Site"), 0)
                st.markdown(project_card_html(projn.loc[pid], b, logos[pid], n_vo, n_re, nxt.get(pid), lst.get(pid)),
                            unsafe_allow_html=True)
                lbl = "Restbudget verteilen" if b["offen"] > 0.01 else "Tage planen · Ort"
                with st.popover(lbl, width="stretch"):
                    plan_popover(cid, pid, b, projn, "Off-Site" if n_re > n_vo else "On-Site")
    if not pids:
        st.caption("Aktuell keinem laufenden Projekt zugeordnet.")
    a1, a2, _ = st.columns([1.6, 2.2, 3], vertical_alignment="center")
    with a1.popover("＋ Projekt hinzufügen", width="stretch"):
        alle = db.projects()
        rest = alle[~alle["id"].isin(pids)]
        wahl = st.selectbox("Projekt", rest["label"].tolist(), index=None, key=f"mb_addp_{cid}",
                            placeholder="Projekt suchen")
        if st.button("Hinzufügen", disabled=not wahl, key=f"mb_addp_go_{cid}", type="primary"):
            db.add_member(int(rest.loc[rest["label"] == wahl, "id"].iloc[0]), cid)
            ss["mb_msg"] = f"✓ {wahl} hinzugefügt. Tage über die Karte oder unten eintragen."
            st.rerun()
        st.caption("Ganz neues Projekt: Reiter **Projekt anlegen**.")
    a2.toggle("Abgeschlossene Projekte zeigen", key="mb_past",
              help="Standard: nur Projekte mit künftigen Tagen, offenem Budget oder Ende in der Zukunft.")

    # ---------------- Planung 12 Wochen
    sub("Meine nächsten Wochen")
    ss.setdefault("mb_off", 0)
    nb = st.columns([2.2, 0.9, 0.8, 0.9, 1.6], vertical_alignment="center")
    view = nb[0].segmented_control("Ansicht", ["📆 Tage", "📅 Wochen"], default="📆 Tage", key="mb_view",
                                   label_visibility="collapsed")
    view = view or "📆 Tage"
    nb[1].button("◀ Früher", on_click=_mb_shift, args=(-1,), width="stretch", key="mb_prev")
    nb[2].button("Heute", on_click=_mb_shift, args=(0,), width="stretch", key="mb_today")
    nb[3].button("Später ▶", on_click=_mb_shift, args=(1,), width="stretch", key="mb_next")
    n_w = nb[4].selectbox("Wochen", [4, 8, 12], index=2, key="mb_nw", label_visibility="collapsed",
                          format_func=lambda x: f"{x} Wochen")
    start = m0 + dt.timedelta(weeks=ss.mb_off)
    weeks = [start + dt.timedelta(weeks=i) for i in range(n_w)]
    end = weeks[-1] + dt.timedelta(days=4)
    ent = db.entries(start, end, consultant_id=cid)
    # Projekte für Auswahllisten: meine laufenden plus alles, was im Zeitraum schon eingetragen ist
    plist = list(pids)
    if not ent.empty:
        plist += sorted({int(p) for p in ent["project_id"].dropna() if int(p) not in plist and int(p) in projn.index})

    if view == "📅 Wochen":
        wochen_editor(cid, cons, weeks, ent, plist, ms, projn)
    else:
        tabelle = st.toggle("▦ Schnellerfassung als Tabelle", key="mb_edit",
                            help="Aus: Kalender, Tag anklicken zum Bearbeiten. An: Tabelle Projekte × Tage für viele "
                                 "Einträge auf einmal.")
        if tabelle:
            tage_editor(cid, weeks, ent, plist, projn)
        else:
            fact = logic.build_fact(start, end, cons[cons["id"] == cid], ent)
            tage_kalender(cid, weeks, ent, projn, logos, today, fact, plist)
        zeitraum_leeren(cid, plist, projn)
    outlook_export(cid, cons, projn)
    if ss.get("mb_msg"):
        st.toast(ss.pop("mb_msg"))


def _ics_text(t: str) -> str:
    return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_fold(line: str) -> str:
    """Zeilen nach RFC 5545 auf 75 Byte umbrechen."""
    out, cur = [], b""
    for ch in line:
        enc = ch.encode()
        if len(cur) + len(enc) > (75 if not out else 74):
            out.append(cur.decode())
            cur = b""
        cur += enc
    out.append(cur.decode())
    return "\r\n ".join(out)


def _tage_label(stunden: float) -> str:
    """Ganzer Tag ohne Zusatz, Teiltage als Bruchteil."""
    t = float(stunden) / H
    if t >= 1 - 1e-9:
        return ""
    return {0.25: " · ¼ Tag", 0.5: " · ½ Tag", 0.75: " · ¾ Tag"}.get(round(t, 2), f" · {t:g} Tag".replace(".", ","))


REISE_STD = 3.0  # Standard-Reisezeit in Stunden


def build_ics(cid: int, kz: str, ent: pd.DataFrame, projn: pd.DataFrame, tagesblocker: bool = False,
              reise: bool = False, reisezeit: dict | None = None, feiertage: dict | None = None,
              themen: list | None = None) -> bytes:
    """Ganztägige Termine, Umfang in Tagen. Gleiche Einträge an aufeinanderfolgenden Tagen werden zu einem Block
    zusammengefasst. On-Site und Abwesenheiten erscheinen als abwesend, Off-Site und Internes als frei.
    Feste UID je Person, Eintrag und Blockbeginn, damit ein erneuter Import aktualisiert statt doppelt anlegt."""
    jetzt = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    z = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Ressourcenplanung//DE", "CALSCALE:GREGORIAN",
         "METHOD:PUBLISH", "X-WR-CALNAME:Ressourcenplanung"]
    zeilen = []
    for e in ent.itertuples():
        if pd.notna(e.project_id) and int(e.project_id) in projn.index:
            titel = f"{projn.at[int(e.project_id), 'label']} · {e.art}{_tage_label(e.stunden)}"
            kat = "Projekt"
        else:
            n = getattr(e, "notiz", None)
            titel = f"{n.strip() if isinstance(n, str) and n.strip() else e.art}{_tage_label(e.stunden)}"
            kat = e.art
        n_ = getattr(e, "notiz", None)
        team_termin = e.art == "Intern" and isinstance(n_, str) and bool(n_.strip())  # vom Admin gesetzt
        weg = e.art == "On-Site" or e.art in logic.ABWESEND_ARTEN or team_termin
        try:
            upd = pd.Timestamp(e.updated_at)
        except Exception:
            upd = pd.NaT
        zeilen.append({"tag": e.tag, "slot": str(e.slot), "titel": titel, "kat": kat, "weg": weg, "upd": upd})
    # Firmenweite freie Tage und Feiertage aus der Verwaltung: als abwesend
    for tag, name in sorted((feiertage or {}).items()):
        zeilen.append({"tag": tag, "slot": "frei", "titel": name, "kat": "Feiertag", "weg": True, "upd": pd.NaT})
    # Blöcke: gleicher Eintrag (Slot und Titel) an direkt aufeinanderfolgenden Kalendertagen
    bloecke = []
    for r in sorted(zeilen, key=lambda r: (r["slot"], r["titel"], r["tag"])):
        b = bloecke[-1] if bloecke else None
        if b and b["slot"] == r["slot"] and b["titel"] == r["titel"] and r["tag"] == b["bis"] + dt.timedelta(days=1):
            b["bis"] = r["tag"]
            b["upd"] = max([x for x in (b["upd"], r["upd"]) if pd.notna(x)], default=pd.NaT)
        else:
            bloecke.append(r | {"von": r["tag"], "bis": r["tag"]})
    for b in sorted(bloecke, key=lambda b: (b["von"], b["slot"])):
        seq = int(b["upd"].timestamp() // 60) % 2_000_000_000 if pd.notna(b["upd"]) else 0
        uid = f"rp-{cid}-{b['von']:%Y%m%d}-{re.sub(r'[^A-Za-z0-9]', '', b['slot'])}@ressourcenplanung"
        status = ["TRANSP:OPAQUE", "X-MICROSOFT-CDO-BUSYSTATUS:OOF", "X-MICROSOFT-CDO-INTENDEDSTATUS:OOF"] if b["weg"] \
            else ["TRANSP:TRANSPARENT", "X-MICROSOFT-CDO-BUSYSTATUS:FREE", "X-MICROSOFT-CDO-INTENDEDSTATUS:FREE"]
        z += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{jetzt}", f"SEQUENCE:{seq}",
              f"DTSTART;VALUE=DATE:{b['von']:%Y%m%d}", f"DTEND;VALUE=DATE:{b['bis'] + dt.timedelta(days=1):%Y%m%d}",
              f"SUMMARY:{_ics_text(b['titel'])}", f"CATEGORIES:{_ics_text(b['kat'])}", *status,
              "X-MICROSOFT-CDO-ALLDAYEVENT:TRUE", "END:VEVENT"]

    # ---------------- optionale Uhrzeit-Termine für On-Site-Tage
    def _hm(x: float) -> str:
        m = int(round(x * 60))
        return f"{min(m // 60, 23):02d}{(m % 60) if m // 60 < 24 else 59:02d}00"

    def termin(uid: str, tag: dt.date, von: float, bis: float, titel: str, oof: bool) -> list[str]:
        st_ = ["TRANSP:OPAQUE", f"X-MICROSOFT-CDO-BUSYSTATUS:{'OOF' if oof else 'BUSY'}",
               f"X-MICROSOFT-CDO-INTENDEDSTATUS:{'OOF' if oof else 'BUSY'}"]
        return ["BEGIN:VEVENT", f"UID:{uid}@ressourcenplanung", f"DTSTAMP:{jetzt}",
                f"DTSTART;TZID=Europe/Berlin:{tag:%Y%m%d}T{_hm(von)}",
                f"DTEND;TZID=Europe/Berlin:{tag:%Y%m%d}T{_hm(bis)}",
                f"SUMMARY:{_ics_text(titel)}", "CATEGORIES:Projekt", *st_, "END:VEVENT"]

    # On-Site je Kunde: mehrere Projekte beim selben Kunden ergeben eine Reise und einen Tagesblock
    vor_ort, projekte_am_tag, kunde_name = {}, {}, {}
    for e in ent.itertuples():
        if e.art == "On-Site" and pd.notna(e.project_id) and int(e.project_id) in projn.index:
            pid = int(e.project_id)
            kid = int(projn.at[pid, "client_id"]) if "client_id" in projn and pd.notna(projn.at[pid, "client_id"]) \
                else -pid
            kunde_name[kid] = projn.at[pid, "kunde"] if "kunde" in projn else projn.at[pid, "label"]
            d_ = vor_ort.setdefault(kid, {})
            d_[e.tag] = d_.get(e.tag, 0.0) + float(e.stunden)
            projekte_am_tag.setdefault((kid, e.tag), []).append(pid)
    zeit = []
    for kid, tage in vor_ort.items():
        kunde = kunde_name[kid]
        if tagesblocker:
            for tag, h in tage.items():
                pl = list(dict.fromkeys(projekte_am_tag[(kid, tag)]))
                lab = projn.at[pl[0], "label"] if len(pl) == 1 else kunde
                belegt = {s_ for t in (themen or []) if t["tag"] == tag
                          for s_ in (("VM", "NM") if t["slot"] == "Tag" else (t["slot"],))}
                if "VM" not in belegt:  # Hälfte schon durch ein Thema belegt: kein zusätzlicher Blocker
                    zeit += termin(f"rp-{cid}-{tag:%Y%m%d}-k{kid}-vm", tag, 8, 12, f"{lab} · On-Site", False)
                if h >= H - 1e-9 and "NM" not in belegt:  # ganzer Tag: auch Nachmittag, halber nur Vormittag
                    zeit += termin(f"rp-{cid}-{tag:%Y%m%d}-k{kid}-nm", tag, 13, 17, f"{lab} · On-Site", False)
        if reise:
            # Reisezeit: längste hinterlegte Zeit der Projekte dieses Kunden, sonst Standard
            pids_k = {p for (k_, _t), ps in projekte_am_tag.items() if k_ == kid for p in ps}
            rz = max([float((reisezeit or {}).get(p, REISE_STD)) for p in pids_k] or [REISE_STD])
            # zusammenhängende On-Site-Tage beim Kunden: Anreise am Vorabend des ersten, Abreise am letzten Tag
            folge = sorted(tage)
            anfang = [d for d in folge if d - dt.timedelta(days=1) not in tage]
            ende = [d for d in folge if d + dt.timedelta(days=1) not in tage]
            for d in anfang:
                vt = d - dt.timedelta(days=1)
                if vt < heute():  # Einsatz läuft schon, Anreise liegt in der Vergangenheit
                    continue
                zeit += termin(f"rp-{cid}-{vt:%Y%m%d}-k{kid}-an", vt, 17, 17 + rz, f"Anreise {kunde}", True)
            for d in ende:
                # halber letzter Tag (Vormittag On-Site): Abreise direkt nach dem Vormittag
                v = 12 if tage[d] < H - 1e-9 else 17
                zeit += termin(f"rp-{cid}-{d:%Y%m%d}-k{kid}-ab", d, v, v + rz, f"Abreise {kunde}", True)
    for t in themen or []:  # Themen aus der Projektplanung mit Uhrzeit und Teilnehmern
        zeit += _themen_vevent(t, jetzt, _hm)
    if zeit:  # Zeitzone vor den Terminen angeben, das erwartet Outlook
        z[6:6] = ["BEGIN:VTIMEZONE", "TZID:Europe/Berlin",
              "BEGIN:DAYLIGHT", "TZOFFSETFROM:+0100", "TZOFFSETTO:+0200", "TZNAME:CEST",
              "DTSTART:19700329T020000", "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU", "END:DAYLIGHT",
              "BEGIN:STANDARD", "TZOFFSETFROM:+0200", "TZOFFSETTO:+0100", "TZNAME:CET",
              "DTSTART:19701025T030000", "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU", "END:STANDARD",
              "END:VTIMEZONE"]
        z += zeit
    z.append("END:VCALENDAR")
    return ("\r\n".join(_ics_fold(x) for x in z) + "\r\n").encode("utf-8")


# Uhrzeiten der Themenblöcke: (Vorbereitung ab, Thema von, Thema bis, Nachbereitung bis)
# Arbeitstag 8 bis 12 und 13 bis 17 Uhr, Mittagspause 12 bis 13 Uhr
THEMA_ZEITEN = {("Vor Ort", "VM"): (8, 8.5, 11.5, 12), ("Vor Ort", "NM"): (13, 13.5, 16.5, 17),
                ("Vor Ort", "Tag"): (8, 9, 16, 17), ("sonst", "VM"): (8, 8, 12, 12), ("sonst", "NM"): (13, 13, 17, 17),
                ("sonst", "Tag"): (8, 8, 17, 17)}


def wp_mail(cons_row) -> str:
    """W&P-Adresse aus Vor- und Nachname nach dem Muster vorname.nachname@domain (Domain in der Verwaltung)."""
    dom = _s(db.einstellung("wp_mail_domain")).strip().lstrip("@")
    voll = _s(cons_row.get("vollname") if hasattr(cons_row, "get") else "").strip()
    if not dom or " " not in voll:
        return ""
    teile = voll.lower().split()
    tr = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e"})
    vn, nn = teile[0].translate(tr), teile[-1].translate(tr)
    return f"{re.sub(r'[^a-z0-9-]', '', vn)}.{re.sub(r'[^a-z0-9-]', '', nn)}@{dom}"


def themen_fuer(cid: int, von: dt.date, bis: dt.date, projn: pd.DataFrame, cons: pd.DataFrame) -> list:
    """Themenblöcke aus der Projektplanung, an denen diese Person teilnimmt (Wer enthält sie, oder Wer leer und sie
    ist im Projektteam). Rückgabe als Liste fertiger Termindaten für build_ics."""
    bl = db.pp_bloecke_alle(logic.monday(von), bis)
    if bl.empty:
        return []
    mem = db.members()
    team_je = mem.groupby("project_id")["consultant_id"].apply(lambda s: [int(x) for x in s]).to_dict()
    c_by = cons.set_index("id")
    ich = c_by.loc[cid] if cid in c_by.index else None
    out = []
    for b in bl.itertuples():
        if b.status not in ("offen", "erledigt") or b.tag is None or pd.isna(b.tag):
            continue
        pid = int(b.project_id)
        if pid not in projn.index:
            continue
        tag = b.woche + dt.timedelta(days=int(b.tag))
        if not (von <= tag <= bis):
            continue
        wer = db.berater_ids(b) or team_je.get(pid, [])
        if cid not in wer:
            continue
        kt = db.pp_kunden_team(pid)
        mails = {_s(n).strip(): _s(m).strip() for n, m in zip(kt.get("name", []), kt.get("email", []))}
        funk = {_s(n).strip(): _s(f_).strip() for n, f_ in zip(kt.get("name", []), kt.get("funktion", []))}
        wp = [(c_by.at[c_, "vollname"] if c_ in c_by.index and _s(c_by.at[c_, "vollname"]) else
               _s(c_by.at[c_, "name"]) if c_ in c_by.index else str(c_),
               wp_mail(c_by.loc[c_]) if c_ in c_by.index else "") for c_ in wer]
        kunde = [(n, mails.get(n, ""), funk.get(n, "")) for n in _tn_liste(b.teilnehmer)]
        fmt = _s(b.format) or "Vor Ort"
        out.append({"id": int(b.id), "cid": cid, "tag": tag, "slot": _s(b.zeit) if _s(b.zeit) in ("VM", "NM", "Tag")
                    else "VM", "fmt": fmt,
                    "titel": f"{projn.at[pid, 'label']} | {_s(b.thema)}", "thema": _s(b.thema), "ort": _s(b.ort),
                    "wp": wp, "kunde": kunde, "ich": (wp_mail(ich) if ich is not None else ""),
                    "ich_name": _s(ich["vollname"]) if ich is not None else "", "erledigt": b.status == "erledigt",
                    "uhr": _uhr_spanne(getattr(b, "uhrzeit", None))})
    # je Tag: ein Halbtag vormittags, der nächste nachmittags, ganzer Tag belegt beides; nie nebeneinander
    je_tag = {}
    for t in sorted(out, key=lambda t: (t["tag"], {"Tag": 0, "VM": 1, "NM": 2}[t["slot"]], t["id"])):
        frei = je_tag.setdefault(t["tag"], ["VM", "NM"])
        if t["slot"] == "Tag":
            if len(frei) == 2:
                frei.clear()
            else:  # Tag schon zur Hälfte belegt: ganzen Tag auf die freie Hälfte kürzen
                t["slot"] = frei.pop(0) if frei else "NM"
        else:
            t["slot"] = (t["slot"] if t["slot"] in frei else frei[0]) if frei else t["slot"]
            if t["slot"] in frei:
                frei.remove(t["slot"])
        t["zeiten"] = THEMA_ZEITEN[("Vor Ort" if t["fmt"] == "Vor Ort" else "sonst", t["slot"])]
        if t.get("uhr"):  # echte Uhrzeit hinterlegt: Termin genau dann, Vor- und Nachbereitung davor und danach
            a, e = t["uhr"]
            vb = (1.0 if t["slot"] == "Tag" else 0.5) if t["fmt"] == "Vor Ort" else 0.0
            t["zeiten"] = (max(0.0, a - vb), a, e, min(24.0, e + vb))
    return out


def _themen_vevent(t: dict, jetzt: str, _hm) -> list:
    vb, von, bis, nb = t["zeiten"]
    tag = t["tag"]
    besch = [f"Format: {t['fmt']}", "W&P: " + ", ".join(n for n, _ in t["wp"])]
    if t["kunde"]:
        besch.append("Kunde: " + ", ".join(f"{n} ({f_})" if f_ else n for n, _, f_ in t["kunde"]))
    if t["ort"]:
        besch.append(f"Ort: {t['ort']}")
    if t["fmt"] == "Vor Ort":
        besch.append("Vor- und Nachbereitung sind als eigene Blocker eingetragen.")

    def ev(uid, a, e, titel, mit_tn):
        z = ["BEGIN:VEVENT", f"UID:rp-th-{t['id']}-{t['cid']}-{uid}@ressourcenplanung", f"DTSTAMP:{jetzt}",
             f"DTSTART;TZID=Europe/Berlin:{tag:%Y%m%d}T{_hm(a)}", f"DTEND;TZID=Europe/Berlin:{tag:%Y%m%d}T{_hm(e)}",
             f"SUMMARY:{_ics_text(titel)}", "CATEGORIES:Projekt", "TRANSP:OPAQUE",
             "X-MICROSOFT-CDO-BUSYSTATUS:BUSY"]
        if mit_tn:
            z.append(f"DESCRIPTION:{_ics_text(chr(10).join(besch))}")
            if t["ort"]:
                z.append(f"LOCATION:{_ics_text(t['ort'])}")
            if t["ich"]:
                z.append(f"ORGANIZER;CN={_ics_text(t['ich_name'] or t['ich'])}:mailto:{t['ich']}")
            for n, m in t["wp"]:
                if m and m != t["ich"]:
                    z.append(f"ATTENDEE;CN={_ics_text(n)};ROLE=REQ-PARTICIPANT;RSVP=TRUE:mailto:{m}")
            for n, m, _ in t["kunde"]:
                if m:
                    z.append(f"ATTENDEE;CN={_ics_text(n)};ROLE=REQ-PARTICIPANT;RSVP=TRUE:mailto:{m}")
        return z + ["END:VEVENT"]
    out = ev("t", von, bis, t["titel"], True)
    if t.get("vorbereitung", True) and vb < von:
        out += ev("vb", vb, von, f"Vorbereitung: {t['thema']}", False)
    if t.get("vorbereitung", True) and nb > bis:
        out += ev("nb", bis, nb, f"Nachbereitung: {t['thema']}", False)
    return out


def outlook_export(cid: int, cons: pd.DataFrame, projn: pd.DataFrame) -> None:
    """Eigene Planung als .ics für Outlook (ganztägig, als frei)."""
    today = heute()
    kz = str(cons.loc[cons["id"] == cid, "name"].iloc[0]) if (cons["id"] == cid).any() else str(cid)
    with st.expander("📅 In Outlook übernehmen"):
        c1, c2 = st.columns([1.4, 2], vertical_alignment="bottom")
        n = c1.slider("Wochen voraus", 1, 12, 3, key="ol_n")
        dl = c2.empty()
        o1, o2, o3 = st.columns(3)
        tb = o1.checkbox("Tagesblocker On-Site", key="ol_tb", help="An jedem On-Site-Tag zusätzlich 8 bis 12 Uhr und "
                         "13 bis 17 Uhr als beschäftigt, Mittagspause bleibt frei; bei halbem Tag nur 8 bis 12 Uhr. "
                         "Ist eine Tageshälfte schon durch ein Thema aus der Projektplanung belegt, entfällt dort der "
                         "Blocker.")
        rs = o2.checkbox("Mit Anreise und Abreise", key="ol_rs", help="Je zusammenhängendem On-Site-Einsatz: Anreise am "
                         "Vorabend ab 17 Uhr, Abreise am letzten Tag ab 17 Uhr (bei halbem Tag ab 12 Uhr), jeweils als "
                         f"abwesend. Standard {REISE_STD:g} Stunden.")
        start = logic.monday(today)
        bis = start + dt.timedelta(weeks=n, days=-3)
        ent = db.entries(max(today, start), bis, consultant_id=cid)
        rz = db.reisezeiten(cid)
        if rs and o3.checkbox("Reisezeit je Kunde anpassen", key="ol_rz"):
            reisezeit_editor(cid, ent, projn, rz)
            rz = db.reisezeiten(cid)
        ft = {d: n_ for d, n_ in logic.FIRMEN_FEIERTAGE.items() if max(today, start) <= d <= bis}
        t1, t2 = st.columns(2)
        mit_th = t1.checkbox("Meine Themen aus der Projektplanung", value=True, key="ol_th",
                             help="Jedes Thema, für das du eingeteilt bist, als Termin mit Uhrzeit, W&P- und "
                                  "Kundenteilnehmern. Themen anderer Kollegen sind nicht dabei.")
        mit_vb = t2.checkbox("Vor- und Nachbereitung als Blocker", value=True, key="ol_vb", disabled=not mit_th,
                             help="Nur bei Vor-Ort-Themen: ½ Tag 30 min davor und danach, ganzer Tag je 1 h")
        themen = themen_fuer(cid, max(today, start), bis, projn.set_index("id") if "id" in projn else projn,
                             db.consultants(active_only=False, support=True)) if mit_th else []
        for t_ in themen:
            t_["vorbereitung"] = mit_vb
        dl.download_button(f"⬇️ Kalenderdatei ({len(ent)} Einträge, {len(themen)} Themen)",
                           build_ics(cid, kz, ent, projn, tb, rs, rz, ft, themen),
                           file_name=f"Planung_{kz}_{today:%Y%m%d}.ics", mime="text/calendar", width="stretch",
                           disabled=ent.empty and not themen, key="ol_dl")
        st.caption(f"Ab heute bis {bis:%d.%m.%Y}. Immer enthalten: ganztägige Termine, z. B. „Kunde | Projekt · On-Site“, halbe Tage mit „· ½ Tag“; "
                   "gleiche Einträge an aufeinanderfolgenden Tagen erscheinen als ein durchgehender Block. "
                   "**On-Site** und Urlaub, Krankheit, Elternzeit stehen als **abwesend** im Kalender, Off-Site und "
                   "Internes als frei. Team-Termine und freie Tage aus der Verwaltung stehen ebenfalls als **abwesend** "
                   "drin. Optional: **Tagesblocker** (8 bis 12 und 13 bis 17 Uhr, beschäftigt) und **Anreise/Abreise** "
                   "(ab 17 Uhr, je Kunde nur eine Reise, Dauer einstellbar, abwesend). Datei herunterladen und doppelklicken, Outlook übernimmt die "
                   "Termine. Jeder Termin hat eine feste Kennung, damit ein erneuter Download bekannte Termine "
                   "aktualisiert statt sie doppelt anzulegen. Gelöschte Planungen entfernt die Datei nicht aus Outlook.")


def _rz_save(cid: int, pids: tuple, key: str) -> None:
    for pid in pids:
        db.save_reisezeit(cid, pid, float(st.session_state.get(key) or REISE_STD))


def reisezeit_editor(cid: int, ent: pd.DataFrame, projn: pd.DataFrame, rz: dict) -> None:
    """Reisezeit je Kunde mit On-Site-Tagen im Zeitraum; gilt für alle Projekte dieses Kunden und bleibt gespeichert."""
    pids = sorted({int(p) for p, a in zip(ent["project_id"], ent["art"]) if pd.notna(p) and a == "On-Site"
                   and int(p) in projn.index}) if not ent.empty else []
    if not pids:
        st.caption("Im gewählten Zeitraum keine On-Site-Tage.")
        return
    kunden = {}
    for pid in pids:
        kid = int(projn.at[pid, "client_id"]) if pd.notna(projn.at[pid, "client_id"]) else -pid
        kunden.setdefault(kid, []).append(pid)
    logos = client_logo_map(projn.reset_index())
    with st.container(border=True):
        st.markdown(f"<div style='font-weight:700;color:{WP['navy']};margin-bottom:.2rem'>Reisezeit je Kunde "
                    f"<span style='font-weight:400;color:{WP['grey']}'>· Stunden je Strecke, Standard "
                    f"{REISE_STD:g} h</span></div>", unsafe_allow_html=True)
        for kid, ps in sorted(kunden.items(), key=lambda kv: str(projn.at[kv[1][0], "kunde"]).lower()):
            c1, c2 = st.columns([6, 1.4], vertical_alignment="center")
            src = logos.get(ps[0], "")
            c1.markdown(f"<div style='display:flex;align-items:center;gap:.6rem'>"
                        f"<img src='{src}' style='width:26px;height:26px;object-fit:contain;border-radius:4px'>"
                        f"<b style='color:{WP['navy']}'>{html.escape(str(projn.at[ps[0], 'kunde']))}</b></div>",
                        unsafe_allow_html=True)
            k = f"rz_{cid}_k{kid}"
            c2.number_input("Stunden", min_value=0.5, max_value=6.0, step=0.5, format="%.1f", key=k,
                            value=max(float(rz.get(p, REISE_STD)) for p in ps), label_visibility="collapsed",
                            on_change=_rz_save, args=(cid, tuple(ps), k))


UMFANG = {"¼": 0.25, "½": 0.5, "¾": 0.75, "1": 1.0}


def _umfang_label(tage: float) -> str:
    return min(UMFANG, key=lambda k: abs(UMFANG[k] - tage))


def _chips_html(es, projn: pd.DataFrame) -> str:
    chips = []
    if es is not None:
        for e in es.sort_values(["project_id", "art"]).itertuples():
            teil = f"<small>{hh(e.stunden)}</small>" if abs(e.stunden - H) > 1e-9 else ""
            if pd.notna(e.project_id) and int(e.project_id) in projn.index:
                pid = int(e.project_id)
                c = "onsite" if e.art == "On-Site" else "remote"
                chips.append(f"<div class='chip {c}'><i class='lg{pid}'></i>"
                             f"<b>{html.escape(projn.at[pid, 'label'])}</b>{teil}</div>")
            else:
                c = "absent" if e.art in logic.ABWESEND_ARTEN else "intern"
                chips.append(f"<div class='chip {c}' title='{html.escape(art_label(e))}'>"
                             f"<b>{html.escape(art_label(e))}</b>{teil}</div>")
    return "".join(chips) or "<div class='frei'>frei</div>"


def tage_kalender(cid: int, weeks: list[dt.date], ent: pd.DataFrame, projn: pd.DataFrame, logos: dict,
                  today: dt.date, fact: pd.DataFrame, plist: list[int]) -> None:
    """Kalender: Zeilen = Wochen, Spalten = Mo bis Fr. Klick auf einen Tag öffnet die Bearbeitung."""
    used = sorted({int(p) for p in ent["project_id"].dropna()}) if not ent.empty else []
    css = "".join(f".lg{p}{{background-image:url('{logos[p]}')}}" for p in used if p in logos)
    st.markdown(f"<style>{css}</style><div class='legend2'>"
                "<span style='background:#E4E4F6;border-left:3px solid #000055'>🏢 On-Site</span>"
                "<span style='border:1px dashed #6688BB'>🏠 Off-Site</span>"
                "<span style='background:#EBEBEB'>🏛️ Intern</span>"
                "<span style='background:repeating-linear-gradient(45deg,#F4F4F4,#F4F4F4 6px,#EAEAEA 6px,#EAEAEA 12px)'>"
                "🌴 Abwesend</span><span style='box-shadow:inset 0 0 0 2px #B3261E'>mehr als 8 h</span>"
                "<span style='color:#6688BB'>👆 Tag anklicken zum Bearbeiten</span></div>", unsafe_allow_html=True)
    by_day = {d: g for d, g in ent.groupby("tag")} if not ent.empty else {}
    aus = db.austritte().get(int(cid))
    ein = db.eintritte().get(int(cid))
    if not fact.empty:
        fact = fact.assign(ws=fact["tag"].map(logic.monday))
        g = fact.groupby("ws")[["kapazitaet", "projekt", "frei"]].sum()
    else:
        g = pd.DataFrame()
    widths = [1.05, 2, 2, 2, 2, 2, 1.15]
    hc = st.columns(widths, gap="small")
    for c, t in zip(hc, [""] + logic.WOTAG[:5] + ["Auslastung"]):
        c.markdown(f"<div class='calh'>{t}</div>", unsafe_allow_html=True)
    clicked = None
    for ws in weeks:
        wd = week_days(ws)
        rc = st.columns(widths, gap="small", vertical_alignment="center")
        rc[0].markdown(f"<div class='calkw'><b>KW {ws.isocalendar().week:02d}</b>"
                       f"<span>{wd[0]:%d.%m.} bis {wd[-1]:%d.%m.}</span></div>", unsafe_allow_html=True)
        for i, d in enumerate(wd):
            hol = logic.feiertag_name(d)
            es = by_day.get(d)
            tot = float(es["stunden"].sum()) if es is not None else 0.0
            vor = ein is not None and d < ein
            weg = (aus is not None and d > aus) or vor
            state = "aus" if weg else "hol" if hol else "over" if tot > H + 1e-9 else "today" if d == today else \
                "past" if d < today else "std"
            with rc[1 + i].container(border=True, key=f"calday_{d:%Y%m%d}_{state}"):
                if weg:
                    st.markdown(f"<div class='cday'><div class='dn'>{d:%d.%m.}</div>"
                                f"<div class='frei'>{f'ab {ein:%d.%m.}' if vor else 'gekündigt'}</div></div>",
                                unsafe_allow_html=True)
                    continue
                if hol:
                    st.markdown(f"<div class='cday'><div class='dn'>{d:%d.%m.}</div>"
                                f"<div class='frei'>{html.escape(hol)}</div></div>", unsafe_allow_html=True)
                    continue
                st.markdown(f"<div class='cday'><div class='dn'>{d:%d.%m.}</div>{_chips_html(es, projn)}</div>",
                            unsafe_allow_html=True)
                if st.button("bearbeiten", key=f"calbtn_{cid}_{d:%Y%m%d}"):
                    clicked = d
        if ws in g.index and g.at[ws, "kapazitaet"] > 0:
            u = g.at[ws, "projekt"] / g.at[ws, "kapazitaet"]
            frei = g.at[ws, "frei"] / H
            col = WP["alert"] if u > 1.0001 else WP["navy"]
            rc[6].markdown(f"<div class='calu'><b style='color:{col}'>{u:.0%}</b><div class='ubar'><div style='width:"
                           f"{min(u, 1) * 100:.0f}%;background:{col}'></div></div>"
                           f"<span>{bt(frei)} {'Tag' if abs(frei - 1) < 1e-9 else 'Tage'} frei</span></div>",
                           unsafe_allow_html=True)
        elif aus is not None and ws > aus:
            rc[6].markdown("<div class='calu'><span>gekündigt</span></div>", unsafe_allow_html=True)
        elif ein is not None and ws + dt.timedelta(days=4) < ein:
            rc[6].markdown(f"<div class='calu'><span>ab {ein:%d.%m.}</span></div>", unsafe_allow_html=True)
        else:
            rc[6].markdown("<div class='calu'><span>abwesend</span></div>", unsafe_allow_html=True)
    if clicked is not None:
        st.session_state.pop("dd_for", None)
        tag_dialog(cid, clicked, plist, projn)


def _dd_remove(rid: int) -> None:
    ss = st.session_state
    ss.dd_rows = [r for r in ss.dd_rows if r["rid"] != rid]


def _dd_add(opt_map: dict) -> None:
    ss = st.session_state
    wahl = ss.get("dd_add")
    if not wahl:
        return
    art, pid = opt_map[wahl]
    slot = f"p{pid}" if pid is not None else art
    if any(r["slot"] == slot for r in ss.dd_rows):
        ss.dd_add = None
        return
    belegt = sum(UMFANG[ss.get(f"dd_u_{r['rid']}") or _umfang_label(r["tage"])] for r in ss.dd_rows)
    ss.dd_next += 1
    ss.dd_rows.append({"rid": ss.dd_next, "slot": slot, "pid": pid, "art": art,
                       "ort": art if pid is not None else None,
                       "tage": 0.5 if belegt > 0 else 1.0})
    ss.dd_add = None


@st.dialog("Tag bearbeiten", width="large")
def tag_dialog(cid: int, d: dt.date, plist: list[int], projn: pd.DataFrame) -> None:
    ss = st.session_state
    if ss.get("dd_for") != (cid, d):
        es = db.entries(d, d, consultant_id=cid)
        ss.dd_for = (cid, d)
        ss.dd_next = 0
        ss.dd_rows = []
        for e in es.itertuples():
            ss.dd_next += 1
            pid = int(e.project_id) if pd.notna(e.project_id) else None
            ss.dd_rows.append({"rid": ss.dd_next, "slot": e.slot, "pid": pid, "art": e.art,
                               "ort": e.art if pid is not None else None, "tage": e.stunden / H,
                               "notiz": e.notiz if isinstance(getattr(e, "notiz", None), str) else None})
    st.markdown(f"<div class='ptitle'><b>{logic.WOTAG[d.weekday()]} {d:%d.%m.%Y}</b> "
                f"<span>· KW {d.isocalendar().week:02d}</span></div>", unsafe_allow_html=True)
    if not ss.dd_rows:
        st.caption("Noch nichts geplant. Unten Projekt oder Abwesenheit hinzufügen.")
    for r in ss.dd_rows:
        c = st.columns([3.2, 2.2, 2.4, 0.6], vertical_alignment="center")
        if r["pid"] is not None and r["pid"] in projn.index:
            c[0].markdown(f"**{html.escape(projn.at[r['pid'], 'label'])}**")
            c[1].segmented_control("Ort", ["On-Site", "Off-Site"], default=r["ort"] if r["ort"] in ORT_ICON else "On-Site",
                                   key=f"dd_o_{r['rid']}", format_func=lambda x: f"{ORT_ICON[x]} {x}",
                                   label_visibility="collapsed")
        else:
            c[0].markdown(f"**{html.escape(r['notiz']) if r.get('notiz') else ART_ICON.get(r['art'], '') + ' ' + r['art']}**")
        c[2].segmented_control("Umfang", list(UMFANG), default=_umfang_label(r["tage"]), key=f"dd_u_{r['rid']}",
                               format_func=lambda x: f"{x} Tag", label_visibility="collapsed")
        c[3].button("✕", key=f"dd_x_{r['rid']}", on_click=_dd_remove, args=(r["rid"],), type="tertiary",
                    help="Entfernen")
    # Hinzufügen
    opt_map = {}
    for pid in plist:
        opt_map[projn.at[pid, "label"]] = ("On-Site", pid)
    for pid in db.projects()["id"]:
        if int(pid) not in plist:
            opt_map[projn.at[int(pid), "label"]] = ("On-Site", int(pid))
    for a in list(logic.ABWESEND_ARTEN) + list(logic.INTERN_ARTEN):
        opt_map[f"{ART_ICON.get(a, '')} {a}"] = (a, None)
    st.selectbox("＋ Hinzufügen", list(opt_map), index=None, key="dd_add", placeholder="Projekt, Urlaub, Intern …",
                 on_change=_dd_add, args=(opt_map,))
    summe = sum(UMFANG[ss.get(f"dd_u_{r['rid']}") or _umfang_label(r["tage"])] for r in ss.dd_rows)
    if summe > 1.0001:
        st.markdown(f"<span style='color:{WP['alert']};font-weight:700'>⚠ {bt(summe)} Tage an einem Tag "
                    "(überbucht)</span>", unsafe_allow_html=True)
    elif ss.dd_rows:
        st.caption(f"Summe: {bt(summe)} Tag")
    st.divider()
    wd = [d - dt.timedelta(days=d.weekday()) + dt.timedelta(days=i) for i in range(5)]
    andere = [x for x in wd if x != d and not logic.feiertag_name(x)]
    auch = st.pills("Gleich auch für diese Tage übernehmen", andere, selection_mode="multi", key="dd_auch",
                    format_func=lambda x: f"{logic.WOTAG[x.weekday()]} {x:%d.%m.}")
    b1, b2 = st.columns(2)
    if b1.button("Speichern", type="primary", width="stretch", key="dd_save"):
        tage = [d] + list(auch or [])
        rows = []
        for t in tage:
            for r in ss.dd_rows:
                umf = UMFANG[ss.get(f"dd_u_{r['rid']}") or _umfang_label(r["tage"])]
                if r["pid"] is not None:
                    art = ss.get(f"dd_o_{r['rid']}") or r["ort"] or "On-Site"
                    rows.append((cid, t, art, r["pid"], umf * H))
                    db.add_member(r["pid"], cid)
                else:
                    rows.append((cid, t, r["art"], None, umf * H, r.get("notiz")))
        db.clear_days(cid, tage)
        if rows:
            db.upsert_entries(rows, ss.user)
        for k in [k for k in ss.keys() if str(k).startswith("dd_")]:
            ss.pop(k, None)
        ss["mb_msg"] = f"✓ {len(tage)} Tag{'e' if len(tage) > 1 else ''} gespeichert."
        st.rerun()
    if b2.button("Abbrechen", width="stretch", key="dd_cancel"):
        for k in [k for k in ss.keys() if str(k).startswith("dd_")]:
            ss.pop(k, None)
        st.rerun()
    tage_l = [d] + list(auch or [])
    if st.button(f"🗑 {'Tag' if len(tage_l) == 1 else f'{len(tage_l)} Tage'} komplett leeren", type="tertiary",
                 key="dd_clear", help="Löscht alle Einträge an diesem Tag (und an den oben markierten Tagen)"):
        n = db.clear_days(cid, tage_l)
        for k in [k for k in ss.keys() if str(k).startswith("dd_")]:
            ss.pop(k, None)
        ss["mb_msg"] = f"🗑 {n} Einträge gelöscht."
        st.rerun()


def zeitraum_leeren(cid: int, plist: list[int], projn: pd.DataFrame) -> None:
    """Mehrere Tage auf einmal löschen: Zeitraum, optional nur ein Projekt."""
    today = heute()
    ss = st.session_state
    with st.expander("🗑 Planung löschen (Zeitraum, optional nur ein Projekt)"):
        c1, c2, c3 = st.columns([1, 1, 2.2])
        von = c1.date_input("Von", today, format="DD.MM.YYYY", key="zl_von")
        bis = c2.date_input("Bis", today + dt.timedelta(weeks=4), format="DD.MM.YYYY", key="zl_bis")
        opts = {"Alles (Projekte, Urlaub, Intern)": None} | {projn.at[p, "label"]: p for p in plist}
        was = c3.selectbox("Was", list(opts), key="zl_was")
        pid = opts[was]
        e = db.entries(von, bis, consultant_id=cid, project_id=pid) if von <= bis else pd.DataFrame()
        n_del = len(e)
        ok = st.checkbox(f"Ja, {n_del} Einträge löschen", key="zl_ok", disabled=n_del == 0)
        if st.button("🗑 Löschen", disabled=not ok, key="zl_go"):
            n = db.delete_project_days(cid, pid, von, bis)
            ss.pop("zl_ok", None)
            ss["mb_msg"] = f"🗑 {n} Einträge gelöscht."
            st.rerun()


def tage_kalender_html(weeks: list[dt.date], ent: pd.DataFrame, projn: pd.DataFrame, logos: dict,
                       today: dt.date, fact: pd.DataFrame) -> str:
    """Kalender zum Ansehen: Zeilen = Wochen, Spalten = Mo bis Fr, je Tag Logo, Kunde, Ort."""
    used = sorted({int(p) for p in ent["project_id"].dropna()}) if not ent.empty else []
    css = "".join(f".lg{p}{{background-image:url('{logos[p]}')}}" for p in used if p in logos)
    by_day = {d: g for d, g in ent.groupby("tag")} if not ent.empty else {}
    if not fact.empty:
        fact = fact.assign(ws=fact["tag"].map(logic.monday))
        g = fact.groupby("ws")[["kapazitaet", "projekt", "frei"]].sum()
    else:
        g = pd.DataFrame()
    out = [f"<style>{css}</style><div class='legend2' style='margin-bottom:4px'>"
           "<span style='background:#E4E4F6;border-left:3px solid #000055'>🏢 On-Site</span>"
           "<span style='border:1px dashed #6688BB'>🏠 Off-Site</span>"
           "<span style='background:#EBEBEB'>🏛️ Intern</span>"
           "<span style='background:repeating-linear-gradient(45deg,#F4F4F4,#F4F4F4 6px,#EAEAEA 6px,#EAEAEA 12px)'>"
           "🌴 Abwesend</span><span style='box-shadow:inset 0 0 0 2px #B3261E'>mehr als 8 h</span></div>",
           "<table class='cal'><tr><th class='kw'></th>"
           + "".join(f"<th>{w}</th>" for w in logic.WOTAG[:5]) + "<th class='u'>Auslastung</th></tr>"]
    for ws in weeks:
        wd = week_days(ws)
        out.append(f"<tr><td class='kw'><b>KW {ws.isocalendar().week:02d}</b>"
                   f"<span>{wd[0]:%d.%m.} bis {wd[-1]:%d.%m.}</span></td>")
        for d in wd:
            cls = ["d"]
            if d == today:
                cls.append("today")
            if d < today:
                cls.append("past")
            hol = logic.feiertag_name(d)
            if hol:
                out.append(f"<td class='hol'><div class='dn'>{d:%d.%m.}</div>{html.escape(hol)}</td>")
                continue
            es = by_day.get(d)
            tot = float(es["stunden"].sum()) if es is not None else 0.0
            if tot > H + 1e-9:
                cls.append("over")
            chips = []
            if es is not None:
                for e in es.sort_values(["project_id", "art"]).itertuples():
                    teil = f"<small>{hh(e.stunden)}</small>" if abs(e.stunden - H) > 1e-9 else ""
                    if pd.notna(e.project_id) and int(e.project_id) in projn.index:
                        pid = int(e.project_id)
                        p = projn.loc[pid]
                        c = "onsite" if e.art == "On-Site" else "remote"
                        chips.append(f"<div class='chip {c}' title='{html.escape(p['label'])} · {e.art} · "
                                     f"{hh(e.stunden)}'><i class='lg{pid}'></i><b>{html.escape(p['label'])}</b>"
                                     f"{teil}</div>")
                    else:
                        c = "absent" if e.art in logic.ABWESEND_ARTEN else "intern"
                        chips.append(f"<div class='chip {c}' title='{html.escape(art_label(e))}'>"
                             f"<b>{html.escape(art_label(e))}</b>{teil}</div>")
            body = "".join(chips) or "<div class='frei'>frei</div>"
            out.append(f"<td class='{' '.join(cls)}'><div class='dn'>{d:%d.%m.}</div>{body}</td>")
        if ws in g.index and g.at[ws, "kapazitaet"] > 0:
            u = g.at[ws, "projekt"] / g.at[ws, "kapazitaet"]
            frei = g.at[ws, "frei"] / H
            col = WP["alert"] if u > 1.0001 else WP["navy"]
            out.append(f"<td class='u'><b style='color:{col}'>{u:.0%}</b><div class='ubar'><div style='width:"
                       f"{min(u, 1) * 100:.0f}%;background:{col}'></div></div>"
                       f"<span>{bt(frei)} {'Tag' if abs(frei - 1) < 1e-9 else 'Tage'} frei</span></td>")
        else:
            out.append("<td class='u'><span>abwesend</span></td>")
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def _opt_proj(pid: int, ort: str, projn: pd.DataFrame) -> str:
    return f"{ORT_ICON[ort]} {projn.at[pid, 'label']}"


def _opt_art(art: str) -> str:
    return f"{ART_ICON.get(art, '')} {art}"


EDIT_WOCHEN = 4  # Standard für die Schnellerfassung, frei wählbar 1 bis 12


def _te_wert(icon: str, tage: float) -> str:
    """Zellwert im Tages-Editor, z. B. '🏢 1', '🏠 ½', '🌴 1'."""
    t = {1.0: "1", 0.5: "½"}.get(round(tage, 2), bt(tage))
    return f"{icon} {t}"


def _te_parse(v: str) -> tuple[str, float] | None:
    """'🏢 ½' -> ('🏢', 0.5); leer -> None"""
    if v is None or not str(v).strip():
        return None
    icon, _, t = str(v).strip().partition(" ")
    t = t.strip()
    tage = 0.5 if t == "½" else _num(t)
    return (icon, tage) if tage > 0 else None


A_OPTS = {"1": 1.0, "½": 0.5}  # Abwesenheit / Intern: nur Umfang, die Art steht in der Zeile


def tage_editor(cid: int, weeks: list[dt.date], ent: pd.DataFrame, plist: list[int], projn: pd.DataFrame) -> None:
    """Schnellerfassung: oben Projekte (nur On-Site/Off-Site, ganzer/halber Tag), darunter Abwesenheit und Intern
    (nur ganzer/halber Tag). Spalten = Arbeitstage, je Block bis zu vier Wochen."""
    ss = st.session_state
    c1, c2 = st.columns([2, 3], vertical_alignment="bottom")
    n_wo = c1.slider("Wochen planen", 1, 12, EDIT_WOCHEN, key="mb_te_n",
                     help="Ab der oben gewählten Woche (◀ Früher / Später ▶). Bei vielen Wochen seitlich scrollen.")
    weeks = [weeks[0] + dt.timedelta(weeks=i) for i in range(n_wo)]
    days = [ws + dt.timedelta(days=i) for ws in weeks for i in range(5)]
    c2.caption(f"KW {weeks[0].isocalendar().week:02d} bis KW {weeks[-1].isocalendar().week:02d} · "
               f"{days[0]:%d.%m.} bis {days[-1]:%d.%m.%Y}")
    ent = db.entries(days[0], days[-1], consultant_id=cid)
    e = ent[ent["tag"].isin(days)].copy() if not ent.empty else ent
    if not e.empty:
        e["key"] = [f"p{int(p)}" if pd.notna(p) else a for p, a in zip(e["project_id"], e["art"])]
    keys_p = [f"p{p}" for p in plist]
    keys_a = ["Urlaub", "Intern"] + [a for a in ("Akquise", "Krank", "Elternzeit", "Sabbatical")
                                     if not e.empty and (e["art"] == a).any()]
    # kurze Spaltenköpfe, bei mehr als vier Wochen mit Monat, damit sie eindeutig bleiben
    col = {d: f"{logic.WOTAG[d.weekday()]} {d.day}." + (f"{d.month}." if n_wo > 4 else "") for d in days}
    cell = {}
    if not e.empty:
        for r in e.itertuples():
            t = r.stunden / H
            if r.key.startswith("p"):
                cell[(r.key, r.tag)] = _te_wert(ORT_ICON.get(r.art, "🏢"), t)
            else:
                cell[(r.key, r.tag)] = {1.0: "1", 0.5: "½"}.get(round(t, 2), bt(t))

    CW = 66  # Spaltenbreite je Tag in px
    breite = CW * len(days) + 2
    aus = db.austritte().get(int(cid))
    ein = db.eintritte().get(int(cid))

    def weg(d: dt.date) -> bool:
        return (aus is not None and d > aus) or (ein is not None and d < ein)

    def tabelle(keys: list[str]) -> pd.DataFrame:
        rows = []
        for kk in keys:
            r = {"key": kk}
            for d in days:
                r[col[d]] = "⛔" if weg(d) else "🎉" if logic.feiertag_name(d) else cell.get((kk, d), LEER)
            rows.append(r)
        return pd.DataFrame(rows, columns=["key"] + list(col.values()))

    def label(kk: str) -> str:
        return projn.at[int(kk[1:]), "label"] if kk.startswith("p") else f"{ART_ICON.get(kk, '')} {kk}"

    def cfg_für(df: pd.DataFrame, opts: list[str]) -> dict:
        cfg = {"key": None}
        for d, c in col.items():
            o = list(opts) + ["🎉", "⛔"] + [v for v in df[c] if v not in opts and v not in ("🎉", "⛔")]
            hol = logic.feiertag_name(d)
            cfg[c] = st.column_config.SelectboxColumn(
                c, options=o, width=CW, disabled=weg(d),
                help=f"KW {d.isocalendar().week:02d}" + (" · keine Planung (vor Eintritt bzw. nach Austritt)" if weg(d) else
                                                        f" · Feiertag: {hol}" if hol else ""))
        return cfg

    # KW-Balken über den Tagen: abwechselnd hellblau und hellgrau, scrollt zusammen mit den Tabellen
    farben = [("#E6EDF8", WP["navy"]), ("#EFEFF2", "#4A4A5A")]
    band = "".join(
        f"<div style='width:{5 * CW}px;background:{farben[i % 2][0]};color:{farben[i % 2][1]}' class='kwb'>"
        f"<b>KW {ws.isocalendar().week:02d}</b><span>{ws:%d.%m.} bis {ws + dt.timedelta(days=4):%d.%m.}</span></div>"
        for i, ws in enumerate(weeks))
    # eigene Tageszeile liegt über dem Tabellenkopf: keine Symbole, kein Sortieren per Klick
    tage_zeile = "".join(f"<div style='width:{CW}px'>{html.escape(col[d])}</div>" for d in days)
    st.markdown(
        "<style>[class*='st-key-te_scroll']{overflow-x:auto;overflow-y:hidden;scrollbar-width:none}"
        "[class*='st-key-te_scroll']::-webkit-scrollbar{display:none}"
        ".st-key-te_scroll_s{scrollbar-width:auto;padding-bottom:4px}"
        ".st-key-te_scroll_s::-webkit-scrollbar{display:block;height:10px}"
        f"[class*='st-key-te_inner']{{width:{breite}px;min-width:{breite}px}}"
        ".kwwrap{position:relative;height:30px}"
        ".kwband{display:flex;height:30px;margin-left:1px}"
        ".kwb{display:flex;align-items:center;gap:.5rem;padding:0 .6rem;font-size:.8rem;border-radius:6px 6px 0 0;"
        "box-sizing:border-box;border-right:2px solid #fff}"
        ".kwb span{font-size:.72rem;opacity:.75}.kwsp{height:30px}"
        f".kwdays{{position:absolute;top:31px;left:1px;height:35px;width:{breite - 2}px;display:flex;z-index:20;"
        "background:#F8F8FB;border-bottom:1px solid #E4E4EC;border-radius:8px 8px 0 0;cursor:default}"
        f".kwdays div{{box-sizing:border-box;padding-left:9px;display:flex;align-items:center;font-size:.8rem;"
        f"color:{WP['navy']};border-right:1px solid #ECECF2}}"
        ".lbl{border:1px solid #E4E4EC;border-radius:8px;overflow:hidden;box-sizing:border-box;background:#fff}"
        ".lbl div{height:35px;box-sizing:border-box;border-top:1px solid #ECECF2;padding:0 10px;display:flex;"
        f"align-items:center;font-size:.86rem;color:{WP['navy']};white-space:nowrap;overflow:hidden;"
        "text-overflow:ellipsis}"
        ".lbl div.h{border-top:0;background:#F8F8FB;color:#6B6B80;font-size:.8rem}</style>", unsafe_allow_html=True)
    band_html = f"<div class='kwwrap'><div class='kwband'>{band}</div><div class='kwdays'>{tage_zeile}</div></div>"

    def label_html(titel: str, zeilen: list[str], hoehe: int) -> str:
        kopf = hoehe - 2 - 35 * len(zeilen)
        return (f"<div class='lbl' style='height:{hoehe}px'><div class='h' style='height:{kopf}px'>"
                f"{html.escape(titel)}</div>" + "".join(f"<div title='{html.escape(z)}'>{html.escape(z)}</div>"
                                                      for z in zeilen) + "</div>")

    st.caption("**Projekte:** 🏢 On-Site oder 🏠 Off-Site, **1** = ganzer Tag, **½** = halber Tag; mehrere Projekte am "
               "selben Tag sind möglich. **Abwesenheit und Intern:** nur 1 oder ½. 🎉 = Feiertag, ⛔ = vor dem Eintritt bzw. nach dem Austritt. Seitlich scrollen, "
               "danach speichern.")
    orig_p, orig_a = tabelle(keys_p), tabelle(keys_a)
    h_p, h_a = 38 + 35 * max(len(orig_p), 1), 38 + 35 * len(orig_a)
    k_p, k_a = f"mb_te3p_{cid}_{weeks[0]}_{n_wo}", f"mb_te3a_{cid}_{weeks[0]}_{n_wo}"
    # je Tabelle eine Zeile: links die festen Namen, rechts der scrollbare Bereich (alle Bereiche scrollen gemeinsam)
    if not orig_p.empty:
        links, rechts = st.columns([1.7, 8.3], gap="small")
        links.markdown("<div class='kwsp'></div>", unsafe_allow_html=True)
        links.markdown(label_html("Projekt", [label(k) for k in keys_p], h_p), unsafe_allow_html=True)
        with rechts, st.container(key="te_scroll_p"), st.container(key="te_inner_p"):
            st.markdown(band_html, unsafe_allow_html=True)
            ed_p = st.data_editor(orig_p, column_config=cfg_für(orig_p, [LEER, "🏢 1", "🏢 ½", "🏠 1", "🏠 ½"]),
                                  hide_index=True, width=breite, num_rows="fixed", key=k_p, height=h_p)
    else:
        ed_p = orig_p
    links, rechts = st.columns([1.7, 8.3], gap="small")
    links.markdown("<div class='kwsp'></div>", unsafe_allow_html=True)
    links.markdown(label_html("Abwesenheit / Intern", [label(k) for k in keys_a], h_a), unsafe_allow_html=True)
    with rechts, st.container(key="te_scroll_a"), st.container(key="te_inner_a"):
        st.markdown(band_html, unsafe_allow_html=True)
        ed_a = st.data_editor(orig_a, column_config=cfg_für(orig_a, [LEER, "1", "½"]),
                              hide_index=True, width=breite, num_rows="fixed", key=k_a, height=h_a)
    # Tagessumme aus der aktuellen Eingabe, noch vor dem Speichern
    summe = {}
    for d, c in col.items():
        if weg(d) or logic.feiertag_name(d):
            summe[c] = "⛔" if weg(d) else "🎉"
            continue
        t = sum((_te_parse(v) or ("", 0.0))[1] for v in ed_p[c]) if not ed_p.empty else 0.0
        t += sum(A_OPTS.get(str(v).strip(), 0.0) for v in ed_a[c])
        summe[c] = "" if t == 0 else (f"⚠ {bt(t)}" if t > 1.0001 else bt(t))
    sdf = pd.DataFrame([summe], columns=list(col.values()))
    woche = {col[ws + dt.timedelta(days=j)]: i for i, ws in enumerate(weeks) for j in range(5)}
    sty = sdf.style.map(lambda v: f"color:{WP['alert']};font-weight:700" if str(v).startswith("⚠")
                        else f"color:{WP['navy']};font-weight:600")
    sty = sty.apply(lambda c: [f"background-color:{farben[woche.get(c.name, 0) % 2][0]}"] * len(c), axis=0)
    links, rechts = st.columns([1.7, 8.3], gap="small")
    links.markdown(label_html("", ["Σ Tage je Tag"], 73), unsafe_allow_html=True)
    with rechts, st.container(key="te_scroll_s"), st.container(key="te_inner_s"):
        st.dataframe(sty, width=breite, hide_index=True, height=73,
                     column_config={c: st.column_config.TextColumn(c, width=CW) for c in col.values()})
    # Seitlich scrollen mit Touchpad, Kipp-Mausrad oder Shift + Mausrad im Bereich der Tabellen
    components.html("""<script>
    const doc = window.parent.document;
    let sync = false;
    const alle = () => [...doc.querySelectorAll("[class*='st-key-te_scroll']")];
    function setze(x, quelle) {
      sync = true;
      alle().forEach((o) => { if (o !== quelle) o.scrollLeft = x; });
      sync = false;
    }
    function bind() {
      alle().forEach((el) => {
        if (el.dataset.wheel) return;
        el.dataset.wheel = '1';
        el.addEventListener('wheel', (e) => {
          const dx = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : (e.shiftKey ? e.deltaY : 0);
          if (!dx) return;
          el.scrollLeft += dx;
          setze(el.scrollLeft, el);
          e.preventDefault();
          e.stopPropagation();
        }, {capture: true, passive: false});
        el.addEventListener('scroll', () => { if (!sync) setze(el.scrollLeft, el); });
      });
    }
    bind();
    setInterval(bind, 800);
    </script>""", height=0)
    if orig_p.empty:
        st.caption("Noch keine Projekte. Über **Projekt anlegen** oder im Kalender hinzufügen.")
    if st.button("Änderungen speichern", type="primary", key="mb_te_save"):
        ups, dels, skip = [], [], 0
        for orig, ed, projekt in ((orig_p, ed_p, True), (orig_a, ed_a, False)):
            for i in range(len(orig)):
                kk = orig.at[i, "key"]
                for d, c in col.items():
                    old, new = orig.at[i, c], ed.at[i, c]
                    new = LEER if new is None else new
                    if old == new:
                        continue
                    if weg(d) or logic.feiertag_name(d):
                        skip += 1
                        continue
                    if projekt:
                        p = _te_parse(new)
                        if p is None:
                            dels.append((d, kk))
                        else:
                            ups.append((cid, d, "Off-Site" if p[0] == "🏠" else "On-Site", int(kk[1:]), p[1] * H))
                    else:
                        t = A_OPTS.get(str(new).strip())
                        if t is None:
                            dels.append((d, kk))
                        else:
                            ups.append((cid, d, kk, None, t * H))
        if ups:
            db.upsert_entries(ups, ss.user)
        if dels:
            db.delete_slots(cid, dels)
        n = len(ups) + len(dels)
        ss.pop(k_p, None)
        ss.pop(k_a, None)
        ss["mb_msg"] = (f"✓ {n} Einträge gespeichert." if n else "Keine Änderungen.") + \
                       (" Feiertage bleiben frei." if skip else "")
        st.rerun()


def wochen_editor(cid: int, cons: pd.DataFrame, weeks: list[dt.date], ent: pd.DataFrame, plist: list[int],
                  ms: pd.DataFrame, projn: pd.DataFrame) -> None:
    """Wochenmatrix: je Projekt bzw. Abwesenheit Tage pro Woche, die App verteilt auf freie Tage."""
    ss = st.session_state
    user = ss.user
    start, end = weeks[0], weeks[-1] + dt.timedelta(days=4)
    e = ent.copy()
    if not e.empty:
        e["key"] = [f"p{int(p)}" if pd.notna(p) else a for p, a in zip(e["project_id"], e["art"])]
        e["ws"] = e["tag"].map(logic.monday)
    wk_days = e.groupby(["key", "ws"])["stunden"].sum().div(H).to_dict() if not e.empty else {}
    keys = [f"p{p}" for p in plist]
    sonst = ["Urlaub", "Intern"] + [a for a in ("Krank", "Akquise", "Elternzeit", "Sabbatical")
                                    if not e.empty and (e["art"] == a).any()]
    rows = []
    for kk in keys + sonst:
        if kk.startswith("p"):
            pid = int(kk[1:])
            b = ms.loc[pid] if pid in ms.index else None
            arts = e.loc[e["key"] == kk, "art"] if not e.empty else pd.Series(dtype=str)
            ort = arts.mode().iat[0] if len(arts) else "On-Site"
            row = {"key": kk, "Projekt": projn.at[pid, "label"], "Ort": ort,
                   "Rest": "" if b is None else bt(b["offen"])}
        else:
            row = {"key": kk, "Projekt": _opt_art(kk), "Ort": LEER, "Rest": ""}
        for ws in weeks:
            v = wk_days.get((kk, ws), 0.0)
            row[_kw_col(ws)] = bt(v) if v else LEER
        rows.append(row)
    original = pd.DataFrame(rows)
    kw_cols = [_kw_col(w) for w in weeks]
    tage_opts = [LEER] + [bt(x / 2) for x in range(1, 11)]
    for c_ in kw_cols:
        tage_opts += [v for v in original[c_] if v.strip() and v not in tage_opts]
    cfg = {"key": None,
           "Projekt": st.column_config.TextColumn("Projekt / Tätigkeit", disabled=True, width="medium"),
           "Ort": st.column_config.SelectboxColumn("Ort", options=["On-Site", "Off-Site", LEER], width="small",
                                                   help="Ändern = alle Tage des Projekts in den angezeigten Wochen "
                                                        "umstellen. Gilt auch für neu eingetragene Tage."),
           "Rest": st.column_config.TextColumn("Restbudget", disabled=True, width="small", help=HLP_REST)}
    for c_ in kw_cols:
        cfg[c_] = st.column_config.SelectboxColumn(c_, options=tage_opts, width="small")
    st.caption("Tage pro Woche wählen (0,5 = halber Tag), leeren = keine Tage. Die App verteilt sie auf freie "
               "Arbeitstage der Woche, Feiertage ausgenommen. Genaue Tage: Ansicht **📆 Tage**.")
    key = f"mb_ed_{cid}_{start}_{len(weeks)}"
    edited = st.data_editor(original, column_config=cfg, hide_index=True, width="stretch", num_rows="fixed",
                            key=key, height=38 + 35 * max(len(original), 1))
    fact = logic.build_fact(start, end, cons[cons["id"] == cid], ent)
    if not fact.empty:
        fact["ws"] = fact["tag"].map(logic.monday)
        g = fact.groupby("ws")[["kapazitaet", "projekt"]].sum()
        summ = pd.DataFrame([{_kw_col(w): (g.at[w, "projekt"] / g.at[w, "kapazitaet"]
                                           if w in g.index and g.at[w, "kapazitaet"] else None) for w in weeks}],
                            index=["Auslastung"])
        st.dataframe(styled_pct(summ), width="stretch")
    if st.button("Änderungen speichern", type="primary", key="mb_save"):
        n = 0
        for i, r in edited.iterrows():
            o = original.iloc[i]
            kk = o["key"]
            pid = int(kk[1:]) if kk.startswith("p") else None
            ort = r["Ort"] if pid is not None and r["Ort"] in ("On-Site", "Off-Site") else "On-Site"
            art = ort if pid is not None else kk
            for w in weeks:
                c_ = _kw_col(w)
                if abs(_num(o[c_]) - _num(r[c_])) > 1e-9:
                    n += db.set_week_target(cid, w, art, pid, _num(r[c_]), ort, user)
            if pid is not None and o["Ort"] != r["Ort"] and r["Ort"] in ("On-Site", "Off-Site"):
                n += db.set_ort(cid, pid, start, end, r["Ort"], user)
        ss.pop(key, None)
        ss["mb_msg"] = f"✓ Gespeichert ({n} Tage angepasst)." if n else "Keine Änderungen."
        st.rerun()


# ====================================================================== Reiter: Projekt anlegen
def page_projekt() -> None:
    today = heute()
    ss = st.session_state
    user = ss.user
    header("Projekt anlegen", "Kunde mit Logo, Team und Tage je Mitarbeiter in einem Durchgang")
    cons = im_team(db.consultants(), heute())
    names = cons["name"].tolist()
    plab = person_label(cons)
    idmap = dict(zip(cons["name"], cons["id"]))
    mode = st.segmented_control("Was möchtest du tun?", ["＋ Neues Projekt", "✏️ Bestehendes bearbeiten"],
                                default="＋ Neues Projekt", key="pa_mode", label_visibility="collapsed")
    if ss.get("pa_msg"):
        st.success(ss.pop("pa_msg"))
    edit = mode == "✏️ Bestehendes bearbeiten"
    pre, pid = None, None
    if edit:
        allp = db.projects(active_only=False).sort_values(["aktiv", "label"], ascending=[False, True])
        labels = [l_ + ("" if a else " (abgeschlossen)") for l_, a in zip(allp["label"], allp["aktiv"])]
        wahl = st.selectbox("Projekt wählen", labels, index=None, key="pa_sel", placeholder="Projekt suchen")
        if not wahl:
            return
        pre = allp.iloc[labels.index(wahl)]
        pid = int(pre["id"])
    k = f"{pid or 'neu'}"

    # ---------------- 1 | Kunde & Logo
    sub("1 | Kunde und Logo")
    if edit:
        cl = db.clients(active_only=False).set_index("id").loc[int(pre["client_id"])]
        c1, c2 = st.columns([3, 2])
        kname = c1.text_input("Kunde", cl["name"], key=f"pa_kname_{k}")
        dom = c2.text_input("Website (für automatisches Logo)", _s(cl["domain"]), key=f"pa_dom_{k}")
        cid_k, new_name, has_logo = int(pre["client_id"]), None, isinstance(cl["logo"], str) and bool(cl["logo"])
        cur_logo = logo(cl["name"], dom, cl["logo"])
    else:
        cid_k, new_name, dom = client_picker(f"pa{k}")
        kname = new_name
        has_logo = False
        cur_logo = None
        if cid_k:
            cl = db.clients(active_only=False).set_index("id").loc[cid_k]
            has_logo = isinstance(cl["logo"], str) and bool(cl["logo"])
            cur_logo = logo(cl["name"], cl["domain"], cl["logo"])
        elif new_name:
            cur_logo = logo(new_name, dom, None)
    lc1, lc2 = st.columns([1, 5], vertical_alignment="center")
    if cur_logo:
        lc1.image(cur_logo, width=64)
    up = lc2.file_uploader("Kundenlogo hochladen (PNG, JPG oder SVG)", type=["png", "jpg", "jpeg", "svg"],
                           key=f"pa_logo_{k}")
    if (cid_k or new_name) and not has_logo and not up:
        lc2.caption("💡 Noch kein eigenes Logo hinterlegt. Bitte hochladen, damit es in Kalender und Übersicht "
                    "erscheint. Ohne Upload wird das Logo über die Website gesucht.")

    # ---------------- 2 | Projekt & Budget
    sub("2 | Projekt")
    c1, c2 = st.columns([3, 2])
    pname = c1.text_input("Projektname", pre["name"] if edit else "", key=f"pa_name_{k}",
                          placeholder="z. B. OpEx 2.0")
    leit_default = (cons.loc[cons["id"] == pre["leiter_id"], "name"].iloc[0]
                    if edit and pd.notna(pre["leiter_id"]) and (cons["id"] == pre["leiter_id"]).any()
                    else user if user in names else names[0])
    leiter = c2.selectbox("Projektleitung", names, index=names.index(leit_default), key=f"pa_leit_{k}",
                          format_func=lambda n: plab.get(n, n))
    teur0 = float(pre["budget_teur"]) if edit and "budget_teur" in pre and pd.notna(pre["budget_teur"]) else 0.0
    c3, c4, c5 = st.columns([1, 1, 1])
    budget_teur = c5.number_input("Projektbudget TEUR", min_value=0.0, step=5.0, value=teur0, format="%.1f",
                                  key=f"pa_teur_{k}", help="Honorarbudget laut Angebot in TEUR. Unten siehst du, "
                                  "wie viel davon die Tage je Mitarbeiter mit ihrem Tagessatz verbrauchen.")
    start = c3.date_input("Start", pre["start"] if edit and pd.notna(pre["start"]) else today,
                          format="DD.MM.YYYY", key=f"pa_start_{k}")
    ende = c4.date_input("Ende", pre["ende"] if edit and pd.notna(pre["ende"]) else today + dt.timedelta(days=90),
                         format="DD.MM.YYYY", key=f"pa_ende_{k}")

    # ---------------- 3 | Team & Tage je Mitarbeiter
    sub("3 | Team: Tage je Mitarbeiter")
    stats = {}
    if edit:
        ms = logic.member_stats(db.entries(project_id=pid), db.members(pid), today)
        cmap = dict(zip(db.consultants(active_only=False)["id"], db.consultants(active_only=False)["name"]))
        for m in ms.itertuples():
            n_ = cmap.get(int(m.consultant_id))
            if n_:
                stats[n_] = (float(m.budget), float(m.gebucht + m.verg + m.geplant), float(m.offen))
    vorauswahl = [n_ for n_ in stats if n_ in names] if edit else ([user] if user in names else [])
    wer = st.pills("Wer ist im Projekt?", names, selection_mode="multi", default=vorauswahl, key=f"pa_wer_{k}",
                   format_func=lambda n: plab.get(n, n))
    satz = dict(zip(cons["name"], pd.to_numeric(cons["tagessatz_eff"], errors="coerce").fillna(0.0)))
    team_rows = []
    if not wer:
        st.caption("Oben die Mitarbeiter anklicken, die im Projekt sind.")
    for n_ in wer:
        b0, v0, o0 = stats.get(n_, (0.0, 0.0, 0.0))
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([2.2, 1.4, 2.4, 1.6], vertical_alignment="center")
            c1.markdown(f"**{html.escape(plab.get(n_, n_))}**")
            tage = c2.number_input("Tage", min_value=0.0, step=0.5, value=b0, key=f"pa_bt_{k}_{n_}",
                                   label_visibility="collapsed", format="%.1f")
            if edit and n_ in stats:
                offen = tage - v0
                farbe = WP["alert"] if offen < -0.01 else WP["navy"]
                c3.markdown(f"<span style='color:{WP['mid']};font-size:.85rem'>verplant <b>{bt(v0)}</b> · offen "
                            f"<b style='color:{farbe}'>{bt(offen)}</b> BT</span>", unsafe_allow_html=True)
            else:
                c3.markdown(f"<span style='color:{WP['mid']};font-size:.85rem'>Beratertage für "
                            f"{html.escape(n_)}</span>", unsafe_allow_html=True)
            s_ = satz.get(n_, 0.0)
            c4.markdown(f"<div style='text-align:right;font-size:.85rem'><b>{teur_txt(float(tage or 0) * s_)}</b>"
                        f"<br><span style='color:{WP['mid'] if s_ else WP['alert']}'>"
                        + (f"{bt(tage or 0)} BT × {f'{s_:,.0f}'.replace(',', '.')} €" if s_ else
                           "kein Tagessatz hinterlegt (Team)") + "</span></div>", unsafe_allow_html=True)
        team_rows.append((n_, float(tage or 0)))
    team = pd.DataFrame(team_rows, columns=["Mitarbeiter", "Budget BT"])
    budget = float(team["Budget BT"].sum()) if not team.empty else 0.0
    wert = sum(t_ * satz.get(n_, 0.0) for n_, t_ in team_rows) / 1000
    rest = budget_teur - wert
    farbe = WP["alert"] if rest < -0.05 else "#2E7D32"
    st.markdown(f"<div class='kpis'><div><b>{bt(budget)} BT</b><span>Beratertage gesamt</span></div>"
                f"<div><b>{teur_txt(budget_teur * 1000)}</b><span>Projektbudget</span></div>"
                f"<div><b>{teur_txt(wert * 1000)}</b><span>Wert der Tage (Tage × Tagessatz)</span></div>"
                f"<div><b style='color:{farbe}'>{teur_txt(rest * 1000)}</b><span>"
                f"{'über Budget' if rest < -0.05 else 'bleibt übrig'}</span></div></div>", unsafe_allow_html=True)
    if budget_teur and wert:
        st.progress(min(1.0, wert / budget_teur),
                    text=f"{wert / budget_teur * 100:.0f} % des Projektbudgets durch Beratertage belegt")

    # ---------------- 4 | Direkt einplanen (optional)
    sub("4 | Direkt in die Wochen einplanen (optional)")
    plan = st.toggle("Budgettage der Berater automatisch auf die Wochen verteilen", key=f"pa_plan_{k}",
                     help="Verteilt je Berater die noch offenen Tage ab Projektstart. Feinschliff danach in "
                          "**Mein Bereich**.")
    if plan:
        p1, p2 = st.columns(2)
        pw = p1.segmented_control("Tage pro Woche", [1, 2, 3, 4, 5], default=4, key=f"pa_pw_{k}")
        ort = p2.segmented_control("Ort", ["On-Site", "Off-Site"], default="On-Site", key=f"pa_ort_{k}",
                                   format_func=lambda x: f"{ORT_ICON[x]} {x}")

    ok = bool((cid_k or new_name) and pname.strip() and start <= ende and len(team))
    b1, b2, _ = st.columns([1.6, 1.6, 4])
    if b1.button("Änderungen speichern" if edit else "Projekt anlegen", type="primary", disabled=not ok,
                 key=f"pa_go_{k}"):
        if new_name:
            cid_k = db.create_client(new_name, dom)
        if edit:
            db.update_client(cid_k, kname, dom)
            db.update_project_core(pid, cid_k, pname, budget)
        else:
            pid = db.ensure_project(cid_k, pname)
            db.update_project_core(pid, cid_k, pname, budget)
        db.update_project_teur(pid, budget_teur)
        db.update_project_meta(pid, start=start, ende=ende, leiter_id=idmap.get(leiter), aktiv=True)
        db.set_members(pid, [(idmap[r["Mitarbeiter"]], float(r["Budget BT"] or 0)) for _, r in team.iterrows()
                             if r["Mitarbeiter"] in idmap])
        if up is not None:
            mime = "image/svg+xml" if up.name.lower().endswith(".svg") else up.type
            db.set_logo(cid_k, f"data:{mime};base64,{base64.b64encode(up.getvalue()).decode()}")
        n = 0
        if plan:
            ms2 = logic.member_stats(db.entries(project_id=pid), db.members(pid), today)
            for m in ms2.itertuples():
                if m.offen > 0.01:
                    n += len(db.distribute_open(int(m.consultant_id), pid, m.offen, max(start, today),
                                                float(pw or 4), ort or "On-Site", user))
        for kk in list(ss.keys()):
            if str(kk).startswith("pa") and kk not in ("pa_mode", "pa_sel"):
                ss.pop(kk, None)
        ss["pa_msg"] = (f"✓ Projekt **{pname.strip()}** {'gespeichert' if edit else 'angelegt'}"
                        + (f", in {n} Wochen eingeplant." if n else ".")
                        + " Planung der Tage: Reiter **Mein Bereich**.")
        st.rerun()
    if edit and b2.button("Projekt abschließen" if pre["aktiv"] else "Wieder aktivieren", key=f"pa_close_{k}"):
        db.update_project_meta(pid, aktiv=not bool(pre["aktiv"]))
        ss["pa_msg"] = "Status geändert."
        st.rerun()


# ====================================================================== Reiter: Gesamtübersicht
def _go_step(order: list[int], step: int) -> None:
    cur = st.session_state.get("go_pid")
    i = order.index(cur) if cur in order else -1
    st.session_state.go_pid = order[(i + step) % len(order)]


def _pk_shift(n: int) -> None:
    st.session_state.pk_off = 0 if n == 0 else st.session_state.get("pk_off", 0) + n


def projekte_durchgehen() -> None:
    today = heute()
    ss = st.session_state
    proj = db.projects()
    if proj.empty:
        st.info("Noch keine Projekte.")
        return
    ent_all = db.entries(project_only=True)
    mem = db.members()
    stats = logic.project_stats(proj, ent_all, mem, today).set_index("id")
    fut = set(ent_all.loc[ent_all["tag"] >= today, "project_id"].dropna().astype(int)) if not ent_all.empty else set()
    laufend = [p for p in stats.index if p in fut or stats.at[p, "offen"] > 0.01
               or (pd.notna(stats.at[p, "ende"]) and stats.at[p, "ende"] >= today)]
    alle = ss.get("go_all", False)
    order = stats[stats.index.isin(stats.index if alle else laufend)].sort_values(["kunde", "name"]).index.tolist()
    if not order:
        st.info("Keine laufenden Projekte.")
        st.toggle("Vergangene Projekte zeigen", key="go_all")
        return
    if ss.get("go_pid") not in order:
        ss.go_pid = order[0]
    labels = dict(zip(stats.index, stats["label"]))
    n = st.columns([1.3, 1.3, 4, 1.8], vertical_alignment="center")
    n[0].button("◀ Vorheriges", on_click=_go_step, args=(order, -1), width="stretch", key="go_prev")
    n[1].button("Nächstes ▶", on_click=_go_step, args=(order, 1), type="primary", width="stretch", key="go_next")
    n[2].selectbox("Projekt", order, format_func=lambda p: labels[p], key="go_pid", label_visibility="collapsed")
    n[3].toggle("Vergangene zeigen", key="go_all", help="Standard: nur laufende Projekte")
    st.caption(f"Projekt {order.index(ss.go_pid) + 1} von {len(order)}")
    pid = ss.go_pid
    r = stats.loc[pid]
    cons_all = db.consultants(active_only=False)
    plab = person_label(cons_all)
    lmap = dict(zip(cons_all["id"], cons_all["name"]))

    with st.container(border=True):
        a, b, c = st.columns([0.6, 4, 6], vertical_alignment="center")
        a.image(logo(r["kunde"], r["domain"], r["logo"]), width=48)
        leit = plab.get(lmap.get(int(r["leiter_id"])), "") if pd.notna(r.get("leiter_id")) else ""
        zeit = (f"{r['start']:%d.%m.%Y} bis {r['ende']:%d.%m.%Y}"
                if pd.notna(r["start"]) and pd.notna(r["ende"]) else "ohne Zeitraum")
        b.markdown(f"<div class='ptitle'><b>{html.escape(r['label'])}</b><br><span>{zeit}"
                   f"{' · Leitung: ' + html.escape(leit) if leit else ''}</span></div>", unsafe_allow_html=True)
        c.markdown(kpi_html(r["budget"], r["gebucht"], r["geplant"], r["offen"], r["verg"]), unsafe_allow_html=True)
        if abs(r["nicht_verteilt"]) > 0.01:
            st.caption(f"Projektbudget {bt(r['budget'])} BT, auf Berater verteilt {bt(r['verteilt'])} BT.")

    ms = logic.member_stats(ent_all, mem, today)
    ms = ms[ms["project_id"] == pid]
    if ms.empty:
        st.caption("Noch kein Team zugeordnet.")
    else:
        team = cons_all[cons_all["id"].isin([int(c) for c in ms["consultant_id"]])]
        msi = ms.set_index("consultant_id")
        offen = {}
        for c_id in team["id"]:
            m = msi.loc[c_id]
            col = WP["alert"] if m["offen"] < -0.01 else WP["navy"]
            offen[int(c_id)] = (f"<b style='color:{col}'>{bt(m['offen'])}</b><br>"
                                f"<span class='vn'>von {bt(m['budget'])}</span>")
        ss.setdefault("pk_off", 0)
        n = st.columns([1, 1, 1, 6], vertical_alignment="center")
        n[0].button("◀ Woche", on_click=_pk_shift, args=(-1,), width="stretch", key="pk_prev")
        n[1].button("Heute", on_click=_pk_shift, args=(0,), width="stretch", key="pk_today")
        n[2].button("Woche ▶", on_click=_pk_shift, args=(1,), width="stretch", key="pk_next")
        n[3].caption("Team dieses Projekts, nächste 3 Wochen. Dieses Projekt ist hervorgehoben, andere Einsätze "
                     "blass. Rechts: Restbudget im Projekt.")
        start = logic.monday(today) + dt.timedelta(weeks=ss.pk_off)
        st.markdown(kurzfrist_html(start, 3, team, groesse="gross", fokus_pid=pid,
                                   extra=("Restbudget", offen)), unsafe_allow_html=True)
    with st.expander("Alle Projekte im Überblick (Budget, VAL gebucht, VAL ausstehend, Geplant, Restbudget)"):
        auswertung_projekte()
    projektgroessen(laufend if not alle else list(stats.index))


def projektgroessen(pids: list[int]) -> None:
    """Projektgrößen: Volumen je Projekt (Budget-Tage × Tagessatz), aufgeteilt in Ist und Rest, mit Logos."""
    today = heute()
    sub("Projektgrößen: Volumen je Projekt")
    cons = db.consultants(active_only=False)
    ts = dict(zip(cons["id"], pd.to_numeric(cons["tagessatz_eff"], errors="coerce").fillna(0.0)))
    if sum(ts.values()) <= 0:
        st.caption("Für die Projektgrößen in € bitte im Reiter **Team** Tagessätze je Position hinterlegen.")
        return
    proj = db.projects(active_only=False).set_index("id")
    mem = db.members()
    ms = logic.member_stats(db.entries(project_only=True), mem, today)
    ms = ms[ms["project_id"].isin(pids)]
    if ms.empty:
        st.caption("Keine Daten.")
        return
    ms = ms.assign(satz=ms["consultant_id"].map(ts).fillna(0.0))
    ms = ms.assign(volumen=ms[["budget", "gebucht"]].max(axis=1).add((ms["verg"] + ms["geplant"]).where(ms["budget"] <= 0, 0))
                   * ms["satz"], ist=ms["gebucht"] * ms["satz"])
    names = {r.id: (_s(r.vollname) or r.name) for r in cons.itertuples()}
    g = ms.groupby("project_id").agg(volumen=("volumen", "sum"), ist=("ist", "sum")).reset_index()
    g = g[g["volumen"] > 0].sort_values("volumen")
    if g.empty:
        st.caption("Noch keine Budgets hinterlegt.")
        return
    split = {pid: "<br>".join(f"{names.get(r.consultant_id, '')}: {r.volumen / 1000:,.0f} T€".replace(",", ".")
                              for r in ms[ms["project_id"] == pid].sort_values("volumen", ascending=False)
                              .itertuples() if r.volumen > 0) for pid in g["project_id"]}
    lab = [proj.at[p, "label"] for p in g["project_id"]]
    rest = (g["volumen"] - g["ist"]).clip(lower=0)
    fig = go.Figure([
        go.Bar(y=lab, x=g["ist"], name="VAL gebucht", orientation="h", marker_color=WP["navy"],
               customdata=[split[p] for p in g["project_id"]],
               hovertemplate="<b>%{y}</b><br>VAL gebucht: %{x:,.0f} €<br>%{customdata}<extra></extra>"),
        go.Bar(y=lab, x=rest, name="Rest bis Budget", orientation="h", marker_color=WP["light"],
               customdata=[split[p] for p in g["project_id"]],
               hovertemplate="<b>%{y}</b><br>Rest: %{x:,.0f} €<br>%{customdata}<extra></extra>"),
        go.Scatter(y=lab, x=g["volumen"], mode="text", showlegend=False, hoverinfo="skip",
                   text=[f"  {v / 1000:,.0f} T€".replace(",", ".") for v in g["volumen"]], textposition="middle right",
                   textfont=dict(color=WP["navy"], size=12))])
    logos = client_logo_map(proj.reset_index())
    for i, p in enumerate(g["project_id"]):
        fig.add_layout_image(dict(source=logos.get(int(p)), xref="paper", yref="y", x=-0.005, y=lab[i],
                                  sizex=0.05, sizey=0.8, xanchor="right", yanchor="middle", layer="above"))
    fig.update_layout(barmode="stack", bargap=0.3, separators=",.", legend=dict(x=1, xanchor="right", y=1.06))
    fig.update_xaxes(tickformat=",.0f", ticksuffix=" €", range=[0, float(g["volumen"].max()) * 1.18])
    fig.update_yaxes(ticklabelstandoff=34)
    fig = plotly_layout(fig, 90 + 38 * len(g))
    fig.update_layout(margin=dict(l=60, r=10, t=30, b=10), legend=dict(x=1, xanchor="right", y=1.06))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption("Volumen = Budget-Tage je Mitarbeiter × Tagessatz seiner Position (ohne Budget: Ist plus Plan). "
               "Dunkel = gebuchte VAL, hell = Rest bis Budget. Maus über den Balken: "
               "Aufteilung je Mitarbeiter.")


def export_block() -> None:
    today = heute()
    ss = st.session_state
    sub("Aktueller Stand als Excel")
    st.caption("Kompakter Bericht mit den wichtigsten Blättern: **Übersicht** (Team, Auslastung, Akquise je Stufe), "
               "**Projekte** (Budget, VAL gebucht, VAL ausstehend, Geplant, Restbudget), **Wochenplan** (Auslastung je KW), **Akquise** und "
               "**Planungsgüte**. Hinten die vollständige **Datensicherung** (Blätter „BK …“): darüber lässt sich der "
               "komplette Stand unter Verwaltung > Import wiederherstellen.")
    c1, c2, _ = st.columns([1.3, 1.6, 3], vertical_alignment="bottom")
    if c1.button("📊 Excel erstellen", type="primary", key="xl_go", width="stretch"):
        with st.spinner("Excel wird erstellt ..."):
            cons = db.consultants()
            ss["xl_bytes"] = export.build_report(cons, db.projects(active_only=False).set_index("id"), db.entries(),
                                                 db.members(), db.val(), db.akquise(), today, EXPORT_TITEL,
                                                 dump=db.dump_tables(), bereich_kurz=BER_KURZ)
            ss["xl_name"] = f"Ressourcenplanung_Stand_{today:%Y%m%d}.xlsx"
    if ss.get("xl_bytes"):
        c2.download_button("⬇️ Excel herunterladen", ss["xl_bytes"], file_name=ss["xl_name"], width="stretch",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="xl_dl")


def _kf_shift(n: int) -> None:
    st.session_state.kf_off = 0 if n == 0 else st.session_state.get("kf_off", 0) + n


def kurzfrist_html(start: dt.date, n_w: int, cons: pd.DataFrame, groesse: str = "mittel",
                   fokus_pid: int | None = None, extra: tuple[str, dict] | None = None) -> str:
    """Kurzfrist: mehrere Wochen nebeneinander, je Tag nur Logo und Stunden, Farbe = Ort, je Woche Auslastung."""
    today = heute()
    weeks = [start + dt.timedelta(weeks=i) for i in range(n_w)]
    end = weeks[-1] + dt.timedelta(days=4)
    ent = db.entries(start, end)
    projn = db.projects(active_only=False).set_index("id")
    logos = client_logo_map(projn.reset_index())
    used = sorted({int(p) for p in ent["project_id"].dropna()}) if not ent.empty else []
    css = "".join(f".lg{p}{{background-image:url('{logos[p]}')}}" for p in used if p in logos)
    by = {k: g for k, g in ent.groupby(["consultant_id", "tag"])} if not ent.empty else {}
    fact = logic.build_fact(start, end, cons, ent)
    if not fact.empty:
        fact = fact.assign(ws=fact["tag"].map(logic.monday))
    h1 = "<tr><th class='nm' rowspan='2'></th>"
    h2 = "<tr>"
    for ws in weeks:
        h1 += f"<th colspan='5' class='wk'>KW {ws.isocalendar().week:02d} · {ws:%d.%m.} bis {ws + dt.timedelta(days=4):%d.%m.}</th>"
        for d in week_days(ws):
            h2 += f"<th class='{'td' if d == today else ''}'>{logic.WOTAG[d.weekday()]} {d.day}.</th>"
    h1 += f"<th class='au' rowspan='2'>Ø Ausl.<br>{n_w} Wo.</th>"
    if extra:
        h1 += f"<th class='ex' rowspan='2'>{html.escape(extra[0])}</th>"
    h1 += "</tr>"
    h2 += "</tr>"
    rows = ""
    ncol = 2 + 5 * n_w + (1 if extra else 0)
    gruppiert = len(bereiche_von(cons)) > 1
    letzt = None
    for c in cons.itertuples():
        b = getattr(c, "bereich", "") or ""
        if gruppiert and b != letzt:
            rows += (f"<tr class='grp'><td colspan='{ncol}' style='color:{ber_farbe(b)};"
                     f"border-left:4px solid {ber_farbe(b)}'>{html.escape(b)}</td></tr>")
            letzt = b
        aus = _datum(c, "austritt")
        ein = _datum(c, "eintritt")
        ein = ein if ein and ein > start else None
        tit = (html.escape(_s(c.vollname) or c.name) + (f" · gekündigt, letzter Arbeitstag {aus:%d.%m.%Y}"
                                                        if aus else "")
               + (f" · startet am {ein:%d.%m.%Y}" if ein else ""))
        bis = ((f"<span class='aus'>{ICON_AUS}{aus:%d.%m.}</span>" if aus else "")
               + (f"<span class='aus'>{ICON_EIN}ab {ein:%d.%m.}</span>" if ein else ""))
        rows += (f"<tr class='{'gek' if aus else ''}'><td class='nm' title='{tit}'>"
                 f"<b>{html.escape(_vorname_label(c))}</b>{bis}</td>")
        for ws in weeks:
            for d in week_days(ws):
                tdc = " td" if d == today else ""
                if aus and d > aus:
                    rows += f"<td class='weg' title='Nach dem Austritt am {aus:%d.%m.%Y}'></td>"
                    continue
                if ein and d < ein:
                    rows += f"<td class='weg' title='Startet am {ein:%d.%m.%Y}'></td>"
                    continue
                hol = logic.feiertag_name(d)
                if hol:
                    rows += f"<td class='ho{tdc}' title='{html.escape(hol)}'>Feiertag</td>"
                    continue
                g = by.get((c.id, d))
                if g is None:
                    rows += f"<td class='fr{tdc}'></td>"
                    continue
                tot = float(g["stunden"].sum())
                chips = ""
                for e in g.sort_values("stunden", ascending=False).itertuples():
                    hrs = f"{e.stunden:g}h".replace(".", ",")
                    if pd.notna(e.project_id) and int(e.project_id) in projn.index:
                        pid = int(e.project_id)
                        k = ("on" if e.art == "On-Site" else "re") + (" bl" if fokus_pid and pid != fokus_pid else "")
                        chips += (f"<span class='k {k}' title='{html.escape(projn.at[pid, 'label'])} · {e.art} · "
                                  f"{hrs}'><i class='lg{pid}'></i>{hrs}</span>")
                    else:
                        k = "ab" if e.art in logic.ABWESEND_ARTEN else "in"
                        ic = "📌" if isinstance(getattr(e, "notiz", None), str) and e.notiz else ART_ICON.get(e.art, "")
                        chips += f"<span class='k {k}' title='{html.escape(art_label(e))} · {hrs}'>{ic}{hrs}</span>"
                rows += f"<td class='{'ov' if tot > H + 1e-9 else ''}{tdc}'>{chips}</td>"
        fw = fact[fact["consultant_id"] == c.id] if not fact.empty else fact
        u = logic.kpi(fw)
        rows += f"<td class='au' style='{util_css(u)}'>{fmt_pct(u) if u is not None else 'abw.'}</td>"
        if extra:
            rows += f"<td class='ex'>{extra[1].get(int(c.id), '')}</td>"
        rows += "</tr>"
    legend = (f"<div class='legend2'><span style='background:{WP['lilac']};border-left:3px solid {WP['navy']}'>On-Site"
              f"</span><span style='border:1px dashed {WP['mid']}'>Off-Site</span>"
              f"<span style='background:{WP['xlgrey']}'>Intern, Termin</span>"
              "<span style='background:repeating-linear-gradient(45deg,#F4F4F4,#F4F4F4 6px,#EAEAEA 6px,#EAEAEA 12px)'>"
              f"Abwesend</span><span style='box-shadow:inset 0 0 0 2px {WP['alert']}'>mehr als 8 h</span></div>")
    breite = max(980, 160 + 5 * n_w * (62 if n_w > 3 else 0))
    return (f"<style>{css}</style><div class='kfw'><table class='kf {groesse}' style='min-width:{breite}px'>"
            f"{h1}{h2}{rows}</table></div>"
            f"{legend}")


def auslastung_gesamt() -> None:
    """Gesamtübersicht Auslastung: Kurzfrist (3 Wochen), Mittelfrist (Matrix), Verlauf, Umsatz."""
    today = heute()
    ss = st.session_state
    cons = db.consultants()
    if cons.empty:
        st.info("Noch keine Mitarbeiter angelegt.")
        return

    # ---------------- 1 | Kurzfrist
    n_kf = int(ss.get("kf_n", 3))
    sub(f"Kurzfrist: die nächsten {n_kf} Wochen")
    ss.setdefault("kf_off", 0)
    n = st.columns([1, 1, 1, 0.4, 3.2], vertical_alignment="bottom")
    n[0].button("◀ Woche", on_click=_kf_shift, args=(-1,), width="stretch", key="kf_prev")
    n[1].button("Heute", on_click=_kf_shift, args=(0,), width="stretch", key="kf_today")
    n[2].button("Woche ▶", on_click=_kf_shift, args=(1,), width="stretch", key="kf_next")
    n_kf = n[4].slider("Wochen anzeigen", 3, 12, n_kf, key="kf_n",
                       help="Ab 4 Wochen seitlich scrollen (Touchpad oder Shift + Mausrad).")
    start = logic.monday(today) + dt.timedelta(weeks=ss.kf_off)
    st.markdown(kurzfrist_html(start, n_kf, im_team(cons, start)), unsafe_allow_html=True)

    # ---------------- 2 | Mittelfrist
    sub("Mittelfrist: Auslastung je Mitarbeiter")
    c1, c2 = st.columns([1.6, 4], vertical_alignment="bottom")
    monate = c1.slider("Monate voraus", 1, 12, 3, key="mf_mon")
    c2.caption("Bis zu drei Monate je Kalenderwoche, danach je Monat. Zeile anklicken: Verlauf darunter.")
    m_start = logic.monday(today)
    m_end = logic.month_end(today, monate - 1)
    cons = im_team(cons, m_start)
    fact = logic.build_fact(m_start, m_end, cons, db.entries(m_start, m_end))
    if fact.empty:
        st.info("Keine Daten im Zeitraum.")
        return
    team = logic.aggregate(fact, "Mittelfrist", today, by_consultant=False)
    pers = logic.aggregate(fact, "Mittelfrist", today, by_consultant=True)
    periods = team["p_label"].tolist()
    plab = person_label(cons)
    avg = {nm: logic.kpi(fact[fact["name"] == nm]) for nm in cons["name"]}
    order = list(cons["name"])
    sel = ss.get("aw_sel") if ss.get("aw_sel") in order else None
    pv = pers.pivot(index="name", columns="p_label", values="auslastung").reindex(index=order, columns=periods)
    pv.insert(0, "Ø", [avg[x] for x in order])
    p_von = dict(zip(team["p_label"], team["p_start"]))
    aus = dict(zip(cons["name"], cons["austritt"]))
    ein = dict(zip(cons["name"], cons["eintritt"]))

    def _marke(x, c):
        if c == "Ø" or pd.notna(pv.at[x, c]):
            return ""
        p0 = p_von.get(c, dt.date.min)
        if aus.get(x) is not None and p0 > aus[x]:
            return "ausgeschieden"
        if ein.get(x) is not None and p0 < ein[x]:
            return f"ab {ein[x]:%d.%m.}"
        return ""
    weg = pd.DataFrame([[_marke(x, c) for c in pv.columns] for x in order], index=pv.index, columns=pv.columns)
    ber = dict(zip(cons["name"], cons["bereich"]))
    gruppiert = len(bereiche_von(cons)) > 1
    if gruppiert:
        pv.index = pd.MultiIndex.from_tuples([(BER_KURZ.get(ber[x], ber[x]), plab.get(x, x)) for x in order],
                                             names=["Bereich", "Mitarbeiter"])
    else:
        pv.index = [plab.get(x, x) for x in order]
        pv.index.name = "Mitarbeiter"
    sel_lab = plab.get(sel, sel) if sel else None
    sty = styled_pct(pv, weg=weg.set_axis(pv.index)).apply(
        lambda r: ["font-weight:800; text-decoration:underline"
                   if (r.name[-1] if isinstance(r.name, tuple) else r.name) == sel_lab else ""] * len(r), axis=1)
    key = f"aw_df_{ss.get('aw_ver', 0)}_{monate}"
    st.dataframe(sty, width="stretch", height=38 + 35 * len(pv), key=key, on_select=lambda: _aw_pick(key, order),
                 selection_mode="single-row")

    # ---------------- 3 | Verlauf
    if sel:
        d = pers[pers["name"] == sel]
        linien = [(plab.get(sel, sel), d["p_label"], d["auslastung"], WP["navy"], ziel_von(cons).get(sel, ZIEL))]
        name = plab.get(sel, sel)
    elif gruppiert:
        linien = []
        for b in bereiche_von(cons):
            cb = cons[cons["bereich"] == b]
            tb = logic.aggregate(fact[fact["consultant_id"].isin(cb["id"])], "Mittelfrist", today, by_consultant=False)
            linien.append((b, tb["p_label"], tb["auslastung"], ber_farbe(b), team_ziel(cb)))
        name = " und ".join(bereiche_von(cons))
    else:
        linien = [("Team gesamt", team["p_label"], team["auslastung"], WP["navy"], team_ziel(cons))]
        name = "Team gesamt"
    hc = st.columns([5, 1.2], vertical_alignment="center")
    hc[0].markdown(f"**Verlauf: {html.escape(name)}**" + ("" if sel else
                   " <span style='color:#999'>(Zeile in der Tabelle anklicken für einen Mitarbeiter)</span>"),
                   unsafe_allow_html=True)
    hc[1].button("Ganzes Team", on_click=_aw_all, disabled=sel is None, width="stretch", key="aw_all_btn")
    fig = go.Figure()
    for i, (nm, x, y, farbe, _) in enumerate(linien):
        fig.add_trace(go.Scatter(x=x, y=y, mode="lines+markers+text", name=nm, text=[fmt_pct(v) for v in y],
                                 textposition="top center" if i == 0 else "bottom center",
                                 line=dict(color=farbe, width=3), marker=dict(size=8),
                                 textfont=dict(color=farbe, size=11),
                                 hovertemplate=f"{html.escape(nm)} %{{x}}: %{{y:.0%}}<extra></extra>"))
    fig.add_hline(y=1.0, line_color=WP["alert"], line_width=1, line_dash="dot")
    zt = linien[0][4]
    fig.add_hline(y=zt, line_dash="dash", line_color=WP["grey"], annotation_text=f"Ziel {zt:.0%}",
                  annotation_font_color=WP["grey"])
    fig.update_xaxes(categoryorder="array", categoryarray=periods)
    fig.update_yaxes(rangemode="tozero")
    fig.update_layout(showlegend=len(linien) > 1, legend=dict(orientation="h", x=0, xanchor="left", y=-0.12, yanchor="top"))
    fig = plotly_layout(fig, 330, pct=True)
    fig.update_layout(legend=dict(orientation="h", x=0, xanchor="left", y=-0.14, yanchor="top"), margin=dict(b=40))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    # ---------------- 4 | Umsatz
    sub("Umsatz Team je Monat")
    umsatz_auswertung(nur_team=True)


def support_html() -> str:
    """Praktikanten und Werkstudenten, die gerade dabei sind oder noch kommen: Name, Rolle, Zeitraum."""
    today = heute()
    c = db.consultants(support=True)
    c = c[c["support"]] if not c.empty else c
    chips = []
    for r in c.itertuples():
        ein, aus = _datum(r, "eintritt"), _datum(r, "austritt")
        if aus and aus < today:
            continue
        zeit = (f"{ein:%d.%m.%y} bis {aus:%d.%m.%y}" if ein and aus else f"ab {ein:%d.%m.%y}" if ein
                else f"bis {aus:%d.%m.%y}" if aus else "ohne Zeitraum")
        kommt = ein is not None and ein > today
        chips.append(f"<span style='display:inline-flex;gap:.35rem;align-items:center;padding:.25rem .6rem;"
                     f"border-radius:999px;background:{'#F3F4F7' if kommt else '#EEF3FA'};"
                     f"border:1px solid {WP['light'] if not kommt else '#E2E4EA'};margin:0 .4rem .3rem 0;"
                     f"font-size:.82rem;color:{WP['navy']}'>🎓 <b>{html.escape(_s(r.vollname) or r.name)}</b>"
                     f"<span style='color:{WP['grey']}'>{html.escape(_s(r.rolle))} · {zeit}"
                     f"{' · kommt noch' if kommt else ''}</span></span>")
    if not chips:
        return ""
    return (f"<div style='margin:.1rem 0 .9rem'><div style='font-size:.75rem;font-weight:700;letter-spacing:.04em;"
            f"color:{WP['mid']};margin-bottom:.3rem'>PRAKTIKANTEN UND WERKSTUDENTEN</div>{''.join(chips)}</div>")


def page_gesamt() -> None:
    header("Gesamtübersicht", "Wer ist wo, wie ausgelastet, wie stehen die Projekte")
    sh = support_html()
    if sh:
        st.markdown(sh, unsafe_allow_html=True)
    view = st.segmented_control("Ansicht", ["📈 Auslastung", "📁 Projekte", "🎯 Planungsgüte", "🤝 Akquise"],
                                default="📈 Auslastung", key="go_view2", label_visibility="collapsed")
    if view == "📁 Projekte":
        projekte_durchgehen()
    elif view == "🎯 Planungsgüte":
        planungsguete_view()
    elif view == "🤝 Akquise":
        akquise_uebersicht()
    else:
        auslastung_gesamt()
    st.write("")
    export_block()


# ====================================================================== Akquise (in der Gesamtübersicht)
def teur(x) -> str:
    """Tausend Euro mit deutschem Tausenderpunkt, z. B. 1.250."""
    try:
        return f"{float(x):,.0f}".replace(",", ".")
    except (TypeError, ValueError):
        return ""


AQ_COLS = {"kunde": "Kunde", "thema": "Thema", "stufe": "Stufe", "val_tage": "Volumen (TEUR)",
           "mt_tage": "Manntage", "wahrscheinlichkeit": "Wahrsch. (%)", "von": "Start", "bis": "Ende"}


def _aq_sig(ak: pd.DataFrame) -> tuple:
    return tuple(zip(ak["id"].astype(int), ak["updated_at"].astype(str))) if not ak.empty else ()


def _aq_num(v):
    try:
        return None if v is None or pd.isna(v) else float(v)
    except (TypeError, ValueError):
        return None


def _aq_date(v):
    if v is None or (not isinstance(v, (dt.date, dt.datetime, str)) and pd.isna(v)):
        return None
    try:
        d = pd.to_datetime(v, errors="coerce")
    except Exception:
        return None
    return None if pd.isna(d) else d.date()


def _aq_zeile(r: dict, kz: list[str]) -> dict:
    """Editorzeile in ein Akquise-Thema übersetzen (einheitliche Typen für Vergleich und Speichern)."""
    stufe = r.get("Stufe")
    ber = r.get("Bereich")
    return {"kunde": _s(r.get("Kunde")).strip(), "thema": _s(r.get("Thema")).strip(),
            "bereich": ber if ber in db.BEREICHE else db.BEREICHE[0],
            "stufe": stufe if stufe in db.AKQUISE_STUFEN else "Lead",
            "val_tage": _aq_num(r.get(AQ_COLS["val_tage"])), "mt_tage": _aq_num(r.get(AQ_COLS["mt_tage"])),
            "wahrscheinlichkeit": _aq_num(r.get(AQ_COLS["wahrscheinlichkeit"])),
            "von": _aq_date(r.get("Start")), "bis": _aq_date(r.get("Ende")),
            "team": [k for k in kz if bool(r.get(k)) and r.get(k) == r.get(k)]}


def _aq_basis(ak: pd.DataFrame, kz: list[str]) -> pd.DataFrame:
    """Startstand des Editors: Angebot vor Opportunity vor Lead, darin nach Start."""
    rang = {s_: i for i, s_ in enumerate(reversed(db.AKQUISE_STUFEN))}
    if not ak.empty:
        brang = {b: i for i, b in enumerate(db.BEREICHE)}
        ak = ak.assign(_b=ak["bereich"].map(brang).fillna(9), _r=ak["stufe"].map(rang).fillna(9)).sort_values(
            ["_b", "_r", "von", "id"], na_position="last")
    rows = []
    for r in ak.itertuples():
        team = set(_s(r.team).split(",")) if _s(r.team) else set()
        rows.append({"id": int(r.id), "Bereich": r.bereich if r.bereich in db.BEREICHE else db.BEREICHE[0],
                     "Kunde": _s(r.kunde), "Thema": _s(r.thema),
                     "Stufe": r.stufe if r.stufe in db.AKQUISE_STUFEN else "Lead",
                     AQ_COLS["val_tage"]: float(r.val_tage) if pd.notna(r.val_tage) else 0.0,
                     AQ_COLS["mt_tage"]: float(r.mt_tage) if pd.notna(r.mt_tage) else 0.0,
                     AQ_COLS["wahrscheinlichkeit"]: float(r.wahrscheinlichkeit) if pd.notna(r.wahrscheinlichkeit)
                     else 0.0,
                     "Start": r.von if pd.notna(r.von) else None, "Ende": r.bis if pd.notna(r.bis) else None,
                     **{k: k in team for k in kz}})
    cols = ["id", "Bereich", "Kunde", "Thema", "Stufe", AQ_COLS["val_tage"], AQ_COLS["mt_tage"], AQ_COLS["wahrscheinlichkeit"],
            "Start", "Ende"] + kz
    df = pd.DataFrame(rows, columns=cols)
    df["id"] = df["id"].astype("Int64")
    for c in ("Bereich", "Kunde", "Thema", "Stufe", "Start", "Ende"):
        df[c] = df[c].astype(object)
    for c in (AQ_COLS["val_tage"], AQ_COLS["mt_tage"], AQ_COLS["wahrscheinlichkeit"]):
        df[c] = df[c].astype(float)
    for k in kz:
        df[k] = df[k].astype(bool)
    return df


def akquise_uebersicht() -> None:
    """Pipeline in der Tabelle pflegen und gesammelt über einen Knopf speichern. Darunter Kennzahlen und Diagramme."""
    ss = st.session_state
    cons = db.consultants()
    kz = cons["name"].tolist()
    voll = {r.name: f"{_s(r.vollname) or r.name} · {r.bereich}" for r in cons.itertuples()}
    ak = db.akquise()
    sig = _aq_sig(ak)
    if ss.get("aq_msg"):
        st.toast(ss.pop("aq_msg"))
    # Startstand neu aufbauen, wenn gespeichert wurde, jemand anderes etwas geändert hat oder das Team neu ist
    if ss.get("aq_base") is None or ss.get("aq_sig") != sig or ss.get("aq_kz") != kz:
        ss.aq_base = _aq_basis(ak, kz)
        ss.aq_sig = sig
        ss.aq_kz = kz
        ss.aq_ver = ss.get("aq_ver", 0) + 1
    base = ss.aq_base
    gespeichert = {int(r["id"]): _aq_zeile(r, kz) for r in base.to_dict("records")}

    # ---------------- Kennzahlen (gespeicherter Stand)
    z = pd.DataFrame([_aq_zeile(r, kz) for r in base.to_dict("records")])
    z = z[z["kunde"] != ""] if not z.empty else z
    for b in db.BEREICHE:
        zb = z[z["bereich"] == b] if not z.empty else z
        st.markdown(f"<div style='margin:.4rem 0 .2rem;font-weight:700;color:{ber_farbe(b)}'>"
                    f"{html.escape(b)} <span style='color:{WP['grey']};font-weight:400'>· {len(zb)} "
                    f"{'Thema' if len(zb) == 1 else 'Themen'}</span></div>", unsafe_allow_html=True)
        k = st.columns(4)
        for i, s_ in enumerate(db.AKQUISE_STUFEN):
            t = zb[zb["stufe"] == s_] if not zb.empty else zb
            vol = t["val_tage"].fillna(0).sum() if not t.empty else 0
            k[i].metric(s_, f"{len(t)}", f"{teur(vol)} TEUR", delta_color="off", delta_arrow="off")
        ges = zb["val_tage"].fillna(0).sum() if not zb.empty else 0
        gew = (zb["val_tage"].fillna(0) * zb["wahrscheinlichkeit"].fillna(0) / 100).sum() if not zb.empty else 0
        k[3].metric("Volumen gewichtet (TEUR)", teur(gew), f"von {teur(ges)} TEUR gesamt", delta_color="off",
                    delta_arrow="off", help="Summe Volumen × Wahrscheinlichkeit im Bereich")
    if not z.empty:
        n_per = {k_: sum(k_ in t for t in z["team"]) for k_ in kz}
        if any(n_per.values()):
            st.caption("Nennungen je Kollege: " + " · ".join(f"{k_} {n_per[k_]}" for k_ in kz if n_per[k_]))

    # ---------------- Tabelle: Eingaben sammeln, erst mit dem Knopf speichern
    sub("Pipeline und mögliches Staffing")
    cfg = {"Bereich": st.column_config.SelectboxColumn("Bereich", options=db.BEREICHE, default=db.BEREICHE[0],
                                                       required=True, width=90,
                                                       format_func=lambda b: BER_KURZ.get(b, b)),
           "Kunde": st.column_config.TextColumn("Kunde", required=True, width=150),
           "Thema": st.column_config.TextColumn("Thema", width=170),
           "Stufe": st.column_config.SelectboxColumn("Stufe", options=db.AKQUISE_STUFEN, default="Lead",
                                                     required=True, width=100),
           AQ_COLS["val_tage"]: st.column_config.NumberColumn(AQ_COLS["val_tage"], min_value=0, step=10, format="%d",
                                                              default=0, help="In Tausend Euro: 100 = 100.000 €"),
           AQ_COLS["mt_tage"]: st.column_config.NumberColumn(AQ_COLS["mt_tage"], min_value=0, step=0.5, format="%g",
                                                             default=0, width="small"),
           AQ_COLS["wahrscheinlichkeit"]: st.column_config.NumberColumn(AQ_COLS["wahrscheinlichkeit"], min_value=0,
                                                                        max_value=100, step=5, format="%d %%",
                                                                        default=0, width="small"),
           "Start": st.column_config.DateColumn("Start", format="DD.MM.YYYY", width="small"),
           "Ende": st.column_config.DateColumn("Ende", format="DD.MM.YYYY", width="small"),
           **{k: st.column_config.CheckboxColumn(k, help=voll[k], default=False, width=62) for k in kz}}
    with st.form(f"aq_form_{ss.aq_ver}", border=False):
        ed = st.data_editor(base, key=f"aq_ed_{ss.aq_ver}", num_rows="dynamic", hide_index=True, width="stretch",
                            column_order=[c for c in base.columns if c != "id"], column_config=cfg,
                            height=min(38 + 35 * (len(base) + 2), 700))
        c1, c2 = st.columns([1.3, 5], vertical_alignment="center")
        speichern = c1.form_submit_button("💾 Änderungen speichern", type="primary", width="stretch")
        c2.caption("In Ruhe mehrere Themen eintragen oder ändern, dann einmal speichern. Neues Thema: unterste "
                   "Zeile (＋). Entfernen: Zeile links markieren, Papierkorb, dann speichern. Häkchen = fachlich "
                   "passend, unabhängig von der Auslastung. Ohne Speichern gehen Eingaben beim Wechsel der Ansicht "
                   "verloren.")
    if speichern:
        user = ss.get("user", "")
        n_neu = n_upd = n_weg = 0
        for r in ed.to_dict("records"):
            zz = _aq_zeile(r, kz)
            rid = r.get("id")
            if rid is None or pd.isna(rid):
                if zz["kunde"]:
                    db.upsert_akquise(zz, user)
                    n_neu += 1
                continue
            if zz["kunde"] and gespeichert.get(int(rid)) != zz:
                db.upsert_akquise(zz | {"id": int(rid)}, user)
                n_upd += 1
        for rid in set(gespeichert) - {int(i) for i in ed["id"].dropna()}:
            db.archive_akquise(rid, user)
            n_weg += 1
        teile = [f"{n} {t}" for n, t in ((n_neu, "neu"), (n_upd, "geändert"), (n_weg, "entfernt")) if n]
        ss.aq_msg = "✓ Gespeichert: " + ", ".join(teile) if teile else "Keine Änderungen."
        ss.aq_base = None
        st.rerun()

    # ---------------- Diagramme: Pipeline je Stufe und gewichtetes Volumen nach Startmonat
    if z.empty:
        return
    sub("Pipeline auf einen Blick")
    z = z.assign(vol=z["val_tage"].fillna(0.0),
                 gew=z["val_tage"].fillna(0.0) * z["wahrscheinlichkeit"].fillna(0.0) / 100)
    stufen = list(db.AKQUISE_STUFEN)
    links, rechts = st.columns(2, gap="large")
    fig = go.Figure()
    for b in [b_ for b_ in db.BEREICHE if b_ in set(z["bereich"])]:
        zb = z[z["bereich"] == b]
        werte = [float(zb.loc[zb["stufe"] == s_, "vol"].sum()) for s_ in stufen]
        fig.add_trace(go.Bar(y=stufen, x=werte, orientation="h", name=f"{BER_KURZ.get(b, b)} Volumen",
                             marker_color=ber_farbe(b),
                             hovertemplate=f"{html.escape(b)}<br>%{{y}}: %{{x:,.0f}} TEUR<extra></extra>"))
    gew_s = [float(z.loc[z["stufe"] == s_, "gew"].sum()) for s_ in stufen]
    vol_s = [float(z.loc[z["stufe"] == s_, "vol"].sum()) for s_ in stufen]
    fig.add_trace(go.Scatter(y=stufen, x=[g or None for g in gew_s], mode="markers", name="gewichtet",
                             marker=dict(symbol="diamond", size=13, color=WP["alert"], line=dict(color="#fff", width=1)),
                             hovertemplate="%{y} gewichtet: %{x:,.0f} TEUR<extra></extra>"))
    fig.add_trace(go.Scatter(y=stufen, x=vol_s, mode="text", showlegend=False, hoverinfo="skip",
                             text=[f"  {teur(v)} TEUR · gewichtet {teur(g)}" if v else "" for v, g in zip(vol_s, gew_s)],
                             textposition="middle right", textfont=dict(color=WP["navy"], size=12)))
    fig.update_layout(barmode="stack", title=dict(text="Volumen je Stufe (TEUR)", x=0, font=dict(size=15)),
                      separators=",.")
    fig.update_xaxes(range=[0, max(vol_s + [1]) * 1.55], tickformat=",.0f")
    fig.update_yaxes(categoryorder="array", categoryarray=stufen)
    fig = plotly_layout(fig, 320)
    fig.update_layout(legend=dict(orientation="h", x=0, xanchor="left", y=-0.18, yanchor="top"), margin=dict(b=40))
    links.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    # Gewichtetes Volumen nach Startmonat, gestapelt nach Stufe
    z = z.assign(monat=[logic.month_start(d) if isinstance(d, dt.date) else None for d in z["von"]])
    monate = sorted({m for m in z["monat"] if m is not None})
    xs = [logic.month_label(m) for m in monate] + (["ohne Start"] if z["monat"].isna().any() else [])
    farbe = {"Lead": WP["light"], "Opportunity": WP["mid"], "Angebot": WP["navy"]}
    fig2 = go.Figure()
    for s_ in stufen:
        zs = z[z["stufe"] == s_]
        y = [float(zs.loc[zs["monat"] == m, "gew"].sum()) for m in monate]
        if "ohne Start" in xs:
            y.append(float(zs.loc[zs["monat"].isna(), "gew"].sum()))
        fig2.add_trace(go.Bar(x=xs, y=y, name=s_, marker_color=farbe.get(s_, WP["grey"]),
                              hovertemplate=f"{s_} %{{x}}: %{{y:,.0f}} TEUR gewichtet<extra></extra>"))
    summen = [sum(tr.y[i] for tr in fig2.data) for i in range(len(xs))]
    fig2.add_trace(go.Scatter(x=xs, y=summen, mode="text", text=[teur(v) if v else "" for v in summen],
                              textposition="top center", showlegend=False, hoverinfo="skip",
                              textfont=dict(color=WP["navy"], size=12)))
    fig2.update_layout(barmode="stack", separators=",.",
                       title=dict(text="Gewichtetes Volumen nach Startmonat (TEUR)", x=0, font=dict(size=15)))
    fig2.update_yaxes(tickformat=",.0f", rangemode="tozero")
    fig2 = plotly_layout(fig2, 320)
    fig2.update_layout(legend=dict(orientation="h", x=0, xanchor="left", y=-0.18, yanchor="top"), margin=dict(b=40))
    rechts.plotly_chart(fig2, width="stretch", config={"displayModeBar": False})

    # ---------------- Zeitplan (Gantt): welches Thema wann geplant ist
    zt = z[z["von"].notna()].copy()
    if not zt.empty:
        zt["ende_offen"] = zt["bis"].isna()
        zt["bis2"] = [b_ if isinstance(b_, dt.date) and b_ >= v else v + dt.timedelta(days=30)
                      for v, b_ in zip(zt["von"], zt["bis"])]
        zt["_r"] = zt["stufe"].map({"Angebot": 0, "Opportunity": 1, "Lead": 2}).fillna(9)
        zt = zt.sort_values(["_r", "von"])
        zt["zeile"] = [f"{k} · {t}" if t else k for k, t in zip(zt["kunde"], zt["thema"])]
        fig3 = go.Figure()
        for s_ in stufen:
            zs = zt[zt["stufe"] == s_]
            if zs.empty:
                continue
            dauer = [(pd.Timestamp(b_) - pd.Timestamp(v)).total_seconds() * 1000 + 86400000
                     for v, b_ in zip(zs["von"], zs["bis2"])]
            fig3.add_trace(go.Bar(
                y=zs["zeile"], x=dauer, base=[pd.Timestamp(v) for v in zs["von"]], orientation="h", name=s_,
                marker=dict(color=farbe.get(s_, WP["grey"]), opacity=[0.5 if o else 1.0 for o in zs["ende_offen"]],
                            line=dict(color=farbe.get(s_, WP["grey"]), width=1)),
                text=[f"{w_:.0f} % · {teur(v_)} TEUR" for w_, v_ in zip(zs["wahrscheinlichkeit"].fillna(0), zs["vol"])],
                textposition="inside", insidetextanchor="start",
                textfont=dict(color=WP["navy"] if s_ == "Lead" else "#fff", size=11),
                customdata=[[f"{v:%d.%m.%y}", "offen" if o else f"{b_:%d.%m.%y}"]
                            for v, b_, o in zip(zs["von"], zs["bis2"], zs["ende_offen"])],
                hovertemplate="%{y}<br>%{customdata[0]} bis %{customdata[1]}<br>%{text}<extra></extra>"))
        fig3.add_vline(x=pd.Timestamp(heute()).timestamp() * 1000, line_dash="dot", line_color=WP["alert"],
                       annotation_text="heute", annotation_font_color=WP["alert"])
        fig3.update_layout(barmode="overlay", bargap=0.35, title=dict(text="Zeitplan der Akquise-Themen", x=0,
                                                                      font=dict(size=15)))
        fig3.update_xaxes(type="date", tickformat="%b %y")
        fig3.update_yaxes(categoryorder="array", categoryarray=list(zt["zeile"])[::-1], automargin=True)
        fig3 = plotly_layout(fig3, 110 + 34 * len(zt))
        fig3.update_layout(legend=dict(orientation="h", x=0, xanchor="left", y=-0.12, yanchor="top"),
                           margin=dict(b=40))
        st.plotly_chart(fig3, width="stretch", config={"displayModeBar": False})
    n_ohne = int(z["von"].isna().sum())
    st.caption("Gewichtet = Volumen × Wahrscheinlichkeit. Zeitplan: Balken von Start bis Ende, schraffiert = Ende "
               "noch offen (30 Tage angenommen)"
               + (f" · {n_ohne} Thema ohne Startdatum nicht im Zeitplan" if n_ohne == 1 else
                  f" · {n_ohne} Themen ohne Startdatum nicht im Zeitplan" if n_ohne else "")
               + ". Diagramme und Kennzahlen zeigen den gespeicherten Stand.")


# ====================================================================== Reiter: Spielregeln & Montagsrunde
# ====================================================================== Projektplanung (Wochenagenda je Projekt)
PP_FARBE = {"Kick-off": "#000055", "Workshop/Schulung": "#6688BB", "Analyse vor Ort": "#BBCCEE",
            "Abstimmung": "#E4E4F6", "Off-Site-Arbeit": "#EBEBEB"}


def _plausibel(d) -> dt.date | None:
    """Nur echte Projektdaten zulassen (2000 bis 2100); Tippfehler wie Jahr 0027 werden verworfen."""
    if d is None or (not isinstance(d, (dt.date, dt.datetime, pd.Timestamp)) and pd.isna(d)):
        return None
    try:
        d = pd.Timestamp(d).date() if not isinstance(d, dt.date) or isinstance(d, dt.datetime) else d
    except Exception:
        return None
    return d if 2000 <= d.year <= 2100 else None


def _datumsspalte(werte) -> pd.Series:
    """Datumsspalte für data_editor: immer datetime64, auch wenn leer (sonst lehnt DateColumn den Typ ab)."""
    return pd.Series([pd.Timestamp(d) if d else pd.NaT for d in (_plausibel(x) for x in werte)],
                     dtype="datetime64[ns]")


def _textspalte(werte) -> pd.Series:
    """Textspalte für data_editor: immer Text-Typ, auch wenn leer (sonst wird sie als Zahl erkannt)."""
    return pd.Series(list(werte), dtype="string")


def _kw_label(m: dt.date) -> str:
    return f"KW {m.isocalendar().week:02d} · {m:%d.%m.}"


def _pp_zeitraum(pid: int, phasen: pd.DataFrame, meil: pd.DataFrame, them: pd.DataFrame, p) -> tuple:
    """Gespeicherter Zeitraum, sonst aus Phasen, Meilensteinen, Themen und Projektdaten abgeleitet."""
    z = db.einstellung(f"pp_zeitraum_{pid}")
    if z and "|" in z:
        try:
            a, b = (dt.date.fromisoformat(x) for x in z.split("|"))
            return logic.monday(a), logic.monday(b)
        except ValueError:
            pass
    tage = [d for d in list(phasen.get("von", [])) + list(phasen.get("bis", [])) + list(meil.get("datum", []))
            + list(them.get("woche", [])) + [p.get("start"), p.get("ende")] if d is not None and pd.notna(d)]
    if tage:
        return logic.monday(min(tage)), logic.monday(max(tage))
    m0 = logic.monday(heute())
    return m0, m0 + dt.timedelta(weeks=11)


def _pp_ist(pid: int, von: dt.date, bis: dt.date) -> dict:
    """Aus der persönlichen Planung: On-Site-Tage je (Berater, Woche) für dieses Projekt."""
    e = db.entries(von, bis + dt.timedelta(days=6), project_id=pid)
    if e.empty:
        return {}
    e = e[e["art"] == "On-Site"]
    out = {}
    for c, t, h in zip(e["consultant_id"], e["tag"], e["stunden"]):
        k = (int(c), logic.monday(t))
        out[k] = out.get(k, 0.0) + float(h) / H
    return out


def pp_abgleich_html(team: pd.DataFrame, wochen: list, wunsch: dict, ist: dict) -> str:
    """Vor-Ort-Wunsch des Projektteams gegen die persönliche Planung je Berater und KW."""
    h = "<tr><th class='nm'></th>" + "".join(f"<th>KW {w.isocalendar().week:02d}<br><small>{w:%d.%m.}</small></th>"
                                              for w in wochen) + "</tr>"
    rows = ""
    for r in team.itertuples():
        rows += f"<tr><td class='nm'><b>{html.escape(r.anzeige)}</b></td>"
        for w in wochen:
            ws, ip = wunsch.get((r.cid, w), 0.0), ist.get((r.cid, w), 0.0)
            if not ws and not ip:
                rows += "<td></td>"
            elif ws and ip + 1e-9 >= ws:
                rows += f"<td class='ok' title='Wunsch {bt(ws)} T, geplant {bt(ip)} T'>{bt(ws)} T ✓</td>"
            elif ws:
                rows += (f"<td class='off' title='Wunsch {bt(ws)} T, in der eigenen Planung erst {bt(ip)} T'>"
                         f"{bt(ip)}/{bt(ws)} T</td>")
            else:
                rows += f"<td class='nur' title='Geplant, ohne Wunsch im Projektplan'>{bt(ip)} T</td>"
        rows += "</tr>"
    css = (f"<style>.ppa{{border-collapse:separate;border-spacing:3px;font-size:.78rem;width:100%}}"
           f".ppa th{{color:{WP['navy']};font-weight:600;text-align:center;font-size:.72rem}}"
           f".ppa td{{text-align:center;padding:.35rem .2rem;border-radius:5px;background:#FAFAFC;"
           f"color:{WP['navy']};min-width:54px}}.ppa td.nm{{text-align:left;background:none;white-space:nowrap}}"
           f".ppa td.ok{{background:{WP['navy']};color:#fff;font-weight:600}}"
           f".ppa td.off{{background:#fff;box-shadow:inset 0 0 0 2px {WP['mid']};font-weight:600}}"
           f".ppa td.nur{{background:{WP['lilac']}}}</style>")
    leg = (f"<div class='legend2'><span style='background:{WP['navy']};color:#fff'>Wunsch eingeplant</span>"
           f"<span style='box-shadow:inset 0 0 0 2px {WP['mid']}'>geplant / Wunsch: noch offen</span>"
           f"<span style='background:{WP['lilac']}'>geplant ohne Wunsch</span></div>")
    return f"{css}<div class='kfw'><table class='ppa'>{h}{rows}</table></div>{leg}"


def _pp_team(pid: int, cons_all: pd.DataFrame, mem: pd.DataFrame) -> pd.DataFrame:
    m = mem[mem["project_id"] == pid].merge(cons_all[["id", "name", "vollname", "rolle"]],
                                            left_on="consultant_id", right_on="id", how="left", suffixes=("", "_c"))
    if m.empty:
        return m
    m = m.rename(columns={"name_c": "kz"}) if "name_c" in m else m
    m["cid"] = m["consultant_id"].astype(int)
    m["anzeige"] = [_s(v) or _s(k) for v, k in zip(m["vollname"], m.get("kz", m["name"]))]
    rang = {n: i for i, n in enumerate(db.positionen()["name"])}  # Hierarchie: Partner vor Manager vor Consultant
    m["_rang"] = [rang.get(_s(r), 999) for r in m["rolle"]]
    return m.sort_values(["_rang", "anzeige"]).reset_index(drop=True)


def _pp_vorort_tage(pid: int, von: dt.date, bis: dt.date) -> dict:
    """{tag: [consultant_id, ...]} an denen W&P für dieses Projekt vor Ort ist: aus der Kapazitätsplanung (On-Site)
    und aus Themenblöcken mit Format „Vor Ort“ in der Wochenplanung."""
    e = db.entries(von, bis, project_id=pid)
    out = {}
    if not e.empty:
        for c, t, a in zip(e["consultant_id"], e["tag"], e["art"]):
            if a == "On-Site":
                out.setdefault(t, []).append(int(c))
    bl = db.pp_bloecke(pid, logic.monday(von), logic.monday(bis))
    for b in (bl.itertuples() if len(bl) else []):
        if _s(b.format) == "Vor Ort" and b.tag is not None and pd.notna(b.tag) and b.status != "entfällt":
            d = b.woche + dt.timedelta(days=int(b.tag))
            if von <= d <= bis:
                out.setdefault(d, []).append(int(b.consultant_id) if pd.notna(b.consultant_id) else 0)
    return out


FORMAT_CSS = {"Vor Ort": ("#000055", "#fff"), "Remote": ("#BBCCEE", "#000055"), "W&P intern": ("#D2D2D2", "#000055")}


def wochen_html(wochen: list, bloecke: pd.DataFrame, vorort: dict, orte: dict) -> str:
    """Vorschau wie auf der Folie: je KW eine Zeile Montag bis Freitag mit Themenblöcken und roten Vor-Ort-Balken."""
    b_je = {}
    for b in (bloecke.itertuples() if len(bloecke) else []):
        if b.tag is None or pd.isna(b.tag) or b.status == "entfällt":
            continue
        b_je.setdefault((b.woche, int(b.tag)), []).append(b)
    kopf = "".join(f"<div class='wd'>{t}</div>" for t in ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag"))
    zeilen = ""
    for w in wochen:
        balken = ""
        t = 0
        while t < 5:
            d = w + dt.timedelta(days=t)
            if vorort.get(d):
                e = t
                while e + 1 < 5 and vorort.get(w + dt.timedelta(days=e + 1)):
                    e += 1
                ort = ", ".join(sorted({o for k in range(t, e + 1) for o in orte.get(w + dt.timedelta(days=k), []) if o}))
                praep = "" if ort.lower().startswith(("in ", "im ", "bei ", "beim ", "am ", "an ", "auf ")) else "in "
                balken += (f"<div class='wb' style='grid-column:{t + 1}/{e + 2}'>W&amp;P vor Ort"
                           f"{(' ' + praep + html.escape(ort)) if ort else ''}</div>")
                t = e + 1
            else:
                t += 1
        tage = ""
        for t in range(5):
            d = w + dt.timedelta(days=t)
            ft = logic.feiertag_name(d)
            inner = ""
            for b, x0, x1, y0, y1 in logic.tag_layout(b_je.get((w, t), [])):
                bg, fg = FORMAT_CSS.get(_s(b.format), FORMAT_CSS["Remote"])
                tn = f" ({html.escape(_s(b.teilnehmer))})" if _s(b.teilnehmer) else ""
                erl = " ✓" if b.status == "erledigt" else " ↪" if b.status == "verschoben" else ""
                op = "opacity:.45;" if b.status == "verschoben" else ""
                seg = ""
                for s0, s1, art, na in logic.block_segmente(_s(b.zeit), fmt=_s(b.format) or "Vor Ort"):
                    pos = f"top:{s0 * 100:.1f}%;height:calc({(s1 - s0) * 100:.1f}% - 1px);"
                    if art == "na":
                        seg += f"<div class='wna' style='{pos}' title='{na}'></div>"
                    else:
                        seg += (f"<div class='wth' style='{pos}background:{bg};color:{fg}'>"
                                f"{html.escape(b.thema)}{tn}{erl}</div>")
                inner += (f"<div class='wk' style='left:{x0 * 100:.1f}%;width:calc({(x1 - x0) * 100:.1f}% - 3px);"
                          f"top:{y0 * 100:.1f}%;height:calc({(y1 - y0) * 100:.1f}% - 3px);{op}'"
                          f" title='{html.escape(b.thema)}{tn}'>{seg}</div>")
            if ft and not inner:
                inner = f"<div class='wk' style='left:0;width:100%;top:0;height:100%;background:#EBEBEB;color:#666'>{html.escape(ft)}</div>"
            tage += f"<div class='wt'>{inner}</div>"
        zeilen += (f"<div class='wr'><div class='wl'><b>KW{w.isocalendar().week:02d}</b><br>{w:%d.%m}</div>"
                   f"<div class='wg'><div class='wbars'>{balken}</div><div class='wdays'>{tage}</div></div></div>")
    css = ("<style>.wp{font-family:Calibri,Arial,sans-serif;color:#000055}.wp .wh{display:grid;grid-template-columns:"
           "70px 1fr;}.wp .whd{display:grid;grid-template-columns:repeat(5,1fr);gap:8px}.wp .wd{text-align:center;"
           "font-weight:700;border-bottom:2px solid #000055;padding-bottom:2px}.wp .wr{display:grid;grid-template-columns:"
           "70px 1fr;padding:6px 0}.wp .wr+.wr{border-top:1px dashed #000055}"
           ".wp .wl{text-align:center;align-self:center;font-size:.85rem}.wp .wbars,.wp .wdays{display:grid;"
           "grid-template-columns:repeat(5,1fr);gap:8px}.wp .wbars{min-height:16px;margin-bottom:4px}.wp .wb{"
           "background:#C00000;color:#fff;font-size:.66rem;font-weight:700;text-align:center;line-height:16px}"
           ".wp .wt{position:relative;height:150px}.wp .wk{position:absolute;display:flex;align-items:center;"
           "justify-content:center;text-align:center;font-size:.66rem;line-height:1.15;overflow:hidden}"
           ".wp .wth,.wp .wna{position:absolute;left:0;right:0;display:flex;align-items:center;justify-content:center;"
           "text-align:center;overflow:hidden;padding:0 4px}.wp .wth{font-size:.66rem;line-height:1.15}"
           ".wp .wna{background:#E4E4F6;color:#000055;font-size:.56rem;font-style:italic}"
           "</style>")
    return (f"{css}<div class='wp'><div class='wh'><div></div><div class='whd'>{kopf}</div></div>{zeilen}</div>")


def page_projektplanung() -> None:
    ss = st.session_state
    header("Projektplanung", "Rahmen setzen, Woche für Woche per Klick planen, als PowerPoint exportieren")
    projn = db.projects()
    if projn.empty:
        st.info("Noch keine Projekte angelegt.")
        return
    cons_all = db.consultants(active_only=False)
    me = cons_all[cons_all["name"].str.lower() == str(ss.get("user", "")).lower()]
    mem = db.members()
    meine = set(mem.loc[mem["consultant_id"].isin(me["id"]), "project_id"]) if len(me) else set()
    reihen = sorted(projn.itertuples(), key=lambda p: (p.id not in meine, p.label.lower()))
    ids = [int(p.id) for p in reihen]
    lab = {int(p.id): p.label for p in reihen}
    c1, c2, c3 = st.columns([2.3, 1.1, 1.4], vertical_alignment="bottom")
    pid = c1.selectbox("Projekt", ids, format_func=lambda i: lab[i], key="pp_pid")
    pidx = projn.set_index("id")
    p = pidx.loc[pid]
    m = _pp_team(pid, cons_all, mem)
    if m.empty:
        st.warning("Diesem Projekt ist noch niemand zugeordnet. Team und Tage unter **Gesamtübersicht > Projekte** "
                   "oder über **Projekt anlegen** pflegen.")
        return
    ss.setdefault(f"pp_start_{pid}", logic.monday(heute()))
    start = ss[f"pp_start_{pid}"]
    n = c2.segmented_control("Planungshorizont", [4, 8], default=4, key=f"pp_n_{pid}",
                             format_func=lambda x: f"{x} Wochen",
                             help="Gilt für Vor-Ort-Planung, Vorschau, Themen-Tabellen und PowerPoint") or 4
    wochen = [start + dt.timedelta(weeks=i) for i in range(n)]
    name = re.sub(r"[^A-Za-z0-9ÄÖÜäöüß_-]+", "_", p["label"]).strip("_")
    mime = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

    def _pptx() -> bytes:  # erst beim Klick erzeugen, immer mit dem gespeicherten Stand
        return pp_pptx_bauen(pid, p, m, wochen)
    try:
        c3.download_button("⬇ PowerPoint", _pptx, file_name=f"{heute():%y%m%d}_Projektplan_{name}.pptx", mime=mime,
                           type="primary", width="stretch", key=f"pp_dl_{pid}",
                           help=f"Titel, Rahmenplan und Wochenplanung KW {start.isocalendar().week:02d} bis "
                                f"KW {wochen[-1].isocalendar().week:02d}")
    except TypeError:
        c3.download_button("⬇ PowerPoint", _pptx(), file_name=f"{heute():%y%m%d}_Projektplan_{name}.pptx", mime=mime,
                           type="primary", width="stretch", key=f"pp_dl_{pid}")
    if ss.get("pp_msg"):
        st.toast(ss.pop("pp_msg"))
    phasen, meil = db.pp_phasen(pid), db.pp_meilensteine(pid)
    leer = phasen.empty and meil.empty
    st.markdown(_pp_cockpit(pid, m, phasen, meil, wochen), unsafe_allow_html=True)
    # Ansichten statt einer langen Seite: immer nur ein Bereich sichtbar, kurze Wege, kein Scrollen über alles
    ss.setdefault(f"pp_view_{pid}", "aufbau" if leer else "woche")
    ansicht = st.segmented_control("Ansicht", list(PP_ANSICHTEN), format_func=PP_ANSICHTEN.get,
                                   key=f"pp_view_{pid}", label_visibility="collapsed", width="stretch",
                                   required=True) or "woche"
    if ansicht == "aufbau":
        st.markdown("<div class='pp-intro'>Phasen, Meilensteine und das Projektteam beim Kunden. Einmal zu "
                    "Projektbeginn pflegen, alles andere baut darauf auf.</div>", unsafe_allow_html=True)
        _pp_rahmen(pid, phasen, meil)
        if not leer:
            st.markdown("<div class='ppsek'>Zeitplan</div>", unsafe_allow_html=True)
            _pp_gantt(phasen, meil)
    else:
        _pp_wochen(pid, m, phasen, meil, n, ansicht)
    # Abstand am Seitenende: das Feld „Manage app“ von Streamlit Cloud und offene Auswahllisten der Tabellen
    # überdecken sonst den letzten Bereich
    st.markdown("<div style='height:10rem'></div>", unsafe_allow_html=True)


PP_ANSICHTEN = {"aufbau": ":material/account_tree: Projektaufbau", "vorort": ":material/location_on: Vor Ort",
                "termine": ":material/event: Termine", "woche": ":material/view_week: Wochenplan",
                "punkte": ":material/checklist: Offene Punkte", "vorschau": ":material/slideshow: Vorschau"}


def _pp_cockpit(pid: int, m: pd.DataFrame, phasen: pd.DataFrame, meil: pd.DataFrame, wochen: list) -> str:
    """Kopfzeile mit dem Wichtigsten auf einen Blick: nächster Termin, Termine im Horizont, Vor-Ort-Tage,
    offene Punkte, aktuelle Phase."""
    h = heute()
    ende = wochen[-1] + dt.timedelta(days=4)
    bl = db.pp_bloecke(pid, dt.date(2000, 1, 3), dt.date(2100, 1, 4))
    termine, ueber = [], 0
    for b in (bl.itertuples() if len(bl) else []):
        if b.status == "offen" and _faellig(b.woche, b.tag) < h:
            ueber += 1
        if b.tag is None or pd.isna(b.tag) or b.status not in ("offen", "erledigt"):
            continue
        d = b.woche + dt.timedelta(days=int(b.tag))
        if d >= h:
            termine.append((d, _s(b.zeit) != "VM", _s(b.thema), _s(getattr(b, "uhrzeit", ""))))
    termine.sort()
    im_h = sum(1 for t in termine if t[0] <= ende)
    td = db.pp_todos(pid)
    td_off = td[td["erledigt"] == 0] if len(td) else td
    ueber += sum(1 for f_ in td_off.get("faellig", []) if isinstance(f_, dt.date) and f_ < h)
    n_punkte = len(td_off) + sum(1 for b in (bl.itertuples() if len(bl) else [])
                                 if b.status == "offen" and _faellig(b.woche, b.tag) < h)
    e = db.entries(wochen[0], ende)
    team = {int(x) for x in m["cid"]}
    vo = {(int(c_), t) for c_, t, a, p_ in zip(e.get("consultant_id", []), e.get("tag", []), e.get("art", []),
                                               e.get("project_id", []))
          if a == "On-Site" and not pd.isna(p_) and int(p_) == pid and int(c_) in team}
    vo_tage = len({t for _c, t in vo})
    ph = next((x for x in (phasen.itertuples() if len(phasen) else [])
               if (x.von is None or pd.isna(x.von) or x.von <= h) and (x.bis is None or pd.isna(x.bis) or h <= x.bis)),
              None)
    ms = sorted((x for x in (meil.itertuples() if len(meil) else []) if x.datum is not None and not pd.isna(x.datum)
                 and x.datum >= h), key=lambda x: x.datum)
    esc = html.escape

    def karte(lab: str, wert: str, unter: str = "", rot: bool = False) -> str:
        return (f"<div class='ppc'><span>{esc(lab)}</span><b{' class=rot' if rot else ''}>{wert}</b>"
                f"<small>{unter}</small></div>")
    if termine:
        d, _z, th, uhr = termine[0]
        naechst = karte("Nächster Termin", f"{logic.WOTAG[d.weekday()]} {d:%d.%m.}" + (f" · {esc(uhr)}" if uhr else ""),
                        esc(th))
    else:
        naechst = karte("Nächster Termin", "keiner", "Unter Termine anlegen")
    kw = f"KW {wochen[0].isocalendar().week:02d} bis {wochen[-1].isocalendar().week:02d}"
    return ("<div class='ppcs'>" + naechst
            + karte("Termine", str(im_h), esc(kw))
            + karte("Vor Ort", f"{vo_tage} Tage", f"{len(vo)} Personentage · {esc(kw)}")
            + karte("Offene Punkte", str(n_punkte), f"{ueber} überfällig" if ueber else "nichts überfällig",
                    rot=bool(ueber))
            + karte("Phase", esc(_s(ph.name)) if ph is not None else "–",
                    f"◆ {esc(_s(ms[0].typ))} {ms[0].datum:%d.%m.}" if ms else "kein Meilenstein offen")
            + "</div>")


def _pp_gantt(phasen: pd.DataFrame, meil: pd.DataFrame) -> None:
    """Gantt wie im PowerPoint: Phasen als Balken, Meilensteine als Rauten mit Beschriftung, heute als Linie."""
    ph = [(_s(r.name), r.von, r.bis) for r in phasen.itertuples() if r.von is not None and r.bis is not None
          and not pd.isna(r.von) and not pd.isna(r.bis)] if len(phasen) else []
    ms = {}
    for r in (meil.itertuples() if len(meil) else []):
        if r.datum is not None and not pd.isna(r.datum):
            ms.setdefault(r.datum, []).append(_s(r.typ))
    if not ph and not ms:
        st.caption("Für den Zeitplan Phasen mit Von und Bis oder Meilensteine mit Datum eintragen.")
        return
    fig = go.Figure()
    zeilen = [p[0] for p in ph]
    for i, (nm, a, b) in enumerate(ph):
        ende = b + dt.timedelta(days=1)
        fig.add_trace(go.Bar(
            y=[nm], x=[(pd.Timestamp(ende) - pd.Timestamp(a)).total_seconds() * 1000], base=[pd.Timestamp(a)],
            orientation="h", marker_color=WP["navy"] if i % 2 == 0 else WP["mid"], showlegend=False,
            text=f"KW {a.isocalendar().week:02d} bis KW {b.isocalendar().week:02d}", textposition="inside",
            insidetextanchor="middle", textfont=dict(color="white", size=11),
            hovertemplate=f"<b>{html.escape(nm)}</b><br>{a:%d.%m.%Y} bis {b:%d.%m.%Y}<extra></extra>"))
    if ms:
        zeilen.append("Meilensteine")
        tage = sorted(ms)
        fig.add_trace(go.Scatter(
            y=["Meilensteine"] * len(tage), x=[pd.Timestamp(d) for d in tage], mode="markers+text",
            marker=dict(symbol="diamond", size=14, color=WP["navy"]), showlegend=False,
            text=[" / ".join(ms[d]) for d in tage],
            textposition=["top center" if i % 2 == 0 else "bottom center" for i in range(len(tage))],
            textfont=dict(size=10, color=WP["navy"]),
            hovertemplate=[f"<b>{html.escape(' / '.join(ms[d]))}</b><br>{logic.WOTAG[d.weekday()]} {d:%d.%m.%Y}"
                           "<extra></extra>" for d in tage]))
    heute_ = pd.Timestamp(heute())
    fig.add_vline(x=heute_, line=dict(color=WP["alert"], width=1.5, dash="dot"))
    fig.add_annotation(x=heute_, y=1.02, yref="paper", text="heute", showarrow=False,
                       font=dict(size=10, color=WP["alert"]))
    fig.update_yaxes(categoryorder="array", categoryarray=list(reversed(zeilen)), title=None)
    fig.update_xaxes(type="date", dtick="M1", tickformat="%b %y", showgrid=True, gridcolor="#E6E8EF", title=None)
    fig.update_layout(barmode="overlay", bargap=0.35)
    fig = plotly_layout(fig, 90 + 46 * len(zeilen) + (40 if ms else 0))
    fig.update_layout(margin=dict(l=10, r=10, t=30, b=10))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption("Wie im PowerPoint. Rote Linie = heute. Maus auf Balken oder Raute zeigt die Daten.")


def _pp_rahmen(pid: int, phasen: pd.DataFrame, meil: pd.DataFrame) -> None:
    with st.form(f"pp_form_{pid}", border=False):
        cA, cB = st.columns([1, 1])
        ph = pd.DataFrame({"Phase": _textspalte(_s(x) for x in phasen.get("name", [])),
                           "Von": _datumsspalte(phasen.get("von", [])), "Bis": _datumsspalte(phasen.get("bis", []))})
        ph_ed = cA.data_editor(ph, num_rows="dynamic", hide_index=True, width="stretch", key=f"pp_ph_{pid}",
                               column_config={"Phase": st.column_config.TextColumn(required=True, width="medium"),
                                              "Von": st.column_config.DateColumn(format="DD.MM.YYYY"),
                                              "Bis": st.column_config.DateColumn(format="DD.MM.YYYY")})
        if meil.empty:
            meil = pd.DataFrame({"typ": db.PP_MEILENSTEINE, "datum": [None] * 3, "titel": [""] * 3})
        mi = pd.DataFrame({"Meilenstein": _textspalte(_s(x) for x in meil.get("typ", [])),
                           "Datum": _datumsspalte(meil.get("datum", []))})
        mi_ed = cB.data_editor(mi, num_rows="dynamic", hide_index=True, width="stretch", key=f"pp_mi_{pid}",
                               column_config={"Meilenstein": st.column_config.TextColumn(required=True, width="medium"),
                                              "Datum": st.column_config.DateColumn(format="DD.MM.YYYY", required=True,
                                                                                   help="Nur Montag bis Freitag")})
        st.markdown("**Projektteam Kunde**")
        kt = db.pp_kunden_team(pid)
        kdf = pd.DataFrame({"Name": _textspalte(_s(x) for x in kt.get("name", [])),
                            "Funktion": _textspalte(_s(x) for x in kt.get("funktion", [])),
                            "E-Mail": _textspalte(_s(x) for x in kt.get("email", []))})
        kt_ed = st.data_editor(kdf, num_rows="dynamic", hide_index=True, width="stretch", key=f"pp_kt_{pid}",
                               column_config={
                                   "Name": st.column_config.TextColumn(required=True, width="medium"),
                                   "Funktion": st.column_config.TextColumn(width="medium",
                                                                           help="z. B. Projektleiter, Werkleitung"),
                                   "E-Mail": st.column_config.TextColumn(
                                       width="large", validate=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$",
                                       help="Für die Einladung im Outlook-Termin")})
        st.caption("Die Namen stehen bei den Themen als Auswahl für „Teilnehmer Kunde“ bereit und landen mit E-Mail "
                   "als Teilnehmer im Outlook-Termin.")
        ok = st.form_submit_button("Rahmen speichern", type="primary")
    if not ok:
        return
    db.save_pp_kunden_team(pid, [{"name": _s(r.Name).strip(), "funktion": _s(r.Funktion).strip(),
                                  "email": _s(getattr(r, "_3", "")).strip()}
                                 for r in kt_ed.itertuples() if _s(r.Name).strip()])
    ph_rows = [{"name": str(r.Phase).strip(), "von": _plausibel(r.Von), "bis": _plausibel(r.Bis)}
               for r in ph_ed.itertuples() if isinstance(r.Phase, str) and r.Phase.strip()]
    mi_rows = [{"typ": _s(r.Meilenstein).strip(), "datum": _plausibel(r.Datum), "titel": ""}
               for r in mi_ed.itertuples() if _s(r.Meilenstein).strip() and _plausibel(r.Datum)]
    we = [x for x in mi_rows if x["datum"].weekday() >= 5]
    if we:
        st.error("Meilensteine auf einem Wochenende wurden nicht gespeichert: "
                 + "; ".join(f"{x['typ']} ({logic.WOTAG[x['datum'].weekday()]} {x['datum']:%d.%m.%Y})" for x in we)
                 + ". Bitte einen Werktag wählen.")
        return
    for r_ in ph_rows:
        if r_["von"]:
            r_["von"] = logic.monday(r_["von"])
        if r_["bis"]:
            r_["bis"] = logic.monday(r_["bis"]) + dt.timedelta(days=4)
    db.save_pp(pid, ph_rows, mi_rows, db.pp_themen(pid).to_dict("records"), None, st.session_state.user)
    st.session_state["pp_msg"] = (f"✓ Rahmen gespeichert: {len(ph_rows)} Phasen, {len(mi_rows)} Meilensteine, "
                                  f"{len(db.pp_kunden_team(pid))} Personen im Kundenteam")
    st.rerun()


PP_FMT_CODE = {"Vor Ort": "vo", "Remote": "re", "W&P intern": "in"}
PP_ZEIT_LABEL = {"VM": "Vormittag", "NM": "Nachmittag", "Tag": "Ganzer Tag"}


def _pp_css() -> str:
    return f"""<style>
.ppsek {{ font-size:1.02rem; font-weight:700; color:{WP['navy']}; margin:1.1rem 0 .4rem; }}
.ppsek .pp-n {{ font-size:.82rem; font-weight:400; color:{WP['mid']}; margin-left:6px; }}
.pp-fh {{ font-size:.95rem; font-weight:700; color:{WP['navy']}; margin-bottom:-.2rem; }}
.ppvl {{ display:grid; grid-template-columns:64px repeat(5, 1fr); gap:4px; margin:4px 0 6px; font-size:.74rem; }}
.ppvl em {{ font-style:normal; color:#888; align-self:center; }}
.ppvl div {{ border:1px solid #E6E8EF; border-radius:4px; padding:3px 7px; color:#999; display:flex; gap:6px;
  align-items:center; white-space:nowrap; overflow:hidden; }}
.ppvl div span {{ color:#666; min-width:64px; }}
.ppvl div.an {{ background:{WP['navy']}; border-color:{WP['navy']}; color:#fff; }}
.ppvl div.an span {{ color:#fff; opacity:.85; }}
.ppvl div b {{ font-weight:700; }}
.ppvl div.ab {{ background:#EBEBEB; border-color:#D2D2D2; color:{WP['navy']}; font-size:.72rem; }}
div[class*="st-key-ppb_"] button {{ width:100%; min-height:42px; padding:4px 6px; border-radius:4px; border:none;
  font-size:.74rem; line-height:1.15; white-space:normal; }}
div[class*="st-key-ppb_"] button p {{ font-size:.74rem; }}
div[class*="st-key-ppb_"][class*="_vo"] button {{ background:{WP['navy']}; color:#fff; }}
div[class*="st-key-ppb_"][class*="_re"] button {{ background:#BBCCEE; color:{WP['navy']}; }}
div[class*="st-key-ppb_"][class*="_in"] button {{ background:#D2D2D2; color:{WP['navy']}; }}
div[class*="st-key-ppb_"][class*="_tag"] button {{ min-height:88px; }}
div[class*="st-key-ppb_"][class*="_ok"] button {{ opacity:.5; }}
div[class*="st-key-ppb_"] button:hover {{ filter:brightness(1.12); border:none; }}
div[class*="st-key-ppadd_"] button {{ width:100%; min-height:26px; border:1px dashed #C9CDDA; background:transparent;
  color:#8A8FA8; font-size:.72rem; padding:0; }}
div[class*="st-key-ppadd_"] button:hover {{ border-color:{WP['mid']}; color:{WP['navy']}; }}
div[class*="st-key-ppvo_"] [data-testid="stButtonGroup"] button {{ font-size:.68rem; padding:1px 7px; min-height:22px; }}
div[class*="st-key-ppvo_"] button[aria-pressed="true"],
div[class*="st-key-ppvo_"] button[data-testid="stBaseButton-pillsActive"] {{ background:#C00000 !important;
  color:#fff !important; border-color:#C00000 !important; }}
div[class*="st-key-ppvo_"] button[aria-pressed="true"] p,
div[class*="st-key-ppvo_"] button[data-testid="stBaseButton-pillsActive"] p {{ color:#fff; }}
.ppkw {{ display:flex; gap:.8rem; align-items:baseline; flex-wrap:wrap; color:{WP['navy']}; margin-bottom:.2rem; }}
.ppkw b {{ font-size:1.05rem; }} .ppkw .ph {{ color:{WP['mid']}; font-size:.82rem; font-weight:600; }}
.ppkw .ms {{ background:{WP['lilac']}; border-radius:10px; padding:1px 8px; font-size:.76rem; }}
.ppday {{ font-size:.78rem; font-weight:700; color:{WP['navy']}; border-bottom:2px solid {WP['navy']};
  margin-bottom:4px; padding-bottom:1px; }}
.ppday.vo {{ border-bottom:4px solid #C00000; }}
.ppvo {{ display:flex; gap:3px; flex-wrap:wrap; margin:-2px 0 4px; }}
.ppvo span {{ background:#C00000; color:#fff; border-radius:9px; padding:0 7px; font-size:.68rem; font-weight:600; }}
.pplg {{ display:flex; flex-wrap:wrap; gap:4px 14px; font-size:.74rem; color:#555; margin:2px 0 4px; }}
.pplg img {{ width:16px; height:16px; object-fit:contain; vertical-align:-3px; margin-right:4px; border-radius:3px; }}
.ppbel {{ color:#9A9AB0; font-size:.64rem; line-height:1.2; margin:-4px 0 4px; white-space:nowrap; overflow:hidden;
  text-overflow:ellipsis; }} .ppft {{ color:#999; font-size:.72rem; font-style:italic; }}
</style>"""


def _vo_belegung(cids: list, von: dt.date, bis: dt.date) -> dict:
    e = db.entries(von, bis)
    out = {}
    for c, t, a, p in zip(e.get("consultant_id", []), e.get("tag", []), e.get("art", []), e.get("project_id", [])):
        if int(c) in cids:
            out.setdefault((int(c), t), []).append((a, None if pd.isna(p) else int(p)))
    return out


def _vo_planen(pid: int, setzen: list, entfernen: list) -> None:
    """Vor-Ort-Tage setzen: freie Tage sofort, belegte Tage erst nach Rückfrage (Dialog „überschreiben?“)."""
    ss = st.session_state
    tage = [t for _, t in setzen + entfernen]
    if not tage:
        return
    bel = _vo_belegung(list({c for c, _ in setzen}), min(tage), max(tage))
    frei, konflikt = {}, []
    for c, t in setzen:
        fremd = [x for x in bel.get((c, t), []) if x[1] != pid]
        if any(a == "On-Site" and p_ == pid for a, p_ in bel.get((c, t), [])):
            continue
        if fremd:
            konflikt.append((c, t, fremd))
        else:
            frei[(c, t)] = True
    for c, t in entfernen:
        frei[(c, t)] = False
    res = db.set_projekt_vorort(pid, frei, False, ss.user) if frei else {"gesetzt": 0, "entfernt": 0}
    teile = [f"{res['gesetzt']} Tage vor Ort eingeplant" if res["gesetzt"] else "",
             f"{res['entfernt']} entfernt" if res["entfernt"] else ""]
    if any(teile):
        ss["pp_msg"] = "✓ " + ", ".join(x for x in teile if x)
    if konflikt:
        ss["pp_konflikt"] = {"pid": pid, "liste": konflikt}


def _vo_aendern(pid: int, tag: dt.date, team: list, key: str, bisher: list) -> None:
    gew = set(st.session_state.get(key) or [])
    _vo_planen(pid, [(c, tag) for c in gew - set(bisher)], [(c, tag) for c in set(bisher) - gew])


def _vo_pills_reset(pid: int, tage) -> None:
    for t in set(tage):
        st.session_state.pop(f"ppvo_{pid}_{t:%Y%m%d}", None)


@st.dialog("Bestehende Planung überschreiben?")
def _vo_konflikt_dialog(pid: int, namen: dict, projn: pd.DataFrame) -> None:
    ss = st.session_state
    k = ss.get("pp_konflikt") or {}
    liste = k.get("liste", [])
    st.markdown("Für diese Tage ist bei den Kollegen bereits etwas eingetragen. Beim Überschreiben wird der "
                "Tag ganztägig **vor Ort** für dieses Projekt, der bisherige Eintrag entfällt.")
    for c, t, fremd in liste:
        was = ", ".join(f"{(_s(projn.at[p_, 'kunde']) if p_ is not None and p_ in projn.index else '')} {a}".strip()
                        for a, p_ in fremd)
        st.markdown(f"- **{html.escape(namen.get(c, str(c)))}** · {logic.WOTAG[t.weekday()]} {t:%d.%m.}: "
                    f"{html.escape(was)}")
    c1, c2 = st.columns(2)
    if c1.button("Überschreiben", type="primary", width="stretch", key="vo_k_ok"):
        res = db.set_projekt_vorort(pid, {(c, t): True for c, t, _ in liste}, True, ss.user)
        ss["pp_msg"] = f"✓ {res['gesetzt']} Tage überschrieben und vor Ort eingeplant"
        ss.pop("pp_konflikt", None)
        _vo_pills_reset(pid, [t for _, t, _ in liste])
        st.rerun()
    if c2.button("Abbrechen", width="stretch", key="vo_k_no"):
        ss.pop("pp_konflikt", None)
        _vo_pills_reset(pid, [t for _, t, _ in liste])
        st.rerun()


def _vo_zeitraum(pid: int, team: list, kz: dict, key: str) -> None:
    ss = st.session_state
    wer = ss.get(f"{key}_wer") or []
    von, bis = ss.get(f"{key}_von"), ss.get(f"{key}_bis")
    wt = ss.get(f"{key}_wt") or []
    if not (wer and von and bis and wt) or bis < von:
        ss["pp_msg"] = "Bitte Berater, Zeitraum und Wochentage wählen."
        return
    tage = [d for d in logic.workdays(von, bis) if logic.WOTAG[d.weekday()] in wt]
    _vo_planen(pid, [(c, d) for c in wer for d in tage], [])
    _vo_pills_reset(pid, tage)


def pp_vo_matrix(m: pd.DataFrame, wochen: list, belegt: dict, pid: int, projn: pd.DataFrame) -> str:
    """Kompakte Matrix Team × Tage: hier vor Ort (rot), hier remote (hellblau), anderer Kunde (grau), abwesend."""
    tage = [w + dt.timedelta(days=i) for w in wochen for i in range(5)]
    kopf = "<tr><th></th>" + "".join(
        f"<th colspan='5' class='kw'>KW {w.isocalendar().week:02d}</th>" for w in wochen) + "</tr>"
    kopf += "<tr><th></th>" + "".join(f"<th class='{'wst' if d.weekday() == 0 else ''}'>{logic.WOTAG[d.weekday()][0]}"
                                      f"<br>{d.day}</th>" for d in tage) + "</tr>"
    rows = ""
    for r in m.itertuples():
        kurz_ = _s(getattr(r, "kz", "")) or r.anzeige.split()[0]
        rows += f"<tr><td class='nm' title='{html.escape(r.anzeige)}'>{html.escape(kurz_)}</td>"
        vo = 0
        for d in tage:
            k = "wst" if d.weekday() == 0 else ""
            ft = logic.feiertag_name(d)
            b = belegt.get((r.cid, d), [])
            hier = [x for x in b if x[1] == pid]
            if ft:
                rows += f"<td class='ft {k}' title='{html.escape(ft)}'></td>"
            elif any(a == "On-Site" for a, _ in hier):
                vo += 1
                rows += f"<td class='vo {k}' title='{d:%d.%m.}: vor Ort'></td>"
            elif hier:
                rows += f"<td class='re {k}' title='{d:%d.%m.}: {html.escape(hier[0][0])}'></td>"
            elif b:
                a, p_ = b[0]
                z = (_s(projn.at[p_, "kunde"]) if p_ is not None and p_ in projn.index else a)
                kurz = z[:3]
                rows += f"<td class='fr {k}' title='{d:%d.%m.}: {html.escape(z)} ({html.escape(a)})'>{html.escape(kurz)}</td>"
            else:
                rows += f"<td class='{k}' title='{d:%d.%m.}: frei'></td>"
        rows += f"<td class='sum'>{vo} T</td></tr>"
    css = ("<style>.vom{border-collapse:separate;border-spacing:2px;width:100%;font-size:.66rem;table-layout:fixed}"
           ".vom th{color:#000055;font-weight:600;text-align:center;font-size:.62rem;line-height:1.1}"
           ".vom th.kw{font-size:.72rem;border-bottom:2px solid #000055}"
           ".vom td{height:20px;border-radius:3px;background:#F4F5F9;text-align:center;color:#666;overflow:hidden;"
           "white-space:nowrap}.vom td.nm{background:none;text-align:left;color:#000055;font-weight:600;width:48px;"
           "font-size:.72rem}.vom td.vo{background:#C00000}.vom td.re{background:#BBCCEE}.vom td.fr{background:#DADADF}"
           ".vom td.ft{background:#EBEBEB}.vom .wst{border-left:2px solid #6688BB}"
           ".vom td.sum{background:none;color:#000055;font-weight:700;width:38px}</style>")
    leg = ("<div class='legend2'><span style='background:#C00000;color:#fff'>vor Ort (dieses Projekt)</span>"
           "<span style='background:#BBCCEE'>dieses Projekt remote</span><span style='background:#DADADF'>"
           "anderes Projekt / abwesend (Kürzel)</span><span>rechts: Vor-Ort-Tage im Zeitraum</span></div>")
    return f"{css}<div class='kfw'><table class='vom'>{kopf}{rows}</table></div>{leg}"


def _sp_neu(pid: int, start: dt.date, key: str) -> None:
    t = _s(st.session_state.get(key)).strip()
    if t:
        db.pp_block_speichern(pid, {"woche": start, "tag": None, "zeit": "VM", "thema": t, "format": "Vor Ort",
                                    "status": "offen"}, st.session_state.user)
    st.session_state[key] = ""


LEER_BILD = "data:image/svg+xml;base64," + base64.b64encode(
    b"<svg xmlns='http://www.w3.org/2000/svg' width='1' height='1'/>").decode()


def _kachel(logo_src: str | None, text: str) -> str:
    """Zelle der Vor-Ort-Tabelle: kleines Logo, darunter kurz der Projektname (ohne Logo: nur Text)."""
    t = text if len(text) <= 18 else text[:17] + "…"
    t = html.escape(t)
    if logo_src:
        inner = (f"<image href='{logo_src}' x='88' y='2' width='24' height='24' preserveAspectRatio='xMidYMid meet'/>"
                 f"<text x='100' y='46' font-family='Arial' font-size='15' fill='#000055' text-anchor='middle'>{t}</text>")
    else:
        inner = (f"<rect x='30' y='10' width='140' height='32' rx='8' fill='#EBEBEB'/><text x='100' y='32' "
                 f"font-family='Arial' font-size='15' fill='#555' text-anchor='middle'>{t}</text>")
    svg = f"<svg xmlns='http://www.w3.org/2000/svg' width='200' height='52'>{inner}</svg>"
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def _badge(txt: str, bg: str = "#D2D2D2", fg: str = "#000055") -> str:
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'><rect width='64' height='64' rx='12' "
           f"fill='{bg}'/><text x='50%' y='54%' dominant-baseline='middle' text-anchor='middle' font-family='Arial' "
           f"font-size='24' font-weight='700' fill='{fg}'>{html.escape(txt)}</text></svg>")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


PP_TAGE = ["Mo", "Di", "Mi", "Do", "Fr"]
PP_UMFANG = ["½ Tag", "1 Tag"]
PP_KURZ_ABW = {"Urlaub": "Url", "Krank": "Kra", "Intern": "Int", "Elternzeit": "EZ", "Akquise": "Akq",
               "Sabbatical": "Sab"}


def _wer_ids(wert, wer_id: dict) -> list:
    """Mehrfachauswahl „Wer“ (Namen) in Consultant-IDs; „Team“ oder leer = ganzes Team (leere Liste)."""
    if wert is None or (not isinstance(wert, (list, tuple)) and not hasattr(wert, "__iter__")) or isinstance(wert, str):
        wert = [wert] if isinstance(wert, str) and wert else []
    return [wer_id[n] for n in list(wert) if n in wer_id]


def _pp_budget_html(pid: int, team: list, namen: dict, wochen: list, vor_ort) -> str:
    """Budget je Berater auf diesem Projekt: wer liegt über, wer unter Budget (in Beratertagen)."""
    mem = db.members()
    mem = mem[mem["project_id"] == pid]
    ms = logic.member_stats(db.entries(project_id=pid, project_only=True), mem, heute())
    ms = ms.set_index("consultant_id") if len(ms) else ms
    tage = [w + dt.timedelta(days=i) for w in wochen for i in range(5)]
    zeilen, summe = "", {"budget": 0.0, "gebucht": 0.0, "verg": 0.0, "geplant": 0.0, "offen": 0.0}
    for c_ in team:
        r = ms.loc[c_] if len(ms) and c_ in ms.index else None
        werte = {k: float(r[k]) if r is not None and pd.notna(r[k]) else 0.0 for k in summe}
        for k in summe:
            summe[k] += werte[k]
        vo = sum(1 for d in tage if vor_ort(c_, d))
        off = werte["offen"]
        status = (f"<td class='ueber'>{bt(-off)} BT über Budget</td>" if off < -0.01 else
                  f"<td class='ok'>{bt(off)} BT frei</td>" if off > 0.01 else "<td>genau im Budget</td>")
        zeilen += (f"<tr><td>{html.escape(namen.get(c_, '?'))}</td><td class='r'>{bt(werte['budget'])}</td>"
                   f"<td class='r'>{bt(werte['gebucht'])}</td><td class='r'>{bt(werte['verg'])}</td>"
                   f"<td class='r'>{bt(werte['geplant'])}</td><td class='r'><b>{bt(off)}</b></td>{status}"
                   f"<td class='r'>{vo}</td></tr>")
    off = summe["offen"]
    zeilen += (f"<tr style='font-weight:700;background:#F7F8FA'><td>Projekt gesamt</td>"
               f"<td class='r'>{bt(summe['budget'])}</td><td class='r'>{bt(summe['gebucht'])}</td>"
               f"<td class='r'>{bt(summe['verg'])}</td><td class='r'>{bt(summe['geplant'])}</td>"
               f"<td class='r'>{bt(off)}</td>"
               + (f"<td class='ueber'>{bt(-off)} BT über Budget</td>" if off < -0.01 else
                  f"<td class='ok'>{bt(off)} BT frei</td>") + "<td></td></tr>")
    kopf = (f"<tr><th>Berater</th><th class='r'>Budget BT</th><th class='r' title='{HLP_GEB}'>VAL gebucht</th>"
            f"<th class='r' title='{HLP_AUS}'>VAL ausstehend</th><th class='r' title='{HLP_GEP}'>Geplant</th>"
            f"<th class='r' title='{HLP_REST}'>Restbudget</th><th>Stand</th>"
            f"<th class='r'>Vor Ort KW {wochen[0].isocalendar().week:02d} bis {wochen[-1].isocalendar().week:02d}</th></tr>")
    return (f"<div style='font-weight:600;color:#000055;margin:2px 0 4px'>Budget je Berater auf diesem Projekt</div>"
            f"<table class='vob' style='margin-bottom:10px'>{kopf}{zeilen}</table>")


# ====================================================================== Workshops aus Excel übernehmen
WS_SPALTEN = ["Datum", "Projekt", "Termin", "Uhrzeit", "Format", "W&P", "Teilnehmer Kunde", "Ort"]


def _ws_vorlage() -> bytes:
    """Excel-Vorlage im Format der Terminliste (Blatt „Termine“), eine Zeile je Workshop."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Termine"
    ws.append(WS_SPALTEN)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="000055")
    ws.append(["19.01.2027", "Shopfloor", "WS 06 Montagestruktur verstehen", "09:00–12:00", "Vor Ort", "ske, dka",
               "Meister Montage, IE, OpEx", "Werk Nord"])
    ws.append(["10.02.2027", "S&OP", "KPI-Set", "09:00–11:30", "Remote", "ske, dka", "Projektteam", ""])
    ws.append(["03.03.2027", "Shopfloor", "Analysetag Standardarbeit", "ganztags", "Vor Ort", "", "", ""])
    for col, w in zip("ABCDEFGH", (12, 14, 44, 14, 10, 14, 36, 14)):
        ws.column_dimensions[col].width = w
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _ws_datum(v, heute_: dt.date) -> dt.date | None:
    """Datum aus Excel: echtes Datum, „19.01.2027“ oder „19.01.“ (Jahr: nächstes passendes ab heute minus 60 Tage)."""
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    t = _s(v).strip()
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})?$", t)
    if not m:
        try:
            return pd.to_datetime(t, dayfirst=True).date()
        except Exception:  # noqa: BLE001
            return None
    d_, m_, j_ = int(m.group(1)), int(m.group(2)), m.group(3)
    try:
        if j_:
            j = int(j_) + (2000 if len(j_) == 2 else 0)
            return dt.date(j, m_, d_)
        for j in (heute_.year, heute_.year + 1):
            k = dt.date(j, m_, d_)
            if k >= heute_ - dt.timedelta(days=60):
                return k
    except ValueError:
        return None
    return None


def _uhr_spanne(text) -> tuple[float, float] | None:
    """„09:00–12:00“, „9-12“, „13:30 bis 16:30“ → (9.0, 12.0); sonst None."""
    z = re.findall(r"(\d{1,2})(?:[:.](\d{2}))?", _s(text))
    if len(z) < 2:
        return None
    a = int(z[0][0]) + int(z[0][1] or 0) / 60
    e = int(z[1][0]) + int(z[1][1] or 0) / 60
    return (a, e) if 0 <= a < e <= 24 else None


def _uhr_txt(spanne) -> str:
    if not spanne:
        return ""
    f = lambda x: f"{int(x):02d}:{int(round((x % 1) * 60)):02d}"
    return f"{f(spanne[0])}–{f(spanne[1])}"


def _ws_umfang(uhrzeit, titel: str) -> tuple[str, str]:
    """Halbtag oder ganzer Tag aus Uhrzeit („09:00–12:00“, „ganztags“, „VM“) oder Titel („(6 h)“, „Analysetag“).
    Rückgabe (zeit, Erklärung)."""
    t = _s(uhrzeit).lower().replace(".", ":").strip()
    if t in ("vm", "vormittag", "½ tag vm"):
        return "VM", ""
    if t in ("nm", "nachmittag", "½ tag nm"):
        return "NM", ""
    if "ganz" in t or t in ("tag", "1 tag"):
        return "Tag", ""
    z = re.findall(r"(\d{1,2}):?(\d{2})?", t)
    if len(z) >= 2:
        a = int(z[0][0]) + int(z[0][1] or 0) / 60
        e = int(z[1][0]) + int(z[1][1] or 0) / 60
        if e - a > 4.5:
            return "Tag", ""
        return ("VM" if a < 12 else "NM"), ""
    h = re.search(r"\((\d+(?:,\d)?)\s*h\)", _s(titel))
    if h:
        return ("Tag" if float(h.group(1).replace(",", ".")) > 4.5 else "VM"), ""
    if "analysetag" in _s(titel).lower() or "ganztag" in _s(titel).lower():
        return "Tag", ""
    return "VM", "Uhrzeit fehlt, ½ Tag vormittags angenommen"


def _ws_lesen(daten: bytes) -> pd.DataFrame:
    """Terminliste aus Excel lesen: erstes Blatt, das eine Kopfzeile mit „Datum“ und „Termin“ hat."""
    xl = pd.ExcelFile(io.BytesIO(daten))
    namen = sorted(xl.sheet_names, key=lambda n: 0 if "termin" in n.lower() else 1)
    for blatt in namen:
        roh = xl.parse(blatt, header=None)
        for i in range(min(15, len(roh))):
            kopf = [_s(x).strip().lower() for x in roh.iloc[i]]
            if "datum" in kopf and any(k in ("termin", "workshop", "thema") for k in kopf):
                df = roh.iloc[i + 1:].copy()
                df.columns = [_s(x).strip() or f"_{j}" for j, x in enumerate(roh.iloc[i])]
                return df.dropna(how="all")
    return pd.DataFrame()


def _ws_spalte(df: pd.DataFrame, *namen) -> pd.Series:
    for c in df.columns:
        if _s(c).strip().lower() in namen or any(_s(c).strip().lower().startswith(n) for n in namen):
            return df[c]
    return pd.Series([None] * len(df), index=df.index)


def _pp_workshop_import(pid: int, ver: int) -> None:
    """Workshops aus einer Excel-Terminliste in die Kundenthemen der Wochen übernehmen, für ein oder mehrere
    Projekte, mit W&P-Teilnehmern, Kunden-Teilnehmern und optional den Vor-Ort-Tagen."""
    ss = st.session_state
    projn = db.projects()
    lab = dict(zip(projn["id"], projn["label"]))
    cons = db.consultants()
    kz_id = {_s(k).lower(): int(i) for k, i in zip(cons["name"], cons["id"])}
    name_id = {(_s(v) or _s(k)): int(i) for v, k, i in zip(cons["vollname"], cons["name"], cons["id"])}
    id_name = {i: n for n, i in name_id.items()}
    with st.expander("Workshops aus Excel übernehmen", expanded=bool(ss.get(f"ws_df_{pid}") is not None)):
        c1, c2 = st.columns([3, 1], vertical_alignment="center")
        c1.caption("Eine Zeile je Workshop: Datum, Projekt, Termin, Uhrzeit, Format, W&P (Kürzel), Teilnehmer Kunde, "
                   "Ort. Eure bisherige Terminliste (Blatt „Termine“) funktioniert direkt.")
        c2.download_button("⬇ Vorlage", _ws_vorlage(), file_name="Workshops_Vorlage.xlsx", width="stretch",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key=f"ws_vl_{pid}")
        n_up = ss.setdefault(f"ws_up_n_{pid}", 0)
        datei = st.file_uploader("Excel mit Workshops", type=["xlsx", "xlsm"], key=f"ws_up_{pid}_{n_up}",
                                 label_visibility="collapsed")
        if datei is None:
            ss.pop(f"ws_df_{pid}", None)
            return
        roh = _ws_lesen(datei.getvalue())
        if roh.empty:
            st.warning("Keine Terminliste gefunden. Es braucht eine Kopfzeile mit „Datum“ und „Termin“.")
            return
        heute_ = heute()
        sp_proj = _ws_spalte(roh, "projekt")
        werte = sorted({_s(x).strip() for x in sp_proj if _s(x).strip()})
        # Projekt-Spalte der Excel den Projekten der App zuordnen (z. B. „S&OP online“ → S&OP-Projekt)
        zuordnung = {}
        if werte:
            st.markdown("**Projekte zuordnen**")
            optionen = ["nicht übernehmen"] + [lab[i] for i in projn["id"]]
            cols = st.columns(min(3, len(werte)))
            for j, w_ in enumerate(werte):
                basis = re.sub(r"\s*online\s*", "", w_, flags=re.I).strip().lower()
                treffer = [lab[i] for i in projn["id"] if basis and basis in lab[i].lower()]
                vorschlag = treffer[0] if len(treffer) == 1 else lab.get(pid)
                wahl = cols[j % len(cols)].selectbox(w_, optionen, index=optionen.index(vorschlag),
                                                    key=f"ws_map_{pid}_{n_up}_{j}")
                zuordnung[w_] = None if wahl == "nicht übernehmen" else \
                    next(i for i in projn["id"] if lab[i] == wahl)
        zeilen = []
        for (_, r), pr in zip(roh.iterrows(), sp_proj):
            titel = _s(_ws_spalte(roh.loc[[_]], "termin", "workshop", "thema").iloc[0]).strip()
            d = _ws_datum(_ws_spalte(roh.loc[[_]], "datum").iloc[0], heute_)
            if not titel or d is None:
                continue
            p_ = zuordnung.get(_s(pr).strip(), pid) if werte else pid
            uhr_roh = _ws_spalte(roh.loc[[_]], "uhrzeit", "umfang", "zeit").iloc[0]
            zeit, hinweis = _ws_umfang(uhr_roh, titel)
            uhr = _uhr_txt(_uhr_spanne(uhr_roh))
            fmt = _s(_ws_spalte(roh.loc[[_]], "format").iloc[0]).strip()
            if fmt.lower() not in ("vor ort", "remote", "w&p intern"):
                fmt = "Remote" if "online" in (_s(pr) + " " + titel).lower() else "Vor Ort"
            else:
                fmt = {"vor ort": "Vor Ort", "remote": "Remote", "w&p intern": "W&P intern"}[fmt.lower()]
            wp_roh = [x.strip().lower() for x in _s(_ws_spalte(roh.loc[[_]], "w&p", "wp", "berater").iloc[0]).split(",")
                      if x.strip()]
            unbekannt = [x for x in wp_roh if x not in kz_id]
            if unbekannt:
                hinweis = "; ".join(x for x in (hinweis, f"Kürzel unbekannt: {', '.join(unbekannt)}") if x)
            tn = _s(_ws_spalte(roh.loc[[_]], "teilnehmer").iloc[0]).strip()
            ort = _s(_ws_spalte(roh.loc[[_]], "ort").iloc[0]).strip()
            # gestrichene Hilfsangaben im Titel entfernen, z. B. „(3 h)“
            titel = re.sub(r"\s*\(\d+(?:,\d)?\s*h\)", "", titel).strip()
            zeilen.append({"Übernehmen": p_ is not None, "Datum": d, "Projekt": lab.get(p_, "nicht übernehmen"),
                           "Termin": titel, "Uhrzeit": uhr, "Umfang": "1 Tag" if zeit == "Tag" else "½ Tag",
                           "_zeit": zeit,
                           "Format": fmt, "W&P": [id_name[kz_id[x]] for x in wp_roh if x in kz_id],
                           "Teilnehmer Kunde": tn, "Ort": ort, "Hinweis": hinweis})
        if not zeilen:
            st.warning("Keine Zeile mit Datum und Termin gefunden.")
            return
        # Prüfungen: Wochenende, Feiertag, Abwesenheit, schon vorhanden
        tage = [z["Datum"] for z in zeilen]
        e = db.entries(min(tage), max(tage))
        weg = {}
        if not e.empty:
            w_ = e[e["art"].isin(logic.ABWESEND_ARTEN)]
            weg = {(int(c_), t_): a_ for c_, t_, a_ in zip(w_["consultant_id"], w_["tag"], w_["art"])}
        vorhanden = set()
        for p_ in {v for v in zuordnung.values() if v} | {pid}:
            b_ = db.pp_bloecke(p_, logic.monday(min(tage)), logic.monday(max(tage)))
            for b in (b_.itertuples() if len(b_) else []):
                if b.tag is not None and pd.notna(b.tag):
                    vorhanden.add((p_, b.woche + dt.timedelta(days=int(b.tag)), _s(b.thema).strip().lower()))
        lab_id = {v: k for k, v in lab.items()}
        for z in zeilen:
            h = [z["Hinweis"]] if z["Hinweis"] else []
            if z["Datum"].weekday() >= 5:
                h.append("Wochenende")
                z["Übernehmen"] = False
            if logic.feiertag_name(z["Datum"]):
                h.append(f"Feiertag {logic.feiertag_name(z['Datum'])}")
            for n in z["W&P"]:
                a_ = weg.get((name_id.get(n), z["Datum"]))
                if a_:
                    h.append(f"{n}: {a_}")
            if (lab_id.get(z["Projekt"]), z["Datum"], z["Termin"].lower()) in vorhanden:
                h.append("schon eingeplant")
                z["Übernehmen"] = False
            z["Hinweis"] = " · ".join(h)
        df = pd.DataFrame(zeilen)
        df["Tag"] = [f"{logic.WOTAG[d.weekday()]} {d:%d.%m.%Y}" for d in df["Datum"]]
        df["Datum"] = pd.to_datetime(df["Datum"])
        ss[f"ws_df_{pid}"] = True
        wp_opt = sorted(name_id)
        with st.form(f"ws_form_{pid}_{n_up}", border=False):
            ed = st.data_editor(
                df, hide_index=True, width="stretch", key=f"ws_ed_{pid}_{n_up}",
                column_order=["Übernehmen", "Tag", "Projekt", "Termin", "Uhrzeit", "Umfang", "Format", "W&P",
                              "Teilnehmer Kunde", "Ort", "Hinweis"],
                column_config={
                    "Übernehmen": st.column_config.CheckboxColumn(" ", width=40),
                    "Tag": st.column_config.TextColumn(disabled=True, width=105),
                    "Projekt": st.column_config.SelectboxColumn(options=["nicht übernehmen"] + list(lab.values()),
                                                                width="small", required=True),
                    "Termin": st.column_config.TextColumn(width="large", required=True),
                    "Uhrzeit": st.column_config.TextColumn(width=95, help="Echte Uhrzeit für die Outlook-Einladung, "
                                                                          "z. B. 09:00–12:00. Leer = Standardzeit"),
                    "Umfang": st.column_config.SelectboxColumn(options=PP_UMFANG, width="small", required=True),
                    "Format": st.column_config.SelectboxColumn(options=db.PP_FORMATE, width="small", required=True),
                    "W&P": st.column_config.MultiselectColumn(options=wp_opt, width="medium",
                                                              help="Leer = ganzes Projektteam"),
                    "Teilnehmer Kunde": st.column_config.TextColumn(width="medium"),
                    "Ort": st.column_config.TextColumn(width="small"),
                    "Hinweis": st.column_config.TextColumn(disabled=True, width="medium")})
            vo = st.checkbox("Vor-Ort-Tage für die W&P-Teilnehmer gleich mit eintragen", value=True,
                             key=f"ws_vo_{pid}_{n_up}",
                             help="Für jeden Vor-Ort-Workshop wird der Tag in der Planung der Teilnehmer als On-Site für "
                                  "das Projekt eingetragen. Schon anders belegte Tage bleiben unverändert und werden "
                                  "gemeldet.")
            ok = st.form_submit_button(f"{int(df['Übernehmen'].sum())} Workshops übernehmen", type="primary")
        st.caption("Halbtag oder ganzer Tag wird aus der Uhrzeit abgeleitet (über 4,5 h = ganzer Tag). Wochenenden "
                   "und schon eingeplante Workshops sind abgewählt.")
        if not ok:
            return
        n, vo_plan, neue_kunden, abw = 0, {}, {}, []
        for r in ed.to_dict("records"):
            p_ = lab_id.get(_s(r.get("Projekt")))
            if not r.get("Übernehmen") or p_ is None or not _s(r.get("Termin")).strip():
                continue
            d = pd.Timestamp(r["Datum"]).date()
            if d.weekday() >= 5:
                continue
            ids = [name_id[x] for x in _tn_liste(r.get("W&P")) if x in name_id]
            frei = [c_ for c_ in ids if (c_, d) not in weg]
            abw += [f"{id_name.get(c_)} {d:%d.%m.}" for c_ in ids if c_ not in frei]
            zeit = "Tag" if _s(r.get("Umfang")).startswith("1 Tag") else (r.get("_zeit") if r.get("_zeit") in
                                                                           ("VM", "NM") else "VM")
            db.pp_block_speichern(p_, {"woche": logic.monday(d), "tag": d.weekday(), "zeit": zeit,
                                       "thema": _s(r["Termin"]).strip(), "format": _s(r.get("Format")) or "Vor Ort",
                                       "berater": frei, "teilnehmer": _s(r.get("Teilnehmer Kunde")).strip(),
                                       "ort": _s(r.get("Ort")).strip(), "status": "offen",
                                       "uhrzeit": _uhr_txt(_uhr_spanne(r.get("Uhrzeit")))}, ss.user)
            n += 1
            for t_ in _tn_liste(r.get("Teilnehmer Kunde")):
                neue_kunden.setdefault(p_, set()).add(t_)
            if vo and (_s(r.get("Format")) or "Vor Ort") == "Vor Ort":
                for c_ in frei:
                    vo_plan.setdefault(p_, {})[(c_, d)] = True
        for p_, namen_ in neue_kunden.items():  # neue Kunden-Teilnehmer ins Projektteam Kunde übernehmen
            kt = db.pp_kunden_team(p_)
            da = {_s(x).strip().lower() for x in kt.get("name", [])}
            rows = [{"name": _s(a), "funktion": _s(b), "email": _s(c)} for a, b, c in
                    zip(kt.get("name", []), kt.get("funktion", []), kt.get("email", []))]
            rows += [{"name": x} for x in sorted(namen_) if x.lower() not in da]
            db.save_pp_kunden_team(p_, rows)
        gesetzt, konflikt = 0, 0
        for p_, plan in vo_plan.items():
            res = db.set_projekt_vorort(p_, plan, False, ss.user)
            gesetzt += res.get("gesetzt", 0)
            konflikt += len(res.get("konflikt", []))
        ss["pp_msg"] = (f"✓ {n} Workshops übernommen"
                        + (f", {gesetzt} Vor-Ort-Tage eingetragen" if gesetzt else "")
                        + (f" · {konflikt} Tage waren schon belegt, bitte in Schritt 2 prüfen" if konflikt else "")
                        + (f" · abwesend, nicht eingeteilt: {', '.join(abw)}" if abw else ""))
        ss[f"ws_up_n_{pid}"] = n_up + 1
        ss.pop(f"ws_df_{pid}", None)
        ss[f"pp_ver_{pid}"] = ver + 1
        st.rerun(scope="fragment")


def _pp_termin_neu(pid: int, team: list, namen: dict, wer_opt: list, wer_id: dict, kunden_namen: list,
                   ver: int) -> None:
    """Neuen Termin in einem kurzen Formular anlegen: Datum, Uhrzeit, Titel, Umfang, Format, Teilnehmer."""
    ss = st.session_state
    with st.form(f"pp_neu_{pid}_{ver}", border=True):
        st.markdown("<div class='pp-fh'>Neuer Termin</div>", unsafe_allow_html=True)
        a = st.columns([1.15, 0.8, 0.8, 1.1, 1.2])
        d = a[0].date_input("Datum", value=None, format="DD.MM.YYYY", key=f"pn_d_{pid}_{ver}")
        von = a[1].time_input("Von", value=None, step=1800, key=f"pn_v_{pid}_{ver}", help="Optional, für Outlook")
        bis = a[2].time_input("Bis", value=None, step=1800, key=f"pn_b_{pid}_{ver}")
        umf = a[3].segmented_control("Umfang", PP_UMFANG, default=PP_UMFANG[0], key=f"pn_u_{pid}_{ver}",
                                     width="stretch")
        fmt = a[4].selectbox("Format", db.PP_FORMATE, key=f"pn_f_{pid}_{ver}")
        b = st.columns([2.2, 1.5, 1.7, 1.0])
        thema = b[0].text_input("Termin", placeholder="z. B. Workshop Montagestruktur", key=f"pn_t_{pid}_{ver}")
        wer = b[1].multiselect("W&P", wer_opt, placeholder="leer = ganzes Team", key=f"pn_w_{pid}_{ver}")
        tn = b[2].multiselect("Teilnehmer Kunde", kunden_namen, accept_new_options=True,
                              placeholder="wählen oder Namen tippen", key=f"pn_k_{pid}_{ver}")
        ort = b[3].text_input("Ort", placeholder="optional", key=f"pn_o_{pid}_{ver}")
        ok = st.form_submit_button("Termin anlegen", type="primary", icon=":material/add:")
    if not ok:
        return
    fehler = []
    if d is None:
        fehler.append("Datum fehlt")
    elif d.weekday() >= 5:
        fehler.append(f"{d:%d.%m.} ist ein Wochenende")
    elif logic.feiertag_name(d):
        fehler.append(f"{d:%d.%m.} ist Feiertag ({logic.feiertag_name(d)})")
    if not _s(thema).strip():
        fehler.append("Titel des Termins fehlt")
    if (von is None) != (bis is None) or (von is not None and bis is not None and bis <= von):
        fehler.append("Uhrzeit: Von und Bis beide angeben, Bis nach Von")
    if fehler:
        st.error(" · ".join(fehler))
        return
    spanne = (von.hour + von.minute / 60, bis.hour + bis.minute / 60) if von is not None else None
    w = logic.monday(d)
    if umf == PP_UMFANG[1] or (spanne and spanne[1] - spanne[0] > 4.5):
        zeit = "Tag"
    elif spanne:
        zeit = "VM" if spanne[0] < 12 else "NM"
    else:  # ohne Uhrzeit: freie Tageshälfte nehmen
        da = db.pp_bloecke(pid, w, w)
        vm_belegt = len(da) and ((da["tag"] == d.weekday()) & (da["zeit"] == "VM")
                                 & da["status"].isin(["offen", "erledigt"])).any()
        zeit = "NM" if vm_belegt else "VM"
    e = db.entries(d, d)
    weg = {int(c_): a_ for c_, a_ in zip(e.get("consultant_id", []), e.get("art", [])) if a_ in logic.ABWESEND_ARTEN}
    ids = _wer_ids(wer, wer_id)
    raus = [c_ for c_ in ids if c_ in weg]
    ids = [c_ for c_ in ids if c_ not in weg]
    tn_l = _tn_liste(tn)
    db.pp_block_speichern(pid, {"woche": w, "tag": d.weekday(), "zeit": zeit, "thema": _s(thema).strip(),
                                "format": fmt or "Vor Ort", "berater": ids, "teilnehmer": ", ".join(tn_l),
                                "ort": _s(ort).strip(), "status": "offen", "uhrzeit": _uhr_txt(spanne)}, ss.user)
    bekannt = {x.lower() for x in kunden_namen}
    neu_k = [x for x in tn_l if x.lower() not in bekannt]
    if neu_k:  # neue Namen ins Projektteam Kunde übernehmen
        kt = db.pp_kunden_team(pid)
        rows = [{"name": _s(a_), "funktion": _s(b_), "email": _s(c_)} for a_, b_, c_ in
                zip(kt.get("name", []), kt.get("funktion", []), kt.get("email", []))]
        db.save_pp_kunden_team(pid, rows + [{"name": x} for x in neu_k])
    ss["pp_msg"] = (f"✓ {logic.WOTAG[d.weekday()]} {d:%d.%m.}: {_s(thema).strip()} angelegt"
                    + (f" · {', '.join(namen.get(c_, str(c_)) for c_ in raus)} abwesend, nicht eingeteilt"
                       if raus else ""))
    ss[f"pp_ver_{pid}"] = ver + 1
    st.rerun(scope="fragment")


def _pp_termine_liste(pid: int, wer_opt: list, wer_id: dict, namen: dict, kunden_namen: list, ver: int) -> None:
    """Alle Termine des Projekts (Kundenthemen mit Tag) über die ganze Laufzeit in einer Tabelle: anpassen, verschieben,
    abhaken, löschen. Ein geändertes Datum verschiebt den Termin in seine neue Woche."""
    ss = st.session_state
    alle = db.pp_bloecke(pid, dt.date(2000, 1, 3), dt.date(2100, 1, 4))
    alle = alle[alle["tag"].notna() & alle["status"].isin(["offen", "erledigt"])] if len(alle) else alle
    n_k = sum(1 for w_, t_ in zip(alle.get("woche", []), alle.get("tag", []))
              if w_ + dt.timedelta(days=int(t_)) >= heute())
    with st.container():
        k1, k2 = st.columns([4, 1.2], vertical_alignment="bottom")
        k1.markdown(f"<div class='ppsek' style='margin-bottom:0'>Alle Termine <span class='pp-n'>{n_k} kommend · "
                    f"{len(alle)} gesamt</span></div>", unsafe_allow_html=True)
        nur_k = k2.toggle("Nur kommende", value=True, key=f"tl_k_{pid}")
        zeilen = []
        for b in (alle.itertuples() if len(alle) else []):
            d = b.woche + dt.timedelta(days=int(b.tag))
            if nur_k and d < heute():
                continue
            zeilen.append({"Datum": d, "Uhrzeit": _s(getattr(b, "uhrzeit", "")), "Termin": _s(b.thema),
                           "Umfang": PP_UMFANG[1] if _s(b.zeit) == "Tag" else PP_UMFANG[0],
                           "Format": _s(b.format) or "Vor Ort",
                           "W&P": [namen[c_] for c_ in db.berater_ids(b) if c_ in namen],
                           "Teilnehmer Kunde": _tn_liste(b.teilnehmer), "Ort": _s(b.ort),
                           "Erledigt": b.status == "erledigt", "_id": int(b.id), "_zeit": _s(b.zeit)})
        zeilen.sort(key=lambda z: (z["Datum"], z["_zeit"] != "VM"))
        df = pd.DataFrame(zeilen, columns=["Datum", "Uhrzeit", "Termin", "Umfang", "Format", "W&P", "Teilnehmer Kunde",
                                           "Ort", "Erledigt", "_id", "_zeit"])
        df["Datum"] = pd.to_datetime(df["Datum"])
        for sp_ in ("Uhrzeit", "Termin", "Ort"):
            df[sp_] = df[sp_].fillna("").astype("string")
        df["Erledigt"] = df["Erledigt"].fillna(False).astype(bool)
        with st.form(f"tl_form_{pid}_{ver}_{nur_k}", border=False):
            ed = st.data_editor(
                df, num_rows="dynamic", hide_index=True, width="stretch", key=f"tl_ed_{pid}_{ver}_{nur_k}",
                height="content", row_height=38,
                column_order=["Datum", "Uhrzeit", "Termin", "Umfang", "Format", "W&P", "Teilnehmer Kunde", "Ort",
                              "Erledigt"],
                column_config={
                    "Datum": st.column_config.DateColumn(format="DD.MM.YYYY", width=105, required=True,
                                                         help="Datum ändern verschiebt den Termin in die neue Woche"),
                    "Uhrzeit": st.column_config.TextColumn(width=100, help="z. B. 09:00–12:00, für Outlook. Leer = "
                                                                          "Standardzeit des Halbtags"),
                    "Termin": st.column_config.TextColumn(width=240, required=True, default=""),
                    "Umfang": st.column_config.SelectboxColumn(options=PP_UMFANG, default=PP_UMFANG[0],
                                                               required=True, width=75),
                    "Format": st.column_config.SelectboxColumn(options=db.PP_FORMATE, default="Vor Ort",
                                                               required=True, width=95),
                    "W&P": st.column_config.MultiselectColumn(options=wer_opt, width=130,
                                                              help="Leer = ganzes Projektteam"),
                    "Teilnehmer Kunde": st.column_config.MultiselectColumn(options=kunden_namen,
                                                                           accept_new_options=True, width=140),
                    "Ort": st.column_config.TextColumn(width=80, default=""),
                    "Erledigt": st.column_config.CheckboxColumn("✓", width=40, default=False, help="Erledigt")})
            ok = st.form_submit_button("Änderungen speichern", type="primary")
        st.caption("Zelle anklicken und ändern, dann speichern. Datum ändern verschiebt den Termin in die neue Woche. "
                   "Zeile markieren und löschen = Termin entfällt.")
    if not ok:
        return
    alt = {int(b.id): b for b in (alle.itertuples() if len(alle) else [])}
    gesehen, n_neu, n_geaendert, n_skip = set(), 0, 0, 0
    for r in ed.to_dict("records"):
        thema = _s(r.get("Termin")).strip()
        d = r.get("Datum")
        if not thema or d is None or pd.isna(d):
            continue
        d = pd.Timestamp(d).date()
        bid = r.get("_id")
        bid = int(bid) if bid is not None and pd.notna(bid) else None
        if bid is not None:
            gesehen.add(bid)
        if d.weekday() >= 5:
            n_skip += 1
            continue
        uhr = _uhr_txt(_uhr_spanne(r.get("Uhrzeit")))
        if _s(r.get("Umfang")).startswith("1 Tag"):
            zeit = "Tag"
        elif _uhr_spanne(uhr):
            zeit = "VM" if _uhr_spanne(uhr)[0] < 12 else "NM"
        else:
            zeit = _s(r.get("_zeit")) if _s(r.get("_zeit")) in ("VM", "NM") else "VM"
        daten = {"woche": logic.monday(d), "tag": d.weekday(), "zeit": zeit, "thema": thema,
                 "format": _s(r.get("Format")) or "Vor Ort", "berater": _wer_ids(r.get("W&P"), wer_id),
                 "teilnehmer": ", ".join(_tn_liste(r.get("Teilnehmer Kunde"))), "ort": _s(r.get("Ort")).strip(),
                 "status": "erledigt" if bool(r.get("Erledigt")) and pd.notna(r.get("Erledigt")) else "offen",
                 "uhrzeit": uhr}
        if bid is None:
            db.pp_block_speichern(pid, daten, ss.user)
            n_neu += 1
            continue
        b = alt.get(bid)
        vorher = (b.woche, int(b.tag), _s(b.zeit), _s(b.thema), _s(b.format), db.berater_ids(b), _s(b.teilnehmer),
                  _s(b.ort), b.status, _s(getattr(b, "uhrzeit", ""))) if b is not None else None
        nachher = (daten["woche"], daten["tag"], zeit, thema, daten["format"], daten["berater"], daten["teilnehmer"],
                   daten["ort"], daten["status"], uhr)
        if vorher != nachher:
            db.pp_block_speichern(pid, daten, ss.user, bid)
            n_geaendert += 1
    sichtbar = {z["_id"] for z in zeilen}
    entfallen = [bid for bid in sichtbar - gesehen]
    for bid in entfallen:
        db.pp_block_status(bid, "entfällt")
    ss["pp_msg"] = "✓ Termine gespeichert: " + (", ".join(x for x in (
        f"{n_geaendert} geändert" if n_geaendert else "", f"{n_neu} neu" if n_neu else "",
        f"{len(entfallen)} entfallen" if entfallen else "", f"{n_skip} am Wochenende nicht gespeichert"
        if n_skip else "") if x) or "keine Änderung")
    if not (n_neu or n_geaendert or entfallen):
        ss["pp_msg"] = "Keine Änderung an den Terminen."
    ss[f"pp_ver_{pid}"] = ver + 1
    st.rerun(scope="fragment")


def _pp_todos(pid: int, wer_opt: list, wer_id: dict, namen: dict, ver: int) -> None:
    """Offene Punkte: eigene Aufgaben (z. B. Protokoll verschicken) plus alle Wochenthemen, die bis zu ihrem Termin
    (ohne Termin: Freitag der Woche) nicht abgehakt wurden. Sortiert nach Fälligkeit, Überfälliges rot oben."""
    ss = st.session_state
    heute_ = heute()
    td = db.pp_todos(pid)
    bl = db.pp_bloecke(pid, dt.date(2000, 1, 3), heute_ + dt.timedelta(weeks=1))
    ueber = [b for b in (bl.itertuples() if len(bl) else []) if b.status == "offen" and _faellig(b.woche, b.tag) < heute_]
    offen_td = td[td["erledigt"] == 0] if len(td) else td
    n_rot = len(ueber) + sum(1 for f_ in offen_td.get("faellig", []) if isinstance(f_, dt.date) and f_ < heute_)
    st.markdown(f"<div class='ppsek' style='margin-top:.4rem'>Offene Punkte <span style='color:#888;"
                f"font-weight:400;font-size:.85rem'>· {len(ueber) + len(offen_td)} offen"
                + (f", <b style='color:{WP['alert']}'>{n_rot} überfällig</b>" if n_rot else "")
                + " · nur für uns, nicht in Präsentation und Outlook</span></div>", unsafe_allow_html=True)
    alle = st.toggle("Erledigte zeigen", key=f"pp_td_alle_{pid}")
    sicht = td if alle or not len(td) else td[td["erledigt"] == 0]
    rest = td.iloc[0:0] if alle or not len(td) else td[td["erledigt"] != 0]
    zeilen = []
    for b in ueber:
        f_ = _faellig(b.woche, b.tag)
        zeilen.append({"Erledigt": False, "Fällig": f"🔴 {f_:%d.%m.}", "Aufgabe": _s(b.thema),
                       "Wer": [namen[c_] for c_ in db.berater_ids(b) if c_ in namen], "Bis": f_,
                       "Herkunft": f"Thema KW {b.woche.isocalendar().week:02d}", "_bid": int(b.id), "_tid": None})
    for r in (sicht.itertuples() if len(sicht) else []):
        f_ = r.faellig if isinstance(r.faellig, dt.date) else None
        rot = f_ is not None and f_ < heute_ and not r.erledigt
        zeilen.append({"Erledigt": bool(r.erledigt), "Fällig": (f"🔴 {f_:%d.%m.}" if rot else f"{f_:%d.%m.}")
                       if f_ else "", "Aufgabe": _s(r.aufgabe),
                       "Wer": [namen[c_] for c_ in db.berater_ids({"berater": r.berater}) if c_ in namen], "Bis": f_,
                       "Herkunft": "offener Punkt", "_bid": None, "_tid": int(r.id)})
    zeilen.sort(key=lambda z: (z["Erledigt"], z["Bis"] or dt.date(2100, 1, 1)))
    df = pd.DataFrame(zeilen, columns=["Erledigt", "Fällig", "Aufgabe", "Wer", "Bis", "Herkunft", "_bid", "_tid"])
    df["Erledigt"] = df["Erledigt"].astype(bool)
    for sp_ in ("Fällig", "Aufgabe", "Herkunft"):
        df[sp_] = df[sp_].fillna("").astype("string")
    df["Bis"] = pd.to_datetime(df["Bis"], errors="coerce")
    with st.form(f"pp_td_form_{pid}_{ver}_{alle}", border=False):
        ed = st.data_editor(
            df, num_rows="dynamic", hide_index=True, width="stretch", key=f"pp_td_{pid}_{ver}_{alle}",
            height="content", row_height=38,
            column_order=["Erledigt", "Fällig", "Aufgabe", "Wer", "Bis", "Herkunft"],
            column_config={
                "Erledigt": st.column_config.CheckboxColumn(" ", width=40, default=False),
                "Fällig": st.column_config.TextColumn(disabled=True, width=80, help="🔴 = überfällig"),
                "Aufgabe": st.column_config.TextColumn(width="large", required=True,
                                                       help="z. B. Protokoll verschicken"),
                "Wer": st.column_config.MultiselectColumn(options=wer_opt, width="medium"),
                "Bis": st.column_config.DateColumn(format="DD.MM.YYYY", width="small",
                                                   help="Deadline; bei Themen aus der Woche ihr Termin"),
                "Herkunft": st.column_config.TextColumn(disabled=True, width="small")})
        ok = st.form_submit_button("Offene Punkte speichern", type="primary")
    if ok:
        rows, erl_bl = [], []
        for r in ed.to_dict("records"):
            if not _s(r.get("Aufgabe")).strip():
                continue
            erl = bool(r.get("Erledigt")) if pd.notna(r.get("Erledigt")) else False
            bid = r.get("_bid")
            if bid is not None and pd.notna(bid):  # Wochenthema: abhaken setzt es in seiner Woche auf erledigt
                if erl:
                    erl_bl.append(int(bid))
                continue
            rows.append({"aufgabe": _s(r["Aufgabe"]).strip(), "berater": ",".join(
                str(c_) for c_ in _wer_ids(r.get("Wer"), wer_id)) or None,
                "faellig": _plausibel(r.get("Bis")), "erledigt": erl})
        for r in (rest.itertuples() if len(rest) else []):  # ausgeblendete erledigte unverändert behalten
            rows.append({"aufgabe": _s(r.aufgabe), "berater": _s(r.berater) or None,
                         "faellig": r.faellig if isinstance(r.faellig, dt.date) else None, "erledigt": True,
                         "updated_by": _s(r.updated_by), "updated_at": _s(r.updated_at)})
        db.save_pp_todos(pid, rows, ss.user)
        for bid in erl_bl:
            db.pp_block_status(bid, "erledigt")
        n_off = sum(1 for r in rows if not r["erledigt"])
        ss["pp_msg"] = (f"✓ Offene Punkte gespeichert: {n_off} eigene offen"
                        + (f", {len(erl_bl)} Wochenthemen erledigt" if erl_bl else ""))
        ss[f"pp_ver_{pid}"] = ver + 1
        st.rerun(scope="fragment")
    st.caption("Eigene Punkte: neue Zeile, Aufgabe, Wer, Deadline. Nicht erledigte Wochenthemen kommen automatisch "
               "dazu. Abhaken und speichern, dann verschwinden sie.")


def _faellig(w: dt.date, tag) -> dt.date:
    """Fälligkeit eines Wochenthemas: sein Termin, ohne Termin der Freitag der Woche."""
    return w + dt.timedelta(days=int(tag) if tag is not None and not pd.isna(tag) else 4)


def _tn_liste(wert) -> list:
    """Teilnehmer Kunde: gespeichert als „A, B“, in der Tabelle als Liste."""
    if wert is None or (isinstance(wert, float) and pd.isna(wert)):
        return []
    if isinstance(wert, str):
        return [x.strip() for x in wert.split(",") if x.strip()]
    return [_s(x).strip() for x in list(wert) if _s(x).strip()]


def _vo_leiste(w: dt.date, team: list, kz: dict, vor_ort, abw: dict | None = None, ist_weg=None) -> str:
    """Leiste über der Themen-Tabelle: wer an welchem Tag vor Ort ist, darunter wer abwesend ist (aus der Planung)."""
    zellen = ""
    for i in range(5):
        d = w + dt.timedelta(days=i)
        wer = [kz.get(c_, "?") for c_ in team if vor_ort(c_, d) and not (ist_weg and ist_weg(c_, d))]
        inhalt = ("".join(f"<b>{html.escape(k)}</b>" for k in wer) if wer
                  else "<i>Feiertag</i>" if logic.feiertag_name(d) else "")
        zellen += (f"<div class='{'an' if wer else ''}'><span>{PP_TAGE[i]} {d:%d.%m.}</span>{inhalt}</div>")
    html_ = f"<div class='ppvl'><em>Vor Ort</em>{zellen}</div>"
    tage = [w + dt.timedelta(days=i) for i in range(5)]
    if abw and any(abw.get(d) for d in tage):
        z2 = ""
        for d in tage:
            inh = " · ".join(f"{a} {', '.join(n)}" for a, n in (abw.get(d) or {}).items())
            z2 += (f"<div class='ab' title='{html.escape(inh)}'>{html.escape(inh)}</div>" if inh else "<div></div>")
        html_ += f"<div class='ppvl'><em>Abwesend</em>{z2}</div>"
    return html_


def _tag_lab(w: dt.date, i: int) -> str:
    """Tag in der Wochentabelle: „Mo 23.11.“"""
    return f"{PP_TAGE[i]} {w + dt.timedelta(days=i):%d.%m.}"


def _pp_zeiten(rows: list) -> None:
    """Vormittag/Nachmittag automatisch: je Tag und Person erster Halbtag VM, zweiter NM; 1 Tag = ganzer Tag."""
    zahl = {}
    for r in rows:
        if r["tag"] is None:
            r["zeit"] = "VM"
        elif r["zeit"] == "Tag":
            continue
        else:
            k = r["tag"]  # Halbtage eines Tages untereinander: erster Vormittag, zweiter Nachmittag
            r["zeit"] = "VM" if zahl.get(k, 0) % 2 == 0 else "NM"
            zahl[k] = zahl.get(k, 0) + 1


@st.fragment
def _pp_wochen(pid: int, m: pd.DataFrame, phasen: pd.DataFrame, meil: pd.DataFrame, n: int = 4,
               ansicht: str = "woche") -> None:
    ss = st.session_state
    st.markdown(_pp_css(), unsafe_allow_html=True)
    if ss.get("pp_msg"):
        st.toast(ss.pop("pp_msg"))
    ver = ss.setdefault(f"pp_ver_{pid}", 0)  # Tabellen nach dem Speichern frisch aufbauen
    k = f"pp_start_{pid}"
    if ansicht in ("vorort", "woche", "vorschau"):  # Wochen blättern nur, wo es um Wochen geht
        c = st.columns([0.7, 0.6, 0.7, 4], vertical_alignment="center")
        if c[0].button("◀ Woche", key=f"pp_prev_{pid}", width="stretch"):
            ss[k] -= dt.timedelta(weeks=1)
        if c[1].button("Heute", key=f"pp_now_{pid}", width="stretch"):
            ss[k] = logic.monday(heute())
        if c[2].button("Woche ▶", key=f"pp_next_{pid}", width="stretch"):
            ss[k] += dt.timedelta(weeks=1)
        s_ = ss[k]
        c[3].markdown(f"<div class='pp-intro' style='margin:0'>KW {s_.isocalendar().week:02d} bis "
                      f"KW {(s_ + dt.timedelta(weeks=n - 1)).isocalendar().week:02d} · "
                      f"{s_:%d.%m.} bis {s_ + dt.timedelta(weeks=n - 1, days=4):%d.%m.%Y}</div>",
                      unsafe_allow_html=True)
    start = ss[k]
    wochen = [start + dt.timedelta(weeks=i) for i in range(n)]
    ende = wochen[-1] + dt.timedelta(days=4)
    bl = db.pp_bloecke(pid, wochen[0], wochen[-1])
    team = [int(x) for x in m["cid"]]
    kz = dict(zip(m["cid"], [_s(x) for x in m.get("kz", m["name"])]))
    namen = dict(zip(m["cid"], m["anzeige"]))
    e = db.entries(wochen[0], ende)
    projn = db.projects().set_index("id")
    belegt = {}
    for c_, t, a, pp in zip(e.get("consultant_id", []), e.get("tag", []), e.get("art", []), e.get("project_id", [])):
        if int(c_) in kz:
            belegt.setdefault((int(c_), t), []).append((a, None if pd.isna(pp) else int(pp)))

    def vor_ort(c_, d) -> bool:
        return any(a == "On-Site" and p_ == pid for a, p_ in belegt.get((c_, d), []))

    logo_k = {}

    def zelle(c_, d) -> str:
        """Belegung eines Tages als HTML: vor Ort hier, anderes Projekt (kleines Logo + Projektname), Abwesenheit."""
        if logic.feiertag_name(d):
            return f"<td class='ft'>{html.escape(logic.feiertag_name(d))}</td>"
        if vor_ort(c_, d):
            return "<td class='hier'>vor Ort</td>"
        fremd = [x for x in belegt.get((c_, d), []) if x[1] != pid]
        if not fremd:
            return "<td class='frei'></td>"
        a, p_ = fremd[0]
        if p_ is not None and p_ in projn.index:
            kd, pn = _s(projn.at[p_, "kunde"]), _s(projn.at[p_, "name"])
            if p_ not in logo_k:
                logo_k[p_] = logo(kd, projn.at[p_, "domain"], projn.at[p_, "logo"])
            return (f"<td title='{html.escape(kd)} · {html.escape(pn)}'><img src='{logo_k[p_]}'>"
                    f"<span>{html.escape(pn or kd)}</span></td>")
        return f"<td class='abw'>{html.escape(a)}</td>"

    # ---------------- 1. Vor Ort: je KW Häkchen je Berater und Tag
    if (ss.get("pp_konflikt") or {}).get("pid") == pid:
        _vo_konflikt_dialog(pid, namen, projn)
    if ansicht == "vorort":
        st.markdown("<div class='pp-intro'>Wer ist wann beim Kunden. Links Haken setzen, rechts siehst du, was an "
                    "dem Tag sonst geplant ist. Oben das Budget je Person.</div>", unsafe_allow_html=True)
        st.markdown("""<style>
.vob{width:100%;border-collapse:collapse;table-layout:fixed;font-size:.74rem;margin-top:1px}
.vob th{height:36px;font-weight:600;color:#000055;text-align:left;padding:0 8px;border-bottom:1px solid #E6E8EF;
  background:#F7F8FA;box-sizing:border-box}
.vob td{height:36px;padding:0 8px;border-bottom:1px solid #EEF0F4;box-sizing:border-box;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis;color:#000055}
.vob td img{width:15px;height:15px;object-fit:contain;vertical-align:-3px;margin-right:6px;border-radius:2px}
.vob td.hier{background:#000055;color:#fff;font-weight:700;text-align:center;border-left:2px solid #fff}
.vob td.abw{color:#888;font-style:italic}.vob td.ft{color:#999;font-style:italic;background:#F4F4F4}
.vob td.frei{color:#ccc}
.vob td.r,.vob th.r{text-align:right}.vob td.ueber{color:#C00000;font-weight:700}.vob td.ok{color:#2E7D32}
</style>""", unsafe_allow_html=True)
        st.markdown(_pp_budget_html(pid, team, namen, wochen, vor_ort), unsafe_allow_html=True)
        eds = {}
        aus_, ein_ = db.austritte(), db.eintritte()

        def aktiv(c_, d) -> bool:
            return not ((c_ in aus_ and d > aus_[c_]) or (c_ in ein_ and d < ein_[c_]))
        with st.form(f"vo_form_{pid}_{start}_{ver}", border=False):
            for w in wochen:
                tg = [w + dt.timedelta(days=x) for x in range(5)]
                lab = [logic.WOTAG[d.weekday()] for d in tg]
                wt = [c_ for c_ in team if any(aktiv(c_, d) for d in tg)]  # nur wer in der Woche im Team ist
                df = pd.DataFrame({"Berater": [namen.get(c_, kz.get(c_, "?")) for c_ in wt]})
                cfg = {"Berater": st.column_config.TextColumn(disabled=True, width=125)}
                for d, l_ in zip(tg, lab):
                    df[l_] = pd.Series([vor_ort(c_, d) for c_ in wt], dtype=bool)
                    ft = logic.feiertag_name(d)
                    cfg[l_] = st.column_config.CheckboxColumn(
                        l_, width=50, disabled=bool(ft),
                        help=f"{d:%d.%m.}: {ft}" if ft else f"Haken = {d:%d.%m.} vor Ort für dieses Projekt")
                st.markdown(f"<div class='ppday'>KW {w.isocalendar().week:02d} · {w:%d.%m.} bis "
                            f"{w + dt.timedelta(days=4):%d.%m.}</div>", unsafe_allow_html=True)
                links, rechts = st.columns([410, 630], gap="small")
                with links:
                    eds[w] = (tg, lab, wt, st.data_editor(df, hide_index=True, width="stretch", column_config=cfg,
                                                          row_height=36, key=f"vot_{pid}_{w:%Y%m%d}_{ver}"))
                kopf = "".join(f"<th>{logic.WOTAG[d.weekday()]} {d:%d.%m.}</th>" for d in tg)
                zeilen = "".join("<tr>" + "".join(zelle(c_, d) for d in tg) + "</tr>" for c_ in wt)
                rechts.markdown(f"<table class='vob'><tr>{kopf}</tr>{zeilen}</table>", unsafe_allow_html=True)
            st.caption("Links Haken setzen = vor Ort für dieses Projekt. Rechts die aktuelle Belegung je Tag: "
                       "dunkelblau = hier vor Ort, sonst Projekt bzw. Abwesenheit. Ist ein angehakter Tag schon "
                       "belegt, fragt die App vor dem Überschreiben nach.")
            gesendet = st.form_submit_button("Vor-Ort-Planung speichern", type="primary")
        if gesendet:
            setzen, entfernen = [], []
            gesperrt = 0
            for w, (tg, lab, wt, ed) in eds.items():
                for i_, c_ in enumerate(wt):
                    for d, l_ in zip(tg, lab):
                        if logic.feiertag_name(d):
                            continue
                        if not aktiv(c_, d):
                            gesperrt += bool(ed.iloc[i_][l_]) and not vor_ort(c_, d)
                            continue
                        neu, alt = bool(ed.iloc[i_][l_]), vor_ort(c_, d)
                        if neu and not alt:
                            setzen.append((c_, d))
                        elif alt and not neu:
                            entfernen.append((c_, d))
            _vo_planen(pid, setzen, entfernen)
            if gesperrt:
                ss["pp_msg"] = (ss.get("pp_msg", "") + f" · {gesperrt} Tage vor Eintritt oder nach Austritt "
                                                        "nicht geplant").lstrip(" ·")
            elif not (setzen or entfernen):
                ss["pp_msg"] = "Keine Änderung."
            ss[f"pp_ver_{pid}"] = ver + 1
            st.rerun(scope="fragment")

    # ---------------- 3. Themen je Woche und offene Punkte
    akt = logic.monday(heute())
    wer_opt = [namen[c_] for c_ in team]
    wer_id = {namen[c_]: c_ for c_ in team}
    kt_ = db.pp_kunden_team(pid)
    kunden_namen = [_s(x) for x in kt_.get("name", [])]
    if ansicht == "termine":
        st.markdown("<div class='pp-intro'>Alle Kundentermine und Workshops des Projekts. Neu anlegen über das "
                    "Formular, ändern direkt in der Tabelle. Jeder Termin erscheint automatisch in seiner Woche, im "
                    "PowerPoint und in Outlook.</div>", unsafe_allow_html=True)
        _pp_termin_neu(pid, team, namen, wer_opt, wer_id, kunden_namen, ver)
        _pp_termine_liste(pid, wer_opt, wer_id, namen, kunden_namen, ver)
        _pp_workshop_import(pid, ver)
    if ansicht == "punkte":
        _pp_todos(pid, wer_opt, wer_id, namen, ver)
    if ansicht != "woche" and ansicht != "vorschau":
        return

    if ansicht == "woche":
        # ---------------- 4. Themen je KW als Tabelle
        ms_je = {}
        for r in (meil.itertuples() if len(meil) else []):
            if r.datum is not None:
                ms_je.setdefault(logic.monday(r.datum), []).append(r)
        st.markdown("<div class='pp-intro'>Je Woche die Termine mit Tag und die Aufgaben „ohne Termin“ (nur hier "
                    "sichtbar, nicht im PowerPoint). Abhaken, was erledigt ist. Nicht Erledigtes landet automatisch "
                    "unter Offene Punkte.</div>", unsafe_allow_html=True)
        daten = {}
        for w in wochen:
            wb = bl[bl["woche"] == w] if len(bl) else bl
            aktiv = wb["status"].isin(["offen", "erledigt"]) if len(wb) else None
            sicht = wb[aktiv] if len(wb) else wb
            rest = wb[~aktiv] if len(wb) else wb  # verschoben, entfällt: bleibt unberührt
            daten[w] = (sicht, rest, sicht[sicht["status"] == "offen"] if len(sicht) else sicht)
        abw = _pp_abwesend(team, namen, wochen[0], ende)

        def abwesend(c_, d) -> str:
            return next((a for a, _p in belegt.get((c_, d), []) if a in logic.ABWESEND_ARTEN), "")
        abzuschliessen = [w for w in wochen if w <= akt and len(daten[w][2])]
        if abzuschliessen:  # Buttons können nicht im Formular stehen, daher gesammelt oberhalb
            bc = st.columns(len(abzuschliessen) + 2)
            for i_, w in enumerate(abzuschliessen):
                if bc[i_].button(f"✓ KW {w.isocalendar().week:02d} abschließen ({len(daten[w][2])} offen)",
                                 key=f"ppwe_{pid}_{w}", width="stretch",
                                 help="Je Thema: erledigt, in die nächste Woche oder als offener Punkt stehen lassen"):
                    _pp_abschluss(w, daten[w][2].to_dict("records"), namen)
        eds = {}
        with st.form(f"ppt_form_{pid}_{start}_{ver}", border=False):
            for w in wochen:
                sicht = daten[w][0]
                n_off = int((sicht["status"] == "offen").sum()) if len(sicht) else 0
                n_erl = int((sicht["status"] == "erledigt").sum()) if len(sicht) else 0
                fertig = w <= akt and len(sicht) > 0 and n_off == 0  # abgeschlossen: eingeklappt, Themen bleiben gespeichert
                kw_lab = (f"KW {w.isocalendar().week:02d} · {w:%d.%m.} bis {w + dt.timedelta(days=4):%d.%m.}"
                          + (" · aktuelle Woche" if w == akt else "")
                          + (f" · ✓ abgeschlossen, {n_erl} erledigt" if fertig else
                             f" · {n_off} offen, {n_erl} erledigt" if len(sicht) else " · noch keine Themen"))
                with st.expander(kw_lab, expanded=not fertig):
                    ph = next((x.name for x in (phasen.itertuples() if len(phasen) else [])
                               if (x.von is None or logic.monday(x.von) <= w) and (x.bis is None or w <= x.bis)), "")
                    ms_txt = "".join(f"<span class='ms'>◆ {html.escape(_s(x.typ))} {logic.WOTAG[x.datum.weekday()]} "
                                     f"{x.datum:%d.%m.}</span>" for x in ms_je.get(w, []))
                    if ph or ms_txt:  # KW und Datum stehen schon in der Überschrift des Bereichs
                        st.markdown(f"<div class='ppkw'>{f'<span class=ph>Phase {html.escape(ph)}</span>' if ph else ''}"
                                    f"{ms_txt}</div>", unsafe_allow_html=True)
                    st.markdown(_vo_leiste(w, team, kz, vor_ort, abw, abwesend), unsafe_allow_html=True)
                    ueber = [r for r in (sicht.itertuples() if len(sicht) else []) if r.status == "offen"
                             and _faellig(w, r.tag) < heute()]
                    if ueber:
                        st.markdown(f"<div style='color:{WP['alert']};font-size:.8rem;font-weight:600'>● {len(ueber)} nicht "
                                    f"erledigt: {html.escape(', '.join(_s(r.thema) for r in ueber))} · steht unter Offene "
                                    "Punkte</div>", unsafe_allow_html=True)
                    zeilen = []
                    for r in (sicht.itertuples() if len(sicht) else []):
                        zeilen.append({"Tag": _tag_lab(w, int(r.tag)) if r.tag is not None and pd.notna(r.tag)
                                       else "ohne Termin", "Thema": _s(r.thema),
                                       "Umfang": PP_UMFANG[1] if _s(r.zeit) == "Tag" else PP_UMFANG[0],
                                       "Format": _s(r.format) or "Vor Ort",
                                       "Wer": [namen[c_] for c_ in db.berater_ids(r) if c_ in namen],
                                       "Teilnehmer Kunde": _tn_liste(r.teilnehmer), "Ort": _s(r.ort),
                                       "Erledigt": r.status == "erledigt", "_uhr": _s(getattr(r, "uhrzeit", "")),
                                       "_herk": int(r.herkunft_id) if pd.notna(r.herkunft_id) else None})
                    df = pd.DataFrame(zeilen, columns=["Tag", "Thema", "Umfang", "Format", "Wer", "Teilnehmer Kunde", "Ort",
                                                       "Erledigt", "_herk", "_uhr"])
                    for sp_ in ("Thema", "Ort"):
                        df[sp_] = df[sp_].fillna("").astype("string")
                    df["Tag"] = df["Tag"].astype("object")
                    df["Erledigt"] = df["Erledigt"].fillna(False).astype(bool)
                    tage_lab = [_tag_lab(w, i_) for i_ in range(5)]
                    key_ = f"ppt_{pid}_{w:%Y%m%d}_{ver}"
                    eds[w] = (key_, st.data_editor(
                        df, num_rows="dynamic", hide_index=True, width="stretch", key=key_, height="content",
                        column_order=["Tag", "Thema", "Umfang", "Format", "Wer", "Teilnehmer Kunde", "Ort", "Erledigt"],
                        column_config={
                            "Tag": st.column_config.SelectboxColumn(
                                options=tage_lab + ["ohne Termin"], width=110, required=True,
                                help="Wochentag mit Datum = Termin mit Stunden. „ohne Termin“ = Aufgabe dieser Woche ohne "
                                     "Stunden, nicht in Präsentation und Outlook, fällig am Freitag"),
                            "Thema": st.column_config.TextColumn(width="medium", required=True, default=""),
                            "Umfang": st.column_config.SelectboxColumn(
                                options=PP_UMFANG, default=PP_UMFANG[0], required=True, width="small",
                                help="Vor Ort: ½ Tag = 0,5 h Vorbereitung, 3 h Thema, 0,5 h Nachbereitung, 1 Tag = 1 h, 6 h, 1 h. "
                                     "Remote und W&P intern: 4 h bzw. 8 h ohne Vor- und Nachbereitung. "
                                     "Vormittag oder Nachmittag ordnet die App selbst zu."),
                            "Format": st.column_config.SelectboxColumn(options=db.PP_FORMATE, default="Vor Ort",
                                                                       required=True, width=110),
                            "Wer": st.column_config.MultiselectColumn(
                                options=wer_opt, width="medium",
                                help="Wer von W&P dabei ist: eine, mehrere oder alle Personen. Leer = ganzes Team"),
                            "Teilnehmer Kunde": st.column_config.MultiselectColumn(
                                options=kunden_namen, accept_new_options=True, width="medium",
                                help="Aus dem Projektteam Kunde (Schritt 1) wählen oder neuen Namen tippen"),
                            "Ort": st.column_config.TextColumn(width="small", default="", help="Optional, z. B. im Werk"),
                            "Erledigt": st.column_config.CheckboxColumn(width="small", default=False,
                                                                        help="Abhaken, sobald das Thema durch ist"),
                        }))
            ok = st.form_submit_button("Alle Wochen speichern", type="primary")
        if ok:
            meldung, zu_viel, abw_hinweis = [], [], []
            for w, (key_, ed) in eds.items():
                stand = ss.get(key_) or {}
                if not (stand.get("edited_rows") or stand.get("added_rows") or stand.get("deleted_rows")):
                    continue  # Woche unverändert: nicht neu schreiben
                rest = daten[w][1]
                rows = []
                for r in ed.to_dict("records"):
                    thema = _s(r.get("Thema")).strip()
                    if not thema:
                        continue
                    tl_ = [_tag_lab(w, i_) for i_ in range(5)]
                    tag = tl_.index(r["Tag"]) if r.get("Tag") in tl_ else None
                    erl = bool(r.get("Erledigt")) if pd.notna(r.get("Erledigt")) else False
                    herk = r.get("_herk")
                    wer_ = _wer_ids(r.get("Wer"), wer_id)
                    if tag is not None:  # niemanden an einem Abwesenheitstag einplanen
                        d_ = w + dt.timedelta(days=tag)
                        weg = [c_ for c_ in wer_ if abwesend(c_, d_)]
                        for c_ in weg:
                            abw_hinweis.append(f"{namen.get(c_, c_)} {PP_TAGE[tag]} {d_:%d.%m.} ({abwesend(c_, d_)})")
                        wer_ = [c_ for c_ in wer_ if c_ not in weg]
                        if weg and not wer_:
                            abw_hinweis[-1] += f": „{thema}“ ohne Person gespeichert"
                    rows.append({"tag": tag, "zeit": "Tag" if _s(r.get("Umfang")).startswith("1 Tag") else "halb",
                                 "thema": thema, "format": _s(r.get("Format")) or "Vor Ort",
                                 "berater": wer_,
                                 "teilnehmer": ", ".join(_tn_liste(r.get("Teilnehmer Kunde"))),
                                 "ort": _s(r.get("Ort")).strip(), "status": "erledigt" if erl else "offen",
                                 "uhrzeit": _s(r.get("_uhr")) if r.get("_uhr") is not None and pd.notna(r.get("_uhr"))
                                 else "",
                                 "herkunft_id": int(herk) if herk is not None and pd.notna(herk) else None})
                _pp_zeiten(rows)
                for r in (rest.itertuples() if len(rest) else []):  # verschoben, entfällt: unverändert
                    rows.append({"tag": None if r.tag is None or pd.isna(r.tag) else int(r.tag), "zeit": _s(r.zeit),
                                 "thema": _s(r.thema), "format": _s(r.format),
                                 "berater": db.berater_ids(r),
                                 "teilnehmer": _s(r.teilnehmer), "ort": _s(r.ort), "status": r.status,
                                 "uhrzeit": _s(getattr(r, "uhrzeit", "")),
                                 "herkunft_id": int(r.herkunft_id) if pd.notna(r.herkunft_id) else None})
                db.save_pp_woche(pid, w, rows, [], ss.user)
                h = {}
                for r in rows:
                    if r["tag"] is not None and r["status"] in ("offen", "erledigt"):
                        for c_ in r["berater"] or team:  # leer = ganzes Team
                            k_ = (c_, r["tag"])
                            h[k_] = h.get(k_, 0) + (8 if r["zeit"] == "Tag" else 4)
                zu_viel += [f"{namen.get(c_, c_)} KW {w.isocalendar().week:02d} {PP_TAGE[t]} {v} h"
                            for (c_, t), v in h.items() if v > 8]
                meldung.append(f"KW {w.isocalendar().week:02d}")
            ss["pp_msg"] = ((f"✓ Gespeichert: {', '.join(meldung)}" if meldung else "Keine Änderung.")
                            + (f" · ⚠ mehr als 8 h: {', '.join(zu_viel)}" if zu_viel else "")
                            + (f" · ⚠ abwesend, nicht eingeteilt: {'; '.join(abw_hinweis)}" if abw_hinweis else ""))
            ss[f"pp_ver_{pid}"] = ver + 1
            st.rerun(scope="fragment")
        st.caption("Je Zeile ein Thema: Tag wählen, Thema eintippen, alle Wochen einmal speichern. Was bis zum Termin "
                   "(ohne Termin: bis Freitag) nicht abgehakt ist, erscheint automatisch rot oben unter Offene Punkte.")

    # ---------------- 4. Wochenvorschau (nur Ansicht, einklappbar)
    orte = {}
    for b in (bl.itertuples() if len(bl) else []):
        if _s(b.ort) and b.tag is not None and pd.notna(b.tag):
            orte.setdefault(b.woche + dt.timedelta(days=int(b.tag)), []).append(_s(b.ort))
    if ansicht == "vorschau":
        st.markdown(wochen_html(wochen, bl, _pp_vorort_tage(pid, wochen[0], ende), orte), unsafe_allow_html=True)
        st.caption("Vorschau wie im PowerPoint. Dunkelblau = vor Ort, hellblau = remote, grau = W&P intern, "
                   "roter Balken = W&P vor Ort, ✓ = erledigt, blass mit ↪ = weitergeschoben (nur hier sichtbar, "
                   "nicht im PowerPoint).")


@st.dialog("Woche abschließen", width="large")
def _pp_abschluss(w: dt.date, bloecke: list, namen: dict) -> None:
    st.caption(f"KW {w.isocalendar().week:02d}: Je Thema entscheiden. **Erledigt** wird abgehakt. **Nächste KW** "
               "legt das Thema auf den gleichen Wochentag der Folgewoche, die Woche behält es als Historie. **Offener Punkt** "
               "lässt es offen: es steht dann rot unter Offene Punkte, bis es abgehakt ist.")
    wahl = {}
    for b in bloecke:
        tg = logic.WOTAG[int(b["tag"])] if b.get("tag") is not None and not pd.isna(b.get("tag")) else ""
        wer = ", ".join(namen.get(c_, "") for c_ in db.berater_ids(b)) or "Team"
        c1, c2 = st.columns([2, 1.6], vertical_alignment="center")
        c1.markdown(f"**{html.escape(_s(b['thema']))}**<br><span style='color:#888;font-size:.8rem'>{tg}"
                    f"{' · ' + html.escape(wer) if wer else ''}</span>", unsafe_allow_html=True)
        wahl[int(b["id"])] = c2.segmented_control("Status", ["Erledigt", "Nächste KW", "Offener Punkt"], default="Erledigt",
                                                  key=f"ppab_{b['id']}", label_visibility="collapsed") or "Erledigt"
    if st.button("Abschließen", type="primary", width="stretch", key=f"ppab_ok_{w}"):
        n = {"Erledigt": 0, "Nächste KW": 0, "Offener Punkt": 0}
        for bid, v in wahl.items():
            n[v] += 1
            if v == "Nächste KW":
                db.pp_block_weiter(bid, st.session_state.user)
            elif v == "Offener Punkt":
                pass  # bleibt offen und steht damit unter Offene Punkte
            else:
                db.pp_block_status(bid, "erledigt")
        st.session_state["pp_msg"] = (f"✓ KW {w.isocalendar().week:02d} abgeschlossen: {n['Erledigt']} erledigt, "
                                      f"{n['Nächste KW']} in die nächste Woche, {n['Offener Punkt']} als offener Punkt")
        st.rerun()


@st.dialog("Thema planen")
def _pp_dialog(pid: int, woche, tag, block: dict | None, team: list, namen: dict, wochen: list) -> None:
    ss = st.session_state
    b = block or {}
    bid = b.get("id") if block and b.get("tag") is not None and not pd.isna(b.get("tag")) and woche is not None else None
    if block and woche is None:  # aus dem Themenspeicher: dieselbe Zeile wird eingeplant
        bid = b.get("id")
    sfx = f"{bid or 'neu'}_{woche}_{tag}"
    thema = st.text_input("Thema", value=_s(b.get("thema")), key=f"ppd_thema_{sfx}", placeholder="z. B. Werksaudit")
    tage = [w + dt.timedelta(days=i) for w in wochen for i in range(5)]
    vorg = (woche + dt.timedelta(days=int(tag))) if woche is not None and tag is not None else None
    tag_d = st.selectbox("Tag", tage, index=tage.index(vorg) if vorg in tage else 0, key=f"ppd_tag_{sfx}",
                         format_func=lambda d: f"{logic.WOTAG[d.weekday()]} {d:%d.%m.%Y} · KW {d.isocalendar().week:02d}")
    c1, c2 = st.columns(2)
    zeit = c1.segmented_control("Zeit", list(PP_ZEIT_LABEL), default=_s(b.get("zeit")) or "VM", key=f"ppd_zeit_{sfx}",
                                format_func=lambda z: PP_ZEIT_LABEL[z]) or "VM"
    fmt = c2.segmented_control("Format", db.PP_FORMATE, default=_s(b.get("format")) or "Vor Ort", key=f"ppd_fmt_{sfx}") \
        or "Vor Ort"
    st.caption("Vor Ort: Halbtag = 0,5 h Vorbereitung, 3 h Thema, 0,5 h Nachbereitung, ganzer Tag = 1 h, 6 h, 1 h · "
               "Remote und intern: 4 h bzw. 8 h")
    cid0 = int(b["consultant_id"]) if b.get("consultant_id") is not None and not pd.isna(b.get("consultant_id")) else None
    wer = st.pills("Verantwortlich W&P", team, default=cid0 if cid0 in team else None, key=f"ppd_wer_{sfx}",
                   format_func=lambda c: namen.get(c, c))
    c3, c4 = st.columns([1.4, 1])
    tn = c3.text_input("Teilnehmer Kunde", value=_s(b.get("teilnehmer")), key=f"ppd_tn_{sfx}", placeholder="z. B. GF, Controlling")
    ort = c4.text_input("Ort (optional)", value=_s(b.get("ort")), key=f"ppd_ort_{sfx}", placeholder="z. B. im Werk")
    erl = st.toggle("Erledigt", value=b.get("status") == "erledigt", key=f"ppd_erl_{sfx}")
    s1, s2 = st.columns([1, 1])
    if s1.button("Speichern", type="primary", width="stretch", disabled=not thema.strip(), key=f"ppd_ok_{sfx}"):
        db.pp_block_speichern(pid, {"woche": logic.monday(tag_d), "tag": tag_d.weekday(), "zeit": zeit,
                                    "thema": thema.strip(), "format": fmt, "consultant_id": wer,
                                    "teilnehmer": tn.strip(), "ort": ort.strip(),
                                    "status": "erledigt" if erl else "offen"}, ss.user, bid)
        # Hinweis bei mehr als 8 h je Person und Tag (Halbtag 4 h, Tag 8 h inkl. Vor- und Nachbereitung)
        if wer:
            x = db.pp_bloecke(pid, logic.monday(tag_d), logic.monday(tag_d))
            x = x[(x["tag"] == tag_d.weekday()) & (x["consultant_id"] == wer) & (x["status"] != "entfällt")]
            h = sum(8 if z == "Tag" else 4 for z in x["zeit"])
            if h > 8:
                ss["pp_msg"] = f"⚠ {namen.get(wer)} hat am {tag_d:%d.%m.} {h} h geplant (mehr als 8 h)."
        st.rerun()
    if bid is not None and b.get("status") != "erledigt" and st.button(
            "↪ In die nächste Woche schieben", width="stretch", key=f"ppd_next_{sfx}",
            help="Gleicher Wochentag, gleiche Zeit, eine Woche später"):
        db.pp_block_weiter(int(bid), ss.user)
        ss["pp_msg"] = "✓ Thema in die nächste Woche geschoben"
        st.rerun()
    if bid is not None and s2.button("Löschen", width="stretch", key=f"ppd_del_{sfx}"):
        db.pp_block_loeschen(int(bid))
        st.rerun()


def _pp_abwesend(team: list, namen: dict, von: dt.date, bis: dt.date) -> dict:
    """Abwesenheiten des Projektteams aus der Kapazitätsplanung (Urlaub, Krank, Elternzeit, Sabbatical):
    {Datum: {Art: [Namen]}}. Wird automatisch übernommen, nichts doppelt einzutragen."""
    e = db.entries(von, bis)
    out = {}
    if e.empty:
        return out
    e = e[e["art"].isin(logic.ABWESEND_ARTEN) & e["consultant_id"].astype(int).isin(team)]
    for c_, t, a in zip(e["consultant_id"].astype(int), e["tag"], e["art"]):
        lst = out.setdefault(t, {}).setdefault(a, [])
        if namen.get(c_, str(c_)) not in lst:
            lst.append(namen.get(c_, str(c_)))
    return out


def _ohne_abwesende(vorort: dict, wochen: list) -> dict:
    """Vor-Ort-Tage ohne Personen, die laut Kapazitätsplanung an dem Tag abwesend sind."""
    e = db.entries(wochen[0], wochen[-1] + dt.timedelta(days=4))
    weg = set()
    if not e.empty:
        w_ = e[e["art"].isin(logic.ABWESEND_ARTEN)]
        weg = set(zip(w_["consultant_id"].astype(int), w_["tag"]))
    out = {}
    for d, cids in (vorort or {}).items():
        rest = [c_ for c_ in cids if (int(c_), d) not in weg] if isinstance(cids, (list, tuple, set)) else cids
        if rest:
            out[d] = rest
    return out


def pp_pptx_bauen(pid: int, p, team: pd.DataFrame, wochen: list) -> bytes:
    master = db.einstellung("pp_master")
    master = base64.b64decode(master.split(",", 1)[1]) if master else None
    kunde_logo = _bild_bytes(db.logo_src(p["kunde"], p.get("domain"), p.get("logo"), LOGO_TOKEN))
    bl = db.pp_bloecke(pid, wochen[0], wochen[-1])
    orte = {}
    for b in (bl.itertuples() if len(bl) else []):
        if _s(b.ort) and b.tag is not None and pd.notna(b.tag):
            orte.setdefault(b.woche + dt.timedelta(days=int(b.tag)), []).append(_s(b.ort))
    return export.projektplan_pptx(
        master, kunde=p["kunde"], projekt=p["name"] if p["name"] != p["kunde"] else "",
        team=[(int(r.cid), r.anzeige, _s(r.rolle)) for r in team.itertuples()],
        phasen=db.pp_phasen(pid), meilensteine=db.pp_meilensteine(pid), detail_wochen=wochen, bloecke=bl,
        vorort=_ohne_abwesende(_pp_vorort_tage(pid, wochen[0], wochen[-1] + dt.timedelta(days=4)), wochen),
        namen=dict(zip(team["cid"], team["anzeige"])), kunde_logo=kunde_logo, stand=heute(),
        feiertag=logic.feiertag_name, orte=orte,
        abwesend=_pp_abwesend([int(x) for x in team["cid"]], dict(zip(team["cid"], team["anzeige"])), wochen[0],
                              wochen[-1] + dt.timedelta(days=4)))


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def _bild_bytes(src: str | None, hoch: bool = True) -> bytes | None:
    """Logo als PNG-Bytes für das PDF: Data URI oder URL (höhere Auflösung), SVG wird übersprungen."""
    if not src or "svg" in src[:40]:
        return None
    try:
        if src.startswith("data:"):
            raw = base64.b64decode(src.split(",", 1)[1])
        else:
            import urllib.request
            url = src.replace("sz=64", "sz=256").replace("size=64", "size=256") if hoch else src
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=5) as r:
                raw = r.read()
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(raw))
        im = im.convert("RGBA")
        if im.width < 24:
            return None
        out = io.BytesIO()
        im.save(out, format="PNG")
        return out.getvalue()
    except Exception:
        return None


def pp_pdf_bauen(pid: int, p, team: pd.DataFrame, wochen: list, ist: dict) -> bytes:
    kunde_logo = _bild_bytes(db.logo_src(p["kunde"], p.get("domain"), p.get("logo"), LOGO_TOKEN))
    wp_logo = _bild_bytes(db.einstellung("wp_logo"), hoch=False)
    vorort = db.pp_vorort(pid)
    wunsch = {(int(c), w): float(t) for c, w, t in zip(vorort.get("consultant_id", []), vorort.get("woche", []),
                                                        vorort.get("tage", []))}
    praesenz = {k: max(wunsch.get(k, 0.0), ist.get(k, 0.0)) for k in set(wunsch) | set(ist)}
    return export.projektplan_pdf(
        kunde=p["kunde"], projekt=p["name"] if p["name"] != p["kunde"] else "",
        team=[(int(r.cid), r.anzeige, _s(r.rolle)) for r in team.itertuples()],
        wochen=wochen, phasen=db.pp_phasen(pid), meilensteine=db.pp_meilensteine(pid), themen=db.pp_themen(pid),
        praesenz=praesenz, kunde_logo=kunde_logo, wp_logo=wp_logo, stand=heute(),
        feiertag=logic.feiertag_name)


def page_board() -> None:
    """Spielregeln (Commitments für die Planung) und Themen für die Montagsrunde."""
    ss = st.session_state
    header("Team-Board", "Spielregeln für die Planung und Themen für die Montagsrunde")
    if ss.get("bd_msg"):
        st.toast(ss.pop("bd_msg"))
    c1, c2 = st.columns([1, 1], gap="large")
    with c1:
        sub("Spielregeln und Commitments")
        regeln = db.spielregeln()
        if regeln.empty:
            st.caption("Noch keine Spielregeln hinterlegt.")
        for r in regeln.itertuples():
            a, b = st.columns([12, 1], vertical_alignment="center")
            a.markdown(f"<div class='regel'>{html.escape(r.text)}</div>", unsafe_allow_html=True)
            if is_admin() and b.button("✕", key=f"rg_del_{r.id}", type="tertiary", help="Regel entfernen"):
                db.delete_spielregel(int(r.id))
                st.rerun()
        if is_admin():
            with st.form("rg_form", clear_on_submit=True, border=False):
                t = st.text_input("Neue Spielregel", placeholder="z. B. Planungsziel: 4 Tage On-Site, 1 Tag Off-Site")
                if st.form_submit_button("Hinzufügen") and t.strip():
                    db.add_spielregel(t, ss.user)
                    st.rerun()
        else:
            st.caption("Spielregeln pflegt der Admin. Vorschläge gern als Thema für die Montagsrunde.")
    with c2:
        offen = db.montagsthemen(True)
        sub(f"Themen für die Montagsrunde ({len(offen)} offen)")
        with st.form("mt_form", clear_on_submit=True, border=True):
            t = st.text_area("Neues Thema einbringen", height=80,
                             placeholder="z. B. Wann machen wir die nächste Teamveranstaltung?")
            if st.form_submit_button("Thema einreichen", type="primary") and t.strip():
                db.add_montagsthema(t, ss.user)
                ss["bd_msg"] = "✓ Thema für die Montagsrunde eingereicht."
                st.rerun()
        cons = db.consultants(active_only=False)
        voll = {r.name: _s(r.vollname) or r.name for r in cons.itertuples()}
        if offen.empty:
            st.caption("Keine offenen Themen.")
        for r in offen.itertuples():
            with st.container(border=True):
                st.markdown(f"<div class='mt-t'>{html.escape(r.text)}</div><div class='mt-m'>"
                            f"{html.escape(voll.get(r.von, r.von or ''))} · "
                            f"{pd.Timestamp(r.erstellt):%d.%m.%Y}</div>", unsafe_allow_html=True)
                a, b, _ = st.columns([1.5, 1, 2.5])
                if a.button("✓ erledigt", key=f"mt_ok_{r.id}", width="stretch", help="In der Montagsrunde besprochen"):
                    db.erledige_montagsthema(int(r.id))
                    st.rerun()
                if (is_admin() or r.von == ss.user) and b.button("Löschen", key=f"mt_del_{r.id}", type="tertiary"):
                    db.delete_montagsthema(int(r.id))
                    st.rerun()
        erl = db.montagsthemen(False)
        if not erl.empty:
            with st.expander(f"Besprochene Themen ({len(erl)})"):
                for r in erl.head(30).itertuples():
                    a, b = st.columns([6, 1.2], vertical_alignment="center")
                    a.markdown(f"~~{html.escape(r.text)}~~ <span style='color:{WP['grey']};font-size:.8rem'>· "
                               f"{pd.Timestamp(r.erledigt_am):%d.%m.%Y}</span>", unsafe_allow_html=True)
                    if b.button("wieder öffnen", key=f"mt_re_{r.id}", type="tertiary"):
                        db.erledige_montagsthema(int(r.id), False)
                        st.rerun()


# ====================================================================== Reiter: Verwaltung (Admin)
def _read_export(file) -> dict:
    """Liest einen App-Export (Ressourcenplanung_Stand_*.xlsx) als Wiederherstellung: Team und Tage aus Blatt
    'Tage' (Ort aus der Zellfarbe), Projekte und Budgets aus Blatt 'Projekte', gemeldete VAL aus 'VAL Details'."""
    import openpyxl
    wb = openpyxl.load_workbook(file)
    abs_ = set(logic.ABWESEND_ARTEN) | set(logic.INTERN_ARTEN)
    projekte, budgets, cur = [], [], None
    kopf = [c.value for c in wb["Projekte"][3]]
    i_s = kopf.index("Start") if "Start" in kopf else 7  # Spalten je nach Version der Exportdatei
    i_e = kopf.index("Ende") if "Ende" in kopf else 8
    for r in wb["Projekte"].iter_rows(min_row=4, values_only=True):
        if len(r) <= max(i_s, i_e):
            continue
        kunde, projekt, berater, budget, start, ende = r[0], r[1], r[2], r[3], r[i_s], r[i_e]
        if berater == "Gesamt":
            cur = (str(kunde), str(projekt or kunde))
            projekte.append({"kunde": cur[0], "projekt": cur[1], "website": "",
                             "start": start.date() if start else None, "ende": ende.date() if ende else None,
                             "leitung": "", "budget": float(budget or 0)})
        elif berater and cur:
            budgets.append({"kunde": cur[0], "projekt": cur[1], "kuerzel": str(berater), "budget": float(budget or 0)})
    label = {(p["kunde"] if p["projekt"] == p["kunde"] else f"{p['kunde']} | {p['projekt']}"): (p["kunde"], p["projekt"])
             for p in projekte}
    wt = wb["Tage"]
    days = {c: wt.cell(6, c).value.date() for c in range(6, wt.max_column + 1)
            if isinstance(wt.cell(6, c).value, dt.datetime)}
    team, planung, kz = [], [], None
    for r in range(7, wt.max_row + 1):
        a, b = wt.cell(r, 1).value, wt.cell(r, 2).value
        if a and isinstance(b, str) and b.startswith("Summe ("):
            kz = b[len("Summe ("):-1]
            team.append({"kuerzel": kz, "name": str(a), "rolle": ""})
            continue
        if not b or not kz or a or (b not in abs_ and b not in label):
            continue
        for c, d in days.items():
            v = wt.cell(r, c).value
            if not isinstance(v, (int, float)) or v <= 0:
                continue
            if b in label:
                fill = str(wt.cell(r, c).fill.fgColor.rgb or "")
                planung.append({"kuerzel": kz, "datum": d, "art": "Off-Site" if fill.endswith("FFFFFF") else "On-Site",
                                "kunde": label[b][0], "projekt": label[b][1], "stunden": round(v * H, 2)})
            else:
                planung.append({"kuerzel": kz, "datum": d, "art": b, "kunde": None, "projekt": None,
                                "stunden": round(v * H, 2)})
    if "Stammdaten" in wb.sheetnames:
        rollen = {str(r[0]): (r[2] or "") for r in wb["Stammdaten"].iter_rows(min_row=2, values_only=True) if r[0]}
        for t in team:
            t["rolle"] = rollen.get(t["kuerzel"], "")
    val = []
    if "VAL Details" in wb.sheetnames:
        names = {t["name"]: t["kuerzel"] for t in team}
        mon = {m: i + 1 for i, m in enumerate(MONATE_LANG)}
        for r in wb["VAL Details"].iter_rows(min_row=4, values_only=True):
            if r and r[0] and len(r) >= 8 and r[7] == "gemeldet" and r[2] in label:
                m, y = str(r[0]).split()
                val.append({"kuerzel": names.get(r[1], r[1]), "monat": dt.date(int(y), mon[m], 1),
                            "kunde": label[r[2]][0], "projekt": label[r[2]][1], "tage": float(r[4] or 0)})
    return {"team": team, "projekte": projekte, "budgets": budgets, "planung": planung, "val": val,
            "positionen": []}


def _read_import(file) -> dict:
    sheets = pd.read_excel(file, sheet_name=None)
    if "Tage" in sheets and "Team" not in sheets:  # App-Export als Backup
        file.seek(0)
        return _read_export(file)
    need = {"Team", "Projekte", "Budgets", "Planung"}
    missing = need - set(sheets)
    if missing:
        raise ValueError("Es fehlen die Blätter: " + ", ".join(sorted(missing)))

    def d(v):
        return None if pd.isna(v) else pd.Timestamp(v).date()

    t, p, b, pl = sheets["Team"], sheets["Projekte"], sheets["Budgets"], sheets["Planung"]
    val_rows, pos_rows = [], []
    if "VAL" in sheets:
        val_rows = [{"kuerzel": str(r["Kürzel"]), "monat": d(r["Monat"]), "kunde": str(r["Kunde"]),
                     "projekt": str(r["Projekt"]), "tage": float(r["VAL BT"] or 0)}
                    for _, r in sheets["VAL"].dropna(subset=["Kürzel", "Monat"]).iterrows()]
    if "Positionen" in sheets:
        pos_rows = [{"name": str(r["Position"]),
                     "tagessatz": float(r["Tagessatz"]) if pd.notna(r.get("Tagessatz")) else None,
                     "ziel": float(r["Zielauslastung"]) if pd.notna(r.get("Zielauslastung")) else None}
                    for _, r in sheets["Positionen"].dropna(subset=["Position"]).iterrows()]
    return {
        "val": val_rows, "positionen": pos_rows,
        "team": [{"kuerzel": str(r["Kürzel"]).strip(), "name": _s(r.get("Name")), "rolle": _s(r.get("Rolle"))}
                 for _, r in t.dropna(subset=["Kürzel"]).iterrows()],
        "projekte": [{"kunde": str(r["Kunde"]), "projekt": str(r["Projekt"]), "website": _s(r.get("Website")),
                      "start": d(r.get("Start")), "ende": d(r.get("Ende")),
                      "leitung": _s(r.get("Leitung (Kürzel)")), "budget": float(r.get("Budget gesamt BT") or 0)}
                     for _, r in p.dropna(subset=["Kunde", "Projekt"]).iterrows()],
        "budgets": [{"kunde": str(r["Kunde"]), "projekt": str(r["Projekt"]), "kuerzel": str(r["Kürzel"]),
                     "budget": float(r["Budget BT"] or 0)} for _, r in b.dropna(subset=["Kürzel"]).iterrows()],
        "planung": [{"kuerzel": str(r["Kürzel"]), "datum": d(r["Datum"]), "art": str(r["Art"]),
                     "kunde": _s(r.get("Kunde")) or None, "projekt": _s(r.get("Projekt")) or None,
                     "stunden": float(r["Stunden"])} for _, r in pl.dropna(subset=["Kürzel", "Datum"]).iterrows()],
    }


def import_view() -> None:
    st.markdown("Nur für die **einmalige Erstbefüllung**. Danach ist die App die Datenbasis: alle Eingaben werden "
                "sofort gespeichert, ein erneuter Upload ist nicht nötig.")
    st.caption("Format: Startdaten (Blätter Team, Projekte, Budgets, Planung) **oder** ein Excel-Bericht der App "
               "(„Aktueller Stand als Excel“) mit Datensicherung: dann wird der komplette Stand wiederhergestellt.")
    up = st.file_uploader("Startdaten oder Excel-Bericht mit Datensicherung (xlsx)", type=["xlsx"], key="imp_file")
    if not up:
        return
    # Excel-Bericht mit Datensicherung: kompletter Stand 1:1 zurück
    try:
        sicherung = export.read_backup(up)
    except Exception:  # noqa: BLE001
        sicherung = None
    up.seek(0)
    if sicherung:
        st.success("Datensicherung erkannt. Damit lässt sich der komplette Stand wiederherstellen.")
        k = st.columns(4)
        for i, (t, lab) in enumerate((("consultants", "Mitarbeiter"), ("projects", "Projekte"),
                                       ("entries", "Planungseinträge"), ("akquise", "Akquise-Themen"))):
            k[i].metric(lab, len(sicherung.get(t, [])))
        st.caption("Enthalten: " + " · ".join(f"{t} {len(df)}" for t, df in sicherung.items()))
        st.error("Achtung: Der aktuelle Datenstand der App wird vollständig durch die Sicherung ersetzt.")
        ok = st.text_input("Zur Bestätigung WIEDERHERSTELLEN eintippen", key="imp_bk_ok")
        if st.button("Wiederherstellen", type="primary", disabled=ok != "WIEDERHERSTELLEN", key="imp_bk_go"):
            with st.spinner("Datenstand wird wiederhergestellt ..."):
                n = db.restore_tables(sicherung)
            st.session_state.pop("imp_bk_ok", None)
            st.success(f"✓ Wiederhergestellt: {sum(n.values())} Datensätze in {len(n)} Tabellen.")
        return
    try:
        data = _read_import(up)
    except Exception as e:  # noqa: BLE001
        st.error(f"Datei konnte nicht gelesen werden: {e}")
        return
    k = st.columns(4)
    k[0].metric("Mitarbeiter", len(data["team"]))
    k[1].metric("Projekte", len(data["projekte"]))
    k[2].metric("Budgets", len(data["budgets"]))
    k[3].metric("Tageseinträge", len(data["planung"]))
    replace = st.checkbox("Alle bisherigen Planungsdaten löschen und durch diese Datei ersetzen",
                          value=False, key="imp_replace")
    if replace:
        st.error("Achtung: Alles, was das Team seit dem letzten Import in der App eingetragen hat, wird gelöscht.")
    ok = st.text_input("Zur Bestätigung IMPORT eintippen", key="imp_ok")
    if st.button("Importieren", type="primary", disabled=ok != "IMPORT", key="imp_go"):
        with st.spinner("Daten werden übernommen ..."):
            res = db.import_startdaten(data["team"], data["projekte"], data["budgets"], data["planung"],
                                       st.session_state.user, replace=replace, val_rows=data["val"],
                                       positionen_neu=data["positionen"])
        st.success(f"✓ Übernommen: {res['team']} Mitarbeiter, {res['projekte']} Projekte, {res['budgets']} Budgets, "
                   f"{res['eintraege']} Tageseinträge, {res['val']} VAL-Werte"
                   + (f" ({res['uebersprungen']} übersprungen)" if res["uebersprungen"] else "") + ".")
        st.session_state.pop("imp_ok", None)


def feiertage_view() -> None:
    """Admin: firmenweite freie Tage (z. B. Heiligabend, Brückentage). Gelten sofort für alle wie Feiertage."""
    today = heute()
    ss = st.session_state
    st.markdown("Tage, die für **das ganze Team** frei sind, z. B. Heiligabend, Silvester oder Brückentage. Sie wirken "
                "wie gesetzliche Feiertage: nicht planbar, zählen nicht zur Kapazität, erscheinen im Kalender und "
                "im Excel als Feiertag.")
    if ss.get("ft_msg"):
        st.success(ss.pop("ft_msg"))
    with st.container(border=True):
        c1, c2, c3 = st.columns([1, 1, 2])
        von = c1.date_input("Von", today, format="DD.MM.YYYY", key="ft_von")
        bis = c2.date_input("Bis", von, format="DD.MM.YYYY", key="ft_bis",
                            help="Für einen einzelnen Tag Von und Bis gleich lassen.")
        name = c3.text_input("Bezeichnung", key="ft_name", placeholder="z. B. Heiligabend, Brückentag, Betriebsruhe")
        tage = [d.date() for d in pd.date_range(von, bis)] if von <= bis else []
        tage = [d for d in tage if d.weekday() < 5 and not logic.feiertage(d.year).get(d)]
        betroffen = db.entries(min(tage), max(tage)) if tage else pd.DataFrame()
        if not betroffen.empty:
            betroffen = betroffen[betroffen["tag"].isin(tage)]
        n_e = len(betroffen)
        st.caption(f"{len(tage)} Arbeitstag{'e' if len(tage) != 1 else ''} (Wochenenden und gesetzliche Feiertage "
                   "werden übersprungen).")
        ok = True
        if n_e:
            wer = ", ".join(sorted(betroffen["name"].unique()))
            st.warning(f"An diesen Tagen sind bereits **{n_e} Einträge** geplant ({wer}). Sie werden gelöscht.")
            ok = st.checkbox("Ja, Einträge löschen und freie Tage für alle setzen", key="ft_ok")
        if st.button("Für alle eintragen", type="primary", disabled=not tage or not name.strip() or not ok,
                     key="ft_go"):
            n = db.add_firmenfeiertage(tage, name.strip(), ss.user)
            for k in ("ft_name", "ft_ok"):
                ss.pop(k, None)
            ss["ft_msg"] = (f"✓ {len(tage)} freie{'r' if len(tage) == 1 else ''} Tag{'e' if len(tage) != 1 else ''} "
                            f"für alle eingetragen" + (f", {n} Einträge entfernt." if n else "."))
            st.rerun()

    ft = db.firmenfeiertage()
    kommend = {d: n for d, n in ft.items() if d >= today - dt.timedelta(days=7)}
    sub("Eingetragene freie Tage")
    if not kommend:
        st.caption("Noch keine firmenweiten freien Tage eingetragen.")
    for d, n in kommend.items():
        c1, c2 = st.columns([5, 1], vertical_alignment="center")
        c1.markdown(f"**{logic.WOTAG[d.weekday()]} {d:%d.%m.%Y}** · {html.escape(n)}")
        if c2.button("Entfernen", key=f"ft_del_{d}", width="stretch", type="tertiary"):
            db.delete_firmenfeiertag(d)
            st.rerun()
    with st.expander(f"Gesetzliche Feiertage Bayern {today.year} und {today.year + 1} (automatisch)"):
        for y in (today.year, today.year + 1):
            st.markdown("  \n".join(f"{logic.WOTAG[d.weekday()]} {d:%d.%m.%Y} · {n}"
                                     for d, n in sorted(logic.feiertage(y).items())))


def team_termine_view() -> None:
    """Admin: Termine für mehrere oder alle Mitarbeiter einplanen (z. B. Team-Event, Strategietag).
    Wird als 'Intern' mit Namen eingetragen; jeder kann es im eigenen Kalender wieder entfernen."""
    today = heute()
    ss = st.session_state
    st.markdown("Termine für das Team **direkt einplanen**, z. B. Team-Event, Strategietag oder Schulung. Sie stehen "
                "danach bei allen Teilnehmern im Kalender (📌 mit Namen, zählt als Intern). Wer nicht kann, nimmt den "
                "Termin im eigenen Kalender per Klick auf den Tag wieder heraus.")
    if ss.get("tt_msg"):
        st.success(ss.pop("tt_msg"))
    cons = im_team(db.consultants(), heute())
    lab = {r.name: _vorname_label(r) for r in cons.itertuples()}
    idmap = dict(zip(cons["name"], cons["id"]))
    with st.container(border=True):
        c1, c2, c3 = st.columns([1, 1, 2])
        von = c1.date_input("Von", today + dt.timedelta(days=7), format="DD.MM.YYYY", key="tt_von")
        bis = c2.date_input("Bis", von, format="DD.MM.YYYY", key="tt_bis",
                            help="Für einen einzelnen Tag Von und Bis gleich lassen.")
        name = c3.text_input("Termin", key="tt_name", placeholder="z. B. Team-Event, Strategietag, Schulung")
        c4, c5 = st.columns([1, 3])
        umf = c4.segmented_control("Umfang je Tag", ["½ Tag", "1 Tag"], default="1 Tag", key="tt_umf")
        wer = c5.pills("Teilnehmer", cons["name"].tolist(), selection_mode="multi", default=cons["name"].tolist(),
                       key="tt_wer", format_func=lambda n: lab.get(n, n))
        tage = [d.date() for d in pd.date_range(von, bis)] if von <= bis else []
        tage = [d for d in tage if d.weekday() < 5 and not logic.feiertag_name(d)]
        raus = st.toggle("Projekttage der Teilnehmer an diesen Tagen entfernen", key="tt_raus",
                         help="Aus: Termin kommt zusätzlich dazu (Tag ggf. überbucht). An: geplante Projekttage an "
                              "diesen Tagen werden für die Teilnehmer gelöscht.")
        st.caption(f"{len(tage)} Arbeitstag{'e' if len(tage) != 1 else ''} × {len(wer or [])} Teilnehmer. "
                   "Wochenenden und Feiertage werden übersprungen.")
        if st.button("Termin für alle einplanen", type="primary", key="tt_go",
                     disabled=not tage or not (wer or []) or not name.strip()):
            h = H / 2 if umf == "½ Tag" else H
            n = db.add_team_termin([idmap[w] for w in wer], tage, h, name, ss.user, projekte_raus=raus)
            for k in ("tt_name", "tt_raus"):
                ss.pop(k, None)
            ss["tt_msg"] = f"✓ „{name.strip()}“ eingeplant ({n} Einträge)."
            st.rerun()
    sub("Geplante Team-Termine")
    tt = db.team_termine(today - dt.timedelta(days=7))
    if tt.empty:
        st.caption("Noch keine Team-Termine geplant.")
    for r in tt.itertuples():
        c1, c2 = st.columns([5, 1], vertical_alignment="center")
        c1.markdown(f"**{logic.WOTAG[r.tag.weekday()]} {r.tag:%d.%m.%Y}** · 📌 {html.escape(r.notiz)} · "
                    f"{int(r.n)} Teilnehmer · {hh(r.stunden)}")
        if c2.button("Für alle löschen", key=f"tt_del_{r.tag}_{r.notiz}", type="tertiary", width="stretch"):
            db.delete_team_termin(r.tag, r.notiz)
            st.rerun()


def _sicherung_bauen() -> bytes:
    daten = export.datensicherung_xlsx(db.dump_tables())
    try:
        db.set_einstellung("letzte_sicherung", dt.datetime.now().strftime("%d.%m.%Y %H:%M"))
    except Exception:  # noqa: BLE001
        pass
    return daten


def datensicherung_button(k: str) -> None:
    """Ein Klick: vollständige Datensicherung als Excel, wiederherstellbar unter Verwaltung > Import."""
    letzte = _s(db.einstellung("letzte_sicherung"))
    name = f"Ressourcenplanung_Datensicherung_{dt.datetime.now():%Y%m%d_%H%M}.xlsx"
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    hilfe = ("Kompletter Datenstand aller Tabellen inklusive Logos und Folienmaster. Wiederherstellen: "
             "Verwaltung > Import, Datei hochladen." + (f" Letzte Sicherung: {letzte}" if letzte else ""))
    try:
        st.download_button("💾 Datensicherung", _sicherung_bauen, file_name=name, mime=mime, key=f"bk_{k}",
                           help=hilfe, width="stretch")
    except TypeError:  # ältere Streamlit-Version ohne verzögerte Erzeugung
        st.download_button("💾 Datensicherung", _sicherung_bauen(), file_name=name, mime=mime, key=f"bk_{k}",
                           help=hilfe, width="stretch")
    if letzte:
        st.caption(f"Letzte Sicherung: {letzte}")


def page_verwaltung() -> None:
    header("Verwaltung", "Freie Tage, Team-Termine, Kunden, Logos und Datenimport")
    c1, c2 = st.columns([1, 3], vertical_alignment="center")
    with c1:
        datensicherung_button("vw")
    c2.caption("Jederzeit mit einem Klick: vollständiger Datenstand als Excel. Fällt die Datenbank aus, lässt sich "
               "damit alles unter Import wiederherstellen. Empfehlung: einmal pro Woche sichern.")
    t1, t0, t2, t3 = st.tabs(["Freie Tage (alle)", "Team-Termine", "Kunden & Logos", "Import"])
    with t1:
        feiertage_view()
    with t0:
        team_termine_view()
    with t2:
        master_view()
        st.divider()
        kunden_logos()
    with t3:
        import_view()
        st.write("")
        with st.expander("Planungsdaten komplett zurücksetzen"):
            st.warning("Löscht **alle Einträge, Projekte und Kunden** unwiderruflich. Das Team bleibt erhalten.")
            ok = st.text_input("Zur Bestätigung LÖSCHEN eintippen", key="reset_ok")
            if st.button("Alles zurücksetzen", disabled=ok != "LÖSCHEN", key="reset_go"):
                db.reset_planning()
                st.session_state.pop("reset_ok", None)
                st.success("Planungsdaten gelöscht.")


# ====================================================================== Main
def main() -> None:
    try:
        init_once(_db_stand())
    except Exception as e:
        st.error("Datenbank nicht erreichbar. Bitte DATABASE_URL in den Secrets prüfen "
                 "(Supabase: Session Pooler Connection String verwenden; pausiertes Projekt wieder starten).")
        st.exception(e)
        st.stop()
    try:
        logic.set_firmen_feiertage(db.firmenfeiertage())
        logic.set_val_ist(db.val(), db.gemeldet_set())
    except Exception:
        pass
    try:
        db.apply_poswechsel(heute())  # fällige Positionswechsel zum Stichtag übernehmen
    except Exception:
        pass
    inject_css()
    extra_css()
    if not login_gate():
        st.stop()
    branding()
    if not db.is_pg() and (users() or TEAM_PW):
        st.error("⚠️ **Keine dauerhafte Datenbank verbunden.** Die App läuft mit einem lokalen Zwischenspeicher, "
                 "der bei jedem Neustart gelöscht wird. Alle Eingaben gehen dann verloren. Ursache: In den "
                 "Streamlit-Secrets fehlt `DATABASE_URL` ganz oben (vor dem ersten [Abschnitt]).")
    pages = [st.Page(page_mein_bereich, title="Mein Bereich", icon=":material/person:", default=True),
             st.Page(page_projekt, title="Projekt anlegen", icon=":material/add_circle:"),
             st.Page(page_projektplanung, title="Projektplanung", icon=":material/view_timeline:"),
             st.Page(page_val, title="VAL buchen", icon=":material/receipt_long:"),
             st.Page(page_gesamt, title="Gesamtübersicht", icon=":material/dashboard:")]
    try:
        n_mt = len(db.montagsthemen(True))
    except Exception:
        n_mt = 0
    pages.insert(0, st.Page(page_board, title=f"Team-Board ({n_mt})" if n_mt else "Team-Board",
                            icon=":material/campaign:"))
    if is_admin():
        pages.append(st.Page(page_team, title="Team", icon=":material/group:"))
        pages.append(st.Page(page_verwaltung, title="Verwaltung", icon=":material/settings:"))
    pg = st.navigation(pages, position="top")
    with st.sidebar:
        st.caption(f"Angemeldet als **{st.session_state.get('user_label', st.session_state.user)}**"
                   f"{' (Admin)' if is_admin() and ADMINS else ''}"
                   f"  \nDatenbank: {'✅ Supabase (dauerhaft)' if db.is_pg() else '⚠️ lokal (nicht dauerhaft)'}")
        if is_admin():
            datensicherung_button("sb")
        if st.button("Abmelden"):
            st.session_state.clear()
            st.rerun()
    pg.run()


main()
