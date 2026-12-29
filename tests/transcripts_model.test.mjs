// Hearing transcripts: published page and index validation, clock and player links, paragraph search and highlights,
// transcript titles, and the routes for the list and one recording.
import test from 'node:test';
import assert from 'node:assert/strict';
import {TRANSCRIPT_MATCH, isVid, transcriptPath} from '../src/core/transcripts.js';
import {validTranscript, validIndex, clock, playerLink, searchParagraphs, highlight, transcriptTitle} from '../src/features/transcripts/model.js';
import {routeForView, routeForPath} from '../src/core/routes.js';
import {parseLocation, parseHash, buildUrl, isAppPath} from '../src/prefs.js';
import {state} from '../src/core/state.js';
import {transcriptMarkup} from '../src/features/transcripts/view.js';

const page = (vid = '123') => ({
  format: 'texas-bill-transcript-v1',
  vid,
  meetings: [{date: '2027-02-03', committee: 'Finance'}],
  part: 1,
  audio_only: false,
  timing: 'file',
  duration_ms: 3600000,
  collected_at: '2027-02-04T12:00:00Z',
  paragraphs: [{t: 0, new: false, text: 'Hello there.'}, {t: 12000, new: true, text: 'Next.'}],
});

const entry = (vid = '123') => ({
  vid,
  meetings: [{date: '2027-02-03', committee: 'Finance'}],
  part: null,
  audio_only: false,
  duration_ms: 3600000,
});

test('isVid accepts one to nine digits in a string, and transcriptPath names valid vids only', () => {
  for (const good of ['0', '1', '123', '999999999']) {
    assert.equal(isVid(good), true, good);
    assert.equal(transcriptPath(good), `/transcript/${good}`);
  }
  for (const bad of ['', '1234567890', '12a', 'a12', '-1', 123, null, undefined])
    assert.equal(isVid(bad), false, String(bad));
  assert.equal(transcriptPath('abc'), null);
  assert.equal(transcriptPath(null), null);
});

test('validTranscript accepts a published page only when every field is right and the vid matches', () => {
  const good = page();
  assert.equal(validTranscript(good, '123'), good);
  assert.equal(validTranscript({...good, part: null}, '123').part, null);
  const bad = [
    null, undefined, [], 'nope',
    {...good, format: 'other'},
    {...good, vid: '999'},
    {...good, vid: 'abc'},
    {...good, meetings: []},
    {...good, meetings: null},
    {...good, meetings: [{date: '2027-02-30', committee: 'Finance'}]},
    {...good, meetings: [{date: '2027-02-03', committee: null}]},
    {...good, part: 0},
    {...good, part: -1},
    {...good, part: 1.5},
    {...good, part: true},
    {...good, part: '1'},
    {...good, audio_only: 'false'},
    {...good, timing: 'other'},
    {...good, timing: null},
    {...good, duration_ms: -1},
    {...good, duration_ms: 1.5},
    {...good, duration_ms: true},
    {...good, collected_at: null},
    {...good, paragraphs: []},
    {...good, paragraphs: null},
    {...good, paragraphs: [{t: -1, new: false, text: 'x'}]},
    {...good, paragraphs: [{t: 1.5, new: false, text: 'x'}]},
    {...good, paragraphs: [{t: true, new: false, text: 'x'}]},
    {...good, paragraphs: [{t: 0, new: 1, text: 'x'}]},
    {...good, paragraphs: [{t: 0, new: false, text: null}]},
  ];
  for (const value of bad) assert.equal(validTranscript(value, '123'), null, JSON.stringify(value));
  assert.equal(validTranscript(good, '999'), null);
  assert.equal(validTranscript(good, undefined), null);
});

test('validIndex accepts an empty list but rejects any bad entry', () => {
  const good = {format: 'texas-bill-transcripts-v1', transcripts: [entry()]};
  assert.equal(validIndex(good), good);
  const empty = {format: 'texas-bill-transcripts-v1', transcripts: []};
  assert.equal(validIndex(empty), empty);
  const badEntry = [
    {...entry(), vid: 123},
    {...entry(), vid: '1234567890'},
    {...entry(), meetings: []},
    {...entry(), meetings: [{date: '2027-02-30', committee: 'Finance'}]},
    {...entry(), meetings: [{date: '2027-02-03', committee: 1}]},
    {...entry(), part: 0},
    {...entry(), part: '1'},
    {...entry(), audio_only: 0},
    {...entry(), duration_ms: -1},
    {...entry(), duration_ms: true},
    null,
  ];
  for (const bad of badEntry)
    assert.equal(validIndex({format: 'texas-bill-transcripts-v1', transcripts: [entry(), bad]}), null, JSON.stringify(bad));
  assert.equal(validIndex({format: 'other', transcripts: []}), null);
  assert.equal(validIndex({format: 'texas-bill-transcripts-v1', transcripts: null}), null);
  assert.equal(validIndex(null), null);
});

test('clock writes minutes and seconds under an hour and hours above, rounded down', () => {
  assert.equal(clock(0), '0:00');
  assert.equal(clock(5000), '0:05');
  assert.equal(clock(245999), '4:05');
  assert.equal(clock(60000), '1:00');
  assert.equal(clock(3661000), '1:01:01');
  assert.equal(clock(3723000), '1:02:03');
});

test('playerLink always names the player, adding starttime for any number including 0', () => {
  const base = 'https://senate.texas.gov/videoplayer.php?vid=123&lang=en';
  assert.equal(playerLink('123'), base);
  assert.equal(playerLink('123', null), base);
  assert.equal(playerLink('123', undefined), base);
  assert.equal(playerLink('123', 0), `${base}&starttime=0`);
  assert.equal(playerLink('123', 90500), `${base}&starttime=90`);
  assert.equal(playerLink('123', 0, 'file'), `${base}&starttime=0`);
  assert.equal(playerLink('123', 5900, 'file'), `${base}&starttime=0`);
  assert.equal(playerLink('123', 6000, 'file'), `${base}&starttime=0`);
  assert.equal(playerLink('123', 12000, 'file'), `${base}&starttime=6`);
  assert.equal(playerLink('123', 125000, 'file'), `${base}&starttime=119`);
});

test('searchParagraphs needs two characters after trim and space collapse, and matches case-insensitively', () => {
  const paragraphs = [{text: 'Water water WATER'}];
  assert.deepEqual(searchParagraphs(paragraphs, ''), []);
  assert.deepEqual(searchParagraphs(paragraphs, 'w'), []);
  assert.deepEqual(searchParagraphs(paragraphs, '  w  '), []);
  assert.deepEqual(searchParagraphs(paragraphs, '   '), []);
  assert.deepEqual(searchParagraphs(paragraphs, 'water'), [{index: 0, ranges: [[0, 5], [6, 11], [12, 17]]}]);
  assert.deepEqual(searchParagraphs(paragraphs, '  water  '), [{index: 0, ranges: [[0, 5], [6, 11], [12, 17]]}]);
  assert.deepEqual(searchParagraphs([{text: 'aaaa'}], 'aa'), [{index: 0, ranges: [[0, 2], [2, 4]]}]);
  assert.deepEqual(searchParagraphs([{text: 'nothing'}, {text: 'water'}], 'water'), [{index: 1, ranges: [[0, 5]]}]);
  assert.deepEqual(searchParagraphs([{text: 'nothing'}], 'water'), []);
});

test('searchParagraphs treats curly and straight quotes alike and collapses spaces in both', () => {
  const quoted = 'The \u201cClean Water\u201d rule';
  assert.deepEqual(searchParagraphs([{text: quoted}], '"clean water"'), [{index: 0, ranges: [[4, 17]]}]);
  assert.deepEqual(searchParagraphs([{text: quoted}], '\u201cCLEAN WATER\u201d'), [{index: 0, ranges: [[4, 17]]}]);
  const single = 'Sen. \u2018Smith\u2019 said';
  assert.deepEqual(searchParagraphs([{text: single}], "'smith'"), [{index: 0, ranges: [[5, 12]]}]);
  assert.deepEqual(searchParagraphs([{text: "Sen. 'Smith' said"}], '\u2018smith\u2019'), [{index: 0, ranges: [[5, 12]]}]);
  const spaced = 'clean   water\tnow';
  assert.deepEqual(searchParagraphs([{text: spaced}], 'clean water'), [{index: 0, ranges: [[0, 13]]}]);
  assert.deepEqual(searchParagraphs([{text: spaced}], 'water   now'), [{index: 0, ranges: [[8, 17]]}]);
  const leading = '  Hello there';
  assert.deepEqual(searchParagraphs([{text: leading}], 'hello'), [{index: 0, ranges: [[2, 7]]}]);
  assert.deepEqual(searchParagraphs([{text: leading}], 'hello there'), [{index: 0, ranges: [[2, 13]]}]);
});

test('searchParagraphs maps ranges back to the original text when lowercasing changes length', () => {
  const text = '\u0130stanbul is here';
  assert.deepEqual(searchParagraphs([{text}], 'stanbul'), [{index: 0, ranges: [[1, 8]]}]);
  assert.equal(text.slice(1, 8), 'stanbul');
  assert.deepEqual(searchParagraphs([{text}], 'is here'), [{index: 0, ranges: [[9, 16]]}]);
  assert.equal(text.slice(9, 16), 'is here');
});

test('highlight escapes text and marks ranges in the original text, never breaking markup', () => {
  assert.equal(highlight('<b> & "x"', []), '&lt;b&gt; &amp; &quot;x&quot;');
  assert.equal(highlight('abcdef', [[0, 2], [4, 6]]), '<mark>ab</mark>cd<mark>ef</mark>');
  const tags = 'Use <b>bold</b> now';
  const tagRanges = searchParagraphs([{text: tags}], '<b>')[0].ranges;
  const tagHtml = highlight(tags, tagRanges);
  assert.equal(tagHtml, 'Use <mark>&lt;b&gt;</mark>bold&lt;/b&gt; now');
  assert.doesNotMatch(tagHtml, /<b>/);
  const amp = '&amp;';
  const ampRanges = searchParagraphs([{text: amp}], 'amp')[0].ranges;
  assert.deepEqual(ampRanges, [[1, 4]]);
  assert.equal(highlight(amp, ampRanges), '&amp;<mark>amp</mark>;');
  const script = '<script>alert(1)</script>';
  const alertRanges = searchParagraphs([{text: script}], 'alert')[0].ranges;
  assert.equal(highlight(script, alertRanges), '&lt;script&gt;<mark>alert</mark>(1)&lt;/script&gt;');
});

test('transcriptTitle names the first meeting with the site date format and does not repeat Senate', () => {
  assert.equal(transcriptTitle(page()), 'Transcript: Senate Finance, Feb 3, 2027');
  assert.equal(transcriptTitle({...page(), meetings: [{date: '2027-01-11', committee: 'Senate Finance'}]}),
    'Transcript: Senate Finance, Jan 11, 2027');
  assert.equal(transcriptTitle({...page(), meetings: [{date: '2027-02-03', committee: 'State Affairs'},
    {date: '2027-02-04', committee: 'Finance'}]}), 'Transcript: Senate State Affairs, Feb 3, 2027');
  assert.equal(transcriptTitle(null), 'Hearing transcript');
  assert.equal(transcriptTitle({}), 'Hearing transcript');
});

test('the transcript routes are registered and not indexable, with no static page path', () => {
  const one = routeForView('transcript'), list = routeForView('transcripts');
  assert.equal(one.match, TRANSCRIPT_MATCH);
  assert.equal(one.indexable, false);
  assert.equal(one.path, undefined);
  assert.equal(list.path, '/transcripts');
  assert.equal(list.indexable, false);
  assert.ok(new RegExp(TRANSCRIPT_MATCH).test('/transcript/123'));
  assert.equal(new RegExp(TRANSCRIPT_MATCH).test('/transcript/abc'), false);
  assert.equal(new RegExp(TRANSCRIPT_MATCH).test('/transcript/1234567890'), false);
  assert.equal(routeForPath('/transcripts').view, 'transcripts');
  assert.equal(routeForPath('/transcript/123'), null);
});

test('both transcript addresses round-trip, and a bad vid stays the transcript view with no key', () => {
  const list = parseLocation('/transcripts', '');
  assert.equal(list.view, 'transcripts');
  assert.equal(buildUrl('transcripts', {}), '/transcripts');
  assert.equal(isAppPath('/transcripts'), true);

  const p = parseLocation('/transcript/123', '');
  assert.equal(p.view, 'transcript');
  assert.equal(p.transcript, '123');
  assert.equal(buildUrl('transcript', {}, {transcript: p.transcript}), '/transcript/123');
  assert.equal(isAppPath('/transcript/123'), true);
  assert.deepEqual(parseLocation('/transcript/123', '#list=HB5').list, ['HB5']);

  const old = parseHash('#transcript?transcript=123');
  assert.equal(old.view, 'transcript');
  assert.equal(old.transcript, '123');

  for (const bad of ['/transcript/abc', '/transcript/1234567890']) {
    const none = parseLocation(bad, '');
    assert.equal(none.view, 'transcript', bad);
    assert.equal(none.transcript, null, bad);
    assert.equal(isAppPath(bad), true, bad);
  }
  const before = state.transcriptVid;
  try {
    state.transcriptVid = parseLocation('/transcript/abc', '').transcript;
    assert.match(transcriptMarkup(), /\sdata-not-found[\s>]/);
    assert.match(transcriptMarkup(), /href="\/transcripts"/);
  } finally { state.transcriptVid = before; }
});
