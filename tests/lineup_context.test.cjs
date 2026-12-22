const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../src/weekly_projections/web/static/lineup-context.js'), 'utf8');

for (const view of ['classic', 'studio']) {
  test(`${view} applies late stats by player ID without overwriting lineup edits`, async () => {
    const studio = view === 'studio';
    const labels = [];
    const fields = {
      '[data-median]': {}, '[data-ytd]': {}, '[data-avg]': {},
      [studio ? '.studio-matchup-column' : '.roster-game']: {append: node => labels.push(node.textContent)},
      '.editor-player-projection': {append: node => labels.push(node.textContent)},
    };
    const row = {dataset:{playerId:'42',projection:'14.6'}, querySelector: key => fields[key]};
    const form = {
      id: studio ? 'studio-form' : 'lineup-form',
      elements:{league_id:{value:'12345'},week:{value:'10'}},
      querySelectorAll: () => [row], querySelector: () => null,
    };
    const document = {querySelector: () => form, createElement: () => ({classList:{add(){}}})};
    const window = {};
    let finish, url;
    const fetch = value => {url = value; return new Promise(resolve => {finish = resolve;});};
    vm.runInNewContext(script, {window, document, fetch, URLSearchParams, AbortSignal});
    assert.equal(url, `/api/lineup-context?league=12345&week=10&view=${view}`);
    row.hidden = true; // user moved this player into the starting lineup while stats loaded
    const stats = {median:0, ytd:80, avg:10, espn:3, ml:8.2,
      strength:{label:'Tough', tone:'tough', rank:28, teams:32, points_allowed:5}};
    finish({ok:true,json:async()=>({players:{42:stats},median_window:5})});
    await window.lineupContextReady;
    assert.equal(row.hidden, true);
    assert.equal(row.dataset.projection, '14.6');
    assert.equal(fields['[data-median]'].textContent, studio ? '0.0' : 'MED5 0.0');
    assert.match(labels[0], /Tough/);
    if (!studio) {
      assert.equal(fields['[data-ytd]'].textContent, 'YTD 80.0');
      assert.equal(fields['[data-avg]'].textContent, 'AVG 10.0');
      assert.equal(labels[1], 'ESPN #3.0 · ML 8.2');
    }
  });
}
