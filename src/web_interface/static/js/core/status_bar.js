// The status bar of the header (ticket #246): the background tasks running and queued (counted by app.js, which still
// draws them, now inside the panel) and, for administrators, the CPU, memory and disk the tool uses, of the whole server.
// A click opens the panel with every task and the figures of the server; on a phone it rises from the bottom.
(() => {
  const bar = document.querySelector('[data-status-bar]');
  const panel = document.querySelector('[data-status-panel]');
  if (!(bar instanceof HTMLElement) || !(panel instanceof HTMLElement)) return;
  const withServer = Boolean(document.querySelector('[data-status-server]'));
  const set = (selector, text) => document.querySelectorAll(selector).forEach((node) => { node.textContent = text; });
  const gb = (bytes) => {
    const value = Number(bytes) / 1e9;
    if (!Number.isFinite(value)) return '–';
    return value >= 100 ? `${Math.round(value).toLocaleString('en-GB')} GB` : `${value.toFixed(1)} GB`;
  };
  const percent = (value) => (Number.isFinite(Number(value)) ? Math.round(Number(value)) : null);
  const width = (node, value) => { if (node instanceof HTMLElement) node.style.width = `${Math.max(0, Math.min(100, Number(value) || 0))}%`; };

  // Open and close.
  const place = () => {
    const box = bar.getBoundingClientRect();
    panel.style.setProperty('--status-panel-top', `${Math.round(box.bottom + 8)}px`);
    panel.style.setProperty('--status-panel-right', `${Math.max(8, Math.round(window.innerWidth - box.right))}px`);
  };
  const open = (show) => {
    panel.hidden = !show;
    bar.setAttribute('aria-expanded', show ? 'true' : 'false');
    document.documentElement.classList.toggle('status-panel-open', show);
    if (show) { place(); refresh(); }
  };
  bar.addEventListener('click', (event) => { event.preventDefault(); open(panel.hidden); });
  panel.querySelector('[data-status-panel-close]')?.addEventListener('click', () => open(false));
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !panel.hidden) open(false); });
  document.addEventListener('pointerdown', (event) => {
    if (panel.hidden) return;
    const target = event.target;
    if (target instanceof Node && !panel.contains(target) && !bar.contains(target)) open(false);
  });
  window.addEventListener('resize', () => { if (!panel.hidden) place(); });
  window.addEventListener('scroll', () => { if (!panel.hidden) place(); }, {passive: true});

  // Where it stands, always in the application bar: in its lower right corner, at the end of the line of the user (under
  // the user where the bar is one line, on wide windows); beside the version where that line has no room; on a phone, in a
  // row of its own under the workspace and the user. The row of Help / App Logs / Config holds it only on a page without
  // the application bar (app.css).
  const tabsRow = bar.parentElement;
  const titleBlock = document.querySelector('.topbar .title-block');
  const titleRow = document.querySelector('.topbar .title-row');
  const appNav = document.querySelector('.topbar .topnav');
  const phone = window.matchMedia('(max-width: 640px)');
  const wide = window.matchMedia('(min-width: 1361px)');
  const lastLink = () => [...(appNav?.children || [])].filter((node) => node !== bar && node instanceof HTMLElement
    && node.getBoundingClientRect().width > 0).pop();
  const fitsInCorner = () => {
    if (wide.matches) return !titleBlock || appNav.getBoundingClientRect().height <= titleBlock.getBoundingClientRect().height + 4;
    const link = lastLink();
    if (!link) return true;
    const middle = (box) => box.top + box.height / 2;
    return Math.abs(middle(bar.getBoundingClientRect()) - middle(link.getBoundingClientRect())) < 6;
  };
  const settle = () => {
    let where = 'tabs';
    if (appNav) {
      appNav.append(bar);
      where = phone.matches ? 'row' : 'corner';
      bar.dataset.place = where;
      if (where === 'corner' && titleRow && !fitsInCorner()) where = 'title';
    }
    const home = {tabs: tabsRow, row: appNav, corner: appNav, title: titleRow}[where];
    if (home && bar.parentElement !== home) home.append(bar);
    bar.dataset.place = where;
    bar.classList.toggle('is-in-app-bar', where !== 'tabs');
    bar.dataset.placed = 'true';
    if (!panel.hidden) place();
  };
  let settling = 0;
  const settleSoon = () => { window.cancelAnimationFrame(settling); settling = window.requestAnimationFrame(settle); };
  [phone, wide].forEach((query) => { if (typeof query.addEventListener === 'function') query.addEventListener('change', settleSoon); });
  window.addEventListener('resize', settleSoon);
  settle();

  // The tasks (app.js tells how many run and wait each time it draws them).
  let lastRunning = 0;
  document.addEventListener('dta:background-tasks', (event) => {
    const running = Number(event.detail?.running) || 0;
    const queued = Number(event.detail?.queued) || 0;
    set('[data-status-value="running"]', String(running));
    set('[data-status-value="queued"]', String(queued));
    bar.classList.toggle('has-running', running > 0);
    bar.classList.toggle('has-queued', queued > 0);
    const empty = panel.querySelector('[data-status-panel-empty]');
    if (empty instanceof HTMLElement) empty.hidden = (Number(event.detail?.shown) || 0) > 0;
    if (running > lastRunning) {
      // A task that starts makes the bar pulse once (the panel stays as it was).
      bar.classList.remove('is-pulsing');
      void bar.offsetWidth;
      bar.classList.add('is-pulsing');
    }
    lastRunning = running;
  });
  bar.addEventListener('animationend', () => bar.classList.remove('is-pulsing'));

  // The figures of the server (administrators): every 5 s with the panel open, every 15 s closed, never while hidden.
  let timer = null;
  let fetching = false;
  const show = (data) => {
    if (!data || data.visible === false || !data.cpu) return;
    const cpu = data.cpu;
    const memory = data.memory || {};
    const disk = data.disk || {};
    const toolCpu = percent(cpu.tool_percent);
    const toolMemory = percent(memory.tool_percent);
    const kept = ['data', 'backups', 'postgresql'].map((key) => Number(disk[key])).filter(Number.isFinite);
    const toolDisk = kept.length && disk.total ? kept.reduce((sum, value) => sum + value, 0) / disk.total * 100 : Number(disk.percent);
    set('[data-status-value="cpu"]', toolCpu === null ? '–' : String(toolCpu));
    set('[data-status-value="memory"]', toolMemory === null ? '–' : String(toolMemory));
    set('[data-status-value="disk"]', percent(toolDisk) === null ? '–' : String(percent(toolDisk)));
    document.querySelectorAll('[data-status-gauge="cpu"]').forEach((node) => width(node, cpu.tool_percent));
    document.querySelectorAll('[data-status-gauge="memory"]').forEach((node) => width(node, memory.tool_percent));
    document.querySelectorAll('[data-status-gauge="disk"]').forEach((node) => width(node, toolDisk));
    bar.classList.toggle('is-cpu-high', Number(cpu.machine_percent) >= 85);
    bar.classList.toggle('is-memory-high', Number(memory.machine_percent) >= 90);
    bar.classList.toggle('is-disk-high', Number(disk.percent) >= 90);
    if (!withServer) return;
    set('[data-status-server-summary]', `${cpu.cores || '–'} cores · ${gb(memory.total)} memory · ${gb(disk.total)} disk`);
    set('[data-status-detail="cpu"]', `${toolCpu ?? '–'}% tool · ${percent(cpu.machine_percent) ?? '–'}% server`);
    width(document.querySelector('[data-status-bar-tool="cpu"]'), cpu.tool_percent);
    width(document.querySelector('[data-status-bar-other="cpu"]'), Number(cpu.machine_percent) - Number(cpu.tool_percent));
    const load = Array.isArray(cpu.load) && cpu.load.length ? ` · load ${cpu.load.map((value) => Number(value).toFixed(1)).join(' · ')}` : '';
    set('[data-status-note="cpu"]', `${cpu.processes || 0} processes of the tool${load}`);
    set('[data-status-detail="memory"]', `${gb(memory.tool)} tool · ${gb(memory.available)} free`);
    width(document.querySelector('[data-status-bar-tool="memory"]'), memory.tool_percent);
    width(document.querySelector('[data-status-bar-other="memory"]'), Number(memory.machine_percent) - Number(memory.tool_percent));
    set('[data-status-note="memory"]', `Tool ${toolMemory ?? '–'}% · server ${percent(memory.machine_percent) ?? '–'}% used · total ${gb(memory.total)}`);
    set('[data-status-detail="disk"]', `${gb(disk.free)} free`);
    width(document.querySelector('[data-status-bar-tool="disk"]'), toolDisk);
    width(document.querySelector('[data-status-bar-other="disk"]'), Number(disk.percent) - toolDisk);
    const parts = kept.length ? `Data ${gb(disk.data)} · backups ${gb(disk.backups)}${Number(disk.postgresql) ? ` · PostgreSQL ${gb(disk.postgresql)}` : ''} · ` : 'Sizes being measured · ';
    set('[data-status-note="disk"]', `${parts}used ${gb(disk.used)} of ${gb(disk.total)}`);
    const services = panel.querySelector('[data-status-services]');
    if (services instanceof HTMLElement) {
      const chips = Object.entries(data.services || {}).filter(([, item]) => item && item.configured).map(([name, item]) => {
        const chip = document.createElement('span');
        chip.className = `status-service ${item.available ? 'is-up' : 'is-down'}`;
        chip.textContent = `${name === 'postgresql' ? 'PostgreSQL' : name === 'redis' ? 'Redis' : name} ${item.available ? `${item.milliseconds ?? '–'} ms` : 'not answering'}`;
        return chip;
      });
      services.replaceChildren(...chips);
    }
  };
  const refresh = async () => {
    if (fetching || !withServer && !document.querySelector('[data-status-value="cpu"]')) return;
    fetching = true;
    try {
      const response = await fetch('/api/server-status', {credentials: 'same-origin', cache: 'no-store', headers: {Accept: 'application/json'}, priority: 'low'});
      if (response.ok) show(await response.json());
    } catch (_error) {
      // A figure that does not come shows the one before.
    } finally {
      fetching = false;
    }
  };
  const schedule = () => {
    if (timer !== null) window.clearTimeout(timer);
    timer = null;
    if (document.hidden || !document.querySelector('[data-status-value="cpu"]')) return;
    timer = window.setTimeout(async () => { await refresh(); schedule(); }, panel.hidden ? 15000 : 5000);
  };
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); schedule(); });
  new MutationObserver(schedule).observe(panel, {attributes: true, attributeFilter: ['hidden']});
  refresh();
  schedule();
})();
