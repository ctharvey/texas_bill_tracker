// District pages (#39): addresses, the route pattern, and the page the app draws from the roster and district tables.
import test from 'node:test';
import assert from 'node:assert/strict';
import {parseDistrict, districtKey, districtPath, districtLabel, DISTRICT_MATCH, DISTRICT_COUNT} from '../src/core/districts.js';
import {parseLocation, buildUrl} from '../src/prefs.js';
import {routeForView} from '../src/core/routes.js';
import {state} from '../src/core/state.js';
import {districtCounties, districtMembers, districtMarkup, districtsMarkup} from '../src/features/district/view.js';

test('district keys name only real districts', () => {
  assert.deepEqual(parseDistrict('house-6'), ['house', 6]);
  assert.deepEqual(parseDistrict('house-150'), ['house', 150]);
  assert.deepEqual(parseDistrict('senate-31'), ['senate', 31]);
  for (const bad of ['house-151', 'senate-32', 'house-0', 'house-06', 'House-6', 'assembly-1', '', null]) assert.equal(parseDistrict(bad), null, bad);
  assert.equal(districtKey('senate', '18'), 'senate-18');
  assert.equal(districtLabel('house', 6), 'Texas House District 6');
});

test('the route pattern matches exactly the districts that exist', () => {
  const re = new RegExp(DISTRICT_MATCH);
  assert.equal(routeForView('district').match, DISTRICT_MATCH);
  for (const [chamber, count] of Object.entries(DISTRICT_COUNT)) {
    for (let n = 1; n <= count; n++) assert.ok(re.test(districtPath(chamber, n)), `${chamber} ${n}`);
    assert.ok(!re.test(`/district/${chamber}/${count + 1}`));
  }
});

test('a district address round-trips; one that names no district is the not-found district view', () => {
  const p = parseLocation('/district/House/6/', '');
  assert.equal(p.view, 'district');
  assert.equal(p.district, 'house-6');
  assert.equal(buildUrl('district', {}, {district: 'house-6'}), '/district/house/6');
  assert.equal(buildUrl('districts', {}, {}), '/districts');
  assert.equal(parseLocation('/districts', '').view, 'districts');
  const none = parseLocation('/district/senate/32', '');
  assert.equal(none.view, 'district');
  assert.equal(none.district, null);
});

test('the district page lists its member, its counties largest first, and links each county', () => {
  const tables = {format: 'texas-bill-districts-v1', counties: {},
    districts: {house: {'6': {counties: {Smith: 0.4, Gregg: 1.0, Rusk: 1.0}}}, senate: {}}};
  assert.deepEqual(districtCounties(tables, 'house', 6), [['Gregg', 1], ['Rusk', 1], ['Smith', 0.4]]);
  assert.deepEqual(districtCounties(tables, 'senate', 1), []);
  const saved = {roster: state.roster, geoTables: state.geoTables, districtKey: state.districtKey, bills: state.bills};
  try {
    state.roster = {members: {'house|Doe': {chamber: 'house', code: 'A1001', full_name: 'Jane Doe', display_name: 'Doe', district: '6', party: 'Republican'},
      'house|Old': {chamber: 'house', display_name: 'Old', district: '6'}}};
    state.geoTables = tables;
    state.bills = [];
    assert.deepEqual(districtMembers('house', 6).map(m => m.code), ['A1001'], 'members without a code are left out');
    state.districtKey = 'house-6';
    const html = districtMarkup();
    assert.match(html, /Texas House District 6/);
    assert.match(html, /href="\/member\/A1001[^"]*">Rep\. Jane Doe</);
    assert.match(html, /href="\/county\/smith">Smith County<\/a> <small>\(part: 40% of the county\)<\/small>/);
    assert.match(html, /No bills by this member in this snapshot yet/);
    state.districtKey = 'house-151';
    assert.match(districtMarkup(), /data-not-found/);
    const index = districtsMarkup();
    assert.equal((index.match(/href="\/district\/house\//g) || []).length, 150);
    assert.equal((index.match(/href="\/district\/senate\//g) || []).length, 31);
    assert.match(index, /href="\/district\/house\/6">District 6<\/a>: Jane Doe/);
  } finally {
    Object.assign(state, saved);
  }
});
