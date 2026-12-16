// My tools (ticket #247): the tools of the user, those it may ask for, its requests and the requests it decides as an
// approver of a tool. Everything comes from /api/tools and goes back there; the page draws it again after each change.
(() => {
  const page = document.querySelector('[data-tools-page]');
  if (!(page instanceof HTMLElement)) return;
  const nextUrl = page.dataset.nextUrl || '';
  const noAccess = page.querySelector('[data-tools-no-access]')?.getAttribute('data-tools-no-access') || '';
  const message = page.querySelector('[data-tools-message]');
  let state = JSON.parse(document.querySelector('[data-tools-overview]')?.textContent || '{}');

  const el = (tag, attributes = {}, ...children) => {
    const node = document.createElement(tag);
    Object.entries(attributes).forEach(([key, value]) => {
      if (value === undefined || value === null || value === false) return;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    });
    children.flat().forEach((child) => { if (child !== null && child !== undefined && child !== false) node.append(child); });
    return node;
  };
  const say = (text, tone = '') => {
    if (!(message instanceof HTMLElement)) return;
    message.textContent = text;
    message.className = `alert${tone ? ` alert-${tone}` : ''}`;
    message.hidden = !text;
  };
  const api = async (url, body) => {
    const response = await fetch(url, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json'},
                                       body: JSON.stringify(body || {})});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `The server answered ${response.status}.`);
    return data;
  };
  const when = (value) => (value ? new Date(value).toLocaleString('en-GB', {dateStyle: 'medium', timeStyle: 'short'}) : '');
  const titleOf = (tool) => (state.tools || []).find((item) => item.tool === tool)?.title || tool;

  const card = (tool) => {
    const opens = tool.has && tool.address;
    const body = [
      // (Its logo, uploaded with its client in Super Admin; else its initials in its colour.)
      tool.logo_url ? el('img', {class: 'tools-card-mark tools-card-logo', src: tool.logo_url, alt: `${tool.title} logo`})
        : el('span', {class: 'tools-card-mark', text: tool.title.slice(0, 2).toUpperCase()}),
      el('div', {class: 'tools-card-copy'},
        el('strong', {text: tool.title}),
        el('small', {text: tool.description || ''}),
        tool.has && tool.role ? el('span', {class: 'tools-card-role', text: tool.role}) : null),
    ];
    if (opens) {
      return el('a', {class: 'tools-card is-yours', href: tool.address, style: `--tool-color: ${tool.color || '#1E61A3'}`,
                      'data-tool': tool.tool}, ...body, el('span', {class: 'tools-card-open', text: 'Open'}));
    }
    if (tool.has) {
      return el('div', {class: 'tools-card is-yours', style: `--tool-color: ${tool.color || '#1E61A3'}`, 'data-tool': tool.tool,
                        title: 'Your account has this tool; open it from its own address.'}, ...body);
    }
    return el('div', {class: 'tools-card', style: `--tool-color: ${tool.color || '#1E61A3'}`, 'data-tool': tool.tool}, ...body,
      tool.pending
        ? el('span', {class: 'tools-card-pending', text: `Requested ${when(tool.pending.requested_at)}`})
        : el('button', {type: 'button', class: 'tools-card-ask', onclick: () => openForm(tool), text: 'Ask for access'}));
  };

  // The form of a request, in a dialog over the page: the tool (its logo, or its initials in its colour), its role when it
  // has roles, and why; its approvers decide. Cancel, Escape or a click outside close it.
  const openForm = (tool) => {
    page.querySelectorAll('.tools-request-dialog').forEach((open) => open.remove());
    const role = tool.roles?.length ? el('select', {name: 'role'}, ...tool.roles.map((name) => el('option', {value: name, text: name}))) : null;
    // Every tool is of a workspace: those the user has, and others it may ask for with the tool.
    const own = state.workspaces || [];
    const needed = tool.tool !== 'dt-analyzer';
    const groups = needed ? (state.workspace_groups || []).filter((group) => !group.workspaces.every((name) => own.includes(name))) : [];
    const boxes = groups.map((group) => el('input', {type: 'checkbox', value: String(group.id)}));
    const workspaces = !needed ? null : el('fieldset', {class: 'tools-request-workspaces'},
      el('legend', {text: 'Workspaces'}),
      el('p', {class: 'tools-request-hint', text: own.length
        ? `You will open ${tool.title} of the workspaces you have: ${own.join(', ')}.${groups.length ? ' Choose others only if you need them:' : ''}`
        : groups.length ? `Choose at least one: you open ${tool.title} of those workspaces.` : 'No workspace can be requested yet: ask the administrator.'}),
      ...groups.map((group, index) => el('label', {}, boxes[index], el('span', {}, el('strong', {text: group.name}),
        el('small', {text: ` ${group.workspaces.join(', ')}`})))));
    const reason = el('textarea', {name: 'reason', rows: '4', maxlength: '1000', placeholder: 'Project, team, what you will use it for'});
    const problem = el('p', {class: 'alert', role: 'alert', hidden: true});
    const mark = tool.logo_url ? el('img', {class: 'tools-card-mark tools-card-logo', src: tool.logo_url, alt: `${tool.title} logo`})
      : el('span', {class: 'tools-card-mark', text: tool.title.slice(0, 2).toUpperCase()});
    const dialog = el('dialog', {class: 'tools-request-dialog', 'aria-label': `Ask for access to ${tool.title}`});
    dialog.style.setProperty('--tool-color', tool.color || '#1E61A3');
    const form = el('form', {class: 'tools-request-form'},
      el('header', {class: 'tools-request-head'}, mark,
        el('div', {}, el('h3', {text: `Ask for access to ${tool.title}`}), tool.description ? el('p', {text: tool.description}) : null)),
      role ? el('label', {}, 'Role', role) : null,
      workspaces,
      el('label', {}, 'Why you need it', reason),
      el('p', {class: 'tools-request-hint', text: 'The approvers of the tool decide; you get an email when they do.'}),
      problem,
      el('div', {class: 'tools-request-actions'},
        el('button', {type: 'button', class: 'tools-secondary', onclick: () => dialog.close(), text: 'Cancel'}),
        el('button', {type: 'submit', text: 'Send request'})));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const chosen = boxes.filter((box) => box.checked).map((box) => Number(box.value));
      if (needed && !own.length && !chosen.length) {
        problem.textContent = 'Choose at least one workspace.';
        problem.hidden = false;
        return;
      }
      const send = form.querySelector('button[type="submit"]');
      send.disabled = true;
      try {
        state = await api('/api/tools/requests', {tool: tool.tool, role: role ? role.value : '', reason: reason.value,
                                                   workspace_group_ids: chosen});
        dialog.close();
        say(`Your request for ${tool.title} was sent to its approvers. You will get an email when they decide.`, 'success');
        draw();
      } catch (error) {
        send.disabled = false;
        problem.textContent = error.message;
        problem.hidden = false;
      }
    });
    dialog.append(form);
    // (A click on the shade around it closes it.)
    dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
    dialog.addEventListener('close', () => dialog.remove());
    page.append(dialog);
    dialog.showModal();
    reason.focus();
  };

  const requestRow = (item, deciding) => {
    const row = el('article', {class: 'tools-request'},
      el('div', {class: 'tools-request-copy'},
        el('strong', {text: deciding ? `${item.name || item.username} · ${titleOf(item.tool)}` : titleOf(item.tool)}),
        el('small', {text: [item.role && `Role ${item.role}`, item.workspaces?.length && `Workspaces: ${item.workspaces.join(', ')}`, `Asked ${when(item.requested_at)}`,
                            item.status !== 'pending' && `${item.status[0].toUpperCase()}${item.status.slice(1)}${item.decided_by ? ` by ${item.decided_by}` : ''}`]
          .filter(Boolean).join(' · ')}),
        item.reason ? el('p', {text: item.reason}) : null,
        item.note ? el('p', {class: 'tools-request-note', text: item.note}) : null));
    if (deciding) {
      const note = el('input', {type: 'text', maxlength: '1000', placeholder: 'Note for the user (optional)'});
      const decide = (approve) => async () => {
        try {
          state = await api(`/api/tools/requests/${item.id}/decision`, {approve, note: note.value});
          say(`${approve ? 'Granted' : 'Refused'}: ${titleOf(item.tool)} for ${item.username}.`, 'success');
          draw();
        } catch (error) {
          say(error.message, 'error');
        }
      };
      row.append(el('div', {class: 'tools-request-actions'}, note,
        item.super_admin_only ? el('span', {class: 'tools-request-hint', text: 'It opens other workspaces in DT Analyzer too: a super-admin grants it.'})
          : el('button', {type: 'button', onclick: decide(true), text: 'Grant'}),
        el('button', {type: 'button', class: 'tools-danger', onclick: decide(false), text: 'Refuse'})));
    } else if (item.status === 'pending') {
      row.append(el('div', {class: 'tools-request-actions'}, el('button', {
        type: 'button', class: 'tools-secondary', text: 'Withdraw',
        onclick: async () => {
          try {
            state = await api(`/api/tools/requests/${item.id}/cancel`);
            draw();
          } catch (error) {
            say(error.message, 'error');
          }
        }})));
    }
    return row;
  };

  const draw = () => {
    const tools = state.tools || [];
    const mine = tools.filter((tool) => tool.has);
    const others = tools.filter((tool) => !tool.has);
    page.querySelector('[data-tools-mine]').replaceChildren(...mine.map(card));
    page.querySelector('[data-tools-mine-empty]').hidden = mine.length > 0;
    page.querySelector('[data-tools-others]').replaceChildren(...others.map(card));
    page.querySelector('[data-tools-others-section]').hidden = !others.length;
    const approvals = state.approvals || [];
    page.querySelector('[data-tools-approvals]').replaceChildren(...approvals.map((item) => requestRow(item, true)));
    page.querySelector('[data-tools-approvals-section]').hidden = !approvals.length;
    const requests = state.requests || [];
    page.querySelector('[data-tools-requests]').replaceChildren(...requests.map((item) => requestRow(item, false)));
    page.querySelector('[data-tools-requests-section]').hidden = !requests.length;
    // Sent here by a tool, now given: back to it.
    if (noAccess && nextUrl && mine.some((tool) => tool.tool === noAccess)) window.location.assign(nextUrl);
  };

  draw();
  // From a tool the user does not have: its form is open at once.
  const missing = (state.tools || []).find((tool) => tool.tool === noAccess && !tool.has && !tool.pending);
  if (missing) openForm(missing);
})();
