(() => {
  const leaguePicker = document.querySelector('.header-league-picker');
  const leagueSelect = leaguePicker?.querySelector('select');
  const leagueDirectory = document.querySelector('.all-leagues-link');
  if (leagueSelect && leagueDirectory) {
    leagueSelect.add(new Option('All leagues', '__all__'), 0);
    leagueSelect.addEventListener('change', () => {
      if (leagueSelect.value === '__all__') {
        leaguePicker.reset();
        window.location.assign(leagueDirectory.href);
      } else leaguePicker.requestSubmit();
    });
    leaguePicker.querySelector('button').hidden = true;
  }
  const main = document.querySelector('main');
  if (main) { main.id = 'main-content'; main.tabIndex = -1; }
  const options = document.querySelector('.site-options');
  const login = document.querySelector('[data-mfl-login]');
  const updateLoginMethod = () => {
    if (!login) return;
    const selected = login.querySelector('input[name="login_method"]:checked')?.value || 'password';
    login.querySelectorAll('[data-login-fields]').forEach(group => {
      const enabled = group.dataset.loginFields === selected;
      group.hidden = !enabled;
      group.querySelectorAll('input').forEach(input => {
        input.disabled = !enabled;
        input.required = enabled;
      });
    });
  };
  login?.addEventListener('change', event => {
    if (event.target.matches('input[name="login_method"]')) updateLoginMethod();
  });
  updateLoginMethod();
  const globalPlayerSearch = document.querySelector('#global-player-search');
  const globalPlayerOptions = document.querySelector('[data-player-search-options]');
  const globalPlayerForm = globalPlayerSearch?.closest('form');
  const playerSearchStatus = document.querySelector('#global-player-search-status');
  let playerSearchTimer = 0;
  let playerSearchController = null;
  let playerSearchGeneration = 0, playerSearchLoadedQuery = '', playerSearchPendingQuery = '';
  const loadPlayerSuggestions = () => {
    const query = globalPlayerSearch?.value.trim() || '';
    if (!globalPlayerOptions || query.length < 2) {
      globalPlayerOptions?.replaceChildren();
      return;
    }
    if (query === playerSearchLoadedQuery || query === playerSearchPendingQuery) return;
    playerSearchController?.abort();
    playerSearchController = new AbortController();
    const controller = playerSearchController, generation = ++playerSearchGeneration;
    playerSearchPendingQuery = query;
    const timeout = window.setTimeout(() => controller.abort(), 8000);
    const league = globalPlayerForm?.querySelector('input[name="league"]')?.value || '';
    fetch(`/api/player-search?${new URLSearchParams({league, q:query})}`, {
      credentials:'same-origin', signal:controller.signal,
    }).then(response => {
      if (!response.ok) throw new Error();
      return response.json();
    }).then(payload => {
      if (generation !== playerSearchGeneration || query !== globalPlayerSearch.value.trim()) return;
      globalPlayerOptions.replaceChildren();
      (payload.suggestions || []).forEach(player => {
        const option = document.createElement('option');
        option.value = player.name;
        option.label = `${player.position || '—'} · ${player.team || 'FA'}`;
        globalPlayerOptions.append(option);
      });
      playerSearchLoadedQuery = query;
      if (playerSearchStatus) playerSearchStatus.textContent = payload.suggestions?.length ? `${payload.suggestions.length} player suggestions available.` : 'No suggestions. You can still search all matching players.';
    }).catch(error => {
      if (generation !== playerSearchGeneration || query !== globalPlayerSearch.value.trim()) return;
      globalPlayerOptions.replaceChildren();
      if (playerSearchStatus) playerSearchStatus.textContent = 'Suggestions unavailable. Use Search to find matching players.';
    }).finally(() => {
      window.clearTimeout(timeout);
      if (generation === playerSearchGeneration) playerSearchPendingQuery = '';
    });
  };
  globalPlayerSearch?.addEventListener('input', () => {
    window.clearTimeout(playerSearchTimer);
    ++playerSearchGeneration;
    playerSearchController?.abort();
    playerSearchPendingQuery = ''; playerSearchLoadedQuery = '';
    globalPlayerOptions?.replaceChildren();
    if (playerSearchStatus) playerSearchStatus.textContent = '';
    playerSearchTimer = window.setTimeout(loadPlayerSuggestions, 160);
  });
  globalPlayerSearch?.addEventListener('focus', loadPlayerSuggestions);
  const rosterJumps = [...document.querySelectorAll('.manager-jump-list a[href^="#roster-"]')];
  const openRosterTarget = (hash, focus = false) => {
    if (!hash?.startsWith('#roster-')) return;
    const target = document.getElementById(hash.slice(1));
    if (!target?.matches('details.team-roster-card')) return;
    target.open = true;
    if (focus) target.querySelector('summary')?.focus({preventScroll:true});
  };
  if (rosterJumps.length) {
    rosterJumps.forEach(link => link.addEventListener('click', () => openRosterTarget(link.hash, true)));
    window.addEventListener('hashchange', () => openRosterTarget(window.location.hash, true));
    openRosterTarget(window.location.hash);
  }
  const equalScrollCards = document.querySelector('[data-equal-scroll-cards]');
  const scrollHeightSource = equalScrollCards?.querySelector('[data-scroll-height-source]');
  const scrollHeightTarget = equalScrollCards?.querySelector('[data-scroll-height-target]');
  const syncActivityHeight = () => {
    if (!scrollHeightSource || !scrollHeightTarget) return;
    if (window.matchMedia('(max-width: 900px)').matches) {
      scrollHeightTarget.style.removeProperty('--activity-panel-height');
    } else {
      scrollHeightTarget.style.setProperty(
        '--activity-panel-height',
        `${Math.ceil(scrollHeightSource.getBoundingClientRect().height)}px`,
      );
    }
    scrollHeightTarget.classList.add('is-height-synced');
  };
  if (scrollHeightSource && scrollHeightTarget) {
    syncActivityHeight();
    new ResizeObserver(syncActivityHeight).observe(scrollHeightSource);
    window.addEventListener('resize', syncActivityHeight, { passive: true });
  }
  // Matchup indexes belong to a specific week; return to your game on week change.
  document.querySelector('#score-week')?.addEventListener('change', () => {
    const matchup = document.querySelector('#matchup-picker');
    if (matchup) matchup.value = '';
  });
  document.addEventListener('toggle', event => {
    if (!event.target.matches('.player-actions[open],.studio-player-actions[open]')) return;
    document.querySelectorAll('.player-actions[open],.studio-player-actions[open]').forEach(menu => {
      if (menu !== event.target) menu.open = false;
    });
  }, true);
  document.addEventListener('click', event => {
    if (options?.open && !options.contains(event.target)) options.open = false;
    document.querySelectorAll('.player-actions[open],.studio-player-actions[open]').forEach(menu => {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    const active = document.activeElement;
    document.querySelectorAll('.site-options[open],.player-actions[open],.studio-player-actions[open]').forEach(menu => {
      if (menu.contains(active)) menu.querySelector('summary')?.focus();
      menu.open = false;
    });
  });
})();
