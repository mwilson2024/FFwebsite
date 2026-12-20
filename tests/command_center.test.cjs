const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const scheduler = fs.readFileSync(require.resolve('../src/weekly_projections/web/static/score-refresh.js'), 'utf8');
const source = fs.readFileSync(require.resolve('../src/weekly_projections/web/static/command-center.js'), 'utf8');

// Exercise the real board script with only the DOM operations used by a league card.
class Element {
  dataset = {};
  style = {};
  classList = {add() {}, remove() {}, toggle() {}};
  children = [];
  textContent = '';
  append(...children) {
    for (const child of children) {
      if (typeof child !== 'string') child.parent = this;
      this.children.push(child);
    }
  }
  after(child) { this.parent.append(child); }
  remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
  replaceWith(child) { this.remove(); this.parent.append(child); }
  addEventListener(name, fn) { this[name] = fn; }
  setAttribute(name, value) { this[name] = value; }
  querySelector(selector) {
    for (const child of this.children) {
      if (typeof child === 'string') continue;
      if (selector === '[data-live-starters]' && 'liveStarters' in child.dataset) return child;
      if (selector === '[data-command-queue]' && 'commandQueue' in child.dataset) return child;
      if (selector.split(', ').some(s => child.className?.split(' ').includes(s.slice(1)))) return child;
      const hit = child.querySelector(selector);
      if (hit) return hit;
    }
    return null;
  }
  get copy() { return this.textContent + this.children.map(c => c.copy ?? c).join(' '); }
}

const checked = {state:'checked', checked_at:1000};
const league = {
  league_id:'a', reports:{scores:checked, lineup:checked, injuries:checked},
  lineup:{projected_gain:0, starters:1, required:1, changes:0}, alerts:[],
  name:'First', team:'Home', opponent:'Away', week:2, game_state:'Scheduled',
  priority:'Ready', priority_rank:1, links:{}, local_reviews:0, watchlist_count:0, playing:0, left:1, final:0
};
const empty = {league_id:'a', reports:{waivers:checked, trades:checked},
  waiver_claims:0, incoming_trades:0, outgoing_trades:0};
async function board(core, queue, scores) {
  const card = new Element(), state = new Element(), skeleton = new Element();
  state.className = 'load-state'; skeleton.className = 'command-skeleton';
  card.dataset.commandLeague = 'a'; card.append(state, skeleton);
  const metrics = {}, calls = [];
  const document = {
    addEventListener() {}, createTextNode: String, createElement: () => new Element(),
    querySelectorAll: s => s === '[data-command-league]' ? [card] : [],
    querySelector: s => s.startsWith('#') ? (metrics[s] ??= new Element()) : null,
  };
  const fetch = async url => {
    calls.push(url);
    const payload = {
      '/api/command-center':{leagues:[core]}, '/api/command-center/injuries':{leagues:[]},
      '/api/command-center/queues':{leagues:[queue]}, '/api/command-center/a':league,
      '/api/command-center/a/queue':empty,
      '/api/command-center/a/scores?week=2':scores,
    }[url];
    return {ok:Boolean(payload), json:async()=>payload};
  };
  const window = {setTimeout(fn) { window.tick = fn; return 1; }};
  vm.runInNewContext(scheduler + source, {window, document, fetch, AbortSignal, clearTimeout() {} });
  await new Promise(resolve => setImmediate(resolve));
  return {card, calls, refresh:metrics['#command-score-refresh'], pending:metrics['#command-pending-count'], live:metrics['#command-live-count']};
}

test('unavailable waivers preserve the trade subtotal and allow one league retry', async () => {
  const {card, pending, calls} = await board(league, {...empty, incoming_trades:2, waiver_claims:null,
    reports:{waivers:{state:'unavailable'}, trades:checked}});
  assert.equal(pending.textContent, '2+');
  assert.match(card.copy, /2 trades to answer/);
  assert.doesNotMatch(card.copy, /null waiver|0 waiver/);
  await card.querySelector('.secondary').click();
  assert.equal(calls.at(-1), '/api/command-center/a/queue');
  assert.equal(pending.textContent, '0');
  assert.doesNotMatch(card.copy, /2 trades to answer|Retry queue/);
});

test('retrying a missing league keeps its previously loaded waiver queue', async () => {
  const {card, pending, live, calls} = await board({league_id:'a', error:'Offline'}, {...empty, waiver_claims:1});
  assert.equal(live.textContent, '—');
  assert.equal(pending.textContent, '1');
  await card.querySelector('.secondary').click();
  assert.equal(calls.at(-1), '/api/command-center/a');
  assert.equal(live.textContent, '0');
  assert.match(card.copy, /1 waiver claim/);
});

test('an old empty queue is never presented as a confirmed zero', async () => {
  const {card, pending} = await board(league, {...empty,
    reports:{waivers:{state:'cached', stale:true}, trades:checked}});
  assert.equal(pending.textContent, '—');
  assert.match(card.copy, /older cached data/);
  assert.doesNotMatch(card.copy, /0 waiver/);
});

test('score checks update totals and live status without reloading other reports', async () => {
  const {card, calls, refresh, pending, live} = await board({...league}, {...empty, waiver_claims:1}, {
    league_id:'a', week:2, reports:{scores:checked}, score:31.5, opponent_score:14,
    game_state:'Live', refresh_active:true, win_probability:63, playing:1, left:0, final:0,
    live_teams:[{name:'Home', players:[], score:31.5}, {name:'Away', players:[], score:14}],
  });
  const initial = calls.length;
  await refresh.click();
  assert.deepEqual(calls.slice(initial), ['/api/command-center/a/scores?week=2']);
  assert.equal(live.textContent, '1');
  assert.equal(pending.textContent, '1');
  assert.match(card.copy, /1 waiver claim/);
  assert.match(card.copy, /31.50/);
  assert.match(card.copy, /63.00% estimated win/);
  assert.match(card.copy, /Live starters and points/);
});
