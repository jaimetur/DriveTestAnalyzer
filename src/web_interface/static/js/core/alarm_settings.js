// Alarm settings, in Super Admin: the requests judged as another type than theirs, chosen from those of the last two hours by a
// name a person reads. They are kept as the lines of the text written by hand, one per request: type and address.
(() => {
  const settings = document.querySelector('[data-alarm-settings]');
  const box = settings?.querySelector('[data-alarm-exceptions]');
  if (!box) return;
  const find = (name) => settings.querySelector(`[data-alarm-${name}]`);
  const text = find('overrides');
  const TYPES = [['interactive', 'What users click'], ['analytical', 'Calculation'], ['heavy', 'Heavy work']];
  const names = new Map(JSON.parse(box.dataset.exceptions || '[]').map((item) => [item.pattern, item.name]));
  let requests = null;
  const el = (tag, className = '', value = '') => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value) node.textContent = value;
    return node;
  };
  const read = () => text.value.split('\n').map((line) => line.trim()).filter(Boolean).map((line) => {
    const [type, ...rest] = line.split(/\s+/);
    return {type, pattern: rest.join(' ')};
  });
  const write = (items) => {
    text.value = items.map((item) => `${item.type} ${item.pattern}`).join('\n');
    draw();
  };
  const chooser = (type, label, changed) => {
    const group = el('div', 'alarm-type');
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', `Type of ${label}`);
    TYPES.forEach(([key, name]) => {
      const button = el('button', `is-${key}`, name);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(key === type));
      button.addEventListener('click', () => changed(key));
      group.append(button);
    });
    return group;
  };
  // Choosing the type the tool gives it already takes the exception away.
  const choose = (pattern, type, own) => {
    const items = read().filter((item) => item.pattern !== pattern);
    write(type === own ? items : [{type, pattern}, ...items]);
  };
  const row = (name, note, type, changed, remove) => {
    const line = el('li');
    const who = el('div', 'alarm-request-name');
    who.append(el('b', '', name), el('small', '', note));
    line.append(who, chooser(type, name, changed));
    if (remove) {
      const button = el('button', 'alarm-remove', '×');
      button.type = 'button';
      button.title = 'Back to the type the tool gives it';
      button.setAttribute('aria-label', `Remove ${name}`);
      button.addEventListener('click', remove);
      line.append(button);
    }
    return line;
  };
  const drawRequests = () => {
    if (!requests) return;
    const words = find('requests-search').value.trim().toLowerCase();
    const chosen = new Map(read().map((item) => [item.pattern, item.type]));
    const shown = requests.filter((item) => !words || `${item.name} ${item.route}`.toLowerCase().includes(words));
    const list = el('ul', 'alarm-exceptions');
    list.append(...shown.slice(0, 30).map((item) => row(item.name, `${item.mean_ms >= 1000 ? `${(item.mean_ms / 1000).toFixed(1)} s` : `${item.mean_ms} ms`} on average · ${item.count} in 2 hours`,
      chosen.get(item.route) || item.type, (type) => choose(item.route, type, item.type))));
    find('requests-list').replaceChildren(list);
    find('requests-note').textContent = shown.length ? `The slowest first${shown.length > 30 ? `: 30 of ${shown.length}, search for the others` : ''}.` : 'No request of the last two hours matches.';
  };
  const draw = () => {
    const items = read();
    find('exceptions-list').replaceChildren(...items.map((item, index) => row(names.get(item.pattern) || item.pattern, item.pattern, item.type,
      (type) => write(items.map((other, at) => (at === index ? {...other, type} : other))), () => write(items.filter((_other, at) => at !== index)))));
    drawRequests();
  };
  find('exceptions-add').addEventListener('click', async () => {
    const panel = find('requests');
    panel.hidden = !panel.hidden;
    if (panel.hidden || requests) return;
    try {
      const response = await fetch('/api/super-admin/alarms/requests', {cache: 'no-store'});
      if (!response.ok) throw new Error();
      requests = (await response.json()).requests;
      requests.forEach((item) => names.set(item.route, item.name));
      draw();
    } catch (_error) {
      find('requests-note').textContent = 'The requests could not be read. Close this and try again.';
    }
  });
  find('requests-search').addEventListener('input', drawRequests);
  text.addEventListener('input', draw);
  // The limits: written by hand or chosen from the list that ▾ opens. Each percentile says how many times its goal the warning
  // and the critical limit are, and, before saving, what is wrong.
  const limits = settings.querySelector('[data-alarm-limits]');
  const offered = JSON.parse(limits.dataset.alarmLimits);
  const [least, most] = [Number(limits.dataset.min), Number(limits.dataset.max)];
  const value = (input) => (input.value.trim() ? Number(input.value.trim().replace(',', '.')) : NaN);
  let menu = null;
  const closeMenu = () => { menu?.remove(); menu = null; };
  const openMenu = (input) => {
    const again = menu?.parentElement === input.parentElement;
    closeMenu();
    if (again) return;
    menu = el('ul', 'alarm-menu');
    menu.append(...offered.map((seconds) => {
      const item = el('li');
      const button = el('button', '', `${seconds} s`);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(seconds === value(input)));
      button.addEventListener('click', () => {
        input.value = seconds;
        input.dispatchEvent(new Event('input', {bubbles: true}));
        closeMenu();
        input.focus({preventScroll: true});
      });
      item.append(button);
      return item;
    }));
    input.parentElement.append(menu);
    const current = menu.querySelector('[aria-pressed="true"]');
    if (current) menu.scrollTop = current.offsetTop - menu.clientHeight / 2;
  };
  limits.querySelectorAll('[data-alarm-choose]').forEach((button) => button.addEventListener('click', () => openMenu(button.parentElement.querySelector('input'))));
  document.addEventListener('pointerdown', (event) => { if (menu && !menu.parentElement.contains(event.target)) closeMenu(); });
  settings.addEventListener('keydown', (event) => { if (event.key === 'Escape' && menu) { event.stopPropagation(); closeMenu(); } });
  limits.querySelectorAll('[data-alarm-metric]').forEach((card) => {
    const inputs = [...card.querySelectorAll('[data-alarm-value]')];
    const times = [...card.querySelectorAll('[data-alarm-times]')];
    const [needed, slow] = card.querySelectorAll('input[type="number"]');
    const problem = el('p', 'alarm-problem');
    problem.setAttribute('role', 'alert');
    card.append(problem);
    const check = () => {
      const [goal, warning, critical] = inputs.map(value);
      [warning, critical].forEach((limit, index) => {
        const ratio = limit / goal;
        times[index].textContent = Number.isFinite(ratio) && ratio >= 1 ? `${Number(ratio.toFixed(1))} × goal` : '';
      });
      const wrong = [goal, warning, critical].some((seconds) => !(seconds >= least && seconds <= most)) ? `Write a time from ${least} to ${most} s in each.`
        : !(goal < warning && warning < critical) ? 'The goal must be under the warning, and the warning under the critical limit.'
          : Number(slow.value) > Number(needed.value) ? 'The requests over the limit cannot be more than the requests needed.' : '';
      problem.textContent = wrong;
      problem.hidden = !wrong;
      inputs[0].setCustomValidity(wrong);
    };
    card.addEventListener('input', check);
    check();
  });
  draw();
})();
