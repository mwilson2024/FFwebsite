const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../src/weekly_projections/web/static/service-worker.js'), 'utf8');
const origin = 'https://hq.example';
async function click(url, openTabs) {
  const listeners = {};
  const actions = [];
  const self = {
    location: {origin},
    addEventListener: (key, handler) => { listeners[key] = handler; }
  };
  const clients = {
    matchAll: async () => openTabs.map(page => ({
      url: origin + page,
      focus: () => actions.push(['focus', page])
    })),
    openWindow: dest => actions.push(['open', dest])
  };
  vm.runInNewContext(script, {self, clients, URL});
  let done;
  listeners.notificationclick({
    notification:{data:{url}, close(){}},
    waitUntil: promise => { done = promise; }
  });
  await done;
  return actions;
}

test('notification taps preserve lineup drafts, focus only exact matches and stay local', async () => {
  const draft = '/lineup?league=one&week=14';
  const alert = '/insights?league=one';
  assert.deepEqual(await click(alert, [draft]), [['open', origin + alert]]);
  assert.deepEqual(await click(alert, [draft, alert]), [['focus', alert]]);
  for (const unsafe of ['//outside.example', '/\\outside.example', 'https://outside.example']) {
    assert.deepEqual(await click(unsafe, [draft]), [['open', origin + '/dashboard']]);
  }
});
