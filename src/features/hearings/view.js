// The Today page's hearings and floor calendars, drawn from state.schedule (live/today.json, loaded by app.js).
// Everything from the file is escaped; notice and calendar links go through safeNotice. No DOM.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {dateText} from '../../core/format.js';
import {chicagoDate} from '../../taxonomy.js';
import {upcomingGroups, groupTime, calendarDays, staleSince, safeNotice, recentHearings, recentLinks} from './model.js';
import {billRow, billRows} from '../bills/row.js';

const SHOWN = 5;  // Bills under one hearing group or calendar; the rest sit behind "N more bills".
const SEP = ' \u00b7 ';
const isObject = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const text = v => (typeof v === 'string' ? v : '');
const list = v => (Array.isArray(v) ? v : []);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

const billsById = () => new Map(list(state.bills).map(bill => [bill.id, bill]));

// "Nov 12, 2026", with "Today, " in front when the day is today.
const dayHeading = (date, today) => `${date === today ? 'Today, ' : ''}${dateText(date)}`;

// One day's entries. The first day is open; later days fold under their heading so the day's bills stay in reach.
function dayBlock(name, date, today, first, count, body) {
  const heading = `<h3>${esc(dayHeading(date, today))}</h3>`;
  return first ? `<div class="${name}">${heading}${body}</div>`
    : `<details class="${name} day-more"><summary>${heading} <span>${esc(count)}</span></summary>${body}</details>`;
}

// The first SHOWN rows, the rest in a native details so the section stays short on a phone.
function billList(rows) {
  const rest = rows.slice(SHOWN);
  if (!rest.length) return billRows(rows);
  return `${billRows(rows.slice(0, SHOWN))}<details class="hearings-more"><summary>${esc(plural(rest.length, 'more bill', 'more bills'))}</summary>${billRows(rest)}</details>`;
}

// The bill rows of one group's bill list, skipping bills missing from the snapshot.
function rowsFor(entries, byId, actionFor) {
  const rows = [];
  for (const entry of list(entries)) {
    if (!isObject(entry) || typeof entry.id !== 'string') continue;
    const bill = byId.get(entry.id);
    if (bill) rows.push(billRow(bill, {action: actionFor(entry)}));
  }
  return rows;
}

const staleLine = (stamp, what) => (stamp
  ? `<p class="today-stale">${esc(what)} were last updated before ${esc(dateText(chicagoDate(stamp)))}; the official feed is not answering.</p>`
  : '');

// One committee meeting: its room, its note and, when the url is safe, a "Notice" link named for the meeting.
function meetingLine(meeting, showTime, label) {
  const time = text(meeting.time).trim();
  const parts = [];
  if (showTime && time) parts.push(esc(time));
  const room = text(meeting.room).trim(), note = text(meeting.time_note).trim();
  if (room) parts.push(esc(room));
  if (note) parts.push(esc(note));
  const href = safeNotice(meeting.notice_url);
  if (href) {
    const name = `Notice for ${label}${time ? `, ${time}` : ''}`;
    parts.push(`<a class="text-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer" aria-label="${esc(name)}">Notice</a>`);
  }
  return parts.length ? `<li>${parts.join(SEP)}</li>` : '';
}

// One hearing group: its heading line (times, then chamber and committee), its meetings, then its bills.
function hearingEntry(group, byId) {
  const chamber = text(group.chamber).trim(), committee = text(group.committee).trim();
  const name = [chamber, committee].filter(Boolean).join(' ');
  const time = groupTime(group);
  const heading = [time ? `<span class="hearing-time">${esc(time)}</span>` : '', esc(name)].filter(Boolean).join(' ');
  const meetings = list(group.meetings).filter(isObject);
  const label = `${name || 'committee meeting'}, ${dateText(group.date)}`;
  const lines = meetings.map(meeting => meetingLine(meeting, meetings.length > 1, label)).filter(Boolean);
  const sessions = lines.length ? `<ul class="hearing-meetings">${lines.join('')}</ul>`
    : meetings.length ? '' : '<p class="hearing-empty">Time and room not posted yet.</p>';
  const rows = rowsFor(group.bills, byId, entry => (entry.kind === 'meeting' ? 'Formal meeting' : 'Public hearing'));
  const bills = rows.length ? billList(rows)
    : meetings.length ? '<p class="hearing-empty">No bills are recorded for this meeting yet.</p>' : '';
  return `<article class="hearing-entry">${heading ? `<h4>${heading}</h4>` : ''}${sessions}${bills}</article>`;
}

// Upcoming hearings and committee meetings, by day (Today first, then the soonest); '' when there is nothing to say.
export function hearingsMarkup(today) {
  const schedule = state.schedule;
  if (!schedule) return '';
  const groups = upcomingGroups(schedule, today), stale = staleSince(schedule, 'meetings');
  if (!groups.length && !stale) return '';
  const byId = billsById();
  const dates = [...new Set(groups.map(group => group.date))].sort();
  const days = dates.map((date, i) => {
    const onDay = groups.filter(group => group.date === date);
    return dayBlock('hearings-day', date, today, !i, plural(onDay.length, 'committee', 'committees'), onDay.map(group => hearingEntry(group, byId)).join(''));
  }).join('');
  return `<section class="today-hearings" aria-labelledby="today-hearings-heading"><h2 id="today-hearings-heading">Hearings and committee meetings</h2>${staleLine(stale, 'Times and rooms')}${days}</section>`;
}

// One chamber's floor calendar on one day: the official calendar links, then the bills placed on them.
function calendarEntry(bucket, byId) {
  const links = list(bucket.calendars).map(calendar => {
    const name = text(calendar?.name), href = safeNotice(calendar?.url);
    return href ? `<a class="text-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a>` : esc(name);
  }).filter(Boolean);
  const rows = rowsFor(list(bucket.placements).map(placed => ({id: placed?.bill, calendar: placed?.calendar})), byId,
    placed => `On the ${text(placed.calendar)}`);
  return `<article class="calendar-entry"><h4>${esc(text(bucket.chamber))}</h4>`
    + `${links.length ? `<p class="calendar-links">${links.join(SEP)}</p>` : ''}${rows.length ? billList(rows) : ''}</article>`;
}

// Upcoming floor calendars, by day and chamber; '' when there is nothing to say.
export function calendarsMarkup(today) {
  const schedule = state.schedule;
  if (!schedule) return '';
  const buckets = calendarDays(schedule, today), stale = staleSince(schedule, 'calendars');
  if (!buckets.length && !stale) return '';
  const byId = billsById();
  const dates = [...new Set(buckets.map(bucket => bucket.date))];
  const days = dates.map((date, i) => {
    const onDay = buckets.filter(bucket => bucket.date === date);
    return dayBlock('calendars-day', date, today, !i, onDay.map(bucket => text(bucket.chamber)).filter(Boolean).join(' and '), onDay.map(bucket => calendarEntry(bucket, byId)).join(''));
  }).join('');
  return `<section class="today-calendars" aria-labelledby="today-calendars-heading"><h2 id="today-calendars-heading">Floor calendars</h2>${staleLine(stale, 'Floor calendars')}${days}</section>`;
}

// One recorded Senate hearing: its committee, the player links and the bills listed on the hearing's notice.
function recentEntry(group, byId) {
  const committee = text(group.committee).trim();
  const name = ['Senate', committee].filter(Boolean).join(' ');
  const label = `${name}, ${dateText(group.date)} (opens the Senate's website)`;
  const short = `${name}, ${dateText(group.date)}`;
  const links = recentLinks(group.videos).map(link => link.internal
    ? `<a class="text-link" href="${esc(link.href)}" aria-label="${esc(`${link.label}: ${short}`)}">${esc(link.label)}</a>`
    : `<a class="text-link" href="${esc(link.href)}" target="_blank" rel="noopener noreferrer" aria-label="${esc(`${link.label}: ${label}`)}">${esc(link.label)}</a>`);
  const rows = rowsFor(group.bills, byId, entry => (entry.kind === 'meeting' ? 'Listed for this meeting' : 'Listed for this hearing'));
  return `<article class="hearing-entry"><h4>${esc(name)}</h4>`
    + `${links.length ? `<p class="calendar-links">${links.join(SEP)}</p>` : ''}${rows.length ? billList(rows) : ''}</article>`;
}

// Recent Senate hearings, newest day first, from the recordings the schedule lists; '' when there are none.
export function recentMarkup(today) {
  const schedule = state.schedule;
  if (!schedule) return '';
  const groups = recentHearings(schedule, today);
  if (!groups.length) return '';
  const byId = billsById();
  const dates = [...new Set(groups.map(group => group.date))];
  const days = dates.map((date, i) => {
    const onDay = groups.filter(group => group.date === date);
    return dayBlock('hearings-day', date, today, !i, plural(onDay.length, 'committee', 'committees'), onDay.map(group => recentEntry(group, byId)).join(''));
  }).join('');
  const hasTranscript = groups.some(group => recentLinks(group.videos).some(link => link.internal));
  const all = hasTranscript ? ' <a class="text-link" href="/transcripts">All transcripts</a>' : '';
  return `<section class="today-recent" aria-labelledby="today-recent-heading"><h2 id="today-recent-heading">Recent Senate hearings</h2><p class="hearing-empty">Official recordings on the Senate's website, usually posted after the hearing.${all}</p>${days}</section>`;
}
