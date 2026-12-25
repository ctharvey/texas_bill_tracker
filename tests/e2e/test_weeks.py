"""Weekly pages (#65): the Articles page lists the weeks, and a week's page groups its bills by topic. live/weeks/ is
stubbed; the bills are the fixture snapshot's."""

import json
import re

from playwright.sync_api import expect

WEEK = {"format": "texas-bill-week-v1", "week": "2026-11-09", "end": "2026-11-15", "open": False, "previous": None,
        "next": None, "filed_count": 1, "moved_count": 1, "filed": [["Other", ["HB101"]]],
        "moved": [["Labor", [["HB110", "Referred to Business", "2026-11-10"]]]]}
INDEX = {"format": "texas-bill-weeks-v1", "weeks": [["2026-11-09", "2026-11-15", 1, 1]]}


def stub(device):
    def fulfill(route):
        name = route.request.url.rsplit("/", 1)[-1].split("?")[0].removesuffix(".json")
        body = {"index": INDEX, "2026-11-09": WEEK}.get(name)
        return route.fulfill(status=200 if body else 404, body=json.dumps(body) if body else "", content_type="application/json")
    device.context.route("**/live/weeks/*", fulfill)


def test_the_articles_page_leads_to_a_week(device):
    stub(device)
    page = device.open("/articles")
    link = page.locator(".week-list").get_by_role("link", name="Nov 9 to 15, 2026")
    link.click()
    expect(page).to_have_url(re.compile(r"/week/2026-11-09$"))
    expect(page.locator("#page-title")).to_have_text("Texas bills, Nov 9 to 15, 2026")
    moved = page.locator(".week-moved")
    expect(moved.locator("h4")).to_contain_text("Labor")
    expect(moved.locator('.bill-row[data-bill-id="HB110"]')).to_contain_text("Referred to Business, Nov 10")
    expect(page.locator('.week-filed .bill-row[data-bill-id="HB101"]')).to_be_visible()


def test_a_date_that_names_no_week_is_not_found(device):
    stub(device)
    page = device.open("/week/2026-11-10")
    expect(page.locator("#dynamic-content [data-not-found]")).to_contain_text("This address names no week")
    page = device.open("/week/2026-11-16")
    expect(page.locator("#dynamic-content [data-not-found]")).to_contain_text("No bill was filed or moved in this week")
