import { END, fraud, luck, pullBack, random } from './canary.js';

const $ = (id) => document.getElementById(id), still = matchMedia('(prefers-reduced-motion: reduce)');
let game = null, rounds = 0, right = 0, ruleRight = 0, timer = 0;
const stacks = { old: $('old'), new: $('new') };

function begin() {
  clearInterval(timer); const seed = Math.floor(Math.random() * 1e9), bad = random(seed ^ 0x5bd1e995)() < 0.5;
  game = { bad, r: random(seed), seen: 0, old: 0, new: 0, caughtOld: 0, caughtNew: 0, rule: null, done: false };
  for (const s of Object.values(stacks)) s.replaceChildren(); $('answer').hidden = true; $('stop').disabled = $('ship').disabled = false; $('go').textContent = 'Skip to a new bird'; $('bird').setAttribute('class', ''); $('state').textContent = 'The new model is working on one customer in ten.'; count();
  if ($('ship').getBoundingClientRect().bottom > innerHeight) document.querySelector('.game').scrollIntoView();
  timer = setInterval(step, still.matches ? 400 : 200);
}
function count() { $('seen').textContent = game.seen; $('n-old').textContent = game.old; $('n-new').textContent = game.new; }
/** The next fraud. The rule looks once every ten. */
function next() {
  const who = fraud(game.r, game.bad); game.seen++;
  if (who === 'old' || who === 'both') game.caughtOld++; if (who === 'new' || who === 'both') game.caughtNew++;
  if (who === 'old' || who === 'new') game[who]++;
  if (game.rule === null && game.seen % 10 === 0 && pullBack(game.seen, game.old, game.new)) game.rule = game.seen;
  return who;
}
function step() {
  const who = next(); if (stacks[who]) stacks[who].append(document.createElement('i')); count();
  if (game.seen >= END) { clearInterval(timer); $('state').textContent = 'That is all the evidence there is. Decide.'; }
}
const chance = (p) => (p >= 0.095 ? `${Math.round(p * 100)} times in 100` : p >= 0.0095 ? `about ${Math.max(1, Math.round(p * 100))} in 100 times` : `about 1 time in ${Math.round(1 / p).toLocaleString('en-US')}`);
function decide(choice) {
  if (!game || game.done) return; clearInterval(timer); game.done = true; const at = game.seen, odds = luck(game.old, game.new), had = [game.old, game.new];
  while (game.seen < END) next();
  const good = (choice === 'stop') === game.bad, rule = (game.rule !== null) === game.bad; rounds++; right += good; ruleRight += rule;
  $('bird').setAttribute('class', game.bad ? 'ill' : 'well'); $('stop').disabled = $('ship').disabled = true; $('go').textContent = 'Next bird'; $('answer').hidden = false;
  $('state').textContent = '';
  $('verdict').textContent = game.bad ? (good ? 'Right. This one was bad.' : 'You shipped the bad one.') : good ? 'Right. This one was fine.' : 'It was fine. You pulled a good one.';
  const small = had[0] + had[1] < 6;
  $('why').textContent = `You decided after ${at} fraud${at === 1 ? '' : 's'}. ${small ? 'That was hardly any evidence.' : had[0] > had[1] ? `Luck alone would make the new model look that bad ${chance(odds)}.` : 'The new model wasn’t behind at that point.'}`;
  $('rule').textContent = game.rule ? `The rule pulled it back after ${game.rule}${game.bad ? '.' : ', and it was wrong this time.'}` : `The rule watched all ${END} and let it through${game.bad ? '. It was wrong this time.' : '.'}`;
  $('score').textContent = `You: ${right} of ${rounds}. The rule: ${ruleRight} of ${rounds}.`;
}
$('go').addEventListener('click', begin); $('stop').addEventListener('click', () => decide('stop')); $('ship').addEventListener('click', () => decide('ship'));
document.addEventListener('visibilitychange', () => { if (!game || game.done) return; clearInterval(timer); if (!document.hidden && game.seen < END) timer = setInterval(step, still.matches ? 400 : 200); });
