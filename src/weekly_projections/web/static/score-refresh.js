// One timer per board. The NFL clock controls polling, even when the
// selected fantasy matchup has no starters on the field right now.
window.createScoreRefresh = (load, button, status) => {
  let timer = 0;
  let busy = false;
  let due = null;
  let message = '';
  let lastKickoff = null;
  const paused = () => document.hidden || !!document.querySelector('dialog[open]');
  const arm = () => {
    clearTimeout(timer);
    if (busy) return;
    status.textContent = paused() ? 'Score updates paused' : message;
    if (paused() || due === null) return;
    const delay = due - Date.now();
    if (delay <= 0) return run();
    timer = window.setTimeout(arm, Math.min(delay, 2147483647));
  };
  const schedule = (rows, incomplete = false) => {
    const active = rows.some(row => row.refresh_active === true);
    const starts = rows.map(row => Number(row.next_kickoff)).filter(value => value > 0);
    const kickoff = Math.min(...starts);
    due = null;
    if (active) {
      due = Date.now() + 60000;
      message = 'Live · updates every minute';
    } else if (Number.isFinite(kickoff) && (kickoff * 1000 > Date.now() || kickoff !== lastKickoff)) {
      // Allow the 30-second NFL clock cache to expire after kickoff. A cached
      // league brief can also arrive just after the scheduled game started.
      lastKickoff = kickoff;
      due = Math.max(Date.now() + 1000, kickoff * 1000 + 31000);
      message = 'Next check at kickoff · ' + new Date(kickoff * 1000).toLocaleString([], {
        weekday:'short', hour:'numeric', minute:'2-digit'
      });
    } else {
      message = 'Auto-update paused · no confirmed live game';
    }
    if (incomplete) message = 'Some scores unavailable · ' + (due === null ? 'Refresh manually' : message);
    arm();
  };
  async function run() {
    if (busy) return;
    if (paused()) { due = Date.now(); arm(); return; }
    busy = true;
    clearTimeout(timer);
    button.disabled = true;
    status.textContent = 'Checking scores…';
    try {
      const {rows, incomplete} = await load(paused);
      schedule(rows, incomplete);
      // Finish an interrupted pass as soon as the tab or dialog permits it.
      if (paused()) due = Date.now();
    } catch (_) {
      schedule([], true);
    } finally {
      busy = false;
      button.disabled = false;
      arm();
    }
  }
  button.addEventListener('click', run);
  document.addEventListener('visibilitychange', arm);
  document.addEventListener('close', arm, true);
  return {run, schedule};
};
