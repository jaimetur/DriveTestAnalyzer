// Records the demo video of a module while it is used live on the demo instance (see src/modules/help/demo_videos.py):
// a headless Chromium driven through the DevTools protocol (over a pipe, no package needed) with a visible pointer that
// glides to what it clicks, keys typed one by one and the wheel scrolling, as a person using the tool.
//
//   node recorder.js narration <tour>                         prints the narration lines of a tour as JSON
//   node recorder.js record <tour> <base url> <out folder>     records it (env DEMO_USERNAME, DEMO_PASSWORD,
//                                                              DEMO_NARRATION = JSON {id: seconds}, DRIVETEST_ANALYZER_CHROMIUM)
//
// The out folder gets frames/NNNNNN.jpg and timeline.json: each frame with the second it was shown, when each narration
// line starts, the pauses with music only, and the length of the recording.
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const WIDTH = 1920;
const HEIGHT = 1080;

function loadTour(id) {
  if (!/^[a-z0-9-]+$/.test(id)) throw new Error(`Unknown tour ${id}`);
  return require(path.join(__dirname, 'tours', `${id}.js`));
}

// The narration lines of a tour in their order: {id, text}.
function narrationLines(tour) {
  const lines = [];
  const visit = (steps) => {
    for (const step of steps) {
      if (step.say) {
        const texts = typeof step.say === 'string' ? { en: step.say } : step.say;
        lines.push({ id: `${tour.id}-${lines.length + 1}`, text: texts.en, captions: texts });
      }
    }
  };
  visit(tour.steps);
  return lines;
}

// How long the browser may take to answer a command (a page busy with a large table takes seconds, never minutes).
const ANSWER_SECONDS = 120;

// --------------------------------------------------------------------------------------------- DevTools over a pipe
class Browser {
  constructor(executable) {
    this.profile = fs.mkdtempSync(path.join(os.tmpdir(), 'dta-demo-browser-'));
    this.process = spawn(executable, [
      '--headless=new', '--remote-debugging-pipe', `--user-data-dir=${this.profile}`, `--window-size=${WIDTH},${HEIGHT}`,
      '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--hide-scrollbars', '--mute-audio',
      '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--force-color-profile=srgb',
      '--lang=en-GB', '--no-sandbox', '--disable-dev-shm-usage',
      // (A server has no mouse: without it the pages take the browser for a touch screen and open the browser's own
      // lists instead of the application's, which only a pointer that hovers gets.)
      '--blink-settings=primaryPointerType=4,availablePointerTypes=4,primaryHoverType=2,availableHoverTypes=2', 'about:blank',
    ], {
      stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'],
      // (English everywhere the browser writes text of its own: dates, the file picker…, whatever the machine's locale.)
      env: { ...process.env, LANG: 'en_GB.UTF-8', LANGUAGE: 'en_GB:en', LC_ALL: 'en_GB.UTF-8' },
    });
    this.process.stderr.on('data', () => {});
    this.writer = this.process.stdio[3];
    this.reader = this.process.stdio[4];
    this.next = 1;
    this.pending = new Map();
    this.listeners = [];
    let buffer = Buffer.alloc(0);
    this.reader.on('data', (chunk) => {
      buffer = Buffer.concat([buffer, chunk]);
      let end;
      while ((end = buffer.indexOf(0)) >= 0) {
        const message = JSON.parse(buffer.subarray(0, end).toString('utf8'));
        buffer = buffer.subarray(end + 1);
        if (message.id && this.pending.has(message.id)) {
          const { resolve, reject, method } = this.pending.get(message.id);
          this.pending.delete(message.id);
          if (message.error) reject(new Error(`${method}: ${message.error.message}`)); else resolve(message.result);
        } else if (message.method) {
          for (const listener of this.listeners) listener(message);
        }
      }
    });
  }

  send(method, params = {}, sessionId = undefined) {
    const id = this.next++;
    const message = { id, method, params, ...(sessionId ? { sessionId } : {}) };
    return new Promise((resolve, reject) => {
      // (A browser that stops answering fails the video at once, saying where, instead of holding it until its time ends.)
      const late = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`The browser did not answer in ${ANSWER_SECONDS} s: ${method} ${JSON.stringify(params).slice(0, 300)}`));
      }, ANSWER_SECONDS * 1000);
      this.pending.set(id, { resolve: (value) => { clearTimeout(late); resolve(value); }, reject: (error) => { clearTimeout(late); reject(error); }, method });
      this.writer.write(`${JSON.stringify(message)}\0`);
    });
  }

  on(listener) { this.listeners.push(listener); }

  // (Chromium may still be writing its profile while it dies: its folder is removed once it has exited, retried, and a
  // folder left behind never fails a video already recorded.)
  async close() {
    const exited = this.process.exitCode !== null || this.process.signalCode !== null ? Promise.resolve()
      : new Promise((resolve) => { this.process.once('exit', resolve); setTimeout(resolve, 5000); });
    try { this.process.kill('SIGKILL'); } catch (error) { /* gone */ }
    await exited;
    try {
      fs.rmSync(this.profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
    } catch (error) {
      console.error(`The profile of the browser was left in ${this.profile}: ${error.message}`);
    }
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// The pointer, the click ripple and the chapter captions, drawn in the page (so the screencast shows them) above
// everything and never in the way of the clicks.
const OVERLAY = `(() => {
  if (window.__demo) return;
  const css = document.createElement('style');
  css.textContent = \`
    #__demo-pointer{position:fixed;left:0;top:0;width:30px;height:30px;z-index:2147483647;pointer-events:none;
      transform:translate(var(--x,960px),var(--y,540px));transition:transform var(--ms,0ms) cubic-bezier(.45,.05,.25,1);
      filter:drop-shadow(0 2px 3px rgba(0,0,0,.35))}
    .__demo-ripple{position:fixed;z-index:2147483646;width:44px;height:44px;margin:-22px 0 0 -22px;border-radius:50%;
      pointer-events:none;border:3px solid rgba(37,99,235,.85);background:rgba(37,99,235,.18);
      animation:__demo-ripple .55s ease-out forwards}
    @keyframes __demo-ripple{from{transform:scale(.3);opacity:1}to{transform:scale(1.25);opacity:0}}
    #__demo-caption{position:fixed;left:50%;bottom:56px;z-index:2147483645;pointer-events:none;
      transform:translate(-50%,24px);opacity:0;transition:opacity .5s ease,transform .5s ease;
      padding:14px 28px;border-radius:14px;background:rgba(10,18,40,.86);color:#fff;
      font:600 26px/1.25 Inter,system-ui,-apple-system,'Segoe UI',sans-serif;letter-spacing:.01em;
      box-shadow:0 18px 40px rgba(0,0,0,.35);max-width:70vw;text-align:center}
    #__demo-caption small{display:block;font-weight:500;font-size:16px;letter-spacing:.14em;text-transform:uppercase;
      color:#93c5fd;margin-bottom:4px}
    #__demo-caption.on{opacity:1;transform:translate(-50%,0)}
    /* No real operator's logo in the videos: the logo of the slides shows a neutral label. */
    img[src*="vodafone-three-logo"]{content:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 240 64'><rect x='2' y='2' width='236' height='60' rx='14' fill='%23ffffff' stroke='%2394a3b8' stroke-width='3'/><text x='120' y='42' font-family='Inter,Arial,sans-serif' font-size='26' font-weight='700' text-anchor='middle' fill='%23334155'>Operator A</text></svg>")}
    #__demo-card{position:fixed;inset:0;z-index:2147483644;pointer-events:none;opacity:0;transition:opacity .8s ease;
      display:grid;place-items:center;color:#fff;font-family:Inter,system-ui,-apple-system,'Segoe UI',sans-serif;overflow:hidden;
      background:radial-gradient(1200px 700px at 18% 20%,color-mix(in srgb,var(--accent) 55%,transparent),transparent 70%),
        radial-gradient(900px 600px at 85% 85%,rgba(124,58,237,.45),transparent 70%),linear-gradient(135deg,#070b1d,#0d1430 55%,#11183a)}
    #__demo-card.on{opacity:1}
    #__demo-card .grid{position:absolute;inset:-40px;background-image:linear-gradient(rgba(255,255,255,.05) 1px,transparent 1px),
      linear-gradient(90deg,rgba(255,255,255,.05) 1px,transparent 1px);background-size:64px 64px;
      animation:__demo-drift 14s linear infinite}
    @keyframes __demo-drift{to{transform:translate(64px,64px)}}
    #__demo-card .box{position:relative;text-align:center;max-width:1300px;padding:0 60px;transform:translateY(18px);
      transition:transform 1.2s cubic-bezier(.2,.7,.2,1)}
    #__demo-card.on .box{transform:none}
    #__demo-card .kick{display:inline-flex;align-items:center;gap:14px;font:700 22px/1 system-ui,sans-serif;letter-spacing:.28em;
      text-transform:uppercase;color:color-mix(in srgb,var(--accent) 60%,#fff)}
    #__demo-card .kick:before{content:'';width:48px;height:4px;border-radius:4px;background:var(--accent)}
    #__demo-card h1{margin:26px 0 0;font:800 104px/1.02 system-ui,sans-serif;letter-spacing:-.03em}
    #__demo-card.section h1{font-size:84px}
    #__demo-card p{margin:28px auto 0;max-width:1050px;font:400 32px/1.45 system-ui,sans-serif;color:rgba(226,232,255,.82)}
    #__demo-card .num{position:absolute;right:70px;bottom:50px;font:700 20px/1 system-ui,sans-serif;letter-spacing:.2em;color:rgba(255,255,255,.45)}
    #__demo-card .brand{position:absolute;left:70px;bottom:50px;font:700 22px/1 system-ui,sans-serif;letter-spacing:.06em;color:rgba(255,255,255,.75)}
    #__demo-card .bar{position:absolute;left:0;bottom:0;height:6px;width:0;background:linear-gradient(90deg,var(--accent),#a78bfa);
      transition:width var(--hold,4s) linear}
    #__demo-card.on .bar{width:100%}\`;
  const pointer = document.createElement('div');
  pointer.id = '__demo-pointer';
  pointer.innerHTML = '<svg viewBox="0 0 24 24" width="30" height="30"><path d="M4 2.5v17.2l4.7-4.4 3 6.6 3-1.3-3-6.5 6.4-.2z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/></svg>';
  const caption = document.createElement('div');
  caption.id = '__demo-caption';
  const card = document.createElement('div');
  card.id = '__demo-card';
  const mount = () => {
    if (!document.body) return setTimeout(mount, 20);
    document.documentElement.append(css, card, pointer, caption);
    // A card shown when the page changed under it stays on the new page from its first frame.
    try { const kept = JSON.parse(sessionStorage.getItem('__demo_card') || 'null'); if (kept) { card.style.transition = 'none'; window.__demo.card(kept.kind, kept.info, 0); setTimeout(() => { card.style.transition = ''; }, 50); } } catch (e) {}
  };
  window.__demo = {
    // A cover (the start of the module) or a section card over the page, held while the music plays.
    card(kind, info, holdMs) {
      card.className = kind;
      card.style.setProperty('--accent', info.accent || '#2563eb');
      card.style.setProperty('--hold', holdMs + 'ms');
      card.innerHTML = '<div class="grid"></div><div class="box"><div class="kick"></div><h1></h1><p></p></div><div class="brand">DriveTest Analyzer</div><div class="num"></div><div class="bar"></div>';
      card.querySelector('.kick').textContent = info.kicker || '';
      card.querySelector('h1').textContent = info.title || '';
      card.querySelector('p').textContent = info.text || '';
      card.querySelector('.num').textContent = info.number || '';
      void card.offsetWidth;
      card.classList.add('on');
      pointer.style.opacity = '0';
      try { sessionStorage.setItem('__demo_card', JSON.stringify({ kind, info })); } catch (e) {}
    },
    uncard() { card.classList.remove('on'); pointer.style.opacity = ''; try { sessionStorage.removeItem('__demo_card'); } catch (e) {} },
    move(x, y, ms) { pointer.style.setProperty('--ms', ms + 'ms'); pointer.style.setProperty('--x', (x - 4) + 'px'); pointer.style.setProperty('--y', (y - 2) + 'px'); },
    ripple(x, y) { const r = document.createElement('div'); r.className = '__demo-ripple'; r.style.left = x + 'px'; r.style.top = y + 'px'; document.documentElement.append(r); setTimeout(() => r.remove(), 700); },
    caption(kicker, text) { caption.innerHTML = (kicker ? '<small></small>' : '') + '<span></span>'; if (kicker) caption.querySelector('small').textContent = kicker; caption.querySelector('span').textContent = text; caption.classList.add('on'); },
    hide() { caption.classList.remove('on'); },
  };
  mount();
  // No real operator's name in the videos: the examples of the interface (placeholders, help texts) name fictitious
  // operators, as the data of the demo instance does.
  const NAMES = [[/\\bVodafone( UK)?\\s*\\(VFUK\\)/g, 'Operator A'], [/\\bThree UK\\s*\\(3UK\\)/g, 'Operator B'],
    [/\\bVFUK\\b/g, 'Operator A'], [/\\b3UK\\b/g, 'Operator B'], [/\\bThree UK\\b/g, 'Operator B'], [/\\bVodafone( UK)?\\b/g, 'Operator A'], [/\\bVF(?=\\b|\\*)/g, 'Operator A'], [/\\bH3G\\b/g, 'Operator B'],
    [/\\bVMO2\\b/g, 'Operator D'], [/\\bO2( UK)?\\b/g, 'Operator D'], [/\\bTelef[oó]nica\\b/g, 'Operator D'], [/\\bEE\\b/g, 'Operator C'],
    [/\\bLebara\\b/g, 'Operator E']];
  const clean = (text) => NAMES.reduce((value, [pattern, name]) => value.replace(pattern, name), text);
  const ATTRIBUTES = ['placeholder', 'title', 'aria-label', 'data-tooltip'];
  const sweep = (root) => {
    if (root.nodeType === 3) { const value = clean(root.nodeValue); if (value !== root.nodeValue) root.nodeValue = value; return; }
    if (root.nodeType !== 1 || root.id === '__demo-card') return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) { const value = clean(node.nodeValue); if (value !== node.nodeValue) node.nodeValue = value; }
    [root, ...root.querySelectorAll('[placeholder],[title],[aria-label],[data-tooltip]')].forEach((el) => ATTRIBUTES.forEach((name) => {
      const value = el.getAttribute && el.getAttribute(name);
      if (value) { const cleaned = clean(value); if (cleaned !== value) el.setAttribute(name, cleaned); }
    }));
  };
  const start = () => {
    if (!document.body) return setTimeout(start, 20);
    sweep(document.body);
    new MutationObserver((changes) => changes.forEach((change) => {
      if (change.type === 'characterData') sweep(change.target);
      else if (change.type === 'attributes') sweep(change.target);
      else change.addedNodes.forEach(sweep);
    })).observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES });
  };
  start();
})();`;

class Recorder {
  constructor(browser, sessionId, out, base) {
    this.browser = browser;
    this.session = sessionId;
    this.out = out;
    this.base = base.replace(/\/$/, '');
    this.frames = [];
    this.narration = [];
    this.pauses = [];
    this.pointer = { x: WIDTH / 2, y: HEIGHT / 2 };
    this.started = 0;
    this.speechEnds = 0;
    fs.mkdirSync(path.join(out, 'frames'), { recursive: true });
  }

  send(method, params) { return this.browser.send(method, params, this.session); }

  now() { return (Date.now() - this.started) / 1000; }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(`${expression.slice(0, 80)}: ${result.exceptionDetails.exception?.description || result.exceptionDetails.text}`);
    return result.result.value;
  }

  async start() {
    this.browser.on((message) => {
      if (message.sessionId !== this.session || message.method !== 'Page.screencastFrame') return;
      const { data, sessionId, metadata } = message.params;
      this.send('Page.screencastFrameAck', { sessionId }).catch(() => {});
      if (!this.started) return;
      const file = `${String(this.frames.length + 1).padStart(6, '0')}.jpg`;
      fs.writeFileSync(path.join(this.out, 'frames', file), Buffer.from(data, 'base64'));
      this.frames.push({ file, t: Math.max(0, (metadata.timestamp * 1000 - this.started) / 1000) });
    });
    this.started = Date.now();
    await this.send('Page.startScreencast', { format: 'jpeg', quality: 88, maxWidth: WIDTH, maxHeight: HEIGHT, everyNthFrame: 1 });
  }

  async stop() {
    await sleep(400);
    await this.send('Page.stopScreencast');
  }

  // ------------------------------------------------------------------------------------------------- the actions
  async goto(url) {
    const loaded = new Promise((resolve) => {
      const listener = (message) => { if (message.sessionId === this.session && message.method === 'Page.loadEventFired') resolve(); };
      this.browser.on(listener);
    });
    await this.send('Page.navigate', { url: url.startsWith('http') ? url : `${this.base}${url}` });
    await Promise.race([loaded, sleep(30000)]);
    await this.settle();
  }

  // Wait until the page is quiet: no request running and the layout still for a moment.
  async settle(timeout = 20000) {
    const deadline = Date.now() + timeout;
    await this.evaluate('window.__demo && window.__demo.move(' + this.pointer.x + ',' + this.pointer.y + ',0)');
    while (Date.now() < deadline) {
      const busy = await this.evaluate(`(() => {
        const loading = document.querySelectorAll('[aria-busy="true"], .is-loading, .loading-overlay:not([hidden])').length;
        return document.readyState !== 'complete' || loading > 0;
      })()`).catch(() => true);
      if (!busy) break;
      await sleep(250);
    }
    await sleep(500);
  }

  async dismissNotices() {
    for (let i = 0; i < 3; i += 1) {
      const closed = await this.evaluate(`(() => { const b = [...document.querySelectorAll('.confirm-panel .confirm-cancel')].find((x) => x.offsetParent); if (b) { b.click(); return true; } return false; })()`).catch(() => false);
      if (!closed) break;
      await sleep(400);
    }
  }

  async waitFor(selector, timeout = 30000) {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const found = await this.evaluate(`[...document.querySelectorAll(${JSON.stringify(selector)})].some((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })`).catch(() => false);
      if (found) return;
      await sleep(250);
    }
    throw new Error(`Not found: ${selector}`);
  }

  // The centre of an element on screen, scrolled into view smoothly first when it is not in it.
  async locate(selector, text) {
    await this.waitFor(selector);
    const find = `(() => {
      const all = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
      const wanted = ${JSON.stringify(text || '')}.toLowerCase();
      return wanted ? all.find((el) => (el.innerText || el.value || el.getAttribute('aria-label') || '').toLowerCase().includes(wanted)) : all[0];
    })()`;
    // In view when the point to click is this element (not under the sticky header or a floating bar).
    const point = `(() => { const el = ${find}; if (!el) return null; const r = el.getBoundingClientRect();
      const x = Math.round(r.left + Math.min(r.width / 2, 160)), y = Math.round(r.top + r.height / 2);
      const hit = document.elementFromPoint(x, y); const free = !!hit && (hit === el || el.contains(hit) || hit.contains(el)) && y > 0 && y < innerHeight - 40;
      return { x, y, free }; })()`;
    let where = await this.evaluate(point);
    if (where === null) throw new Error(`Not found: ${selector} ${text || ''}`);
    if (!where.free) {
      await this.evaluate(`(${find}).scrollIntoView({ behavior: 'smooth', block: 'center' })`);
      await sleep(900);
      where = await this.evaluate(point);
    }
    return { x: where.x, y: where.y };
  }

  async moveTo(x, y) {
    const distance = Math.hypot(x - this.pointer.x, y - this.pointer.y);
    const ms = Math.round(Math.min(1100, Math.max(350, distance * 0.9)));
    await this.evaluate(`window.__demo.move(${x}, ${y}, ${ms})`);
    await sleep(ms + 80);
    this.pointer = { x, y };
    await this.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
  }

  async hover(selector, text) {
    const { x, y } = await this.locate(selector, text);
    await this.moveTo(x, y);
    await sleep(500);
  }

  async click(selector, text) {
    const { x, y } = await this.locate(selector, text);
    await this.moveTo(x, y);
    await sleep(180);
    await this.evaluate(`window.__demo.ripple(${x}, ${y})`);
    await this.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
    await sleep(90);
    await this.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
    await sleep(350);
  }

  async type(selector, text) {
    await this.click(selector);
    for (const character of text) {
      await this.send('Input.insertText', { text: character });
      await sleep(55 + Math.random() * 95 + (character === ' ' ? 60 : 0));
    }
    await sleep(300);
  }

  async key(name) {
    const keys = { Enter: { key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' }, Escape: { key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 } };
    const info = keys[name];
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', ...info });
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', ...info });
    await sleep(300);
  }

  // The wheel, a notch at a time, where the pointer is (or on an element).
  async scroll(pixels, selector) {
    if (selector) await this.hover(selector);
    const notches = Math.max(1, Math.round(Math.abs(pixels) / 100));
    for (let i = 0; i < notches; i += 1) {
      await this.send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: this.pointer.x, y: this.pointer.y, deltaX: 0, deltaY: Math.sign(pixels) * 100 });
      await sleep(70);
    }
    await sleep(700);
  }

  async scrollTop() {
    await this.evaluate("window.scrollTo({ top: 0, behavior: 'smooth' })");
    await sleep(900);
  }

  async caption(kicker, text, ms) {
    await this.evaluate(`window.__demo.caption(${JSON.stringify(kicker || '')}, ${JSON.stringify(text)})`);
    if (ms) { await sleep(ms); await this.evaluate('window.__demo.hide()'); }
  }

  // A card over the page with the music alone: the cover of the module or the title of a section. ``during`` runs while
  // it covers the page (going to the section), and the card fades away afterwards.
  async card(kind, info, holdMs, during) {
    await this.untilSpeechEnds(300);
    const t = this.now();
    await this.evaluate(`window.__demo.card(${JSON.stringify(kind)}, ${JSON.stringify(info)}, ${holdMs})`);
    const started = Date.now();
    if (during) await during(this);
    const left = holdMs - (Date.now() - started);
    if (left > 0) await sleep(left);
    await this.evaluate('window.__demo.uncard()');
    await sleep(900);
    this.pauses.push({ t, seconds: this.now() - t, kind });
  }

  // A narration line starts now; the next one waits until it ends.
  async say(id, seconds) {
    await this.untilSpeechEnds();
    this.narration.push({ id, t: this.now() });
    this.speechEnds = Date.now() + seconds * 1000;
  }

  async untilSpeechEnds(gap = 450) {
    const wait = this.speechEnds + gap - Date.now();
    if (wait > 0) await sleep(wait);
  }

  // A moment with the music alone (a transition).
  async pause(ms) {
    await this.untilSpeechEnds(0);
    this.pauses.push({ t: this.now(), seconds: ms / 1000 });
    await sleep(ms);
  }

  timeline() {
    return { width: WIDTH, height: HEIGHT, frames: this.frames, narration: this.narration, pauses: this.pauses, end: this.now() };
  }
}

async function record(tourId, base, out) {
  const tour = loadTour(tourId);
  const durations = JSON.parse(process.env.DEMO_NARRATION || '{}');
  const lines = narrationLines(tour);
  const executable = process.env.DRIVETEST_ANALYZER_CHROMIUM;
  if (!executable) throw new Error('No Chromium browser (DRIVETEST_ANALYZER_CHROMIUM).');
  const browser = new Browser(executable);
  try {
    const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await browser.send('Target.attachToTarget', { targetId, flatten: true });
    const recorder = new Recorder(browser, sessionId, out, base);
    await recorder.send('Page.enable');
    await recorder.send('Runtime.enable');
    await recorder.send('Emulation.setDeviceMetricsOverride', { width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false });
    await recorder.send('Page.addScriptToEvaluateOnNewDocument', { source: OVERLAY });
    // Signed in before the recording starts (the password never shows).
    await recorder.goto('/login');
    const signedIn = await recorder.evaluate(`fetch('/login', { method: 'POST', redirect: 'manual', credentials: 'same-origin',
      body: new URLSearchParams({ username: ${JSON.stringify(process.env.DEMO_USERNAME || '')}, password: ${JSON.stringify(process.env.DEMO_PASSWORD || '')} }) })
      .then((r) => r.type === 'opaqueredirect' || r.ok)`);
    if (!signedIn) throw new Error('The demo user could not sign in.');
    // The notices a session shows on its first page (new tickets, access requests…) are closed before recording.
    await recorder.goto('/documents/view/help');
    await recorder.dismissNotices();
    if (tour.prepare) await tour.prepare(recorder);
    await recorder.goto(tour.start || '/');
    await recorder.start();
    let line = 0;
    let section = 0;
    const sections = tour.steps.filter((step) => step.section).length;
    await recorder.card('cover', { accent: tour.accent, kicker: tour.cover?.kicker || 'Module demo', title: tour.title, text: tour.cover?.text || '' }, 4800);
    for (const step of tour.steps) {
      if (step.section) {
        section += 1;
        await recorder.card('section', { accent: tour.accent, kicker: tour.title, title: step.section.title, text: step.section.text || '',
          number: `${String(section).padStart(2, '0')} / ${String(sections).padStart(2, '0')}` }, 3400, step.do);
        continue;
      }
      if (step.say) {
        const { id } = lines[line++];
        await recorder.say(id, Number(durations[id]) || String(step.say.en || step.say).split(/\s+/).length / 2.4);
      }
      if (step.do) await step.do(recorder);
    }
    // The closing card: thanks, with the music alone.
    await recorder.card('end', { accent: tour.accent, kicker: tour.title, title: 'Thanks for watching',
      text: tour.closing || 'DriveTest Analyzer · from drive test CDRs to decisions' }, 5200);
    await recorder.stop();
    fs.writeFileSync(path.join(out, 'timeline.json'), `${JSON.stringify(recorder.timeline(), null, 1)}\n`);
  } finally {
    await browser.close();
  }
}

async function main() {
  const [command, tourId, base, out] = process.argv.slice(2);
  if (command === 'narration') {
    process.stdout.write(`${JSON.stringify(narrationLines(loadTour(tourId)))}\n`);
  } else if (command === 'record') {
    await record(tourId, base, path.resolve(out));
  } else if (command === 'tours') {
    const ids = fs.readdirSync(path.join(__dirname, 'tours')).filter((name) => name.endsWith('.js')).map((name) => name.slice(0, -3));
    process.stdout.write(`${JSON.stringify(ids.map((id) => ({ id, title: loadTour(id).title, accent: loadTour(id).accent, order: loadTour(id).order || 99 })).sort((a, b) => a.order - b.order))}\n`);
  } else {
    throw new Error('Usage: node recorder.js narration|record|tours …');
  }
}

// (Exit only once everything written is out: on Linux a pipe is written asynchronously, and exiting at once cut the
// narration of a tour at 8 KB.)
main().then(() => process.stdout.write('', () => process.exit(0)))
  .catch((error) => { console.error(error.stack || String(error)); process.stderr.write('', () => process.exit(1)); });
