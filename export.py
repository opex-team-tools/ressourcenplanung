"""Excel-Export der Planung im gewohnten Format (Rolling Forecast).
Blatt 'Tage': Mitarbeiter x Projekt x Arbeitstag, Kopf mit Monat / KW / Datum.
Blatt 'Wochen': gleiche Zeilen, Summe je KW plus Auslastung.
Blatt 'Projekte': Budget, gebucht, geplant, offen je Projekt und Berater.
Blatt 'Übersicht' (vorne): Gesamtstand, wer hat welche Projekte, welche Projekte sind wie verplant."""
from __future__ import annotations

import datetime as dt
import io

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as L

import logic

NAVY, MID, LIGHT, LILAC, GREY, XL = "000055", "6688BB", "BBCCEE", "E4E4F6", "999999", "EBEBEB"
ALERT = "B3261E"
F_HEAD = Font(name="Calibri", bold=True, color="FFFFFF", size=10)
F_BOLD = Font(name="Calibri", bold=True, color=NAVY, size=10)
F_TXT = Font(name="Calibri", color=NAVY, size=10)
F_RED = Font(name="Calibri", bold=True, color=ALERT, size=10)
FILL = {k: PatternFill("solid", fgColor=v) for k, v in
        {"navy": NAVY, "mid": MID, "light": LIGHT, "lilac": LILAC, "xl": XL, "hol": "D9D9D9", "white": "FFFFFF"}.items()}
THIN = Side(style="thin", color="D2D2D2")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]
H = logic.TAG_H


def _rows(cons: pd.DataFrame, projn: pd.DataFrame, ent: pd.DataFrame, mem: pd.DataFrame) -> list[dict]:
    """Zeilenstruktur: je Mitarbeiter seine Projekte (Budget oder Einträge), dann Intern / Abwesenheiten."""
    out = []
    for c in cons.itertuples():
        e = ent[ent["consultant_id"] == c.id] if not ent.empty else ent
        pids = set(mem.loc[mem["consultant_id"] == c.id, "project_id"]) if not mem.empty else set()
        if not e.empty:
            pids |= set(e.loc[e["project_id"].notna(), "project_id"].astype(int))
        pids = [p for p in pids if p in projn.index]
        pids.sort(key=lambda p: projn.at[p, "label"].lower())
        rows = [{"cid": c.id, "pid": p, "art": None, "label": projn.at[p, "label"]} for p in pids]
        arts = [a for a in list(logic.INTERN_ARTEN) + list(logic.ABWESEND_ARTEN)
                if not e.empty and (e["art"] == a).any()]
        for a in ["Intern", "Urlaub"] + [x for x in arts if x not in ("Intern", "Urlaub")]:
            rows.append({"cid": c.id, "pid": None, "art": a, "label": a})
        out.append({"cid": c.id, "kz": c.name, "name": (c.vollname if isinstance(c.vollname, str) and c.vollname
                                                         else c.name), "rows": rows})
    return out


def _sheet_uebersicht(wb, cons: pd.DataFrame, projn: pd.DataFrame, ent: pd.DataFrame, mem: pd.DataFrame,
                      today: dt.date, titel: str) -> None:
    """Gesamtstand auf einen Blick: wer hat welche Projekte, welche Projekte sind wie verplant."""
    ws = wb.create_sheet("Übersicht")
    wb.move_sheet(ws, offset=-(len(wb.sheetnames) - 1))
    ws.sheet_view.showGridLines = False
    ws["A1"] = f"{titel} | Gesamtstand"
    ws["A1"].font = Font(name="Calibri", bold=True, size=14, color=NAVY)
    ws["A2"] = (f"Stand {today:%d.%m.%Y} · KW {today.isocalendar().week} · Werte in Beratertagen (1 = 8 h) · "
                "Ist = nur gebuchte VAL · geplant vergangen = vorbei, VAL noch offen · geplant = ab heute")
    ws["A2"].font = Font(name="Calibri", italic=True, size=10, color=MID)
    m0 = logic.monday(today)
    h4, h12 = m0 + dt.timedelta(days=27), m0 + dt.timedelta(weeks=12, days=-3)
    f12 = logic.build_fact(m0, h12, cons, ent)
    ms = logic.member_stats(ent, mem, today)
    stats = logic.project_stats(projn.reset_index(), ent, mem, today)
    fut = ent[(ent["tag"] > today) & ent["project_id"].notna()] if not ent.empty else ent
    fut_pids = set(fut["project_id"].astype(int)) if not fut.empty else set()

    def laufend(s) -> bool:
        return bool(s.aktiv) and ((pd.notna(s.ende) and s.ende >= today) or s.id in fut_pids or s.offen > 0.01)

    lauf = [s for s in stats.sort_values(["kunde", "name"]).itertuples() if laufend(s)]
    lauf_ids = {s.id for s in lauf}

    def head(row: int, cols: list[str], start_col: int = 1) -> None:
        for i, h in enumerate(cols, start=start_col):
            c = ws.cell(row, i, h)
            c.font, c.fill, c.border = F_HEAD, FILL["navy"], BOX
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[row].height = 30

    # ---------------- Teil 1: Mitarbeiter
    r = 4
    ws.cell(r, 1, "1 | Mitarbeiter: Auslastung und Projekte").font = Font(name="Calibri", bold=True, size=12,
                                                                          color=MID, italic=True)
    r += 1
    head(r, ["Mitarbeiter", "Laufende Projekte (geplante Tage ab heute / offene BT, Ort)", "", "",
             "Auslastung 4 Wochen", "Auslastung 12 Wochen", "Freie Tage 12 Wochen"])
    ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=4)
    r += 1
    for c in cons.itertuples():
        f = f12[f12["consultant_id"] == c.id] if not f12.empty else f12
        u4 = logic.kpi(f[f["tag"] <= h4]) if not f.empty else None
        u12 = logic.kpi(f) if not f.empty else None
        frei = float(f["frei"].sum()) / H if not f.empty else 0.0
        m = ms[(ms["consultant_id"] == c.id) & ms["project_id"].isin(lauf_ids)] if not ms.empty else ms
        teile = []
        for x in m.sort_values("geplant", ascending=False).itertuples():
            fe = fut[(fut["consultant_id"] == c.id) & (fut["project_id"] == x.project_id)] if not fut.empty else fut
            n_vo = int((fe["art"] == "On-Site").sum()) if not fe.empty else 0
            n_re = int((fe["art"] == "Off-Site").sum()) if not fe.empty else 0
            ort = "On-Site" if n_vo and not n_re else "Off-Site" if n_re and not n_vo else \
                f"{n_vo} On-Site / {n_re} Off-Site" if n_vo else "noch ohne Tage"
            z = f"{round(x.geplant, 1):g} / {round(x.offen, 1):g}".replace(".", ",")
            teile.append(f"{projn.at[x.project_id, 'label']}: {z} BT, {ort}")
        name = c.vollname if isinstance(c.vollname, str) and c.vollname else c.name
        vals = [f"{name} ({c.name})", "\n".join(teile) or "keine laufenden Projekte", None, None, u4, u12,
                round(frei, 1)]
        for i, v in enumerate(vals, start=1):
            cell = ws.cell(r, i, v)
            cell.font, cell.border = F_TXT, BOX
            cell.alignment = Alignment(vertical="top", wrap_text=(i == 2))
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=4)
        ws.cell(r, 1).font = F_BOLD
        for col in (5, 6):
            ws.cell(r, col).number_format = "0%"
            u = ws.cell(r, col).value
            if u is not None and u > 1.0001:
                ws.cell(r, col).font = F_RED
            elif u is not None and u < 0.6:
                ws.cell(r, col).fill = FILL["lilac"]
        ws.cell(r, 7).number_format = "0.0"
        ws.row_dimensions[r].height = max(16, 14 * max(len(teile), 1))
        r += 1

    # ---------------- Teil 2: Projekte x Mitarbeiter
    r += 2
    ws.cell(r, 1, "2 | Laufende Projekte: Budget, Verplanung und Team (geplante Tage ab heute je Mitarbeiter)").font = \
        Font(name="Calibri", bold=True, size=12, color=MID, italic=True)
    r += 1
    kz = cons["name"].tolist()
    head(r, ["Kunde", "Projekt", "Budget BT", "Ist (VAL)", "Geplant vergangen", "Geplant ab heute", "Offen BT",
             "Status"] + kz)
    r0 = r + 1
    r += 1
    ms_i = ms.set_index(["project_id", "consultant_id"]) if not ms.empty else ms
    for s in lauf:
        status = ("über Budget" if s.offen < -0.01 else "voll verplant" if s.offen <= 0.01 else
                  f"{s.offen:g} BT offen".replace(".", ","))
        if s.budget <= 0.01:
            status = "kein Budget"
        vals = [s.kunde, s.name if s.name != s.kunde else "", s.budget, s.gebucht, s.verg, s.geplant, s.offen, status]
        for i, v in enumerate(vals, start=1):
            cell = ws.cell(r, i, v)
            cell.font, cell.border = F_TXT, BOX
        ws.cell(r, 1).font = F_BOLD
        if s.offen < -0.01:
            ws.cell(r, 7).font = ws.cell(r, 8).font = F_RED
        for j, c in enumerate(cons.itertuples()):
            cell = ws.cell(r, 9 + j)
            cell.border = BOX
            cell.alignment = Alignment(horizontal="center")
            if not ms.empty and (s.id, c.id) in ms_i.index:
                g = float(ms_i.loc[(s.id, c.id), "geplant"])
                cell.value = round(g, 1)
                cell.font = F_BOLD if g > 0 else F_TXT
                cell.fill = FILL["lilac"] if g > 0 else FILL["white"]
        r += 1
    for rr in range(r0, r):
        for col in range(3, 8):
            ws.cell(rr, col).number_format = "0.0"
        for col in range(9, 9 + len(kz)):
            ws.cell(rr, col).number_format = "0.0"
    ws.cell(r + 1, 1, "Leere Zelle = nicht im Projekt · 0 = im Projekt, aber keine Tage mehr geplant · "
                      "Auslastung lila = unter 60 %, rot = über 100 %").font = \
        Font(name="Calibri", italic=True, size=9, color=MID)
    for col, w in zip("ABCDEFGH", (30, 30, 12, 12, 14, 14, 12, 16)):
        ws.column_dimensions[col].width = w
    for j in range(len(kz)):
        ws.column_dimensions[L(9 + j)].width = 7
    ws.freeze_panes = "B4"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _sheet_guete(wb, cons: pd.DataFrame, projn: pd.DataFrame, ent: pd.DataFrame, val: pd.DataFrame,
                 today: dt.date, titel: str) -> None:
    """Planungsgüte: geplante Projekttage vs. gebuchte VAL-Tage je Monat (VAL ÷ Plan, 100 % = exakt)."""
    ws = wb.create_sheet("Planungsgüte")
    ws.sheet_view.showGridLines = False
    ws["A1"] = f"{titel} | Planungsgüte (0 bis 100 %)"
    ws["A1"].font = Font(name="Calibri", bold=True, size=14, color=NAVY)
    ws["A2"] = ("Planungsgüte = 1 minus |VAL minus Plan| / max(VAL, Plan), je Projekt gerechnet · 100 % = exakt wie "
                "geplant · offen = VAL noch nicht gemeldet")
    ws["A2"].font = Font(name="Calibri", italic=True, size=10, color=MID)
    # ab dem ersten gemeldeten Monat (davor gab es keine VAL-Erfassung), mindestens der Vormonat
    von = min(val["monat"]) if not val.empty else logic.month_start(today, -1)
    monate, m = [], von.replace(day=1)
    while m <= today:
        monate.append(m)
        m = logic.month_start(m, 1)
    e = ent[(ent["tag"] >= monate[0]) & (ent["tag"] <= logic.month_end(today))] if not ent.empty else ent
    pv = logic.plan_val(e, val)
    gm = logic.guete_matrix(pv)
    lab = [f"{MONATE[x.month - 1][:3]} {x:%y}" for x in monate]
    LILA_OK = PatternFill("solid", fgColor=LILAC)

    def head(row, cols):
        for i, h in enumerate(cols, start=1):
            c = ws.cell(row, i, h)
            c.font, c.fill, c.border = F_HEAD, FILL["navy"], BOX
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    def guete_cell(c, g):
        c.value = g
        c.number_format = "0%"
        c.alignment = Alignment(horizontal="center")
        if g is None:
            return
        c.font = F_RED if g < 0.75 else F_BOLD
        if g >= 0.9:
            c.fill = LILA_OK

    # Teil 1: Matrix Güte
    r = 4
    ws.cell(r, 1, "1 | Planungsgüte je Mitarbeiter und Monat").font = Font(name="Calibri", bold=True, size=12,
                                                                         color=MID, italic=True)
    r += 1
    head(r, ["Mitarbeiter"] + lab + [f"Σ {today.year}"])
    r += 1
    pvg = pv[pv["gemeldet"]] if not pv.empty else pv
    jahr = pvg[pvg["monat"].map(lambda x: x.year) == today.year] if not pvg.empty else pvg
    for c in cons.itertuples():
        ws.cell(r, 1, c.vollname if isinstance(c.vollname, str) and c.vollname else c.name).font = F_BOLD
        ws.cell(r, 1).border = BOX
        for j, m in enumerate(monate):
            cell = ws.cell(r, 2 + j)
            cell.border = BOX
            z = gm[(gm["consultant_id"] == c.id) & (gm["monat"] == m)] if not gm.empty else gm
            if z.empty:
                continue
            if not bool(z["gemeldet"].iat[0]):
                cell.value, cell.font = "offen", Font(name="Calibri", italic=True, size=10, color=GREY)
                cell.alignment = Alignment(horizontal="center")
                continue
            guete_cell(cell, z["guete"].iat[0])
        cell = ws.cell(r, 2 + len(monate))
        cell.border = BOX
        guete_cell(cell, logic.guete_agg(jahr[jahr["consultant_id"] == c.id]) if not jahr.empty else None)
        r += 1
    ws.cell(r, 1, "Team").font = F_BOLD
    ws.cell(r, 1).fill = FILL["lilac"]
    for j, m in enumerate(monate):
        cell = ws.cell(r, 2 + j)
        cell.border = BOX
        guete_cell(cell, logic.guete_agg(pvg[pvg["monat"] == m]) if not pvg.empty else None)
    cell = ws.cell(r, 2 + len(monate))
    cell.border = BOX
    guete_cell(cell, logic.guete_agg(jahr) if not jahr.empty else None)

    ws.column_dimensions["A"].width = 24
    for j in range(2, 3 + len(monate)):
        ws.column_dimensions[L(j)].width = 9
    ws.freeze_panes = "B6"

    # Blatt 2: Details
    w2 = wb.create_sheet("VAL Details")
    w2.sheet_view.showGridLines = False
    w2["A1"] = f"{titel} | Plan vs. VAL je Monat, Mitarbeiter und Projekt (Beratertage)"
    w2["A1"].font = Font(name="Calibri", bold=True, size=14, color=NAVY)
    heads = ["Monat", "Mitarbeiter", "Projekt", "Plan BT", "VAL BT", "Abweichung BT", "Planungsgüte", "Status"]
    for i, h in enumerate(heads, start=1):
        c = w2.cell(3, i, h)
        c.font, c.fill, c.border = F_HEAD, FILL["navy"], BOX
        c.alignment = Alignment(horizontal="center", vertical="center")
    r = 4
    cmap = {c.id: (c.vollname if isinstance(c.vollname, str) and c.vollname else c.name) for c in cons.itertuples()}
    if not pv.empty:
        pv = pv[pv["consultant_id"].isin(cmap)].sort_values(["monat", "consultant_id", "project_id"])
        for x in pv.itertuples():
            vals = [f"{MONATE[x.monat.month - 1]} {x.monat.year}", cmap[x.consultant_id],
                    projn.at[x.project_id, "label"] if x.project_id in projn.index else "",
                    round(x.plan, 2), round(x.val, 2) if x.gemeldet else None,
                    round(x.val - x.plan, 2) if x.gemeldet else None]
            for i, v in enumerate(vals, start=1):
                c = w2.cell(r, i, v)
                c.font, c.border = F_TXT, BOX
            for col in (4, 5, 6):
                w2.cell(r, col).number_format = "0.00"
            g = logic.guete(x.plan, x.val) if x.gemeldet else None
            c = w2.cell(r, 7)
            c.border = BOX
            c.value, c.number_format = g, "0%"
            if g is not None:
                c.font = F_RED if abs(g - 1) > 0.25 else F_BOLD
                if abs(g - 1) <= 0.1:
                    c.fill = LILA_OK
            w2.cell(r, 8, "gemeldet" if x.gemeldet else "offen").font = F_TXT
            w2.cell(r, 8).border = BOX
            r += 1
    for col, w in zip("ABCDEFGH", (16, 22, 38, 10, 10, 14, 13, 11)):
        w2.column_dimensions[col].width = w
    w2.freeze_panes = "A4"
    w2.auto_filter.ref = f"A3:H{max(r - 1, 3)}"


def build_excel(cons: pd.DataFrame, projn: pd.DataFrame, ent: pd.DataFrame, mem: pd.DataFrame,
                start: dt.date, end: dt.date, today: dt.date, titel: str = "AUSLASTUNG",
                val: pd.DataFrame | None = None) -> bytes:
    days = [d for d in pd.date_range(start, end).date if d.weekday() < 5]
    weeks = sorted({logic.monday(d) for d in days})
    ms = logic.member_stats(ent, mem, today).set_index(["project_id", "consultant_id"]) if not mem.empty or not ent.empty \
        else pd.DataFrame()
    e = ent.copy()
    if not e.empty:
        e["key"] = [f"p{int(p)}" if pd.notna(p) else a for p, a in zip(e["project_id"], e["art"])]
    cell_h = e.groupby(["consultant_id", "key", "tag"])["stunden"].sum().to_dict() if not e.empty else {}
    cell_art = e.groupby(["consultant_id", "key", "tag"])["art"].first().to_dict() if not e.empty else {}
    people = _rows(cons, projn, ent, mem)

    wb = Workbook()
    # ------------------------------------------------------------------ Blatt Tage
    ws = wb.active
    ws.title = "Tage"
    first = 6  # erste Datenspalte (A Mitarbeiter, B Projekt, C Budget, D Offen, E Summe)
    ws["A1"] = f"{titel} | Rolling Forecast"
    ws["A1"].font = Font(name="Calibri", bold=True, size=14, color=NAVY)
    ws["A2"] = f"Stand {today:%d.%m.%Y} · Aktuelle KW {today.isocalendar().week} · Werte in Beratertagen (1 = 8 h)"
    ws["A2"].font = Font(name="Calibri", italic=True, size=10, color=MID)
    hdr = ["Mitarbeiter", "Projekt / Tätigkeit", "Budget BT", "Offen BT", "Σ Zeitraum"]
    for i, h in enumerate(hdr, start=1):
        ws.merge_cells(start_row=4, start_column=i, end_row=6, end_column=i)
        c = ws.cell(4, i, h)
        c.font, c.fill, c.alignment = F_HEAD, FILL["navy"], Alignment(horizontal="center", vertical="center", wrap_text=True)
    col_of = {}
    for j, d in enumerate(days):
        col = first + j
        col_of[d] = col
        c = ws.cell(6, col, d)
        c.number_format = "DD.MM."
        c.font, c.fill = F_HEAD, FILL["mid"]
        c.alignment = Alignment(horizontal="center", text_rotation=90)
        ws.column_dimensions[L(col)].width = 4.2
    # Monats- und KW-Köpfe (verbunden)
    for key_fn, row, fill in ((lambda d: (d.year, d.month), 4, "navy"),
                              (lambda d: logic.monday(d), 5, "mid")):
        j = 0
        while j < len(days):
            k = key_fn(days[j])
            k2 = j
            while k2 + 1 < len(days) and key_fn(days[k2 + 1]) == k:
                k2 += 1
            if k2 > j:
                ws.merge_cells(start_row=row, start_column=first + j, end_row=row, end_column=first + k2)
            txt = f"{MONATE[k[1] - 1]} {k[0]}" if row == 4 else f"KW {k.isocalendar().week}"
            c = ws.cell(row, first + j, txt)
            c.font, c.fill, c.alignment = F_HEAD, FILL[fill], Alignment(horizontal="center")
            j = k2 + 1
    r = 7
    for p in people:
        # Kopfzeile Mitarbeiter: Summe gebuchter Tage je Tag (rot bei Überbuchung)
        ws.cell(r, 1, p["name"]).font = F_BOLD
        ws.cell(r, 2, f"Summe ({p['kz']})").font = F_BOLD
        tot_period = 0.0
        for d, col in col_of.items():
            if logic.feiertag_name(d):
                c = ws.cell(r, col, "x")
                c.fill = FILL["hol"]
                continue
            h = sum(v for (cid, key, tag), v in cell_h.items() if cid == p["cid"] and tag == d)
            if h:
                c = ws.cell(r, col, round(h / H, 2))
                c.font = F_RED if h > H + 1e-9 else F_BOLD
                tot_period += h / H
        ws.cell(r, 5, round(tot_period, 2)).font = F_BOLD
        for col in range(1, first + len(days)):
            ws.cell(r, col).fill = FILL["lilac"] if ws.cell(r, col).value != "x" else FILL["hol"]
            ws.cell(r, col).border = BOX
        r += 1
        for row in p["rows"]:
            key = f"p{row['pid']}" if row["pid"] is not None else row["art"]
            ws.cell(r, 2, row["label"]).font = F_TXT
            if row["pid"] is not None and not ms.empty and (row["pid"], p["cid"]) in ms.index:
                b = ms.loc[(row["pid"], p["cid"])]
                ws.cell(r, 3, round(float(b["budget"]), 1)).font = F_TXT
                c = ws.cell(r, 4, round(float(b["offen"]), 1))
                c.font = F_RED if b["offen"] < -0.01 else F_TXT
            tot = 0.0
            for d, col in col_of.items():
                c = ws.cell(r, col)
                c.border = BOX
                if logic.feiertag_name(d):
                    c.value, c.fill = "x", FILL["hol"]
                    continue
                h = cell_h.get((p["cid"], key, d), 0.0)
                if h:
                    c.value = round(h / H, 2)
                    art = cell_art.get((p["cid"], key, d))
                    c.fill = FILL["lilac"] if art == "On-Site" else FILL["white"] if art == "Off-Site" else FILL["xl"]
                    c.font = F_TXT
                    tot += h / H
            ws.cell(r, 5, round(tot, 2)).font = F_TXT
            for col in range(1, 6):
                ws.cell(r, col).border = BOX
            r += 1
        r += 1
    for col, w in zip("ABCDE", (22, 42, 10, 10, 10)):
        ws.column_dimensions[col].width = w
    for col in (3, 4, 5):
        for rr in range(7, r):
            ws.cell(rr, col).number_format = "0.0"
    ws.freeze_panes = ws.cell(7, first)
    ws.cell(r + 1, 1, "Legende:").font = F_BOLD
    for i, (t, f) in enumerate((("On-Site", "lilac"), ("Off-Site", "white"), ("Intern / Abwesend", "xl"),
                                ("Feiertag (x)", "hol"))):
        c = ws.cell(r + 1, 2 + i, t)
        c.fill, c.border, c.font = FILL[f], BOX, F_TXT
    ws.cell(r + 2, 1, "Rote Werte = überbucht (mehr als 1 Tag bzw. 8 h) · Offen negativ = mehr geplant als budgetiert").font = \
        Font(name="Calibri", italic=True, size=9, color=MID)

    # ------------------------------------------------------------------ Blatt Wochen
    w2 = wb.create_sheet("Wochen")
    w2["A1"] = f"{titel} | Wochenübersicht (Beratertage)"
    w2["A1"].font = Font(name="Calibri", bold=True, size=14, color=NAVY)
    heads = ["Mitarbeiter", "Projekt / Tätigkeit"] + [f"KW {w.isocalendar().week}\n{w:%d.%m.}" for w in weeks]
    for i, h in enumerate(heads, start=1):
        c = w2.cell(3, i, h)
        c.font, c.fill = F_HEAD, FILL["navy"]
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if i > 2:
            w2.column_dimensions[L(i)].width = 8
    w2.row_dimensions[3].height = 30
    fact = logic.build_fact(start, end, cons, ent)
    r = 4
    for p in people:
        w2.cell(r, 1, p["name"]).font = F_BOLD
        w2.cell(r, 2, "Auslastung").font = F_BOLD
        f = fact[fact["consultant_id"] == p["cid"]]
        for i, w in enumerate(weeks):
            fw = f[f["tag"].map(logic.monday) == w]
            u = logic.kpi(fw)
            c = w2.cell(r, 3 + i, u if u is not None else "")
            c.number_format = "0%"
            c.font = F_RED if (u or 0) > 1.0001 else F_BOLD
            c.fill, c.border = FILL["lilac"], BOX
        w2.cell(r, 1).fill = w2.cell(r, 2).fill = FILL["lilac"]
        r += 1
        for row in p["rows"]:
            key = f"p{row['pid']}" if row["pid"] is not None else row["art"]
            w2.cell(r, 2, row["label"]).font = F_TXT
            for i, w in enumerate(weeks):
                h = sum(cell_h.get((p["cid"], key, w + dt.timedelta(days=k)), 0.0) for k in range(5))
                c = w2.cell(r, 3 + i, round(h / H, 2) if h else None)
                c.number_format, c.border, c.font = "0.0", BOX, F_TXT
            r += 1
        r += 1
    w2.column_dimensions["A"].width, w2.column_dimensions["B"].width = 22, 42
    w2.freeze_panes = "C4"

    # ------------------------------------------------------------------ Blatt Projekte
    w3 = wb.create_sheet("Projekte")
    w3["A1"] = f"{titel} | Projekte und Budgets (Beratertage)"
    w3["A1"].font = Font(name="Calibri", bold=True, size=14, color=NAVY)
    heads = ["Kunde", "Projekt", "Berater", "Budget BT", "Ist (VAL gebucht)", "Geplant vergangen (VAL offen)",
             "Geplant ab heute", "Offen BT", "Start", "Ende"]
    for i, h in enumerate(heads, start=1):
        c = w3.cell(3, i, h)
        c.font, c.fill = F_HEAD, FILL["navy"]
    stats = logic.project_stats(projn.reset_index(), ent, mem, today)
    cmap = dict(zip(cons["id"], cons["name"]))
    r = 4
    for s in stats.sort_values(["kunde", "name"]).itertuples():
        vals = [s.kunde, s.name if s.name != s.kunde else "", "Gesamt", s.budget, s.gebucht, s.verg, s.geplant, s.offen,
                s.start if pd.notna(s.start) else None, s.ende if pd.notna(s.ende) else None]
        for i, v in enumerate(vals, start=1):
            c = w3.cell(r, i, v)
            c.font, c.fill, c.border = F_BOLD, FILL["lilac"], BOX
        w3.cell(r, 8).font = F_RED if s.offen < -0.01 else F_BOLD
        r += 1
        if not ms.empty:
            sub = ms.reset_index()
            for m in sub[sub["project_id"] == s.id].itertuples():
                vals = ["", "", cmap.get(m.consultant_id, ""), m.budget, m.gebucht, m.verg, m.geplant, m.offen]
                for i, v in enumerate(vals, start=1):
                    c = w3.cell(r, i, v)
                    c.font, c.border = F_TXT, BOX
                w3.cell(r, 8).font = F_RED if m.offen < -0.01 else F_TXT
                r += 1
    for col, w in zip("ABCDEFGHIJ", (26, 34, 10, 11, 16, 20, 16, 10, 12, 12)):
        w3.column_dimensions[col].width = w
    for rr in range(4, r):
        for col in (4, 5, 6, 7, 8):
            w3.cell(rr, col).number_format = "0.0"
        for col in (9, 10):
            w3.cell(rr, col).number_format = "DD.MM.YYYY"
    w3.freeze_panes = "A4"

    _sheet_uebersicht(wb, cons, projn, ent, mem, today, titel)
    # Stammdaten (für die Wiederherstellung über Verwaltung > Import)
    sd = wb.create_sheet("Stammdaten")
    sd.append(["Kürzel", "Name", "Position"])
    for c in sd[1]:
        c.font, c.fill = F_HEAD, FILL["navy"]
    for c in cons.itertuples():
        sd.append([c.name, c.vollname if isinstance(c.vollname, str) else "", c.rolle if isinstance(c.rolle, str) else ""])
    for col, w in zip("ABC", (10, 26, 22)):
        sd.column_dimensions[col].width = w
    if val is not None:
        _sheet_guete(wb, cons, projn, ent, val, today, titel)
        wb.move_sheet("Planungsgüte", offset=-(len(wb.sheetnames) - 3))
        wb.move_sheet("VAL Details", offset=-(len(wb.sheetnames) - 3))
    wb.active = 0
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ====================================================================== Bericht (neu): kompakt plus Backup
BK_PREFIX = "BK "
GROSS_MARKE = "__GROSS__"  # Platzhalter in der Zelle, Inhalt steht in Teilen im Blatt 'BK _gross'
STUFEN_RANG = {"Angebot": 0, "Opportunity": 1, "Lead": 2}


def _titel(ws, titel: str, untertitel: str, breite: int) -> None:
    """Kopfzeile als dunkler Balken über die Tabellenbreite, darunter eine graue Erläuterung."""
    ws.sheet_view.showGridLines = False
    for col in range(1, breite + 1):
        ws.cell(1, col).fill = FILL["navy"]
        ws.cell(2, col).fill = FILL["navy"]
    ws["A1"] = titel
    ws["A1"].font = Font(name="Calibri", bold=True, size=16, color="FFFFFF")
    ws["A2"] = untertitel
    ws["A2"].font = Font(name="Calibri", size=10, color="DDE3F0")
    ws.row_dimensions[1].height = 26
    ws.row_dimensions[2].height = 18


def _abschnitt(ws, r: int, text: str) -> None:
    c = ws.cell(r, 1, text)
    c.font = Font(name="Calibri", bold=True, size=12, color=NAVY)
    ws.row_dimensions[r].height = 22


def _kopf(ws, r: int, spalten: list[str], rechts: set | None = None, mitte: set | None = None) -> None:
    """Kopfzeile: Text links, Zahlen rechts, Datum/KW mittig, damit Kopf und Werte bündig sind."""
    for i, h in enumerate(spalten, start=1):
        c = ws.cell(r, i, h)
        c.font = Font(name="Calibri", bold=True, color="FFFFFF", size=10)
        c.fill = FILL["navy"]
        h_ = "right" if rechts and i in rechts else "center" if mitte and i in mitte else "left"
        c.alignment = Alignment(horizontal=h_, vertical="center", wrap_text=True, indent=0)
    ws.row_dimensions[r].height = 30


def _zeile(ws, r: int, werte: list, formate: dict | None = None, zebra: bool = False, fett: bool = False) -> None:
    linie = Border(bottom=Side(style="thin", color="E4E4EC"))
    for i, v in enumerate(werte, start=1):
        c = ws.cell(r, i, v)
        c.font = F_BOLD if fett else F_TXT
        c.border = linie
        if zebra:
            c.fill = PatternFill("solid", fgColor="F6F7FB")
        if formate and i in formate:
            c.number_format = formate[i]
        if isinstance(v, (dt.date, dt.datetime)):
            c.alignment = Alignment(horizontal="center")
        elif i > 1 and v is not None and not isinstance(v, str):
            c.alignment = Alignment(horizontal="right")


def _ausl_fill(u):
    if u is None:
        return None
    if u > 1.0001:
        return PatternFill("solid", fgColor="F4C7C3")
    if u >= 0.8:
        return PatternFill("solid", fgColor="C9D6EE")
    if u >= 0.5:
        return PatternFill("solid", fgColor="E4EAF6")
    return PatternFill("solid", fgColor="F6F7FB")


def _druck(ws, quer: bool = True) -> None:
    ws.page_setup.orientation = "landscape" if quer else "portrait"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def build_report(cons: pd.DataFrame, projn: pd.DataFrame, ent: pd.DataFrame, mem: pd.DataFrame,
                 val: pd.DataFrame, akquise: pd.DataFrame, today: dt.date, titel: str,
                 dump: dict | None = None, bereich_kurz: dict | None = None) -> bytes:
    """Kompakter Bericht (Übersicht, Projekte, Wochenplan, Akquise, Planungsgüte) und hinten die vollständige
    Datensicherung (Blätter 'BK ...'), die sich über Verwaltung > Import wieder einspielen lässt."""
    bk = bereich_kurz or {}
    wb = Workbook()
    m0 = logic.monday(today)
    h4, h12 = m0 + dt.timedelta(days=27), m0 + dt.timedelta(weeks=12, days=-3)
    f12 = logic.build_fact(m0, h12, cons, ent)
    stats = logic.project_stats(projn.reset_index(), ent, mem, today)
    fut = ent[(ent["tag"] >= today) & ent["project_id"].notna()] if not ent.empty else ent
    fut_pids = set(fut["project_id"].astype(int)) if not fut.empty else set()
    lauf = stats[[bool(s.aktiv) and ((pd.notna(s.ende) and s.ende >= today) or s.id in fut_pids or s.offen > 0.01)
                  for s in stats.itertuples()]].sort_values(["kunde", "name"]) if not stats.empty else stats
    ak = akquise.copy() if akquise is not None else pd.DataFrame()
    if not ak.empty:
        ak["gew"] = ak["val_tage"].fillna(0) * ak["wahrscheinlichkeit"].fillna(0) / 100
    leiter = dict(zip(cons["id"], cons["name"]))
    stand = f"Stand {today:%d.%m.%Y} · KW {today.isocalendar().week:02d}"

    # ---------------- 1 Übersicht
    ws = wb.active
    ws.title = "Übersicht"
    _titel(ws, f"{titel} | Ressourcenplanung", f"{stand} · Werte in Beratertagen (1 BT = 8 h), Akquise in TEUR", 8)
    u4 = logic.kpi(f12[f12["tag"] <= h4]) if not f12.empty else None
    u12 = logic.kpi(f12) if not f12.empty else None
    kpis = [("Auslastung 4 Wochen", u4, "0%"), ("Auslastung 12 Wochen", u12, "0%"),
            ("Laufende Projekte", len(lauf), "0"),
            ("Restbudget BT", float(lauf["offen"].clip(lower=0).sum()) if not lauf.empty else 0.0, "0"),
            ("Akquise gewichtet TEUR", float(ak["gew"].sum()) if not ak.empty else 0.0, "#,##0")]
    for i, (lab, v, fmt) in enumerate(kpis):
        col = [1, 3, 4, 6, 7][i]
        c = ws.cell(4, col, lab)
        c.font = Font(name="Calibri", size=9, color=MID)
        c = ws.cell(5, col, v)
        c.font = Font(name="Calibri", bold=True, size=18, color=NAVY)
        c.number_format = fmt
        c.alignment = Alignment(horizontal="left")
    ws.row_dimensions[5].height = 28
    r = 7
    _abschnitt(ws, r, "Team: Auslastung und laufende Projekte")
    r += 1
    _kopf(ws, r, ["Mitarbeiter", "Bereich", "Position", "Auslastung 4 Wo.", "Auslastung 12 Wo.",
                  "Freie Tage 12 Wo.", "Wichtigste Projekte nächste 12 Wochen (BT)"], rechts={4, 5, 6})
    r += 1
    for i, c in enumerate(cons.itertuples()):
        f = f12[f12["consultant_id"] == c.id] if not f12.empty else f12
        a4 = logic.kpi(f[f["tag"] <= h4]) if not f.empty else None
        a12 = logic.kpi(f) if not f.empty else None
        frei = float(f["frei"].sum()) / H if not f.empty else 0.0
        fe = fut[(fut["consultant_id"] == c.id) & (fut["tag"] <= h12)] if not fut.empty else fut
        proj = (fe.groupby("project_id")["stunden"].sum() / H).sort_values(ascending=False) if not fe.empty else []
        txt = " · ".join(f"{projn.at[int(p), 'kunde']} {round(t, 1):g}".replace(".", ",")
                         for p, t in (list(proj.items())[:3] if len(proj) else []) if int(p) in projn.index)
        name = c.vollname if isinstance(c.vollname, str) and c.vollname else c.name
        _zeile(ws, r, [name, bk.get(getattr(c, "bereich", ""), getattr(c, "bereich", "")),
                       c.rolle if isinstance(c.rolle, str) else "", a4, a12, round(frei, 1), txt or "keine"],
               {4: "0%", 5: "0%", 6: "0.0"}, zebra=i % 2 == 1)
        for col, u in ((4, a4), (5, a12)):
            fl = _ausl_fill(u)
            if fl:
                ws.cell(r, col).fill = fl
        r += 1
    r += 1
    _abschnitt(ws, r, "Akquise nach Stufe")
    r += 1
    _kopf(ws, r, ["Stufe", "Themen", "Volumen TEUR", "Gewichtet TEUR"], rechts={2, 3, 4})
    r += 1
    for i, s_ in enumerate(["Angebot", "Opportunity", "Lead"]):
        z = ak[ak["stufe"] == s_] if not ak.empty else ak
        _zeile(ws, r, [s_, len(z), float(z["val_tage"].fillna(0).sum()) if not z.empty else 0.0,
                       float(z["gew"].sum()) if not z.empty else 0.0], {3: "#,##0", 4: "#,##0"}, zebra=i % 2 == 1)
        r += 1
    for col, w in zip("ABCDEFGH", (28, 16, 24, 14, 14, 14, 70, 4)):
        ws.column_dimensions[col].width = w
    _druck(ws)

    # ---------------- 2 Projekte
    w = wb.create_sheet("Projekte")
    _titel(w, f"{titel} | Laufende Projekte", f"{stand} · VAL ausstehend = vergangene Plantage ohne VAL · Restbudget = Budget "
                                             "minus VAL gebucht, VAL ausstehend und Geplant", 11)
    _kopf(w, 4, ["Kunde", "Projekt", "Leitung", "Start", "Ende", "Budget", "VAL gebucht", "VAL ausstehend",
                 "Geplant", "Restbudget", "Status"], rechts={6, 7, 8, 9, 10}, mitte={4, 5})
    r = 5
    for i, s in enumerate(lauf.itertuples() if not lauf.empty else []):
        _zeile(w, r, [s.kunde, s.name if s.name != s.kunde else "",
                      leiter.get(int(s.leiter_id), "") if pd.notna(getattr(s, "leiter_id", None)) else "",
                      s.start if pd.notna(s.start) else None, s.ende if pd.notna(s.ende) else None,
                      s.budget, s.gebucht, s.verg, s.geplant, s.offen,
                      "über Budget" if s.offen < -0.01 else "kein Budget" if s.budget <= 0.01 else
                      "voll verplant" if s.offen <= 0.01 else "noch verplanbar"],
               {4: "DD.MM.YY", 5: "DD.MM.YY", 6: "0.0", 7: "0.0", 8: "0.0", 9: "0.0", 10: "0.0"}, zebra=i % 2 == 1)
        if s.offen < -0.01:
            w.cell(r, 10).font = w.cell(r, 11).font = F_RED
        r += 1
    if not lauf.empty:
        _zeile(w, r, ["Summe", "", "", None, None, float(lauf["budget"].sum()), float(lauf["gebucht"].sum()),
                      float(lauf["verg"].sum()), float(lauf["geplant"].sum()), float(lauf["offen"].sum()), ""],
               {6: "0.0", 7: "0.0", 8: "0.0", 9: "0.0", 10: "0.0"}, fett=True)
        for col in range(1, 12):
            w.cell(r, col).border = Border(top=Side(style="medium", color=NAVY))
    for col, wd in zip("ABCDEFGHIJK", (24, 30, 10, 10, 10, 10, 10, 12, 12, 10, 14)):
        w.column_dimensions[col].width = wd
    w.freeze_panes = "A5"
    w.auto_filter.ref = f"A4:K{max(r - 1, 4)}"
    _druck(w)

    # ---------------- 3 Wochenplan
    w = wb.create_sheet("Wochenplan")
    wochen = [m0 + dt.timedelta(weeks=i) for i in range(12)]
    _titel(w, f"{titel} | Auslastung je Woche", f"{stand} · nächste 12 Wochen · Projekttage im Verhältnis zur "
                                                "verfügbaren Zeit", 14)
    _kopf(w, 4, ["Mitarbeiter", "Bereich"] + [f"KW {x.isocalendar().week:02d}\n{x:%d.%m.}" for x in wochen],
          mitte=set(range(3, 15)))
    fw = f12.assign(ws=f12["tag"].map(logic.monday)) if not f12.empty else f12
    r = 5
    for i, c in enumerate(cons.itertuples()):
        werte = [c.vollname if isinstance(c.vollname, str) and c.vollname else c.name,
                 bk.get(getattr(c, "bereich", ""), getattr(c, "bereich", ""))]
        us = []
        for x in wochen:
            f = fw[(fw["consultant_id"] == c.id) & (fw["ws"] == x)] if not fw.empty else fw
            us.append(logic.kpi(f) if not f.empty else None)
        _zeile(w, r, werte + [u if u is not None else "abw." for u in us],
               {k: "0%" for k in range(3, 15)})
        for j, u in enumerate(us):
            cell = w.cell(r, 3 + j)
            cell.alignment = Alignment(horizontal="center")
            fl = _ausl_fill(u)
            if fl:
                cell.fill = fl
            if u is None:
                cell.font = Font(name="Calibri", italic=True, size=9, color=GREY)
        r += 1
    w.cell(r + 1, 1, "Farben: hellblau ab 50 %, blau ab 80 %, rot über 100 % · abw. = ganze Woche abwesend").font = \
        Font(name="Calibri", italic=True, size=9, color=MID)
    w.column_dimensions["A"].width = 26
    w.column_dimensions["B"].width = 12
    for j in range(3, 15):
        w.column_dimensions[L(j)].width = 9
    w.freeze_panes = "C5"
    _druck(w)

    # ---------------- 4 Akquise
    w = wb.create_sheet("Akquise")
    _titel(w, f"{titel} | Akquise-Pipeline", f"{stand} · Volumen in TEUR · gewichtet = Volumen × Wahrscheinlichkeit",
           11)
    _kopf(w, 4, ["Kunde", "Thema", "Bereich", "Stufe", "Volumen TEUR", "Wahrsch.", "Gewichtet TEUR", "Manntage",
                 "Start", "Ende", "Team (fachlich passend)"], rechts={5, 6, 7, 8}, mitte={9, 10})
    r = 5
    if not ak.empty:
        aks = ak.assign(_s=ak["stufe"].map(STUFEN_RANG).fillna(9)).sort_values(["_s", "von"], na_position="last")
        for i, a in enumerate(aks.itertuples()):
            _zeile(w, r, [a.kunde, a.thema if isinstance(a.thema, str) else "",
                          bk.get(getattr(a, "bereich", ""), getattr(a, "bereich", "") or ""), a.stufe or "",
                          float(a.val_tage) if pd.notna(a.val_tage) else None,
                          float(a.wahrscheinlichkeit) / 100 if pd.notna(a.wahrscheinlichkeit) else None,
                          float(a.gew), float(a.mt_tage) if pd.notna(a.mt_tage) else None,
                          a.von if pd.notna(a.von) else None, a.bis if pd.notna(a.bis) else None,
                          (a.team or "").replace(",", ", ") if isinstance(a.team, str) else ""],
                   {5: "#,##0", 6: "0%", 7: "#,##0", 8: "0.0", 9: "DD.MM.YY", 10: "DD.MM.YY"}, zebra=i % 2 == 1)
            r += 1
        _zeile(w, r, ["Summe", "", "", "", float(ak["val_tage"].fillna(0).sum()), None, float(ak["gew"].sum()),
                      float(ak["mt_tage"].fillna(0).sum()), None, None, ""], {5: "#,##0", 7: "#,##0", 8: "0.0"},
               fett=True)
        for col in range(1, 12):
            w.cell(r, col).border = Border(top=Side(style="medium", color=NAVY))
    for col, wd in zip("ABCDEFGHIJK", (24, 30, 12, 13, 12, 9, 13, 10, 10, 10, 26)):
        w.column_dimensions[col].width = wd
    w.freeze_panes = "A5"
    _druck(w)

    # ---------------- 5 Planungsgüte (nur Matrix)
    _sheet_guete(wb, cons, projn, ent, val, today, titel)
    if "VAL Details" in wb.sheetnames:
        del wb["VAL Details"]
    wg = wb["Planungsgüte"]
    _titel(wg, f"{titel} | Planungsgüte", f"{stand} · 1 minus Abweichung Plan zu VAL je Projekt · 100 % = exakt wie "
                                         "geplant · lila ab 90 %, rot unter 75 %", 14)
    _druck(wg)

    # ---------------- 6 Datensicherung: alle Tabellen vollständig
    if dump:
        _bk_blaetter(wb, dump)

    wb.active = 0
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _bk_blaetter(wb, dump: dict) -> None:
    """Datensicherung: je Tabelle ein Blatt 'BK …' plus Übersicht 'BK Info'."""
    info = wb.create_sheet(f"{BK_PREFIX}Info")
    info.sheet_properties.tabColor = "999999"
    _titel(info, "Datensicherung", f"Erstellt {dt.datetime.now():%d.%m.%Y %H:%M} · vollständiger Datenstand der "
                                   "App", 4)
    info["A4"] = ("Die Blätter 'BK …' enthalten alle Tabellen der Datenbank unverändert (eine Zeile je "
                  "Datensatz). Wiederherstellen: App > Verwaltung > Import, diese Datei hochladen.")
    info["A4"].font = F_TXT
    info["A4"].alignment = Alignment(wrap_text=True, vertical="top")
    info.merge_cells("A4:D5")
    info.row_dimensions[4].height = 30
    _kopf(info, 7, ["Tabelle", "Datensätze", "Blatt", "Hinweis"])
    r = 8
    gross = []
    for t, df in dump.items():
        hinweis = ""
        sh = wb.create_sheet(f"{BK_PREFIX}{t}"[:31])
        sh.sheet_properties.tabColor = "BBBBBB"
        cols = list(df.columns)
        sh.append(cols)
        for c in sh[1]:
            c.font, c.fill = F_HEAD, FILL["mid"]
        n_lang = 0
        for len_rows, row in enumerate(df.itertuples(index=False)):
            out = []
            for v in row:
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    out.append(None)
                elif isinstance(v, str) and len(v) > 32000:  # Excel-Grenze je Zelle: in Teilen extra sichern
                    out.append(GROSS_MARKE)
                    gross.append((t, len_rows, cols[len(out) - 1], v))
                    n_lang += 1
                elif hasattr(v, "item"):
                    out.append(v.item())
                elif isinstance(v, (dt.date, dt.datetime)):
                    out.append(v.isoformat())
                else:
                    out.append(v)
            sh.append(out)
        if n_lang:
            hinweis = f"{n_lang} große Werte (Logos, Folienmaster) im Blatt „{BK_PREFIX}_gross“"
        sh.freeze_panes = "A2"
        for j, c in enumerate(cols, start=1):
            sh.column_dimensions[L(j)].width = min(max(len(str(c)) + 4, 12), 40)
        _zeile(info, r, [t, len(df), sh.title, hinweis])
        r += 1
    for col, wd in zip("ABCD", (22, 12, 24, 40)):
        info.column_dimensions[col].width = wd
    if gross:  # große Texte in 30.000-Zeichen-Teilen: Tabelle, Zeile, Spalte, Teil, Text
        sg = wb.create_sheet(f"{BK_PREFIX}_gross")
        sg.sheet_properties.tabColor = "DDDDDD"
        sg.append(["tabelle", "zeile", "spalte", "teil", "text"])
        for t, zeile, sp, v in gross:
            for k in range(0, len(v), 30000):
                sg.append([t, zeile, sp, k // 30000, v[k:k + 30000]])


def datensicherung_xlsx(dump: dict) -> bytes:
    """Reine Datensicherung als Excel (nur die Blätter 'BK …'), jederzeit erstellbar und über Verwaltung > Import
    wiederherstellbar."""
    wb = Workbook()
    wb.remove(wb.active)
    _bk_blaetter(wb, dump)
    wb.active = 0
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def read_backup(file) -> dict | None:
    """Liest die Datensicherung aus einem Bericht. Rückgabe {tabelle: DataFrame} oder None, wenn keine enthalten."""
    from openpyxl import load_workbook
    wb = load_workbook(file, read_only=True, data_only=True)
    if f"{BK_PREFIX}Info" not in wb.sheetnames:
        return None
    out = {}
    for name in wb.sheetnames:
        if not name.startswith(BK_PREFIX) or name == f"{BK_PREFIX}Info":
            continue
        rows = list(wb[name].iter_rows(values_only=True))
        if not rows:
            continue
        kopf = [str(c) for c in rows[0] if c is not None]
        daten = [list(r[:len(kopf)]) for r in rows[1:] if any(v is not None for v in r)]
        out[name[len(BK_PREFIX):]] = pd.DataFrame(daten, columns=kopf)
    gross = out.pop("_gross", None)
    if gross is not None and len(gross):  # große Werte aus den Teilen wieder zusammensetzen
        for (t, zeile, sp), g in gross.groupby(["tabelle", "zeile", "spalte"]):
            if t in out and sp in out[t].columns and int(zeile) < len(out[t]):
                out[t].at[int(zeile), sp] = "".join(str(x or "") for x in g.sort_values("teil")["text"])
    for t, df in out.items():  # nicht wiederherstellbare Platzhalter leeren
        out[t] = df.replace({GROSS_MARKE: None})
    return out


# ====================================================================== Projektplan als PDF (für den Kunden)
def _wp_logo_datei() -> bytes | None:
    """W&P-Logo aus dem Repository (wp_logo.png neben dieser Datei), falls in der App keins hochgeladen ist."""
    import os
    pfad = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wp_logo.png")
    try:
        with open(pfad, "rb") as f:
            return f.read()
    except OSError:
        return None


def projektplan_pdf(kunde: str, projekt: str, team: list, wochen: list, phasen, meilensteine, themen,
                    praesenz: dict, kunde_logo: bytes | None, wp_logo: bytes | None, stand,
                    feiertag=None) -> bytes:
    """Kundenfertiger Projektplan im W&P-Stil, DIN A4 hoch: Eckdaten (Team, Phasen, Meilensteine) und
    Wochenplan je KW mit Themen, Vor-Ort-Tagen je Berater und Meilensteinen.
    Enthält bewusst keine Budgets, Tagessätze oder Eurowerte."""
    import datetime as _dt
    import io
    import tempfile
    from xml.sax.saxutils import escape
    from PIL import Image as _Im, ImageDraw as _Dr
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas as _canvas
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    wp_logo = wp_logo or _wp_logo_datei()
    NAVY, MID, LILAC = colors.HexColor("#000055"), colors.HexColor("#6688BB"), colors.HexColor("#E4E4F6")
    GREY, LINIE = colors.HexColor("#7A7A8C"), colors.HexColor("#DADAE6")
    W, H = A4
    RAND = 18 * mm
    BREITE = W - 2 * RAND

    def ps(name, **kw):
        base = dict(fontName="Helvetica", fontSize=8.5, leading=11, textColor=NAVY)
        base.update(kw)
        return ParagraphStyle(name, **base)
    s_txt = ps("txt")
    s_grau = ps("grau", fontSize=7.2, leading=9.2, textColor=GREY)
    s_kopf = ps("kopf", fontName="Helvetica-Bold", fontSize=6.8, leading=8, textColor=GREY)
    s_kw = ps("kw", fontName="Helvetica-Bold", fontSize=9.5, leading=11)
    s_abschnitt = ps("ab", fontName="Helvetica-Oblique", fontSize=10.5, leading=13, textColor=MID)
    s_eck_kopf = ps("ek", fontName="Helvetica-Bold", fontSize=7, leading=9, textColor=MID)
    s_phase = ps("ph", fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=NAVY)

    def wo(d):
        return d - _dt.timedelta(days=d.weekday())

    def logo_oben_rechts(sl):
        """Kundenlogo auf Inhaltsfolien oben rechts, bündig zum rechten Rand, neben dem Titel."""
        if kunde_logo:
            bild(sl, kunde_logo, 12.93, 0.32, 1.3, 0.6, rechts=True)

    def kw(d):
        return d.isocalendar().week

    wt = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

    def _raute() -> str:
        im = _Im.new("RGBA", (64, 64), (0, 0, 0, 0))
        _Dr.Draw(im).polygon([(32, 2), (62, 32), (32, 62), (2, 32)], fill="#000055")
        f = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        im.save(f, format="PNG")
        f.close()
        return f.name
    RAUTE = f"<img src='{_raute()}' width='6' height='6' valign='0'/>"

    def P(t, st_=s_txt):
        return Paragraph(escape(str(t or "")).replace("\n", "<br/>"), st_)

    def abschnitt(titel):
        return [Paragraph(escape(titel), s_abschnitt), Spacer(1, 1.5 * mm),
                Table([[""]], colWidths=[BREITE], rowHeights=[0.6],
                      style=[("LINEABOVE", (0, 0), (-1, -1), 0.6, MID)]),
                Spacer(1, 3 * mm)]

    # ---------------- Daten aufbereiten
    namen = {cid: n for cid, n, _ in team}
    ph_liste = []
    for ph in (phasen.itertuples() if len(phasen) else []):
        if ph.von is None and ph.bis is None:
            continue
        ph_liste.append((str(ph.name), wo(ph.von) if ph.von is not None else wochen[0],
                         wo(ph.bis) if ph.bis is not None else wochen[-1]))
    ms_liste = sorted([m for m in (meilensteine.itertuples() if len(meilensteine) else []) if m.datum is not None],
                      key=lambda m: m.datum)
    ms_je_woche = {}
    for m in ms_liste:
        ms_je_woche.setdefault(wo(m.datum), []).append(m)
    th_je_woche = {}
    for t in (themen.itertuples() if len(themen) else []):
        if t.woche is not None:
            th_je_woche.setdefault(wo(t.woche), []).append(t)
    # Zeitraum: geplanter Zeitraum, erweitert um Inhalte außerhalb
    alle = set(wochen) | set(th_je_woche) | set(ms_je_woche)
    w0, w1 = min(alle), max(alle)
    wochen = [w0 + _dt.timedelta(weeks=i) for i in range((w1 - w0).days // 7 + 1)]

    def phase_von(w):
        return next((n for n, a, b in ph_liste if a <= w <= b), "")

    titel = kunde + (f" · {projekt}" if projekt else "")
    laufzeit = (f"KW {kw(wochen[0]):02d}/{wochen[0].isocalendar().year} bis "
                f"KW {kw(wochen[-1]):02d}/{wochen[-1].isocalendar().year}")

    # ---------------- Seitenrahmen mit „Seite x von y“
    def bild(c, data, x, y_top, h_max, w_max, rechts=False):
        try:
            img = ImageReader(io.BytesIO(data))
            iw, ih = img.getSize()
            f = min(h_max / ih, w_max / iw)
            c.drawImage(img, (x - iw * f) if rechts else x, y_top - ih * f, iw * f, ih * f, mask="auto")
            return True
        except Exception:
            return False

    class Rahmen(_canvas.Canvas):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self._seiten = []

        def showPage(self):
            self._seiten.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            n = len(self._seiten)
            for zustand in self._seiten:
                self.__dict__.update(zustand)
                self._zeichnen(n)
                super().showPage()
            super().save()

        def _zeichnen(self, n):
            self.saveState()
            top = H - 12 * mm
            if not (wp_logo and bild(self, wp_logo, RAND, top, 12 * mm, 52 * mm)):
                self.setFillColor(NAVY)
                self.setFont("Times-Bold", 12)
                self.drawString(RAND, top - 8 * mm, "Dr. Wieselhuber & Partner GmbH")
            if kunde_logo:
                bild(self, kunde_logo, W - RAND, top, 11 * mm, 40 * mm, rechts=True)
            if self._pageNumber > 1:
                self.setFont("Helvetica", 7.5)
                self.setFillColor(GREY)
                self.drawRightString(W - RAND, top - 16 * mm, f"Projektplan {titel}")
                self.setStrokeColor(LINIE)
                self.setLineWidth(0.5)
                self.line(RAND, top - 18 * mm, W - RAND, top - 18 * mm)
            self.setStrokeColor(LINIE)
            self.setLineWidth(0.5)
            self.line(RAND, 14 * mm, W - RAND, 14 * mm)
            self.setFont("Helvetica", 7)
            self.setFillColor(GREY)
            self.drawString(RAND, 10 * mm, f"Dr. Wieselhuber & Partner GmbH  ·  Vertraulich  ·  Stand {stand:%d.%m.%Y}")
            self.drawRightString(W - RAND, 10 * mm, f"Seite {self._pageNumber} von {n}")
            self.restoreState()

    buf = io.BytesIO()
    # Rahmen von ReportLab hat 6 pt Innenabstand: Ränder so setzen, dass Text und Tabellen bündig bei RAND stehen
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=RAND - 6, rightMargin=RAND - 6, topMargin=36 * mm,
                            bottomMargin=20 * mm, title=f"Projektplan {titel}", author="Dr. Wieselhuber & Partner")
    story = []

    # ---------------- Titel
    story += [Paragraph("Projektplan", ps("t1", fontName="Helvetica-Bold", fontSize=20, leading=24)),
              Paragraph(escape(titel), ps("t2", fontSize=13, leading=17)),
              Spacer(1, 1.5 * mm),
              Paragraph(f"Laufzeit {laufzeit}  ·  Stand {stand:%d.%m.%Y}", s_grau),
              Spacer(1, 7 * mm)]

    # ---------------- Eckdaten: Team, Phasen, Meilensteine
    # Einheitliche Bereichsüberschriften wie beim Wochenplan: kursiv Mittelblau mit Linie darunter
    sp_team = []
    for _, n, r in team:
        sp_team.append(Paragraph(f"{escape(n)}<br/><font size=7.2 color='#7A7A8C'>{escape(r)}</font>",
                                 ps("tm", leading=10.5, spaceAfter=3)))
    sp_ph = []
    for n, a, b in ph_liste:
        sp_ph.append(Paragraph(f"{escape(n)}<br/><font size=7.2 color='#7A7A8C'>KW {kw(a):02d} bis KW {kw(b):02d}"
                               f"  ·  {a:%d.%m.} bis {b + _dt.timedelta(days=4):%d.%m.%Y}</font>",
                               ps("pp", leading=10.5, spaceAfter=3)))
    if not ph_liste:
        sp_ph.append(P("Noch nicht festgelegt", s_grau))
    sp_ms = []
    for m in ms_liste:
        name = escape(_t(m.titel) or str(m.typ))
        art = f"{escape(str(m.typ))}  ·  " if _t(m.titel) else ""
        sp_ms.append(Paragraph(f"{RAUTE}&nbsp; {name}<br/><font size=7.2 color='#7A7A8C'>"
                               f"{art}{wt[m.datum.weekday()]} {m.datum:%d.%m.%Y}  ·  KW {kw(m.datum):02d}</font>",
                               ps("mm", leading=10.5, spaceAfter=3)))
    if not ms_liste:
        sp_ms.append(P("Noch nicht festgelegt", s_grau))
    halb = -(-len(sp_ms) // 2) if len(ms_liste) > 5 else len(sp_ms)  # ab 6 Meilensteinen zwei Spalten
    ms_l, ms_r = sp_ms[:halb], sp_ms[halb:]
    LUECKE = 6 * mm
    rest = BREITE - 2 * LUECKE
    breiten = [rest * 0.24, LUECKE, rest * 0.33, LUECKE, rest * 0.215, rest * 0.215]
    kopf = [Paragraph("Projektteam W&amp;P", s_abschnitt), "", Paragraph("Projektphasen", s_abschnitt), "",
            Paragraph("Meilensteine", s_abschnitt), ""]
    inhalt = [sp_team, "", sp_ph, "", ms_l, ms_r]
    eck_stil = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("SPAN", (4, 0), (5, 0)),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 4), ("TOPPADDING", (0, 1), (-1, 1), 6),
                ("LINEBELOW", (0, 0), (0, 0), 0.6, MID), ("LINEBELOW", (2, 0), (2, 0), 0.6, MID),
                ("LINEBELOW", (4, 0), (5, 0), 0.6, MID), ("RIGHTPADDING", (4, 1), (4, 1), 8)]
    if not ms_r:  # eine Spalte Meilensteine: volle Breite nutzen
        eck_stil.append(("SPAN", (4, 1), (5, 1)))
    story.append(Table([kopf, inhalt], colWidths=breiten, style=eck_stil))
    story.append(Spacer(1, 8 * mm))

    # ---------------- Wochenplan
    story += abschnitt("Wochenplan")
    cw = [BREITE * x for x in (0.135, 0.465, 0.19, 0.21)]
    daten = [[P("WOCHE", s_kopf), P("THEMEN", s_kopf), P("VOR ORT", s_kopf), P("MEILENSTEIN", s_kopf)]]
    stil = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LINEBELOW", (0, 0), (-1, 0), 0.8, NAVY),
            ("VALIGN", (0, 1), (-1, -1), "MIDDLE")]  # Woche, Themen, Vor Ort und Meilenstein mittig zur Zeile
    letzte_phase = None
    for w in wochen:
        hat_vo = any(ww == w and t > 0 and c in namen for (c, ww), t in praesenz.items())
        if not (th_je_woche.get(w) or ms_je_woche.get(w) or hat_vo):
            continue  # leere Wochen erscheinen im PDF nicht
        ph = phase_von(w)
        if ph and ph != letzte_phase:
            r = len(daten)
            a, b = next((a, b) for n, a, b in ph_liste if n == ph and a <= w <= b)
            daten.append([Paragraph(f"PHASE  {escape(ph.upper())}<font name='Helvetica' color='#6688BB'>"
                                    f"&nbsp;&nbsp;·&nbsp;&nbsp;KW {kw(a):02d} bis KW {kw(b):02d}</font>", s_phase),
                          "", "", ""])
            stil += [("SPAN", (0, r), (-1, r)), ("BACKGROUND", (0, r), (-1, r), LILAC),
                     ("TOPPADDING", (0, r), (-1, r), 3.5), ("BOTTOMPADDING", (0, r), (-1, r), 3.5)]
        letzte_phase = ph or letzte_phase
        r = len(daten)
        zelle_kw = [Paragraph(f"KW {kw(w):02d}", s_kw),
                    Paragraph(f"{w:%d.%m.} bis {w + _dt.timedelta(days=4):%d.%m.}",
                              ps("kwd", fontSize=6.6, leading=8.5, textColor=GREY))]
        th = th_je_woche.get(w, [])
        zelle_th = []
        for t in th:
            zusatz = "  ·  ".join(x for x in (_t(t.typ), namen.get(int(t.verantwortlich_id), "")
                                               if t.verantwortlich_id is not None and t.verantwortlich_id == t.verantwortlich_id
                                               else "", (f"mit {_t(t.teilnehmer)}" if _t(t.teilnehmer) else "")) if x)
            zelle_th.append(Paragraph(escape(_t(t.thema)), ps("th", leading=10.5)))
            if zusatz:
                zelle_th.append(Paragraph(escape(zusatz), ps("thz", fontSize=7, leading=9, textColor=GREY,
                                                             spaceAfter=3)))
            else:
                zelle_th.append(Spacer(1, 2))
        if not zelle_th:
            zelle_th = [P("", s_grau)]
        vo = [(namen[c], t) for (c, ww), t in praesenz.items() if ww == w and t > 0 and c in namen]
        vo.sort(key=lambda x: list(namen.values()).index(x[0]))
        zelle_vo = [Paragraph(f"{escape(n)} <font color='#6688BB'><b>{str(f'{t:g}').replace('.', ',')} T</b></font>",
                              ps("vo", leading=10.5)) for n, t in vo] or [P("", s_grau)]
        zelle_ms = [Paragraph(f"{RAUTE}&nbsp; {escape(_t(m.titel) or str(m.typ))}<br/>"
                              f"<font size=7 color='#7A7A8C'>{wt[m.datum.weekday()]} {m.datum:%d.%m.}</font>",
                              ps("msz", fontSize=8, leading=10, spaceAfter=2)) for m in ms_je_woche.get(w, [])] or [P("")]
        daten.append([zelle_kw, zelle_th, zelle_vo, zelle_ms])
        stil.append(("LINEBELOW", (0, r), (-1, r), 0.4, LINIE))
        if vo:
            stil.append(("LINEBEFORE", (0, r), (0, r), 2.2, MID))
    story.append(Table(daten, colWidths=cw, style=TableStyle(stil), repeatRows=1))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(
        "<font color='#6688BB'><b>|</b></font>&nbsp; Woche mit Präsenz vor Ort  ·  "
        "T = geplante Tage vor Ort je Berater  ·  Themen ohne Uhrzeit, die Terminierung erfolgt in Abstimmung mit "
        "dem Projektteam", s_grau))

    doc.build(story, canvasmaker=Rahmen)
    return buf.getvalue()


def _t(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def _kurz_ms(typ: str, titel: str | None) -> str:
    titel = _t(titel)
    k = {"Lenkungsausschuss": "LA", "Abschlusspräsentation": "Abschluss", "Kick-off": "Kick-off"}.get(typ, typ)
    k = (titel or k) if len(titel or "") <= 12 else k
    return k if len(k) <= 16 else k[:15].rstrip() + "…"


def _wt(d) -> str:
    return ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][d.weekday()]


# ====================================================================== Projektplan als PowerPoint (W&P-Folienmaster)
PPT_FARBEN = {"navy": "000055", "mid": "6688BB", "light": "BBCCEE", "lilac": "E4E4F6", "grey": "999999",
              "lgrey": "D2D2D2", "xl": "EBEBEB", "rot": "C00000"}
PPT_FORMAT = {"Vor Ort": ("000055", "FFFFFF"), "Remote": ("BBCCEE", "000055"), "W&P intern": ("D2D2D2", "000055")}
_MONATE = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
_MONATE_LANG = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
                "November", "Dezember"]
_TAGE_LANG = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag"]


from types import SimpleNamespace as _SN  # noqa: E402

EXPORT_STAND = "v102"  # app.py lädt das Modul neu, wenn hier ein anderer Stand steht als erwartet


def _zeilen(text: str, breite: float, groesse: int = 10) -> int:
    """Geschätzte Zeilenzahl bei Wortumbruch in einer Box gegebener Breite (Zoll)."""
    zpl = max(4, int((breite - 0.1) * 72 / (groesse * 0.53)))
    n, akt = 1, 0
    for wort in str(text).split():
        l_ = len(wort)
        if akt == 0:
            akt = l_
        elif akt + 1 + l_ <= zpl:
            akt += 1 + l_
        else:
            n += 1
            akt = l_
        while akt > zpl:
            n += 1
            akt -= zpl
    return n


def _groesse(text: str, breite: float, hoehe: float, start: int = 10, minimum: int = 8) -> int:
    """Größte Schrift (Standard 10), bei der der vollständige Text in die Box passt; nie kürzen."""
    for g in range(start, minimum - 1, -1):
        if _zeilen(text, breite, g) * g * 1.18 / 72 <= hoehe + 0.02:
            return g
    return minimum


def _passt(text: str, breite: float, hoehe: float, zeilen_max: int | None = None, groesse: int = 10) -> str:
    """Text so kürzen, dass er bei fester Schriftgröße in eine Box passt (Zeilenumbruch nach Wörtern)."""
    zpl = max(4, int((breite - 0.1) * 72 / (groesse * 0.53)))
    zeilen = zeilen_max or max(1, int((hoehe + 0.04) * 72 / (groesse * 1.15)))
    out, akt = [], ""
    for wort in str(text).split():
        while len(wort) > zpl:  # überlange Wörter hart trennen
            if akt:
                out.append(akt)
                akt = ""
            out.append(wort[:zpl])
            wort = wort[zpl:]
        if not akt:
            akt = wort
        elif len(akt) + 1 + len(wort) <= zpl:
            akt += " " + wort
        else:
            out.append(akt)
            akt = wort
    if akt:
        out.append(akt)
    if len(out) <= zeilen:
        return str(text)
    rest = out[:zeilen]
    letzte = rest[-1]
    rest[-1] = (letzte[:zpl - 1] if len(letzte) >= zpl else letzte) + "…"
    return " ".join(rest)


def _theme_ohne_schatten(prs) -> None:
    """Schatten und Effekte aus dem Theme des Folienmasters entfernen, damit keine Form einen Schatten erbt."""
    from lxml import etree
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    for m in prs.slide_masters:
        try:
            tp = m.part.part_related_by(RT.THEME)
            root = etree.fromstring(tp.blob)
        except Exception:
            continue
        for tag in ("outerShdw", "innerShdw", "prstShdw", "reflection", "glow", "softEdge", "scene3d", "sp3d"):
            for el in list(root.iter(ns + tag)):
                el.getparent().remove(el)
        tp._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def projektplan_pptx(master: bytes | None, kunde: str, projekt: str, team: list, phasen, meilensteine,
                     detail_wochen: list, bloecke, vorort: dict, namen: dict, kunde_logo: bytes | None, stand,
                     feiertag=None, orte: dict | None = None, abwesend: dict | None = None) -> bytes:
    """Projektplan als PowerPoint im W&P-Folienmaster: Titelfolie, Grobplan (Phasen, Meilensteine, Team),
    Wochenplanung im Raster Montag bis Freitag (je Folie bis zu 4 Wochen) und Abschlussseite.
    vorort: {datum: [consultant_id, ...]} Tage mit W&P vor Ort für das Projekt (aus der Kapazitätsplanung).
    Alles bleibt in PowerPoint editierbar. Keine Budgets, Tagessätze oder Eurowerte."""
    import datetime as _dt
    import io
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Inches, Pt

    prs = Presentation(io.BytesIO(master)) if master else Presentation()
    _theme_ohne_schatten(prs)
    if not master:
        prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    # Beispielfolien des Masters entfernen, Layouts und Theme bleiben
    sld_ids = prs.slides._sldIdLst
    for sid in list(sld_ids):
        prs.part.drop_rel(sid.get(qn("r:id")))
        sld_ids.remove(sid)

    def layout(*namen_):
        for n in namen_:
            for l_ in prs.slide_layouts:
                if l_.name.lower() == n.lower():
                    return l_
        return prs.slide_layouts[min(5, len(prs.slide_layouts) - 1)] if not master else prs.slide_layouts[1]

    def rgb(h):
        return RGBColor.from_string(h)

    def text(sl, x, y, w, h, t, size=10, bold=False, color="000055", align=PP_ALIGN.LEFT, italic=False,
             anchor=MSO_ANCHOR.TOP, name=None):
        tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        if name:
            tb.name = name
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = anchor
        zeilen = t if isinstance(t, list) else [t]
        for i, z in enumerate(zeilen):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = align
            teile = z if isinstance(z, list) else [(z, {})]
            for tx, opt in teile:
                r = p.add_run()
                r.text = tx
                r.font.size = Pt(opt.get("size", size))
                r.font.bold = opt.get("bold", bold)
                r.font.italic = opt.get("italic", italic)
                r.font.color.rgb = rgb(opt.get("color", color))
        return tb

    def box(sl, x, y, w, h, fill, line=None, shape=MSO_SHAPE.RECTANGLE, name=None):
        s = sl.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
        if name:
            s.name = name
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(fill)
        if line:
            s.line.color.rgb = rgb(line)
            s.line.width = Pt(0.75)
        else:
            s.line.fill.background()
        s.shadow.inherit = False
        return s

    def box_text(s, t, size=9, color="FFFFFF", bold=False, align=PP_ALIGN.CENTER, rand=0.02):
        tf = s.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(0.05)
        tf.margin_top = tf.margin_bottom = Inches(rand)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.alignment = align
        teile = t if isinstance(t, list) else [(t, {})]
        for tx, opt in teile:
            r = p.add_run()
            r.text = tx
            r.font.size = Pt(opt.get("size", size))
            r.font.bold = opt.get("bold", bold)
            r.font.color.rgb = rgb(opt.get("color", color))

    def linie(sl, x0, y0, x1, y1, color="000055", breite=1.0, gestrichelt=False):
        c = sl.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x0), Inches(y0), Inches(x1), Inches(y1))
        c.line.color.rgb = rgb(color)
        c.line.width = Pt(breite)
        if gestrichelt:
            ln = c.line._get_or_add_ln()
            d = ln.makeelement(qn("a:prstDash"), {"val": "dash"})
            ln.append(d)
        return c

    def titel(sl, fett, rest):
        t = sl.shapes.title
        if t is None:
            text(sl, 1.0, 0.3, 11.9, 0.6, [[(fett, {"bold": True, "size": 20}), (f" | {rest}", {"size": 20})]])
            return
        tf = t.text_frame
        tf.clear()
        p = tf.paragraphs[0]
        r1 = p.add_run()
        r1.text = fett
        r1.font.bold = True
        r2 = p.add_run()
        r2.text = f" | {rest}"
        r2.font.bold = False

    def ueberschrift(sl, x, y, w, t):  # Spaltenüberschrift im Master-Stil: kursiv Mittelblau mit Linie
        text(sl, x, y, w, 0.28, t, size=12, bold=True, italic=True, color=PPT_FARBEN["mid"])
        linie(sl, x, y + 0.3, x + w, y + 0.3, PPT_FARBEN["navy"], 1.5)

    def bild(sl, data, x, y, w_max, h_max, rechts=False):
        try:
            from PIL import Image as _Im
            im = _Im.open(io.BytesIO(data))
            f = min(w_max / im.width, h_max / im.height)
            w, h = im.width * f, im.height * f
            sl.shapes.add_picture(io.BytesIO(data), Inches(x - w if rechts else x), Inches(y), Inches(w), Inches(h))
        except Exception:
            pass

    def logo_oben_rechts(sl):
        """Kundenlogo auf Inhaltsfolien oben rechts, bündig zum rechten Rand, neben dem Titel."""
        if kunde_logo:
            bild(sl, kunde_logo, 12.93, 0.32, 1.3, 0.6, rechts=True)

    def kw(d):
        return d.isocalendar().week

    def wo(d):
        return d - _dt.timedelta(days=d.weekday())

    titel_kurz = kunde + (f" · {projekt}" if projekt else "")

    # ---------------- 1 Titelfolie
    tl = layout("Titelfolie", "Title Slide")
    sl = prs.slides.add_slide(tl)
    for ph in list(sl.placeholders):
        idx = ph.placeholder_format.idx
        if idx == 0:
            ph.text_frame.text = "Projektplan"
        elif idx == 1:
            ph.text_frame.text = titel_kurz
        elif idx == 13:
            ph.text_frame.text = f"München, {stand.day}. {_MONATE_LANG[stand.month - 1]} {stand.year}"
        else:
            ph._element.getparent().remove(ph._element)  # Bildplatzhalter: Kundenlogo wird frei platziert
    if kunde_logo:
        bild(sl, kunde_logo, 10.9, 2.75, 1.9, 0.8)

    # ---------------- 2 Grobplan: Phasen, Meilensteine, Projektteam
    sl = prs.slides.add_slide(layout("Nur Titel", "Title Only"))
    titel(sl, "Projektplan", "Phasen, Meilensteine und Projektteam im Überblick")
    logo_oben_rechts(sl)
    ph_liste = [(str(p.name), wo(p.von) if p.von is not None else None, wo(p.bis) if p.bis is not None else None)
                for p in (phasen.itertuples() if len(phasen) else [])]
    ms_liste = sorted([m for m in (meilensteine.itertuples() if len(meilensteine) else []) if m.datum is not None],
                      key=lambda m: m.datum)
    tage = [d for _, a, b in ph_liste for d in (a, b) if d] + [m.datum for m in ms_liste] + list(detail_wochen)
    g0 = wo(min(tage)) if tage else wo(stand)
    g1 = wo(max(tage)) + _dt.timedelta(days=6) if tage else g0 + _dt.timedelta(weeks=12)
    ph_liste = [(n, a or g0, b or wo(g1)) for n, a, b in ph_liste]
    X0, X1 = 0.37, 9.55
    spanne = (g1 - g0).days + 1

    def xpos(d):
        return X0 + (X1 - X0) * ((d - g0).days / spanne)
    ueberschrift(sl, X0, 1.2, X1 - X0, "Zeitplan")
    # Monatsraster
    y_m = 1.62
    monatslinien = []
    m_ = _dt.date(g0.year, g0.month, 1)
    while m_ <= g1:
        nxt = _dt.date(m_.year + (m_.month == 12), m_.month % 12 + 1, 1)
        a, b = max(m_, g0), min(nxt - _dt.timedelta(days=1), g1)
        if xpos(b) - xpos(a) >= 0.45:
            text(sl, xpos(a), y_m, xpos(b) - xpos(a), 0.22, f"{_MONATE[m_.month - 1]} {str(m_.year)[2:]}",
                 size=9 if xpos(b) - xpos(a) >= 0.6 else 7, bold=True, align=PP_ALIGN.CENTER)
        if m_ > g0:
            monatslinien.append(xpos(m_))
        m_ = nxt
    linie(sl, X0, y_m + 0.27, X1, y_m + 0.27, PPT_FARBEN["navy"], 0.75)
    y_ms_vorab = max(2.05 + len(ph_liste) * (min(0.42, 2.3 / max(1, len(ph_liste)) - 0.08) + 0.08) + 0.3, 4.1)
    for xm in monatslinien:  # Monatslinien zuerst zeichnen: Phasenpfeile und Rauten liegen davor
        linie(sl, xm, y_m, xm, y_ms_vorab + 0.13, PPT_FARBEN["lgrey"], 0.5)
    # Phasen
    y = 2.05
    h_ph = min(0.42, 2.3 / max(1, len(ph_liste)) - 0.08)
    NB = "\u00a0"  # geschütztes Leerzeichen: „KW 27 bis KW 39“ bricht nicht mitten im Zeitraum um
    for i, (n, a, b) in enumerate(ph_liste):
        kw_txt = f"KW{NB}{kw(a):02d}{NB}bis{NB}KW{NB}{kw(b):02d}"
        breite = max(0.3, xpos(b + _dt.timedelta(days=5)) - xpos(a))  # Pfeil exakt so lang wie die Phase
        s = box(sl, xpos(a), y, breite, h_ph,
                PPT_FARBEN["navy"] if i % 2 == 0 else PPT_FARBEN["mid"], shape=MSO_SHAPE.PENTAGON, name=f"Phase {n}")
        try:
            s.adjustments[0] = min(0.5, 0.18 / max(0.3, s.width / 914400) * (s.width / max(1, s.height)))
        except Exception:
            pass
        bw_ = breite - 0.2
        if _zeilen(f"{n}   {kw_txt}", bw_) == 1:  # eine Zeile: Name und Zeitraum nebeneinander
            box_text(s, [(n, {"bold": True}), (f"   {kw_txt}", {"size": 10})], size=10, rand=0)
        else:  # umbrechen und notfalls kleiner, nie über die Phase hinaus und ohne Wörter zu zerteilen
            g_, kw_ = 5, kw_txt.replace(NB, " ")
            for kw_try in (kw_txt, kw_txt.replace(NB, " ")):
                ok_ = next((g for g in range(10, 4, -1)
                            if _zeilen(f"{n} {kw_try}", bw_, g) <= max(1, int((h_ph - 0.02) * 72 / (g * 1.15)))
                            and max(len(x_) for x_ in f"{n} {kw_try}".split()) * g * 0.55 / 72 <= bw_ - 0.04), None)
                if ok_:
                    g_, kw_ = ok_, kw_try
                    break
            s.text_frame.margin_left = s.text_frame.margin_right = Inches(0.02)
            box_text(s, [(n, {"bold": True, "size": g_}), (f" {kw_}", {"size": g_})], size=g_, rand=0)
            s.text_frame.margin_left = Inches(0.02)
            s.text_frame.margin_right = Inches(0.02)
        y += h_ph + 0.08
    # Meilensteine: nummerierte Rauten auf der Zeitachse, Beschriftung als ruhige Liste darunter
    y_ms = max(y + 0.3, 4.1)
    text(sl, X0, y_ms - 0.34, 3, 0.22, "Meilensteine", size=10, bold=True, color=PPT_FARBEN["mid"])
    linie(sl, X0, y_ms + 0.13, X1, y_ms + 0.13, PPT_FARBEN["navy"], 0.75)
    gruppen = {}  # Meilensteine am selben Tag teilen sich eine Raute
    for m in ms_liste:
        n_ = m.titel if isinstance(m.titel, str) and m.titel.strip() else str(m.typ)
        gruppen.setdefault(m.datum, []).append(n_)
    RAUTE = 0.27
    x_vor = -9.0
    eintraege = []
    for nr, (datum, namen_ms) in enumerate(sorted(gruppen.items()), start=1):
        x = max(xpos(datum), x_vor + RAUTE + 0.02)  # eng beieinander: minimal nach rechts rücken
        x_vor = x
        r_ = box(sl, x - RAUTE / 2, y_ms + 0.13 - RAUTE / 2, RAUTE, RAUTE, PPT_FARBEN["navy"],
                 shape=MSO_SHAPE.DIAMOND, name=f"Meilenstein {nr}")
        box_text(r_, str(nr), size=8, bold=True, rand=0)
        r_.text_frame.margin_left = r_.text_frame.margin_right = 0
        datum_ = f"{['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'][datum.weekday()]}\u00a0{datum:%d.%m.%Y}"
        eintraege.append((nr, " / ".join(namen_ms), datum_))
    if eintraege:
        spalten = 1 if len(eintraege) <= 3 else 2 if len(eintraege) <= 8 else 3
        pro_sp = -(-len(eintraege) // spalten)
        y_l = y_ms + 0.42
        zh = min(0.5, (6.45 - y_l) / max(1, pro_sp))
        sw = (X1 - X0) / spalten
        g_ = min(_groesse(f"{n_}   {d_}", sw - 0.32, zh - 0.04) for _, n_, d_ in eintraege)
        for i, (nr, name_, datum_) in enumerate(eintraege):
            xs, ys = X0 + (i // pro_sp) * sw, y_l + (i % pro_sp) * zh
            k = box(sl, xs, ys + 0.03, 0.2, 0.2, PPT_FARBEN["navy"], shape=MSO_SHAPE.DIAMOND,
                    name=f"Meilenstein Liste {nr}")
            box_text(k, str(nr), size=7, bold=True, rand=0)
            k.text_frame.margin_left = k.text_frame.margin_right = 0
            text(sl, xs + 0.26, ys, sw - 0.32, zh,
                 [[(name_, {"bold": True, "size": g_}), (f"   {datum_}", {"size": max(7, g_ - 2), "color": "666666"})]],
                 name=f"Meilenstein Text {nr}")
    # Projektteam rechts
    ueberschrift(sl, 9.95, 1.2, 3.0, "Projektteam W&P")
    zeilen = []
    for _, n, r in team:
        zeilen += [[(n, {"bold": True, "size": 11})], [(r, {"size": 9, "color": "666666"})]]
    text(sl, 9.95, 1.65, 3.0, 0.42 * max(1, len(team)), zeilen or ["Noch nicht festgelegt"])
    # Schwerpunkte der nächsten Wochen (Themen aus der Wochenplanung)
    sw = []
    for w in list(detail_wochen)[:8]:
        th = []
        for b in (bloecke.itertuples() if len(bloecke) else []):
            if b.woche == w and b.status in ("offen", "erledigt") and b.tag is not None and not pd.isna(b.tag):
                t_ = str(b.thema).strip()
                if t_ and t_ not in th:
                    th.append(t_)
        if th:
            sw.append((w, th))
    if sw:
        y_sw = 1.75 + 0.42 * max(1, len(team)) + 0.25
        ueberschrift(sl, 9.95, y_sw, 3.0, f"Schwerpunkte bis KW {kw(list(detail_wochen)[:8][-1]):02d}")
        hoehe = 6.45 - (y_sw + 0.45)
        for max_t in (3, 2, 1):  # vollständige Texte; passt es nicht, weniger Themen je Woche statt kürzen
            z_, n_z = [], 0
            for w, th in sw:
                z_.append([(f"KW {kw(w):02d}", {"bold": True, "size": 10})])
                n_z += 1
                for t_ in th[:max_t]:
                    z_.append([(t_, {"size": 10})])
                    n_z += _zeilen(t_, 3.0)
                if len(th) > max_t:
                    z_.append([(f"und {len(th) - max_t} weitere", {"size": 10, "color": "666666"})])
                    n_z += 1
            if n_z * 10 * 1.18 / 72 <= hoehe:
                break
        text(sl, 9.95, y_sw + 0.45, 3.0, hoehe, z_)
    if len(ms_liste) == 0 and len(ph_liste) == 0:
        text(sl, X0, 2.2, 8, 0.4, "Phasen und Meilensteine sind noch nicht festgelegt.", size=11, color="666666")

    # ---------------- 3 Wochenplanung (je Folie bis zu 4 Wochen)
    b_je = {}
    for b in (bloecke.itertuples() if len(bloecke) else []):
        if b.tag is None or pd.isna(b.tag) or b.status in ("entfällt", "verschoben"):
            continue  # verschobene Themen erscheinen nur in der Woche, in der sie tatsächlich stattfinden
        b_je.setdefault((b.woche, int(b.tag)), []).append(b)
    XL, XD0, XD1 = 0.37, 1.45, 12.97
    GAP = 0.12
    cw = (XD1 - XD0 - 4 * GAP) / 5
    for f0 in range(0, len(detail_wochen), 4):
        ws = detail_wochen[f0:f0 + 4]
        sl = prs.slides.add_slide(layout("Nur Titel", "Title Only"))
        titel(sl, "Projektplan", f"Wochenplanung KW {kw(ws[0]):02d} bis KW {kw(ws[-1]):02d}" if len(ws) > 1
              else f"Wochenplanung KW {kw(ws[0]):02d}")
        logo_oben_rechts(sl)
        for t in range(5):
            x = XD0 + t * (cw + GAP)
            text(sl, x, 1.15, cw, 0.3, _TAGE_LANG[t], size=14, bold=True, align=PP_ALIGN.CENTER)
            linie(sl, x, 1.48, x + cw, 1.48, PPT_FARBEN["navy"], 1.5)
        Y0, Y1 = 1.6, 6.5
        rh = (Y1 - Y0) / max(len(ws), 3)
        abw_folie = any((abwesend or {}).get(w + _dt.timedelta(days=k)) for w in ws for k in range(5))
        alle_namen = {nm for _, nm, _r in team}
        for r_i, w in enumerate(ws):
            y = Y0 + r_i * rh
            text(sl, XL - 0.05, y - 0.04 + rh / 2 - 0.25, 1.1, 0.5,
                 [[(f"KW {kw(w):02d}", {"bold": True, "size": 13})],
                  [(f"{w:%d.%m.} – {w + _dt.timedelta(days=4):%d.%m.}", {"size": 10})]],
                 align=PP_ALIGN.CENTER)
            if r_i:
                linie(sl, XL, y - 0.04, XD1, y - 0.04, PPT_FARBEN["navy"], 0.75, gestrichelt=True)
            BAR = 0.21
            PAD = 0.06
            H_BL = rh - 2 * PAD - BAR - 0.04  # Höhe des Blockbereichs: auf allen Wochen gleich
            mit_balken = any(vorort.get(w + _dt.timedelta(days=k)) for k in range(5))
            y_bar = y - 0.04 + PAD if mit_balken else None  # Gesamtkonstrukt mittig zwischen den Linien
            by0 = (y_bar + BAR + 0.04) if mit_balken else (y - 0.04 + (rh - H_BL) / 2)
            by1 = by0 + H_BL
            # Rote Balken: zusammenhängende Tage mit W&P vor Ort
            t_ = 0
            while t_ < 5:
                d = w + _dt.timedelta(days=t_)
                if vorort.get(d):
                    e_ = t_
                    while e_ + 1 < 5 and vorort.get(w + _dt.timedelta(days=e_ + 1)):
                        e_ += 1
                    ort = ", ".join(sorted({o for k in range(t_, e_ + 1)
                                            for o in (orte or {}).get(w + _dt.timedelta(days=k), []) if o}))
                    s = box(sl, XD0 + t_ * (cw + GAP), y_bar, (e_ - t_ + 1) * cw + (e_ - t_) * GAP, BAR,
                            PPT_FARBEN["rot"], name="W&P vor Ort")
                    praep = "" if ort.lower().startswith(("in ", "im ", "bei ", "beim ", "am ", "an ", "auf ")) else "in "
                    vo_txt = f"W&P vor Ort{(' ' + praep + ort) if ort else ''}"
                    box_text(s, vo_txt, size=_groesse(vo_txt, (e_ - t_ + 1) * cw, BAR), bold=True, rand=0)
                    t_ = e_ + 1
                else:
                    t_ += 1
            for t in range(5):
                d = w + _dt.timedelta(days=t)
                x = XD0 + t * (cw + GAP)
                ft = feiertag(d) if feiertag else None
                bl = list(b_je.get((w, t), []))
                if ft:  # Feiertag: ganzer Tag (8 h), wie ein Tagesblock
                    s = box(sl, x, by0, cw, by1 - by0, PPT_FARBEN["xl"], name="Feiertag")
                    box_text(s, ft, size=_groesse(ft, cw, by1 - by0), color="666666")
                    continue
                for a_, nm_ in sorted(((abwesend or {}).get(d) or {}).items()):  # Abwesenheit als Tagesblock
                    wer_ = "ganzes Team" if alle_namen and set(nm_) >= alle_namen else ", ".join(nm_)
                    bl.append(_SN(zeit="Tag", format="Abwesend", thema=f"{a_} {wer_}", teilnehmer=""))
                for b, x0, x1, y0, y1 in logic.tag_layout(bl):
                    g = 0.02
                    bx, bw = x + x0 * cw + (g if x0 > 0 else 0), (x1 - x0) * cw - (g if x0 > 0 else 0) - (g if x1 < 1 else 0)
                    byy = by0 + y0 * (by1 - by0) + (g if y0 > 0 else 0)
                    bh = (y1 - y0) * (by1 - by0) - (g if y0 > 0 else 0) - (g if y1 < 1 else 0)
                    if b.format == "Abwesend":
                        s = box(sl, bx, byy, bw, bh, PPT_FARBEN["xl"], name="Abwesend")
                        box_text(s, b.thema, size=_groesse(b.thema, bw, bh), color="000055")
                        continue
                    fill, fc = PPT_FORMAT.get(b.format if isinstance(b.format, str) else "", PPT_FORMAT["Remote"])
                    tn = b.teilnehmer if isinstance(b.teilnehmer, str) and b.teilnehmer.strip() else ""
                    zeit = b.zeit if isinstance(b.zeit, str) else "VM"
                    segs = logic.block_segmente(zeit, fmt=b.format if isinstance(b.format, str) else None)
                    streifen = min(0.035, bh / 8)  # Vor- und Nachbereitung als schmale Streifen, Platz für den Text
                    for s0, s1, art, na in segs:
                        if len(segs) == 3:
                            sy, sh = ((byy, streifen) if s0 == 0 else (byy + bh - streifen, streifen) if s1 == 1
                                      else (byy + streifen + 0.005, bh - 2 * streifen - 0.01))
                        else:
                            sy, sh = byy + s0 * bh, (s1 - s0) * bh
                        if art == "na":
                            s = box(sl, bx, sy, bw, sh, logic.NACHARBEIT_FARBE, name=na)
                            continue  # schmaler Streifen ohne Text, die Legende erklärt ihn
                        s = box(sl, bx, sy, bw, sh, fill, name=f"Block {b.thema[:30]}")
                        voll = f"{b.thema} ({tn})" if tn else b.thema
                        txt = voll if _groesse(voll, bw, sh, minimum=10) == 10 and \
                            _zeilen(voll, bw) * 10 * 1.18 / 72 <= sh + 0.02 else b.thema
                        box_text(s, txt, size=_groesse(txt, bw, sh), color=fc, rand=0)
        # Legende
        lx = XL
        LW, LH, LY = 1.25, 0.24, 6.6
        for lab, (fill, _) in PPT_FORMAT.items():
            box(sl, lx, LY, LW, LH, fill, name=f"Legende {lab}")
            text(sl, lx, LY, LW, LH, lab, size=10, align=PP_ALIGN.CENTER,
                 color="FFFFFF" if fill == "000055" else "000055", anchor=MSO_ANCHOR.MIDDLE)
            lx += LW + 0.1
        box(sl, lx, LY, LW, LH, PPT_FARBEN["rot"], name="Legende vor Ort")
        text(sl, lx, LY, LW, LH, "W&P vor Ort", size=10, align=PP_ALIGN.CENTER, color="FFFFFF",
             anchor=MSO_ANCHOR.MIDDLE)
        lx += LW + 0.1
        box(sl, lx, LY, LW, LH, logic.NACHARBEIT_FARBE, name="Legende Vor- und Nachbereitung")
        text(sl, lx, LY, LW, LH, "Vor/Nachbereitung", size=10, align=PP_ALIGN.CENTER, color="000055",
             anchor=MSO_ANCHOR.MIDDLE)
        if abw_folie:
            lx += LW + 0.1
            box(sl, lx, LY, LW, LH, PPT_FARBEN["xl"], name="Legende Abwesend")
            text(sl, lx, LY, LW, LH, "Abwesend", size=10, align=PP_ALIGN.CENTER, color="000055",
                 anchor=MSO_ANCHOR.MIDDLE)
        text(sl, lx + LW + 0.15, LY, XD1 - (lx + LW + 0.15), LH, "Vor Ort je ½ Tag 30 min Vor und Nachbereitung",
             size=10, color="666666", anchor=MSO_ANCHOR.MIDDLE)

    # ---------------- Schatten und Theme-Effekte entfernen (alle Formen und Linien)
    for sl_ in prs.slides:
        for sh in sl_.shapes:
            el = sh._element
            st_ = el.find(qn("p:style"))
            if st_ is not None:
                el.remove(st_)
            sp = el.find(qn("p:spPr"))
            if sp is not None and sp.find(qn("a:effectLst")) is None and sh.shape_type is not None \
                    and sh.shape_type != 13:  # 13 = Bild
                eff = sp.makeelement(qn("a:effectLst"), {})
                ln = sp.find(qn("a:ln"))
                (ln.addnext(eff) if ln is not None else sp.append(eff))

    # ---------------- 4 Abschlussseite
    ab = [l_ for l_ in prs.slide_layouts if l_.name.lower() == "abschlussseite"]
    if ab:
        prs.slides.add_slide(ab[0])

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()
