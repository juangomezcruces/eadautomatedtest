import datetime as dt

import pytest

from eap_agents import normalize, sources
from eap_agents.normalize import parse_count, parse_date, parse_percent, registrable_domain, split_key

from .conftest import AS_OF, master_values


@pytest.mark.parametrize(
    "text, expected, precision",
    [
        ("3/14/2026", dt.date(2026, 3, 14), "day"),
        ("3/14/26", dt.date(2026, 3, 14), "day"),
        ("2026-03-14", dt.date(2026, 3, 14), "day"),
        ("2026-03", dt.date(2026, 3, 15), "month"),
        ("2026", dt.date(2026, 7, 1), "year"),
        ("45000", dt.date(2023, 3, 15), "day"),  # Excel serial
    ],
)
def test_parse_date(text, expected, precision):
    parsed = parse_date(text)
    assert parsed is not None
    assert parsed.date == expected
    assert parsed.precision == precision


def test_parse_date_rejects_text():
    assert parse_date("n/a") is None
    assert parse_date("") is None


def test_parse_numbers():
    assert parse_percent("45%") == 45.0
    assert parse_percent("45,5") == 45.5
    assert parse_percent("--") is None
    assert parse_count("1,200") == 1200
    assert parse_count("1.213") == 1213


def test_split_key_and_domains():
    assert split_key("France_Pres") == ("France", "president")
    assert split_key("France_PM") == ("France", "prime_minister")
    assert split_key("Chile") == ("Chile", "executive")
    assert registrable_domain("news.bbc.co.uk") == "bbc.co.uk"
    assert registrable_domain("www.ifop.com") == "ifop.com"
    assert normalize.domain_of("https://www.cadem.cl/x") == "cadem.cl"


def test_master_rows_keep_sheet_row_numbers(tmp_path):
    rows = sources.master_rows_from_values(master_values())
    blank_row = next(i for i, v in enumerate(master_values(), start=1) if not any(v))
    assert all(r.row != blank_row for r in rows)
    # writing and reading back keeps every row number
    path = tmp_path / "m.csv"
    sources.write_master_csv(rows, path)
    again = sources.load_master_csv(path)
    assert [(r.row, r.series, r.date) for r in again] == [(r.row, r.series, r.date) for r in rows]


def test_catalog_modes_and_coding(by_key):
    cadem = by_key[("Chile", "CADEM")]
    assert cadem.collection_mode == "agent"
    assert cadem.pollster == "Cadem Plaza Pública"
    assert cadem.last_date == dt.date(2026, 10, 15)
    assert cadem.share_with_negative == 1.0 and cadem.share_with_neutral == 0.0
    assert 28 <= cadem.median_interval_days <= 31
    assert by_key[("Chile", "GWP")].collection_mode == "licensed"
    assert by_key[("Elon Musk", "X")].collection_mode == "excluded"
    assert by_key[("France_PM", "IFOP")].unparsed_rows == 1
    assert not by_key[("Chile", "ACTIVA")].is_active(AS_OF, 730)


def test_brief_hides_internal_sources(by_key):
    cadem = by_key[("Chile", "CADEM")]
    briefs = [m.to_brief()["source"] for m in cadem.recent]
    assert all("drive.google.com" not in s for s in briefs)
    assert all("drive.google.com" not in u for u in cadem.source_urls)
