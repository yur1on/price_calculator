(() => {
  const root = document.querySelector('.crm-repair-view');
  if (!root) return;
  const tabs = [...root.querySelectorAll('[data-repair-tab]')];
  const panels = [...root.querySelectorAll('[data-repair-panel]')];
  root.querySelector('[data-repair-tabs]').setAttribute('role', 'tablist');
  function selectTab(tab, focus = false) {
    tabs.forEach(item => {
      const active = item === tab;
      item.setAttribute('aria-selected', String(active));
      item.tabIndex = active ? 0 : -1;
    });
    panels.forEach(panel => { panel.hidden = panel.id !== tab.dataset.repairTab; });
    if (focus) tab.focus();
  }
  tabs.forEach((tab, index) => {
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', tab.dataset.repairTab);
    tab.addEventListener('click', () => selectTab(tab));
    tab.addEventListener('keydown', event => {
      let next;
      if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
      if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
      if (event.key === 'Home') next = 0;
      if (event.key === 'End') next = tabs.length - 1;
      if (next !== undefined) { event.preventDefault(); selectTab(tabs[next], true); }
    });
  });
  panels.forEach(panel => panel.setAttribute('role', 'tabpanel'));
  selectTab(tabs[0]);
  root.addEventListener('click', async event => {
    const button = event.target.closest('[data-copy-number]');
    if (!button) return;
    const result = root.querySelector('[data-copy-result]');
    try { await navigator.clipboard.writeText(button.dataset.copyNumber); result.textContent = 'Номер скопирован'; }
    catch (_) { result.textContent = `Номер ремонта: ${button.dataset.copyNumber}`; }
  });
  // Read updated totals from existing server HTML; never calculate finance in JS.
  document.addEventListener('htmx:afterSwap', async event => {
    if (event.detail.target?.id !== 'crm-order-parts') return;
    try {
      const response = await fetch(window.location.href, {credentials: 'same-origin'});
      if (!response.ok) return;
      const html = new DOMParser().parseFromString(await response.text(), 'text/html');
      const summary = html.querySelector('.repair-financial-summary');
      if (summary) root.querySelector('.repair-financial-summary').replaceWith(summary);
    } catch (_) { /* A regular reload still restores the server values. */ }
  });
})();
