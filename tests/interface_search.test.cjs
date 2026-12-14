const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../src/weekly_projections/web/static/interface.js'), 'utf8');

function header() {
  let change, destination, submitted = 0;
  const select = {add(){}, addEventListener(event, fn){if (event === 'change') change = fn;}};
  const button = {};
  const picker = {querySelector: key => key === 'select' ? select : button,
    reset(){select.value = '12345';}, requestSubmit(){submitted++;}};
  const document = {
    querySelector: key => ({'.header-league-picker':picker, '.all-leagues-link':{href:'/command-center?league=12345'}}[key] || null),
    querySelectorAll: () => [], addEventListener(){}
  };
  const window = {location:{assign(url){destination = url;}}};
  vm.runInNewContext(source, {document, window, Option:class {}});
  return {button, select, choose(value){select.value = value; change();return {destination, submitted};}};
}

test('compact header changes league without a search form or extra tap', () => {
  const h = header();
  assert.equal(h.button.hidden, true);
  assert.equal(h.choose('22222').submitted, 1);
});

test('all leagues shortcut opens the command center without submitting a league id', () => {
  const h = header();
  assert.deepEqual(h.choose('__all__'), {destination:'/command-center?league=12345', submitted:0});
  assert.equal(h.select.value, '12345');
});

test('roster shortcuts open the chosen manager even when the fragment has not changed',()=>{
  let focused=0;
  const listeners={}, windowListeners={};
  const summary={focus:()=>{focused++;}};
  const target={open:false,matches:selector=>selector==='details.team-roster-card',querySelector:()=>summary};
  const link={hash:'#roster-0002',addEventListener:(event,callback)=>{listeners[event]=callback;}};
  const document={querySelector:()=>null,querySelectorAll:selector=>selector.startsWith('.manager-jump-list')?[link]:[],
    getElementById:id=>id==='roster-0002'?target:null,addEventListener:()=>{}};
  const window={location:{hash:'#roster-0002'},addEventListener:(event,callback)=>{windowListeners[event]=callback;}};
  vm.runInNewContext(source,{document,window});
  assert.equal(target.open,true);assert.equal(focused,0);
  target.open=false;listeners.click();assert.equal(target.open,true);assert.equal(focused,1);
  target.open=false;windowListeners.hashchange();assert.equal(target.open,true);assert.equal(focused,2);
  window.location.hash='#unknown';target.open=false;windowListeners.hashchange();assert.equal(target.open,false);
});
