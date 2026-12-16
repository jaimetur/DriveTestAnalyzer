// Demo Mode (see src/modules/core/demo_mode.py): the platform kept for the users of a demo while it lasts.
// Every page polls /api/demo-mode/heartbeat with its unsaved changes (window.unsavedChanges, base.html). The users
// without access are warned and signed out (at once when they have nothing to save, after saving otherwise); the
// admins and super-admins of the demo get its pill in the app bar and are asked to extend or end it when its time is up.
(() => {
  let info = {};
  try { info = JSON.parse(document.getElementById('demo-mode-info')?.textContent || '{}') || {}; } catch (_error) { info = {}; }
  const signedIn = Boolean(document.querySelector('[data-user-menu-trigger]'));
  const SIGNED_OUT_URL = '/login?demo=signed-out';
  const NORMAL_POLL = 20000;
  const FAST_POLL = 5000;

  const el = (tag, attributes = {}, ...children) => {
    const node = document.createElement(tag);
    Object.entries(attributes).forEach(([key, value]) => {
      if (value === false || value === null || value === undefined) return;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    });
    children.flat().forEach((child) => { if (child !== null && child !== undefined && child !== false) node.append(child); });
    return node;
  };
  const icon = (paths) => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.innerHTML = paths;
    return svg;
  };
  const ICONS = {
    demo: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4M10 8l4 2-4 2z"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    save: '<path d="M5 4h11l3 3v13H5z"/><path d="M8 4v5h7V4M8 20v-6h8v6"/>',
    users: '<circle cx="9" cy="8" r="3"/><path d="M3 20c0-3 3-5 6-5s6 2 6 5M16 5a3 3 0 0 1 0 6M21 20c0-2-1-4-3-4.6"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  };
  const personName = (username, name) => name || (typeof window.personName === 'function' ? window.personName(username) : username) || username;

  // -- times ----------------------------------------------------------------------------------------------------
  const sameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
  const formatTime = (iso) => {
    const moment = new Date(iso);
    if (Number.isNaN(moment.getTime())) return iso || '';
    const time = moment.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
    return sameDay(moment, new Date()) ? time : `${moment.toLocaleDateString('en-GB', {day: 'numeric', month: 'short'})} ${time}`;
  };
  const formatDuration = (seconds) => {
    const minutes = Math.max(0, Math.round(seconds / 60));
    if (minutes < 60) return `${minutes} min`;
    return `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ''}`;
  };
  const formatCountdown = (seconds) => `${Math.floor(Math.max(0, seconds) / 60)}:${String(Math.max(0, Math.round(seconds)) % 60).padStart(2, '0')}`;
  const fillTimes = (root = document) => root.querySelectorAll('time[data-demo-mode-time]').forEach((node) => {
    node.textContent = formatTime(node.getAttribute('datetime'));
  });
  const localValue = (date) => {
    const pad = (value) => String(value).padStart(2, '0');
    return {date: `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`, time: `${pad(date.getHours())}:${pad(date.getMinutes())}`};
  };

  async function request(url, payload = null, background = false) {
    const response = await fetch(url, {
      method: payload ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store',
      headers: {...(payload ? {'Content-Type': 'application/json'} : {}), ...(background ? {'X-Background-Refresh': '1'} : {}), Accept: 'application/json'},
      body: payload ? JSON.stringify(payload) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `The request failed (${response.status}).`);
    return data;
  }

  // -- the sign-in page -----------------------------------------------------------------------------------------
  function loginNotice() {
    const notice = document.querySelector('[data-demo-login-notice]');
    if (!notice) return;
    fillTimes(notice);
    const signedOut = notice.classList.contains('is-signed-out');
    const refresh = async () => {
      try {
        const demo = await request('/api/demo-mode/public', null, true);
        const text = notice.querySelector('[data-demo-login-text]');
        const message = notice.querySelector('[data-demo-login-message]');
        if (demo.active) {
          notice.hidden = false;
          text.replaceChildren(
            `${demo.started_by_name || demo.started_by} is using DriveTest Analyzer for a demo. `,
            demo.overdue ? 'The demo is taking longer than expected (it was expected to end at ' : 'It is expected to be available again at about ',
            el('time', {'data-demo-mode-time': true, datetime: demo.expected_end, text: formatTime(demo.expected_end)}),
            demo.overdue ? '); only the users of the demo can sign in until it is over.' : '; only the users of the demo can sign in until then.',
          );
          message.textContent = demo.message || '';
          message.hidden = !demo.message;
        } else if (demo.upcoming) {
          // A demo scheduled: from an hour before, the sign-in page tells when the platform will be unavailable.
          notice.hidden = false;
          notice.classList.remove('is-over');
          notice.querySelector('[data-demo-login-title]').textContent = 'Demo scheduled';
          text.replaceChildren('DriveTest Analyzer will be unavailable from ',
            el('time', {'data-demo-mode-time': true, datetime: demo.upcoming.starts_at, text: formatTime(demo.upcoming.starts_at)}),
            ' to about ', el('time', {'data-demo-mode-time': true, datetime: demo.upcoming.expected_end, text: formatTime(demo.upcoming.expected_end)}),
            ' for a demo; only its users can sign in then.');
          message.textContent = demo.upcoming.message || '';
          message.hidden = !demo.upcoming.message;
        } else if (signedOut) {
          notice.classList.add('is-over');
          notice.querySelector('[data-demo-login-title]').textContent = 'The demo is over';
          text.textContent = 'You can sign in again.';
          message.hidden = true;
        } else {
          notice.hidden = true;
        }
      } catch (_error) { /* The server is busy or restarting: try again later. */ }
    };
    refresh();
    window.setInterval(refresh, 30000);
  }

  if (!signedIn) {
    loginNotice();
    return;
  }
  // A page shown inside another (an embedded editor or preview) does not poll: the page around it tells its changes.
  let embedded = false;
  try { embedded = window.top !== window; } catch (_error) { embedded = true; }
  if (embedded) return;

  // -- the page and its unsaved changes -------------------------------------------------------------------------
  let tab = '';
  try {
    tab = window.sessionStorage.getItem('drivetest-analyzer:demo-tab') || '';
    if (!tab) { tab = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`; window.sessionStorage.setItem('drivetest-analyzer:demo-tab', tab); }
  } catch (_error) { tab = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`; }
  const unsavedChanges = () => {
    const items = typeof window.unsavedChanges === 'function' ? window.unsavedChanges() : [];
    document.querySelectorAll('iframe').forEach((frame) => {
      try {
        (frame.contentWindow?.unsavedChanges?.() || []).forEach((item) => { if (!items.includes(item)) items.push(item); });
      } catch (_error) { /* A page of another origin. */ }
    });
    const mappings = document.querySelectorAll('.mapping-row-unsaved').length;
    if (mappings) items.push(`${mappings} Operator or Vendor Map ${mappings === 1 ? 'label' : 'labels'}`);
    return items;
  };

  const topnav = document.querySelector('.topnav');
  const startButton = document.querySelector('[data-demo-mode-start]');
  let state = {active: Boolean(info.active), manage: Boolean(info.can_manage)};
  let pollTimer = 0;
  let leaving = null;
  let leavingCountdown = 0;
  let timeUpOpen = false;

  // -- the pill of the app bar ----------------------------------------------------------------------------------
  let pill = null;
  let pillMenu = null;
  function ensurePill() {
    if (!state.active || leaving || !topnav) {
      pill?.remove(); pillMenu?.remove(); pill = null; pillMenu = null;
      if (startButton) startButton.hidden = Boolean(state.active);
      return;
    }
    if (startButton) startButton.hidden = true;
    if (!pill) {
      pill = el('button', {type: 'button', class: 'topnav-link topnav-demo-pill', title: 'Demo Mode is on', 'data-demo-mode-pill': true},
        el('span', {class: 'topnav-demo-dot', 'aria-hidden': 'true'}),
        el('span', {}, 'DEMO MODE · until ', el('time', {'data-demo-mode-time': true})),
        el('span', {class: 'topnav-demo-waiting', 'data-demo-mode-waiting': true, hidden: true}));
      topnav.prepend(pill);
    }
    const time = pill.querySelector('time');
    time.setAttribute('datetime', state.expected_end || '');
    time.textContent = formatTime(state.expected_end);
    pill.classList.toggle('is-overdue', Boolean(state.overdue));
    if (state.manage && !pillMenu) {
      pillMenu = el('nav', {id: 'topnav-demo-options', class: 'module-config-options topnav-user-options topnav-demo-options', 'aria-label': 'Demo Mode', popover: 'auto'},
        el('div', {class: 'topnav-demo-departures', 'data-demo-mode-departures': true, hidden: true}),
        el('button', {type: 'button', onclick: () => { pillMenu.hidePopover?.(); openDialog('end'); }}, icon(ICONS.clock), el('span', {text: 'Change end time…'})),
        el('button', {type: 'button', onclick: () => { pillMenu.hidePopover?.(); openDialog('users'); }}, icon(ICONS.users), el('span', {text: 'Users and message…'})),
        el('button', {type: 'button', class: 'topnav-demo-end', onclick: () => { pillMenu.hidePopover?.(); endDemo(); }}, icon(ICONS.stop), el('span', {text: 'End Demo Mode now'})));
      pill.after(pillMenu);
      // Below the pill, inside the window (as the user menu).
      pillMenu.addEventListener('toggle', () => {
        if (!pillMenu.matches(':popover-open')) return;
        const anchor = pill.getBoundingClientRect();
        const bounds = pillMenu.getBoundingClientRect();
        const below = anchor.bottom + 5;
        Object.assign(pillMenu.style, {
          right: 'auto', bottom: 'auto', left: `${Math.max(8, Math.min(anchor.left, window.innerWidth - bounds.width - 8))}px`,
          top: `${below + bounds.height <= window.innerHeight - 8 ? below : Math.max(8, anchor.top - bounds.height - 5)}px`,
        });
      });
      pill.setAttribute('popovertarget', 'topnav-demo-options');
      pill.setAttribute('aria-haspopup', 'true');
    }
    const departures = state.departures || [];
    const waiting = pill.querySelector('[data-demo-mode-waiting]');
    const saving = departures.filter((item) => item.unsaved?.length).length;
    waiting.hidden = !departures.length;
    waiting.textContent = saving ? `${saving} saving` : `${departures.length} leaving`;
    waiting.title = `${departures.length} ${departures.length === 1 ? 'user is' : 'users are'} still being signed out`;
    const list = pillMenu?.querySelector('[data-demo-mode-departures]');
    if (list) {
      list.hidden = !departures.length;
      list.replaceChildren(el('p', {class: 'topnav-demo-section', text: 'Still being signed out'}), ...departures.map((item) => el('div', {class: 'topnav-demo-departure'},
        el('span', {class: `demo-tag ${item.unsaved?.length ? 'demo-tag-unsaved' : 'demo-tag-online'}`, text: item.unsaved?.length ? 'saving' : `${formatCountdown(item.seconds_left || 0)} left`}),
        el('span', {class: 'topnav-demo-departure-name', text: personName(item.username, item.name)}),
        el('small', {text: item.unsaved?.length ? item.unsaved.join(', ') : 'no unsaved changes'}))));
    }
  }

  // -- dialogs --------------------------------------------------------------------------------------------------
  function modal(className, labelledBy) {
    const backdrop = el('div', {class: `demo-mode-backdrop ${className}`});
    const dialog = el('section', {class: 'demo-mode-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': labelledBy});
    backdrop.append(dialog);
    document.body.append(backdrop);
    return {backdrop, dialog, close: () => backdrop.remove()};
  }
  const header = (id, iconName, title, text, tone = '') => el('header', {class: `demo-mode-dialog-header${tone ? ` is-${tone}` : ''}`},
    el('span', {class: 'demo-mode-dialog-badge'}, icon(ICONS[iconName])),
    el('div', {}, el('h2', {id, text: title}), text ? el('p', {text}) : null));

  async function openDialog(focus = 'start') {
    let data;
    try { data = await request('/api/demo-mode/users'); } catch (error) { window.alert(error.message); return; }
    const editing = Boolean(data.demo);
    // The demo scheduled (changed here until it starts), or a new one: now or at a start of its own.
    const scheduled = !editing && data.schedule ? data.schedule : null;
    const {dialog, close} = modal('demo-mode-setup', 'demo-mode-setup-title');
    const end = editing ? new Date(data.demo.expected_end) : scheduled ? new Date(scheduled.expected_end)
      : new Date(Math.ceil((Date.now() + 3600000) / 300000) * 300000);
    const initial = localValue(end);
    const startAt = scheduled ? new Date(scheduled.starts_at) : new Date(Math.ceil((Date.now() + 2 * 3600000) / 900000) * 900000);
    const startInitial = localValue(startAt);
    const startDate = el('input', {type: 'date', value: startInitial.date, 'aria-label': 'Date of the start', 'data-native-select': true});
    const startTime = el('input', {type: 'time', value: startInitial.time, 'aria-label': 'Time of the start'});
    const whenNow = el('input', {type: 'radio', name: 'demo-mode-when', value: 'now', checked: !scheduled});
    const whenLater = el('input', {type: 'radio', name: 'demo-mode-when', value: 'later', checked: Boolean(scheduled)});
    const later = () => whenLater.checked;
    const chosenStart = () => new Date(`${startDate.value}T${startTime.value}`);
    const date = el('input', {type: 'date', value: initial.date, 'aria-label': 'Date of the expected end', 'data-native-select': true});
    const time = el('input', {type: 'time', value: initial.time, 'aria-label': 'Time of the expected end'});
    const chosenEnd = () => new Date(`${date.value}T${time.value}`);
    const shift = (minutes) => {
      const base = editing ? Math.max(Date.now(), new Date(data.demo.expected_end).getTime())
        : later() && !Number.isNaN(chosenStart().getTime()) ? chosenStart().getTime() : Date.now();
      const next = localValue(new Date(Math.ceil((base + minutes * 60000) / 60000) * 60000));
      date.value = next.date; time.value = next.time; proposeMessage(); summary();
    };
    const message = el('textarea', {rows: '4', maxlength: '1000', 'aria-label': 'Message for the users'});
    message.value = editing ? data.demo.message : scheduled ? scheduled.message : data.default_message;
    // A message is proposed from the start and end chosen (now, or at a time), until it is edited.
    let messageEdited = editing || Boolean(scheduled);
    message.addEventListener('input', () => { messageEdited = true; });
    const proposedMessage = () => {
      const start = later() ? chosenStart() : null;
      const endAt = chosenEnd();
      const validEnd = !Number.isNaN(endAt.getTime());
      if (!start || Number.isNaN(start.getTime())) {
        return validEnd
          ? `DriveTest Analyzer is being used for a live demo until about ${formatTime(endAt.toISOString())}. To keep the demo running smoothly, the platform is unavailable while it lasts. Thanks for your patience: you can sign in again as soon as the demo is over.`
          : data.default_message;
      }
      const day = start.toLocaleDateString('en-GB', {weekday: 'long', day: 'numeric', month: 'long'});
      const from = start.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'});
      const until = validEnd ? endAt.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'}) : '';
      return `DriveTest Analyzer will be used for a live demo on ${day}, from ${from}${until ? ` to about ${until}` : ''}. `
        + `To keep the demo running smoothly, the platform will be unavailable during that time: please save your work before ${from}. `
        + 'Thanks for your patience: you can sign in again as soon as the demo is over.';
    };
    const proposeMessage = () => { if (!messageEdited) message.value = proposedMessage(); };
    const search = el('input', {type: 'search', class: 'demo-mode-search', placeholder: 'Search users…', 'aria-label': 'Search users', autocomplete: 'off'});
    const rows = data.users.map((user) => {
      const box = el('input', {type: 'checkbox', checked: user.selected, disabled: user.locked, 'aria-label': `Access of ${user.username} during the demo`});
      const detail = [user.name, user.you ? (editing ? 'you' : 'you start the demo') : '', user.started && !user.you ? 'started the demo' : '',
        user.unsaved.length ? `unsaved: ${user.unsaved.join(', ')}` : ''].filter(Boolean).join(' · ');
      const row = el('label', {class: `demo-mode-user${user.locked ? ' is-locked' : ''}`},
        box, el('span', {class: `demo-mode-presence${user.online ? ' is-online' : ''}`, title: user.online ? 'Online now' : 'Not online', 'aria-label': user.online ? 'Online now' : 'Not online'}),
        el('span', {class: 'demo-mode-user-name'}, el('strong', {text: user.username}), detail ? el('small', {text: detail}) : null),
        user.you ? el('span', {class: 'demo-tag demo-tag-you', text: 'you'}) : null,
        user.unsaved.length ? el('span', {class: 'demo-tag demo-tag-unsaved', text: 'unsaved changes'}) : null,
        el('span', {class: `demo-tag demo-tag-role demo-tag-${user.role}`, text: user.role === 'super-admin' && user.locked && !user.you ? 'super-admin · always' : user.role}));
      box.addEventListener('change', () => summary());
      return {user, box, row};
    });
    const list = el('div', {class: 'demo-mode-users'}, rows.map((item) => item.row));
    // Only the users online now (a page open), and one click to keep them all.
    const onlineCount = rows.filter((item) => item.user.online).length;
    const onlineOnly = el('input', {type: 'checkbox', 'aria-label': 'Show only the users online now'});
    const filterRows = () => {
      const text = search.value.trim().toLowerCase();
      rows.forEach(({user, row}) => {
        row.hidden = (Boolean(text) && !`${user.username} ${user.name} ${user.role}`.toLowerCase().includes(text))
          || (onlineOnly.checked && !user.online);
      });
    };
    search.addEventListener('input', filterRows);
    onlineOnly.addEventListener('change', filterRows);
    const keepOnline = el('button', {type: 'button', class: 'demo-mode-chip', text: `Keep the ${onlineCount} online`, disabled: !onlineCount,
      title: 'Tick every user online now: they keep access', onclick: () => {
        rows.forEach((item) => { if (item.user.online && !item.box.disabled) item.box.checked = true; });
        summary();
      }});
    const userTools = el('div', {class: 'demo-mode-row demo-mode-user-tools'}, search,
      el('label', {class: 'demo-mode-online-filter'}, onlineOnly, el('span', {text: `Online only (${onlineCount})`})), keepOnline);
    const summaryBox = el('div', {class: 'demo-mode-summary', role: 'status'});
    const error = el('p', {class: 'demo-mode-error', role: 'alert', hidden: true});
    function summary() {
      const kept = rows.filter((item) => item.box.checked);
      const out = rows.filter((item) => !item.box.checked);
      const online = out.filter((item) => item.user.online && !item.user.unsaved.length);
      const saving = out.filter((item) => item.user.unsaved.length);
      const names = (items) => items.map((item) => item.user.username).join(', ');
      const items = [];
      if (online.length) items.push(`${online.length} online ${online.length === 1 ? 'user' : 'users'} (${names(online)}) ${online.length === 1 ? 'is' : 'are'} warned and signed out within 5 minutes at most.`);
      if (saving.length) items.push(`${saving.length} online ${saving.length === 1 ? 'user' : 'users'} (${names(saving)}) ${saving.length === 1 ? 'has' : 'have'} unsaved changes: asked to save them, and signed out once saved.`);
      if (later()) {
        const start = chosenStart();
        items.length = 0;
        items.push(`It starts by itself at ${Number.isNaN(start.getTime()) ? 'its start' : formatTime(start.toISOString())}: then the users without access are warned and signed out as when it is started now.`);
        items.push(`Every user is told from ${data.notice_minutes || 60} minutes before when the platform will be unavailable (the pages and the sign-in page).`);
      } else {
        items.push('The other users are signed out at once and cannot sign in until the demo is over; nobody being signed out can start new changes.');
      }
      summaryBox.replaceChildren(el('strong', {text: `${kept.length} ${kept.length === 1 ? 'user keeps' : 'users keep'} access.`}), el('ul', {}, items.map((text) => el('li', {text}))));
    }
    summary();
    [date, time, startDate, startTime].forEach((input) => input.addEventListener('change', () => { proposeMessage(); summary(); }));
    const submit = el('button', {type: 'submit', class: 'demo-mode-primary'});
    const whenField = el('div', {class: 'demo-mode-field demo-mode-when', hidden: editing},
      el('span', {class: 'demo-mode-label', text: 'Start'}),
      el('div', {class: 'demo-mode-row'},
        el('label', {class: 'demo-mode-choice'}, whenNow, el('span', {text: 'Now'})),
        el('label', {class: 'demo-mode-choice'}, whenLater, el('span', {text: 'At'})), startDate, startTime),
      el('small', {text: 'Scheduled, it starts by itself; every user is told an hour before when the platform will be unavailable.'}));
    const syncWhen = () => {
      startDate.disabled = startTime.disabled = !later();
      proposeMessage();
      submit.textContent = editing ? 'Save changes' : later() ? (scheduled ? 'Save the scheduled demo' : 'Schedule Demo Mode') : 'Start Demo Mode';
      summary();
    };
    [whenNow, whenLater].forEach((input) => input.addEventListener('change', syncWhen));
    const cancelSchedule = scheduled ? el('button', {type: 'button', class: 'demo-mode-danger', text: 'Cancel the scheduled demo', onclick: async () => {
      try { await request('/api/demo-mode/schedule/cancel', {}); close(); await poll(); } catch (exc) { error.textContent = exc.message; error.hidden = false; }
    }}) : null;
    const form = el('form', {class: 'demo-mode-form', novalidate: true},
      el('div', {class: 'demo-mode-dialog-body'},
        whenField,
        el('div', {class: 'demo-mode-field', 'data-demo-focus': 'end'},
          el('span', {class: 'demo-mode-label', text: 'Expected end of the demo'}),
          el('div', {class: 'demo-mode-row'}, date, time,
            ...[[30, '+30 min'], [60, '+1 h'], [120, '+2 h']].map(([minutes, label]) => el('button', {type: 'button', class: 'demo-mode-chip', text: label, onclick: () => shift(minutes)}))),
          el('small', {text: 'Demo Mode never ends by itself: at this time you are asked to extend it or end it (the users are told it as the time it will be available again).'})),
        el('label', {class: 'demo-mode-field'}, el('span', {class: 'demo-mode-label', text: 'Message for the users'}), message,
          el('small', {text: 'A proposed text, from the start and end chosen (until you edit it). The users also see who started the demo and its expected end.'}),
          el('button', {type: 'button', class: 'demo-mode-chip', text: 'Propose the message again', onclick: () => { messageEdited = false; proposeMessage(); }})),
        el('div', {class: 'demo-mode-field', 'data-demo-focus': 'users'},
          el('span', {class: 'demo-mode-label', text: 'Users with access during the demo'}), userTools, list,
          el('small', {text: data.role === 'super-admin'
            ? 'You always keep access. You can leave the other super-admins out.'
            : 'You always keep access, and so does every super-admin when an admin starts or changes the demo.'})),
        summaryBox, error),
      el('footer', {class: 'demo-mode-dialog-footer'}, cancelSchedule, el('button', {type: 'button', class: 'demo-mode-secondary', text: 'Close', onclick: close}), submit));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const moment = chosenEnd();
      const start = later() && !editing ? chosenStart() : null;
      if (start && (Number.isNaN(start.getTime()) || start.getTime() <= Date.now())) {
        error.textContent = 'The start of the demo must be later than now (or choose Now).'; error.hidden = false; return;
      }
      if (Number.isNaN(moment.getTime()) || moment.getTime() <= (start ? start.getTime() : Date.now())) {
        error.textContent = start ? 'The expected end of the demo must be later than its start.' : 'The expected end of the demo must be later than now.';
        error.hidden = false; return;
      }
      submit.disabled = true; error.hidden = true;
      const payload = {expected_end: moment.toISOString(), message: message.value, users: rows.filter((item) => item.box.checked).map((item) => item.user.username)};
      if (start) payload.starts_at = start.toISOString();
      try {
        await request(editing ? '/api/demo-mode/update' : start ? '/api/demo-mode/schedule' : '/api/demo-mode/start', payload);
        close();
        await poll();
      } catch (exc) {
        error.textContent = exc.message; error.hidden = false; submit.disabled = false;
      }
    });
    dialog.append(header('demo-mode-setup-title', 'demo', editing ? 'Change Demo Mode' : scheduled ? 'Scheduled Demo Mode' : 'Start Demo Mode',
      editing ? 'Change the expected end, the message or the users who keep access.'
        : scheduled ? `Scheduled by ${personName(scheduled.scheduled_by, scheduled.scheduled_by_name)}: change it, start it now or cancel it.`
          : 'Now or at a start of its own: everyone else is signed out and cannot sign in until you end the demo.'), form);
    syncWhen();
    (focus === 'users' ? search : focus === 'end' ? time : date).focus?.();
    dialog.querySelector(`[data-demo-focus="${focus}"]`)?.scrollIntoView?.({block: 'nearest'});
  }

  async function endDemo() {
    const confirmed = typeof window.showConfirmDialog === 'function' || typeof showConfirmDialog === 'function'
      ? await (window.showConfirmDialog || showConfirmDialog)('End Demo Mode now? Everybody can sign in again.', {title: 'End Demo Mode', confirmLabel: 'End Demo Mode', cancelLabel: 'Keep it on'})
      : window.confirm('End Demo Mode now? Everybody can sign in again.');
    if (!confirmed) return;
    try { await request('/api/demo-mode/end', {}); } catch (error) { window.alert(error.message); }
    await poll();
  }

  function timeUp() {
    if (timeUpOpen) return;
    timeUpOpen = true;
    const {dialog, close} = modal('demo-mode-time-up', 'demo-mode-time-up-title');
    const done = () => { timeUpOpen = false; close(); poll(); };
    const act = async (payload, url = '/api/demo-mode/update') => {
      try { await request(url, payload); done(); } catch (error) { window.alert(error.message); }
    };
    dialog.append(
      header('demo-mode-time-up-title', 'clock', 'The demo time is up', `Demo Mode was expected to end at ${formatTime(state.expected_end)}. It stays on until you decide.`, 'overdue'),
      el('div', {class: 'demo-mode-dialog-body'},
        el('div', {class: 'demo-mode-field'}, el('span', {class: 'demo-mode-label', text: 'Extend the demo by'}),
          el('div', {class: 'demo-mode-extend'}, (state.extend_minutes || [5, 15, 30, 45, 60]).map((minutes) => el('button', {
            type: 'button', class: 'demo-mode-extend-button', text: `${minutes} min`, onclick: () => act({extend_minutes: minutes}),
          }))),
          el('small', {text: 'The users being kept out see the new expected end.'}))),
      el('footer', {class: 'demo-mode-dialog-footer'},
        el('button', {type: 'button', class: 'demo-mode-secondary', text: 'Remind me in 5 min', onclick: () => act({remind_minutes: 5})}),
        el('button', {type: 'button', class: 'demo-mode-danger', text: 'End Demo Mode now', onclick: () => act({}, '/api/demo-mode/end')})));
  }

  // -- the users being signed out -------------------------------------------------------------------------------
  let leavingView = null;
  let leavingBanner = null;
  let savePromptShown = false;
  const quote = (text) => (text ? el('p', {class: 'demo-mode-message', text: `“${text}”`}) : null);
  function showLeaving(reply) {
    const unsaved = reply.leaving.unsaved || [];
    const started = personName(reply.started_by, reply.started_by_name);
    if (!unsaved.length) {
      leavingBanner?.remove(); leavingBanner = null;
      document.documentElement.classList.remove('demo-mode-saving');
      leavingCountdown = Date.now() + (reply.leaving.seconds_left || 0) * 1000;
      if (!leavingView || !leavingView.backdrop.isConnected || leavingView.kind !== 'countdown') {
        leavingView?.close();
        const {backdrop, dialog, close} = modal('demo-mode-leaving', 'demo-mode-leaving-title');
        const timer = el('span', {class: 'demo-mode-timer', 'data-demo-mode-countdown': true});
        const signOut = el('button', {type: 'button', class: 'demo-mode-secondary', text: 'Sign out now', onclick: async () => {
          signOut.disabled = true;
          await poll({leave: true});
        }});
        dialog.append(el('div', {class: 'demo-mode-notice'},
          el('span', {class: 'demo-mode-notice-icon'}, icon(ICONS.demo)),
          el('h2', {id: 'demo-mode-leaving-title', text: 'A demo is about to start'}),
          el('p', {text: `${started} started Demo Mode. DriveTest Analyzer will be unavailable until about`}),
          el('p', {class: 'demo-mode-until'}, el('time', {'data-demo-mode-time': true, datetime: reply.expected_end, text: formatTime(reply.expected_end)})),
          quote(reply.message),
          el('p', {}, 'You have no unsaved changes. You will be signed out in ', timer),
          signOut));
        leavingView = {backdrop, close, kind: 'countdown'};
      }
      return;
    }
    // Unsaved changes: asked once to save them, then a banner stays on top until they are saved.
    document.documentElement.classList.add('demo-mode-saving');
    if (!savePromptShown) {
      savePromptShown = true;
      leavingView?.close();
      const {backdrop, dialog, close} = modal('demo-mode-leaving', 'demo-mode-save-title');
      dialog.append(el('div', {class: 'demo-mode-notice'},
        el('span', {class: 'demo-mode-notice-icon is-save'}, icon(ICONS.save)),
        el('h2', {id: 'demo-mode-save-title', text: 'Save your changes: a demo is about to start'}),
        el('p', {}, `${started} started Demo Mode. The platform will be unavailable until about `,
          el('strong', {}, el('time', {'data-demo-mode-time': true, datetime: reply.expected_end, text: formatTime(reply.expected_end)})), '.'),
        quote(reply.message),
        el('div', {class: 'demo-mode-pending'}, el('strong', {text: 'Unsaved changes'}), el('ul', {}, unsaved.map((item) => el('li', {text: item})))),
        el('p', {text: 'Save them now (or discard them): you are signed out as soon as nothing is left to save. Meanwhile no new changes can be started.'}),
        el('button', {type: 'button', class: 'demo-mode-save', text: 'Close and save my changes', onclick: () => close()})));
      leavingView = {backdrop, close, kind: 'save'};
    }
    if (!leavingBanner) {
      leavingBanner = el('div', {class: 'demo-mode-banner', role: 'status'});
      document.body.append(leavingBanner);
    }
    leavingBanner.replaceChildren(icon(ICONS.demo), el('span', {},
      el('strong', {text: 'Demo Mode: save your changes. '}),
      `You are signed out as soon as they are saved (${unsaved.join(', ')}); the platform is unavailable until about `,
      el('time', {'data-demo-mode-time': true, datetime: reply.expected_end, text: formatTime(reply.expected_end)}), '.'));
  }

  // While a user is being signed out it starts no new changes: the buttons that would start one are refused.
  const STARTS_CHANGES = /^\s*\+?\s*(new|create|add|edit|duplicate|copy|clone|import|upload|rename|generate|reprocess|recalculate|calculate|run|take|assign|transfer)\b/i;
  document.addEventListener('click', (event) => {
    if (!leaving) return;
    const control = event.target instanceof Element ? event.target.closest('button, a[role="button"], input[type="button"], input[type="submit"], summary') : null;
    if (!control || control.closest('.demo-mode-backdrop, .demo-mode-banner')) return;
    const label = `${control.getAttribute('aria-label') || ''} ${control.textContent || control.value || ''} ${control.getAttribute('title') || ''}`.trim();
    if (!STARTS_CHANGES.test(control.textContent?.trim() || control.value || '') && !STARTS_CHANGES.test(control.getAttribute('aria-label') || '') && !STARTS_CHANGES.test(control.getAttribute('title') || '')) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const note = el('div', {class: 'demo-mode-refused', role: 'alert', text: 'Not available: you are being signed out for a demo. Save or discard your changes.'});
    note.title = label;
    document.body.append(note);
    window.setTimeout(() => note.remove(), 4000);
  }, true);

  window.setInterval(() => {
    document.querySelectorAll('[data-demo-mode-countdown]').forEach((node) => {
      const seconds = Math.max(0, Math.round((leavingCountdown - Date.now()) / 1000));
      node.textContent = formatCountdown(seconds);
      if (!seconds && !node.dataset.asked) { node.dataset.asked = '1'; poll(); }
    });
  }, 1000);

  // -- server updates --------------------------------------------------------------------------------------------
  // The page knows the code it was loaded with (base.html); when the server answers with other code it was updated, and
  // its user is told to reload to see the latest changes. Nothing reloads by itself: the unsaved changes of the page stay
  // in it and can still be saved (the sessions outlive the restart), and reloading with some left asks first. While the
  // server does not answer (it restarts during an update), a page with unsaved changes is told to stay open.
  const buildMeta = document.querySelector('meta[name="app-build"]');
  const pageBuild = buildMeta?.getAttribute('content') || '';
  const pageVersion = buildMeta?.dataset.version || '';
  let updateNotice = null, updateDismissed = '', unreachableBanner = null, failedPolls = 0;
  const reloadPage = async () => {
    const unsaved = unsavedChanges();
    if (unsaved.length) {
      const message = `These changes are not saved yet: ${unsaved.join(', ')}. Reload anyway and lose them? Close this and save them first to keep them.`;
      const confirmed = typeof window.showConfirmDialog === 'function'
        ? await window.showConfirmDialog(message, {title: 'Unsaved changes', confirmLabel: 'Reload and lose them', tone: 'danger'})
        : window.confirm(message);
      if (!confirmed) return;
    }
    window.location.reload();
  };
  function showServerUpdate(reply) {
    if (!pageBuild || !reply.build || reply.build === pageBuild || updateDismissed === reply.build) return;
    const unsaved = unsavedChanges();
    const version = reply.version && reply.version !== pageVersion ? ` to v${reply.version}` : '';
    if (!updateNotice) {
      updateNotice = el('div', {class: 'server-update-notice', role: 'alert'});
      document.body.append(updateNotice);
    }
    updateNotice.replaceChildren(icon('<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>'),
      el('div', {class: 'server-update-text'},
        el('strong', {text: `DriveTest Analyzer was updated${version}.`}),
        el('span', {text: unsaved.length
          ? ` Your unsaved changes are kept on this page (${unsaved.join(', ')}): save them as usual, then reload the page to see the latest changes.`
          : ' Reload the page (or sign in again) to see the latest changes.'})),
      el('button', {type: 'button', class: 'server-update-reload', text: unsaved.length ? 'Reload' : 'Reload now', onclick: reloadPage}),
      el('button', {type: 'button', class: 'server-update-close', 'aria-label': 'Close', title: 'Remind me later',
        onclick: () => { updateDismissed = reply.build; updateNotice?.remove(); updateNotice = null; }}, '×'));
  }
  function showUnreachable(reachable) {
    failedPolls = reachable ? 0 : failedPolls + 1;
    const unsaved = reachable ? [] : unsavedChanges();
    if (reachable || failedPolls < 2 || !unsaved.length) { unreachableBanner?.remove(); unreachableBanner = null; return; }
    if (!unreachableBanner) {
      unreachableBanner = el('div', {class: 'server-update-notice is-waiting', role: 'status'});
      document.body.append(unreachableBanner);
    }
    unreachableBanner.replaceChildren(icon(ICONS.clock), el('div', {class: 'server-update-text'},
      el('strong', {text: 'The server is not answering (it may be restarting for an update).'}),
      el('span', {text: ` Keep this page open: your unsaved changes (${unsaved.join(', ')}) are kept, and you can save them once it answers again.`})));
  }

  // -- the last use ---------------------------------------------------------------------------------------------
  // When the user last touched the mouse, the keyboard or the screen in any page of this browser. A page that reloads by
  // itself (an update of the server) is not a use, so the time is kept beside the pages.
  const LAST_USE = 'drivetest-analyzer:last-use';
  let lastUse = 0;
  const keptUse = () => { try { return Number(window.localStorage.getItem(LAST_USE)) || 0; } catch (_error) { return 0; } };
  const noteUse = () => {
    const now = Date.now();
    if (now - lastUse < 5000) return;
    lastUse = now;
    try { window.localStorage.setItem(LAST_USE, String(now)); } catch (_error) { /* this page only */ }
  };
  if (!keptUse()) noteUse();
  ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'].forEach((name) => window.addEventListener(name, noteUse, {passive: true, capture: true}));
  const unusedSeconds = () => Math.max(0, Math.round((Date.now() - Math.max(lastUse, keptUse())) / 1000));

  // -- the poll -------------------------------------------------------------------------------------------------
  async function poll(options = {}) {
    window.clearTimeout(pollTimer);
    let reply = null;
    try {
      reply = await request('/api/demo-mode/heartbeat', {tab, unsaved: unsavedChanges(), leave: Boolean(options.leave), idle: unusedSeconds()}, true);
    } catch (_error) {
      reply = null;
    }
    showUnreachable(Boolean(reply));
    if (reply) showServerUpdate(reply);
    if (reply?.left_unused) {
      window.location.assign(`/login?${new URLSearchParams({unused: '1', next: window.location.pathname + window.location.search})}`);
      return;
    }
    if (reply) {
      if (reply.signed_out || (reply.authenticated === false && (leaving || reply.active))) {
        window.location.assign(SIGNED_OUT_URL);
        return;
      }
      // The green dot of the users online in the Users table (admins and super-admins are told who is online).
      if (Array.isArray(reply.online)) {
        const online = new Set(reply.online);
        document.querySelectorAll('[data-user-online]').forEach((holder) => {
          const dot = holder.querySelector('.user-online-dot');
          if (dot) dot.hidden = !online.has(holder.dataset.userOnline);
        });
        document.dispatchEvent(new CustomEvent('users-online-changed'));
      }
      state = {...reply, manage: Boolean(reply.manage)};
      leaving = reply.active && reply.leaving ? reply.leaving : null;
      if (leaving) showLeaving(reply);
      else {
        leavingView?.close(); leavingView = null; leavingBanner?.remove(); leavingBanner = null; savePromptShown = false;
        document.documentElement.classList.remove('demo-mode-saving');
      }
      ensurePill();
      showUpcoming(reply);
      if (reply.time_up) timeUp();
      fillTimes();
    }
    // (While the server does not answer, it is asked again sooner, to tell of its update as soon as it is back.)
    const fast = leaving || (state.active && state.manage) || !reply;
    pollTimer = window.setTimeout(poll, fast ? FAST_POLL : NORMAL_POLL);
  }

  // -- a demo scheduled --------------------------------------------------------------------------------------------
  // Every user is told from an hour before (a banner, which can always be closed: closed earlier, it shows again 10
  // minutes before the demo; closed in those 10 minutes, it stays closed); the admins and super-admins see it at any
  // time in the app bar, to change or cancel it.
  let upcomingBanner = null;
  let schedulePill = null;
  const UPCOMING_CLOSED = 'drivetest-analyzer:demo-upcoming-closed';
  function showUpcoming(reply) {
    const upcoming = !reply.active ? reply.upcoming : null;
    let closed = '';
    try { closed = window.localStorage.getItem(UPCOMING_CLOSED) || ''; } catch (_error) { closed = ''; }
    const soon = upcoming && new Date(upcoming.starts_at).getTime() - Date.now() <= 10 * 60000;
    const key = upcoming ? `${upcoming.starts_at}|${upcoming.expected_end}` : '';
    if (!upcoming || closed === `${key}|soon` || (closed === key && !soon)) {
      upcomingBanner?.remove(); upcomingBanner = null;
    } else {
      if (!upcomingBanner) {
        upcomingBanner = el('div', {class: 'demo-mode-upcoming', role: 'status'});
        document.body.append(upcomingBanner);
      }
      const minutes = Math.max(0, Math.round((new Date(upcoming.starts_at).getTime() - Date.now()) / 60000));
      upcomingBanner.replaceChildren(...[icon(ICONS.demo), el('div', {class: 'demo-mode-upcoming-text'},
        el('strong', {text: `Demo scheduled${minutes ? ` in ${formatDuration(minutes * 60)}` : ' now'}: `}),
        'DriveTest Analyzer will be unavailable from ',
        el('time', {'data-demo-mode-time': true, datetime: upcoming.starts_at, text: formatTime(upcoming.starts_at)}),
        ' to about ', el('time', {'data-demo-mode-time': true, datetime: upcoming.expected_end, text: formatTime(upcoming.expected_end)}),
        '. Save your work before then.', upcoming.message ? el('span', {class: 'demo-mode-upcoming-message', text: ` “${upcoming.message}”`}) : null),
        el('button', {type: 'button', class: 'demo-mode-upcoming-close', 'aria-label': 'Close',
          title: soon ? 'Hide it' : 'Hide it (it shows again 10 minutes before the demo)',
          onclick: () => {
            try { window.localStorage.setItem(UPCOMING_CLOSED, soon ? `${key}|soon` : key); } catch (_error) { /* per viewer only */ }
            upcomingBanner?.remove(); upcomingBanner = null;
          }}, '×')].filter(Boolean));
    }
    const schedule = !reply.active ? reply.schedule : null;
    if (!schedule || !topnav) { schedulePill?.remove(); schedulePill = null; return; }
    if (!schedulePill) {
      schedulePill = el('button', {type: 'button', class: 'topnav-link topnav-demo-pill is-scheduled', 'data-demo-mode-scheduled': true,
        title: 'A demo is scheduled: change it, start it now or cancel it', onclick: () => openDialog('start')},
      el('span', {class: 'topnav-demo-dot', 'aria-hidden': 'true'}), el('span', {}, 'DEMO at ', el('time', {'data-demo-mode-time': true})));
      topnav.prepend(schedulePill);
    }
    const time = schedulePill.querySelector('time');
    time.setAttribute('datetime', schedule.starts_at);
    time.textContent = formatTime(schedule.starts_at);
  }

  startButton?.addEventListener('click', () => {
    document.getElementById('topnav-user-options')?.hidePopover?.();
    openDialog('start');
  });
  ensurePill();
  poll();
})();
