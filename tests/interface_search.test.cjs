const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require.resolve('../src/weekly_projections/web/static/interface.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));

function setup() {
  const listeners = {}, timers = new Map(), calls = [];
  let timerId = 0;
  const options = {items: [], replaceChildren(){this.items=[];}, append(option){this.items.push(option);}};
  const status = {textContent:''};
  const input = {value:'', closest:()=>({querySelector:()=>({value:'league'})}), addEventListener:(event, callback)=>{listeners[event]=callback;}};
  const document = {
    querySelector:selector=>({'#global-player-search':input,'[data-player-search-options]':options,'#global-player-search-status':status}[selector] || null),
    querySelectorAll:()=>[], addEventListener:()=>{}, createElement:()=>({}),
  };
  const window = {setTimeout:(callback,delay)=>{timers.set(++timerId,{callback,delay});return timerId;},clearTimeout:id=>timers.delete(id)};
  const fetch = (url,config) => new Promise((resolve,reject)=>calls.push({url,config,resolve:payload=>resolve({ok:true,json:async()=>payload}),reject}));
  vm.runInNewContext(source, {document,window,fetch,AbortController,URLSearchParams});
  return {input,options,status,calls,listeners,timers,
    type(value){input.value=value;listeners.input();},
    debounce(){for(const [id,timer] of timers)if(timer.delay===160){timers.delete(id);timer.callback();}},
  };
}

test('autocomplete ignores stale responses, aborts old requests, and reuses the current suggestions',async()=>{
  const h=setup();h.type('al');h.debounce();assert.equal(h.calls.length,1);
  h.type('alle');assert.equal(h.calls[0].config.signal.aborted,true);h.debounce();
  h.calls[1].resolve({suggestions:[{name:'Allen, Josh',position:'QB',team:'BUF'}]});await tick();
  h.calls[0].resolve({suggestions:[{name:'Old result'}]});await tick();
  assert.deepEqual(h.options.items.map(x=>x.value),['Allen, Josh']);
  assert.equal(h.status.textContent,'1 player suggestions available.');
  h.listeners.focus();assert.equal(h.calls.length,2);
  h.type('a');h.debounce();assert.equal(h.calls.length,2);assert.equal(h.options.items.length,0);
  assert.equal(h.timers.size,0);
});

test('autocomplete bounds its request time and keeps ordinary search available on failure',async()=>{
  const h=setup();h.type('gib');h.debounce();
  const timeout=[...h.timers.values()].find(timer=>timer.delay===8000);assert.ok(timeout);
  timeout.callback();assert.equal(h.calls[0].config.signal.aborted,true);
  h.calls[0].reject(Object.assign(new Error('aborted'),{name:'AbortError'}));await tick();
  assert.match(h.status.textContent,/Use Search/);assert.equal(h.options.items.length,0);
  h.listeners.focus();assert.equal(h.calls.length,2);
  h.calls[1].resolve({suggestions:[]});await tick();assert.match(h.status.textContent,/No suggestions/);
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
