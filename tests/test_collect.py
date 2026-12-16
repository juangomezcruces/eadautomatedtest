"""The free collector: value extraction, sitemaps, one series and a whole country, with a fake web."""

import datetime as dt
import json

import pytest

from eap_agents import collect, extract, leaders
from eap_agents.schema import CountryResult
from eap_agents.web import Page, html_to_page

APPROVAL = extract.families_for("Approval")


@pytest.mark.parametrize("text, expected", [
    ("aprobación del Presidente Kast cae 7 puntos y llega a 22%, su nivel más bajo. 73% desaprueba su gestión (+5pts)", (22, 73, None)),
    ("Aprobación: 41%; desaprobación: 52%; no sabe 7%", (41, 52, None)),
    ("El 41% aprueba y el 52% desaprueba la gestión del presidente", (41, 52, None)),
    ("aprobación de Kast cae al 20% y desaprobación alcanza 70%", (20, 70, None)),
    ("Aprovação do governo Lula sobe para 35%; desaprovação é de 40%", (35, 40, None)),
    ("Trump approval rating falls 3% to 39%, with 57% disapproving", (39, 57, None)),
    ("Approve 44, Disapprove 51 (Gallup, Nov 3-16)", (44, 51, None)),
    ("Aprobación de Boric sube a 31% (+2) y desaprobación baja a 61%", (31, 61, None)),
])
def test_read_values(text, expected):
    r = extract.read_values(text, APPROVAL)
    assert [(x.positive, x.negative, x.neutral) for x in r] == [expected]
    assert r[0].quote


def test_read_values_families_and_noise():
    assert extract.read_values("El Congreso aprobó 45 proyectos en 2026", APPROVAL) == []
    gestion = extract.read_values("Gestión del gobierno: muy buena/buena 30%, regular 25%, mala/muy mala 45%",
                                  extract.families_for("gestión"))
    assert [(r.positive, r.negative, r.neutral) for r in gestion] == [(30, 45, 25)]
    sat = "Le président: 25 % de satisfaits, 74 % de mécontents"
    assert extract.read_values(sat, APPROVAL) == []  # satisfaction is not an approval question
    assert [(r.positive, r.negative) for r in extract.read_values(sat, extract.families_for("satisfaction"))] == [(25, 74)]


def test_helpers():
    assert extract.fold_same_length("Aprobación") == "aprobacion"
    assert extract.mentions("El Presidente Kast", leaders.name_tokens("José Antonio Kast"))
    assert extract.mentions_office("aprobación del gobierno")
    assert extract.sample_size("Muestra de 1.003 casos, error 3,1%") == 1003
    assert leaders.name_tokens("Luiz Inácio Lula da Silva") == ["inacio", "lula", "silva"]
    assert leaders.in_window([{"name": "A", "start": "2022-03-11", "end": "2026-03-11"},
                              {"name": "B", "start": "2026-03-11", "end": None}],
                             dt.date(2026, 6, 1), dt.date(2026, 12, 1)) == ["B"]


CADEM_SITEMAP = """<?xml version="1.0"?><urlset>
<url><loc>https://cadem.cl/encuestas/plaza-publica-160/</loc><lastmod>2026-12-07T10:00:00+00:00</lastmod></url>
<url><loc>https://cadem.cl/encuestas/plaza-publica-120/</loc><lastmod>2025-06-01T10:00:00+00:00</lastmod></url>
<url><loc>https://cadem.cl/contacto/</loc><lastmod>2026-12-01T10:00:00+00:00</lastmod></url>
</urlset>"""

NEWS_INDEX = """<?xml version="1.0"?><sitemapindex>
<sitemap><loc>https://www.latercera.com/sitemap-2026-11.xml</loc><lastmod>2026-11-30</lastmod></sitemap>
<sitemap><loc>https://www.latercera.com/sitemap-2025-01.xml</loc><lastmod>2025-01-31</lastmod></sitemap>
<sitemap><loc>https://www.latercera.com/sitemap-tags.xml</loc><lastmod>2026-12-01</lastmod></sitemap>
</sitemapindex>"""

NEWS_SITEMAP = """<?xml version="1.0"?><urlset>
<url><loc>https://www.latercera.com/politica/noticia/cadem-aprobacion-de-kast-llega-a-29/AAA/</loc><lastmod>2026-11-15</lastmod></url>
<url><loc>https://www.latercera.com/politica/noticia/criteria-aprobacion-de-kast-35/BBB/</loc><lastmod>2026-11-20</lastmod></url>
<url><loc>https://www.latercera.com/nacional/noticia/cadem-52-cree-que-al-pais-le-ira-mal/CCC/</loc><lastmod>2026-11-30</lastmod></url>
<url><loc>https://www.latercera.com/politica/noticia/cadem-ministros-mejor-evaluados/DDD/</loc><lastmod>2026-11-29</lastmod></url>
<url><loc>https://www.latercera.com/politica/noticia/cadem-plaza-publica-160/EEE/</loc><lastmod>2026-12-08</lastmod></url>
</urlset>"""

PAGE = """<html><head><title>Plaza Pública 160</title>
<meta property="article:published_time" content="2026-12-07T09:00:00+00:00"></head>
<body><nav>Inicio</nav><p>Encuesta telefónica, muestra de 702 casos.</p>
<p>La aprobación del Presidente Kast sube a 31% y la desaprobación baja a 63%.</p><footer>©</footer></body></html>"""


def article(title, body, date):
    return (f"<html><head><title>{title}</title><meta property='article:published_time' content='{date}T08:00:00Z'>"
            f"</head><body><p>{body}</p></body></html>")


ARTICLES = {
    "AAA": article("Cadem: aprobación de Kast llega a 29%",
                   "La aprobación del Presidente José Antonio Kast llega a 29% y su desaprobación a 66%, según Cadem.",
                   "2026-11-15"),
    "BBB": article("Criteria", "La aprobación del Presidente Kast es de 35% y la desaprobación de 60%.", "2026-11-20"),
    "CCC": article("Cadem: 52% cree que al país le irá mal", "El 52% cree que al país le irá mal en 2027.", "2026-11-30"),
    "DDD": article("Cadem: ministros mejor evaluados",
                   "La aprobación de los ministros del gabinete del Presidente Kast llega a 34% y la desaprobación "
                   "a 53%.", "2026-11-29"),
    "EEE": article("Plaza Pública", "La aprobación del Presidente Kast sube a 31% y la desaprobación baja a 63%.",
                   "2026-12-08"),
}


class FakeFetcher:
    def __init__(self):
        self.requests_made = 0
        self._robots = {}
        self.urls = []

    def allowed(self, url):
        return True

    def get(self, url):
        self.urls.append(url)
        self.requests_made += 1
        if url == "https://cadem.cl/sitemap_index.xml":
            return Page(url, 200, "application/xml", raw=CADEM_SITEMAP)
        if url == "https://www.latercera.com/sitemap_index.xml":
            return Page(url, 200, "application/xml", raw=NEWS_INDEX)
        if url == "https://www.latercera.com/sitemap-2026-11.xml":
            return Page(url, 200, "application/xml", raw=NEWS_SITEMAP)
        if "cadem.cl/encuestas/plaza-publica-160" in url:
            return html_to_page(url, 200, PAGE)
        key = url.rstrip("/").rsplit("/", 1)[-1]
        if key in ARTICLES:
            return html_to_page(url, 200, ARTICLES[key])
        return Page(url, 404, error="HTTP 404")


def test_html_to_page():
    p = html_to_page("https://x", 200, PAGE)
    assert p.published == "2026-12-07" and p.title == "Plaza Pública 160"
    assert "Inicio" not in p.text and "31%" in p.text


@pytest.fixture
def series():
    return {
        "country_key": "Chile", "series": "CADEM", "pollster": "Cadem Plaza Pública", "office": "executive",
        "question_type": "Approval", "question_wording": "¿Usted aprueba o desaprueba...?",
        "search_from": "2026-10-16", "last_marginal_date": "2026-10-15",
        "recent_marginals": [{"date": "2026-10-15", "positive": 31, "negative": 59, "neutral": None}],
        "known_source_urls": ["https://www.cadem.cl/encuestas/plaza-publica-150/"],
        "known_source_domains": ["cadem.cl", "www.latercera.com"],
    }


def test_pollster_names(series):
    assert collect.pollster_names(series) == ["Cadem Plaza Pública"]
    s2 = dict(series, series="ATLASINTEL_GOV", pollster="Instituto Atlas Político (Evaluacion)")
    assert collect.pollster_names(s2) == ["Instituto Atlas Político", "ATLASINTEL"]
    assert collect.pollster_names(s2, {("*", "ATLASINTEL_GOV"): ["AtlasIntel"]}) == ["AtlasIntel"]


def test_collect_series(series):
    fetcher = FakeFetcher()
    obs, cov, leads = collect.collect_series(fetcher, series, people=["José Antonio Kast"],
                                             as_of=dt.date(2026, 12, 15), opts=collect.CollectOptions())
    values = sorted((o["publication_date"], o["positive"], o["negative"]) for o in obs)
    # the pollster's page and a newspaper reporting the same release become one observation;
    # Criteria's numbers are not Cadem's, and the ministers' ratings are not the president's
    assert values == [("2026-11-15", 29, 66), ("2026-12-07", 31, 63)]
    site_obs = next(o for o in obs if o["positive"] == 31)
    assert site_obs["source_url"] == "https://cadem.cl/encuestas/plaza-publica-160/" and site_obs["sample_size"] == 702
    assert site_obs["confidence"] == "medium" and "Found on 2 sites" in site_obs["notes"]
    news_obs = next(o for o in obs if o["positive"] == 29)
    assert news_obs["leader"] == "José Antonio Kast" and news_obs["confidence"] == "low"
    assert cov["status"] == "updated" and cov["latest_release_seen"] == "2026-12-07"
    # a page that mentions a rating and the leader but gives no value for the leader is a lead; one that
    # mentions neither (CCC) is not
    assert [l["url"][-4:-1] for l in leads] == ["DDD"]
    assert not any("BBB" in u or "contacto" in u or "2025-01" in u or "tags" in u for u in fetcher.urls)


def test_collect_series_needs_negative(series):
    series = dict(series, coding={"reports_negative": True})
    ARTICLES["FFF"] = article("Cadem", "La aprobación del Presidente Kast sube a 33%.", "2026-11-22")
    NEWS = NEWS_SITEMAP.replace("</urlset>", "<url><loc>https://www.latercera.com/politica/noticia/cadem-kast-33/FFF/</loc>"
                                "<lastmod>2026-11-22</lastmod></url></urlset>")
    fetcher = FakeFetcher()
    get = fetcher.get
    fetcher.get = lambda url: (Page(url, 200, "application/xml", raw=NEWS) if url.endswith("2026-11.xml") else get(url))
    try:
        obs, _, leads = collect.collect_series(fetcher, series, people=["José Antonio Kast"],
                                               as_of=dt.date(2026, 12, 15), opts=collect.CollectOptions(max_pages_per_series=8))
    finally:
        del ARTICLES["FFF"]
    assert 33 not in [o["positive"] for o in obs]  # a lone number for a series that reports disapproval
    assert any("33%" in l["title"] for l in leads)


def test_about_leader():
    tokens = leaders.name_tokens("José Antonio Kast")
    ok = "28% aprueba y 68% (-1pto) desaprueba la forma como José Antonio Kast está conduciendo su gobierno"
    r = extract.read_values(ok, APPROVAL)
    assert [(x.positive, x.negative) for x in r] == [(28, 68)] and extract.about_leader(ok, r[0], tokens)
    ministers = "La aprobación de los ministros del gabinete llega a 34% y la desaprobación a 53%."
    r = extract.read_values(ministers, APPROVAL)
    assert r and not extract.about_leader(ministers, r[0], tokens)
    anonymous = "La aprobación llega a 40% y la desaprobación a 50%."
    assert not extract.about_leader(anonymous, extract.read_values(anonymous, APPROVAL)[0], tokens)
    assert extract.read_values("entre quienes aprueban (43%, -13pts) y el resto (18%)", APPROVAL) == []
    initials = "Pulso Ciudadano: aprobación de J. A. Kast se desploma a 29% y su desaprobación sube a 60%"
    r = extract.read_values(initials, APPROVAL)
    assert r and extract.about_leader(initials, r[0], tokens)


def test_collect_country_writes_valid_files(series, tmp_path):
    brief = {"country": "Chile", "as_of": "2026-12-15", "series": [series],
             "known_series_not_requested": []}
    info = {"iso2": "CL", "head_of_state": [{"name": "José Antonio Kast", "start": "2026-03-11", "end": None}],
            "head_of_government": []}
    result, leads = collect.collect_country(brief, FakeFetcher(), info, collect.CollectOptions(), log=lambda m: None)
    CountryResult.model_validate(result)
    dest = collect.write_country(result, leads, brief, tmp_path, 7)
    assert json.loads((dest / "result.json").read_text(encoding="utf-8")) == result
    assert (dest / "result.rules.json").exists() and (dest / "leads.csv").exists()
    assert "Pages to check by hand" in (dest / "result.md").read_text(encoding="utf-8")
    assert json.loads((dest / "session.json").read_text(encoding="utf-8"))["collector"] == "rules"


def test_search_names_file(tmp_path):
    p = tmp_path / "names.csv"
    p.write_text("country_key,series,search_names\n*,ATLASINTEL_GOV,AtlasIntel|Atlas Intel\n", encoding="utf-8")
    assert collect.load_search_names(p) == {("*", "ATLASINTEL_GOV"): ["AtlasIntel", "Atlas Intel"]}


def test_page_text_survives_a_stray_head_and_charset():
    html = ("<html><head><title>T</title><head><script>var x = '<head>';</script></head>"
            "<body><h1>Kast llega a 22,1% de aprobación y 67,5% de desaprobación</h1></body></html>")
    assert "22,1%" in html_to_page("https://x", 200, html).text
    from eap_agents.web import decode_body
    assert decode_body("caída".encode("utf-8"), "text/html") == "caída"  # no charset named: UTF-8, not Latin-1
    assert decode_body("caída".encode("latin-1"), "text/html; charset=ISO-8859-1") == "caída"
    assert decode_body("caída".encode("cp1252"), "text/html") == "caída"


def test_url_patterns():
    bw = collect.url_patterns(["Black & White"], "Black & White 3")
    assert not any(p.search("/2026/11/23/black-friday-2026/") for p in bw)
    assert any(p.search("/encuesta-black-white-noviembre/") for p in bw)
    cadem = collect.url_patterns(["Cadem Plaza Pública"], "CADEM")
    assert any(p.search("/noticia/cadem-aprobacion-de-kast/") for p in cadem)
    assert not any(p.search("/noticia/plaza-italia/") for p in cadem)
    assert any(p.search("/morning-consult-approval/") for p in collect.url_patterns(["Morning Consult"], "MC"))


def test_one_reading_per_page(series):
    ARTICLES["GGG"] = article("Cadem", "En la cuarta semana, 28% aprueba y 68% (-1pto) desaprueba la gestión del "
                              "Presidente Kast.</p><p>El mes cierra con una caída en aprobación (30 a 28%) y un alza "
                              "en desaprobación (65% a 69%) del Presidente Kast.", "2026-11-25")
    news = NEWS_SITEMAP.replace("</urlset>", "<url><loc>https://www.latercera.com/politica/noticia/cadem-kast-28/GGG/"
                                "</loc><lastmod>2026-11-25</lastmod></url></urlset>")
    fetcher = FakeFetcher()
    get = fetcher.get
    fetcher.get = lambda url: (Page(url, 200, "application/xml", raw=news) if url.endswith("2026-11.xml") else get(url))
    try:
        obs, _, _ = collect.collect_series(fetcher, series, people=["José Antonio Kast"], as_of=dt.date(2026, 12, 15),
                                           opts=collect.CollectOptions(max_pages_per_series=8))
    finally:
        del ARTICLES["GGG"]
    assert [(o["positive"], o["negative"]) for o in obs if o["publication_date"] == "2026-11-25"] == [(28, 68)]


def test_other_people_ratings():
    kast = leaders.name_tokens("José Antonio Kast")
    others = leaders.name_tokens("Gabriel Boric Font") + leaders.name_tokens("Sebastián Piñera Echenique")
    for text in ["Según Cadem, apenas un 12% aprueba el desempeño de Rabat frente a un 77% que lo desaprueba, "
                 "y 64% cuestiona el respaldo del Presidente Kast.",
                 "Terminado el mes de enero 2024, el Presidente Gabriel Boric obtiene una aprobación de un 27,0% y "
                 "una desaprobación de 60,4%."]:
        r = extract.read_values(text, APPROVAL)
        assert r and not extract.about_leader(text, r[0], kast, others=others), text
    for text in ["La aprobación del Presidente José Antonio Kast baja a 33,3%, con una desaprobación de 53,3%.",
                 "El 21,4% aprueba la forma en que José Antonio Kast está conduciendo su gobierno, el 66,5% la desaprueba.",
                 "Aprobación: 41%; desaprobación: 52%. El Presidente Kast cae dos puntos."]:
        r = extract.read_values(text, APPROVAL)
        assert r and extract.about_leader(text, r[0], kast, others=others), text


def test_listing_pages_are_skipped():
    for path in ["/contenido/estudios/", "/tipo_de_estudio/pulso-ciudadano/", "/category/encuestas/", "/page/2/"]:
        assert collect.LISTING.search(path), path
    assert not collect.LISTING.search("/estudios/chilenos-le-ponen-un-30-al-2026/")


def test_numbers_of_another_pollster_are_dropped():
    def ob(series, date, pos, neg, own):
        return {"country_key": "Chile", "series": series, "publication_date": date, "positive": pos, "negative": neg,
                "source_url": f"https://x/{series}", "_own": own}
    obs = [ob("ACTIVA", "2026-11-17", 22.1, 67.5, True), ob("CADEM", "2026-11-01", 22.1, 67.5, False),
           ob("CADEM", "2026-11-08", 29, 68, False)]
    cov = [{"country_key": "Chile", "series": s, "status": "updated", "latest_release_seen": None, "notes": ""}
           for s in ("ACTIVA", "CADEM")]
    kept = collect._drop_cross_series(obs, cov)
    assert [(o["series"], o["positive"]) for o in kept] == [("ACTIVA", 22.1), ("CADEM", 29)]
    assert "_own" not in kept[0] and "Dropped 22.1/67.5" in cov[1]["notes"]
    assert cov[1]["latest_release_seen"] == "2026-11-08"
