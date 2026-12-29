// The bill page's "Senate hearing transcripts" section: hearing gate, missing and malformed files, stale responses,
// rows, mention times, escaping, retries and the one fetch per page load.
import test from 'node:test';
import assert from 'node:assert/strict';
import {state} from '../src/core/state.js';
import {playerLink} from '../src/features/transcripts/model.js';

const tick = async () => { for (let i = 0; i < 10; i++) await new Promise(resolve => setTimeout(resolve, 0)); };
const ok = data => ({ok: true, status: 200, json: async () => data});
const bad = (status, onCancel) => ({ok: false, status, body: {cancel() { if (onCancel) onCancel(); }}});
const href = url => url.replaceAll('&', '&amp;');
const NOTE = 'Automatic captions; they can miss or garble bill numbers.';
const HOSTILE = '<img src=x onerror=alert(1)> & "State"';

let fresh = 0;
const freshBill = () => import(`../src/features/transcripts/bill.js?case=${++fresh}`);

const billOf = (id, hearing) => hearing === undefined ? {id} : {id, hearing};
const row = (vid, extra = {}) => ({
  vid: String(vid), date: '2027-02-03', committee: 'Finance', part: null, audio_only: false,
  timing: 'exact', first: null, ...extra,
});
const fileData = bills => ({format: 'texas-bill-transcript-bills-v1', bills});
const section = () => ({hidden: true, innerHTML: '', isConnected: true});

async function scenario({bills, open, fetchImpl, el = section()}, draw) {
  const before = {bills: state.bills, openBill: state.openBill};
  const hadDocument = Object.hasOwn(globalThis, 'document'), previousDocument = globalThis.document;
  const realFetch = globalThis.fetch, realWarn = console.warn;
  const warnings = [];
  state.bills = bills;
  state.openBill = open;
  globalThis.document = {querySelector: selector => selector === '#drawer-transcripts' ? el : null};
  console.warn = (...args) => warnings.push(args.join(' '));
  globalThis.fetch = fetchImpl;
  try {
    return await draw({el, warnings});
  } finally {
    globalThis.fetch = realFetch;
    console.warn = realWarn;
    if (hadDocument) globalThis.document = previousDocument; else delete globalThis.document;
    state.bills = before.bills;
    state.openBill = before.openBill;
  }
}

test('the bills file is fetched only for a bill heard or scheduled', async () => {
  for (const [hearing, expected] of [[undefined, 0], ['none', 0], ['heard', 1], ['scheduled', 1]]) {
    const mod = await freshBill(), el = section();
    let calls = 0;
    await scenario({
      bills: [billOf('HB1', hearing)], open: 'HB1', el,
      fetchImpl: () => { calls += 1; return Promise.resolve(ok(fileData({HB1: [row('101')]}))); },
    }, async () => {
      mod.fillDrawerTranscripts('HB1');
      await tick();
    });
    assert.equal(calls, expected, String(hearing));
    assert.equal(el.hidden, expected === 0, String(hearing));
    if (!expected) assert.equal(el.innerHTML, '');
  }
});

test('a 404 leaves the section hidden, discards the body, warns nothing and is not retried', async () => {
  const mod = await freshBill(), el = section();
  let calls = 0, cancelled = 0;
  await scenario({
    bills: [billOf('HB1', 'heard'), billOf('HB2', 'heard')], open: 'HB1', el,
    fetchImpl: () => { calls += 1; return Promise.resolve(bad(404, () => { cancelled += 1; })); },
  }, async ({warnings}) => {
    mod.fillDrawerTranscripts('HB1');
    await tick();
    assert.equal(calls, 1);
    assert.equal(cancelled, 1);
    assert.deepEqual(warnings, []);
    assert.equal(el.hidden, true);
    assert.equal(el.innerHTML, '');
    mod.fillDrawerTranscripts('HB1');
    await tick();
    assert.equal(calls, 1, 'a redraw in the same page load does not fetch again');
    state.openBill = 'HB2';
    mod.fillDrawerTranscripts('HB2');
    await tick();
    assert.equal(calls, 1, 'a 404 is not retried on another bill page');
    assert.equal(el.hidden, true);
  });
});

test('malformed rows and bad bill entries are ignored without throwing', async () => {
  const mod = await freshBill(), el = section();
  const good1 = row('701', {part: 2, timing: 'file', first: 62000});
  const good2 = row('702', {date: '2027-02-04', committee: 'State Affairs'});
  const missing = row('704');
  delete missing.first;
  delete missing.part;
  const junk = [
    null, 'x', [], missing,
    {...row('703'), vid: 'abc'}, {...row('703'), vid: 123}, {...row('703'), vid: '1234567890'},
    {...row('703'), date: '2027-02-30'}, {...row('703'), date: '20270203'}, {...row('703'), date: 7},
    {...row('703'), committee: 7}, {...row('703'), audio_only: 'no'},
    {...row('703'), part: 0}, {...row('703'), part: -1}, {...row('703'), part: 1.5},
    {...row('703'), part: '1'}, {...row('703'), part: true},
    {...row('703'), timing: 'other'}, {...row('703'), timing: null},
    {...row('703'), first: -1}, {...row('703'), first: 1.5}, {...row('703'), first: '5'}, {...row('703'), first: true},
  ];
  await scenario({
    bills: [billOf('HB1', 'heard'), billOf('HB2', 'heard')], open: 'HB1', el,
    fetchImpl: () => Promise.resolve(ok(fileData({
      HB1: [...junk, good1, good2],
      HB2: 'not a list',
      HB3: [null],
    }))),
  }, async () => {
    mod.fillDrawerTranscripts('HB1');
    await tick();
    assert.equal(el.hidden, false);
    assert.equal((el.innerHTML.match(/<li /g) || []).length, 2);
    assert.ok(el.innerHTML.includes('href="/transcript/701"'));
    assert.ok(el.innerHTML.includes('href="/transcript/702"'));
    assert.ok(!el.innerHTML.includes('/transcript/703'));
    assert.ok(!el.innerHTML.includes('/transcript/704'));
    state.openBill = 'HB2';
    mod.fillDrawerTranscripts('HB2');
    await tick();
    assert.equal(el.hidden, true);
    assert.equal(el.innerHTML, '');
  });
});

test('a late response does not draw after the open bill changes or the section is detached', async () => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let mod = await freshBill(), el = section(), calls = 0;
  await scenario({
    bills: [billOf('HB1', 'heard'), billOf('HB2', 'scheduled')], open: 'HB1', el,
    fetchImpl: () => { calls += 1; return gate; },
  }, async () => {
    mod.fillDrawerTranscripts('HB1');
    state.openBill = 'HB2';
    release(ok(fileData({HB1: [row('710')], HB2: [row('711')]})));
    await tick();
    assert.equal(calls, 1);
    assert.equal(el.hidden, true);
    assert.equal(el.innerHTML, '');
    mod.fillDrawerTranscripts('HB2');
    assert.ok(el.innerHTML.includes('href="/transcript/711"'));
    assert.ok(!el.innerHTML.includes('/transcript/710'));
  });

  let releaseLate;
  const late = new Promise(resolve => { releaseLate = resolve; });
  mod = await freshBill();
  el = section();
  await scenario({
    bills: [billOf('HB1', 'heard')], open: 'HB1', el,
    fetchImpl: () => late,
  }, async () => {
    mod.fillDrawerTranscripts('HB1');
    el.isConnected = false;
    releaseLate(ok(fileData({HB1: [row('712')]})));
    await tick();
    assert.equal(el.hidden, true);
    assert.equal(el.innerHTML, '');
  });
});

test('rows link the transcript, show part and mention time, and escape every value', async () => {
  const mod = await freshBill(), el = section();
  const rows = [
    row('801', {date: '2027-02-03', committee: 'Finance', part: 2, timing: 'file', first: 3723000}),
    row('802', {date: '2027-02-04', committee: HOSTILE, timing: 'exact', first: 62000}),
    row('803', {date: '2027-02-05', committee: 'Education', part: 1, timing: 'file', first: null}),
    row('804', {date: '2027-02-06', committee: 'Transportation', timing: 'file', first: 0}),
  ];
  await scenario({
    bills: [billOf('HB1', 'heard')], open: 'HB1', el,
    fetchImpl: () => Promise.resolve(ok(fileData({HB1: rows}))),
  }, async () => {
    mod.fillDrawerTranscripts('HB1');
    await tick();
    const html = el.innerHTML;
    assert.equal(el.hidden, false);
    assert.equal((html.match(/<li /g) || []).length, 4);
    assert.ok(html.includes('<h3>Senate hearing transcripts</h3>'));
    assert.ok(html.includes(`<small>${NOTE}</small>`));
    assert.ok(html.includes('<a class="text-link" href="/transcript/801">Finance, Feb 3, 2027</a>'));
    assert.ok(html.includes('<span>Part 2</span>'));
    assert.ok(html.includes('>Mentioned at 1:02:03</a>'));
    assert.ok(html.includes(`href="${href(playerLink('801', 3723000, 'file'))}"`));
    assert.ok(html.includes('starttime=3717'));
    assert.ok(!html.includes('starttime=3723'));
    assert.ok(html.includes('<a class="text-link" href="/transcript/802">&lt;img src=x onerror=alert(1)&gt; &amp; &quot;State&quot;, Feb 4, 2027</a>'));
    assert.ok(!html.includes('<img'));
    assert.ok(html.includes('>Mentioned at 1:02</a>'));
    assert.ok(html.includes('starttime=62'));
    const row803 = html.slice(html.indexOf('/transcript/803'), html.indexOf('</li>', html.indexOf('/transcript/803')));
    assert.ok(row803.includes('<span>Part 1</span>'));
    assert.ok(row803.includes('Number not found in the captions'));
    assert.ok(!row803.includes('Mentioned at'));
    assert.ok(html.includes('>Mentioned at 0:00</a>'));
    assert.ok(html.includes('starttime=0'));
    assert.ok(html.includes('target="_blank" rel="noopener noreferrer">Mentioned at'));
    assert.ok(!html.includes('data-open'));
    assert.doesNotMatch(html, /<[^>]+\son\w+=/);
    assert.ok(!html.includes('style="'));
  });
});

test('a failed load is hidden and retried on the next bill page', async () => {
  const failures = [
    ['network', () => Promise.reject(new Error('offline'))],
    ['status', () => Promise.resolve(bad(500))],
    ['json', () => Promise.resolve({ok: true, status: 200, json: async () => { throw new Error('bad json'); }})],
    ['format', () => Promise.resolve(ok({format: 'texas-bill-transcript-bills-v1', bills: []}))],
  ];
  for (const [name, fail] of failures) {
    const mod = await freshBill(), el = section();
    let calls = 0;
    await scenario({
      bills: [billOf('HB1', 'heard'), billOf('HB2', 'scheduled')], open: 'HB1', el,
      fetchImpl: () => {
        calls += 1;
        return calls === 1 ? fail() : Promise.resolve(ok(fileData({HB2: [row('902')]})));
      },
    }, async () => {
      mod.fillDrawerTranscripts('HB1');
      await tick();
      assert.equal(calls, 1, name);
      assert.equal(el.hidden, true, name);
      assert.equal(el.innerHTML, '', name);
      state.openBill = 'HB2';
      mod.fillDrawerTranscripts('HB2');
      await tick();
      assert.equal(calls, 2, name);
      assert.equal(el.hidden, false, name);
      assert.ok(el.innerHTML.includes('href="/transcript/902"'), name);
    });
  }
});

test('the file is fetched once across two bill pages and a bill with no rows stays hidden', async () => {
  const mod = await freshBill(), el = section();
  let calls = 0;
  await scenario({
    bills: [billOf('HB1', 'heard'), billOf('HB2', 'scheduled'), billOf('HB3', 'heard')], open: 'HB1', el,
    fetchImpl: () => { calls += 1; return Promise.resolve(ok(fileData({HB1: [row('1001')], HB2: [row('1002')]}))); },
  }, async () => {
    mod.fillDrawerTranscripts('HB1');
    await tick();
    assert.equal(calls, 1);
    assert.ok(el.innerHTML.includes('href="/transcript/1001"'));
    state.openBill = 'HB2';
    mod.fillDrawerTranscripts('HB2');
    assert.equal(calls, 1);
    assert.ok(el.innerHTML.includes('href="/transcript/1002"'));
    assert.ok(!el.innerHTML.includes('/transcript/1001'));
    state.openBill = 'HB3';
    mod.fillDrawerTranscripts('HB3');
    assert.equal(calls, 1);
    assert.equal(el.hidden, true);
    assert.equal(el.innerHTML, '');
  });
});

const appBill = (id, extra = {}) => ({
  id, number: id.replace(/^([A-Z]+)(\d+)$/, '$1 $2'), title: 'Relating to a test.', caption: 'Relating to a test.',
  chamber: 'Senate', status: 'Filed', author: 'Smith', authors: ['Smith'], coauthors: [], sponsors: [], cosponsors: [],
  topics: [], agencies: [], impacts: [], subjects: [], filed_at: '2026-11-12',
  last_action: '11/12/2026 S Referred to State Affairs', last_action_date: '2026-11-12', ...extra,
});

test('the bill page puts the transcripts section in History and fills it after the markup is set', async () => {
  class El {
    constructor(tag) {
      this.tag = tag; this.children = []; this.className = ''; this._text = ''; this._html = ''; this.hidden = false;
      this.style = {}; this.dataset = {};
      this.classList = {add() {}, remove() {}, toggle() {}};
    }
    set textContent(v) { this._text = String(v); this.children = []; }
    get textContent() { return this._text + this.children.map(c => c.textContent || '').join(''); }
    set innerHTML(v) { this._html = String(v); this.children = []; }
    get innerHTML() { return this._html; }
    append(...items) { this.children.push(...items); }
    prepend(...items) { this.children.unshift(...items); }
    replaceChildren(...items) { this.children = items; this._text = ''; this._html = ''; }
    addEventListener() {} setAttribute() {} removeAttribute() {} remove() {} focus() {} click() {}
    querySelector() { return null; } querySelectorAll() { return []; } insertAdjacentHTML() {}
    getBoundingClientRect() { return {height: 0}; }
  }
  const page = new El('main'), transcript = new El('div');
  transcript.hidden = true;
  const ids = new Map([['#bill-page', page]]);
  for (const selector of ['#bill-g-text', '#bill-g-history', '#bill-page-title', '#drawer-statutes', '#drawer-brackets'])
    ids.set(selector, new El('div'));
  ids.set('#drawer-transcripts', transcript);
  const hadDocument = Object.hasOwn(globalThis, 'document'), previousDocument = globalThis.document;
  const realFetch = globalThis.fetch;
  const saved = {bills: state.bills, openBill: state.openBill, watch: state.watch, statutes: state.statutes, brackets: state.brackets};
  let calls = 0;
  globalThis.document = {
    createElement: tag => new El(tag), createTextNode: text => ({textContent: String(text)}),
    head: new El('head'), body: new El('body'), fonts: {ready: Promise.resolve()}, activeElement: null,
    querySelector: selector => ids.get(selector) || null, querySelectorAll: () => [],
  };
  globalThis.fetch = url => {
    if (String(url).endsWith('live/transcripts/bills.json')) {
      calls += 1;
      return Promise.resolve(ok(fileData({HB1: [row('1201', {part: 2, timing: 'file', first: 62000})]})));
    }
    return new Promise(() => {});
  };
  try {
    Object.assign(state, {watch: new Set(), statutes: null, brackets: {bills: {}, places: {}}});
    state.bills = [appBill('HB1', {hearing: 'heard'})];
    state.openBill = 'HB1';
    const {fillBillPage} = await import(`../src/features/bill/page.js?page=${++fresh}`);
    fillBillPage();
    const markup = page.innerHTML;
    assert.ok(markup.includes('<section class="drawer-section" id="drawer-transcripts" hidden></section>'));
    const historyAt = markup.indexOf('id="bill-g-history"');
    const hearingAt = markup.indexOf('Hearing progress & evidence');
    const transcriptsAt = markup.indexOf('id="drawer-transcripts"');
    const sourcesAt = markup.indexOf('id="bill-g-sources"');
    assert.ok(historyAt > -1 && hearingAt > historyAt && transcriptsAt > hearingAt && sourcesAt > transcriptsAt);
    assert.equal(transcript.hidden, true);
    await tick();
    assert.equal(calls, 1);
    assert.equal(transcript.hidden, false);
    assert.ok(transcript.innerHTML.includes('<h3>Senate hearing transcripts</h3>'));
    assert.ok(transcript.innerHTML.includes('href="/transcript/1201"'));
    assert.ok(transcript.innerHTML.includes('Part 2'));
    assert.ok(transcript.innerHTML.includes('Mentioned at 1:02'));
  } finally {
    globalThis.fetch = realFetch;
    if (hadDocument) globalThis.document = previousDocument; else delete globalThis.document;
    Object.assign(state, saved);
  }
});
