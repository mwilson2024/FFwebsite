const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require.resolve('../src/weekly_projections/web/static/score-refresh.js'), 'utf8');

function setup() {
  let now = 1000000, dialog = false, seq = 0, calls = 0;
  const timers = new Map(), events = {}, button = {addEventListener(key, fn) { events[key] = fn; }};
  const status = {}, window = {
    setTimeout(fn, delay) { timers.set(++seq, {fn, at:now + delay}); return seq; }
  };
  const document = {hidden:false, querySelector:() => dialog, addEventListener:button.addEventListener};
  class Clock extends Date { static now() { return now; } }
  vm.runInNewContext(source, {document, window, Date:Clock, clearTimeout:id => timers.delete(id)});
  const results = [];
  const refresh = window.createScoreRefresh(async () => {
    calls++;
    return {rows:await results.shift()};
  }, button, status);
  return {
    results, refresh, status, events, document, button, calls:() => calls, timers,
    setDialog(value) { dialog = value; },
    async advance(ms) {
      now += ms;
      for (const [id, timer] of [...timers]) {
        if (timer.at <= now) { timers.delete(id); await timer.fn(); }
      }
    },
  };
}

const live = {refresh_active:true};
const idle = {refresh_active:false, next_kickoff:null};

test('one timer for multiple leagues updates every minute and stops after finals', async () => {
  const h = setup();
  h.results.push([idle, live, live], [live], [idle]);
  await h.refresh.run();
  assert.match(h.status.textContent, /every minute/);
  assert.equal(h.timers.size, 1);
  await h.advance(59999);
  assert.equal(h.calls(), 1);
  await h.advance(1);
  assert.equal(h.calls(), 2);
  await h.advance(60000);
  assert.equal(h.calls(), 3);
  assert.equal(h.timers.size, 0);
  await h.advance(86400000);
  assert.equal(h.calls(), 3);
});

test('wakes once after earliest kickoff and avoids polling historical weeks', async () => {
  const h = setup();
  const next = {next_kickoff:1100};
  h.refresh.schedule([{next_kickoff:2000}, next]);
  h.results.push([next], [idle]);
  await h.advance(99000);
  assert.equal(h.calls(), 0);
  await h.advance(32000);
  assert.equal(h.calls(), 1);
  assert.equal(h.timers.size, 0);
  await h.events.click();
  assert.equal(h.calls(), 2);
  assert.equal(h.timers.size, 0);
});

test('hidden tab and dialog suspend requests and resume an overdue update once', async () => {
  const h = setup();
  h.results.push([live], [idle]);
  h.refresh.schedule([live]);
  h.document.hidden = true;
  h.events.visibilitychange();
  await h.advance(61000);
  assert.equal(h.calls(), 0);
  h.document.hidden = false;
  await h.events.visibilitychange();
  assert.equal(h.calls(), 1);
  h.setDialog(true);
  await h.advance(61000);
  assert.equal(h.calls(), 1);
  h.setDialog(false);
  await h.events.close();
  assert.equal(h.calls(), 2);
});

test('manual refresh cannot overlap a live pass or leave an extra timer', async () => {
  const h = setup();
  let finish;
  h.results.push(new Promise(resolve => { finish = resolve; }));
  h.refresh.schedule([live]);
  const pass = h.events.click();
  await h.advance(61000);
  await h.events.click();
  assert.equal(h.calls(), 1);
  assert.equal(h.button.disabled, true);
  finish([live]);
  await pass;
  assert.equal(h.timers.size, 1);
  assert.equal(h.button.disabled, false);
});
