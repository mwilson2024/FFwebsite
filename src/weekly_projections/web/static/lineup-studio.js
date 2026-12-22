(() => {
  const form = document.querySelector('#studio-form');
  if (!form || !window.LineupStudioState) return;
  const {Draft, normalize} = window.LineupStudioState;
  const rows = [...form.querySelectorAll('[data-studio-player]')];
  const reviewButtons = [...form.querySelectorAll('[data-studio-review]')];
  const byId = new Map(rows.map(row => [row.dataset.playerId, row]));
  const check = row => row.querySelector('input[type="checkbox"]');
  const make = (tag, className, text) => {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  };
  const $ = selector => document.querySelector(selector);
  const specs = JSON.parse(form.dataset.slotSpecs || '[]');
  const rules = JSON.parse(form.dataset.lineupRules || '[]');
  const draft = new Draft(rows.map(row => ({
    id:row.dataset.playerId, position:row.dataset.position,
    projection:row.dataset.projection === '' ? null : Number(row.dataset.projection),
    current:row.dataset.current === 'true', fixed:row.dataset.fixed === 'true',
    locked:row.dataset.gameLocked === 'true',
  })), specs, rules, form.dataset.savedVisible === 'true');
  if (form.dataset.draftStarters && !draft.apply(JSON.parse(form.dataset.draftStarters))) {
    document.querySelector('#studio-draft-notice').textContent =
      'The previous selections no longer fit this lineup. Check your starters and review again.';
  }
  const weekToggle = $('#studio-week-toggle');
  document.body.classList.add('studio-ready');
  weekToggle.addEventListener('click', () => {
    const open = document.body.classList.toggle('studio-show-controls');
    weekToggle.setAttribute('aria-expanded', String(open));
    if (open) $('#studio-week').focus();
  });
  const kickoffFormat = new Intl.DateTimeFormat(undefined, {weekday:'short',hour:'numeric',minute:'2-digit'});
  function playerContext(row) {
    const seconds = Number(row.querySelector('[data-kickoff]')?.dataset.kickoff);
    const {position, team, opponent, gameLocked, reserve} = row.dataset;
    return [position, team, opponent, seconds > 0 ? kickoffFormat.format(seconds * 1000) : '',
      row.querySelector('.studio-injury')?.textContent, reserve, gameLocked === 'true' ? 'Locked' : '']
      .filter(Boolean).join(' · ');
  }
  const mobile = window.matchMedia('(max-width:760px)');
  const slots = $('#studio-slots'), instruction = $('#studio-instruction'), picker = $('#studio-picker');
  let activeSlot = null, filter = 'all', mobileView = 'starters', pickerOrigin = null;
  const positionOrder = ['QB','RB','WR','TE','PK','DEF'];
  const positionIndex = row => { const n = positionOrder.indexOf(normalize(row.dataset.position)); return n < 0 ? 99 : n; };
  rows.sort((a,b) => positionIndex(a)-positionIndex(b) ||
    ((draft.players.get(b.dataset.playerId).projection ?? -Infinity) - (draft.players.get(a.dataset.playerId).projection ?? -Infinity)) ||
    a.dataset.name.localeCompare(b.dataset.name));
  rows.forEach(row => row.parentElement.append(row));
  const name = id => byId.get(id)?.dataset.name || 'Open starter slot';
  const points = id => draft.players.get(id)?.projection;
  const formatted = value => value === null || value === undefined ? '—' : value.toFixed(1);
  const signed = value => `${value >= 0 ? '+' : ''}${value.toFixed(1)}`;
  const slotLabel = index => draft.slotLabel(index);
  const say = message => { instruction.textContent = message; $('#studio-pool-help').textContent = message; };
  const avatar = row => {
    const source = row?.querySelector('.player-headshot');
    if (source) { const img = source.cloneNode(); img.className = 'studio-slot-avatar'; img.alt = ''; return img; }
    return make('span','studio-slot-avatar', row?.dataset.position || '—');
  };
  const setView = view => { mobileView = view; form.dataset.mobileView = view; render(); };
  const selectSlot = index => {
    if (draft.players.get(draft.assignment.get(index))?.fixed) { say('That saved starter is locked and must remain in the lineup.'); return; }
    activeSlot = index;
    filter = 'all';
    render();
    say(`Editing ${slotLabel(index)} · ${name(draft.assignment.get(index))}. Choose an eligible bench player. Other starters stay in your lineup; FLEX positions can rebalance.`);
  };
  const matchingSlot = id => {
    const available = specs.map((_,i) => i).filter(i => draft.choice(i,id));
    return available.sort((a,b) => {
      if (!draft.assignment.has(a)) return -1;
      if (!draft.assignment.has(b)) return 1;
      return (points(draft.assignment.get(a)) ?? Infinity) - (points(draft.assignment.get(b)) ?? Infinity);
    })[0];
  };
  const replace = (id,index = activeSlot) => {
    const previous = draft.assignment.get(index);
    if (!draft.replace(index,id)) { say('This replacement would break a league rule or change a locked player.'); return; }
    activeSlot = [...draft.assignment].find(([,value]) => value === id)?.[0] ?? index;
    if (picker.open) picker.close();
    mobileView = 'starters'; form.dataset.mobileView = mobileView;
    render();
    say(`${name(id)} ${previous ? `replaces ${name(previous)}` : 'fills an open slot'} in this draft. Review before confirming with MFL.`);
    slots.querySelector(`[data-slot-select="${activeSlot}"]`)?.focus({preventScroll:true});
  };
  function showPicker(index, origin) {
    if (!specs[index] || draft.lockUnknown || draft.players.get(draft.assignment.get(index))?.fixed) return;
    activeSlot = index; pickerOrigin = origin;
    filter = 'all'; render();
    const current = draft.assignment.get(index);
    say(`Editing ${slotLabel(index)} · Choose an eligible bench player. Other starters stay in your draft.`);
    $('#studio-picker-slot').textContent = `${slotLabel(index)} · ${current ? 'REPLACEMENT' : 'OPEN SLOT'}`;
    $('#studio-picker-title').textContent = current ? 'Who gets the start?' : `Choose a ${slotLabel(index)} starter`;
    $('#studio-picker-current').textContent = current ? `Currently starting: ${name(current)} · ${formatted(points(current))} projected` : 'Open starter slot · Choose from your eligible, unlocked bench players.';
    const list = $('#studio-picker-list'); list.replaceChildren();
    const candidates = rows.filter(row => draft.choice(index,row.dataset.playerId)).sort((a,b) =>
      (points(b.dataset.playerId) ?? -Infinity) - (points(a.dataset.playerId) ?? -Infinity));
    for (const row of candidates) {
      const id = row.dataset.playerId, item = make('button','studio-picker-choice');
      item.type = 'button'; item.setAttribute('aria-label', `Start ${name(id)}, ${playerContext(row)}`);
      item.append(avatar(row));
      const copy = make('span'); copy.append(make('strong','',name(id)));
      copy.append(make('small','',playerContext(row)));
      copy.append(make('small','',row.querySelector('[data-studio-usage]').textContent));
      const value = points(id), old = points(current), score = make('span','',formatted(value));
      score.append(make('small','',!current ? 'Projected points' : value !== null && old !== null && old !== undefined ? `${signed(value-old)} projected edge` : 'Projection comparison unavailable'));
      const rebalance = !draft.eligible(id,index) || (specs[index].preferred_position && normalize(row.dataset.position)!==specs[index].preferred_position);
      if (rebalance) copy.append(make('small','','Includes legal FLEX reassignment'));
      item.append(copy,score); item.addEventListener('click',()=>replace(id,index)); list.append(item);
    }
    if (!candidates.length) list.append(make('p','studio-empty','No eligible unlocked replacements on your loaded bench.'));
    picker.showModal(); $('#studio-picker-close').focus();
  }
  function render() {
    slots.replaceChildren();
    specs.forEach((spec,index) => {
      const id = draft.assignment.get(index), row = byId.get(id), player = draft.players.get(id);
      const slot = make('article', `studio-slot${index === activeSlot ? ' selected' : ''}`);
      if (!row) slot.dataset.emptySlot = '';
      const label = slotLabel(index);
      slot.append(make('span','studio-slot-label',label));
      const select = make('button','studio-slot-select'); select.type = 'button';
      select.dataset.slotSelect = String(index); select.disabled = Boolean(player?.fixed) || draft.lockUnknown;
      select.setAttribute('aria-pressed',String(index===activeSlot)); select.setAttribute('aria-label',`${row ? 'Select' : 'Fill'} ${label} slot: ${name(id)}${row ? ', ' + playerContext(row) : ''}`);
      if (row) select.append(avatar(row));
      const copy = make('span'); copy.append(make('strong','',name(id)));
      copy.append(make('small','',row ? playerContext(row) : 'Tap to choose a starter'));
      select.append(copy); select.addEventListener('click',()=>{ if (mobile.matches || !row) showPicker(index,select); else selectSlot(index); });
      const score = make('span','studio-slot-points',formatted(points(id))); score.append(make('small','','proj'));
      slot.append(select,score);
      const menu = make('details','studio-player-actions studio-slot-menu');
      menu.dataset.direction=index<2?'down':'up';
      const summary = make('summary','',player?.fixed ? '⋯' : 'Swap ⋯');
      summary.setAttribute('aria-label',`Actions for ${name(id)}`);
      const actions = make('div');
      const swap = make('button','','Choose replacement'); swap.type='button'; swap.disabled=Boolean(player?.fixed)||draft.lockUnknown;
      swap.addEventListener('click',()=>{menu.open=false;showPicker(index,summary);}); actions.append(swap);
      if (row) {
        const bench = make('button','','Move to bench'); bench.type='button'; bench.disabled=Boolean(player.fixed)||draft.lockUnknown;
        bench.addEventListener('click',()=>{if(draft.bench(id)){render();say(`${name(id)} moved to the bench in your draft. Fill the open slot before review.`);slots.querySelector(`[data-slot-select="${index}"]`)?.focus({preventScroll:true});}});
        const details = make('button','','Player details'); details.type='button';
        details.addEventListener('click',()=>{menu.open=false;row.querySelector('[data-player-card]').click();});
        const compare = make('a', 'studio-compare', 'Compare players');
        compare.href = '/watchlist?' + new URLSearchParams({
          league:form.elements.league_id.value, week:form.elements.week.value, view:'compare', p2:id
        });
        compare.target = '_blank';
        compare.rel = 'noopener';
        actions.append(bench,details,compare);
      }
      menu.append(summary,actions);
      if (row) slot.append(menu);
      else {
        const fill = make('button','studio-fill-slot','+'); fill.type='button';
        fill.dataset.slotFill=String(index); fill.setAttribute('aria-label',`Fill ${label} starter slot`);
        fill.disabled=draft.lockUnknown;
        fill.addEventListener('click',()=>showPicker(index,fill)); slot.append(fill);
      }
      slot.draggable=Boolean(row&&!player.fixed);
      slot.addEventListener('dragstart',e=>{if(!slot.draggable){e.preventDefault();return;}e.dataTransfer.setData('text/plain',id);e.dataTransfer.effectAllowed='move';});
      slot.addEventListener('dragover',e=>{ if (player?.fixed) return; e.preventDefault(); slot.classList.add('selected'); });
      slot.addEventListener('dragleave',()=>slot.classList.toggle('selected',activeSlot===index));
      slot.addEventListener('drop',e=>{ e.preventDefault(); const id = e.dataTransfer.getData('text/plain'); if (byId.has(id)) replace(id,index); });
      slots.append(slot);
    });
    reviewButtons.forEach(button=>{button.disabled = !draft.valid;});
    $('#studio-count').textContent = String(draft.selected.size);
    const total = draft.total(), saved = draft.total(draft.initial);
    $('#studio-projection').textContent = `${formatted(total)}${total === null ? '' : ' pts'}`;
    $('#studio-gain').textContent = total === null || saved === null ? '—' : `${signed(total-saved)} pts`;
    $('#studio-draft-status').textContent = draft.changes ? `${draft.changes} draft ${draft.changes === 1 ? 'change' : 'changes'}` : form.dataset.savedVisible==='true' ? 'Saved on MFL' : 'New draft';
    form.dataset.lockUnknown = String(draft.lockUnknown);
    form.dataset.dirty = String(Boolean(draft.changes));
    $('#studio-reset').disabled = !draft.changes;
    $('#studio-validation').textContent = draft.lockUnknown ? 'MFL has not exposed the locked players’ saved status. Sync before editing.' :
      `${draft.selected.size} / ${specs.length} starters · ${draft.valid ? (draft.changes ? `${draft.changes} ${draft.changes===1?'change':'changes'} ready to review` : 'Ready to review') : 'Fill each legal slot to review'}`;
    form.querySelectorAll('[data-studio-starter-count]').forEach(el=>{el.textContent=String(draft.selected.size);});
    form.querySelectorAll('[data-studio-bench-count]').forEach(el=>{el.textContent=String(rows.length-draft.selected.size);});
    form.querySelectorAll('[data-studio-tab]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.studioTab===mobileView)));
    form.querySelectorAll('[data-studio-filter]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.studioFilter===filter)));
    $('#studio-clear-slot').hidden=activeSlot===null;
    let visible=0;
    rows.forEach(row => {
      const id=row.dataset.playerId, p=draft.players.get(id), selected=draft.selected.has(id);
      check(row).checked=selected;
      const mode=filter;
      row.querySelector('[data-studio-status]').textContent=selected?'Starting':'Bench';
      row.classList.toggle('is-starting',selected);
      const target=activeSlot===null ? matchingSlot(id) : activeSlot;
      const preview=selected || target===undefined ? null : draft.choice(target,id);
      row.hidden = selected || (mode!=='all' && normalize(row.dataset.position)!==mode) || (activeSlot!==null&&!preview);
      if (!row.hidden) visible++;
      const old=preview ? points(preview.previous) : null, value=points(id);
      const gain=preview && value!==null && (old!==null && old!==undefined) ? value-old : null;
      row.classList.toggle('can-upgrade',Boolean(preview)&&gain>0);
      row.classList.toggle('not-eligible',!selected&&!preview);
      const button=row.querySelector('[data-studio-add]');
      button.disabled=p.fixed || draft.lockUnknown || (!selected&&!preview);
      button.textContent=p.fixed ? (row.dataset.reserve||'Locked') : selected ? 'In lineup' : mobile.matches ? 'Compare' : activeSlot===null ? 'Choose slot' : gain>0 ? `Swap +${gain.toFixed(1)}` : 'Swap';
      button.setAttribute('aria-label',`${selected?'Select starter':mobile.matches?'Compare':'Swap in'} ${name(id)}`);
      row.querySelector('[data-studio-edge]').textContent=preview && !draft.eligible(id,target) ? 'Legal FLEX reassignment' : '';
      row.querySelector('[data-studio-bench]').disabled=!selected || p.fixed || draft.lockUnknown;
      row.querySelector('[data-studio-bench]').hidden=!selected;
    });
    $('#studio-no-results').hidden=visible>0;
    $('#studio-no-results').textContent=activeSlot===null ? 'No bench players match this position filter.' : `No eligible, unlocked bench players match this ${slotLabel(activeSlot)} slot and position filter.`;
  }
  rows.forEach(row=>{
    const id=row.dataset.playerId;
    row.querySelector('[data-studio-add]').addEventListener('click',e=>{
      if (draft.selected.has(id)) { const index=[...draft.assignment].find(([,value])=>value===id)?.[0]; if (index!==undefined) selectSlot(index); return; }
      const index=activeSlot===null ? matchingSlot(id) : activeSlot;
      if (index===undefined) {say('No legal starter slot is available for this player.');return;}
      if (mobile.matches) showPicker(index,e.currentTarget);
      else if (activeSlot===null) {selectSlot(index);slots.querySelector(`[data-slot-select="${index}"]`)?.focus({preventScroll:true});}
      else replace(id,index);
    });
    row.querySelector('[data-studio-bench]').addEventListener('click',()=>{if(draft.bench(id)){render();say(`${name(id)} moved to the bench in your draft. Fill the open slot before review.`);}});
    row.draggable=!draft.players.get(id).fixed;
    row.addEventListener('dragstart',e=>{if(draft.players.get(id).fixed||e.target.closest('button,summary')){e.preventDefault();return;}e.dataTransfer.setData('text/plain',id);e.dataTransfer.effectAllowed='move';});
  });
  const pool=form.querySelector('.studio-pool');
  pool.addEventListener('dragover',e=>{e.preventDefault();});
  pool.addEventListener('drop',e=>{e.preventDefault();const id=e.dataTransfer.getData('text/plain');if(draft.bench(id)){render();say(`${name(id)} moved to the bench in your draft. Fill the open slot before review.`);}});
  form.querySelectorAll('[data-studio-tab]').forEach(button=>button.addEventListener('click',()=>{setView(button.dataset.studioTab);button.focus();}));
  form.querySelectorAll('[data-studio-filter]').forEach(button=>button.addEventListener('click',()=>{filter=button.dataset.studioFilter;render();button.focus();}));
  $('#studio-clear-slot').addEventListener('click',()=>{activeSlot=null;filter='all';render();say('Showing your full bench. Choose a starter slot to compare replacements.');form.querySelector('[data-studio-filter="all"]').focus();});
  $('#studio-reset').addEventListener('click',()=>{draft.reset();activeSlot=null;filter='all';render();say('Draft reset to the saved MFL lineup.');slots.querySelector('button:not(:disabled)')?.focus();});
  const apply = key => {
    const ids=rows.filter(row=>draft.players.get(row.dataset.playerId).fixed ? draft.initial.has(row.dataset.playerId) : row.dataset[key]==='true').map(row=>row.dataset.playerId);
    if(!draft.apply(ids)){say('Those starters do not form a legal lineup. Adjust the draft manually.');return;}
    activeSlot=null;render();say('Suggested starters applied to your draft. Review every change before confirming.');
  };
  $('#studio-best').addEventListener('click',()=>apply('recommended'));
  $('#studio-emergency')?.addEventListener('click',()=>apply('emergency'));
  $('#studio-picker-close').addEventListener('click',()=>picker.close());
  picker.addEventListener('close',()=>{const origin=pickerOrigin?.isConnected ? pickerOrigin : slots.querySelector(`[data-slot-select="${activeSlot}"]`);origin?.focus({preventScroll:true});});
  picker.addEventListener('click',e=>{if(e.target===picker){const r=picker.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)picker.close();}});
  form.addEventListener('submit',e=>{if(!draft.valid){e.preventDefault();say('Choose a legal lineup before reviewing.');return;}reviewButtons.forEach(button=>{button.disabled=true;button.textContent='Checking lineup…';});});
  mobile.addEventListener('change',()=>{if(picker.open)picker.close();render();});
  render();
  if (draft.lockUnknown) say('MFL has not exposed the locked players’ saved status. Sync before editing.');
  const loadUsage=async()=>{
    const status=$('#studio-usage-status');
    const query=new URLSearchParams({league:form.elements.league_id.value,week:form.elements.week.value,players:rows.slice(0,64).map(r=>r.dataset.playerId).join(',')});
    if (!rows.length) {status.textContent='No players to analyze.';return;}
    try {
      const response=await fetch(`/api/lineup-usage?${query}`,{signal:AbortSignal.timeout(55000)});
      if(!response.ok)throw new Error('Usage unavailable');
      const data=await response.json();
      rows.forEach(row=>{
        const info=data.players?.[row.dataset.playerId], metrics=info?.metrics||[], holder=row.querySelector('[data-studio-usage]');
        const preferred=[...metrics].sort((a,b)=>(a.label==='Snap share'?-1:0)-(b.label==='Snap share'?-1:0));
        holder.textContent=preferred.slice(0,2).map(m=>`${m.label}: ${m.value}${m.unit||''} · ${Number(m.delta)>0?'↑':Number(m.delta)<0?'↓':'→'} ${Math.abs(Number(m.delta)).toFixed(1)}${m.unit==='%'?' pp':''}`).join(' · ') || (['DEF','PK'].includes(normalize(row.dataset.position))?'No offensive usage':'Usage unavailable');
        holder.title=metrics.map(m=>m.detail).join(' ');
        const recent=info?.recent_scoring;
        row.querySelector('[data-studio-recent]').textContent=recent ? Number(recent.average).toFixed(1) : '—';
        row.querySelector('[data-studio-recent-count]').textContent=recent ? `${recent.games} games` : 'Unavailable';
      });
      status.textContent=`Usage compares the last available game with up to three prior appearances. ${data.source}.${data.partial?' Some feeds are unavailable.':''}`;
    } catch (_) {
      rows.forEach(row=>{row.querySelector('[data-studio-usage]').textContent='Usage unavailable';row.querySelector('[data-studio-recent-count]').textContent='Unavailable';});
      status.textContent='Optional usage unavailable; lineup editing is ready.';
    }
  };
  // Verified recent averages reuse the weekly points fetched by the context request.
  Promise.resolve(window.lineupContextReady).then(loadUsage);
})();
