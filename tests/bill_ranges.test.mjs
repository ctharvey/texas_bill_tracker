import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {rangeKey, rangePath, rangeLabel, rangeBills, rangeCounts, BILL_TYPES} from '../src/core/ranges.js';
import {parseLocation, buildUrl, isAppPath} from '../src/prefs.js';
import {parseStaticView, staticMatches} from '../src/core/static_page.js';
import {rangeHead} from '../src/core/head.js';

const fixture = JSON.parse(readFileSync(new URL('./fixtures/bill_ranges.json', import.meta.url), 'utf8'));

test('ranges name their bills as build_feeds does (tests/fixtures/bill_ranges.json)', () => {
  for (const c of fixture.cases) {
    assert.equal(rangeKey(c.id), c.key, c.id);
    if (!c.key) continue;
    assert.equal(rangePath(c.key), c.path, c.id);
    assert.equal(rangeLabel(c.key), c.label, c.id);
  }
  assert.equal(rangePath('HB-1050'), null);
  assert.equal(rangeLabel('nope'), null);
  assert.equal(BILL_TYPES.length, 8);
});

test('a range lists its bills by number; counts come in type order', () => {
  const bills = ['HB1001', 'SB5', 'HB1099', 'HB1000', 'HB999', 'HJR1', 'SB150'].map(id => ({id}));
  assert.deepEqual(rangeBills(bills, 'HB-1000').map(b => b.id), ['HB1000', 'HB1001', 'HB1099']);
  assert.deepEqual(rangeBills(bills, 'HB-1050'), []);
  assert.deepEqual([...rangeCounts(bills)], [['HB-900', 1], ['HB-1000', 3], ['SB-1', 1], ['SB-100', 1], ['HJR-1', 1]]);
});

test('a range address opens its view, and the static page matches it', () => {
  for (const path of ['/bills/hb/1000', '/bills/HB/1000/']) {
    const p = parseLocation(path, '');
    assert.deepEqual([p.view, p.range], ['billrange', 'HB-1000'], path);
  }
  assert.equal(parseLocation('/bills/hb/1050', '').view, 'all');  // Not a range start: the explorer, as other bad keys.
  assert.equal(buildUrl('billrange', {}, {range: 'SJR-1'}), '/bills/sjr/1');
  assert.equal(buildUrl('bills', {}), '/bills');
  assert.ok(isAppPath('/bills/hb/1000') && isAppPath('/bills'));
  const sv = parseStaticView('range:HB-1000');
  assert.deepEqual(sv, {kind: 'range', key: 'HB-1000'});
  assert.ok(staticMatches(sv, parseLocation('/bills/hb/1000', '')));
  assert.ok(!staticMatches(sv, parseLocation('/bills/hb/1100', '')));
  assert.equal(parseStaticView('range:HB-1050'), null);
  assert.ok(staticMatches(parseStaticView('page:bills'), parseLocation('/bills', '')));
  assert.equal(rangeHead('HB 1000–1099', 'House bills').title, 'HB 1000–1099: Texas House bills');
});
