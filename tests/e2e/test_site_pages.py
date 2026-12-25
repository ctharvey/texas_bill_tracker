"""SEO chunk 5: member, topic, agency, about, home, today and agencies pages arrive as the data run's static HTML (live/share,
served for the path as the gateway serves it when the file exists) and the app takes each one over in place: the
static marker goes, the address stays (or gets the member's right slug), and the app's canonical is the page's own."""

import html
import re
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect

SITE = "https://billatlas.org"
CANONICAL = re.compile(r'<link rel="canonical" href="https://billatlas\.org([^"]*)"')
VIEW = re.compile(r'data-static-view="([^"]+)"')
TITLE = re.compile(r"<title>([^<]+)</title>")
DESCRIPTION = re.compile(r'<meta name="description" content="([^"]*)"')

# (address, static file, static view, the app's #page-title). None: the title comes from the static page's own
# <title>, so the test checks that the static page and the app name the same member, topic or agency.
PAGES = [
    ("/member/A1110/jose-menendez", "member/A1110.html", "member:A1110", None),
    ("/topic/education", "topic/education.html", "topic:education", None),
    ("/agency/tea", "agency/tea.html", "agency:tea", None),
    ("/about/method", "about/method.html", "about:method", "How the atlas works."),
    ("/about/saving", "about/saving.html", "about:saving", "Save your work."),
    ("/about/data", "about/data.html", "about:data", "Behind the tracker."),
    ("/", "home.html", "page:home", "This session, at a glance."),
    ("/today", "today.html", "page:today", "Today at the Lege."),
    ("/agencies", "agencies.html", "page:agencies", "Follow the agencies."),
    ("/bills", "bills.html", "page:bills", "Bills by number."),
    ("/bills/hb/100", "bills/hb/100.html", "range:HB-100", None),
    ("/counties", "counties.html", "page:counties", "Texas counties."),
    ("/county/harris", "county/harris.html", "county:harris", "Harris County"),
    ("/districts", "districts.html", "page:districts", "Texas districts."),
    ("/district/house/6", "district/house/6.html", "district:house-6", "Texas House District 6"),
    ("/articles", "articles.html", "page:articles", "Articles."),
    ("/articles/hb1285-flood-disclosures-home-sales", "articles/hb1285-flood-disclosures-home-sales.html",
     "article:hb1285-flood-disclosures-home-sales", "HB 1285 would have Texas home sellers disclose more about flooding"),
]


def serve_static(device, path, body):
    """Answer the document request for `path` with the static page; returns the list of paths it answered."""
    served = []

    def handle(route):
        if route.request.resource_type != "document":
            route.continue_()
            return
        served.append(urlsplit(route.request.url).path)
        route.fulfill(status=200, body=body, content_type="text/html; charset=utf-8")

    device.context.route(lambda url: urlsplit(url).path == path, handle)
    return served


def name_in(page_title):
    """'Education: Texas bills · Bill Atlas' -> 'Education'; 'Sen. Jose Menendez, Texas Senate District 26 · Bill Atlas'
    -> 'Sen. Jose Menendez'."""
    return html.unescape(page_title).split(" · ")[0].split(": ")[0].split(", Texas ")[0]


@pytest.mark.parametrize("path,file,view,title", PAGES, ids=[p[1] for p in PAGES])
def test_static_page_is_taken_over_in_place(device, site_pages, path, file, view, title):
    static = (site_pages / file).read_text("utf-8")
    assert VIEW.search(static).group(1) == view
    assert CANONICAL.search(static).group(1) == path
    title = title or name_in(TITLE.search(static).group(1))
    served = serve_static(device, path, static)
    page = device.open(path)
    assert served == [path]  # the page the browser got was the static one
    expect(page.locator("#dynamic-content[data-static-view]")).to_have_count(0)
    expect(page.locator("#page-title")).to_contain_text(title)
    assert urlsplit(page.url).path == path  # no redirect
    expect(page.locator('link[rel="canonical"]')).to_have_attribute("href", SITE + path)
    expect(page.locator('meta[name="robots"][content*="noindex"]')).to_have_count(0)


@pytest.mark.parametrize("path,file,view", [("/explorer", "explorer.html", "page:all"), ("/review", "review.html", "page:review")],
                         ids=["explorer.html", "review.html"])
def test_unindexed_static_page_keeps_its_own_canonical(device, site_pages, path, file, view):
    """#56: not indexed, but named as itself (not the home page) both in the static page and once the app takes over."""
    static = (site_pages / file).read_text("utf-8")
    assert VIEW.search(static).group(1) == view
    assert CANONICAL.search(static).group(1) == path
    assert '<meta name="robots" content="noindex, follow">' in static
    served = serve_static(device, path, static)
    page = device.open(path)
    assert served == [path]
    expect(page.locator("#dynamic-content[data-static-view]")).to_have_count(0)
    assert urlsplit(page.url).path == path
    expect(page.locator('link[rel="canonical"]')).to_have_attribute("href", SITE + path)
    expect(page.locator('meta[name="robots"]')).to_have_attribute("content", "noindex, follow")


def test_member_page_with_a_wrong_slug_gets_the_right_address(device, site_pages):
    static = (site_pages / "member/A1110.html").read_text("utf-8")
    served = serve_static(device, "/member/A1110/x", static)  # the gateway serves the page for any slug
    page = device.open("/member/A1110/x")
    assert served == ["/member/A1110/x"]
    expect(page.locator("#dynamic-content[data-static-view]")).to_have_count(0)
    expect(page).to_have_url(re.compile(r"/member/A1110/jose-menendez$"))
    expect(page.locator('link[rel="canonical"]')).to_have_attribute("href", f"{SITE}/member/A1110/jose-menendez")


def test_topic_and_agency_pages_list_their_bills(device, site_pages):
    rows = "#dynamic-content .today-group a.bill-number[data-open]"
    for path, file in (("/topic/education", "topic/education.html"), ("/agency/tea", "agency/tea.html")):
        static = (site_pages / file).read_text("utf-8")
        listed = set(re.findall(r'href="https://billatlas\.org/bill/([A-Z]+[0-9]+)"', static))
        assert 0 < len(listed) <= 100  # the static list's cap
        serve_static(device, path, static)
        page = device.open(path)
        expect(page.locator("#dynamic-content[data-static-view]")).to_have_count(0)
        shown = page.locator(rows).evaluate_all("links => links.map(a => a.dataset.open)")
        # The app shows 30 at a time. Both lists are newest first, so the app's first rows are among the static page's.
        assert set(shown) <= listed, sorted(set(shown) - listed)[:5]
        total = int(re.match(r"(\d+) bills? in this snapshot", page.locator("#dynamic-content .near-hint").first.inner_text()).group(1))
        assert len(shown) == min(30, total)
        if total > 30:
            page.locator("[data-group-more]").click()
            expect(page.locator(rows)).to_have_count(min(60, total))


def test_unknown_topic_and_agency_say_so(device):
    page = device.open("/topic/no-such-topic")  # no static file: the gateway serves the app
    expect(page.locator("#dynamic-content .section-head h2")).to_have_text("Topic not found")
    page = device.open("/agency/no-such-agency")
    expect(page.locator("#dynamic-content .section-head h2")).to_have_text("Agency not found")


@pytest.mark.parametrize("path,file,view,title", PAGES, ids=[p[1] for p in PAGES])
def test_static_head_stays_after_takeover(device, site_pages, path, file, view, title):
    """SEO chunk 6: the static head is the indexed one, so the app leaves it alone at the page's own address."""
    static = (site_pages / file).read_text("utf-8")
    serve_static(device, path, static)
    page = device.open(path)
    expect(page.locator("#dynamic-content[data-static-view]")).to_have_count(0)
    expect(page.locator("#page-title")).not_to_be_empty()
    assert page.title() == html.unescape(TITLE.search(static).group(1))
    expect(page.locator('meta[name="description"]')).to_have_attribute(
        "content", html.unescape(DESCRIPTION.search(static).group(1)))
    expect(page.locator('script[type="application/ld+json"]')).to_have_count(static.count("application/ld+json"))


def test_moving_in_the_app_writes_the_new_pages_head(device, site_pages):
    """After an in-app move the app writes the head itself, in the static pages' format (src/core/head.js)."""
    serve_static(device, "/topic/education", (site_pages / "topic/education.html").read_text("utf-8"))
    page = device.open("/topic/education")
    expect(page.locator("#dynamic-content[data-static-view]")).to_have_count(0)
    first = page.locator("#dynamic-content .today-group a.bill-number[data-open]").first
    bill = first.get_attribute("data-open")
    first.click()
    expect(page).to_have_url(re.compile(rf"/bill/{bill}$"))
    static = (site_pages / f"{bill}.html").read_text("utf-8")  # The bill's own static page, built by the data run.
    expect(page).to_have_title(html.unescape(TITLE.search(static).group(1)))
    description = html.unescape(DESCRIPTION.search(static).group(1))
    expect(page.locator('meta[name="description"]')).to_have_attribute("content", description)
    expect(page.locator('meta[property="og:description"]')).to_have_attribute("content", description)
    expect(page.locator('meta[property="og:title"]')).to_have_attribute(
        "content", html.unescape(TITLE.search(static).group(1)).rsplit(" · ", 1)[0])
    expect(page.locator('link[rel="canonical"]')).to_have_attribute("href", f"{SITE}/bill/{bill}")
    expect(page.locator('meta[property="og:url"]')).to_have_attribute("content", f"{SITE}/bill/{bill}")
    expect(page.locator('meta[name="robots"]')).to_have_count(0)
    page.locator('[data-view="all"]').first.click()  # The explorer: filterable, so not indexed, but named as itself (#56).
    expect(page).to_have_title("Bill explorer · Bill Atlas")
    expect(page.locator('meta[name="robots"]')).to_have_attribute("content", "noindex, follow")
    expect(page.locator('link[rel="canonical"]')).to_have_attribute("href", f"{SITE}/explorer")
