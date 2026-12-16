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


def make_pdf(lines):
    """A minimal one-page PDF with a text layer (Helvetica, ASCII)."""
    body = "BT /F1 11 Tf 50 750 Td 14 TL " + " ".join(f"({l}) '" for l in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    return out.encode("latin-1")


def test_pdf_text_and_links():
    from eap_agents.web import pdf_to_text
    text = pdf_to_text(make_pdf(["Encuesta Plaza Publica", "Aprobacion del Presidente Kast: 31%", "Desaprobacion: 63%"]))
    assert "Kast: 31%" in text
    page = html_to_page("https://cadem.cl/encuestas/x/", 200,
                        "<body><a href='/wp-content/uploads/informe.pdf'>Informe</a>"
                        "<a href='/descarga?id=7'>Descargar PDF</a><a href='/otra/'>otra</a></body>")
    assert page.pdf_links == ["/wp-content/uploads/informe.pdf", "/descarga?id=7"]


def test_collect_series_follows_the_pdf_report(series):
    release = ("<html><head><title>Plaza Pública 161: aprobación presidencial</title>"
               "<meta property='article:published_time' content='2026-12-14T09:00:00Z'></head><body>"
               "<p>Revisa los resultados de esta semana: evaluación del Presidente y agenda.</p>"
               "<a href='https://cadem.cl/uploads/pp-161.pdf'>Informe PDF</a><a href='/terminos-y-condiciones.pdf'>PDF</a>"
               "<a href='https://other.org/x.pdf'>otro</a></body></html>")
    sitemap = CADEM_SITEMAP.replace("</urlset>", "<url><loc>https://cadem.cl/encuestas/plaza-publica-161/</loc>"
                                    "<lastmod>2026-12-14</lastmod></url></urlset>")
    pdf = make_pdf(["Aprobacion del Presidente Kast: 30%", "Desaprobacion: 64%"])
    fetcher = FakeFetcher()
    get = fetcher.get

    def fake_get(url):
        from eap_agents.web import pdf_to_text
        if url == "https://cadem.cl/sitemap_index.xml":
            return Page(url, 200, "application/xml", raw=sitemap)
        if url.endswith("plaza-publica-161/"):
            return html_to_page(url, 200, release)
        if url.endswith("pp-161.pdf"):
            return Page(url, 200, "application/pdf", text=pdf_to_text(pdf))
        return get(url)

    fetcher.get = fake_get
    obs, cov, _ = collect.collect_series(fetcher, series, people=["José Antonio Kast"], as_of=dt.date(2026, 12, 15),
                                         opts=collect.CollectOptions())
    o = next(o for o in obs if o["publication_date"] == "2026-12-14")
    assert (o["positive"], o["negative"], o["source_url"]) == (30, 64, "https://cadem.cl/uploads/pp-161.pdf")
    assert "https://other.org/x.pdf" not in fetcher.urls  # only the pollster's own files
    assert not any("terminos" in u for u in fetcher.urls)  # not the site's legal pages
    page = html_to_page("https://chile.activasite.com/estudios/x/", 200,
                        "<body><a href='/wp-content/uploads/2024/01/pulso-enero.pdf'>PDF</a>"
                        "<a href='/wp-content/uploads/2026/11/pulso-noviembre.pdf'>PDF</a></body>")
    assert collect._pdf_links(page, page.url, dt.date(2026, 3, 1)) == [
        "https://chile.activasite.com/wp-content/uploads/2026/11/pulso-noviembre.pdf"]


def test_feed_entries_when_there_is_no_sitemap():
    home = "<html><head><link rel='alternate' type='application/rss+xml' href='/rss'></head><body></body></html>"
    rss = """<?xml version="1.0"?><rss><channel>
    <item><title>Доверие политикам</title><link>https://fom.ru/Politika/15301</link>
      <pubDate>Fri, 11 Dec 2026 12:00:00 +0300</pubDate></item>
    <item><title><![CDATA[Other]]></title><link><![CDATA[https://fom.ru/Obshchestvo/15300]]></link>
      <pubDate>Thu, 10 Dec 2026 12:00:00 +0300</pubDate></item></channel></rss>"""

    class Web:
        requests_made, _robots = 0, {}

        def allowed(self, url):
            return True

        def get(self, url):
            if url == "https://fom.ru/":
                return html_to_page(url, 200, home)
            if url == "https://fom.ru/rss":
                return Page(url, 200, "application/rss+xml", raw=rss)
            return Page(url, 404, error="HTTP 404")

    assert collect.feed_entries(Web(), "https://fom.ru") == [
        ("https://fom.ru/Politika/15301", dt.date(2026, 12, 11), "Доверие политикам"),
        ("https://fom.ru/Obshchestvo/15300", dt.date(2026, 12, 10), "Other")]


def test_figures_quoted_from_another_pollster_are_skipped(series):
    ARTICLES["HHH"] = article("Cadem", "Según Criteria, la aprobación del Presidente Kast es de 33% y la desaprobación "
                              "de 61%.", "2026-11-26")
    news = NEWS_SITEMAP.replace("</urlset>", "<url><loc>https://www.latercera.com/politica/noticia/cadem-y-criteria/HHH/"
                                "</loc><lastmod>2026-11-26</lastmod></url></urlset>")
    fetcher = FakeFetcher()
    get = fetcher.get
    fetcher.get = lambda url: (Page(url, 200, "application/xml", raw=news) if url.endswith("2026-11.xml") else get(url))
    try:
        obs, _, _ = collect.collect_series(fetcher, series, people=["José Antonio Kast"], as_of=dt.date(2026, 12, 15),
                                           opts=collect.CollectOptions(max_pages_per_series=8),
                                           other_pollsters=["Criteria"])
    finally:
        del ARTICLES["HHH"]
    assert 33 not in [o["positive"] for o in obs]


def test_pdf_sentences_across_lines_and_youth_surveys():
    from eap_agents.web import pdf_to_text
    text = pdf_to_text(make_pdf([
        "Resumen de la semana. El Presidente Kast registra 28% de aprobacion, 66% de",
        "desaprobacion y 6% que no aprueba ni desaprueba. La Encuesta Jovenes (UDP-",
        "Feedback Research; 1.000 casos de 18 a 29 anos en Valparaiso,",
        "Biobio y la RM) registra 12% de aprobacion, 69% de",
        "desaprobacion y 18% que no aprueba ni desaprueba.",
    ]))
    page = Page("https://www.feedbackresearch.cl/s/informe.pdf", 200, "application/pdf", text=text)
    families = extract.families_for("approval")
    out = []
    assert collect._candidates_from_page(page, page.url, dt.date(2026, 12, 6), True, "feedbackresearch.cl",
                                         ["José Antonio Kast"], {}, ["kast"], [], families, "president", out)
    assert (out[0].positive, out[0].negative, out[0].neutral) == (28, 66, 6)
    youth = Page(page.url, 200, "application/pdf", text=pdf_to_text(make_pdf([
        "La Encuesta Jovenes (UDP-Feedback Research; 1.000 casos de 18 a 29 anos en Valparaiso,",
        "Biobio y la RM) registra que el Presidente Kast tiene 12% de aprobacion, 69% de",
        "desaprobacion y 18% que no aprueba ni desaprueba."])))
    out = []
    collect._candidates_from_page(youth, youth.url, dt.date(2026, 12, 6), True, "feedbackresearch.cl",
                                  ["José Antonio Kast"], {}, ["kast"], [], families, "president", out)
    assert not [c for c in out if c.negative is not None]


def test_roundup_pages_count_only_passages_that_name_the_pollster():
    text = ("Noviembre es el peor mes en Cadem. Su promedio mensual queda en 28% de aprobación del presidente Kast "
            "y 69% de desaprobación.\nPulso Ciudadano no cambia y Data Influye registra 20/70.\nCriteria publica el jueves.")
    page = Page("https://www.feedbackresearch.cl/s/informe.pdf", 200, "text/html", text=text)
    pats = collect.headline_patterns
    others = [pats(["Cadem"]), pats(["Pulso Ciudadano", "Activa"]), pats(["Data Influye"]), pats(["Criteria"])]
    out = []
    collect._candidates_from_page(page, page.url, dt.date(2026, 12, 6), True, "feedbackresearch.cl",
                                  ["José Antonio Kast"], {}, ["kast"], [], extract.families_for("approval"),
                                  "president", out, pollster=pats(["Feedback"]), other_pollsters=others)
    assert out == []
    own = Page(page.url, 200, "text/html", text=text + "\nEn la encuesta Feedback, el presidente Kast tiene 31% de "
               "aprobación y 62% de desaprobación.")
    collect._candidates_from_page(own, own.url, dt.date(2026, 12, 6), True, "feedbackresearch.cl",
                                  ["José Antonio Kast"], {}, ["kast"], [], extract.families_for("approval"),
                                  "president", out, pollster=pats(["Feedback"]), other_pollsters=others)
    assert [(c.positive, c.negative) for c in out] == [(31, 62)]


def test_feed_list_page_leads_to_the_general_feed():
    home = "<html><head><link rel='alternate' type='application/rss+xml' href='/rss'></head><body></body></html>"
    listing = ("<html><body><a href='https://fom.ru/rss/tag/Ekonomika'>Экономика</a>"
               "<a href='https://fom.ru/rss/all'>Сводный канал</a><a href='https://fom.ru/rss/tag/Politika'>Политика</a>"
               "<a href='http://ru.wikipedia.org/wiki/RSS'>RSS</a></body></html>")
    rss = ("<?xml version='1.0'?><rss><channel><item><title>Доминанты</title><link>https://fom.ru/Dominanty/15435</link>"
           "<pubDate>Fri, 11 Dec 2026 12:00:00 +0300</pubDate></item></channel></rss>")
    asked = []

    class Web:
        def get(self, url):
            asked.append(url)
            if url == "https://fom.ru/":
                return html_to_page(url, 200, home)
            if url == "https://fom.ru/rss":
                return html_to_page(url, 200, listing)
            if url in ("https://fom.ru/rss/all", "https://fom.ru/rss/tag/Politika"):
                return Page(url, 200, "application/rss+xml", raw=rss.replace("15435", url[-3:]))
            return Page(url, 404, error="HTTP 404")

    entries = collect.feed_entries(Web(), "https://fom.ru")
    assert asked[-2:] == ["https://fom.ru/rss/all", "https://fom.ru/rss/tag/Politika"]
    assert [e[0] for e in entries] == ["https://fom.ru/Dominanty/all", "https://fom.ru/Dominanty/ika"]


def test_rating_links_on_the_pollster_site():
    page = html_to_page("https://www.yomiuri.co.jp/election/yoron-chosa/20261212-GYT1T00057/", 200,
                        "<body><p>日米共同世論調査</p><ul>"
                        "<li><a href='/election/yoron-chosa/20261115-GYT1T00223/'>高市内閣の支持率ほぼ横ばい５８％、"
                        "防災庁に「期待する」７１％…読売新聞世論調査</a></li>"
                        "<li><a href='/election/yoron-chosa/20261211-GYT1T00330/'>２０２６年日米共同世論調査　質問と回答</a></li>"
                        "<li><a href='https://other.jp/x/'>内閣支持率５０％</a></li></ul></body>")
    links = collect._rating_links(page, page.url, extract.families_for("Approval"))
    assert links == ["https://www.yomiuri.co.jp/election/yoron-chosa/20261115-GYT1T00223/"]


def test_lines_that_link_elsewhere_are_not_read():
    page = html_to_page("https://www.yomiuri.co.jp/politics/20261214-GYT1T00062/", 200,
                        "<body><p>高市首相は米マイアミに到着した。</p><ul><li><a href='/election/yoron-chosa/20261115-GYT1T00223/'>"
                        "高市内閣の支持率５８％、不支持率３０％…読売新聞世論調査</a></li></ul></body>")
    assert collect._own_lines(page, page.url) == ["高市首相は米マイアミに到着した。"]


def test_pdfs_only_from_releases_about_the_rating(series):
    other = ("<html><head><title>5C: 67% le dará más prioridad a estar en familia</title>"
             "<meta property='article:published_time' content='2026-12-14T09:00:00Z'></head><body>"
             "<p>Menú: Aprobación presidencial | Evaluación del Presidente</p>"
             "<a href='https://cadem.cl/wp-content/uploads/2026/12/5C-S2dic26.pdf'>Descargar PDF</a></body></html>")
    sitemap = CADEM_SITEMAP.replace("</urlset>", "<url><loc>https://cadem.cl/estudios/5c-familia-navidad/</loc>"
                                    "<lastmod>2026-12-14</lastmod></url></urlset>")
    fetcher = FakeFetcher()
    get = fetcher.get

    def fake_get(url):
        fetcher.urls.append(url)
        if url == "https://cadem.cl/sitemap_index.xml":
            return Page(url, 200, "application/xml", raw=sitemap)
        if url.endswith("5c-familia-navidad/"):
            return html_to_page(url, 200, other)
        return get(url)

    fetcher.get = fake_get
    collect.collect_series(fetcher, series, people=["José Antonio Kast"], as_of=dt.date(2026, 12, 15),
                           opts=collect.CollectOptions())
    assert "https://cadem.cl/estudios/5c-familia-navidad/" in fetcher.urls
    assert not any(u.endswith(".pdf") for u in fetcher.urls)


def test_old_pages_with_a_fresh_lastmod_are_skipped(series):
    sitemap = CADEM_SITEMAP.replace("</urlset>", "<url><loc>https://cadem.cl/encuestas/plaza-publica-septiembre-2012/</loc>"
                                    "<lastmod>2026-12-10</lastmod></url></urlset>")
    fetcher = FakeFetcher()
    get = fetcher.get

    def fake_get(url):
        fetcher.urls.append(url)
        if url == "https://cadem.cl/sitemap_index.xml":
            return Page(url, 200, "application/xml", raw=sitemap)
        return get(url)

    fetcher.get = fake_get
    collect.collect_series(fetcher, series, people=["José Antonio Kast"], as_of=dt.date(2026, 12, 15),
                           opts=collect.CollectOptions())
    assert "https://cadem.cl/encuestas/plaza-publica-160/" in fetcher.urls
    assert not any("2012" in u for u in fetcher.urls)
