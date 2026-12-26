(() => {
  const icons = {
    accepted: 'fa-inbox', diagnostic: 'fa-magnifying-glass', approval: 'fa-comment-dots',
    repair: 'fa-screwdriver-wrench', waiting_part: 'fa-box', ready: 'fa-check',
    issued: 'fa-circle-check', canceled: 'fa-xmark'
  };
  let opened = null;
  function icon(status, extra = '') {
    const node = document.createElement('i');
    node.className = `fa-solid ${icons[status] || 'fa-circle-info'} ${extra}`;
    node.setAttribute('aria-hidden', 'true');
    return node;
  }
  function close(focus = false) {
    if (!opened) return;
    const {trigger, menu} = opened;
    menu.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
    opened = null;
    if (focus && trigger.isConnected) trigger.focus();
  }
  function enhance(host) {
    if (host.dataset.statusReady || !host.closest('.repair-header')) return;
    host.dataset.statusReady = '1';
    const native = host.querySelector('select[name="status"]');
    const form = native?.form;
    const options = native ? [...native.options].filter(option => option.value && !option.disabled) : [];
    const current = host.dataset.repairStatus;
    const label = host.dataset.statusLabel;
    const trigger = document.createElement('button');
    trigger.type = 'button'; trigger.className = 'crm-status-trigger';
    trigger.append(icon(current));
    const text = document.createElement('span');text.textContent = label;trigger.append(text);
    host.classList.add('crm-status-enhanced');
    if (!form || options.length === 0) {
      trigger.disabled = true;
      if (form) { native.hidden = true; native.classList.add('crm-status-native'); form.append(trigger); }
      else { host.querySelector('.crm-badge')?.replaceWith(trigger); }
      return;
    }
    const menu = document.createElement('div');
    menu.className = 'crm-status-menu';menu.hidden = true;
    menu.id = `${native.id}-menu`;
    menu.setAttribute('role', 'menu');menu.setAttribute('aria-label', 'Статус ремонта');
    trigger.setAttribute('aria-haspopup', 'menu');trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-controls', menu.id);
    const chevron = document.createElement('span');
    chevron.className = 'crm-status-chevron';chevron.setAttribute('aria-hidden', 'true');trigger.append(chevron);
    const entries = [{value: current, text: label}, ...options.map(option => ({value: option.value, text: option.text}))];
    entries.forEach(entry => {
      const button = document.createElement('button');button.type = 'button';button.className = 'crm-status-option';
      button.dataset.repairStatus = entry.value;button.tabIndex = -1;
      button.setAttribute('role', 'menuitemradio');button.setAttribute('aria-checked', String(entry.value === current));
      button.append(icon(entry.value, 'crm-status-icon'));
      const name = document.createElement('span');name.textContent = entry.text;button.append(name);
      if (entry.value === current) {
        button.append(icon('ready', 'crm-status-check'));
        button.setAttribute('aria-disabled', 'true');
      }
      button.addEventListener('click', () => {
        close(true);
        if (entry.value === current) return;
        // Existing select, onchange, form, CSRF and HTMX remain authoritative.
        native.value = entry.value;
        native.dispatchEvent(new Event('change', {bubbles: true}));
      });
      menu.append(button);
    });
    function show(last = false) {
      close();menu.hidden = false;trigger.setAttribute('aria-expanded', 'true');
      opened = {host, trigger, menu};menu.style.left = '0px';
      const rect = menu.getBoundingClientRect();
      let shift = Math.min(0, window.innerWidth - 12 - rect.right);
      if (rect.left + shift < 12) shift += 12 - (rect.left + shift);
      menu.style.left = `${shift}px`;
      const buttons = menu.querySelectorAll('button');buttons[last ? buttons.length - 1 : 0].focus();
    }
    trigger.addEventListener('click', () => opened?.host === host ? close() : show());
    trigger.addEventListener('keydown', event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault();show(event.key === 'ArrowUp'); }
    });
    menu.addEventListener('keydown', event => {
      const buttons = [...menu.querySelectorAll('button')];
      const index = buttons.indexOf(document.activeElement);let next;
      if (event.key === 'ArrowDown') next = (index + 1) % buttons.length;
      if (event.key === 'ArrowUp') next = (index + buttons.length - 1) % buttons.length;
      if (event.key === 'Home') next = 0;
      if (event.key === 'End') next = buttons.length - 1;
      if (next !== undefined) { event.preventDefault();buttons[next].focus(); }
      if (event.key === 'Tab') close(true);
    });
    form.append(trigger, menu);native.classList.add('crm-status-native');native.hidden = true;
  }
  function initialize() {
    document.querySelectorAll('[data-crm-status]').forEach(enhance);
    document.querySelectorAll('.crm-work-card__head .crm-badge[data-repair-status]').forEach(badge => {
      if (badge.querySelector('.crm-status-badge-icon')) return;
      badge.prepend(icon(badge.dataset.repairStatus, 'crm-status-badge-icon'));
    });
  }
  document.addEventListener('pointerdown', event => { if (opened && !opened.host.contains(event.target)) close(); });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && opened) { event.preventDefault();close(true); }
  });
  window.addEventListener('resize', () => close());
  document.addEventListener('htmx:afterSwap', initialize);
  document.addEventListener('htmx:historyRestore', initialize);
  initialize();
})();
