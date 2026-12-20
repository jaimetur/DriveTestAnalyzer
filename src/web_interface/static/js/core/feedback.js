// The replies of a super-admin to the feedback of the user, and the question about the tool every user is asked from time to time, or when a super-admin asks for it (src/modules/feedback).
// It waits for a quiet moment of a page just opened: never over another dialog nor while something is being typed.
(() => {
  const CHECKED = 'drivetest-analyzer:feedback-checked';
  const {richTextJs, richTextCss} = document.currentScript.dataset;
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
    // When to be reminded, in the place of the buttons once asked for.
    const when = el('div', 'feedback-when');
    when.setAttribute('role', 'group');
    when.setAttribute('aria-label', 'Remind me in');
    when.hidden = true;
    when.append(el('span', '', 'Remind me in'));
    asked.later_hours.forEach((hours) => {
      const button = el('button', 'feedback-later', `${hours} h`);
      button.type = 'button';
      button.addEventListener('click', () => leave(hours));
      when.append(button);
    });
    const unsure = el('button', 'feedback-when-back', 'Back');
    unsure.type = 'button';
    when.append(unsure);
    const choose = (choosing) => {
      actions.hidden = choosing;
      when.hidden = !choosing;
      (choosing ? when.querySelector('button') : later).focus();
    };
    const discard = el('button', 'feedback-discard', 'Discard feedback');
    discard.type = 'button';
    body.append(comment, problem, actions, when, el('p', 'feedback-note', `Sent with your name, date and version v${asked.version}, so we can come back to you.`), discard);
    // Before discarding it: why it matters, and whether only this one or every one.
    const doubt = el('div', 'feedback-body feedback-doubt');
    doubt.hidden = true;
    doubt.append(el('h3', '', 'Are you sure?'),
      el('p', '', 'Your feedback is what tells us which part of the tool to improve next: what is slow, what is missing and what is hard to use. It takes one minute, and you can answer only what you want.'),
      el('p', '', 'If you still want to discard it, choose how:'));
    const option = (title, hint, neverAgain) => {
      const button = el('button', 'feedback-doubt-option');
      button.type = 'button';
      button.append(el('b', '', title), el('small', '', hint));
      button.addEventListener('click', async () => {
        try {
          await call('/discard', {never_again: neverAgain});
          close();
        } catch (error) {
          doubtProblem.textContent = error.message;
          doubtProblem.hidden = false;
        }
      });
      return button;
    };
    const doubtProblem = el('p', 'alert');
    doubtProblem.setAttribute('role', 'alert');
    doubtProblem.hidden = true;
    const back = el('button', 'feedback-send', 'Go back and answer');
    back.type = 'button';
    const show = (doubting) => {
      body.hidden = doubting;
      doubt.hidden = !doubting;
      dialog.scrollTop = 0;
      (doubting ? back : discard).focus();
    };
    discard.addEventListener('click', () => show(true));
    back.addEventListener('click', () => show(false));
    doubt.append(back, option('Discard only this one', 'You are asked again when it is time for the next one.', false),
      option('Discard all and do not ask me again', 'You are never asked again, unless a super-admin turns it on for you.', true), doubtProblem);
    form.append(head, body, doubt);
    dialog.append(form);
    const close = () => { dialog.close(); dialog.remove(); };
    const leave = (hours) => { call('/later', {hours}).catch(() => {}); close(); };
    later.addEventListener('click', () => choose(true));
    unsure.addEventListener('click', () => choose(false));
    // (Escape leaves it for later too, as late as it can be.)
    dialog.addEventListener('cancel', (event) => { event.preventDefault(); leave(Math.max(...asked.later_hours)); });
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

  // The formats of a reply (rich_text.js), loaded only with one to show in the pages without them.
  const richText = async () => {
    if (!document.querySelector('link[href*="/rich_text.css"]')) document.head.append(Object.assign(el('link'), {rel: 'stylesheet', href: richTextCss}));
    if (!window.RichText) await new Promise((resolve) => {
      const script = Object.assign(el('script'), {src: richTextJs, onload: resolve, onerror: resolve});
      document.head.append(script);
    });
    return window.RichText;
  };

  // What a super-admin replied, shown until the user closes it.
  const openReplies = async (replies) => {
    const rich = await richText();
    const dialog = el('dialog', 'feedback-dialog feedback-message');
    dialog.setAttribute('aria-labelledby', 'feedback-reply-title');
    const form = el('div', 'feedback-form');
    const head = el('header', 'feedback-head');
    // (Who replied to a user gets its answers here too.)
    const own = replies.some((reply) => reply.own);
    const title = el('h2', '', own ? 'Reply to your feedback' : 'Answer to your reply');
    title.id = 'feedback-reply-title';
    // (The focus on its title: on a button, a long reply would open at its end.)
    title.tabIndex = -1;
    head.append(title, el('p', '', own ? 'Thank you for telling us what to improve.' : `About the feedback of ${[...new Set(replies.map((reply) => reply.about))].join(', ')}.`));
    const body = el('div', 'feedback-body');
    const date = (value) => new Date(value).toLocaleDateString('en-GB', {day: 'numeric', month: 'short', year: 'numeric'});
    replies.forEach((reply) => {
      const box = el('article', 'feedback-reply');
      box.append(el('small', '', `${reply.from} · ${date(reply.created_at)}`),
        rich ? rich.render(reply.body, {className: 'feedback-reply-text'}) : el('p', '', reply.body));
      if (reply.quote || reply.said.length) {
        const said = el('blockquote');
        said.append(el('small', '', `${reply.quote || reply.own ? 'What you wrote' : `What ${reply.about} wrote`} on ${date(reply.quote ? reply.quote.created_at : reply.said_at)}`));
        if (reply.quote) said.append(rich ? rich.render(reply.quote.body, {className: 'feedback-reply-text'}) : el('p', '', reply.quote.body));
        else reply.said.forEach(([area, text]) => {
          const line = el('p');
          if (area) line.append(el('strong', '', `${area}: `));
          line.append(text);
          said.append(line);
        });
        box.append(said);
      }
      const start = el('button', 'feedback-later feedback-answer-reply', 'Answer');
      start.type = 'button';
      start.addEventListener('click', () => write(reply, box, start));
      box.append(start);
      body.append(box);
    });
    if (replies.some((reply) => reply.emailed)) body.append(el('p', 'feedback-note', 'You also have it in your email.'));
    const actions = el('div', 'feedback-actions');
    // The answer to one of them, in its place; the dialog is not closed meanwhile.
    let writing = false;
    const write = (reply, box, start) => {
      const form = el('form', 'feedback-answering');
      const text = el('textarea');
      text.setAttribute('data-no-persist', '');
      text.setAttribute('aria-label', 'Answer');
      text.rows = 5;
      text.maxLength = 10000;
      text.placeholder = 'Write your answer';
      const problem = el('p', 'alert');
      problem.setAttribute('role', 'alert');
      problem.hidden = true;
      const row = el('div', 'feedback-actions');
      const cancel = el('button', 'feedback-later', 'Cancel');
      cancel.type = 'button';
      const send = el('button', 'feedback-send', 'Send Answer');
      send.type = 'submit';
      row.append(cancel, send);
      form.append(text, problem, row);
      const state = (now) => {
        writing = now;
        actions.hidden = now;
        body.querySelectorAll('.feedback-answer-reply').forEach((button) => { button.hidden = now; });
      };
      cancel.addEventListener('click', () => { form.remove(); state(false); start.focus(); });
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        send.disabled = true;
        send.textContent = 'Sending…';
        try {
          await call(`/replies/${reply.id}/answer`, {body: text.value});
          form.remove();
          start.remove();
          box.append(el('p', 'feedback-answered', `Answer sent to ${reply.from}.`));
          state(false);
          done.focus();
        } catch (error) {
          send.disabled = false;
          send.textContent = 'Send Answer';
          problem.textContent = error.message;
          problem.hidden = false;
        }
      });
      state(true);
      box.append(form);
      rich?.attach(text, {docClass: 'feedback-reply-text', label: 'Answer', onSubmit: () => form.requestSubmit()});
      text.focus();
      form.scrollIntoView({block: 'nearest'});
    };
    const done = el('button', 'feedback-send', 'Got it');
    done.type = 'button';
    done.addEventListener('click', () => dialog.close());
    actions.append(el('span'), done);
    body.append(actions);
    form.append(head, body);
    dialog.append(form);
    dialog.addEventListener('cancel', (event) => { if (writing) event.preventDefault(); });
    dialog.addEventListener('close', () => {
      call('/replies/read', {replies: replies.map((reply) => reply.id)}).catch(() => {});
      dialog.remove();
    });
    document.body.append(dialog);
    dialog.showModal();
    title.focus();
    dialog.scrollTop = 0;
  };

  const check = async () => {
    let asked;
    try {
      if (Date.now() - Number(window.sessionStorage.getItem(CHECKED) || 0) < CHECK_EVERY) return;
      asked = await call('/due');
      if (!asked.due && !asked.replies.length) window.sessionStorage.setItem(CHECKED, String(Date.now()));
    } catch (_error) {
      return;
    }
    if (!asked.due && !asked.replies.length) return;
    // (The replies first: the question comes with the next page.)
    const wait = () => (busy() ? window.setTimeout(wait, 5000) : asked.replies.length ? openReplies(asked.replies) : open(asked));
    wait();
  };
  window.setTimeout(check, 4000);
})();
