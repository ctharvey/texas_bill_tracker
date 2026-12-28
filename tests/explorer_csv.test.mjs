import test from 'node:test';
import assert from 'node:assert/strict';
import {parseCsv} from '../src/features/explorer/csv.js';

test('parseCsv reads quoted fields with commas, doubled quotes and line breaks', () => {
  const [row] = parseCsv('id,title\nHB1,"Water, wells and ""rights""\nsecond line"\n');
  assert.equal(row.id, 'HB1');
  assert.equal(row.title, 'Water, wells and "rights"\nsecond line');
});

test('parseCsv handles CRLF line ends and a last row with no line end', () => {
  const rows = parseCsv('id,title\r\nHB1,One\r\nHB2,Two');
  assert.deepEqual(rows.map(r => [r.id, r.title]), [['HB1', 'One'], ['HB2', 'Two']]);
});

test('parseCsv strips the byte-order mark and normalizes header case and spacing', () => {
  const [row] = parseCsv('\uFEFF ID , Title \nHB1,One\n');
  assert.equal(row.id, 'HB1');
  assert.equal(row.title, 'One');
});

test('parseCsv skips blank rows', () => {
  const rows = parseCsv('id,title\nHB1,One\n\n,\nHB2,Two\n');
  assert.deepEqual(rows.map(r => r.id), ['HB1', 'HB2']);
});

test('parseCsv removes the apostrophe the export adds before formula-like cells', () => {
  const [row] = parseCsv("id,title,author\nHB1,'=SUM(A1),'-Smith\n");
  assert.equal(row.title, '=SUM(A1)');
  assert.equal(row.author, '-Smith');
});

test('parseCsv keeps an apostrophe that does not guard a formula', () => {
  const [row] = parseCsv("id,title\nHB1,'Tis the season\n");
  assert.equal(row.title, "'Tis the season");
});

test('parseCsv splits pipe lists and trims empty entries', () => {
  const [row] = parseCsv('id,policy_areas,impacts\nHB1, Health | |Tax ,a|b\n');
  assert.deepEqual(row.topics, ['Health', 'Tax']);
  assert.deepEqual(row.impacts, ['a', 'b']);
});

test('parseCsv falls back to a topics column when policy_areas is missing', () => {
  const [row] = parseCsv('id,topics\nHB1,Water|Energy\n');
  assert.deepEqual(row.topics, ['Water', 'Energy']);
});

test('parseCsv maps agency names and ids to agency ids, keeping unknown ones as written', () => {
  const [row] = parseCsv('id,agencies\nHB1,texas department of agriculture|ATTORNEY-GENERAL|Unknown Board\n');
  assert.deepEqual(row.agencies, ['ag', 'attorney-general', 'Unknown Board']);
});

test('parseCsv sets missing or empty optional people lists to null', () => {
  const [row] = parseCsv('id,coauthors,sponsors\nHB1,,Smith|Jones\n');
  assert.equal(row.coauthors, null);
  assert.equal(row.sponsors, 'Smith|Jones');
  assert.equal(row.cosponsors, null);
});

test('parseCsv gives empty lists when list columns are absent', () => {
  const [row] = parseCsv('id\nHB1\n');
  assert.deepEqual(row.topics, []);
  assert.deepEqual(row.agencies, []);
  assert.deepEqual(row.impacts, []);
});

test('parseCsv returns no rows for empty input', () => {
  assert.deepEqual(parseCsv(''), []);
});
