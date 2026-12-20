// User Feedback, in Super Admin: the settings of the question, the scores by area and version and every answer.
(() => {
  const panel = document.querySelector('[data-feedback-panel]');
  if (!panel) return;
  const find = (name) => panel.querySelector(`[data-feedback-${name}]`);
  let state = null;
  let days = 90;
  // The replies opened, which stay so when the answers are drawn again.
  const opened = new Set();
  const el = (tag, className = '', text = '') => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== '') node.textContent = text;
    return node;
  };
  const call = async (method, path = '', body) => {
    const response = await fetch(`/api/super-admin/feedback${path}`, {method, cache: 'no-store',
      headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined});
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof answer.detail === 'string' ? answer.detail : 'The change could not be made.');
    return answer;
  };
  const say = (text, name = 'notice') => {
    ['error', 'notice'].forEach((item) => { find(item).hidden = true; });
    if (!text) return;
    find(name).textContent = text;
    find(name).hidden = false;
  };
  const act = async (work, done) => {
    try {
      const answer = await work();
      if (answer.answers) state = answer;
      draw();
      say(done ? done(answer) : '');
    } catch (error) {
      draw();
      say(error.message, 'error');
    }
  };
  const mean = (values) => (values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null);
  const scoresOf = (answers, area) => answers.map((item) => item.scores[area]).filter((score) => score !== undefined);
  const everyScore = (answers) => answers.flatMap((item) => Object.values(item.scores));
  const level = (value) => (value < 2.5 ? 1 : value < 3.3 ? 2 : value < 3.8 ? 3 : value < 4.3 ? 4 : 5);
  const date = (value) => new Date(value).toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
  // (0.12.9 before 0.12.11.)
  const byVersion = (one, other) => one.localeCompare(other, 'en', {numeric: true});
  const change = (now, before, since) => {
    if (now === null || before === null) return el('em');
    const step = Math.round((now - before) * 10) / 10;
    const node = el('em', step < 0 ? 'is-down' : step > 0 ? 'is-up' : '', step ? `${step < 0 ? '▼' : '▲'} ${Math.abs(step).toFixed(1)}` : '=');
    node.title = `Against ${since}`;
    return node;
  };

  const draw = () => {
    if (!state) return;
    const {settings, areas} = state;
    find('enabled').checked = settings.enabled;
    find('state').textContent = settings.enabled ? 'Enabled' : 'Disabled';
    find('days').value = settings.days;
    find('sign-ins').value = settings.sign_ins;
    const since = days ? Date.now() - days * 86400000 : 0;
    const answers = state.answers.filter((item) => new Date(item.created_at).getTime() >= since);
    const overall = mean(everyScore(answers));
    find('pill').textContent = overall === null ? (settings.enabled ? 'No answers yet' : 'Disabled') : `${overall.toFixed(1)} / 5`;
    panel.querySelectorAll('[data-feedback-period] button').forEach((button) => button.setAttribute('aria-pressed', String(Number(button.dataset.days) === days)));
    const versions = [...new Set(answers.map((item) => item.app_version))].sort(byVersion);
    const [last, previous] = [versions.at(-1), versions.at(-2)];
    const of = (version) => answers.filter((item) => item.app_version === version);
    const scored = areas.map((area) => ({...area, average: mean(scoresOf(answers, area.key)),
      now: last ? mean(scoresOf(of(last), area.key)) : null, before: previous ? mean(scoresOf(of(previous), area.key)) : null,
      low: answers.filter((item) => item.scores[area.key] <= state.low_score)})).filter((area) => area.average !== null)
      .sort((one, other) => one.average - other.average);

    const figure = (label, value, note, small = false) => {
      const box = el('div');
      box.append(el('small', '', label), el('b', small ? 'is-text' : '', value));
      box.append(typeof note === 'string' ? el('small', '', note) : note);
      return box;
    };
    const people = new Set(answers.map((item) => item.username.toLowerCase())).size;
    const trend = el('small');
    if (previous) trend.append(change(mean(everyScore(of(last))), mean(everyScore(of(previous))), `v${previous}`), ` v${last} against v${previous}`);
    else trend.textContent = last ? `v${last}` : 'Nobody has answered yet';
    find('figures').replaceChildren(
      figure('Overall', overall === null ? '–' : `${overall.toFixed(1)} / 5`, trend),
      figure('Answers', String(answers.length), `${people} of ${state.users.length} users`),
      figure('To improve', scored[0]?.title || '–', scored[0] ? `${scored[0].average.toFixed(1)} / 5` : '', true),
      figure('Waiting for an answer', String(state.waiting), state.later ? `${state.later} left it for later` : 'Of those asked by hand'));

    const empty = () => el('p', 'table-help', 'No feedback in this period.');
    find('areas').replaceChildren(...(scored.length ? scored.map((area) => {
      const row = el('div', 'feedback-area');
      const track = el('div', 'feedback-track');
      const bar = el('i', `is-level-${level(area.average)}`);
      bar.style.width = `${area.average * 20}%`;
      track.append(bar);
      row.append(el('span', '', area.title), track, el('b', '', area.average.toFixed(1)), change(area.now, area.before, `v${previous}`));
      row.title = `${area.title}: ${scoresOf(answers, area.key).length} scores`;
      return row;
    }) : [empty()]));

    const toImprove = scored.filter((area) => area.average < 3.8 || area.low.length).sort((one, other) => other.low.length - one.low.length || one.average - other.average).slice(0, 3);
    find('improve').replaceChildren(...(toImprove.length ? toImprove.map((area) => {
      const box = el('div', `feedback-improve is-level-${level(area.average)}`);
      box.append(el('b', '', `${area.title} · ${area.average.toFixed(1)}`));
      const said = [...new Set(area.low.map((item) => item.reasons[area.key]).filter(Boolean))].slice(0, 2);
      box.append(el('small', '', area.low.length ? `${area.low.length} gave 1 or 2` : 'Nobody gave 1 or 2'));
      said.forEach((text) => box.append(el('q', '', text)));
      if (area.key === 'response_times' && state.measured) box.append(el('small', '', `Measured now: p95 ${state.measured.p95}, p99 ${state.measured.p99}`));
      return box;
    }) : [scored.length ? el('p', 'table-help', 'Every area is at 3.8 or more, and nobody gave 1 or 2.') : empty()]));

    // (The newest version first: a phone shows it without scrolling.)
    const columns = versions.slice(-8).reverse();
    const table = el('table', 'feedback-versions');
    const head = el('tr');
    head.append(el('th'), ...columns.map((version) => el('th', '', `v${version}`)));
    table.append(head, ...areas.map((area) => {
      const row = el('tr');
      row.append(el('th', '', area.title), ...columns.map((version) => {
        const scores = scoresOf(of(version), area.key);
        const cell = el('td', scores.length ? `is-level-${level(mean(scores))}` : '', scores.length ? mean(scores).toFixed(1) : '–');
        cell.title = `${scores.length} score${scores.length === 1 ? '' : 's'}`;
        return cell;
      }));
      return row;
    }));
    find('versions').replaceChildren(versions.length ? table : empty());

    const titles = Object.fromEntries(areas.map((area) => [area.key, area.title]));
    const shown = answers.filter((item) => !find('open').checked || !item.handled_at);
    find('answers').replaceChildren(...(shown.length ? shown.slice(0, 100).map((item) => {
      const row = el('article', `feedback-answer${item.handled_at ? ' is-handled' : ''}`);
      const top = el('header');
      const who = el('div');
      who.append(el('b', '', item.name), el('small', '', [item.workspace, date(item.created_at), `v${item.app_version}`,
        item.origin === 'requested' ? 'Requested' : 'Automatic'].filter(Boolean).join(' · ')));
      top.append(who, el('span', `feedback-score is-level-${item.average === null ? 0 : level(item.average)}`, item.average === null ? '–' : item.average.toFixed(1)));
      const chips = el('div', 'feedback-chips');
      chips.append(...areas.filter((area) => item.scores[area.key]).map((area) => {
        const chip = el('span', '', `${area.title} `);
        chip.append(el('b', `is-level-${level(item.scores[area.key])}`, String(item.scores[area.key])));
        return chip;
      }));
      row.append(top, chips);
      Object.entries(item.reasons).forEach(([area, text]) => {
        const line = el('p');
        line.append(el('strong', '', `${titles[area] || area}: `), text);
        row.append(line);
      });
      if (item.comment) row.append(el('p', '', item.comment));
      item.replies.forEach((reply) => {
        const box = el('details', `feedback-reply${reply.from_user ? ' is-from-user' : ''}`);
        box.open = opened.has(reply.id);
        box.addEventListener('toggle', () => opened[box.open ? 'add' : 'delete'](reply.id));
        box.append(el('summary', '', [reply.from_user ? 'Answer' : 'Reply', reply.created_by, date(reply.created_at), reply.emailed ? 'Emailed' : 'Not emailed',
          reply.read_at ? `Read ${date(reply.read_at)}` : 'Not read yet'].join(' · ')), window.RichText.render(reply.body, {className: 'feedback-reply-text'}));
        row.append(box);
      });
      const foot = el('footer');
      const answer = el('button', '', item.replies.length ? 'Reply Again' : 'Reply');
      answer.type = 'button';
      answer.addEventListener('click', () => openReply(item, titles));
      foot.append(answer);
      if (item.ticket_id) {
        const link = el('a', '', `Ticket #${item.ticket_id}`);
        link.href = `/tickets/${item.ticket_id}`;
        foot.append(link);
      } else {
        const ticket = el('button', '', 'Open A Ticket');
        ticket.type = 'button';
        ticket.addEventListener('click', () => act(() => call('POST', `/${item.id}/ticket`, {}), (answer) => `Ticket #${answer.ticket} opened.`));
        foot.append(ticket);
      }
      const handled = el('button', '', item.handled_at ? 'Mark As Not Handled' : 'Mark As Handled');
      handled.type = 'button';
      handled.addEventListener('click', () => act(() => call('POST', `/${item.id}/handled`, {handled: !item.handled_at})));
      foot.append(handled);
      row.append(foot);
      return row;
    }) : [empty()]));
    drawNeverAsked();
    find('requests-card').hidden = !state.requests.length;
    find('requests').replaceChildren(...state.requests.map((item) => el('li', '',
      `${date(item.created_at)} · ${item.audience} · ${item.answered} of ${item.asked} answered${item.discarded ? `, ${item.discarded} discarded` : ''} · by ${item.created_by}`)));
  };

  // The reply to a user, with what it wrote in view.
  const openReply = (item, titles) => {
    const dialog = el('dialog', 'feedback-dialog feedback-message');
    dialog.setAttribute('aria-label', `Reply to ${item.name}`);
    const form = el('form', 'feedback-form');
    const head = el('header', 'feedback-head');
    head.append(el('h2', '', `Reply to ${item.name}`), el('p', '', 'By email, and in a dialog the next time they open a page.'));
    const body = el('div', 'feedback-body');
    const said = [...Object.entries(item.reasons).map(([area, text]) => [titles[area] || area, text]), ...(item.comment ? [['', item.comment]] : [])];
    if (said.length) {
      const quote = el('blockquote');
      said.forEach(([area, text]) => {
        const line = el('p');
        if (area) line.append(el('strong', '', `${area}: `));
        line.append(text);
        quote.append(line);
      });
      const box = el('div', 'feedback-reply');
      box.append(quote);
      body.append(box);
    }
    const text = el('textarea', 'feedback-comment');
    text.setAttribute('data-no-persist', '');
    text.setAttribute('aria-label', 'Reply');
    text.rows = 7;
    text.maxLength = 10000;
    text.placeholder = 'Write the reply';
    const line = el('label', 'feedback-choice');
    const handled = el('input');
    handled.type = 'checkbox';
    handled.setAttribute('data-no-persist', '');
    handled.defaultChecked = true;
    line.append(handled, 'Mark as handled');
    line.hidden = Boolean(item.handled_at);
    const problem = el('p', 'alert');
    problem.setAttribute('role', 'alert');
    problem.hidden = true;
    const actions = el('div', 'feedback-actions');
    const cancel = el('button', 'feedback-later', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => dialog.close());
    const send = el('button', 'feedback-send', 'Send Reply');
    send.type = 'submit';
    actions.append(cancel, send);
    body.append(text, line, problem, actions);
    window.RichText.attach(text, {docClass: 'feedback-reply-text', label: 'Reply', onSubmit: () => form.requestSubmit()});
    form.append(head, body);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      send.disabled = true;
      send.textContent = 'Sending…';
      try {
        state = await call('POST', `/${item.id}/reply`, {body: text.value, handled: !item.handled_at && handled.checked});
        dialog.close();
        draw();
        say(state.emailed ? `Reply emailed to ${item.name}, who also sees it the next time they open a page.`
          : `${item.name} sees the reply the next time they open a page. ${state.has_email ? 'The email could not be sent: see App Events and Admin → Email Delivery.' : 'It was not emailed: the account has no email address.'}`);
      } catch (error) {
        send.disabled = false;
        send.textContent = 'Send Reply';
        problem.textContent = error.message;
        problem.hidden = false;
      }
    });
    dialog.append(form);
    dialog.addEventListener('close', () => dialog.remove());
    document.body.append(dialog);
    dialog.showModal();
    text.focus();
  };

  const drawNeverAsked = () => {
    find('never-card').hidden = !state.never_asked.length;
    find('never').replaceChildren(...state.never_asked.map((user) => {
      const row = el('li', '', `${user.name} · since ${date(user.since)} `);
      const again = el('button', '', 'Ask Again');
      again.type = 'button';
      again.addEventListener('click', () => act(() => call('POST', '/ask-again', {username: user.username}), () => `${user.name} is asked again, with its days and sign-ins from zero.`));
      row.append(again);
      return row;
    }));
  };

  const save = () => act(() => call('PUT', '/settings', {enabled: find('enabled').checked, days: Number(find('days').value), sign_ins: Number(find('sign-ins').value)}),
    (answer) => (answer.settings.enabled ? `Every user is asked every ${answer.settings.days} days or ${answer.settings.sign_ins} sign-ins.` : 'The users are asked only when you request it.'));
  ['enabled', 'days', 'sign-ins'].forEach((name) => find(name).addEventListener('change', save));
  find('open').addEventListener('change', draw);
  find('period').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-days]');
    if (button) { days = Number(button.dataset.days); draw(); }
  });

  find('request').addEventListener('click', () => {
    if (!state) return;
    const dialog = el('dialog', 'feedback-dialog feedback-request');
    // (The pages keep and fill their fields again by themselves, never those of this dialog; and the administration ones
    // take every new field to its default value, so what the browser remembers does not enter it.)
    const field = (values) => { const input = el('input'); input.setAttribute('data-no-persist', ''); return Object.assign(input, values); };
    dialog.setAttribute('aria-label', 'Request feedback now');
    const form = el('form', 'feedback-form');
    const head = el('header', 'feedback-head');
    head.append(el('h2', '', 'Request feedback now'), el('p', '', 'They are asked the next time they open a page, and their days and sign-ins start again.'));
    const body = el('div', 'feedback-body');
    const choice = (value, label) => {
      const line = el('label', 'feedback-choice');
      const input = field({type: 'radio', name: 'audience', value});
      line.append(input, label);
      return line;
    };
    const list = (name, items) => {
      const box = el('div', 'feedback-list');
      box.dataset.audience = name;
      box.hidden = true;
      const option = (value, label, className = '') => {
        const line = el('label', className);
        const input = field({type: 'checkbox', value});
        line.append(input, label);
        return line;
      };
      const lines = items.map(([value, label]) => option(value, label));
      const inputs = lines.map((line) => line.firstElementChild);
      inputs.forEach((input) => { input.dataset.chosen = '1'; });
      const every = option('', `Select all (${items.length})`, 'feedback-select-all');
      every.firstElementChild.addEventListener('change', (event) => inputs.forEach((input) => { input.checked = event.target.checked; }));
      box.addEventListener('change', () => {
        const count = inputs.filter((input) => input.checked).length;
        every.firstElementChild.checked = count === inputs.length;
        every.firstElementChild.indeterminate = count > 0 && count < inputs.length;
      });
      if (items.length) box.append(every, ...lines);
      else box.append(el('span', 'table-help', 'None yet.'));
      return box;
    };
    // Who knows the tool enough: the limits of the automatic question, which can be changed for this request only.
    const limits = {};
    const enough = el('label', 'feedback-choice feedback-enough');
    const enoughChoice = field({type: 'radio', name: 'audience', value: 'experienced', checked: true});
    const limit = (key, max, label) => {
      const input = field({type: 'number', min: '1', max: String(max), defaultValue: String(state.settings[key])});
      input.setAttribute('aria-label', label);
      input.addEventListener('focus', () => { enoughChoice.checked = true; form.dispatchEvent(new Event('change')); });
      limits[key] = input;
      return input;
    };
    const reached = el('b', 'feedback-reached');
    const enoughText = el('span');
    enoughText.append('Users with at least ', limit('days', 365, 'Days of use'), ' days of use or ', limit('sign_ins', 1000, 'Sign-ins'), ' sign\u2011ins ', reached);
    enough.append(enoughChoice, enoughText);
    const countReached = () => {
      const [days, signIns] = [Number(limits.days.value), Number(limits.sign_ins.value)];
      reached.textContent = days > 0 && signIns > 0 ? `(${state.users.filter((user) => user.days >= days || user.sign_ins >= signIns).length})` : '';
    };
    Object.values(limits).forEach((input) => input.addEventListener('input', countReached));
    countReached();
    const problem = el('p', 'alert');
    problem.hidden = true;
    const actions = el('div', 'feedback-actions');
    const cancel = el('button', 'feedback-later', 'Cancel');
    cancel.type = 'button';
    cancel.addEventListener('click', () => dialog.close());
    const send = el('button', 'feedback-send', 'Request');
    send.type = 'submit';
    actions.append(cancel, send);
    body.append(enough,
      choice('all', `All users (${state.users.length})`),
      choice('groups', 'Workspace Groups'), list('groups', state.groups.map((group) => [String(group.id), `${group.name} (${group.users})`])),
      choice('users', 'Chosen users'), list('users', state.users.map((user) => [user.username, user.name])), problem, actions);
    form.append(head, body);
    // (The server checks the limits, only when they are the ones asked for.)
    form.noValidate = true;
    form.addEventListener('change', () => body.querySelectorAll('.feedback-list').forEach((box) => { box.hidden = box.dataset.audience !== form.elements.audience.value; }));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const audience = form.elements.audience.value;
      const chosen = [...body.querySelectorAll(`.feedback-list[data-audience="${audience}"] input[data-chosen]:checked`)].map((input) => input.value);
      send.disabled = true;
      try {
        state = await call('POST', '/requests', {audience, usernames: audience === 'users' ? chosen : [], group_ids: audience === 'groups' ? chosen.map(Number) : [],
          ...(audience === 'experienced' ? {days: Number(limits.days.value), sign_ins: Number(limits.sign_ins.value)} : {})});
        dialog.close();
        draw();
        say(`${state.asked} user${state.asked === 1 ? ' is' : 's are'} asked the next time they open a page.`);
      } catch (error) {
        send.disabled = false;
        problem.textContent = error.message;
        problem.hidden = false;
      }
    });
    dialog.append(form);
    dialog.addEventListener('close', () => dialog.remove());
    document.body.append(dialog);
    dialog.showModal();
  });
  act(() => call('GET'));
})();
