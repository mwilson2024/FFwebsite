const test = require('node:test');
const assert = require('node:assert/strict');
const {Draft} = require('../src/weekly_projections/web/static/lineup-studio-state.js');
const player = (id, position, projection, current=false, extra={}) => ({id, position, projection, current, ...extra});
const specs = [{label:'RB',positions:['RB']},{label:'FLEX',positions:['RB','WR','TE']}];

test('WR replaces an out RB through FLEX while every other starter stays selected',()=>{
  const d = new Draft([player('out','RB',5,true),player('flex-rb','RB',12,true),player('bench-wr','WR',18)],specs);
  assert.equal(d.replace(0,'bench-wr'),true);
  assert.deepEqual([...d.selected].sort(),['bench-wr','flex-rb']);
  assert.equal(d.assignment.get(0),'flex-rb'); assert.equal(d.assignment.get(1),'bench-wr');
  assert.equal(d.total(),30); assert.equal(d.changes,1); assert.equal(d.valid,true);
});
test('locked starters, locked bench and reserves cannot change membership',()=>{
  const d = new Draft([player('locked','RB',12,true,{fixed:true,locked:true}),player('starter','WR',10,true),
    player('locked-bench','WR',30,false,{fixed:true,locked:true}),player('ir','WR',40,false,{fixed:true}),player('bench','WR',15)],specs);
  assert.equal(d.replace(0,'bench'),false); assert.equal(d.replace(1,'locked-bench'),false);
  assert.equal(d.replace(1,'ir'),false); assert.equal(d.bench('locked'),false);
  assert.equal(d.apply(['starter','bench']),false); assert.equal(d.replace(1,'bench'),true);
  assert.equal(d.selected.has('locked'),true);
});
test('league group caps are checked in addition to legal slot matching',()=>{
  const d = new Draft([player('rb','RB',10,true),player('wr','WR',10,true),player('rb2','RB',30)],specs,
    [{positions:['RB'],minimum:1,maximum:1},{positions:['WR','TE'],minimum:1,maximum:1}]);
  assert.equal(d.replace(1,'rb2'),false); assert.equal(d.valid,true);
});
test('empty slots remain represented and an incomplete draft cannot be reviewed',()=>{
  const d = new Draft([player('rb','RB',10,true),player('wr','WR',12)],specs);
  assert.equal(d.assignment.size,1); assert.equal(d.valid,false);
  assert.equal(d.replace(1,'wr'),true); assert.equal(d.valid,true);
  assert.equal(d.bench('rb'),true); assert.equal(d.assignment.size,1); assert.equal(d.valid,false);
  d.reset(); assert.deepEqual([...d.selected],['rb']); assert.equal(d.changes,0);
});
test('missing projections stay unavailable and genuine zero/negative points are retained',()=>{
  const d = new Draft([player('rb','RB',null,true),player('wr','WR',0,true),player('other','RB',-2)],specs);
  assert.equal(d.total(),null); assert.equal(d.replace(0,'other'),true); assert.equal(d.total(),-2);
});
test('unknown locked saved status fails closed',()=>{
  const d = new Draft([player('rb','RB',10,true,{fixed:true,locked:true}),player('wr','WR',12)],specs,[],false);
  assert.equal(d.lockUnknown,true); assert.equal(d.valid,false); assert.equal(d.replace(1,'wr'),false);
});
test('K, DST and D/ST aliases fit league slots',()=>{
  const d = new Draft([player('k','K',8,true),player('def','D/ST',10,true)],
    [{label:'PK',positions:['PK']},{label:'DEF',positions:['DST']}]);
  assert.equal(d.valid,true);
});
test('invalid best-lineup selections are rejected and all locked membership is preserved',()=>{
  const d = new Draft([player('rb','RB',10,true),player('wr','WR',10,true),player('wr2','WR',20)],specs);
  assert.equal(d.apply(['wr','wr2']),false); assert.equal(d.apply(['rb','wr2']),true);
  assert.equal(d.total(),30); d.reset(); assert.equal(d.total(),20);
});

test('position pickers keep QB, defense and TE specific while preserving skill-position FLEX swaps',()=>{
  const d = new Draft([player('rb','RB',10,true),player('flex','RB',12,true),player('wr','WR',15),player('te','TE',11),
    player('qb','QB',20,true),player('qb2','QB',25),player('def','Def',7,true),player('def2','DST',8)],
    [...specs,{label:'QB',positions:['QB']},{label:'DEF',positions:['DEF']}]);
  assert.ok(d.choice(0,'wr')); assert.ok(d.choice(0,'te'));
  assert.equal(d.choice(2,'wr'),null); assert.ok(d.choice(2,'qb2'));
  assert.equal(d.choice(3,'qb2'),null); assert.ok(d.choice(3,'def2'));
  const t = new Draft([player('te','TE',10,true),player('rb','RB',10,true),player('te2','TE',15),player('wr','WR',18)],
    [{label:'TE',positions:['TE']},{label:'FLEX',positions:['RB','WR','TE']}]);
  assert.ok(t.choice(0,'te2')); assert.equal(t.choice(0,'wr'),null);
});

test('preferred rows fit every legal combination, keep all starters and allow honest relabeling',()=>{
  const preferred = [{label:'QB',positions:['QB']},{label:'RB',positions:['RB']},
    {label:'RB',positions:['RB','WR','TE'],preferred_position:'RB'},
    ...Array.from({length:2},()=>({label:'WR',positions:['RB','WR','TE'],preferred_position:'WR'})),
    ...Array.from({length:2},()=>({label:'FLEX',positions:['RB','WR','TE']})),{label:'DEF',positions:['DEF']}];
  for(let rb=1;rb<=4;rb++)for(let wr=0;wr<=5;wr++){
    const te=6-rb-wr;if(te<0||te>3)continue;
    const positions=['QB',...Array(rb).fill('RB'),...Array(wr).fill('WR'),...Array(te).fill('TE'),'DEF'];
    const d = new Draft(positions.map((pos,i)=>player(String(i),pos,10,true)),preferred,
      [{positions:['RB'],minimum:1,maximum:4},{positions:['WR'],minimum:0,maximum:5},{positions:['TE'],minimum:0,maximum:3}]);
    assert.equal(d.valid,true,positions.join(','));
    assert.equal(new Set(d.assignment.values()).size,8);
    if(rb===2&&wr===2)assert.deepEqual(preferred.map((_,i)=>d.slotLabel(i)),['QB','RB','RB','WR','WR','FLEX','FLEX','DEF']);
  }
  const d = new Draft([player('qb','QB',20,true),player('rb','RB',10,true),player('wr','WR',15)],preferred);
  assert.equal(d.slotLabel(2),'RB');assert.ok(d.choice(2,'wr'));assert.equal(d.replace(2,'wr'),true);
  assert.equal(d.selected.has('rb'),true);assert.equal(d.assignment.get(3),'wr');
});

test('one press uses the first eligible opening in display order before offering swaps',()=>{
  const d = new Draft([player('qb','QB',20),player('rb','RB',12),player('rb2','RB',10),player('rb3','RB',14)],
    [{label:'QB',positions:['QB']},specs[1],specs[0]]);
  assert.equal(d.startOptions('rb').open,1); // FLEX is displayed first
  assert.ok(d.replace(1,'rb'));
  assert.deepEqual(d.startOptions('rb2'),{open:2,swaps:[]});
  assert.ok(d.replace(2,'rb2'));
  assert.deepEqual(d.startOptions('rb3'),{open:null,swaps:[1,2]});
  assert.deepEqual([...d.selected],['rb','rb2']);
  assert.equal(d.startOptions('qb').open,0);
});

test('drag targets mark only actual openings and unlocked legal swaps',()=>{
  const layout = [{label:'QB',positions:['QB']},specs[0],
    {label:'RB',positions:['RB','WR','TE'],preferred_position:'RB'},
    {label:'WR',positions:['RB','WR','TE'],preferred_position:'WR'},specs[1],
    {label:'DEF',positions:['DEF']}];
  const d = new Draft([player('qb','QB',20),player('wr','WR',17),player('def','DST',10),
    player('locked','RB',14,true,{fixed:true}),player('ir','QB',10,false,{fixed:true})],layout);
  const targets = id => layout.flatMap((_,i)=>d.benchTarget(i,id)?[i]:[]);
  assert.deepEqual(targets('qb'),[0]);
  assert.deepEqual(targets('def'),[5]);
  assert.deepEqual(targets('wr'),[3,4]);
  assert.equal(d.startOptions('wr').open,3);
  assert.deepEqual(targets('ir'),[]);
  assert.deepEqual([...d.selected],['locked']);
});

test('swaps respect FLEX reassignments, position caps and lock state',()=>{
  const d = new Draft([player('rb','RB',10,true),player('flex','RB',12,true),player('wr','WR',17)],specs);
  assert.deepEqual(d.startOptions('wr'),{open:null,swaps:[0,1]});
  assert.equal(d.benchTarget(0,'wr').assignment.get(1),'wr');
  const capped = new Draft([player('rb','RB',10,true),player('wr','WR',12,true),player('rb2','RB',18)],specs,
    [{positions:['RB'],minimum:1,maximum:1}]);
  assert.deepEqual(capped.startOptions('rb2'),{open:null,swaps:[0]});
});
