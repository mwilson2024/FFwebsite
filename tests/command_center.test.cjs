const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../src/weekly_projections/web/static/command-center.js'), 'utf8');

// Exercise the real board script with only the DOM operations used by a league card.
class Element {
  dataset = {};
  style = {};
  classList = {add() {}, remove() {}};
  children = [];
  textContent = '';
  append(...children) {
    for (const child of children) {
      if (typeof child !== 'string') child.parent = this;
      this.children.push(child);
    }
  }
  remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
  replaceWith(child) { this.remove(); this.parent.append(child); }
  addEventListener(name, fn) { this[name] = fn; }
  setAttribute(name, value) { this[name] = value; }
  querySelector(selector) {
    for (const child of this.children) {
      if (typeof child === 'string') continue;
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
  priority:'Ready', links:{}, local_reviews:0, watchlist_count:0, playing:0, left:1, final:0
};
const empty = {league_id:'a', reports:{waivers:checked, trades:checked},
  waiver_claims:0, incoming_trades:0, outgoing_trades:0};
async function board(core, queue) {
  const card = new Element(), state = new Element(), skeleton = new Element();
  state.className = 'load-state'; skeleton.className = 'command-skeleton';
  card.dataset.commandLeague = 'a'; card.append(state, skeleton);
  const metrics = {}, calls = [];
  const document = {
    createTextNode: String, createElement: () => new Element(),
    querySelectorAll: s => s === '[data-command-league]' ? [card] : [],
    querySelector: s => s.startsWith('#') ? (metrics[s] ??= new Element()) : null,
  };
  const fetch = async url => {
    calls.push(url);
    const payload = {
      '/api/command-center':{leagues:[core]}, '/api/command-center/injuries':{leagues:[]},
      '/api/command-center/queues':{leagues:[queue]}, '/api/command-center/a':league,
      '/api/command-center/a/queue':empty,
    }[url];
    return {ok:Boolean(payload), json:async()=>payload};
  };
  vm.runInNewContext(source, {document, fetch, AbortSignal});
  await new Promise(resolve => setImmediate(resolve));
  return {card, calls, pending:metrics['#command-pending-count'], live:metrics['#command-live-count']};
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
