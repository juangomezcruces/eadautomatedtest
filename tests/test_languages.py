"""Reading values in Korean, Japanese, Chinese, Russian, Ukrainian, Bulgarian and Arabic."""

import datetime as dt

import pytest

from eap_agents import extract, leaders

APPROVAL = extract.families_for("Approval")
LEE, ISHIBA = leaders.name_tokens("이재명"), leaders.name_tokens("石破茂")
PUTIN, ZELENSKY = leaders.name_tokens("Владимир Владимирович Путин"), leaders.name_tokens("Володимир Зеленський")


@pytest.mark.parametrize("text, families, tokens, office, expected", [
    # Korean: Gallup Korea, Realmeter
    ("이재명 대통령 직무 긍정률은 25%, 부정률은 64%로 나타났다.", APPROVAL, LEE, None, (25, 64)),
    ("이재명 대통령의 국정수행에 대한 긍정 평가는 40.1%, 부정 평가는 56.8%였다.", APPROVAL, LEE, None, (40.1, 56.8)),
    ("대통령 직무 수행 평가: 잘하고 있다 25%, 잘못하고 있다 64%", APPROVAL, LEE, None, (25, 64)),
    ("대통령 직무 긍정률은 지난주보다 3%p 하락한 25%, 부정률은 2%p 오른 64%", APPROVAL, LEE, None, (25, 64)),
    # Japanese: NHK, newspapers; full-width digits
    ("石破内閣を「支持する」と答えた人は、先月の調査より3ポイント下がって38%、「支持しない」と答えた人は5ポイント上がって45%でした。",
     extract.families_for("Cabinet Support"), ISHIBA, None, (38, 45)),
    ("内閣支持率は３５％で、不支持率は５０％だった。", extract.families_for("Cabinet Support"), ISHIBA, None, (35, 50)),
    # Chinese (Hong Kong)
    ("市民對特區政府的滿意度為40.3%，不滿意度為45.1%。", extract.families_for("Satisfaction"), [], None, (40.3, 45.1)),
    # Russian: Levada, VTsIOM, FOM
    ("Деятельность Владимира Путина на посту президента одобряют 85% россиян, не одобряют — 14%.",
     APPROVAL, PUTIN, "president", (85, 14)),
    ("Владимиру Путину доверяют 79,2% россиян, не доверяют 15,9%.", extract.families_for("Trust"), PUTIN, "president",
     (79.2, 15.9)),
    ("Работу Владимира Путина на посту президента оценивают как хорошую 78% россиян, как плохую — 11%.",
     extract.families_for("Approval", "работает скорее хорошо или скорее плохо"), PUTIN, "president", (78, 11)),
    # Ukrainian: KIIS, Razumkov
    ("Зеленському довіряють 60% українців, не довіряють — 35%.", extract.families_for("Trust"), ZELENSKY, "president",
     (60, 35)),
    ("Діяльність Президента України позитивно оцінюють 45%, негативно — 40%.",
     extract.families_for("Support", "Як Ви оцінюєте"), ZELENSKY, "president", (45, 40)),
    # Bulgarian: TREND
    ("Положително оценяват работата на президента 41%, отрицателно - 47%.", extract.families_for("Evaluate"), [],
     "president", (41, 47)),
    # Arabic, with Arabic-Indic digits
    ("بلغت نسبة الموافقة على أداء رئيس الوزراء ٥٥٫٥٪ مقابل ٣٠٪ غير موافقين", APPROVAL, [], "government", (55.5, 30)),
])
def test_read_values_in_other_scripts(text, families, tokens, office, expected):
    r = extract.read_values(text, families)
    assert r, text
    assert (r[0].positive, r[0].negative) == expected
    assert extract.about_leader(text, r[0], tokens, office=office), text


@pytest.mark.parametrize("text, families, tokens, office", [
    ("정당 지지도는 더불어민주당 40%, 국민의힘 25%였다.", APPROVAL, LEE, None),            # parties
    ("자민당의 지지율은 25%였다.", APPROVAL, ISHIBA, None),
    ("自民党の支持率は25%、立憲民主党は10%だった。", APPROVAL, ISHIBA, None),            # parties
    ("Деятельность правительства одобряют 52%, не одобряют 40%.", APPROVAL, PUTIN, "president"),  # not the president
    ("Михаилу Мишустину доверяют 60%, не доверяют 30%.", extract.families_for("Trust"), PUTIN, "president"),
    ("През ноември 23% от българите оценяват положително работата на 52-рото Народно събрание, докато 65% дават "
     "отрицателна оценка.", extract.families_for("Approval", "Вие лично как оценявате работата на правителството"),
     [], "government"),
])
def test_other_subjects_in_other_scripts(text, families, tokens, office):
    others = leaders.name_tokens("Михаил Владимирович Мишустин")
    assert not any(extract.about_leader(text, r, tokens, others=others, office=office)
                   for r in extract.read_values(text, families)), text


def test_names_and_numbers():
    assert leaders.name_tokens("Владимир Владимирович Путин") == ["путин"]  # no patronymic
    assert extract.mentions("Зеленського підтримують", ZELENSKY)  # inflected
    assert extract.mentions("이재명 대통령은", LEE) and extract.mentions("石破首相", ["石破"])
    assert extract.sample_size("전국 성인 1,001명 대상") == 1001
    assert extract.sample_size("опрошено 1600 человек") == 1600
    assert extract.script_of("Путин") == "cyrillic" and extract.script_of("支持率") == "cjk"


def test_collect_series_picks_articles_by_sitemap_headline():
    import datetime as dt

    from eap_agents import collect
    from eap_agents.web import Page, html_to_page

    sitemap = """<?xml version="1.0"?><urlset xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
    <url><loc>https://news.web.nhk/newsweb/na/na-k1001</loc><news:news>
      <news:publication_date>2026-12-08T19:00:00+09:00</news:publication_date>
      <news:title><![CDATA[内閣支持率 NHK世論調査]]></news:title></news:news></url>
    <url><loc>https://news.web.nhk/newsweb/na/na-k1002</loc><news:news>
      <news:publication_date>2026-12-09T10:00:00+09:00</news:publication_date>
      <news:title>トレンドマイクロで個人情報が漏えい</news:title></news:news></url>
    </urlset>"""
    article = ("<html><head><title>内閣支持率 NHK世論調査</title></head><body><p>NHKの世論調査によりますと、"
               "高市内閣を「支持する」と答えた人は、先月の調査より2ポイント下がって60%、"
               "「支持しない」と答えた人は3ポイント上がって25%でした。</p></body></html>")
    urls = []

    class Web:
        requests_made, _robots = 0, {}

        def allowed(self, url):
            return True

        def get(self, url):
            urls.append(url)
            if url == "https://news.web.nhk/sitemap_index.xml":
                return Page(url, 200, "application/xml", raw=sitemap)
            if url.endswith("na-k1001"):
                return html_to_page(url, 200, article)
            return Page(url, 404, error="HTTP 404")

    series = {"country_key": "Japan", "series": "NHK", "pollster": "NHK Poll", "office": "executive",
              "question_type": "Cabinet Support", "question_wording": "", "search_from": "2026-11-10",
              "last_marginal_date": "2026-11-09", "typical_interval_days": 30,
              "recent_marginals": [{"date": "2026-11-09", "positive": 62, "negative": 22, "neutral": None}],
              "known_source_urls": [], "known_source_domains": ["news.web.nhk"]}
    obs, cov, _ = collect.collect_series(Web(), series, people=["Sanae Takaichi"], as_of=dt.date(2026, 12, 15),
                                         opts=collect.CollectOptions(), aliases={"Sanae Takaichi": ["Sanae Takaichi", "高市早苗", "高市"]})
    assert [(o["publication_date"], o["positive"], o["negative"], o["leader"]) for o in obs] == [
        ("2026-12-08", 60, 25, "Sanae Takaichi")]
    assert not any(u.endswith("na-k1002") for u in urls)  # an article whose headline is not a poll
    assert extract.read_values("米国を選んだのは支持層では49%、不支持層で39%だった", APPROVAL) == []


def test_subgroups_and_other_pollsters():
    trust = extract.families_for("Trust")
    sub = "серед тих, хто переконаний у щирості респондентів, довіряють Президенту України 55%, не довіряють — 39%"
    r = extract.read_values(sub, trust)
    assert r and not extract.about_leader(sub, r[0], ZELENSKY, office="president")
    en = "among those who are convinced of the sincerity of respondents, 55% trust the President of Ukraine, 39% distrust him"
    r = extract.read_values(en, trust)
    assert r and not extract.about_leader(en, r[0], ZELENSKY, office="president")


def test_a_name_in_the_paragraph_before_is_not_the_subject():
    from eap_agents import collect
    from eap_agents.web import Page
    text = ("— Тоді згадаємо ще Валерія Залужного, колишнього головнокомандувача ЗСУ. Колись він, здається, "
            "був популярнішим навіть більше, ніж Зеленський.\n"
            "— Йому довіряють 73%, але не довіряють більше ніж Бровді — 21%. Швидше за все тому, що Бровді "
            "не знають 19%, а Залужного лише 2%.")
    page = Page("https://razumkov.org.ua/statti/x", 200, "text/html", text=text)
    out = []
    collect._candidates_from_page(page, page.url, dt.date(2026, 7, 28), True, "razumkov.org.ua",
                                  ["Volodymyr Zelenskyy"], {}, ZELENSKY, [], extract.families_for("Trust"),
                                  "president", out)
    assert out == []
