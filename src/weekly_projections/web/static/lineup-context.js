// Optional stats update text only. Edits, kickoff locks and the draft stay intact.
window.lineupContextReady = (async () => {
  const form = document.querySelector('#studio-form, #lineup-form');
  if (!form) return;
  const studio = form.id === 'studio-form';
  const rows = form.querySelectorAll('[data-studio-player], [data-lineup-player]');
  if (!rows.length) return;
  const query = new URLSearchParams({
    league: form.elements.league_id.value, week: form.elements.week.value,
    view: studio ? 'studio' : 'classic',
  });
  const points = value => Number.isFinite(value) ? value.toFixed(1) : '—';
  try {
    const response = await fetch(`/api/lineup-context?${query}`, {signal: AbortSignal.timeout(30000)});
    if (!response.ok) return;
    const data = await response.json();
    const recent = form.querySelector('[data-median-window]');
    if (recent && data.median_window) recent.textContent = `recent ${data.median_window}W`;
    const reference = form.querySelector('[data-espn-reference]');
    if (reference && data.espn_source) reference.textContent = ` · ${data.espn_source} reference`;
    for (const row of rows) {
      const stats = data.players[row.dataset.playerId];
      if (!stats) continue;
      const median = row.querySelector('[data-median]');
      median.textContent = (studio ? '' : `MED${data.median_window || ''} `) + points(stats.median);
      const matchup = stats.strength;
      if (matchup) {
        const badge = document.createElement('small');
        badge.textContent = `${matchup.label} · #${matchup.rank}/${matchup.teams}`;
        if (!studio) {
          badge.classList.add('opponent-strength', matchup.tone);
          badge.textContent += ` · ${points(matchup.points_allowed)} pts allowed`;
        }
        row.querySelector(studio ? '.studio-matchup-column' : '.roster-game').append(badge);
      }
      if (studio) continue;
      row.querySelector('[data-ytd]').textContent = 'YTD ' + points(stats.ytd);
      row.querySelector('[data-avg]').textContent = 'AVG ' + points(stats.avg);
      const labels = [];
      if (Number.isFinite(stats.espn)) labels.push('ESPN #' + points(stats.espn));
      if (Number.isFinite(stats.ml)) labels.push('ML ' + points(stats.ml));
      if (labels.length) {
        const line = document.createElement('small');
        line.className = 'projection-reference-line';
        line.textContent = labels.join(' · ');
        row.querySelector('.editor-player-projection').append(line);
      }
    }
  } catch {
    // Keep unavailable values as dashes and let Studio load usage independently.
  }
})();
