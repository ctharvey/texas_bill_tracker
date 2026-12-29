// The hearings view: upcoming committee hearings, new hearing notices, calendar days and stale feeds. No DOM.
import {transcriptPath} from '../../core/transcripts.js';
const FORMAT = 'texas-bill-today-v1';
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const VID = /^\d{1,9}$/;
const CHAMBERS = ['House', 'Senate'];

const isObject = v => v !== null && typeof v === 'object' && !Array.isArray(v);
const isDay = v => typeof v === 'string' && DAY.test(v);
const text = v => (typeof v === 'string' ? v : '');
const list = v => (Array.isArray(v) ? v : []);
const floorFor = today => (isDay(today) ? today : '');
const idSet = ids => (ids instanceof Set ? ids : Array.isArray(ids) ? new Set(ids) : null);

function meetingsOf(group) {
  return list(group?.meetings).filter(isObject);
}

function billsOf(group) {
  return list(group?.bills).filter(row => isObject(row) && typeof row.id === 'string' && row.id && isDay(row.posted)
    && (row.kind === undefined || row.kind === null || typeof row.kind === 'string'));
}

function dayBucket(days, date, chamber) {
  const key = `${date} ${chamber}`;
  if (!days.has(key)) days.set(key, {date, chamber, calendars: [], placements: []});
  return days.get(key);
}

// The parsed today.json when it has the expected format and both row lists, else null.
export function validSchedule(data) {
  return isObject(data) && data.format === FORMAT && Array.isArray(data.hearings) && Array.isArray(data.placements) ? data : null;
}

// Hearing groups dated today or later, in file order; with `ids` only groups holding those bills, and only those bills.
// Returned groups and bill rows are fresh copies, so the schedule is never mutated.
export function upcomingGroups(schedule, today, ids = null) {
  const wanted = ids === null || ids === undefined ? null : idSet(ids);
  if (ids !== null && ids !== undefined && !wanted) return [];
  const floor = floorFor(today);
  const groups = [];
  for (const group of list(schedule?.hearings)) {
    if (!isObject(group) || !isDay(group.date) || group.date < floor) continue;
    const bills = billsOf(group);
    const kept = wanted ? bills.filter(row => wanted.has(row.id)) : bills;
    if (wanted && !kept.length) continue;
    groups.push({...group, bills: kept.map(row => ({...row}))});
  }
  return groups;
}

// Bills in `ids` with a hearing dated today or later and posted on or after `since` (null `since`: no limit).
// One row per bill, its earliest hearing: {id, kind, date, committee, chamber, time, posted}; time only for a lone meeting.
export function newlyScheduled(schedule, ids, since, today) {
  const wanted = idSet(ids);
  if (!wanted) return [];
  const floor = floorFor(today);
  const sinceDay = isDay(since) ? since : null;
  const rows = new Map();
  for (const group of list(schedule?.hearings)) {
    if (!isObject(group) || !isDay(group.date) || group.date < floor) continue;
    const meetings = meetingsOf(group);
    const time = meetings.length === 1 ? text(meetings[0].time).trim() : '';
    for (const bill of billsOf(group)) {
      if (!wanted.has(bill.id) || (sinceDay && bill.posted < sinceDay)) continue;
      const previous = rows.get(bill.id);
      if (previous && previous.date <= group.date) continue;
      rows.set(bill.id, {id: bill.id, kind: text(bill.kind), date: group.date, committee: text(group.committee), chamber: text(group.chamber), time, posted: bill.posted});
    }
  }
  return [...rows.values()].sort((a, b) => b.posted.localeCompare(a.posted) || a.date.localeCompare(b.date) || a.id.localeCompare(b.id, undefined, {numeric: true}));
}

// The distinct non-empty meeting times of a hearing group, in order: "" or "8:00 AM", "8:00 AM and 1:30 PM", "8:00 AM, 10:00 AM and 1:30 PM".
export function groupTime(group) {
  const times = [];
  for (const meeting of meetingsOf(group)) {
    const time = text(meeting.time).trim();
    if (time && !times.includes(time)) times.push(time);
  }
  if (times.length < 2) return times[0] || '';
  return `${times.slice(0, -1).join(', ')} and ${times[times.length - 1]}`;
}

// Calendar days dated today or later, joining feeds.calendars and placements by (date, chamber).
// Ordered by date, House before Senate: {date, chamber, calendars: [{name, url}], placements: [{bill, calendar}]}.
export function calendarDays(schedule, today) {
  const floor = floorFor(today);
  const days = new Map();
  for (const row of list(schedule?.feeds?.calendars)) {
    if (!isObject(row) || !isDay(row.date) || row.date < floor || !CHAMBERS.includes(row.chamber)) continue;
    if (typeof row.name !== 'string' || !row.name) continue;
    dayBucket(days, row.date, row.chamber).calendars.push({name: row.name, url: text(row.url)});
  }
  for (const row of list(schedule?.placements)) {
    if (!isObject(row) || !isDay(row.date) || row.date < floor || !CHAMBERS.includes(row.chamber)) continue;
    if (typeof row.bill !== 'string' || !row.bill || typeof row.calendar !== 'string' || !row.calendar) continue;
    dayBucket(days, row.date, row.chamber).placements.push({bill: row.bill, calendar: row.calendar});
  }
  return [...days.values()].sort((a, b) => a.date.localeCompare(b.date) || (a.chamber === b.chamber ? 0 : a.chamber === 'House' ? -1 : 1));
}

// The earliest non-empty stale_since among the sources whose key starts with `kind` ("meetings" or "calendars"), else null.
export function staleSince(schedule, kind) {
  if (!isObject(schedule?.sources) || typeof kind !== 'string' || !kind) return null;
  let earliest = null;
  for (const [key, source] of Object.entries(schedule.sources)) {
    if (!key.startsWith(kind) || !isObject(source)) continue;
    const stamp = source.stale_since;
    if (typeof stamp !== 'string' || !stamp.trim()) continue;
    if (earliest === null || stamp < earliest) earliest = stamp;
  }
  return earliest;
}

// The notice url when it parses as https on exactly capitol.texas.gov with no username or password, else "".
export function safeNotice(url) {
  if (typeof url !== 'string' || !url) return '';
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' || parsed.host !== 'capitol.texas.gov' || parsed.username || parsed.password) return '';
    return url;
  } catch {
    return '';
  }
}

const isVideo = v => isObject(v) && typeof v.vid === 'string' && VID.test(v.vid);
const videosOf = group => list(group?.videos).filter(isVideo);
const recentBills = group => list(group?.bills).filter(row => isObject(row) && typeof row.id === 'string' && row.id);

// Recent Senate hearings dated today or earlier that have a recording, newest day first, file order inside a day.
// Returned groups, videos and bill rows are fresh copies, so the schedule is never mutated.
export function recentHearings(schedule, today) {
  const floor = floorFor(today);
  const groups = [];
  for (const group of list(schedule?.recent)) {
    if (!isObject(group) || !isDay(group.date) || group.date > floor) continue;
    const videos = videosOf(group);
    if (!videos.length) continue;
    groups.push({...group, videos: videos.map(video => ({...video})), bills: recentBills(group).map(row => ({...row}))});
  }
  return groups.sort((a, b) => b.date.localeCompare(a.date));
}

// Player links for a group's recordings: "Watch" or, when audio_only, "Listen", plus " part N" for a positive
// integer part; repeated labels get " (2)", " (3)" and so on.
export function watchLinks(videos) {
  const links = [], seen = new Map();
  for (const video of list(videos)) {
    if (!isVideo(video)) continue;
    const label = `${video.audio_only === true ? 'Listen' : 'Watch'}${Number.isInteger(video.part) && video.part > 0 ? ` part ${video.part}` : ''}`;
    const count = (seen.get(label) || 0) + 1;
    seen.set(label, count);
    links.push({
      href: `https://senate.texas.gov/videoplayer.php?vid=${video.vid}&lang=en`,
      label: count > 1 ? `${label} (${count})` : label,
    });
  }
  return links;
}

// A recording's own transcript page when today.json marks it with transcript: true, else null.
export function transcriptLink(video) {
  if (!isVideo(video) || video.transcript !== true) return null;
  return {
    href: transcriptPath(video.vid),
    label: `Transcript${Number.isInteger(video.part) && video.part > 0 ? ` part ${video.part}` : ''}`,
    internal: true,
  };
}

// Player links with the transcript link right beside each flagged recording; unflagged recordings are unchanged.
export function recentLinks(videos) {
  const valid = list(videos).filter(isVideo), players = watchLinks(valid), links = [];
  valid.forEach((video, index) => {
    links.push(players[index]);
    const transcript = transcriptLink(video);
    if (transcript) links.push(transcript);
  });
  return links;
}
