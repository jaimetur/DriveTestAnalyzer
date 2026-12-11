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

  // The form of a request: the role (when the tool has roles) and why.
  const openForm = (tool) => {
    page.querySelectorAll('.tools-request-form').forEach((form) => form.remove());
    const host = page.querySelector(`[data-tools-others] [data-tool="${CSS.escape(tool.tool)}"]`)
      || page.querySelector(`[data-tools-others]`);
    const role = tool.roles?.length ? el('select', {name: 'role'}, ...tool.roles.map((name) => el('option', {value: name, text: name}))) : null;
    const reason = el('textarea', {name: 'reason', rows: '3', maxlength: '1000', placeholder: 'Why you need it (project, team...)'});
    const form = el('form', {class: 'tools-request-form'},
      el('strong', {text: `Ask for access to ${tool.title}`}),
      role ? el('label', {}, 'Role', role) : null,
      el('label', {}, 'Reason', reason),
      el('div', {class: 'tools-request-actions'},
        el('button', {type: 'submit', text: 'Send request'}),
        el('button', {type: 'button', class: 'tools-secondary', onclick: () => form.remove(), text: 'Cancel'})));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        state = await api('/api/tools/requests', {tool: tool.tool, role: role ? role.value : '', reason: reason.value});
        say(`Your request for ${tool.title} was sent to its approvers. You will get an email when they decide.`, 'success');
        draw();
      } catch (error) {
        say(error.message, 'error');
      }
    });
    host.after(form);
    reason.focus();
  };

  const requestRow = (item, deciding) => {
    const row = el('article', {class: 'tools-request'},
      el('div', {class: 'tools-request-copy'},
        el('strong', {text: deciding ? `${item.name || item.username} · ${titleOf(item.tool)}` : titleOf(item.tool)}),
        el('small', {text: [item.role && `Role ${item.role}`, `Asked ${when(item.requested_at)}`,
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
        el('button', {type: 'button', onclick: decide(true), text: 'Grant'}),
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
