// The question about the tool every user is asked from time to time, or when a super-admin asks for it (src/modules/feedback).
// It waits for a quiet moment of a page just opened: never over another dialog nor while something is being typed.
(() => {
  const CHECKED = 'drivetest-analyzer:feedback-checked';
  const CHECK_EVERY = 2 * 60 * 1000;
  if (window.top !== window.self) return;
  const call = async (path, body) => {
    const response = await fetch(`/api/feedback${path}`, body === undefined ? {cache: 'no-store'}
      : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof answer.detail === 'string' ? answer.detail : 'The feedback could not be sent. Try again.');
    return answer;
  };
  const el = (tag, className = '', text = '') => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  };
  const busy = () => document.hidden || document.querySelector('dialog[open], .confirm-overlay:not([hidden]), .loading-overlay:not([hidden]), '
    + '.ds-overlay:not([hidden]), .dataset-preview-overlay:not([hidden]), .mobile-menu:not([hidden])')
    || document.documentElement.classList.contains('status-panel-open')
    || document.activeElement?.matches?.('input:not([type="checkbox"]):not([type="radio"]), textarea, select, [contenteditable="true"]');

  const open = (asked) => {
    const scores = {};
    const dialog = el('dialog', 'feedback-dialog');
    dialog.setAttribute('aria-labelledby', 'feedback-title');
    const form = el('form', 'feedback-form');
    const head = el('header', 'feedback-head');
    const title = el('h2', '', 'How is DT Analyzer working for you?');
    title.id = 'feedback-title';
    head.append(title, el('p', '', 'One minute. 1 is poor, 5 is excellent. Skip what you do not use.'));
    const body = el('div', 'feedback-body');
    const reasons = {};
    asked.areas.forEach((area) => {
      const row = el('div', 'feedback-row');
      const name = el('div');
      name.append(el('b', '', area.title), el('small', '', area.hint));
      const choices = el('div', 'feedback-scores');
      choices.setAttribute('role', 'group');
      choices.setAttribute('aria-label', area.title);
      const why = el('label', 'feedback-why', 'What would you improve?');
      why.hidden = true;
      const text = el('textarea');
      text.rows = 2;
      text.maxLength = 2000;
      why.append(text);
      reasons[area.key] = text;
      [1, 2, 3, 4, 5].forEach((score) => {
        const button = el('button', '', String(score));
        button.type = 'button';
        button.dataset.score = String(score);
        button.setAttribute('aria-pressed', 'false');
        button.addEventListener('click', () => {
          // (A second tap takes the score away.)
          scores[area.key] = scores[area.key] === score ? null : score;
          choices.querySelectorAll('button').forEach((item) => item.setAttribute('aria-pressed', String(Number(item.dataset.score) === scores[area.key])));
          why.hidden = !scores[area.key] || scores[area.key] > asked.low_score;
          problem.hidden = true;
        });
        choices.append(button);
      });
      row.append(name, choices);
      body.append(row, why);
    });
    const comment = el('textarea', 'feedback-comment');
    comment.rows = 3;
    comment.maxLength = 2000;
    comment.placeholder = 'Anything else? (optional)';
    comment.setAttribute('aria-label', 'Anything else? (optional)');
    const problem = el('p', 'alert');
    problem.setAttribute('role', 'alert');
    problem.hidden = true;
    const actions = el('div', 'feedback-actions');
    const later = el('button', 'feedback-later', 'Remind me later');
    later.type = 'button';
    const send = el('button', 'feedback-send', 'Send feedback');
    send.type = 'submit';
    actions.append(later, send);
    body.append(comment, problem, actions, el('p', 'feedback-note', `Sent with your name, date and version v${asked.version}, so we can come back to you.`));
    form.append(head, body);
    dialog.append(form);
    const close = () => { dialog.close(); dialog.remove(); };
    const leave = () => { call('/later', {}).catch(() => {}); close(); };
    later.addEventListener('click', leave);
    // (Escape leaves it for later too.)
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); leave(); });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      send.disabled = true;
      try {
        await call('', {scores, reasons: Object.fromEntries(Object.entries(reasons).map(([key, text]) => [key, text.value])), comment: comment.value});
        const thanks = el('div', 'feedback-thanks');
        thanks.append(el('h2', '', 'Thank you'), el('p', '', 'Your feedback helps decide what to improve next.'));
        form.replaceChildren(thanks);
        window.setTimeout(close, 1800);
      } catch (error) {
        send.disabled = false;
        problem.textContent = error.message;
        problem.hidden = false;
      }
    });
    document.body.append(dialog);
    dialog.showModal();
    call('/shown', {}).catch(() => {});
  };

  const check = async () => {
    let asked;
    try {
      if (Date.now() - Number(window.sessionStorage.getItem(CHECKED) || 0) < CHECK_EVERY) return;
      asked = await call('/due');
      if (!asked.due) window.sessionStorage.setItem(CHECKED, String(Date.now()));
    } catch (_error) {
      return;
    }
    if (!asked.due) return;
    const wait = () => (busy() ? window.setTimeout(wait, 5000) : open(asked));
    wait();
  };
  window.setTimeout(check, 4000);
})();
