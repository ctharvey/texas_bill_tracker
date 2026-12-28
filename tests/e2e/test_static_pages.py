"""Method, saving, data and agencies pages: headings, the promises people rely on, and the agency index."""

import re

from playwright.sync_api import expect


def test_method_page(device):
    page = device.open("#method")
    expect(page.locator("#page-title")).to_contain_text("How the atlas works.")
    expect(page.locator(".section-head h2")).to_have_text("Verified facts first. Forecasts second.")
    cards = page.locator(".method-card")
    expect(cards).to_have_count(7)
    assert [c.locator("h3").inner_text() for c in cards.all()] == [
        "What is affected", "Who filed it", "Chance of a hearing", "Likelihood of passage",
        "What changes over time", "Who Luna is", "Known limitations"]
    expect(page.locator(".info-callout")).to_contain_text("A filed bill is not a viable bill by default.")
    expect(cards.nth(3)).to_contain_text("No passage probabilities are currently claimed.")


def test_saving_page_headings(device):
    page = device.open("#saving")
    expect(page.locator("#page-title")).to_contain_text("Save your work.")
    heads = page.locator(".section-head h2").all_inner_texts()
    assert heads == ["Saving and sharing your info", "What is stored, and where"]
    expect(page.locator(".info-callout").first).to_contain_text("There are no logins on this site.")
    assert page.locator(".saving-reference-title").all_inner_texts() == ["Share your watchlist", "Saving on your devices"]
    choices = page.locator(".sharing-options article")
    assert choices.locator("h3").all_text_contents() == ["Share a snapshot", "Share a live list"]
    expect(choices.first).to_contain_text("Copy share link")
    expect(choices.last).to_contain_text("Copy view-only link")
    topic = page.locator(".saving-reference details").filter(has_text="Private sync links")
    topic.locator("summary").click()
    expect(topic.locator("p")).to_be_visible()
    expect(topic).to_contain_text("anyone with it can change the list")


def test_saving_page_privacy_promises(device):
    page = device.open("#saving")
    card = page.locator(".subpage-card")
    expect(card.locator(".data-field", has_text="Retention")).to_contain_text(
        "A sync link unused for a year is deleted. Deleting it yourself removes it from the service at once and from"
        " daily backups within 8 days")
    text = card.inner_text()
    assert "removes it from the service at once and from daily backups within 8 days" in text
    assert "A sync link unused for a year is deleted" in text
    expect(card.locator(".data-field", has_text="Never collected")).to_contain_text(
        "Names, email addresses, accounts, tracking cookies or analytics")
    expect(card.locator(".data-field", has_text="On this device")).to_contain_text("your sync link if you made one")
    expect(card.locator(".data-field", has_text="On the server")).to_contain_text("the database cannot be used to open a list")
    expect(card.locator(".data-field", has_text="Abuse limits")).to_contain_text("never writes addresses down")


def test_saving_page_reports_this_device(device):
    page = device.open("#saving")
    expect(page.locator(".data-field:not(.long)", has_text="This device")).to_contain_text("Not synced · 0 bills watched")
    expect(page.locator(".data-field", has_text="Sync on this site")).to_contain_text("Available")


def test_saving_page_link_to_watchlist(device):
    page = device.open("#saving")
    page.locator('.section-head [data-view="watchlist"]').click()
    expect(page.locator("#page-title")).to_contain_text("Your watchlist.")
    assert page.url.endswith("/watchlist")


def test_data_page(device):
    page = device.open("#data")
    expect(page.locator("#page-title")).to_contain_text("Behind the tracker.")
    expect(page.locator(".section-head h2")).to_have_text("Source, coverage & export")
    field = lambda label: page.locator(".data-field", has_text=label).locator(".data-value")
    expect(field("Legislative session")).to_have_text("90R · 2027")
    expect(field("Snapshot mode")).to_have_text("official-ftp")
    expect(field("Read from")).to_have_text("Live server snapshot")
    loaded = int(field("Loaded records").inner_text())
    assert loaded == int(page.locator("#nav-all").inner_text().replace(",", ""))
    expect(field("Luna reviews")).to_contain_text("with published tags · updated")
    expect(field("Member roster")).to_contain_text("House")
    expect(page.locator(".info-callout")).to_contain_text("Official source policy:")
    expect(page.locator("#import-trigger")).to_be_visible()
    expect(page.locator("#export-csv")).to_be_visible()
    expect(page.locator('a[href="https://github.com/ctharvey/texas_bill_tracker"]').first).to_be_visible()


def test_agencies_index_lists_agencies_with_counts(device):
    page = device.open("#agencies")
    expect(page.locator("#page-title")).to_contain_text("Follow the agencies.")
    expect(page.locator(".section-head h2")).to_have_text("Texas state agencies")
    rows = page.locator(".agency-list > li:not([hidden]) .agency-row")
    assert rows.count() > 30
    first = rows.first
    expect(first.locator(".agency-code")).to_have_text("TEA")
    expect(first.locator("strong")).to_have_text("Texas Education Agency")
    expect(first.locator(".hits")).to_have_text(re.compile(r"^\d+ bills$"))
    # Sorted by how many bills each agency touches; agencies with none wait behind "Show all".
    hits = [int(h.split()[0]) for h in rows.locator(".hits").all_inner_texts()]
    assert hits == sorted(hits, reverse=True)
    assert hits[-1] > 0
    expect(page.locator(".agency-row", has_text="Texas Facilities Commission").locator(".hits")).to_have_text("1 bill")
    linked = page.locator(".section-head .subtitle").inner_text()
    assert re.fullmatch(r"\d+ with possible links in this snapshot", linked)
    total = page.locator(".agency-list > li").count()
    show_all = page.locator("#agency-show-all")
    expect(show_all).to_have_text(f"Show all {total}")
    show_all.click()
    expect(page.locator(".agency-list > li:not([hidden])")).to_have_count(total)
    show_all.click()
    expect(page.locator(".agency-list > li:not([hidden])")).to_have_count(len(hits))


def test_agency_card_opens_the_explorer_filtered_to_that_agency(device):
    page = device.open("#agencies")
    card = page.locator(".agency-row", has_text="Texas Education Agency")
    claimed = int(card.locator(".hits").inner_text().split()[0])
    card.click()
    expect(page.locator("#page-title")).to_contain_text("See what’s moving.")
    assert "agency=tea" in page.url.lower()
    expect(page.locator("#filter-agency")).to_have_value(re.compile("Education Agency"))
    # The explorer shows at least the bills the directory promised (companion-linked bills may add more).
    shown = int(page.locator("#result-count").inner_text().split()[0].replace(",", ""))
    assert shown >= claimed
    assert shown < int(page.locator("#nav-all").inner_text().replace(",", ""))
