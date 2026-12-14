(() => {
  // Home injects the same alert panel after the rest of the page is ready.
  const undoRows = new WeakMap();
  function updateCounts(panel) {
    const active = panel.querySelector('[data-active-alerts]');
    const count = active.querySelectorAll('[data-alert-id]').length;
    panel.dataset.briefingAlerts = String(count);
    panel.querySelector('[data-alert-count]').textContent = count;
    panel.querySelector('[data-alert-empty]').hidden = !!active.children.length;
    const bulk = panel.querySelector('[data-bulk]');
    if (bulk) bulk.hidden = count < 2;
    const read = panel.querySelector('[data-read-alerts]');
    if (read) {
      read.closest('details').hidden = !read.children.length;
      panel.querySelector('[data-read-count]').textContent = read.children.length;
      document.body.dataset.insightAlertCount = String(count);
      if ('setAppBadge' in navigator) {
        (count ? navigator.setAppBadge(count) : navigator.clearAppBadge()).catch(() => {});
      }
    }
  }

  document.addEventListener('submit', async event => {
    const form = event.target.closest('[data-alert-action]');
    if (!form) return;
    event.preventDefault();
    const panel = form.closest('.alert-list');
    if (panel.getAttribute('aria-busy') === 'true') return;
    const active = panel.querySelector('[data-active-alerts]');
    const read = panel.querySelector('[data-read-alerts]');
    const undo = panel.querySelector('[data-alert-action="undo"]');
    const feedback = panel.querySelector('[data-feedback]');
    const operation = form.dataset.alertAction;
    const rows = operation.endsWith('-all') ? [...active.querySelectorAll('[data-alert-id]')] :
      [form.closest('[data-alert-id]')];
    const data = new FormData(form);
    if (operation.endsWith('-all')) {
      data.delete('action_id');
      rows.forEach(row => data.append('action_id', row.dataset.alertId));
    }
    panel.setAttribute('aria-busy', 'true');
    const buttons = panel.querySelectorAll('button');
    buttons.forEach(button => { button.disabled = true; });
    try {
      const response = await fetch(form.action, {
        method:'POST', headers:{Accept:'application/json'}, body:data,
        signal:AbortSignal.timeout(12000), redirect:'error'
      });
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (!result.ok) throw new Error();
      if (operation === 'undo') {
        for (const [marker, row] of undoRows.get(panel)) marker.replaceWith(row);
        undoRows.delete(panel);
        undo.hidden = true;
        feedback.textContent = 'Dismissal undone.';
      } else if (result.undo) {
        for (const [marker] of undoRows.get(panel) || []) marker.remove();
        undoRows.set(panel, rows.map(row => {
          const marker = document.createComment('dismissed');
          row.replaceWith(marker);
          return [marker, row];
        }));
        undo.elements.token.value = result.undo;
        undo.hidden = false;
        feedback.textContent = rows.length === 1 ? 'Alert dismissed.' : 'Alerts dismissed.';
      } else {
        rows.forEach(row => {
          row.querySelector('[data-alert-action="acknowledge"]').remove();
          if (read) read.prepend(row);
          else row.remove();
        });
        feedback.textContent = undo.hidden ? 'Marked read.' : 'Marked read. Undo the last dismissal?';
      }
      updateCounts(panel);
      panel.querySelector('[data-alert-title]').focus({preventScroll:true});
    } catch {
      feedback.textContent = 'Could not verify this change. Refresh to check your alerts.';
    } finally {
      panel.removeAttribute('aria-busy');
      buttons.forEach(button => { button.disabled = false; });
    }
  });
})();
