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
    const value = Number(bytes) / 1024 ** 3;
    if (!Number.isFinite(value)) return '–';
    return `${value.toFixed(1)} GB`;
  };
  // Use binary units throughout, including small service volumes.
  const size = (bytes) => {
    const value = Number(bytes);
    if (!Number.isFinite(value)) return '–';
    if (value < 1024) return `${Math.round(value)} B`;
    if (value < 1024 ** 2) return `${Math.round(value / 1024)} KB`;
    return value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(1)} GB` : `${Math.round(value / 1024 ** 2).toLocaleString('en-GB')} MB`;
  };
  const percent = (value) => (Number.isFinite(Number(value)) ? Math.round(Number(value)) : null);
  // A time said as a person reads it: 25 ms, 1.1 s, 16 s, 2 min 31 s.
  const duration = (milliseconds) => {
    const value = Number(milliseconds);
    if (!Number.isFinite(value)) return '–';
    if (value < 1000) return `${Math.round(value)} ms`;
    if (value < 10000) return `${(value / 1000).toFixed(1)} s`;
    if (value < 60000) return `${Math.round(value / 1000)} s`;
    const seconds = Math.round(value / 1000);
    return `${Math.floor(seconds / 60)} min${seconds % 60 ? ` ${seconds % 60} s` : ''}`;
  };
  const width = (node, value) => { if (node instanceof HTMLElement) node.style.width = `${Math.max(0, Math.min(100, Number(value) || 0))}%`; };
  // The figures of a line of a list: the time and how many times, each in its column (the times stay aligned whatever
  // the number of digits of the count).
  const figures = (node, time, count) => {
    const timeNode = document.createElement('span');
    timeNode.className = 'status-slowest-time';
    timeNode.textContent = time;
    const countNode = document.createElement('span');
    countNode.className = 'status-slowest-count';
    countNode.textContent = `×${count}`;
    node.replaceChildren(timeNode, countNode);
  };

  // Open and close.
  const place = () => {
    // Under the bar, its right edge with the bar's, moved left no further than the window lets it (the bar stands in the
    // middle of the application bar, and the panel is wider than the room at its left on smaller windows).
    const box = bar.getBoundingClientRect();
    const wide = panel.hidden ? 0 : panel.getBoundingClientRect().width;
    const right = Math.round(window.innerWidth - box.right);
    panel.style.setProperty('--status-panel-top', `${Math.round(box.bottom + 8)}px`);
    panel.style.setProperty('--status-panel-right', `${Math.max(8, Math.min(right, Math.round(window.innerWidth - wide - 8)))}px`);
  };
  // On a phone the panel is a sheet over the page: the page under it stays still while it is open (app.css,
  // .status-panel-open: a scroll that reached the end of the panel moved the page), and dragging the sheet down closes it.
  const sheet = window.matchMedia('(max-width: 640px), (orientation: landscape) and (max-width: 1024px) and (max-height: 600px)');
  // Keep the full breakdown outside the scrolling sheet, even over an almost empty bar.
  let activeTip = null;
  const hideTip = () => {
    if (activeTip) activeTip.hidden = true;
    activeTip = null;
  };
  panel.querySelectorAll('.usage-target').forEach((target) => {
    const tip = document.getElementById(target.getAttribute('aria-describedby'));
    if (!tip) return;
    document.body.append(tip);
    const reveal = () => {
      hideTip();
      activeTip = tip;
      tip.hidden = false;
      const box = target.getBoundingClientRect();
      const left = box.left + (box.width - tip.offsetWidth) / 2;
      const above = box.top - tip.offsetHeight - 8;
      tip.style.left = `${Math.max(8, Math.min(left, window.innerWidth - tip.offsetWidth - 8))}px`;
      tip.style.top = `${Math.max(8, above >= 8 ? above : Math.min(box.bottom + 8, window.innerHeight - tip.offsetHeight - 8))}px`;
    };
    const dismiss = () => { if (activeTip === tip) hideTip(); };
    target.addEventListener('pointerenter', (event) => { if (event.pointerType !== 'touch') reveal(); });
    target.addEventListener('pointerleave', (event) => { if (event.pointerType !== 'touch') dismiss(); });
    target.addEventListener('focus', reveal);
    target.addEventListener('click', reveal);
    target.addEventListener('blur', dismiss);
  });
  window.addEventListener('scroll', hideTip, true);
  window.addEventListener('resize', hideTip);
  const open = (show) => {
    if (!show) hideTip();
    panel.hidden = !show;
    bar.setAttribute('aria-expanded', show ? 'true' : 'false');
    document.documentElement.classList.toggle('status-panel-open', show);
    if (show) { place(); refresh(); }
  };
  // Its table, here and in Super Admin › Alarms, comes with the hours in UTC: they are said in the local time of who
  // opens it, a day apart from the other where the local day changes, with the UTC hour on hover.
  const localHours = (root) => {
    let previous = '';
    root.querySelectorAll('[data-server-hour]').forEach((cell) => {
      const at = new Date(cell.dataset.serverHour);
      if (Number.isNaN(at.getTime())) return;
      const day = at.toLocaleDateString('en-GB', {day: 'numeric', month: 'short'});
      cell.title = `${cell.textContent.trim().slice(0, 5)} UTC`;
      cell.querySelector('b').textContent = at.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
      cell.querySelector('small').textContent = day;
      cell.closest('tr').classList.toggle('is-new-day', Boolean(previous) && day !== previous);
      previous = day;
    });
    root.querySelectorAll('[data-server-hours-title]').forEach((title) => {
      title.textContent = 'Hour';
      title.title = 'In your local time; the UTC hour shows over each one';
    });
  };
  localHours(document);
  // The last 24 hours of the server, hour by hour, in a dialog of their own (administrators).
  let openingHours = false;
  const openHours = async (failed) => {
    if (openingHours) return;
    openingHours = true;
    try {
      const response = await fetch('/api/server-status/last-24-hours', {credentials: 'same-origin', cache: 'no-store'});
      if (!response.ok) throw new Error();
      const dialog = document.createElement('dialog');
      dialog.className = 'server-hours-dialog';
      dialog.setAttribute('aria-labelledby', 'server-hours-title');
      dialog.innerHTML = `<header><div><h2 id="server-hours-title">Last 24 Hours</h2><p>The figures of the server, hour by hour</p></div><button type="button" aria-label="Close">×</button></header><div class="server-hours-body">${await response.text()}</div>`;
      localHours(dialog);
      dialog.querySelector('header button').addEventListener('click', () => dialog.close());
      dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
      dialog.addEventListener('close', () => dialog.remove());
      closeByDragging(dialog, {handle: 'header', scroller: dialog.querySelector('.server-hours-body'), close: () => dialog.close()});
      open(false);
      document.body.append(dialog);
      dialog.showModal();
    } catch (_error) {
      failed();
    } finally {
      openingHours = false;
    }
  };
  const hoursButton = panel.querySelector('[data-status-hours-open]');
  const openHoursFromPanel = () => openHours(() => { hoursButton.textContent = 'Could not be read. Try again'; });
  hoursButton?.addEventListener('click', openHoursFromPanel);
  // Dragged down from its grip or its header (``handle``), or from its content (``scroller``) scrolled to the top, a sheet
  // follows the finger and closes when let go far or fast enough; otherwise it goes back. Dragged to a side, its content scrolls.
  const closeByDragging = (element, {handle, scroller, enabled = () => true, close}) => {
    let drag = null;
    element.addEventListener('touchstart', (event) => {
      if (!enabled() || event.touches.length !== 1) { drag = null; return; }
      const target = event.target instanceof Element ? event.target : null;
      drag = {x: event.touches[0].clientX, y: event.touches[0].clientY, at: performance.now(), dy: 0, speed: 0, moving: false,
              fromTop: Boolean(target?.closest(handle))};
    }, {passive: true});
    element.addEventListener('touchmove', (event) => {
      if (!drag) return;
      const dy = event.touches[0].clientY - drag.y;
      if (!drag.moving) {
        const dx = Math.abs(event.touches[0].clientX - drag.x);
        if (Math.max(dx, Math.abs(dy)) < 6) return;
        if (dy < dx || !(drag.fromTop || scroller.scrollTop <= 0)) { drag = null; return; }
        drag.moving = true;
        element.style.transition = 'none';
      }
      event.preventDefault();
      const now = performance.now();
      drag.speed = (Math.max(0, dy) - drag.dy) / Math.max(1, now - drag.at);
      drag.at = now;
      drag.dy = Math.max(0, dy);
      element.style.transform = `translateY(${drag.dy}px)`;
    }, {passive: false});
    const letGo = () => {
      const ended = drag;
      drag = null;
      if (!ended?.moving) return;
      element.style.transition = 'transform .18s ease';
      // (A finger held still before letting go is no flick.)
      const speed = performance.now() - ended.at > 120 ? 0 : ended.speed;
      if (ended.dy > Math.min(120, element.offsetHeight * 0.25) || speed > 0.5) {
        element.style.transform = `translateY(${window.innerHeight}px)`;
        window.setTimeout(() => { close(); element.style.transform = ''; element.style.transition = ''; }, 180);
      } else {
        element.style.transform = '';
        window.setTimeout(() => { element.style.transition = ''; }, 200);
      }
    };
    element.addEventListener('touchend', letGo);
    element.addEventListener('touchcancel', letGo);
  };
  closeByDragging(panel, {handle: '.status-panel-grip, .status-panel-header', scroller: panel, enabled: () => sheet.matches, close: () => open(false)});
  bar.addEventListener('click', (event) => {
    event.preventDefault();
    // (The response times open their last 24 hours; the panel, with its own button for them, when they cannot be read.)
    if (event.target instanceof Element && event.target.closest('[data-status-times]')) openHours(() => open(true));
    else open(panel.hidden);
  });
  panel.querySelector('[data-status-panel-close]')?.addEventListener('click', () => open(false));
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || panel.hidden) return;
    if (activeTip) hideTip();
    else open(false);
  });
  document.addEventListener('pointerdown', (event) => {
    if (panel.hidden) return;
    const target = event.target;
    if (activeTip && !target.closest?.('.usage-target')) hideTip();
    // (By the path of the touch: a chart draws itself again when touched, and what was touched is no longer in the panel.)
    const path = event.composedPath();
    if (!path.includes(panel) && !path.includes(bar)) open(false);
  });
  window.addEventListener('resize', () => { if (!panel.hidden) place(); });
  window.addEventListener('scroll', () => { if (!panel.hidden) place(); }, {passive: true});

  // Where it stands, always in the application bar: between the workspace switcher and the user, the user and the
  // buttons at its right always at the right end. On wide windows in the line of the name, the switcher right after the
  // version (without "Active workspace:" when the whole line has no room); else all three in a second line (the switcher
  // without "Active workspace:" and the bar smaller when needed); where even that line has no room, the switcher and the
  // bar in the line of the name and the user alone in the second; at the right of the version, in its line, where the
  // line of the user has no room at all;
  // else (and on a phone) in a row of its own under the workspace and the user. The row of Help / App Logs / Config holds
  // it only on a page without the application bar (app.css).
  const tabsRow = bar.parentElement;
  const topbar = document.querySelector('.topbar');
  const titleBlock = document.querySelector('.topbar .title-block');
  const titleRow = document.querySelector('.topbar .title-row');
  const appNav = document.querySelector('.topbar .topnav');
  const switcher = appNav?.querySelector('.topnav-workspace-switcher');
  const phone = window.matchMedia('(max-width: 640px)');
  const narrow = window.matchMedia('(max-width: 900px), (orientation: landscape) and (max-width: 1024px) and (max-height: 600px)');
  const oneLine = window.matchMedia('(min-width: 1361px)');
  const shown = (node) => node instanceof HTMLElement && node.getBoundingClientRect().width > 0;
  const apart = (one, other) => one.right <= other.left || one.left >= other.right || one.bottom <= other.top || one.top >= other.bottom;
  const items = () => [...appNav.children].filter((node) => node !== bar && node !== switcher && shown(node));
  const clearOfOthers = () => {
    // Nothing of the application bar over the workspace switcher (centred over a bar of one line) or the title.
    const floating = switcher && getComputedStyle(switcher).position === 'absolute' ? switcher : null;
    const others = [bar.parentElement === titleRow ? null : titleBlock, floating].filter(shown).map((node) => node.getBoundingClientRect());
    const right = topbar.getBoundingClientRect().right + 1;
    return [bar, ...items()].every((node) => {
      const box = node.getBoundingClientRect();
      return box.right <= right && others.every((other) => apart(box, other));
    });
  };
  const inLineOfUser = () => {
    const last = items().pop();
    const middle = (rect) => rect.top + rect.height / 2;
    return !last || Math.abs(middle(bar.getBoundingClientRect()) - middle(last.getBoundingClientRect())) <= 6;
  };
  const middle = (node) => { const rect = node.getBoundingClientRect(); return rect.top + rect.height / 2; };
  // (The switcher and the bar in the line of the name, the user and its buttons in one line under it.)
  const lifted = () => {
    const name = titleRow?.getBoundingClientRect();
    const user = appNav.querySelector('.topnav-user-control');
    const last = items().pop();
    return Boolean(name && switcher && shown(switcher) && shown(user) && last)
      && middle(switcher) > name.top && middle(switcher) < name.bottom && Math.abs(middle(bar) - middle(switcher)) <= 6
      && user.getBoundingClientRect().top >= name.bottom && Math.abs(middle(last) - middle(user)) <= 6 && clearOfOthers();
  };
  // The goals of the response times (the limits are those of Super Admin → Alarms) and the gauges: figures only, no text
  // of anybody, so they are written as markup.
  const LEVELS = ['goal', 'above-goal', 'warning', 'critical'];
  const LEVEL_NAMES = {goal: 'On target', 'above-goal': 'Above goal', warning: 'Warning', critical: 'Critical'};
  const gauge = (value, least, marks, level, label) => {
    // (Cut, not rounded: 94.96% is not yet 95%.)
    const figure = Math.floor(Number(value) * 10) / 10;
    const turn = (share) => Math.PI * (1 - Math.max(0, Math.min(1, (share - least) / (100 - least))));
    const at = (share, radius) => `${(50 + radius * Math.cos(turn(share))).toFixed(2)} ${(48 - radius * Math.sin(turn(share))).toFixed(2)}`;
    const arc = (to) => `M${at(least, 38)} A38 38 0 0 1 ${at(to, 38)}`;
    return `<svg class="is-${level}" viewBox="0 -3 100 63" role="img" aria-label="${figure}% ${label}: ${LEVEL_NAMES[level]}">`
      + `<path class="status-gauge-track" d="${arc(100)}"/>${figure > least ? `<path class="status-gauge-value" d="${arc(figure)}"/>` : ''}`
      + marks.map(([mark, name]) => `<path class="status-gauge-mark is-${name}" d="M${at(mark, 45)} L${at(mark, 50)}"/>`).join('')
      + `<text x="50" y="46">${figure}%</text><text class="status-gauge-end" x="12" y="58">${least}</text><text class="status-gauge-end" x="88" y="58">100</text></svg><small>${label}</small>`;
  };
  // A percentile of a type of action: its time on a bar with marks at its goal and at the limits of its alarms.
  const goalRow = (goal) => {
    const seconds = (value) => `${Number(value) / 1000} s`;
    const most = Number(goal.critical_ms) * 1.2;
    const place = (value) => Math.min(100, 100 * Number(value) / most).toFixed(1);
    const marks = [['goal', goal.goal_ms], ['warning', goal.warning_ms], ['critical', goal.critical_ms]];
    const known = goal.value_ms !== null && goal.value_ms !== undefined;
    const limits = `p${Number(goal.percent)}: the time within which ${Number(goal.percent)} of every 100 actions were done. Goal under ${seconds(goal.goal_ms)} · Warning from ${seconds(goal.warning_ms)} · Critical from ${seconds(goal.critical_ms)}`;
    return `<div class="status-goal${known ? ` is-${goal.level}` : ''}" title="${limits}"><span>p${Number(goal.percent)}</span>`
      + `<div><div class="status-goal-bar">${known ? `<i style="width:${place(goal.value_ms)}%"></i>` : ''}${marks.map(([name, value]) => `<s class="is-${name}" style="left:${place(value)}%"></s>`).join('')}</div>`
      + `<div class="status-goal-scale">${marks.filter(([, value], index) => !index || place(value) - place(marks[index - 1][1]) > 12).map(([, value]) => `<span style="left:${place(value)}%">${seconds(value)}</span>`).join('')}</div></div>`
      // (Cut, not rounded: 94.96% is not yet 95%.)
      + `<div class="status-goal-figure"><b>${known ? duration(goal.value_ms) : '–'}</b><small>${known ? `${Math.floor(Number(goal.within_percent) * 10) / 10}% in goal` : ''}</small></div></div>`;
  };
  // How many each list of the server shows (the caches that saved the most; what Redis holds is shown whole).
  const LISTED = 5;
  // The p95 of a type of action minute by minute, a column each, in the colours of its levels. The height says where the
  // time stands among the limits (goal, Warning, Critical, each at its own height), so a very slow minute does not flatten
  // the others. The pointer (or a finger) shows the figures of a minute.
  const drawResponses = (block, timeline, goal) => {
    block.responseTimeline = timeline;
    block.responseGoal = goal;
    if (!goal || !timeline.length) return;
    const pointed = block.responsePointed;
    const index = pointed === undefined ? null : Math.min(timeline.length - 1, Math.floor(pointed * timeline.length));
    const minute = index === null ? null : timeline[index];
    const time = (at) => new Date(Number(at) * 1000).toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
    const has = (item) => item.p95_ms !== null && item.p95_ms !== undefined;
    const steps = [[0, 6], [Number(goal.goal_ms), 45], [Number(goal.warning_ms), 70], [Number(goal.critical_ms), 88], [4 * Number(goal.critical_ms), 100]];
    const height = (value) => {
      const next = steps.findIndex(([limit]) => value < limit);
      if (next < 0) return 100;
      const [low, from] = steps[next - 1];
      const [high, to] = steps[next];
      return from + (to - from) * (value - low) / (high - low);
    };
    const level = (value) => (value >= goal.critical_ms ? 'critical' : value >= goal.warning_ms ? 'warning' : value >= goal.goal_ms ? 'above-goal' : 'goal');
    const worst = timeline.filter(has).reduce((most, item) => (!most || item.p95_ms > most.p95_ms ? item : most), null);
    const said = minute ? (has(minute) ? `${duration(minute.p95_ms)} · p99 ${duration(minute.p99_ms)}` : 'no actions')
      : worst ? `${duration(worst.p95_ms)} at ${time(worst.at)}` : '';
    const shown = minute || worst;
    block.innerHTML = `<div class="status-response-head"><span>${minute ? 'p95 of that minute' : 'Slowest minute (p95)'}</span><b${shown && has(shown) ? ` class="is-${level(shown.p95_ms)}"` : ''}>${said}</b></div>`
      + `<div class="status-response-plot" role="img" aria-label="p95 of each of the last ${timeline.length} minutes${said ? `: ${said}` : ''}">`
      + timeline.map((item, at) => (has(item) ? `<i class="is-${level(item.p95_ms)}${at === index ? ' is-pointed' : ''}" style="height:${height(Number(item.p95_ms)).toFixed(1)}%"></i>`
        : `<i class="is-empty${at === index ? ' is-pointed' : ''}"></i>`)).join('')
      + `<s title="Goal: ${Number(goal.goal_ms) / 1000} s"></s></div>`
      + `<div class="status-response-axis"><span>${time(timeline[0].at)}</span><span>${minute ? `${time(minute.at)} · ${Number(minute.count).toLocaleString('en-GB')} action${Number(minute.count) === 1 ? '' : 's'}` : 'dashed: goal'}</span><span>now</span></div>`;
    if (block.dataset.statusHover) return;
    block.dataset.statusHover = '1';
    const point = (event) => {
      const box = block.querySelector('.status-response-plot')?.getBoundingClientRect();
      if (!box?.width) return;
      block.responsePointed = Math.max(0, Math.min(1, (event.clientX - box.left) / box.width));
      drawResponses(block, block.responseTimeline, block.responseGoal);
    };
    const leave = () => {
      if (block.responsePointed === undefined) return;
      block.responsePointed = undefined;
      drawResponses(block, block.responseTimeline, block.responseGoal);
    };
    block.addEventListener('pointerdown', point);
    block.addEventListener('pointermove', (event) => { if (event.pointerType !== 'touch' || event.buttons) point(event); });
    block.addEventListener('pointerleave', (event) => { if (event.pointerType !== 'touch') leave(); });
    document.addEventListener('pointerdown', (event) => {
      if (event.pointerType === 'touch' && !(event.target instanceof Node && block.contains(event.target))) leave();
    }, true);
  };
  const layouts = [
    {name: 'inline', when: () => oneLine.matches, fits: () => inLineOfUser() && clearOfOthers()},
    {name: 'inline', compact: true, when: () => oneLine.matches, fits: () => inLineOfUser() && clearOfOthers()},
    {name: 'corner', row: true, when: () => !narrow.matches, fits: () => inLineOfUser() && clearOfOthers()},
    {name: 'corner', row: true, compact: true, when: () => !narrow.matches, fits: () => inLineOfUser() && clearOfOthers()},
    {name: 'corner', row: true, compact: true, small: true, when: () => !narrow.matches, fits: () => inLineOfUser() && clearOfOthers()},
    {name: 'lifted', when: () => !narrow.matches, fits: lifted},
    {name: 'lifted', compact: true, when: () => !narrow.matches, fits: lifted},
    {name: 'lifted', compact: true, small: true, when: () => !narrow.matches, fits: lifted},
    {name: 'corner', when: () => true, fits: () => inLineOfUser() && clearOfOthers()},
    {name: 'title', when: () => Boolean(titleRow), fits: () => {
      const version = titleRow.querySelector('.title-badge');
      return (!shown(version) || Math.abs(middle(bar) - middle(version)) <= 6) && clearOfOthers();
    }},
  ];
  const apply = (layout) => {
    topbar.classList.toggle('has-status-row', Boolean(layout.row));
    topbar.classList.toggle('has-status-inline', layout.name === 'inline');
    topbar.classList.toggle('has-status-lifted', layout.name === 'lifted');
    topbar.classList.toggle('has-status-title', layout.name === 'title' || layout.name === 'row');
    topbar.classList.toggle('has-status-compact', Boolean(layout.compact));
    topbar.classList.toggle('has-status-small', Boolean(layout.small));
    if (layout.name === 'title') titleRow.append(bar);
    else if (layout.name === 'row') appNav.append(bar);
    else if (switcher) switcher.after(bar);
    else appNav.prepend(bar);
    bar.dataset.place = layout.name;
  };
  const settle = () => {
    let where = 'tabs';
    if (appNav && topbar && phone.matches) {
      topbar.classList.remove('has-status-row', 'has-status-inline', 'has-status-lifted', 'has-status-title', 'has-status-compact', 'has-status-small');
      appNav.append(bar);
      where = 'row';
    } else if (appNav && topbar) {
      // The first layout, in that order, that fits.
      const chosen = layouts.filter((layout) => layout.when()).find((layout) => { apply(layout); return layout.fits(); })
        // (None fits: in a row of its own under the workspace and the user, as on a phone.)
        || {name: 'row'};
      apply(chosen);
      where = chosen.name;
    }
    if (where === 'tabs' && bar.parentElement !== tabsRow) tabsRow?.append(bar);
    bar.dataset.place = where;
    bar.classList.toggle('is-in-app-bar', where !== 'tabs');
    bar.dataset.placed = 'true';
    if (!panel.hidden) place();
  };
  let settling = 0;
  const settleSoon = () => { window.cancelAnimationFrame(settling); settling = window.requestAnimationFrame(settle); };
  [phone, narrow, oneLine].forEach((query) => { if (typeof query.addEventListener === 'function') query.addEventListener('change', settleSoon); });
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
  // The response times of the bar (ticket #300): the p95 of the interactions, with its stopwatch in the colour of its
  // level, and a bar per type of request, longer the worse the worst of its p95 and p99 is, as its card in the panel.
  const TIME_TYPES = {interactive: 'Interactions', analytical: 'Calculations', heavy: 'Heavy work'};
  const LEVEL_WIDTHS = {goal: 33, 'above-goal': 55, warning: 78, critical: 100};
  const barTime = (milliseconds) => {
    const seconds = Number(milliseconds) / 1000;
    // (No longer than two figures, whatever the time: 0.4 s, 12 s, 2.5 m, 12 m.)
    const short = (value) => (value < 9.95 ? Math.max(0.1, value).toFixed(1) : String(Math.round(value)));
    return Math.round(seconds) > 99 ? [short(seconds / 60), 'm'] : [short(seconds), 's'];
  };
  const showTimes = (times) => {
    const item = bar.querySelector('[data-status-times]');
    if (!item || !times) return;
    const paint = (node, level) => LEVELS.forEach((name) => node.classList.toggle(`is-${name}`, name === level));
    const own = times.interactive || {};
    const [figure, unit] = own.p95_ms == null ? ['–', ''] : barTime(own.p95_ms);
    item.querySelector('[data-status-time]').textContent = figure;
    item.querySelector('[data-status-time-unit]').textContent = unit;
    paint(item, own.p95_level);
    item.querySelector('[data-status-time-level]').style.width = `${LEVEL_WIDTHS[own.p95_level] || 0}%`;
    const said = Object.entries(TIME_TYPES).map(([key, name]) => {
      const stats = times[key] || {};
      return stats.p95_ms == null ? `${name}: no actions`
        : `${name}: p95 ${duration(stats.p95_ms)} · p99 ${duration(stats.p99_ms)} · ${LEVEL_NAMES[stats.level]}`;
    });
    item.title = ['Response times of the last 15 minutes', ...said, 'Click to open Last 24 Hours'].join('\n');
  };
  let barLength = '';
  const show = (data) => {
    if (!data || data.visible === false || !data.cpu) return;
    const cpu = data.cpu;
    const memory = data.memory || {};
    const disk = data.disk || {};
    // The bar shows how loaded the whole server is (the tool and everything else it runs); the panel splits it.
    const serverCpu = percent(cpu.machine_percent);
    const serverMemory = percent(memory.machine_percent);
    set('[data-status-value="cpu"]', serverCpu === null ? '–' : String(serverCpu));
    set('[data-status-value="memory"]', serverMemory === null ? '–' : String(serverMemory));
    set('[data-status-value="disk"]', percent(disk.percent) === null ? '–' : String(percent(disk.percent)));
    document.querySelectorAll('[data-status-gauge="cpu"]').forEach((node) => width(node, cpu.machine_percent));
    document.querySelectorAll('[data-status-gauge="memory"]').forEach((node) => width(node, memory.machine_percent));
    document.querySelectorAll('[data-status-gauge="disk"]').forEach((node) => width(node, disk.percent));
    bar.classList.toggle('is-cpu-high', Number(cpu.machine_percent) >= 85);
    bar.classList.toggle('is-memory-high', Number(memory.machine_percent) >= 90);
    bar.classList.toggle('is-disk-high', Number(disk.percent) >= 90);
    // The users with a page open (a request in the last 2 minutes), of every process of the server.
    const users = data.users && typeof data.users === 'object' ? data.users : null;
    set('[data-status-value="users"]', users ? String(Number(users.count || 0)) : '–');
    showTimes(data.times);
    // (Figures with more or fewer digits change its width: its place is worked out again.)
    const length = [...bar.querySelectorAll('.status-bar-figure b')].map((node) => node.textContent.length).join();
    if (length !== barLength) { barLength = length; settleSoon(); }
    if (!withServer) return;
    if (users) {
      const names = Array.isArray(users.users) ? users.users : [];
      const open = Number(users.count || 0);
      const active = users.active == null ? open : Number(users.active);
      set('[data-status-detail="users"]', `${open} with a page open${active < open ? ` · ${active} active` : ''}`);
      const list = panel.querySelector('[data-status-users]');
      if (list instanceof HTMLElement) {
        // (Who they are is told to administrators only: every one, the most recent first, the username and role over
        // each name. The mark has the colour of the chip of the user in the header: a purple diamond a super-admin, a
        // coral diamond an admin, a dot of the colour of its Modules Profile the others, teal without one.)
        const usernames = Array.isArray(users.usernames) ? users.usernames : [];
        const roles = Array.isArray(users.roles) ? users.roles : [];
        const colors = Array.isArray(users.colors) ? users.colors : [];
        // (Who has not touched the mouse, the keyboard or the screen for 10 minutes: in grey, with the time.)
        const unused = Array.isArray(users.idle) ? users.idle : [];
        const span = (seconds) => (seconds >= 86400 ? `${Math.floor(seconds / 86400)} d` : seconds >= 3600 ? `${Math.floor(seconds / 3600)} h` : `${Math.floor(seconds / 60)} min`);
        list.replaceChildren(...names.map((name, index) => {
          const item = document.createElement('li');
          const role = String(roles[index] || '');
          item.textContent = name;
          item.title = [usernames[index] && usernames[index] !== name ? `${name} (${usernames[index]})` : name, role].filter(Boolean).join(' · ');
          if (unused[index] != null && unused[index] >= 600) {
            item.classList.add('is-unused');
            const time = document.createElement('small');
            time.textContent = ` ${span(unused[index])}`;
            item.append(time);
            item.title += ` · not used for ${span(unused[index])}`;
          }
          if (role === 'super-admin' || role === 'admin') item.classList.add(`is-${role}`);
          else if (/^#[0-9a-f]{3,8}$/i.test(String(colors[index] || ''))) item.style.setProperty('--user-dot', colors[index]);
          return item;
        }));
        list.hidden = !names.length;
        const legend = panel.querySelector('[data-status-users-legend]');
        if (legend instanceof HTMLElement) legend.hidden = !names.length;
      }
    }
    set('[data-status-server-summary]', `${cpu.cores || '–'} cores · ${gb(memory.total)} memory · ${gb(disk.total)} disk`);
    set('[data-status-detail="cpu"]', `${serverCpu ?? '–'}% used`);
    const breakdown = data.breakdown || {};
    for (const [metric, total] of [['cpu', 100], ['memory', memory.total], ['disk', disk.total]]) {
      const parts = breakdown[metric] || {};
      for (const key of ['tool', 'postgresql', 'redis', 'other']) {
        const value = parts[key];
        const id = `${metric}-${key}`;
        width(panel.querySelector(`[data-segment="${id}"]`), total ? 100 * value / total : 0);
        const share = total && value != null ? 100 * value / total : null;
        const ratio = share == null ? '–' : share > 0 && share < 0.1 ? '<0.1%' : `${share.toFixed(1)}%`;
        if (metric !== 'cpu') set(`[data-share="${id}"]`, ratio);
        const label = metric === 'cpu' ? ratio : size(value);
        set(`[data-usage="${id}"]`, value == null ? '–' : label);
      }
    }
    // The load of the server said as busy cores: on average, how many work or wait for a core (now, over 5 and over 15
    // minutes); under the number of cores nothing waits.
    const load = Array.isArray(cpu.load) ? cpu.load.map((value) => Number(value).toFixed(1)) : [];
    const cpuNote = panel.querySelector('[data-status-note="cpu"]');
    if (cpuNote instanceof HTMLElement) {
      // (The load counts the programs working and those waiting for a core or for the disk: above the number of cores, the
      // rest wait. Said as busy cores and programs waiting, never "12 of 8 cores".)
      const cores = Number(cpu.cores) || 0;
      const lastMinute = load.length === 3 ? Number(load[0]) : null;
      const waiting = lastMinute !== null && cores ? Math.max(0, lastMinute - cores) : 0;
      cpuNote.textContent = lastMinute === null
        ? `${cpu.processes || 0} programs of the tool running`
        : waiting >= 0.05
          ? `${cores} of ${cores} cores busy · ${waiting.toFixed(1)} waiting · load ${load[1]} (5 min) · ${load[2]} (15 min)`
          : `${load[0]} of ${cores || '–'} cores busy · ${load[1]} (5 min) · ${load[2]} (15 min)`;
      cpuNote.title = `${lastMinute !== null ? `Load of the server, on average: ${load[0]} in the last minute, ${load[1]} in the last 5 minutes and ${load[2]} in the last 15 minutes: the programs working plus those waiting for a core or for the disk. Up to ${cores || 'the number of cores'} nothing waits; above it, the rest wait their turn. The bar above is the share of time the cores spent working, so a load above the cores with the bar below 100% means programs waiting mostly for the disk. ` : ''}${cpu.processes || 0} programs of the tool running.`;
    }
    set('[data-status-detail="memory"]', `${serverMemory ?? '–'}% used · ${gb(memory.available)} free`);
    set('[data-status-detail="disk"]', `${percent(disk.percent) ?? '–'}% used · ${gb(disk.free)} free`);
    const diskNote = disk.data == null ? 'Sizes being measured' : `Data ${gb(disk.data)} · backups ${gb(disk.backups)}`;
    set('[data-status-note="disk"]', diskNote);
    panel.querySelectorAll('[data-status-note="disk"]').forEach((node) => { node.title = `${diskNote} · used ${gb(disk.used)} of ${gb(disk.total)}`; });
    const requests = data.requests;
    const requestsBlock = panel.querySelector('[data-status-requests]');
    if (requestsBlock instanceof HTMLElement && requests && typeof requests === 'object') {
      requestsBlock.hidden = false;
      const count = Number(requests.actions || 0);
      const errors = Number(requests.errors || 0);
      // (The jobs of the server and the pages opened without signing in are counted apart: they are in none of the times.)
      const jobs = Number(requests.automatic?.jobs || 0);
      const visits = Number(requests.visits || 0);
      const figure = (value) => value.toLocaleString('en-GB');
      const apart = [jobs ? `${figure(jobs)} automatic job${jobs === 1 ? '' : 's'}` : '',
        visits ? `${figure(visits)} anonymous visit${visits === 1 ? '' : 's'}` : ''].filter(Boolean).join(', ');
      set('[data-status-note="requests"]', [count ? `${figure(count)} user action${count === 1 ? '' : 's'}` : 'No actions of users yet',
        errors ? `${figure(errors)} error${errors === 1 ? '' : 's'}` : count ? 'no errors' : '', apart ? `not counted: ${apart}` : ''].filter(Boolean).join(' · '));
      for (const [key, stats] of Object.entries(requests.types || {})) {
        const card = panel.querySelector(`[data-status-type="${key}"]`);
        if (!(card instanceof HTMLElement)) continue;
        const goals = Array.isArray(stats.goals) ? stats.goals : [];
        const asked = Number(stats.count || 0);
        // The worst of both goals, on the card and beside the name of the server.
        const worst = LEVELS[Math.max(-1, ...goals.map((goal) => LEVELS.indexOf(goal.level)))];
        const badge = card.querySelector('[data-type-level]');
        const chip = panel.querySelector(`[data-status-type-chip="${key}"]`);
        for (const node of [badge, chip]) {
          if (!(node instanceof HTMLElement)) continue;
          node.hidden = !worst;
          for (const level of LEVELS) node.classList.toggle(`is-${level}`, level === worst);
        }
        if (badge) badge.textContent = LEVEL_NAMES[worst] || '';
        const word = chip?.querySelector('b');
        if (word) word.textContent = LEVEL_NAMES[worst] || '';
        card.querySelector('[data-type-count]').textContent = asked
          ? `${figure(asked)} action${asked === 1 ? '' : 's'}` : 'No actions';
        card.querySelector('[data-type-goals]').innerHTML = goals.map(goalRow).join('');
        drawResponses(card.querySelector('[data-type-chart]'), Array.isArray(stats.timeline) ? stats.timeline : [], goals[0]);
        const items = Array.isArray(stats.slowest) ? stats.slowest : [];
        card.querySelector('[data-type-slowest-title]').hidden = !items.length;
        card.querySelector('[data-type-slowest]').replaceChildren(...items.map((item) => {
          const row = document.createElement('li');
          const name = document.createElement('b');
          name.textContent = item.label || item.route;
          name.title = `${item.label || item.route} (${item.route})`;
          const times = document.createElement('span');
          figures(times, duration(item.mean_ms), item.count);
          times.title = `${item.count} action${item.count === 1 ? '' : 's'}, ${duration(item.mean_ms)} on average`;
          row.append(name, times);
          return row;
        }));
      }
    }
    const cache = data.cache;
    const cacheBlock = panel.querySelector('[data-status-cache]');
    if (cacheBlock instanceof HTMLElement && cache && typeof cache === 'object') {
      cacheBlock.hidden = false;
      const answers = Number(cache.answers || 0);
      const hitPercent = Number(cache.hit_percent);
      const detail = panel.querySelector('[data-status-detail="cache"]');
      if (detail instanceof HTMLElement) {
        detail.textContent = answers ? '' : 'not used yet';
      }
      const cacheGauge = panel.querySelector('[data-status-cache-gauge]');
      if (cacheGauge instanceof HTMLElement) {
        // How many answers came from a cache instead of being worked out again.
        cacheGauge.hidden = !answers;
        cacheGauge.innerHTML = answers ? gauge(hitPercent, 0, [[50, 'warning'], [80, 'goal']], hitPercent >= 80 ? 'goal' : hitPercent >= 50 ? 'warning' : 'critical', 'from cache') : '';
      }
      const count = (value) => Number(value || 0).toLocaleString('en-GB');
      const cacheFigures = panel.querySelector('[data-status-cache-figures]');
      if (cacheFigures instanceof HTMLElement) cacheFigures.hidden = !answers;
      const given = Number(cache.memory || 0) + Number(cache.redis || 0) + Number(cache.disk || 0);
      set('[data-status-note="cache-answered"]', count(given));
      set('[data-status-note="cache-calculated"]', count(cache.worked_out));
      set('[data-status-note="cache-saved"]', duration(cache.saved_ms));
      set('[data-status-note="cache-spent"]', duration(cache.spent_ms));
      const sources = panel.querySelector('[data-status-cache-sources]');
      if (sources instanceof HTMLElement) sources.title = `${count(cache.memory)} from the memory of the application, ${count(cache.redis)} from Redis${Number(cache.disk) ? `, ${count(cache.disk)} from files` : ''}`;
      const redis = cache.server || {};
      // How full Redis is: what it holds of the memory it may use (once full, it removes the oldest values for room).
      const usedPercent = Number(redis.max_bytes) ? Math.min(100, 100 * Number(redis.used_bytes || 0) / Number(redis.max_bytes)) : null;
      const redisNote = Number(redis.used_bytes)
        ? `${size(redis.used_bytes)}${Number(redis.max_bytes) ? ` of ${size(redis.max_bytes)} used` : ' used'}`
        : '';
      const redisBlock = panel.querySelector('[data-status-cache-redis]');
      if (redisBlock instanceof HTMLElement) {
        redisBlock.hidden = !redisNote;
        redisBlock.title = redisNote ? `The store of answers every process of the server shares: ${count(redis.keys)} values${redis.hit_percent != null ? `, ${Math.round(Number(redis.hit_percent))}% of those asked for found` : ''} since it started (${count(redis.hits)} found, ${count(redis.misses)} not found, ${count(redis.evicted_keys)} removed for room)` : '';
      }
      const cacheBar = panel.querySelector('[data-status-cache-bar]');
      if (cacheBar instanceof HTMLElement) {
        cacheBar.hidden = usedPercent === null;
        cacheBar.classList.toggle('is-full', usedPercent !== null && usedPercent >= 90);
        width(cacheBar.querySelector('[data-status-bar-cache]'), usedPercent);
      }
      set('[data-status-note="cache-redis"]', redisNote);
      // What Redis holds, by kind, largest first: how much and for how long each is kept.
      const contents = Array.isArray(cache.contents) ? cache.contents : [];
      const redisTitle = panel.querySelector('[data-status-redis-title]');
      if (redisTitle instanceof HTMLElement) redisTitle.hidden = !contents.length;
      const redisList = panel.querySelector('[data-status-redis-contents]');
      if (redisList instanceof HTMLElement) {
        const kept = (seconds) => {
          if (seconds === null || seconds === undefined) return 'no expiry';
          const value = Number(seconds);
          return value >= 86400 ? `${Math.round(value / 86400)} d` : value >= 3600 ? `${Math.round(value / 3600)} h` : `${Math.max(1, Math.round(value / 60))} min`;
        };
        redisList.replaceChildren(...contents.map((item) => {
          const row = document.createElement('li');
          const name = document.createElement('b');
          name.textContent = item.label || item.kind;
          name.title = `${item.label || item.kind} (${item.kind})`;
          const figure = document.createElement('span');
          // (Its size, then how long it is kept: the time left of the newest value, about how long each one lives.)
          figures(figure, size(item.bytes), 0);
          figure.lastChild.textContent = kept(item.kept_seconds);
          figure.title = `${count(item.keys)} values, ${size(item.bytes)}; the newest is kept ${kept(item.kept_seconds)} more`;
          row.append(name, figure);
          return row;
        }));
      }
      const top = Array.isArray(cache.top) ? cache.top.slice(0, LISTED) : [];
      const title = panel.querySelector('[data-status-cache-title]');
      if (title instanceof HTMLElement) title.hidden = !top.length;
      const list = panel.querySelector('[data-status-cache-top]');
      if (list instanceof HTMLElement) {
        list.replaceChildren(...top.map((item) => {
          const row = document.createElement('li');
          const name = document.createElement('b');
          name.textContent = item.label || item.kind;
          name.title = `${item.label || item.kind} (${item.kind})`;
          const figure = document.createElement('span');
          const given = Number(item.memory || 0) + Number(item.redis || 0) + Number(item.disk || 0);
          figures(figure, duration(item.saved_ms), given);
          figure.title = `${given} answers from the cache (${item.memory || 0} memory, ${item.redis || 0} Redis, ${item.disk || 0} disk) saved ${duration(item.saved_ms)}; ${item.worked_out || 0} worked out in ${duration(item.spent_ms)}`;
          row.append(name, figure);
          return row;
        }));
      }
    }
    // The alarms raised now (administrators only): what, its figure and since when, linking to Super Admin › Alarms.
    const alarmList = panel.querySelector('[data-status-alarms]');
    if (alarmList instanceof HTMLElement) {
      const raised = Array.isArray(data.alarms) ? data.alarms : [];
      alarmList.hidden = raised.length === 0;
      alarmList.replaceChildren(...raised.map((alarm) => {
        const item = document.createElement('li');
        item.className = `status-alarm is-${alarm.severity === 'critical' ? 'critical' : 'warning'}${alarm.clearing ? ' is-clearing' : ''}`;
        const link = document.createElement('a');
        link.href = '/super-admin#server-alarms';
        link.textContent = alarm.label;
        const figure = document.createElement('span');
        // Its figure now and the limit; back under it, that it is going back to normal (3 minutes under it).
        figure.textContent = alarm.status || `${alarm.value} (${alarm.threshold})`;
        item.title = `Raised ${String(alarm.raised_at || '').slice(0, 16).replace('T', ' ')} UTC`;
        item.append(link, figure);
        return item;
      }));
    }
    // How many processes (containers, in Docker) of each kind run: the kinds the server does not know of stay out, and one
    // with none running shows its 0.
    const processes = panel.querySelector('[data-status-processes]');
    if (processes instanceof HTMLElement) {
      const counts = data.processes || {};
      let total = 0;
      processes.querySelectorAll('[data-process-row]').forEach((row) => {
        const count = counts[row.dataset.processRow];
        row.hidden = count == null;
        total += Number(count || 0);
        set(`[data-process-count="${row.dataset.processRow}"]`, count ?? '–');
      });
      processes.hidden = !total;
      set('[data-status-detail="processes"]', `${total} running`);
    }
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
    // The CPU and memory of the server over the last hour: an area per figure (0–100%), its value now at its right.
    const history = panel.querySelector('[data-status-history]');
    if (history instanceof HTMLElement && data.history) {
      const minutes = (data.history.minutes || []).length;
      history.hidden = minutes < 2;
      const draw = (name, now, label) => {
        const values = (data.history[name] || []).map((value) => Math.min(100, Math.max(0, Number(value) || 0)));
        const chart = history.querySelector(`[data-status-history-chart="${name}"]`);
        if (chart && values.length > 1) {
          const step = 300 / (values.length - 1);
          const points = values.map((value, index) => `${(index * step).toFixed(1)},${(46 - value * 0.44).toFixed(1)}`);
          chart.innerHTML = `<path class="is-area" d="M0,48 L${points.join(' L')} L300,48 Z"/><path class="is-line" d="M${points.join(' L')}"/>`;
          const first = String(data.history.minutes[0] || '').slice(11, 16);
          const last = String(data.history.minutes[values.length - 1] || '').slice(11, 16);
          chart.parentElement.title = `${label} of the server from ${first} to ${last} UTC, minute by minute`;
        }
        set(`[data-status-history-value="${name}"]`, now ?? '–');
      };
      const cpuNow = percent((data.cpu || {}).machine_percent);
      const memoryNow = percent((data.memory || {}).machine_percent);
      const cpuText = cpuNow === null ? null : `${cpuNow}%`;
      const memoryText = memoryNow === null ? null : `${memoryNow}% (${gb((data.memory || {}).used ?? (Number((data.memory || {}).total) - Number((data.memory || {}).available)))})`;
      draw('cpu', cpuText, 'CPU');
      draw('memory', memoryText, 'Memory');
      history.statusHistory = { data: data.history, total: Number((data.memory || {}).total) || 0, cpuText, memoryText };
      hoverHistory(history);
      // (A refresh while the pointer is on a chart keeps showing the minute under it.)
      if (history.statusPointer) history.statusPointer();
    }
  };
  // The pointer over the charts shows the CPU and memory of that minute (and its time) in place of those of now, with a
  // line across both charts; leaving them shows now again. (Set once; the figures come from the last refresh.)
  const hoverHistory = (history) => {
    if (history.dataset.statusHover) return;
    history.dataset.statusHover = '1';
    const charts = () => [...history.querySelectorAll('[data-status-history-chart]')];
    const label = (name, text) => {
      const head = history.querySelector(`.status-history-chart.is-${name} > div > span`);
      if (head) head.textContent = text;
    };
    const show = (event) => {
      const area = event.currentTarget;
      const clientX = event.clientX;
      history.statusPointer = () => show({ currentTarget: area, clientX });
      const state = history.statusHistory;
      const box = area.querySelector('svg').getBoundingClientRect();
      const minutes = (state && state.data && state.data.minutes) || [];
      if (!box.width || minutes.length < 2) return;
      const index = Math.round(Math.min(1, Math.max(0, (clientX - box.left) / box.width)) * (minutes.length - 1));
      const x = (index * 300 / (minutes.length - 1)).toFixed(1);
      const at = new Date(`${String(minutes[index]).slice(0, 16)}Z`);
      const time = Number.isNaN(at.getTime()) ? String(minutes[index]).slice(11, 16) : at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      const value = (name) => { const raw = Number((state.data[name] || [])[index]); return Number.isFinite(raw) ? raw : null; };
      const cpu = value('cpu');
      const memory = value('memory');
      set('[data-status-history-value="cpu"]', cpu === null ? '–' : `${Math.round(cpu)}%`);
      set('[data-status-history-value="memory"]', memory === null ? '–'
        : `${Math.round(memory)}%${state.total ? ` (${gb(state.total * memory / 100)})` : ''}`);
      label('cpu', `CPU at ${time}`);
      label('memory', `Memory at ${time}`);
      charts().forEach((chart) => {
        let cursor = chart.querySelector('.is-cursor');
        if (!cursor) {
          cursor = document.createElementNS('http://www.w3.org/2000/svg', 'path');
          cursor.setAttribute('class', 'is-cursor');
          chart.append(cursor);
        }
        cursor.setAttribute('d', `M${x},0 L${x},48`);
      });
    };
    const hide = () => {
      history.statusPointer = null;
      const state = history.statusHistory || {};
      set('[data-status-history-value="cpu"]', state.cpuText ?? '–');
      set('[data-status-history-value="memory"]', state.memoryText ?? '–');
      label('cpu', 'CPU');
      label('memory', 'Memory');
      charts().forEach((chart) => chart.querySelector('.is-cursor')?.remove());
    };
    // (On a phone a tap, or a finger sliding along a chart, shows that minute and keeps it until a tap elsewhere: a
    // touch ends with a pointerleave, which would hide it at once.)
    charts().forEach((chart) => {
      const area = chart.parentElement;
      area.addEventListener('pointerdown', show);
      area.addEventListener('pointermove', (event) => { if (event.pointerType !== 'touch' || event.buttons) show(event); });
      area.addEventListener('pointerleave', (event) => { if (event.pointerType !== 'touch') hide(); });
    });
    document.addEventListener('pointerdown', (event) => {
      if (event.pointerType === 'touch' && history.statusPointer && !(event.target instanceof Element && event.target.closest('.status-history-chart'))) hide();
    }, true);
  };
  const refresh = async () => {
    if (fetching || !withServer && !document.querySelector('[data-status-value="cpu"]')) return;
    fetching = true;
    try {
      const response = await fetch(panel.hidden ? '/api/server-status' : '/api/server-status?requests=1', {credentials: 'same-origin', cache: 'no-store', headers: {Accept: 'application/json'}, priority: 'low'});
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
