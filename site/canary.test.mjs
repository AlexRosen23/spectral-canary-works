import assert from 'node:assert/strict';
import test from 'node:test';
import { END, fraud, luck, pullBack, random, RECORDED } from './src/canary.js';
test('the recorded counts add up to 112, with 65 and 83 caught', () => { const { both, old, neither } = RECORDED; assert.equal(both + old + RECORDED.new + neither, 112); assert.equal(both + RECORDED.new, 65); assert.equal(both + old, 83); });
test('the test gives the recorded p-value', () => assert.ok(Math.abs(luck(26, 8) - 0.001468) < 1e-6, `${luck(26, 8)}`));
test('no evidence is no evidence', () => { assert.equal(luck(0, 0), 1); assert.ok(Math.abs(luck(1, 0) - 0.5) < 1e-12); assert.ok(!pullBack(10, 10, 0)); });
const play = (bad, seed) => { const r = random(seed); let old = 0, fresh = 0; for (let n = 1; n <= END; n++) { const w = fraud(r, bad); old += w === 'old'; fresh += w === 'new'; if (n % 10 === 0 && pullBack(n, old, fresh)) return n; } return null; };
test('the rule nearly always catches the bad model, and seldom blames a sound one', () => {
  let caught = 0, blamed = 0; for (let i = 0; i < 1000; i++) { caught += play(true, i + 1) !== null; blamed += play(false, i + 5001) !== null; }
  console.log({ caught, blamed }); assert.ok(caught > 900, `${caught}`); assert.ok(blamed < 80, `${blamed}`);
});
