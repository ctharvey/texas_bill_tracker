"""District pages (#39): a member's district links to its page, which names the member, the district's counties and the
member's bills; /districts lists every district; an address that names no district is not found."""

import re

from playwright.sync_api import expect

LANDGRAF = "A3040"   # Rep. Brooks Landgraf, House 81: Ector, Loving, Ward and Winkler counties.


def test_a_member_page_links_to_its_district_page(device):
    page = device.open(f"#member?code={LANDGRAF}")
    link = page.locator(".member-profile").get_by_role("link", name="District 81")
    expect(link).to_have_attribute("href", "/district/house/81")
    link.click()
    expect(page).to_have_url(re.compile(r"/district/house/81$"))
    expect(page.locator("#page-title")).to_have_text("Texas House District 81")
    content = page.locator("#dynamic-content")
    expect(content.get_by_role("link", name="Rep. Brooks Landgraf").first).to_have_attribute("href", re.compile(rf"^/member/{LANDGRAF}"))
    expect(content.get_by_role("link", name="Ector County", exact=True)).to_have_attribute("href", "/county/ector")
    expect(content.locator(".near-group h3").first).to_contain_text("Bills by Rep. Brooks Landgraf")


def test_the_index_lists_every_district(device):
    page = device.open("/districts")
    expect(page.locator('#dynamic-content a[href^="/district/house/"]')).to_have_count(150)
    expect(page.locator('#dynamic-content a[href^="/district/senate/"]')).to_have_count(31)
    expect(page.locator('#dynamic-content a[href="/district/house/81"]')).to_have_text("District 81")


def test_a_district_that_does_not_exist_is_not_found(device):
    page = device.open("#district?district=senate-32")
    expect(page.locator("#dynamic-content")).to_contain_text("This address names no Texas House or Senate district")
