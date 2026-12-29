// Hearing transcripts (#30): the published page and index shapes, playback time and links, paragraph search and
// the page title. Pure: no DOM access, so the node tests can import this file directly.
import {esc} from '../../core/dom.js';
import {dateText} from '../../core/format.js';
import {isVid} from '../../core/transcripts.js';

export const PAGE_FORMAT = 'texas-bill-transcript-v1';
export const INDEX_FORMAT = 'texas-bill-transcripts-v1';

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const BILL_ID = /^(HB|SB|HJR|SJR|HCR|SCR|HR|SR)[1-9][0-9]*$/;
const isMap = value => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const isInt = value => typeof value === 'number' && Number.isInteger(value);
const isText = value => typeof value === 'string';
const isBillId = value => isText(value) && BILL_ID.test(value);

// YYYY-MM-DD naming a real day: Date rolls 2027-02-30 over to March, so the parsed day has to come back the same.
function realDay(value) {
  if (!isText(value) || !DAY.test(value)) return false;
  const day = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === value;
}

function validMeetings(value) {
  return Array.isArray(value) && value.length > 0
    && value.every(m => isMap(m) && realDay(m.date) && isText(m.committee));
}

const validPart = value => value === null || (isInt(value) && value > 0);
const validDuration = value => isInt(value) && value >= 0;

// One published transcript page, or null when the file is not in the published shape.
export function validTranscript(data, vid) {
  if (!isMap(data) || data.format !== PAGE_FORMAT || !isVid(data.vid) || data.vid !== vid) return null;
  if (!validMeetings(data.meetings) || !validPart(data.part) || typeof data.audio_only !== 'boolean'
    || (data.timing !== 'exact' && data.timing !== 'file') || !validDuration(data.duration_ms)
    || !isText(data.collected_at) || !Array.isArray(data.paragraphs) || !data.paragraphs.length) return null;
  for (const paragraph of data.paragraphs) {
    if (!isMap(paragraph) || !isInt(paragraph.t) || paragraph.t < 0
      || typeof paragraph.new !== 'boolean' || !isText(paragraph.text)) return null;
  }
  return data;
}

// The index of published transcripts, or null when any field or entry is bad. The list may be empty.
export function validIndex(data) {
  if (!isMap(data) || data.format !== INDEX_FORMAT || !Array.isArray(data.transcripts)) return null;
  for (const entry of data.transcripts) {
    if (!isMap(entry) || !isVid(entry.vid) || !validMeetings(entry.meetings)
      || !validPart(entry.part) || typeof entry.audio_only !== 'boolean' || !validDuration(entry.duration_ms))
      return null;
  }
  return data;
}

// Posted bills on a transcript page, in bill order; malformed entries and a missing or malformed list count as none.
export function transcriptBills(data) {
  if (!isMap(data) || !Array.isArray(data.bills)) return [];
  const bills = [];
  for (const entry of data.bills) {
    if (!isMap(entry) || !isBillId(entry.id)) continue;
    if (entry.kind !== 'hearing' && entry.kind !== 'meeting') continue;
    if (!realDay(entry.date) || !isText(entry.committee)) continue;
    const first = entry.first;
    if (first !== null && !(isInt(first) && first >= 0)) continue;
    bills.push({id: entry.id, kind: entry.kind, date: entry.date, committee: entry.committee, first});
  }
  return bills;
}

// The well-formed mentions of one paragraph as {start, end, id}, ascending and not overlapping; offending entries are
// dropped. A missing or malformed key, paragraph index or mention entry is ignored.
export function mentionsOf(data, index) {
  if (!isMap(data) || !Array.isArray(data.mentions) || !Array.isArray(data.paragraphs)) return [];
  if (!isInt(index) || index < 0 || index >= data.paragraphs.length) return [];
  const paragraph = data.paragraphs[index];
  if (!isMap(paragraph) || !isText(paragraph.text)) return [];
  const text = paragraph.text, found = [];
  let lastEnd = 0;
  for (const mention of data.mentions) {
    if (!Array.isArray(mention) || mention.length !== 4) continue;
    const [at, start, end, id] = mention;
    if (!isInt(at) || at !== index || !isInt(start) || !isInt(end)) continue;
    if (start < 0 || end > text.length || start >= end || start < lastEnd) continue;
    if (!isBillId(id)) continue;
    found.push({start, end, id});
    lastEnd = end;
  }
  return found;
}

// A playback time: "4:05" under an hour, "1:02:03" with hours. Rounded down to the second.
export function clock(ms) {
  const total = Math.max(0, Math.floor((typeof ms === 'number' && Number.isFinite(ms) ? ms : 0) / 1000));
  const hours = Math.floor(total / 3600), minutes = Math.floor((total % 3600) / 60), seconds = total % 60;
  const two = value => String(value).padStart(2, '0');
  return hours ? `${hours}:${two(minutes)}:${two(seconds)}` : `${minutes}:${two(seconds)}`;
}

// The Senate's video player for a recording, optionally starting at a paragraph's time. File-timed captions run six
// seconds ahead of the video, so a file time starts six seconds earlier, never before the beginning.
export function playerLink(vid, ms = null, timing = 'exact') {
  const url = `https://senate.texas.gov/videoplayer.php?vid=${vid}&lang=en`;
  if (typeof ms !== 'number' || !Number.isFinite(ms)) return url;
  const offset = timing === 'file' ? 6 : 0;
  const seconds = Math.max(0, Math.floor(ms / 1000) - offset);
  return `${url}&starttime=${seconds}`;
}

const QUOTES = new Map([
  ['\u2018', "'"], ['\u2019', "'"], ['\u201a', "'"], ['\u201b', "'"], ['\u02bc', "'"], ['\u2032', "'"],
  ['\u201c', '"'], ['\u201d', '"'], ['\u201e', '"'], ['\u201f', '"'], ['\u2033', '"'],
]);

// Normalize each original character separately, keeping the original span of every normalized character: whitespace
// runs collapse to one space, curly quotes become straight, and lowercasing may change a character's length.
function fold(text) {
  const out = [];
  let space = false;
  for (let i = 0; i < text.length;) {
    const point = text.codePointAt(i), ch = String.fromCodePoint(point), width = ch.length;
    if (/\s/.test(ch)) {
      if (!space) out.push({text: ' ', start: i, end: i + width});
      space = true;
    } else {
      space = false;
      const lower = (QUOTES.get(ch) ?? ch).toLowerCase();
      for (let j = 0; j < lower.length; j++) out.push({text: lower[j], start: i, end: i + width});
    }
    i += width;
  }
  return out;
}

// Paragraphs whose text contains the query (at least two characters after trimming and collapsing spaces), with
// ranges as half-open offsets into the original paragraph text. Case and curly quotes are ignored and whitespace runs
// match a single space. Matches are non-overlapping and ascending.
export function searchParagraphs(paragraphs, query) {
  if (!Array.isArray(paragraphs) || typeof query !== 'string') return [];
  const compact = query.replace(/\s+/g, ' ').trim();
  if ([...compact].length < 2) return [];
  const q = fold(compact).map(part => part.text).join('');
  if (!q) return [];
  const found = [];
  for (let index = 0; index < paragraphs.length; index++) {
    const paragraph = paragraphs[index];
    if (!isMap(paragraph) || !isText(paragraph.text)) continue;
    const chars = fold(paragraph.text), norm = chars.map(part => part.text).join('');
    const ranges = [];
    for (let at = 0; at <= norm.length - q.length;) {
      const hit = norm.indexOf(q, at);
      if (hit < 0) break;
      const end = hit + q.length;
      ranges.push([chars[hit].start, chars[end - 1].end]);
      at = end;
    }
    if (ranges.length) found.push({index, ranges});
  }
  return found;
}

// Escaped paragraph HTML with each range wrapped in <mark>. Every piece is escaped on its own, so a match such as
// "<b>" or "amp" can never break the markup or split an entity.
export function highlight(text, ranges = []) {
  const source = String(text ?? '');
  const valid = [];
  for (const range of Array.isArray(ranges) ? ranges : []) {
    if (!Array.isArray(range) || range.length !== 2) continue;
    const start = Math.trunc(Number(range[0])), end = Math.trunc(Number(range[1]));
    if (!Number.isFinite(start) || !Number.isFinite(end)) continue;
    const a = Math.max(0, Math.min(source.length, start)), b = Math.max(0, Math.min(source.length, end));
    if (b > a) valid.push([a, b]);
  }
  valid.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  let out = '', at = 0;
  for (const [start, end] of valid) {
    if (end <= at) continue;
    const a = Math.max(at, start);
    out += esc(source.slice(at, a)) + '<mark>' + esc(source.slice(a, end)) + '</mark>';
    at = end;
  }
  return out + esc(source.slice(at));
}

// "Senate Finance"; a committee that already names the Senate is not given it twice.
export function committeeLabel(value) {
  const name = String(value ?? '').trim();
  return /^senate\b/i.test(name) ? name : name ? `Senate ${name}` : 'Senate';
}

// "Transcript: Senate Finance, Feb 3, 2027" from the first meeting.
export function transcriptTitle(data) {
  const meeting = isMap(data) && Array.isArray(data.meetings) ? data.meetings[0] : null;
  if (!isMap(meeting) || !isText(meeting.committee) || !isText(meeting.date)) return 'Hearing transcript';
  return `Transcript: ${committeeLabel(meeting.committee)}, ${dateText(meeting.date)}`;
}
