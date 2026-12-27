// A canary release as a game. No DOM here, so node can test it (site/canary.test.mjs).
// The odds come from the project's recorded rollback: of 112 frauds, both models caught 57, only the old one 26,
// only the new one 8 and neither 21 (docs/INCIDENT_POSTMORTEM.md). A sound new model splits the 34 one-sided cases evenly.
export const RECORDED = { both: 57, old: 26, new: 8, neither: 21 };
const TOTAL = 112;

/** Small seeded random source (mulberry32). */
export function random(seed) {
  let a = seed >>> 0;
  return () => { a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}
/** Who caught the next fraud: 'both', 'old', 'new' or 'neither'. */
export function fraud(r, bad) {
  const odds = bad ? RECORDED : { ...RECORDED, old: 17, new: 17 }; let x = r() * TOTAL;
  for (const [who, n] of Object.entries(odds)) if ((x -= n) < 0) return who;
  return 'neither';
}
/** One-sided exact McNemar test: how often a fair coin would favour the old model at least this much. */
export function luck(old, fresh) {
  const n = old + fresh; let term = 0.5 ** n, sum = 0;
  for (let k = 0; k <= n; k++) { if (k >= old) sum += term; term = (term * (n - k)) / (k + 1); }
  return Math.min(1, sum);
}
export const ENOUGH = 20, LIMIT = 0.01, END = 200;
/** The project's rule: at least 20 frauds seen, and luck below 1 in 100, pulls the new model back. */
export const pullBack = (seen, old, fresh) => seen >= ENOUGH && luck(old, fresh) < LIMIT;
