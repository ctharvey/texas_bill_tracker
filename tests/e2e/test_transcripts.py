"""Hearing transcripts (#30): /transcripts lists the published ones and /transcript/<vid> searches one. live/transcripts/
is stubbed; the bills are the fixture snapshot's and the clock is frozen at Nov 12, 2026."""

import json
import re

from playwright.sync_api import expect

VID = "12345"
PART = "23456"
MISSING = "999999999"
VIDEOPLAYER = "https://senate.texas.gov/videoplayer.php"
TRANSCRIPT = {
    "format": "texas-bill-transcript-v1", "vid": VID,
    "meetings": [{"date": "2026-11-10", "committee": "Finance"}],
    "part": None, "audio_only": False, "timing": "exact", "duration_ms": 3725000,
    "collected_at": "2026-11-12T09:00:00Z",
    "paragraphs": [
        {"t": 0, "new": True, "text": "The committee will come to order."},
        {"t": 65000, "new": False, "text": "We are here to consider Senate Bill 1 and the school finance proposal before us."},
        {"t": 130000, "new": True, "text": "Thank you, Chair. School finance is the reason I filed this bill."},
    ],
}
PART_TRANSCRIPT = {
    "format": "texas-bill-transcript-v1", "vid": PART,
    "meetings": [{"date": "2026-11-11", "committee": "State Affairs"}],
    "part": 2, "audio_only": True, "timing": "file", "duration_ms": 780000,
    "collected_at": "2026-11-12T10:00:00Z",
    "paragraphs": [
        {"t": 0, "new": True, "text": "The committee will come to order."},
        {"t": 120000, "new": False, "text": "The second part continues with the remaining witnesses."},
    ],
}


def index_entry(data):
    """One entry of live/transcripts/index.json, the fields the index carries from a page."""
    return {"vid": data["vid"], "meetings": data["meetings"], "part": data["part"],
            "audio_only": data["audio_only"], "duration_ms": data["duration_ms"]}


INDEX = {"format": "texas-bill-transcripts-v1",
         "transcripts": [index_entry(PART_TRANSCRIPT), index_entry(TRANSCRIPT)]}


def stub(device):
    def fulfill(route):
        name = route.request.url.rsplit("/", 1)[-1].split("?")[0].removesuffix(".json")
        body = {"index": INDEX, VID: TRANSCRIPT, PART: PART_TRANSCRIPT}.get(name)
        return route.fulfill(status=200 if body else 404, body=json.dumps(body) if body else "", content_type="application/json")
    device.context.route("**/live/transcripts/*", fulfill)


def schedule():
    """A live/today.json document whose recent Senate hearings list both recordings, flagged as published."""
    return {
        "format": "texas-bill-today-v1", "generated_at": "2026-11-12T14:28:53Z", "sources": {},
        "feeds": {"meetings": [], "calendars": []}, "hearings": [], "placements": [],
        "recent": [{"date": "2026-11-10", "chamber": "Senate", "committee": "Finance", "bills": [],
                    "videos": [{"vid": PART, "part": 2, "audio_only": True, "transcript": True},
                               {"vid": VID, "transcript": True}]}],
    }


def test_a_transcript_shows_its_meeting_paragraphs_and_player_links(device):
    stub(device)
    page = device.open(f"/transcript/{VID}")
    expect(page.locator("#page-title")).to_have_text("Transcript: Senate Finance, Nov 10, 2026")
    meta = page.locator(".transcript-meta")
    expect(meta).to_contain_text("1:02:05")
    expect(meta).to_contain_text("Watch the official recording")
    notice = page.locator(".transcript-notice")
    expect(notice).to_contain_text("not an official record")
    expect(notice).not_to_contain_text("Times can be a few seconds off.")
    paragraphs = page.locator(".transcript-paragraph")
    expect(paragraphs).to_have_count(3)
    first = paragraphs.nth(0)
    expect(first).to_have_attribute("id", "transcript-p-0")
    expect(first.locator(".transcript-time")).to_have_text("0:00")
    expect(first.locator(".transcript-new")).to_have_text("New speaker")
    expect(first.locator(".transcript-context")).to_have_count(0)
    second = paragraphs.nth(1)
    expect(second.locator(".transcript-new")).to_have_count(0)
    expect(second.locator(".transcript-text")).to_have_text(
        "We are here to consider Senate Bill 1 and the school finance proposal before us.")
    time_link = second.locator("a.transcript-time")
    expect(time_link).to_have_text("1:05")
    expect(time_link).to_have_attribute("href", f"{VIDEOPLAYER}?vid={VID}&lang=en&starttime=65")
    expect(time_link).to_have_attribute("target", "_blank")


def test_a_file_timed_part_shows_its_part_and_listen_links(device):
    stub(device)
    page = device.open(f"/transcript/{PART}")
    expect(page.locator("#page-title")).to_have_text("Transcript: Senate State Affairs, Nov 11, 2026")
    meta = page.locator(".transcript-meta")
    expect(meta).to_contain_text("Part 2")
    expect(meta).to_contain_text("13:00")
    expect(meta).to_contain_text("Listen to the official recording")
    expect(page.locator(".transcript-notice")).to_contain_text("Times can be a few seconds off.")
    second = page.locator(".transcript-paragraph").nth(1)
    expect(second.locator(".transcript-time")).to_have_text("2:00")
    expect(second.locator(".transcript-time")).to_have_attribute("aria-label", "Listen from 2:00")
    expect(second.locator("a.transcript-time")).to_have_attribute(
        "href", f"{VIDEOPLAYER}?vid={PART}&lang=en&starttime=114")


def test_search_highlights_matches_and_show_in_context_returns_to_the_paragraph(device):
    stub(device)
    page = device.open(f"/transcript/{VID}")
    expect(page.locator(".transcript-paragraph")).to_have_count(3)
    box = page.locator("#transcript-search")
    box.fill("nonexistent")
    expect(page.locator("#transcript-count")).to_have_text('No passages mention "nonexistent"')
    expect(page.locator(".transcript-paragraph")).to_have_count(0)
    box.fill("school finance")
    expect(page.locator("#transcript-count")).to_have_text('2 passages mention "school finance"')
    expect(page.locator(".transcript-paragraph")).to_have_count(2)
    expect(page.locator(".transcript-paragraph mark")).to_have_text(["school finance", "School finance"])
    context = page.locator(".transcript-paragraph").nth(1).locator(".transcript-context")
    expect(context).to_have_text("Show in context")
    expect(context).to_have_attribute("data-transcript-context", "2")
    context.click()
    expect(page.locator(".transcript-paragraph")).to_have_count(3)
    expect(page.locator(".transcript-paragraph mark")).to_have_count(0)
    expect(page.locator("#transcript-count")).to_have_text("")
    expect(box).to_have_value("")
    expect(page.locator("#transcript-p-2")).to_be_focused()


def test_a_recording_with_no_transcript_says_so(device):
    stub(device)
    page = device.open(f"/transcript/{MISSING}")
    warn = page.locator("#dynamic-content [data-not-found]")
    expect(warn).to_contain_text("There is no transcript for this recording.")
    link = warn.locator("a.text-link")
    expect(link).to_have_text("Watch the official recording")
    expect(link).to_have_attribute("href", f"{VIDEOPLAYER}?vid={MISSING}&lang=en")
    expect(page.locator("#transcript-search")).to_have_count(0)
    page = device.open("#transcript?transcript=not-a-vid")
    expect(page.locator("#dynamic-content [data-not-found]")).to_contain_text(
        "This address names no Senate hearing recording")


def test_the_transcripts_page_lists_the_published_ones_and_leads_to_one(device):
    stub(device)
    page = device.open("/transcripts")
    expect(page.locator("#page-title")).to_have_text("Hearing transcripts.")
    expect(page.locator(".transcript-notice")).to_contain_text("automatic captions")
    days = page.locator(".transcript-day")
    expect(days).to_have_count(2)
    first = days.nth(0)
    expect(first.locator("h2")).to_contain_text("Nov 11, 2026")
    expect(first.locator(".near-count")).to_have_text("1")
    row = first.locator(".article-list li.article-row")
    expect(row.locator("a.article-row-title")).to_have_text("Senate State Affairs")
    expect(row.locator("small")).to_contain_text("Part 2")
    expect(row.locator("small")).to_contain_text("13:00")
    second = days.nth(1)
    expect(second.locator("h2")).to_contain_text("Nov 10, 2026")
    link = second.get_by_role("link", name="Senate Finance")
    expect(link).to_have_attribute("href", f"/transcript/{VID}")
    link.click()
    expect(page).to_have_url(re.compile(rf"/transcript/{VID}$"))
    expect(page.locator("#page-title")).to_have_text("Transcript: Senate Finance, Nov 10, 2026")
    expect(page.locator(".transcript-paragraph")).to_have_count(3)


def test_a_transcripts_page_without_an_index_says_there_are_none(device):
    device.context.route("**/live/transcripts/*", lambda route: route.fulfill(status=404, body=""))
    page = device.open("/transcripts")
    expect(page.locator("#dynamic-content .review-empty")).to_have_text("No hearing transcripts yet.")


def test_today_links_a_flagged_recording_to_its_transcript(device):
    stub(device)
    device.context.route("**/live/today.json", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(schedule())))
    page = device.open("#today")
    recent = page.locator(".today-recent")
    expect(recent.locator("h2")).to_have_text("Recent Senate hearings")
    expect(recent.locator(".hearings-day h3")).to_contain_text("Nov 10, 2026")
    entry = recent.locator(".hearing-entry")
    expect(entry.locator("h4")).to_have_text("Senate Finance")
    links = entry.locator(".calendar-links a.text-link")
    expect(links).to_have_text(["Listen part 2", "Transcript part 2", "Watch", "Transcript"])
    expect(links.nth(1)).to_have_attribute("href", f"/transcript/{PART}")
    expect(links.nth(2)).to_have_attribute("href", f"{VIDEOPLAYER}?vid={VID}&lang=en")
    expect(recent.locator("a.text-link", has_text="All transcripts")).to_have_attribute("href", "/transcripts")
    links.nth(3).click()
    expect(page).to_have_url(re.compile(rf"/transcript/{VID}$"))
    expect(page.locator("#page-title")).to_have_text("Transcript: Senate Finance, Nov 10, 2026")
    expect(page.locator(".transcript-paragraph")).to_have_count(3)
