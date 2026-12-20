(() => {
  const cards = [...document.querySelectorAll('[data-command-league]')];
  const boardData = new Map();
  const queues = new Map();
  const usable = report => ['checked', 'cached'].includes(report?.state) && !report.stale;
  const reportLabel = (name, report) => {
    const status = report?.stale ? 'older cached data' : report?.state === 'checked' ? 'checked with MFL'
      : report?.state === 'cached' ? 'cached' : 'couldn’t verify';
    const time = report?.checked_at ? new Date(report.checked_at * 1000).toLocaleString([], {
      month:'short', day:'numeric', hour:'numeric', minute:'2-digit'
    }) : '';
    return [name, status, time].filter(Boolean).join(' · ');
  };
  const pendingCount = row => (usable(row?.reports?.waivers) ? row.waiver_claims : 0)
    + (usable(row?.reports?.trades) ? row.incoming_trades + row.outgoing_trades : 0);
  const queueComplete = row => usable(row?.reports?.waivers) && usable(row?.reports?.trades);
  const metric = (total, complete, loading) => {
    if (loading) return '…';
    if (!complete && !total) return '—';
    return String(total) + (complete ? '' : '+');
  };
  let coreLoaded = 0;
  let queueLoaded = 0;
  let currentFilter = 'all';
  const text = value => document.createTextNode(String(value));
  const element = (tag, className = '', value = '') => {
    const item = document.createElement(tag); if (className) item.className = className;
    if (value !== '') item.append(text(value)); return item;
  };
  const link = (label, href, className = '') => { const item = element('a', className, label); item.href = href; return item; };
  const formatPoints = value => value == null ? '—' : Number(value).toFixed(2);
  const renderLiveBoxscore = data => {
    if (data.game_state !== 'Live' || !Array.isArray(data.live_teams) || !data.live_teams.length) return null;
    const section = element('section', 'command-live-boxscore');
    const heading = element('div', 'command-section-title');
    heading.append(element('strong', '', 'Live starters'), link('Full box score', data.links.scores));
    section.append(heading);
    const teams = element('div', 'command-live-teams');
    data.live_teams.forEach(team => {
      const panel = element('article', `command-live-team${team.is_own ? ' is-own-team' : ''}`);
      const header = element('header');
      const identity = element('div');
      identity.append(element('small', '', team.is_own ? 'YOUR TEAM' : 'OPPONENT'), element('strong', '', team.name));
      const total = element('div', 'command-live-total');
      total.append(element('strong', '', formatPoints(team.score)), element('small', '', team.projected_score == null ? 'Projection unavailable' : `${formatPoints(team.projected_score)} projected`));
      header.append(identity, total); panel.append(header);
      const counts = element('div', 'command-live-counts');
      counts.append(element('span', 'is-live', `${team.playing} playing`), element('span', 'is-upcoming', `${team.left} left`), element('span', 'is-final', `${team.final} final`));
      panel.append(counts);
      const players = element('ul', 'command-live-players');
      team.players.forEach(player => {
        const state = String(player.game_state || 'Upcoming').toLowerCase();
        const row = element('li', `is-${['live','upcoming','final'].includes(state) ? state : 'upcoming'}`);
        const copy = element('div');
        copy.append(element('strong', '', player.name), element('small', '', `${player.position || '—'} · ${player.nfl_team || 'FA'} · ${state === 'live' ? 'Playing' : state === 'final' ? 'Final' : 'Yet to play'}`));
        const points = element('div', 'command-live-player-points');
        points.append(element('strong', '', formatPoints(player.score)), element('small', '', player.season_average != null
          ? `${Number(player.season_average).toFixed(1)} MFL avg`
          : player.projection == null ? '— proj' : `${Number(player.projection).toFixed(1)} proj`));
        row.append(copy, points); players.append(row);
      });
      if (!team.players.length) players.append(element('li', 'command-live-empty', 'MFL has not published this team’s starters.'));
      panel.append(players); teams.append(panel);
    });
    section.append(teams); return section;
  };
  const updateSummary = () => {
    const values = [...boardData.values()].filter(item => !item.error);
    const lineups = values.filter(item => usable(item.reports?.lineup));
    const scores = values.filter(item => usable(item.reports?.scores));
    const actionCount = lineups.reduce((sum, item) => sum + Number(item.alert_count || 0), 0);
    const liveCount = scores.filter(item => item.game_state === 'Live').length;
    const pending = [...queues.values()].reduce((sum, row) => sum + pendingCount(row), 0);
    const edge = lineups.reduce((sum, item) => sum + Math.max(0, Number(item.lineup?.projected_gain || 0)), 0);
    const loading = coreLoaded < cards.length;
    const actionsComplete = lineups.length === cards.length && lineups.every(item => usable(item.reports.injuries));
    const pendingComplete = queues.size === cards.length && [...queues.values()].every(queueComplete);
    const complete = actionsComplete && pendingComplete && scores.length === cards.length;
    const cached = [...values, ...queues.values()].some(row =>
      Object.values(row.reports || {}).some(report => report?.state === 'cached'));
    document.querySelector('#command-action-count').textContent = metric(actionCount, actionsComplete, loading);
    document.querySelector('#command-live-count').textContent = metric(liveCount, scores.length === cards.length, loading);
    document.querySelector('#command-pending-count').textContent = metric(pending, pendingComplete, queueLoaded < cards.length);
    document.querySelector('#command-edge-total').textContent = loading ? '…' : lineups.length === cards.length ? `${edge.toFixed(2)} pts` : '—';
    const progress = document.querySelector('#command-load-progress');
    if (progress) progress.textContent = loading ? `Loading ${coreLoaded} of ${cards.length}`
      : queueLoaded < cards.length ? `Checking queues ${queueLoaded} of ${cards.length}`
      : !complete ? 'Some checks are incomplete. + indicates a partial count.'
      : cached ? 'Includes cached MFL data' : 'MFL checks complete';
  };
  const applyFilter = (filter = currentFilter) => {
    currentFilter = filter;
    let visible = 0;
    cards.forEach(card => {
      const matches = filter === 'all'
        || (filter === 'action' && card.dataset.commandCategory === 'action')
        || (filter === 'live' && card.dataset.live === 'true')
        || (filter === 'ready' && card.dataset.commandCategory === 'ready')
        || (filter === 'pending' && (card.dataset.pending === 'true' || !queueComplete(queues.get(card.dataset.commandLeague))))
        || (filter === 'upside' && card.dataset.upside === 'true');
      card.hidden = !matches; if (matches) visible += 1;
    });
    const empty = document.querySelector('#command-filter-empty'); if (empty) empty.hidden = visible !== 0;
  };
  const selectFilter = (filter, control) => {
    document.querySelectorAll('[data-command-filter]').forEach(item => {
      const selected = item === control;
      item.classList.toggle('active', selected);
      item.setAttribute('aria-pressed', selected ? 'true' : 'false');
    });
    document.querySelectorAll('[data-command-overview-filter]').forEach(item => {
      item.setAttribute('aria-pressed', item === control ? 'true' : 'false');
    });
    applyFilter(filter);
    document.querySelector('#command-board')?.scrollIntoView({behavior:'smooth', block:'start'});
  };
  document.querySelectorAll('[data-command-filter]').forEach(button => button.addEventListener('click', () => {
    selectFilter(button.dataset.commandFilter, button);
  }));
  document.querySelectorAll('[data-command-overview-filter]').forEach(button => button.addEventListener('click', () => {
    const selected = button.getAttribute('aria-pressed') === 'true';
    const allButton = document.querySelector('[data-command-filter="all"]');
    selectFilter(selected ? 'all' : button.dataset.commandOverviewFilter, selected ? allButton : button);
  }));
  const retryButton = (card, queueOnly = false) => {
    const button = element('button', 'secondary', queueOnly ? 'Retry queue' : 'Retry league');
    button.type = 'button';
    button.addEventListener('click', async () => {
      button.disabled = true;
      button.textContent = 'Checking…';
      const id = card.dataset.commandLeague;
      try {
        const response = await fetch(`/api/command-center/${encodeURIComponent(id)}${queueOnly ? '/queue' : ''}`, {
          headers:{'Accept':'application/json'}, signal:AbortSignal.timeout(30000)
        });
        if (!response.ok) throw new Error();
        const row = await response.json();
        if (row.league_id !== id) throw new Error();
        if (queueOnly) renderQueue(card, row);
        else {
          render(card, row);
          refreshScores.schedule([...boardData.values()], boardData.size < cards.length);
        }
      } catch (_) {
        button.disabled = false;
        button.textContent = 'Check failed · Retry';
      }
    });
    return button;
  };
  const renderScores = (body, data) => {
    const matchup = element('section', 'command-score');
    const scoreHead = element('div', 'command-score-head'); scoreHead.append(element('span', '', data.team || 'Your team'), element('span', '', data.opponent));
    const scoreLine = element('div', 'command-score-line'); scoreLine.append(element('strong', '', formatPoints(data.score)), element('span', '', 'vs'), element('strong', '', formatPoints(data.opponent_score)));
    const projection = element('p', 'command-projected', data.projected_score == null || data.opponent_projected_score == null ? 'Projected finish unavailable' : `Projected finish ${formatPoints(data.projected_score)} – ${formatPoints(data.opponent_projected_score)}`);
    const chanceLabel = data.win_probability == null ? 'Win estimate unavailable' : `${Number(data.win_probability).toFixed(2)}% estimated win`;
    const chance = element('div', 'command-chance');
    const chanceCopy = element('div', 'command-chance-copy'); chanceCopy.append(element('span', '', chanceLabel));
    if (data.win_probability_change != null) {
      const movement = Number(data.win_probability_change);
      const direction = movement > 0 ? 'up' : movement < 0 ? 'down' : 'even';
      const marker = movement > 0 ? '▲' : movement < 0 ? '▼' : '•';
      chanceCopy.append(element('small', `chance-change is-${direction}`, `${marker} ${movement > 0 ? '+' : ''}${movement.toFixed(2)} pts from opening`));
    }
    chance.append(chanceCopy);
    if (data.win_probability != null) { const track = element('i'); const fill = element('b'); fill.style.width = `${Math.max(0, Math.min(100, Number(data.win_probability)))}%`; track.append(fill); chance.append(track); }
    const gameCounts = element('div', 'command-game-counts'); [['playing', data.playing], ['left', data.left], ['final', data.final]].forEach(([label,value]) => gameCounts.append(element('span', '', `${value} ${label}`)));
    matchup.append(scoreHead, scoreLine, projection, chance);
    for (const note of data.projection_notes || []) matchup.append(element('small', '', note));
    if (data.game_state !== 'Unavailable') matchup.append(gameCounts);
    matchup.append(element('small', 'score-verification', reportLabel('Scores', data.reports?.scores)));
    const oldScore = body.querySelector('.command-score');
    if (oldScore) oldScore.replaceWith(matchup);
    else body.append(matchup);
    const details = body.querySelector('[data-live-starters]');
    const liveBoxscore = renderLiveBoxscore(data);
    if (!liveBoxscore) details?.remove();
    else if (details) details.querySelector('.command-live-boxscore').replaceWith(liveBoxscore);
    else {
      const players = element('details', 'command-disclosure');
      players.dataset.liveStarters = '';
      players.append(element('summary', '', 'Live starters and points'), liveBoxscore);
      matchup.after(players);
    }
  };

  const updateScores = (card, data) => {
    const live = data.game_state === 'Live';
    card.dataset.live = String(live);
    card.querySelector('.game-state').textContent = `${data.game_state} · Week ${data.week}`;
    const action = card.querySelector('[data-matchup-link]');
    if (action) action.textContent = live ? 'Follow live scoring' : 'View matchup';
    if (data.priority_rank <= 2) {
      data.priority = live ? 'Live' : 'Ready';
      data.priority_rank = live ? 2 : 1;
      const pill = card.querySelector('.load-state');
      for (const item of [card, pill]) {
        item.classList.toggle('priority-live', live);
        item.classList.toggle('priority-ready', !live);
      }
      pill.textContent = !live && card.dataset.commandCategory === 'action' ? 'Check lineup' : data.priority;
      card.style.order = String(-data.priority_rank);
    }
    renderScores(card.querySelector('.command-body'), data);
  };

  const refreshButton = document.querySelector('#command-score-refresh');
  const refreshScores = window.createScoreRefresh(async paused => {
    const rows = [];
    let incomplete = false;
    for (const card of cards) {
      if (paused()) break;
      const id = card.dataset.commandLeague;
      const data = boardData.get(id);
      if (!data) { incomplete = true; continue; }
      try {
        const response = await fetch(`/api/command-center/${encodeURIComponent(id)}/scores?week=${data.week}`, {
          headers:{'Accept':'application/json'}, signal:AbortSignal.timeout(30000)
        });
        if (!response.ok) throw new Error();
        const result = await response.json();
        if (result.league_id !== id || result.week !== data.week) throw new Error();
        rows.push(result);
        if (!usable(result.reports?.scores)) incomplete = true;
        Object.assign(data, result, {reports:{...data.reports, ...result.reports}});
        updateScores(card, data);
      } catch (_) {
        incomplete = true;
        data.reports.scores = {...data.reports.scores, stale:true};
        card.querySelector('.score-verification').textContent = 'Refresh failed · showing previous scores';
      }
    }
    applyFilter();
    updateSummary();
    return {rows, incomplete};
  }, refreshButton, document.querySelector('#command-score-status'));

  const render = (card, data) => {
    card.classList.remove('loading');
    const content = card.querySelector('.command-skeleton, .command-load-error, .command-body');
    const state = card.querySelector('.load-state');
    if (data.error) {
      card.classList.add('failed'); card.dataset.commandCategory = 'action'; state.textContent = 'Unavailable';
      card.dataset.live = 'false'; card.dataset.pending = 'false'; card.dataset.upside = 'false';
      const failure = element('div', 'command-load-error'); failure.append(element('strong', '', 'League unavailable'), element('p', '', data.error), link('Open league home', `/home?league=${encodeURIComponent(data.league_id || card.dataset.commandLeague)}`));
      failure.append(retryButton(card));
      content?.replaceWith(failure); return;
    }
    card.classList.remove('failed');
    boardData.set(data.league_id, data);
    card.style.order = String(-Number(data.priority_rank || 0));
    const healthKnown = usable(data.reports?.lineup) && usable(data.reports?.injuries);
    card.dataset.commandCategory = !healthKnown || Number(data.priority_rank) >= 3 ? 'action' : 'ready';
    card.dataset.live = data.game_state === 'Live' ? 'true' : 'false';
    card.dataset.pending = 'false';
    card.dataset.upside = Number(data.lineup?.projected_gain || 0) > .05 ? 'true' : 'false';
    card.classList.add(`priority-${String(data.priority || 'ready').toLowerCase().replace(/\s+/g, '-')}`);
    state.className = `load-state priority-pill priority-${String(data.priority || 'ready').toLowerCase().replace(/\s+/g, '-')}`;
    state.textContent = !healthKnown && data.priority === 'Ready' ? 'Check lineup' : data.priority;
    const body = document.createElement('div'); body.className = 'command-body';
    const meta = element('div', 'command-meta'); meta.append(element('span', 'game-state', `${data.game_state} · Week ${data.week}`));
    if (data.standing?.rank) meta.append(link(`#${data.standing.rank} of ${data.standing.teams} · ${data.standing.record || 'Record unavailable'} · PF ${data.standing.points_for ?? '—'}`, data.links.standings));
    else meta.append(element('span', '', data.standing?.unavailable ? 'Standings temporarily unavailable' : 'Standing unavailable'));
    body.append(meta);
    const firstAlert = data.alerts[0];
    const vacancies = data.lineup.open_slots;
    const reviewUrl = `/transactions?league=${encodeURIComponent(data.league_id)}&view=reviews`;
    let priority;
    if (vacancies) {
      priority = link(`Fill ${vacancies} starter slot${vacancies === 1 ? '' : 's'} before kickoff`, data.links.lineup);
    } else if (firstAlert) {
      priority = link(firstAlert.title, firstAlert.href);
    } else if (!healthKnown) {
      priority = link('Verify your lineup before kickoff', data.links.lineup);
    } else if (data.local_reviews) {
      priority = link('Continue a saved review', reviewUrl);
    } else {
      priority = link(data.game_state === 'Live' ? 'Follow live scoring' : 'View matchup', data.links.scores);
      priority.dataset.matchupLink = '';
    }
    priority.className = 'command-priority';
    body.append(priority);

    renderScores(body, data);

    const lineup = element('section', 'command-lineup');
    const lineupHead = element('div', 'command-section-title'); lineupHead.append(element('strong', '', 'Lineup health'), link('Manage', data.links.lineup));
    const lineupStatus = data.lineup.open_slots ? `${data.lineup.open_slots} open starter slot${data.lineup.open_slots === 1 ? '' : 's'}` : `${data.lineup.starters}/${data.lineup.required} starters filled`;
    lineup.append(lineupHead, element('p', data.lineup.open_slots ? 'lineup-danger' : 'lineup-ready', lineupStatus));
    const lineupMetrics = element('div', 'command-mini-metrics');
    lineupMetrics.append(element('span', '', `Current ${formatPoints(data.lineup.current_projection)}`), element('span', '', `Best ${formatPoints(data.lineup.recommended_projection)}`), element('span', '', `${data.lineup.changes} suggested change${data.lineup.changes === 1 ? '' : 's'}`), element('strong', '', data.lineup.projected_gain > .05 ? `+${formatPoints(data.lineup.projected_gain)} edge` : 'Optimized'));
    lineup.append(lineupMetrics, element('small', '', reportLabel('Starters', data.reports?.lineup))); body.append(lineup);

    const queue = element('section', 'command-queue'); queue.dataset.commandQueue = '';
    const queueHead = element('div', 'command-section-title'); queueHead.append(element('strong', '', 'Transaction queue'), link('Review all', data.links.transactions));
    queue.append(queueHead, element('p', 'queue-loading', 'Checking MFL waivers and trades…'));
    const local = element('div', 'command-queue-chips');
    local.append(link(`${data.local_reviews} local review${data.local_reviews === 1 ? '' : 's'}`,
      reviewUrl),
      link(`${data.watchlist_count} watched`, data.links.watchlist));
    queue.append(local); body.append(queue);

    const alerts = element('details', 'command-alerts command-disclosure');
    alerts.append(element('summary', '', `Lineup alerts (${data.alerts.length})`));
    const alertHead = element('div', 'command-section-title'); alertHead.append(element('strong', '', 'Action feed'), link('All alerts', data.links.insights)); alerts.append(alertHead);
    if (data.alerts.length) {
      const list = document.createElement('ul');
      data.alerts.forEach(alert => { const row = element('li', `tone-${alert.tone}`); const copy = element('div'); copy.append(element('strong', '', alert.title), element('small', '', alert.detail)); row.append(copy, link(alert.label || 'Open', alert.href)); list.append(row); }); alerts.append(list);
    } else if (healthKnown) alerts.append(element('p', 'all-clear', 'No urgent lineup or injury alert.'));
    else alerts.append(element('p', 'queue-warning', 'Check lineup and injuries before kickoff.'));
    alerts.append(element('small', '', reportLabel('Injuries', data.reports?.injuries)));
    if (data.recent_issue) alerts.append(element('p', `command-operation ${data.recent_issue.status}`, `${data.recent_issue.title}: ${data.recent_issue.detail}`));
    body.append(alerts);

    const actions = document.createElement('nav'); actions.setAttribute('aria-label', `${data.name} quick actions`);
    [['Matchup','scores'],['Lineup','lineup'],['Waivers','moves'],['Trades','trades'],['League home','home']].forEach(([label,key]) => actions.append(link(label, data.links[key]))); body.append(actions);
    content.replaceWith(body);
    if (queues.has(data.league_id)) renderQueue(card, queues.get(data.league_id));
    applyFilter(); updateSummary();
  };
  const renderQueue = (card, queueData) => {
    const id = card.dataset.commandLeague;
    queues.set(id, queueData);
    card.dataset.pending = String(pendingCount(queueData) > 0);
    const data = boardData.get(id); if (!data) return;
    const queue = card.querySelector('[data-command-queue]'); if (!queue) return;
    queue.querySelector('.queue-loading, .command-queue-provider')?.remove();
    const chips = element('div', 'command-queue-chips command-queue-provider');
    const {waivers, trades} = queueData.reports || {};
    if (usable(waivers)) chips.append(link(`${queueData.waiver_claims} waiver claim${queueData.waiver_claims === 1 ? '' : 's'}`, data.links.transactions));
    if (usable(trades)) {
      chips.append(link(`${queueData.incoming_trades} trade${queueData.incoming_trades === 1 ? '' : 's'} to answer`, data.links.transactions, queueData.incoming_trades ? 'queue-urgent' : ''));
      chips.append(link(`${queueData.outgoing_trades} sent`, data.links.transactions));
    }
    for (const [label, report] of [['Waivers', waivers], ['Trades', trades]]) {
      chips.append(element('small', usable(report) ? '' : 'queue-warning', reportLabel(label, report)));
    }
    if (!queueComplete(queueData)) chips.append(retryButton(card, true));
    queue.append(chips);
    applyFilter(); updateSummary();
  };
  const renderInjuryRoundup = payload => {
    const grid = document.querySelector('[data-injury-grid]');
    const updated = document.querySelector('[data-injury-updated]');
    if (!grid) return;
    grid.replaceChildren();
    const leagues = payload.leagues || [];
    leagues.forEach(data => {
      const panel = element('article', 'command-injury-league');
      const head = element('header');
      head.append(element('strong', '', data.league_name || 'League'), element('small', '', data.week ? `Week ${data.week}` : 'Unavailable'));
      panel.append(head, element('small', '', reportLabel('Injury report', data.verification)));
      if (data.error) {
        panel.append(element('p', 'queue-warning', data.error));
      } else if (!usable(data.verification) && !data.injuries?.length) {
        panel.append(element('p', 'queue-warning', 'Couldn’t verify injuries for your starters.'));
      } else if (!data.injuries?.length) {
        panel.append(element('p', 'all-clear', 'No injured saved starters reported by MFL.'));
      } else {
        const list = element('ul');
        data.injuries.forEach(injury => {
          const row = element('li', `tone-${injury.severity || 'warning'}`);
          const copy = element('div');
          copy.append(element('strong', '', injury.player_name), element('small', '', `${injury.position || '—'} · ${injury.nfl_team || 'FA'} · ${injury.status}${injury.locked ? ' · Locked' : ''}`));
          const replacement = injury.replacements?.[0];
          copy.append(element('p', '', replacement ? `Best legal roster replacement: ${replacement.name}${replacement.projection == null ? '' : ` (${Number(replacement.projection).toFixed(1)} proj)`}` : 'No legal roster replacement is currently available.'));
          const actions = element('div', 'command-injury-actions');
          actions.append(link('MFL news', injury.news_url));
          actions.append(link(replacement ? 'Review lineup' : 'Search market', replacement ? data.links.lineup : data.links.moves));
          row.append(copy, actions); list.append(row);
        });
        panel.append(list);
      }
      grid.append(panel);
    });
    if (!leagues.length) grid.append(element('p', 'all-clear', 'No connected leagues are available.'));
    if (updated) updated.textContent = leagues.every(row => usable(row.verification)) ? 'Check times by league' : 'Some reports unavailable';
  };
  (async () => {
    try {
      const response = await fetch('/api/command-center', {headers:{'Accept':'application/json'}, signal:AbortSignal.timeout(30000)});
      if (!response.ok) throw new Error('Command center unavailable');
      const payload = await response.json();
      const rows = new Map((payload.leagues || []).map(item => [String(item.league_id), item]));
      cards.forEach(card => render(card, rows.get(card.dataset.commandLeague) || {
        league_id:card.dataset.commandLeague, error:'This league could not load.'
      }));
    } catch (_) {
      cards.forEach(card => render(card, {
        league_id:card.dataset.commandLeague, error:'This league could not load.'
      }));
    }
    coreLoaded = cards.length; updateSummary();
    refreshButton.disabled = false;
    refreshScores.schedule([...boardData.values()], boardData.size < cards.length);

    fetch('/api/command-center/injuries', {headers:{'Accept':'application/json'}, signal:AbortSignal.timeout(30000)})
      .then(response => { if (!response.ok) throw new Error(); return response.json(); })
      .then(renderInjuryRoundup)
      .catch(() => {
        const updated = document.querySelector('[data-injury-updated]');
        if (updated) updated.textContent = 'Couldn’t verify';
        const grid = document.querySelector('[data-injury-grid]');
        if (grid) grid.replaceChildren(element('p', 'queue-warning', 'The weekly injury report could not refresh. League cards are still available below.'));
      });

    try {
      const response = await fetch('/api/command-center/queues', {headers:{'Accept':'application/json'}, signal:AbortSignal.timeout(20000)});
      if (!response.ok) throw new Error('Queues unavailable');
      const payload = await response.json();
      const rows = new Map((payload.leagues || []).map(item => [String(item.league_id), item]));
      cards.forEach(card => {
        const row = rows.get(card.dataset.commandLeague);
        renderQueue(card, row || {});
        queueLoaded += 1;
      });
    } catch (_) {
      cards.forEach(card => {
        renderQueue(card, {});
        queueLoaded += 1;
      });
    }
    applyFilter(); updateSummary();
  })();
})();
