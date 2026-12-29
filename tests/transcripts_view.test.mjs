// Hearing transcripts: the transcript page and list states, search counts and markup, escaping, caching and retries.
import test from 'node:test';
import assert from 'node:assert/strict';
import {state} from '../src/core/state.js';
import {setRenderContent} from '../src/core/router.js';
import {clock, playerLink} from '../src/features/transcripts/model.js';
import {
  transcriptMarkup,
  transcriptsMarkup,
  transcriptSearch,
  setTranscriptQuery,
  clearTranscriptSearch,
  noteTranscriptView,
  currentTranscript,
} from '../src/features/transcripts/view.js';

const tick = async () => { for (let i = 0; i < 10; i++) await new Promise(resolve => setTimeout(resolve, 0)); };
const ok = data => ({ok: true, status: 200, json: async () => data});
const bad = status => ({ok: false, status});
const href = url => url.replaceAll('&', '&amp;');
const DOT = ' \u00b7 ';
const HOSTILE = '<img src=x onerror=alert(1)>';
const ISSUES = 'https://github.com/ctharvey/texas_bill_tracker/issues';
const NOT_PUBLISHED = 'There is no transcript for this recording. It may have no captions, or they may not have been collected yet.';

function page(vid = '101', extra = {}) {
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
      {t: 600000, new: false, text: 'More water here.'},
    ],
    ...extra,
  };
}

function entry(vid, extra = {}) {
  return {
    vid,
    meetings: [{date: '2027-02-03', committee: 'Finance'}],
    part: null,
    audio_only: false,
    duration_ms: 3600000,
    ...extra,
  };
}

function setPage(vid, extra = {}) {
  state.view = 'home';
  state.transcriptVid = vid;
  return page(vid, extra);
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

let fresh = 0;
const freshView = () => import(`../src/features/transcripts/view.js?case=${++fresh}`);

test('a transcript page loads, then a 404 is not published and a bad vid is not found', async () => {
  await withFetch(async url => {
    if (String(url).endsWith('/105.json')) return ok(page('105'));
    return bad(404);
  }, async () => {
    setPage('102');
    const loading = transcriptMarkup();
    assert.match(loading, /Loading the transcript/);
    assert.equal(currentTranscript(), null);
    await tick();
    const missing = transcriptMarkup();
    assert.ok(missing.includes(NOT_PUBLISHED));
    assert.match(missing, /\sdata-not-found[\s>]/);
    assert.ok(missing.includes('Watch the official recording'));
    assert.ok(missing.includes(href(playerLink('102'))));
    assert.ok(!missing.includes('could not be loaded'));

    setPage('105');
    transcriptMarkup();
    await tick();
    assert.equal(currentTranscript().vid, '105');

    state.view = 'home';
    state.transcriptVid = 'abc';
    const none = transcriptMarkup();
    assert.match(none, /\sdata-not-found[\s>]/);
    assert.ok(none.includes('href="/transcripts"'));
    assert.ok(!none.includes('Loading the transcript'));
  });
});

test('a transcript that was not there yet is looked for again on a later visit', async () => {
  let calls = 0, published = false;
  await withFetch(async () => { calls += 1; return published ? ok(page('109')) : bad(404); }, async () => {
    setPage('109');
    transcriptMarkup();
    await tick();
    assert.ok(transcriptMarkup().includes(NOT_PUBLISHED));
    assert.equal(calls, 1, 'a redraw in the same visit does not fetch again');
    published = true;
    noteTranscriptView('transcript');
    transcriptMarkup();
    await tick();
    assert.equal(calls, 2);
    assert.ok(transcriptMarkup().includes('Hello there.'));
  });
});

test('a failed or invalid transcript load does not loop, and a later visit retries', async () => {
  let calls = 0, fail = true;
  await withFetch(async url => {
    calls += 1;
    if (fail) return bad(500);
    return ok(page('103'));
  }, async () => {
    setPage('103');
    transcriptMarkup();
    await tick();
    assert.equal(calls, 1);
    const failed = transcriptMarkup();
    assert.ok(failed.includes('This transcript could not be loaded right now. Try again later.'));
    assert.doesNotMatch(failed, /\sdata-not-found[\s>]/);
    transcriptMarkup();
    await tick();
    assert.equal(calls, 1, 'a redraw in the same visit does not fetch again');

    fail = false;
    noteTranscriptView('transcript');
    assert.match(transcriptMarkup(), /Loading the transcript/);
    await tick();
    assert.equal(calls, 2, 'a later visit retries');
    assert.ok(transcriptMarkup().includes('Hello there.'));

    setPage('104');
    calls = 0;
    fail = false;
    await withFetch(async () => ok({format: 'texas-bill-transcript-v1', vid: '104'}), async () => {
      transcriptMarkup();
      await tick();
    });
    const invalid = transcriptMarkup();
    assert.ok(invalid.includes('This transcript could not be loaded right now. Try again later.'));
    assert.doesNotMatch(invalid, /\sdata-not-found[\s>]/);
  });
});

test('a late response for a closed transcript is cached without redrawing another page', async () => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let calls201 = 0, draws = 0;
  setRenderContent(() => { draws += 1; });
  try {
    await withFetch(url => {
      if (String(url).includes('/201.json')) { calls201 += 1; return gate; }
      return Promise.resolve(ok(page('202', {paragraphs: [{t: 0, new: false, text: 'Second transcript.'}]})));
    }, async () => {
      state.view = 'transcript';
      state.transcriptVid = '201';
      transcriptMarkup();
      state.transcriptVid = '202';
      transcriptMarkup();
      await tick();
      assert.ok(transcriptMarkup().includes('Second transcript.'));
      const before = draws;
      release(ok(page('201', {paragraphs: [{t: 0, new: false, text: 'First transcript.'}]})));
      await tick();
      assert.equal(draws, before, 'the late response does not redraw the open transcript');
      assert.ok(!transcriptMarkup().includes('First transcript.'));

      state.transcriptVid = '201';
      assert.ok(transcriptMarkup().includes('First transcript.'));
      await tick();
      assert.equal(calls201, 1, 'the late file stayed cached');
    });
  } finally {
    setRenderContent(() => {});
  }
});

test('the heading lists every meeting, part, length and the official recording link', async () => {
  const data = page('301', {
    meetings: [
      {date: '2027-02-03', committee: 'Finance'},
      {date: '2027-02-04', committee: 'State Affairs'},
    ],
    part: 2,
    duration_ms: 3661000,
  });
  await withFetch(async () => ok(data), async () => {
    setPage('301', data);
    transcriptMarkup();
    await tick();
    const html = transcriptMarkup();
    assert.ok(html.includes('Senate Finance, Feb 3, 2027; Senate State Affairs, Feb 4, 2027'));
    assert.ok(html.includes('Part 2'));
    assert.ok(html.includes(clock(data.duration_ms)));
    assert.ok(html.includes(`href="${href(playerLink('301'))}"`));
    assert.ok(html.includes('>Watch the official recording</a>'));
    assert.ok(html.includes("These are the automatic captions from the Senate's own video. They can contain mistakes, including in names and numbers, and are not an official record. Check the recording before you quote anything."));
    assert.ok(html.includes('Times can be a few seconds off.'));
    assert.ok(html.includes(`href="${ISSUES}"`));
    assert.ok(html.includes('>Report a mistake</a>'));

    const headAt = html.indexOf('Senate Finance, Feb 3, 2027');
    const noticeAt = html.indexOf('These are the automatic captions');
    const searchAt = html.indexOf('id="transcript-search"');
    const listAt = html.indexOf('id="transcript-p-0"');
    assert.ok(headAt > -1 && noticeAt > headAt && searchAt > noticeAt && listAt > searchAt);

    assert.ok(html.includes(`href="${href(playerLink('301', 245000, 'file'))}"`));
    assert.ok(html.includes('aria-label="Watch from 4:05"'));
    assert.ok(html.includes('>4:05</a>'));
    assert.equal((html.match(/New speaker/g) || []).length, 1);
    assert.equal((html.match(/id="transcript-p-\d+"/g) || []).length, 3);
    assert.equal((html.match(/tabindex="-1"/g) || []).length, 3);
  });
});

test('an audio-only exact transcript says Listen and has no timing note', async () => {
  const data = page('302', {audio_only: true, timing: 'exact', part: null});
  await withFetch(async () => ok(data), async () => {
    setPage('302', data);
    transcriptMarkup();
    await tick();
    const html = transcriptMarkup();
    assert.ok(html.includes('>Listen to the official recording</a>'));
    assert.ok(!html.includes('Watch the official recording'));
    assert.ok(html.includes('aria-label="Listen from 4:05"'));
    assert.ok(!html.includes('Times can be a few seconds off.'));
    assert.ok(!html.includes('Part 1'));
  });
});

test('hostile committee, paragraph text and query are escaped', async () => {
  const data = page('303', {
    meetings: [{date: '2027-02-03', committee: HOSTILE}, {date: '2027-02-04', committee: 'Finance'}],
    paragraphs: [
      {t: 0, new: false, text: 'A <img src=x onerror=alert(1)> tag and water.'},
      {t: 1000, new: false, text: 'Clean water.'},
    ],
  });
  await withFetch(async () => ok(data), async () => {
    setPage('303', data);
    transcriptMarkup();
    await tick();
    setTranscriptQuery('<img');
    const html = transcriptMarkup();
    assert.ok(!html.includes('<img'));
    assert.ok(!html.includes('<script'));
    assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
    assert.ok(html.includes('value="&lt;img"'));
    assert.ok(html.includes('1 passage mentions "&lt;img"'));
    assert.ok(html.includes('<mark>&lt;img</mark>'));
    clearTranscriptSearch();
    const cleared = transcriptMarkup();
    assert.ok(cleared.includes('value=""'));
  });
});

test('search counts are singular, plural and none, and under two characters stays empty', () => {
  const data = page('304', {
    paragraphs: [
      {t: 0, new: false, text: 'Water water'},
      {t: 1000, new: false, text: 'Nothing here'},
      {t: 2000, new: false, text: 'Clean WATER.'},
      {t: 3000, new: false, text: 'Another'},
    ],
  });
  const many = transcriptSearch(data, '  water  ');
  assert.equal(many.count, '2 passages mention "water"');
  assert.equal(many.countHtml, '2 passages mention "water"');
  assert.ok(many.listHtml.includes('<mark>Water</mark> <mark>water</mark>'));
  assert.ok(many.listHtml.includes('id="transcript-p-0"'));
  assert.ok(many.listHtml.includes('id="transcript-p-2"'));
  assert.ok(many.listHtml.includes('data-transcript-context="0"'));
  assert.ok(!many.listHtml.includes('Nothing here'));
  assert.ok(!many.listHtml.includes('id="transcript-p-1"'));
  assert.equal((many.listHtml.match(/>Show in context<\/button>/g) || []).length, 2);

  const one = transcriptSearch(data, 'Clean water');
  assert.equal(one.count, '1 passage mentions "Clean water"');
  assert.ok(one.listHtml.includes('<mark>Clean WATER</mark>'));
  assert.equal((one.listHtml.match(/>Show in context<\/button>/g) || []).length, 1);

  const none = transcriptSearch(data, 'zzz');
  assert.equal(none.count, 'No passages mention "zzz"');
  assert.equal(none.listHtml, '');

  for (const short of ['', 'w', '  w  ', '   ']) {
    const result = transcriptSearch(data, short);
    assert.equal(result.count, '');
    assert.equal(result.countHtml, '');
    assert.equal((result.listHtml.match(/id="transcript-p-\d+"/g) || []).length, 4);
    assert.ok(!result.listHtml.includes('<mark>'));
    assert.ok(!result.listHtml.includes('Show in context'));
  }

  const hostile = transcriptSearch(data, '<b>');
  assert.equal(hostile.count, 'No passages mention "<b>"');
  assert.equal(hostile.countHtml, 'No passages mention "&lt;b&gt;"');
});

test('search markup keeps the query, count and matches in place and clears on another transcript', async () => {
  const first = page('304');
  const second = page('305', {paragraphs: [{t: 0, new: false, text: 'A different hearing.'}]});
  await withFetch(async url => ok(String(url).includes('/305.json') ? second : first), async () => {
    setPage('304');
    transcriptMarkup();
    await tick();
    setTranscriptQuery('water');
    const searching = transcriptMarkup();
    assert.ok(searching.includes('value="water"'));
    assert.match(searching, /aria-live="polite"[^>]*>2 passages mention "water"</);
    assert.equal((searching.match(/>Show in context<\/button>/g) || []).length, 2);
    assert.ok(searching.includes('<mark>water</mark>'));
    assert.ok(!searching.includes('Hello there.'));
    const again = transcriptMarkup();
    assert.equal(again, searching, 'a redraw keeps the query and search results');

    state.transcriptVid = '305';
    transcriptMarkup();
    await tick();
    const moved = transcriptMarkup();
    assert.ok(moved.includes('value=""'));
    assert.match(moved, /aria-live="polite"[^>]*><\/p>/);
    assert.ok(moved.includes('A different hearing.'));
    assert.ok(!moved.includes('<mark>'));
    assert.ok(!moved.includes('Show in context'));
  });
});

test('the transcript list loads, says none for a 404 and escapes its short notice', async () => {
  const view = await freshView();
  await withFetch(async () => bad(404), async () => {
    state.view = 'home';
    assert.match(view.transcriptsMarkup(), /Loading the transcripts/);
    await tick();
    const none = view.transcriptsMarkup();
    assert.ok(none.includes('No hearing transcripts yet.'));
    assert.ok(!none.includes('could not be loaded'));
    assert.match(none, /automatic captions/);
    assert.ok(none.includes('not an official record'));
    assert.ok(none.includes(`href="${ISSUES}"`));
  });
});

test('the transcript list retries a failure on a later visit and groups newest date first', async () => {
  const view = await freshView();
  const index = {
    format: 'texas-bill-transcripts-v1',
    transcripts: [
      entry('401', {meetings: [{date: '2027-02-03', committee: '<b>Finance</b>'}, {date: '2027-02-05', committee: 'State Affairs'}], part: 2, duration_ms: 3723000}),
      entry('402', {meetings: [{date: '2027-02-05', committee: 'Education'}], duration_ms: 60000}),
      entry('403', {meetings: [{date: '2027-02-04', committee: 'Transportation'}], part: 1, duration_ms: 90000}),
    ],
  };
  let calls = 0, fail = true;
  await withFetch(async () => {
    calls += 1;
    return fail ? bad(500) : ok(index);
  }, async () => {
    state.view = 'home';
    view.transcriptsMarkup();
    await tick();
    assert.equal(calls, 1);
    const failed = view.transcriptsMarkup();
    assert.ok(failed.includes('The list of hearing transcripts could not be loaded right now. Try again later.'));
    assert.ok(!failed.includes('No hearing transcripts yet.'));
    view.transcriptsMarkup();
    await tick();
    assert.equal(calls, 1, 'a redraw in the same visit does not fetch again');

    fail = false;
    view.noteTranscriptView('transcripts');
    assert.match(view.transcriptsMarkup(), /Loading the transcripts/);
    await tick();
    assert.equal(calls, 2);
    const html = view.transcriptsMarkup();
    assert.ok(!html.includes('<b>'));
    assert.ok(html.includes('Senate &lt;b&gt;Finance&lt;/b&gt;, Senate State Affairs'));
    assert.ok(html.includes(`href="/transcript/401"`));
    assert.ok(html.includes(`>Part 2${DOT}1:02:03</small>`));
    assert.ok(html.includes(`href="/transcript/402"`));
    assert.ok(html.includes(`>1:00</small>`));
    assert.ok(html.includes(`href="/transcript/403"`));
    assert.ok(html.includes(`>Part 1${DOT}1:30</small>`));
    const feb5 = html.indexOf('<h2>Feb 5, 2027');
    const feb4 = html.indexOf('<h2>Feb 4, 2027');
    assert.ok(feb5 > -1 && feb4 > feb5);
    assert.ok(html.indexOf('href="/transcript/401"') < feb4);
    assert.ok(html.indexOf('href="/transcript/402"') < feb4);
    assert.ok(html.indexOf('href="/transcript/403"') > feb4);
  });
});

test('an empty published index also shows none yet', async () => {
  const view = await freshView();
  await withFetch(async () => ok({format: 'texas-bill-transcripts-v1', transcripts: []}), async () => {
    state.view = 'home';
    view.transcriptsMarkup();
    await tick();
    assert.ok(view.transcriptsMarkup().includes('No hearing transcripts yet.'));
  });
});
