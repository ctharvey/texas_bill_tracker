// Hearing transcripts on the bill page: the "Senate hearing transcripts" section in the History group. The shared
// file live/transcripts/bills.json maps each bill id to its transcript rows, newest date first.
import {state} from '../../core/state.js';
import {$, esc} from '../../core/dom.js';
import {timeoutSignal, httpError, discard} from '../../core/net.js';
import {isVid, transcriptPath} from '../../core/transcripts.js';
import {dateText} from '../../core/format.js';
import {clock, playerLink} from './model.js';

export const BILLS_FORMAT = 'texas-bill-transcript-bills-v1';
const ELIGIBLE = new Set(['heard', 'scheduled']);
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const isMap = value => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const isInt = value => typeof value === 'number' && Number.isInteger(value);

function realDay(value) {
  if (typeof value !== 'string' || !DAY.test(value)) return false;
  const day = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === value;
}
function validRow(row) {
  if (!isMap(row) || !isVid(row.vid) || !realDay(row.date) || typeof row.committee !== 'string') return null;
  if (row.audio_only !== undefined && typeof row.audio_only !== 'boolean') return null;
  if (row.part !== null && !(isInt(row.part) && row.part > 0)) return null;
  if (row.timing !== 'exact' && row.timing !== 'file') return null;
  if (row.first !== null && !(isInt(row.first) && row.first >= 0)) return null;
  return {vid: row.vid, date: row.date, committee: row.committee, part: row.part, timing: row.timing, first: row.first};
}

// The file's bill map, or null when the file is not in the published shape. Bad rows and bad bill entries are dropped.
function parseBills(data) {
  if (!isMap(data) || data.format !== BILLS_FORMAT || !isMap(data.bills)) return null;
  const byBill = new Map();
  for (const [id, value] of Object.entries(data.bills)) {
    if (!Array.isArray(value)) continue;
    const rows = [];
    for (const raw of value) {
      const row = validRow(raw);
      if (row) rows.push(row);
    }
    byBill.set(id, rows);
  }
  return byBill;
}

// Loaded once per page load. A 404 is "nothing published" and is not retried; any other failure clears the promise
// so the next bill page tries again.
let bills = null, billsMissing = false, billsLoad = null;

function loadBills() {
  if (bills) return Promise.resolve(true);
  if (billsMissing) return Promise.resolve(false);
  if (billsLoad) return billsLoad;
  billsLoad = Promise.resolve()
    .then(() => fetch('./live/transcripts/bills.json', {cache: 'no-cache', signal: timeoutSignal(15000)}))
    .then(response => {
      if (response.status === 404) { discard(response); billsMissing = true; return null; }
      if (!response.ok) throw httpError(response);
      return response.json();
    })
    .then(data => {
      if (data === null) return false;
      const parsed = parseBills(data);
      if (!parsed) throw Error('Unrecognized transcript bills file');
      bills = parsed;
      billsLoad = null;
      return true;
    })
    .catch(error => {
      billsLoad = null;
      console.warn('Hearing transcript bills unavailable', error.message);
      return false;
    });
  return billsLoad;
}

function rowMarkup(row) {
  const href = transcriptPath(row.vid);
  if (!href) return '';
  const part = row.part !== null ? `<span>Part ${esc(row.part)}</span>` : '';
  const mention = row.first !== null
    ? `<a class="text-link transcript-bill-time" href="${esc(playerLink(row.vid, row.first, row.timing))}" target="_blank" rel="noopener noreferrer">Mentioned at ${esc(clock(row.first))}</a>`
    : '<span>Number not found in the captions</span>';
  return `<li class="transcript-bill-row"><a class="text-link" href="${esc(href)}">${esc(row.committee)}, ${esc(dateText(row.date))}</a>${part}${mention}</li>`;
}

function drawSection(el, id) {
  const rows = bills?.get(id) || [];
  if (!rows.length) { el.hidden = true; el.innerHTML = ''; return; }
  el.innerHTML = `<h3>Senate hearing transcripts</h3>
    <ul class="transcript-bill-list">${rows.map(rowMarkup).filter(Boolean).join('')}</ul>
    <p class="transcript-bills-note"><small>Automatic captions; they can miss or garble bill numbers.</small></p>`;
  el.hidden = false;
}

export function fillDrawerTranscripts(id) {
  const el = $('#drawer-transcripts');
  if (!el || state.openBill !== id) return;
  const bill = Array.isArray(state.bills) ? state.bills.find(b => b && b.id === id) : null;
  if (!bill || !ELIGIBLE.has(bill.hearing) || billsMissing) { el.hidden = true; el.innerHTML = ''; return; }
  if (bills) { drawSection(el, id); return; }
  loadBills().then(ok => {
    if (!ok) return;
    const current = $('#drawer-transcripts');
    if (!current || state.openBill !== id || current.isConnected === false) return;
    drawSection(current, id);
  });
}
