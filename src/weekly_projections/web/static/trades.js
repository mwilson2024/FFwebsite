(() => {
  const partnerForm = document.querySelector('.trade-selectors');
  partnerForm?.querySelector('select[name="target"]')?.addEventListener('change', () => partnerForm.requestSubmit());
  partnerForm?.addEventListener('submit', () => {
    const button = partnerForm.querySelector('button');
    button.textContent = 'Loading team…'; button.disabled = true;
  });
  document.querySelector('.trade-selectors select[name="league"]')?.addEventListener('change', () => {
    document.querySelector('.trade-selectors select[name="target"]').value = '';
  });
  const form = document.querySelector('#trade-builder');
  if (!form) return;
  const button = form.querySelector('#review-trade');
  const update = () => {
    const counts = ['give', 'receive'].map(side => {
      const count = form.querySelectorAll(`input[name="${side}"]:checked, input[name="${side}_asset"]:checked`).length;
      form.querySelector(`[data-count="${side}"]`).textContent = `${count} selected`;
      return count;
    });
    const players = {};
    for (const side of ['give', 'receive']) {
      const selected = [...form.querySelectorAll(`input[name="${side}"]:checked, input[name="${side}_asset"]:checked`)];
      const names = selected.map(input => input.closest('.trade-player')?.querySelector('strong')?.textContent ||
        input.closest('label')?.querySelector('strong')?.textContent || input.value);
      const label = side === 'give' ? 'You send' : 'You receive';
      form.querySelector(`[data-package="${side}"]`).textContent = `${label} · ${names.join(', ') || 'None'}`;
      players[side] = selected.filter(input => input.name === side);
    }
    const compare = form.querySelector('[data-trade-compare]');
    compare.hidden = players.give.length !== 1 || players.receive.length !== 1;
    if (!compare.hidden) {
      const params = new URLSearchParams({league:form.elements.league.value,view:'compare',
        p1:players.receive[0].value,p2:players.give[0].value});
      const week = form.querySelector('[data-player-card]')?.dataset.week;
      if (week) params.set('week',week);
      compare.href = '/watchlist?' + params;
    }
    button.disabled = counts.some(count => !count);
    form.querySelector('#trade-selection-status').textContent = button.disabled
      ? 'Choose at least one player or draft pick from each team.'
      : `You send ${counts[0]} asset${counts[0] === 1 ? '' : 's'} and receive ${counts[1]}. Ready to review.`;
  };
  form.addEventListener('change', update);
  form.addEventListener('submit', event => {
    update();
    if (button.disabled) event.preventDefault();
  });
  update();
})();
