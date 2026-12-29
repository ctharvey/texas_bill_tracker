// Hearing transcripts (#30): /transcripts and /transcript/<vid>. Files come from live/transcripts/. Search filters
// the paragraph list in place; the query, focus and caret survive a redraw, and late responses only fill the cache.
import {state} from '../../core/state.js';
import {esc} from '../../core/dom.js';
import {isVid, transcriptPath} from '../../core/transcripts.js';
import {timeoutSignal, httpError, discard} from '../../core/net.js';
import {renderContent} from '../../core/router.js';
import {dateText} from '../../core/format.js';
import {billHref} from '../../core/links.js';
import {openLinkHtml} from '../../taxonomy.js';
import {validTranscript, validIndex, clock, playerLink, searchParagraphs, highlight, committeeLabel, transcriptBills, mentionsOf} from './model.js';

const GITHUB_ISSUES = 'https://github.com/ctharvey/texas_bill_tracker/issues';
const LOADING = 'loading', MISSING = 'missing';
const INDEX_KEY = 'index';
const DEBOUNCE_MS = 120;
const NOTICE = "These are the automatic captions from the Senate's own video. They can contain mistakes, including in names and numbers, and are not an official record. Check the recording before you quote anything.";
const FILE_TIMING = 'Times can be a few seconds off.';
const NOT_PUBLISHED = 'There is no transcript for this recording. It may have no captions, or they may not have been collected yet.';
const SHORT_NOTICE = "These are automatic captions from the Senate's own video. They can contain mistakes and are not an official record.";
const BILLS_SHOWN = 12;
const BILLS_NOTE = 'From the posted hearing notice. A posted bill may not have been discussed in this recording.';

const loads = new Map();  // vid or index -> LOADING, published data, MISSING or null after a failed load
let lastKind = null, lastVid = null;
let query = '', searchVid = null, timer = 0, lastResults = null, pendingFocus = null;

const cancelTimer = () => { if (timer) { clearTimeout(timer); timer = 0; } };
function resetQuery() {
  cancelTimer();
  query = '';
  searchVid = null;
  lastResults = null;
}
function clearFailures() {
  for (const [key, value] of loads) if (value === null || value === MISSING) loads.delete(key);
}

// A new visit clears failed and not-found loads so a later visit retries; a redraw of the same view keeps them and its query.
function enterView(kind, vid) {
  if (kind === lastKind && (kind !== 'transcript' || vid === lastVid)) return;
  const wasTranscript = lastKind === 'transcript';
  if (kind === 'transcript' || kind === 'transcripts') clearFailures();
  if (wasTranscript || kind === 'transcript') resetQuery();
  lastKind = kind;
  lastVid = kind === 'transcript' ? vid : null;
}

// app.js calls this from setView on every navigation, including leaving these views or opening the same address again.
export function noteTranscriptView(view) {
  if (view === 'transcript' || view === 'transcripts') clearFailures();
  resetQuery();
  lastKind = null;
  lastVid = null;
}

function loadTranscript(vid) {
  if (loads.has(vid)) return loads.get(vid);
  loads.set(vid, LOADING);
  fetch(`./live/transcripts/${vid}.json`, {cache: 'no-cache', signal: timeoutSignal(15000)})
    .then(response => {
      if (response.status === 404) { discard(response); return undefined; }
      if (!response.ok) throw httpError(response);
      return response.json();
    })
    .then(data => {
      if (data !== undefined && !validTranscript(data, vid)) throw Error('Unrecognized transcript file');
      loads.set(vid, data === undefined ? MISSING : data);
    })
    .catch(error => { loads.set(vid, null); console.warn('Transcript unavailable', error.message); })
    .finally(() => { if (state.view === 'transcript' && state.transcriptVid === vid) renderContent(); });
  return LOADING;
}

function loadIndex() {
  if (loads.has(INDEX_KEY)) return loads.get(INDEX_KEY);
  loads.set(INDEX_KEY, LOADING);
  fetch('./live/transcripts/index.json', {cache: 'no-cache', signal: timeoutSignal(15000)})
    .then(response => {
      if (response.status === 404) { discard(response); return undefined; }
      if (!response.ok) throw httpError(response);
      return response.json();
    })
    .then(data => {
      if (data === undefined) { loads.set(INDEX_KEY, MISSING); return; }
      const index = validIndex(data);
      if (!index) throw Error('Unrecognized transcript index');
      loads.set(INDEX_KEY, index);
    })
    .catch(error => { loads.set(INDEX_KEY, null); console.warn('Transcript index unavailable', error.message); })
    .finally(() => { if (state.view === 'transcripts') renderContent(); });
  return LOADING;
}

// The transcript on screen, once loaded; null before then, for an invalid vid or when it could not be read.
export function currentTranscript() {
  const data = isVid(state.transcriptVid) ? loads.get(state.transcriptVid) : null;
  return data && typeof data === 'object' ? data : null;
}

const meetingHeading = meetings => meetings.map(meeting => `${committeeLabel(meeting.committee)}, ${dateText(meeting.date)}`).join('; ');
function committeeList(meetings) {
  const names = [];
  for (const meeting of meetings) {
    const name = committeeLabel(meeting.committee);
    if (!names.includes(name)) names.push(name);
  }
  return names.join(', ') || 'Senate';
}

function noticeHtml(short = false, timing = '') {
  if (short) return `<div class="info-callout transcript-notice">${SHORT_NOTICE} <a class="text-link" href="${GITHUB_ISSUES}" target="_blank" rel="noopener noreferrer">Report a mistake</a></div>`;
  const timingNote = timing === 'file' ? ` ${FILE_TIMING}` : '';
  return `<div class="info-callout transcript-notice">${NOTICE}${timingNote} <a class="text-link" href="${GITHUB_ISSUES}" target="_blank" rel="noopener noreferrer">Report a mistake</a></div>`;
}

const compactQuery = value => String(value ?? '').replace(/\s+/g, ' ').trim();
const longEnough = value => [...value].length >= 2;
function countLine(count, value) {
  if (count === 0) return `No passages mention "${value}"`;
  return `${count} ${count === 1 ? 'passage mentions' : 'passages mention'} "${value}"`;
}
function countMarkup(count, value) {
  const quoted = `"${esc(value)}"`;
  if (count === 0) return `No passages mention ${quoted}`;
  return `${count} ${count === 1 ? 'passage mentions' : 'passages mention'} ${quoted}`;
}

// One paragraph's text as HTML: split at every bill mention, search marks kept inside the bill links.
function paragraphTextHtml(text, ranges, mentions) {
  const piece = (from, to) => highlight(text.slice(from, to), (ranges || []).map(([a, b]) => [a - from, b - from]));
  let out = '', at = 0;
  for (const {start, end, id} of mentions) {
    out += `${piece(at, start)}<a class="text-link transcript-bill-link" href="${esc(billHref(id))}" data-open="${esc(id)}">${piece(start, end)}</a>`;
    at = end;
  }
  return out + piece(at, text.length);
}

function postedBillLink(bill) {
  const known = state.bills?.find(entry => entry.id === bill.id);
  const number = openLinkHtml(bill.id, billHref(bill.id), 'bill-number', known?.number || bill.id);
  return known?.title ? `${number} ${openLinkHtml(bill.id, billHref(bill.id), 'bill-title-link', known.title)}` : number;
}

function postedBillRow(data, bill) {
  const timed = typeof bill.first === 'number' && Number.isInteger(bill.first) && bill.first >= 0;
  const mention = timed
    ? ` <a class="text-link transcript-bill-time" href="${esc(playerLink(data.vid, bill.first, data.timing))}" target="_blank" rel="noopener noreferrer">Mentioned at ${esc(clock(bill.first))}</a>`
    : '';
  return `<li class="transcript-bill-row">${postedBillLink(bill)}${mention}</li>`;
}

function postedBillsMarkup(data) {
  const bills = transcriptBills(data);
  if (!bills.length) return '';
  const shown = bills.slice(0, BILLS_SHOWN), rest = bills.slice(BILLS_SHOWN);
  const list = rows => `<ul class="transcript-bill-list">${rows.map(bill => postedBillRow(data, bill)).join('')}</ul>`;
  const more = rest.length ? `<details class="transcript-bills-more"><summary>Show ${rest.length} more</summary>${list(rest)}</details>` : '';
  return `<section class="transcript-bills" aria-labelledby="transcript-bills-title"><h2 id="transcript-bills-title">Bills posted for this hearing</h2>${list(shown)}${more}<p class="transcript-bills-note"><small>${BILLS_NOTE}</small></p></section>`;
}

function paragraphMarkup(data, index, paragraph, ranges) {
  const time = clock(paragraph.t);
  const speaker = paragraph.new ? ' <span class="chamber-pill transcript-new">New speaker</span>' : '';
  const text = paragraphTextHtml(paragraph.text, ranges, mentionsOf(data, index));
  const context = ranges ? ` <button class="outline-button transcript-context" type="button" data-transcript-context="${index}">Show in context</button>` : '';
  return `<p class="transcript-paragraph" id="transcript-p-${index}" tabindex="-1"><a class="text-link transcript-time" href="${esc(playerLink(data.vid, paragraph.t, data.timing))}" target="_blank" rel="noopener noreferrer" aria-label="${esc(`${data.audio_only ? 'Listen' : 'Watch'} from ${time}`)}">${esc(time)}</a>${speaker} <span class="transcript-text">${text}</span>${context}</p>`;
}

function paragraphsMarkup(data, matches) {
  if (!matches) {
    const all = new Array(data.paragraphs.length);
    for (let i = 0; i < data.paragraphs.length; i++) all[i] = paragraphMarkup(data, i, data.paragraphs[i], null);
    return all.join('');
  }
  const shown = new Array(matches.length);
  for (let i = 0; i < matches.length; i++) {
    const match = matches[i];
    shown[i] = paragraphMarkup(data, match.index, data.paragraphs[match.index], match.ranges);
  }
  return shown.join('');
}

// The paragraph list and the live count for one query, all in one pass over the text.
export function transcriptSearch(data, rawQuery) {
  const value = compactQuery(rawQuery);
  if (!data || !Array.isArray(data.paragraphs)) return {query: value, matches: [], count: '', countHtml: '', listHtml: ''};
  if (!longEnough(value)) return {query: value, matches: null, count: '', countHtml: '', listHtml: paragraphsMarkup(data, null)};
  const matches = searchParagraphs(data.paragraphs, value);
  return {
    query: value,
    matches,
    count: countLine(matches.length, value),
    countHtml: countMarkup(matches.length, value),
    listHtml: paragraphsMarkup(data, matches),
  };
}

// Keep the last folded search so a redraw for other data does not fold the whole transcript again.
function searchFor(data, rawQuery) {
  if (lastResults && lastResults.data === data && lastResults.query === rawQuery) return lastResults.result;
  const result = transcriptSearch(data, rawQuery);
  lastResults = {data, query: rawQuery, result};
  return result;
}

function updateSearchDom(data, rawQuery) {
  if (typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  const result = searchFor(data, rawQuery);
  const list = document.getElementById('transcript-paragraphs');
  const count = document.getElementById('transcript-count');
  if (list) list.innerHTML = result.listHtml;
  if (count) count.textContent = result.count;
}

// A search box keeps its caret across a redraw: capture it while the old input is still on the page.
function captureInput(sameVid) {
  if (!sameVid || typeof document === 'undefined' || typeof document.getElementById !== 'function') return null;
  const input = document.getElementById('transcript-search');
  if (!input) return null;
  let start = null, end = null;
  try { start = input.selectionStart; end = input.selectionEnd; } catch (error) { start = end = null; }
  return {value: typeof input.value === 'string' ? input.value : null, focused: document.activeElement === input, start, end};
}

export function afterTranscriptMarkup() {
  const snap = pendingFocus;
  pendingFocus = null;
  if (!snap || typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  const input = document.getElementById('transcript-search');
  if (!input) return;
  if (searchVid === state.transcriptVid) input.value = query;
  if (!snap.focused) return;
  input.focus({preventScroll: true});
  if (snap.start !== null && snap.start !== undefined) {
    const start = Math.max(0, Math.min(snap.start, input.value.length));
    const end = snap.end !== null && snap.end !== undefined ? Math.max(start, Math.min(snap.end, input.value.length)) : start;
    try { input.setSelectionRange(start, end); } catch (error) { /* input type may not support selection */ }
  }
}

export function setTranscriptQuery(value) {
  const vid = state.transcriptVid;
  if (!isVid(vid)) return;
  if (searchVid !== vid) { resetQuery(); searchVid = vid; }
  query = String(value ?? '');
  cancelTimer();
  if (typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  timer = setTimeout(() => {
    timer = 0;
    if (state.view !== 'transcript' || state.transcriptVid !== vid || searchVid !== vid) return;
    const data = currentTranscript();
    if (data) updateSearchDom(data, query);
  }, DEBOUNCE_MS);
}

export function clearTranscriptSearch() {
  const data = currentTranscript(), vid = state.transcriptVid;
  resetQuery();
  if (isVid(vid)) searchVid = vid;
  if (!data || typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  updateSearchDom(data, '');
  const input = document.getElementById('transcript-search');
  if (input) { input.value = ''; input.focus(); }
}

export function showTranscriptContext(index) {
  const data = currentTranscript(), vid = state.transcriptVid, targetIndex = Number(index);
  resetQuery();
  if (isVid(vid)) searchVid = vid;
  if (!data || typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  updateSearchDom(data, '');
  const input = document.getElementById('transcript-search');
  if (input) input.value = '';
  if (!Number.isInteger(targetIndex) || targetIndex < 0 || targetIndex >= data.paragraphs.length) return;
  const target = document.getElementById(`transcript-p-${targetIndex}`);
  if (!target) return;
  target.scrollIntoView({block: 'start'});
  target.focus({preventScroll: true});
}

function groupByNewest(entries) {
  const groups = new Map();
  for (const entry of entries) {
    const newest = entry.meetings.reduce((day, meeting) => meeting.date > day ? meeting.date : day, entry.meetings[0].date);
    if (!groups.has(newest)) groups.set(newest, []);
    groups.get(newest).push(entry);
  }
  return [...groups.entries()].sort((a, b) => b[0].localeCompare(a[0]));
}

function transcriptRow(entry) {
  const href = transcriptPath(entry.vid);
  const meta = [entry.part !== null ? `Part ${entry.part}` : '', clock(entry.duration_ms)].filter(Boolean).join(' \u00b7 ');
  return `<li class="article-row"><a class="article-row-title" href="${esc(href)}">${esc(committeeList(entry.meetings))}</a><small>${esc(meta)}</small></li>`;
}

export function transcriptsMarkup() {
  enterView('transcripts', null);
  const notice = noticeHtml(true);
  const data = loadIndex();
  if (data === LOADING) return `${notice}<p class="near-hint">Loading the transcripts...</p>`;
  if (data === MISSING) return `${notice}<p class="review-empty">No hearing transcripts yet.</p>`;
  if (!data) return `${notice}<div class="info-callout callout-warn">The list of hearing transcripts could not be loaded right now. Try again later.</div>`;
  if (!data.transcripts.length) return `${notice}<p class="review-empty">No hearing transcripts yet.</p>`;
  const sections = groupByNewest(data.transcripts).map(([date, rows]) =>
    `<section class="near-group transcript-day"><h2>${esc(dateText(date))} <span class="near-count">${rows.length}</span></h2><ul class="article-list">${rows.map(transcriptRow).join('')}</ul></section>`).join('');
  return `${notice}${sections}`;
}

export function transcriptMarkup() {
  const vid = state.transcriptVid;
  const same = lastKind === 'transcript' && lastVid === vid && isVid(vid);
  const snap = captureInput(same);
  if (snap && snap.value !== null && isVid(vid) && searchVid === vid) query = snap.value;
  pendingFocus = snap;
  enterView('transcript', isVid(vid) ? vid : null);
  if (!isVid(vid)) {
    return `<div class="info-callout callout-warn" data-not-found>This address names no Senate hearing recording. <a class="text-link" href="/transcripts" data-view="transcripts">See every hearing transcript</a>.</div>`;
  }
  const data = loadTranscript(vid);
  if (data === LOADING) return '<p class="near-hint">Loading the transcript...</p>';
  if (data === MISSING) {
    const link = `<a class="text-link" href="${esc(playerLink(vid))}" target="_blank" rel="noopener noreferrer">Watch the official recording</a>`;
    return `<div class="info-callout callout-warn" data-not-found>${NOT_PUBLISHED} ${link}.</div>`;
  }
  if (!data) return '<div class="info-callout callout-warn">This transcript could not be loaded right now. Try again later.</div>';
  if (searchVid !== vid) { resetQuery(); searchVid = vid; }
  const result = searchFor(data, query);
  const part = data.part !== null ? `Part ${data.part}` : '';
  const length = clock(data.duration_ms);
  const record = `<a class="text-link" href="${esc(playerLink(vid))}" target="_blank" rel="noopener noreferrer">${data.audio_only ? 'Listen to the official recording' : 'Watch the official recording'}</a>`;
  // The page title names the first meeting; a recording that belongs to more than one lists them all here.
  const meetings = data.meetings.length > 1 ? esc(meetingHeading(data.meetings)) : '';
  const meta = `<p class="transcript-meta">${[meetings, part, length, record].filter(Boolean).join(' \u00b7 ')}</p>`;
  const search = `<div class="review-lookup transcript-search" role="search"><label for="transcript-search">Search this transcript</label><div class="transcript-search-row"><input id="transcript-search" name="transcript-query" type="search" maxlength="200" autocomplete="off" value="${esc(query)}" aria-controls="transcript-paragraphs"><button class="outline-button" type="button" id="transcript-clear" data-transcript-clear>Clear</button></div><p class="review-lookup-result transcript-count" id="transcript-count" aria-live="polite">${result.countHtml}</p></div>`;
  const bills = postedBillsMarkup(data);
  return `${meta}${noticeHtml(false, data.timing)}${bills}${search}<div class="transcript-paragraphs" id="transcript-paragraphs">${result.listHtml}</div>`;
}
