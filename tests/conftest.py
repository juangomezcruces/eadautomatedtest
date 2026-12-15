import csv
import datetime as dt
from pathlib import Path

import pytest

from eap_agents import catalog, sources

AS_OF = dt.date(2026, 12, 15)


def _monthly(start: dt.date, months: int, day: int = 15):
    y, m = start.year, start.month
    for _ in range(months):
        yield dt.date(y, m, day)
        m += 1
        if m == 13:
            y, m = y + 1, 1


def master_values() -> list[list[str]]:
    """A small Master sheet: header, then rows in sheet order (row 2 onwards)."""
    rows = [sources.MASTER_HEADER]
    # Chile / CADEM: monthly to October 2026, approve + disapprove, due.
    for i, d in enumerate(_monthly(dt.date(2025, 1, 1), 22)):
        rows.append(["CADEM", f"{d.month}/{d.day}/{d.year}", "700", f"{30 + i % 5}", "", f"{60 - i % 5}", "", "",
                     f"https://www.cadem.cl/encuestas/plaza-publica-{100 + i}/", "Chile"])
    # One row whose source is an internal Drive file, and one blank row.
    rows.append(["CADEM", "10/1/2026", "700", "33", "", "57", "", "", "https://drive.google.com/file/d/abc/view", "Chile"])
    rows.append([""] * 10)
    # Chile / ACTIVA: dormant since January 2024.
    rows.append(["ACTIVA", "1/15/2024", "1000", "29.8", "12.8", "57.4", "", "", "https://chile.activasite.com/x/", "Chile"])
    # Chile / Gallup World Poll: licensed.
    rows.append(["GWP", "2026", "1000", "40", "", "50", "", "", "https://analytics.gallup.com", "Chile"])
    # France_Pres / IFOP: monthly to 1 December 2026, not due yet.
    for d in _monthly(dt.date(2026, 1, 1), 12, day=1):
        rows.append(["IFOP", d.isoformat(), "1000", "25", "", "74", "", "", "https://www.ifop.com/barometre/", "France_Pres"])
    # France_PM / IFOP: to October 2026, due.
    for d in _monthly(dt.date(2026, 1, 1), 10, day=20):
        rows.append(["IFOP", d.isoformat(), "1000", "35", "", "62", "", "", "https://www.ifop.com/barometre-pm/", "France_PM"])
    # A row with a date nobody can parse, and an excluded key.
    rows.append(["IFOP", "n/a", "1000", "35", "", "62", "", "", "", "France_PM"])
    rows.append(["X", "10/1/2026", "", "40", "", "50", "", "", "https://example.com", "Elon Musk"])
    return rows


def registry_values() -> list[list[str]]:
    return [
        sources.REGISTRY_HEADER,
        ["Chile", "CADEM", "Cadem Plaza Pública", "Approval",
         "¿Usted aprueba o desaprueba la forma como Gabriel Boric está conduciendo su gobierno?", "Phone"],
        ["Chile", "GWP", "Gallup World Poll", "Approval", "Do you approve of the job performance of the leadership?", ""],
        ["France_Pres", "IFOP", "Ifop - JDD", "Satisfaction", "Êtes-vous satisfait ou mécontent ...", "Online"],
        ["France_PM", "IFOP", "Ifop - JDD", "Satisfaction", "Êtes-vous satisfait ou mécontent ...", "Online"],
    ]


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    with open(d / "master.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(master_values())
    with open(d / "series.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(registry_values())
    return d


@pytest.fixture
def master(data_dir):
    return sources.load_master_csv(data_dir / "master.csv")


@pytest.fixture
def records(data_dir, master):
    return catalog.build_catalog(master, sources.load_registry_csv(data_dir / "series.csv"))


@pytest.fixture
def by_key(records):
    return {(r.country_key, r.series): r for r in records}
