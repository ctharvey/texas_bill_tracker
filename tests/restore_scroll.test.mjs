import test from 'node:test';
import assert from 'node:assert/strict';

// A fake window: scrolling clamps at the page's current bottom, frames run when the test says, input is dispatched.
function fakeWindow() {
  const w = {scrollY: 0, bottom: 0, frames: [], listeners: new Map(), now: 0};
  globalThis.window = w;
  w.scrollTo = ({top}) => { w.scrollY = Math.min(top, w.bottom); };
  globalThis.performance = {now: () => w.now};
  globalThis.requestAnimationFrame = f => w.frames.push(f);
  globalThis.addEventListener = (t, f) => w.listeners.set(t, f);
  globalThis.removeEventListener = t => w.listeners.delete(t);
  w.frame = () => { const f = w.frames.splice(0); f.forEach(x => x()); };
  return w;
}

globalThis.location ??= {pathname: '/', search: '', hash: '', href: 'https://billatlas.org/'};  // Read when the module loads.
const {restoreScroll} = await import('../src/core/location.js');

test('Back returns to the place even when the page is still growing (#18)', () => {
  const w = fakeWindow();
  w.bottom = 2390;  // not tall enough yet: the first scroll lands short
  restoreScroll(2400);
  assert.equal(w.scrollY, 2390);
  w.bottom = 5000;  // the late rows arrive
  w.now = 50; w.frame();
  assert.equal(w.scrollY, 2400);
  w.now = 2000; w.frame();
  assert.equal(w.frames.length, 0, 'stops after its time');
  assert.equal(w.listeners.size, 0);
});

test('the reader scrolling first wins: the place is not set again', () => {
  const w = fakeWindow();
  w.bottom = 2390;
  restoreScroll(2400);
  w.listeners.get('wheel')();
  w.bottom = 5000; w.scrollY = 1800;
  w.now = 50; w.frame();
  assert.equal(w.scrollY, 1800);
  assert.equal(w.listeners.size, 0);
});
