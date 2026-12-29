// Hearing transcript bills: posted bill lists, mention links, malformed keys and overlapping search marks.
import test from 'node:test';
import assert from 'node:assert/strict';
import {state} from '../src/core/state.js';
import {validTranscript, transcriptBills, mentionsOf, playerLink} from '../src/features/transcripts/model.js';
import {
  transcriptMarkup,
  transcriptSearch,
  clearTranscriptSearch,
  showTranscriptContext,
} from '../src/features/transcripts/view.js';

const tick = async () => { for (let i = 0; i < 10; i++) await new Promise(resolve => setTimeout(resolve, 0)); };
const ok = data => ({ok: true, status: 200, json: async () => data});
const href = url => url.replaceAll('&', '&amp;');
const BILLS_HEADING = 'Bills posted for this hearing';
const BILLS_NOTE = 'From the posted hearing notice. A posted bill may not have been discussed in this recording.';
const MENTION_LINK = `<a class="text-link transcript-bill-link" href="/bill/HB1" data-open="HB1">`;

function page(vid = '601', extra = {}) {
  return {
    format: 'texas-bill-transcript-v1',
    vid,
    meetings: [{date: '2027-02-03', committee: 'Finance'}],
    part: 1,
    audio_only: false,
    timing: 'file',
    duration_ms: 3661000,
    collected_at: '2027-02-04T12:00:00Z',
    paragraphs: [
      {t: 0, new: false, text: 'Hello there.'},
      {t: 245000, new: true, text: 'The water plan matters.'},
    ],
    ...extra,
  };
}

function billEntry(id, extra = {}) {
  return {id, kind: 'hearing', date: '2027-02-03', committee: 'Finance', first: null, ...extra};
}

async function withFetch(fetchImpl, draw) {
  const real = globalThis.fetch, warn = console.warn;
  console.warn = () => {};
  globalThis.fetch = fetchImpl;
  try {
    return await draw();
  } finally {
    globalThis.fetch = real;
    console.warn = warn;
  }
}

async function loadedHtml(vid, data) {
  let html = '';
  await withFetch(async () => ok(data), async () => {
    state.view = 'home';
    state.transcriptVid = vid;
    transcriptMarkup();
    await tick();
    html = transcriptMarkup();
  });
  return html;
}

test('a page without the bills keys validates and shows no bills list', async () => {
  const data = page('601');
  assert.equal(validTranscript(data, '601'), data);
  assert.deepEqual(transcriptBills(data), []);
  assert.deepEqual(mentionsOf(data, 0), []);
  state.bills = [];
  const html = await loadedHtml('601', data);
  assert.ok(html.includes('Hello there.'));
  assert.ok(!html.includes(BILLS_HEADING));
  assert.ok(!html.includes(BILLS_NOTE));
});

test('malformed bills and mentions are ignored, never rejecting the page or throwing', async () => {
  const data = page('602', {
    bills: [
      billEntry('HB1', {first: 0}),
      billEntry('HB2', {kind: 'meeting'}),
      billEntry('hb3'),
      billEntry('HB0'),
      billEntry('HB4', {date: '2027-02-30'}),
      billEntry('HB5', {committee: 7}),
      billEntry('HB6', {first: -1}),
      billEntry('HB7', {first: 1.5}),
      billEntry('HB8', {first: true}),
      billEntry('HB9', {first: '5'}),
      {id: 'HB10', kind: 'hearing', date: '2027-02-03', committee: 'Finance'},
      null, 'x', [],
    ],
    paragraphs: [{t: 0, new: false, text: 'See HB 1 and HB 2.'}],
    mentions: [
      [0, 4, 8, 'HB1'],
      [0, 13, 17, 'HB2'],
      [0, 6, 7, 'HB3'],
      [0, 0, 3, 'HB4'],
      [1, 0, 1, 'HB1'],
      [0, 0, 99, 'HB1'],
      [0, 3, 3, 'HB1'],
      [0, 1.5, 4, 'HB1'],
      [0, 4, 8, 'XYZ1'],
      [0, 4, 8],
      'nope',
    ],
  });
  assert.equal(validTranscript(data, '602'), data);
  assert.deepEqual(transcriptBills(data), [
    {id: 'HB1', kind: 'hearing', date: '2027-02-03', committee: 'Finance', first: 0},
    {id: 'HB2', kind: 'meeting', date: '2027-02-03', committee: 'Finance', first: null},
  ]);
  assert.deepEqual(mentionsOf(data, 0), [
    {start: 4, end: 8, id: 'HB1'},
    {start: 13, end: 17, id: 'HB2'},
  ]);
  assert.deepEqual(mentionsOf(data, 1), []);
  assert.deepEqual(mentionsOf(data, -1), []);
  for (const junk of [null, undefined, 'nope', 1, [], {bills: 'x', mentions: {}}, {paragraphs: null, mentions: []}]) {
    assert.deepEqual(transcriptBills(junk), []);
    assert.deepEqual(mentionsOf(junk, 0), []);
  }

  state.bills = [];
  const mixed = await loadedHtml('602', data);
  assert.ok(mixed.includes('See <a class="text-link transcript-bill-link" href="/bill/HB1" data-open="HB1">HB 1</a> and <a class="text-link transcript-bill-link" href="/bill/HB2" data-open="HB2">HB 2</a>.'));
  assert.ok(mixed.includes(BILLS_HEADING));
  assert.ok(!mixed.includes('data-open="HB3"'));
  assert.ok(!mixed.includes('data-open="HB4"'));

  const junkPage = page('603', {bills: {nope: true}, mentions: 'nope'});
  assert.equal(validTranscript(junkPage, '603'), junkPage);
  const html = await loadedHtml('603', junkPage);
  assert.ok(html.includes('Hello there.'));
  assert.ok(!html.includes(BILLS_HEADING));
  assert.ok(!html.includes('transcript-bill-link'));
});

test('the page lists posted bills with title links, mention times and one small note', async () => {
  state.bills = [
    {id: 'HB1', number: 'HB 1', title: 'Water plan'},
    {id: 'SB2', number: 'SB 2', title: 'School buses'},
  ];
  const data = page('604', {
    timing: 'file',
    bills: [
      billEntry('HB1', {first: 3723000}),
      billEntry('SB2', {first: null}),
      billEntry('HR3', {first: 0}),
    ],
    paragraphs: [{t: 0, new: false, text: 'Hello there.'}],
  });
  const html = await loadedHtml('604', data);
  assert.ok(html.includes(`>${BILLS_HEADING}</h2>`));
  assert.ok(html.includes(`<small>${BILLS_NOTE}</small>`));
  assert.equal((html.match(/From the posted hearing notice\./g) || []).length, 1);
  assert.ok(html.includes('<a class="bill-number" href="/bill/HB1" data-open="HB1">HB 1</a> <a class="bill-title-link" href="/bill/HB1" data-open="HB1">Water plan</a>'));
  assert.ok(html.includes('<a class="bill-title-link" href="/bill/SB2" data-open="SB2">School buses</a>'));
  assert.ok(html.includes('<a class="bill-number" href="/bill/HR3" data-open="HR3">HR3</a>'));
  assert.ok(html.includes('>Mentioned at 1:02:03</a>'));
  assert.ok(html.includes('>Mentioned at 0:00</a>'));
  assert.ok(html.includes(`href="${href(playerLink('604', 3723000, 'file'))}"`));
  const sbAt = html.indexOf('data-open="SB2"');
  const sbRow = html.slice(html.lastIndexOf('<li', sbAt), html.indexOf('</li>', sbAt));
  assert.ok(!sbRow.includes('Mentioned at'));
  const billsAt = html.indexOf('id="transcript-bills-title"');
  const searchAt = html.indexOf('id="transcript-search"');
  assert.ok(billsAt > -1 && searchAt > billsAt);
});

test('more than 12 posted bills keeps the first 12 and puts the rest in a details summary', async () => {
  state.bills = [];
  const bills = Array.from({length: 15}, (_, i) => billEntry(`HB${i + 1}`));
  const data = page('605', {bills, paragraphs: [{t: 0, new: false, text: 'Hello there.'}]});
  const html = await loadedHtml('605', data);
  const detailsAt = html.indexOf('<details class="transcript-bills-more">');
  assert.ok(detailsAt > -1);
  assert.ok(html.includes('<summary>Show 3 more</summary>'));
  const before = html.slice(0, detailsAt), after = html.slice(detailsAt);
  assert.equal((before.match(/data-open="HB\d+"/g) || []).length, 12);
  assert.ok(before.includes('data-open="HB12"'));
  assert.ok(!before.includes('data-open="HB13"'));
  assert.ok(after.includes('data-open="HB13"'));
  assert.ok(after.includes('data-open="HB15"'));
  assert.equal((html.match(/<summary>Show 3 more<\/summary>/g) || []).length, 1);
});

test('a Mentioned at link on a file-timed recording starts six seconds earlier', async () => {
  state.bills = [];
  const data = page('606', {
    timing: 'file',
    bills: [billEntry('HB7', {first: 62000})],
    paragraphs: [{t: 0, new: false, text: 'Hello there.'}],
  });
  const html = await loadedHtml('606', data);
  assert.ok(html.includes('>Mentioned at 1:02</a>'));
  assert.ok(html.includes(`href="${href(playerLink('606', 62000, 'file'))}"`));
  assert.ok(html.includes('starttime=56'));
  assert.ok(!html.includes('starttime=62'));
});

test('mentions in paragraph text link to the bill page and every piece is escaped', () => {
  const data = page('607', {
    paragraphs: [{t: 0, new: false, text: 'See <b>HB 1</b> & HB 2 now.'}],
    mentions: [[0, 7, 11, 'HB1'], [0, 18, 22, 'HB2']],
  });
  const html = transcriptSearch(data, '').listHtml;
  assert.ok(html.includes('See &lt;b&gt;<a class="text-link transcript-bill-link" href="/bill/HB1" data-open="HB1">HB 1</a>&lt;/b&gt; &amp; <a class="text-link transcript-bill-link" href="/bill/HB2" data-open="HB2">HB 2</a> now.'));
  assert.ok(!html.includes('<b>'));
  assert.ok(!html.includes(' & '));
});

test('search marks inside, partly overlapping and around a mention keep marks inside the bill link', () => {
  const data = page('608', {
    paragraphs: [{t: 0, new: false, text: 'See HB 1 now'}],
    mentions: [[0, 4, 8, 'HB1']],
  });
  const inside = transcriptSearch(data, 'HB').listHtml;
  assert.ok(inside.includes(`${MENTION_LINK}<mark>HB</mark> 1</a>`));
  const part = transcriptSearch(data, '1 now').listHtml;
  assert.ok(part.includes(`${MENTION_LINK}HB <mark>1</mark></a><mark> now</mark>`));
  const around = transcriptSearch(data, 'See HB 1').listHtml;
  assert.ok(around.includes(`<mark>See </mark>${MENTION_LINK}<mark>HB 1</mark></a>`));
  for (const html of [inside, part, around]) {
    assert.ok(html.includes('data-open="HB1"'));
    assert.doesNotMatch(html, /<mark>[^<]*<a /);
  }
  const cleared = transcriptSearch(data, '').listHtml;
  assert.ok(cleared.includes(`${MENTION_LINK}HB 1</a>`));
  assert.ok(!cleared.includes('<mark>'));
});

test('an emoji before a mention does not shift its UTF-16 offsets', () => {
  const emoji = '\u{1F600}';
  const text = `Hi ${emoji} HB 1!`;
  const data = page('609', {
    paragraphs: [{t: 0, new: false, text}],
    mentions: [[0, 6, 10, 'HB1']],
  });
  assert.deepEqual(mentionsOf(data, 0), [{start: 6, end: 10, id: 'HB1'}]);
  const html = transcriptSearch(data, '').listHtml;
  assert.ok(html.includes(`Hi ${emoji} ${MENTION_LINK}HB 1</a>!`));
});

test('clearing a search and showing context keep the mention links in the live paragraph DOM', async () => {
  state.bills = [];
  const data = page('610', {
    paragraphs: [{t: 0, new: false, text: 'See HB 1 now'}],
    mentions: [[0, 4, 8, 'HB1']],
  });
  await withFetch(async () => ok(data), async () => {
    state.view = 'home';
    state.transcriptVid = '610';
    transcriptMarkup();
    await tick();
    const elements = {
      'transcript-paragraphs': {innerHTML: ''},
      'transcript-count': {textContent: ''},
      'transcript-search': {value: '', focus() {}},
      'transcript-p-0': {scrollIntoView() {}, focus() {}},
    };
    const hadDocument = Object.hasOwn(globalThis, 'document'), previousDocument = globalThis.document;
    globalThis.document = {getElementById: id => elements[id] || null};
    try {
      clearTranscriptSearch();
      assert.ok(elements['transcript-paragraphs'].innerHTML.includes(`${MENTION_LINK}HB 1</a>`));
      showTranscriptContext(0);
      assert.ok(elements['transcript-paragraphs'].innerHTML.includes(`${MENTION_LINK}HB 1</a>`));
    } finally {
      if (hadDocument) globalThis.document = previousDocument; else delete globalThis.document;
    }
  });
});
