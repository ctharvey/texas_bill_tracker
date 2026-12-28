import test from 'node:test';
import assert from 'node:assert/strict';
import {viewPages} from '../scripts/build_agent.mjs';

// The Today page as the data run draws it at noon in Austin on `day`, with one bill whose last action was on `acted`.
function todayPage(day, acted = day) {
  const bills = [{id: 'HB1', number: 'HB 1', title: 'A test', caption: 'Relating to a test.', author: 'Smith',
    chamber: 'House', topics: [], agencies: [], last_action: 'Filed', last_action_date: acted, actions: []}];
  return viewPages({bills, snapshot: {generated_at: `${day}T18:00:00Z`}}).find(p => p.view === 'today').html;
}

test('the "convenes in January" note shows only before the session convenes', () => {
  assert.match(todayPage('2027-01-11'), /convenes in January 2027/);
  for (const day of ['2027-01-12', '2027-01-13', '2027-06-15']) {
    assert.doesNotMatch(todayPage(day), /today-note/, `${day}: nothing to say, no empty box`);
    const quiet = todayPage(day, '2027-01-08');  // No action that day: the box stays, without the note.
    assert.match(quiet, /No recorded activity today/, day);
    assert.doesNotMatch(quiet, /convenes in January 2027/, day);
  }
});
