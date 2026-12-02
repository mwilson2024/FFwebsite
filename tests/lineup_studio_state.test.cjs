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
