// The player of the demo videos of the modules (src/modules/help/demo_videos.py), on the landing page and in the Help.
// window.DemoVideos.open(id) plays the video of a module; window.DemoVideos.openFull() plays the full demo of the tool,
// every module one after the other with a longer transition between them. Its panel lists every module, to go to the
// previous or next one, or straight to any of them. The narration language, the subtitles and the speed chosen are
// remembered by the browser. In the Help, each chapter's ```presentations block gets the card of its module's video,
// and a ```demo-videos block becomes the cards of every video with the full demo.
(() => {
  'use strict';

  const STYLE = `
  .dv-player{position:fixed;inset:0;z-index:2147483000;display:none;background:rgba(3,7,18,.95);backdrop-filter:blur(8px);color:#e6ebf5;
    font:14px/1.45 Inter,system-ui,-apple-system,'Segoe UI',sans-serif}
  .dv-player.on{display:flex;flex-direction:column}
  .dv-head{display:flex;align-items:center;gap:12px;padding:14px 22px}
  .dv-head b{font-size:18px}.dv-head small{color:#94a3b8}
  .dv-head .dv-close{margin-left:auto}
  .dv-body{flex:1;min-height:0;display:grid;grid-template-columns:300px minmax(0,1fr);gap:18px;padding:0 22px 18px}
  .dv-main{min-width:0;display:flex;flex-direction:column;gap:12px}
  .dv-stage{position:relative;width:100%;aspect-ratio:16/9;max-height:calc(100vh - 210px);margin:0 auto}
  .dv-stage video{width:100%;height:100%;border-radius:12px;background:#000;box-shadow:0 40px 90px -30px #000}
  .dv-stage video::cue{font:500 clamp(14px,1.6vw,22px)/1.35 Inter,system-ui,sans-serif;background:rgba(0,0,0,.72);color:#fff}
  .dv-next{position:absolute;inset:0;display:none;place-items:center;border-radius:12px;overflow:hidden;text-align:center;
    background:radial-gradient(120% 140% at 15% 10%,#f59e0b 0%,#ea580c 32%,#be123c 66%,#4c0519 100%)}
  .dv-next.on{display:grid;animation:dvNextIn .45s ease-out}
  @keyframes dvNextIn{from{opacity:0;transform:scale(1.02)}to{opacity:1;transform:none}}
  .dv-next img{position:absolute;right:6%;bottom:10%;width:34%;aspect-ratio:16/9;object-fit:cover;border-radius:10px;opacity:.9;
    box-shadow:0 18px 40px rgba(0,0,0,.45);border:2px solid rgba(255,255,255,.65);transform:rotate(-2deg)}
  .dv-next div{position:relative;display:grid;gap:10px;justify-items:center;padding:0 4%}
  .dv-next small{letter-spacing:.24em;text-transform:uppercase;color:#fde68a;font-weight:800}
  .dv-next .dv-module-n{font-size:13px;color:#ffe4e6;letter-spacing:.08em}
  .dv-next .dv-wipe{position:absolute;left:0;bottom:0;height:5px;background:#fde68a;width:0}
  .dv-next.on .dv-wipe{animation:dvWipe var(--dv-wait,5s) linear forwards}
  @keyframes dvWipe{to{width:100%}}
  @media (max-width:640px){.dv-next img{display:none}}
  .dv-next strong{font-size:clamp(26px,4vw,48px);font-weight:800;letter-spacing:-.02em}
  .dv-next .dv-count{font-size:15px;color:#cbd5e1}
  /* The bar below the video, in one row: the modules on the left, the choices in the middle, the actions on the right. */
  .dv-bar{display:flex;flex-wrap:nowrap;gap:14px;align-items:center;justify-content:space-between;color:#94a3b8}
  .dv-bar button,.dv-field small{white-space:nowrap}
  .dv-bar>span{flex:none}
  .dv-choices{display:flex;gap:14px;align-items:center}
  .dv-field{display:inline-flex;align-items:center;gap:8px}
  .dv-field small{font-size:13px;font-weight:600;color:#94a3b8}
  .dv-actions{display:flex;gap:8px;align-items:center}
  .dv-player .dv-icon{width:42px;height:42px;padding:0;display:grid;place-items:center;border-radius:12px;
    background:rgba(255,255,255,.08);box-shadow:inset 0 0 0 1px rgba(255,255,255,.16)}
  .dv-icon svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
  /* Play All: bright orange, like every button that plays a video, while it is off (to be pressed); toned down while it
     is on ("Playing All"). */
  .dv-player .dv-auto{display:inline-flex;align-items:center;gap:8px;height:46px;padding:0 16px;border-radius:14px;color:#fff;
    background:linear-gradient(135deg,#f7881f,#f43f5e);box-shadow:0 10px 26px -10px #f7881f}
  .dv-player .dv-auto:hover{filter:brightness(1.08)}
  .dv-player .dv-auto[aria-pressed="true"]{background:linear-gradient(135deg,rgba(247,136,31,.22),rgba(244,63,94,.22));
    box-shadow:inset 0 0 0 1px rgba(251,146,60,.65);color:#fed7aa}
  .dv-auto svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round}
  .dv-auto svg .fill{fill:currentColor;stroke:none}
  @media (max-width:1180px){.dv-bar{flex-wrap:wrap}}
  .dv-opts{display:inline-flex;gap:4px;flex-wrap:wrap}
  .dv-player button{border:0;cursor:pointer;padding:6px 12px;border-radius:999px;background:rgba(255,255,255,.08);color:#e6ebf5;font:600 13px Inter,system-ui,sans-serif}
  .dv-player button:hover{background:rgba(255,255,255,.14)}
  .dv-player button[aria-pressed="true"],.dv-player .dv-primary{background:linear-gradient(135deg,#14b8b0,#2f7df6);color:#fff}
  .dv-player button:disabled{opacity:.4;cursor:default}
  .dv-close{width:40px;height:40px;padding:0;font-size:22px!important}
  .dv-steps{display:inline-flex;gap:10px;margin-right:6px}
  .dv-player .dv-step{display:inline-flex;align-items:center;gap:8px;padding:8px 14px 8px 10px;border-radius:14px;
    background:rgba(255,255,255,.08);box-shadow:inset 0 0 0 1px rgba(255,255,255,.14);text-align:left}
  .dv-player .dv-step-next{padding:8px 10px 8px 14px;background:linear-gradient(135deg,#14b8b0,#2f7df6);box-shadow:0 10px 26px -10px #2f7df6}
  .dv-step svg{width:22px;height:22px;flex:none;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
  .dv-step span{display:grid;line-height:1.15}
  .dv-step small{font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;opacity:.75}
  /* The module a step goes to stands out from its label. */
  .dv-step b{font-size:15px;font-weight:800;color:#fcd34d}
  .dv-step:disabled b{color:inherit}
  .dv-select{position:relative;display:inline-block}
  .dv-player .dv-select-button{display:inline-flex;align-items:center;gap:8px;padding:8px 12px 8px 14px;border-radius:12px;
    background:rgba(255,255,255,.08);box-shadow:inset 0 0 0 1px rgba(255,255,255,.16);min-width:96px;justify-content:space-between}
  .dv-player .dv-select-button[aria-expanded="true"]{box-shadow:inset 0 0 0 1px #60a5fa,0 0 0 3px rgba(96,165,250,.25)}
  .dv-select-button svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round;opacity:.8}
  .dv-select-menu{position:absolute;z-index:10;left:0;bottom:calc(100% + 8px);min-width:100%;max-height:300px;overflow:auto;padding:6px;
    border-radius:14px;background:#0f172a;box-shadow:0 18px 46px -10px rgba(0,0,0,.85),inset 0 0 0 1px rgba(255,255,255,.12);display:grid;gap:2px}
  .dv-select-menu[hidden]{display:none}
  .dv-player .dv-select-menu button{border-radius:9px;background:transparent;text-align:left;white-space:nowrap;padding:8px 12px}
  .dv-player .dv-select-menu button:hover{background:rgba(255,255,255,.09)}
  .dv-player .dv-select-menu button[aria-selected="true"]{background:linear-gradient(135deg,#14b8b0,#2f7df6);color:#fff}
  .dv-nav{order:-1;min-height:0;overflow:auto;display:flex;flex-direction:column;gap:8px;padding-right:4px}
  .dv-nav h3{margin:0 0 4px;font-size:12px;letter-spacing:.18em;text-transform:uppercase;color:#94a3b8}
  .dv-item{display:grid!important;grid-template-columns:96px 1fr;gap:10px;align-items:center;text-align:left;padding:6px!important;border-radius:12px!important;
    background:rgba(255,255,255,.04)!important;border-left:3px solid var(--k,#2f7df6)!important}
  .dv-item img{width:96px;aspect-ratio:16/9;object-fit:cover;border-radius:7px;background:#111}
  .dv-item span{display:grid;gap:2px}.dv-item small{color:#94a3b8;font-weight:500}
  .dv-item[aria-current="true"]{background:rgba(47,125,246,.22)!important;outline:1px solid rgba(147,197,253,.5)}
  /* Full screen: the video and its bar fill the screen; the panel of modules waits at the left edge (a thin tab) and
     slides in over the video while the pointer is on it. */
  .dv-body:fullscreen{display:block;position:relative;background:#000;padding:0}
  .dv-body:fullscreen .dv-main{height:100%;padding:14px 18px 14px 34px;justify-content:center;gap:10px}
  .dv-body:fullscreen .dv-stage{max-height:calc(100vh - 74px);max-width:calc((100vh - 74px) * 16 / 9);width:100%}
  .dv-body:fullscreen .dv-stage video{border-radius:0;box-shadow:none}
  .dv-body:fullscreen video::cue{font-size:clamp(18px,2.2vw,34px)}
  .dv-body:fullscreen .dv-nav{position:absolute;z-index:5;left:0;top:0;bottom:0;width:320px;padding:18px 14px 18px 16px;
    background:rgba(6,10,24,.94);box-shadow:12px 0 40px -12px rgba(0,0,0,.8);transform:translateX(calc(-100% + 16px));
    transition:transform .28s ease}
  .dv-body:fullscreen .dv-nav::after{content:'';position:absolute;top:50%;right:5px;width:4px;height:64px;margin-top:-32px;
    border-radius:4px;background:rgba(147,197,253,.55);transition:opacity .2s}
  .dv-body:fullscreen .dv-nav:hover,.dv-body:fullscreen .dv-nav:focus-within{transform:none}
  .dv-body:fullscreen .dv-nav:hover::after,.dv-body:fullscreen .dv-nav:focus-within::after{opacity:0}
  @media (max-width:900px){.dv-body{grid-template-columns:1fr;overflow:auto}.dv-nav{max-height:none}.dv-stage{max-height:none}}
  .dv-card .presentation-card-cover{object-fit:cover}
  .presentation-card-link.dv-watch{display:inline-flex;align-items:center;gap:6px;background:linear-gradient(135deg,#2563eb,#1d4ed8)!important;color:#fff!important;border-color:transparent!important}
  .presentation-card-link.dv-watch:hover,.presentation-card-link.dv-watch:focus-visible{background:linear-gradient(135deg,#1d4ed8,#1e40af)!important;color:#fff!important;border-color:transparent!important}
  .presentation-card-link.dv-watch svg{width:14px;height:14px;fill:currentColor;flex:none}
  .dv-card .dv-play{position:absolute;left:50%;top:38%;transform:translate(-50%,-50%);width:56px;height:56px;border-radius:50%;display:grid;place-items:center;
    background:rgba(15,23,42,.72);box-shadow:0 10px 30px -8px #000}
  .dv-card .dv-play svg{width:24px!important;height:24px!important;fill:#fff;margin-left:3px}
  .dv-card .presentation-card-open{position:relative}`;

  const store = {
    get: (key, fallback) => { try { return localStorage.getItem(`dta-video-${key}`) || fallback; } catch (error) { return fallback; } },
    set: (key, value) => { try { localStorage.setItem(`dta-video-${key}`, value); } catch (error) { /* no storage */ } },
  };
  const SPEEDS = [0.75, 0.9, 1, 1.1, 1.25, 1.5];
  const NEXT_SECONDS = 5;
  const browserLanguage = (navigator.language || 'en').slice(0, 2);
  const esc = (text) => String(text ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const minutes = (seconds) => `${Math.max(1, Math.round((Number(seconds) || 0) / 60))} min`;

  let list = [];          // every video, in the order of the modules
  let loaded = null;
  let root = null;
  let el = {};
  let index = -1;
  let full = false;
  let countdown = null;

  function load() {
    if (!loaded) {
      loaded = fetch('/api/demo-videos', { headers: { Accept: 'application/json' }, credentials: 'same-origin', cache: 'no-store' })
        .then((response) => (response.ok ? response.json() : Promise.reject(new Error('No demo videos'))))
        .then((data) => {
          list = Object.entries(data.videos || {}).map(([id, video]) => ({ id, ...video }))
            .sort((a, b) => (a.order ?? 99) - (b.order ?? 99));
          return list;
        });
    }
    return loaded;
  }

  // A choice of the player (voice, subtitles, speed) as a dropdown of its own: the value chosen on a button, its list
  // below it; a click elsewhere or Esc closes it.
  function options(box, items, chosen, pick) {
    box.innerHTML = '';
    box.classList.add('dv-select');
    const current = items.find((item) => item.value === chosen) || items[0];
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'dv-select-button';
    button.setAttribute('aria-haspopup', 'listbox');
    button.setAttribute('aria-expanded', 'false');
    button.innerHTML = `<span>${esc(current ? current.label : '')}</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`;
    const menu = document.createElement('div');
    menu.className = 'dv-select-menu';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;
    items.forEach((item) => {
      const option = document.createElement('button');
      option.type = 'button';
      option.setAttribute('role', 'option');
      option.setAttribute('aria-selected', String(item === current));
      option.textContent = item.label;
      option.addEventListener('click', () => {
        pick(item.value);
        button.querySelector('span').textContent = item.label;
        menu.querySelectorAll('[role="option"]').forEach((other) => other.setAttribute('aria-selected', String(other === option)));
        close();
      });
      menu.append(option);
    });
    const close = () => { menu.hidden = true; button.setAttribute('aria-expanded', 'false'); };
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      const opening = menu.hidden;
      root.querySelectorAll('.dv-select-menu').forEach((other) => { other.hidden = true; });
      root.querySelectorAll('.dv-select-button').forEach((other) => other.setAttribute('aria-expanded', 'false'));
      menu.hidden = !opening;
      button.setAttribute('aria-expanded', String(opening));
    });
    box.append(button, menu);
  }

  function addStyle() {
    if (document.getElementById('dv-style')) return;
    const style = document.createElement('style');
    style.id = 'dv-style';
    style.textContent = STYLE;
    document.head.append(style);
  }

  function build() {
    addStyle();
    root = document.createElement('div');
    root.className = 'dv-player';
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', 'Demo video');
    root.innerHTML = `
      <div class="dv-head"><b data-dv-title></b><small data-dv-meta></small>
        <button type="button" class="dv-close" data-dv-close aria-label="Close the video">×</button></div>
      <div class="dv-body">
        <div class="dv-main">
          <div class="dv-stage"><video playsinline controls preload="metadata"></video>
            <div class="dv-next" data-dv-next><img alt=""><div><small>Next module</small><span class="dv-module-n" data-dv-next-n></span><strong data-dv-next-title></strong>
              <span class="dv-count" data-dv-count></span>
              <span><button type="button" class="dv-primary" data-dv-now>Play now</button> <button type="button" data-dv-stay>Stay here</button></span></div><i class="dv-wipe"></i></div></div>
          <div class="dv-bar">
            <span class="dv-steps"><button type="button" class="dv-auto" data-dv-auto aria-pressed="false" title="Play every module, one after the other"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h11M3 11h11M3 16h7"/><path class="fill" d="M15 13.5v7l6-3.5z"/></svg>Play All</button><button type="button" class="dv-step" data-dv-previous><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg><span><small>Previous module</small><b data-dv-previous-name></b></span></button><button type="button" class="dv-step dv-step-next" data-dv-following><span><small>Next module</small><b data-dv-following-name></b></span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg></button></span>
            <span class="dv-choices">
              <label class="dv-field"><small>Voice</small><span data-dv-voice></span></label>
              <label class="dv-field"><small>Subtitles</small><span data-dv-subs></span></label>
              <label class="dv-field"><small>Speed</small><span data-dv-speed></span></label>
            </span>
            <span class="dv-actions">
              <button type="button" class="dv-icon" data-dv-full-screen title="Full screen (F)" aria-label="Full screen"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/></svg></button>
            </span>
          </div>
        </div>
        <nav class="dv-nav" aria-label="Modules"><h3>Modules</h3><div data-dv-list></div></nav>
      </div>`;
    document.body.append(root);
    el = {
      video: root.querySelector('video'), title: root.querySelector('[data-dv-title]'), meta: root.querySelector('[data-dv-meta]'),
      list: root.querySelector('[data-dv-list]'), voice: root.querySelector('[data-dv-voice]'), subs: root.querySelector('[data-dv-subs]'),
      speed: root.querySelector('[data-dv-speed]'), auto: root.querySelector('[data-dv-auto]'), next: root.querySelector('[data-dv-next]'),
      nextTitle: root.querySelector('[data-dv-next-title]'), count: root.querySelector('[data-dv-count]'),
      previous: root.querySelector('[data-dv-previous]'), following: root.querySelector('[data-dv-following]'),
    };
    root.querySelector('[data-dv-close]').addEventListener('click', close);
    // (A click anywhere else closes an open dropdown of the bar.)
    // (Browsers play sound only after a click: the first click in the player opens the sound of the change of module.)
    root.addEventListener('pointerdown', unlockAudio, { capture: true });
    root.addEventListener('click', () => {
      root.querySelectorAll('.dv-select-menu').forEach((menu) => { menu.hidden = true; });
      root.querySelectorAll('.dv-select-button').forEach((button) => button.setAttribute('aria-expanded', 'false'));
    });
    root.addEventListener('click', (event) => { if (event.target === root) close(); });
    // (Esc leaves the full screen first; the next one closes the player.)
    document.addEventListener('keydown', (event) => {
      if (!root.classList.contains('on')) return;
      if (event.key === 'Escape' && !document.fullscreenElement) close();
      if ((event.key === 'f' || event.key === 'F') && !event.target.closest('input, textarea')) toggleFullScreen();
    });
    // Full screen keeps the bar of the player below the video: the voice, subtitles, speed and modules stay at hand.
    const fullScreen = root.querySelector('[data-dv-full-screen]');
    fullScreen.addEventListener('click', toggleFullScreen);
    // A click on the picture pauses or resumes it (a double click goes full screen). The browser may toggle it itself on a
    // click: it is toggled here only if it has not changed by then, and never from the controls at the bottom.
    let clickTimer = null;
    el.video.addEventListener('click', (event) => {
      const box = el.video.getBoundingClientRect();
      if (event.clientY > box.bottom - 64) return;
      const wasPaused = el.video.paused;
      clearTimeout(clickTimer);
      clickTimer = setTimeout(() => {
        if (el.video.paused !== wasPaused) return;
        if (el.video.paused) el.video.play().catch(() => {}); else el.video.pause();
      }, 260);
    });
    el.video.addEventListener('dblclick', (event) => { event.preventDefault(); clearTimeout(clickTimer); toggleFullScreen(); });
    document.addEventListener('fullscreenchange', () => {
      // (The full screen button of the video itself opens the full screen of the player, with its bar and modules.)
      if (document.fullscreenElement === el.video) {
        // (If the browser refuses the switch, the video stays full screen on its own.)
        const main = root.querySelector('.dv-body');
        if (main.requestFullscreen) main.requestFullscreen().catch(() => {});
        return;
      }
      const on = Boolean(document.fullscreenElement);
      fullScreen.title = on ? 'Exit full screen (F or Esc)' : 'Full screen (F)';
      fullScreen.setAttribute('aria-label', fullScreen.title);
      fullScreen.innerHTML = on ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5"/></svg>'
        : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/></svg>';
    });
    el.previous.addEventListener('click', () => play(index - 1));
    el.following.addEventListener('click', () => play(index + 1));
    // (Turning Play All on plays at once: the video shown if it is paused, the next module if it has ended.)
    el.auto.addEventListener('click', () => {
      full = !full;
      setAuto();
      if (!full) return;
      if (el.video.ended && index + 1 < list.length) play(index + 1);
      else if (el.video.paused) el.video.play().catch(() => {});
    });
    root.querySelector('[data-dv-now]').addEventListener('click', () => play(index + 1));
    root.querySelector('[data-dv-stay]').addEventListener('click', stopCountdown);
    el.video.addEventListener('ended', () => { if (full && index + 1 < list.length) startCountdown(); });
  }

  // (Play All says what it does while off, and that it is on while on.)
  function setAuto() {
    el.auto.setAttribute('aria-pressed', String(full));
    el.auto.lastChild.textContent = full ? 'Playing All' : 'Play All';
  }

  // The subtitles of the video shown: read by the player and added as tracks of cues. (A video with <track> elements
  // does not play on the iPhone, error 4: the tracks are made here instead, and those of a video left behind stay off.)
  let captionTracks = [];
  let captionsOf = 0;
  const seconds = (stamp) => stamp.split(':').reduce((total, part) => total * 60 + Number(part), 0);
  const cues = (text) => text.replace(/\r/g, '').split(/\n{2,}/).map((block) => {
    const match = block.match(/(\d+:\d{2}:\d{2}\.\d{3}) --> (\d+:\d{2}:\d{2}\.\d{3})[^\n]*\n([\s\S]+)/);
    return match ? [seconds(match[1]), seconds(match[2]), match[3].trim()] : null;
  }).filter(Boolean);

  function loadCaptions(video) {
    const turn = ++captionsOf;
    captionTracks.forEach((entry) => { entry.track.mode = 'disabled'; });
    captionTracks = [];
    video.captions.forEach((caption) => {
      fetch(caption.src, { credentials: 'same-origin' }).then((response) => (response.ok ? response.text() : '')).then((text) => {
        if (turn !== captionsOf || !text) return;
        const track = el.video.addTextTrack('subtitles', caption.label, caption.lang);
        cues(text).forEach(([start, end, line]) => track.addCue(new VTTCue(start, end, line)));
        captionTracks.push({ lang: caption.lang, track });
        showSubtitles(store.get('subs', 'off'));
      }).catch(() => {});
    });
  }

  function showSubtitles(language) {
    captionTracks.forEach((entry) => { entry.track.mode = entry.lang === language ? 'showing' : 'disabled'; });
  }

  function setVoice(language, keepTime) {
    const video = list[index];
    const source = video.audio.find((audio) => audio.lang === language) || video.audio[0];
    const time = keepTime ? el.video.currentTime : 0;
    const playing = !keepTime || !el.video.paused;
    el.video.src = source.src;
    el.video.addEventListener('loadedmetadata', () => {
      el.video.currentTime = time;
      el.video.playbackRate = Number(store.get('speed', '1'));
      el.video.preservesPitch = true;
      showSubtitles(store.get('subs', 'off'));
      if (playing) el.video.play().catch(() => {});
    }, { once: true });
  }

  // The change of module, in the full demo: a card of its own colour (warm, unlike the dark title cards inside a video)
  // with a short tune of its own, so that whoever watches notices that another module starts.
  let audio = null;
  const unlockAudio = () => {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) return;
    audio = audio || new Context();
    if (audio.state === 'suspended') audio.resume().catch(() => {});
  };
  function transitionTune(seconds) {
    if (!audio || audio.state !== 'running') return;
    const start = audio.currentTime + 0.05;
    const out = audio.createGain();
    out.gain.setValueAtTime(0.0001, start);
    out.gain.exponentialRampToValueAtTime(0.16, start + 0.4);
    out.gain.setValueAtTime(0.16, start + seconds - 1.2);
    out.gain.exponentialRampToValueAtTime(0.0001, start + seconds);
    out.connect(audio.destination);
    // A rising arpeggio of bells over a soft pad (A major, brighter than the music of the videos).
    [220, 277.18, 329.63].forEach((frequency) => {
      const pad = audio.createOscillator(); const gain = audio.createGain();
      pad.type = 'sine'; pad.frequency.value = frequency; gain.gain.value = 0.22;
      pad.connect(gain).connect(out); pad.start(start); pad.stop(start + seconds);
    });
    [440, 554.37, 659.25, 880, 1108.73, 1318.51].forEach((frequency, step) => {
      const at = start + 0.15 + step * 0.32;
      const bell = audio.createOscillator(); const gain = audio.createGain();
      bell.type = 'triangle'; bell.frequency.value = frequency;
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.exponentialRampToValueAtTime(0.5, at + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + 1.4);
      bell.connect(gain).connect(out); bell.start(at); bell.stop(at + 1.5);
    });
  }

  function startCountdown() {
    const following = list[index + 1];
    el.next.querySelector('img').src = following.poster;
    el.nextTitle.textContent = following.title;
    root.querySelector('[data-dv-next-n]').textContent = `Module ${index + 2} of ${list.length}`;
    el.next.style.setProperty('--dv-wait', `${NEXT_SECONDS}s`);
    el.next.classList.add('on');
    transitionTune(NEXT_SECONDS);
    let left = NEXT_SECONDS;
    const tick = () => { el.count.textContent = `Starts in ${left} s · ${minutes(following.seconds)}`; };
    tick();
    countdown = setInterval(() => { left -= 1; if (left <= 0) play(index + 1); else tick(); }, 1000);
  }

  function stopCountdown() {
    clearInterval(countdown);
    countdown = null;
    el.next.classList.remove('on');
  }

  function renderList() {
    el.list.innerHTML = list.map((video, position) => `
      <button type="button" class="dv-item" data-dv-go="${position}" style="--k:${esc(video.accent || '#2f7df6')}" aria-current="${position === index}">
        <img alt="" loading="lazy" src="${esc(video.poster)}"><span><b>${esc(video.title)}</b><small>${minutes(video.seconds)}</small></span></button>`).join('');
    el.list.querySelectorAll('[data-dv-go]').forEach((button) => button.addEventListener('click', () => play(Number(button.dataset.dvGo))));
  }

  function play(position) {
    if (position < 0 || position >= list.length) return;
    stopCountdown();
    index = position;
    const video = list[index];
    el.title.textContent = video.title;
    el.meta.textContent = `· ${minutes(video.seconds)} · module ${index + 1} of ${list.length}`;
    el.previous.disabled = index === 0;
    el.following.disabled = index === list.length - 1;
    root.querySelector('[data-dv-previous-name]').textContent = index > 0 ? list[index - 1].title : '—';
    root.querySelector('[data-dv-following-name]').textContent = index < list.length - 1 ? list[index + 1].title : '—';
    el.video.poster = video.poster;
    loadCaptions(video);
    const voices = video.audio.map((audio) => audio.lang);
    // (The voice of the browser's own variant first: Spanish of Spain for es-ES, of Latin America for es-MX…)
    const voice = [store.get('voice', ''), navigator.language || '', browserLanguage, 'en'].find((language) => voices.includes(language)) || voices[0];
    // Subtitles: those chosen before; at first, those of the browser's language when the narration is not in it.
    const subs = store.get('subs', voices.includes(browserLanguage) || browserLanguage === 'en' ? 'off' : browserLanguage);
    store.set('subs', subs);
    options(el.voice, video.audio.map((audio) => ({ value: audio.lang, label: audio.label })), voice,
      (language) => { store.set('voice', language); setVoice(language, true); });
    options(el.subs, [{ value: 'off', label: 'Off' }, ...video.captions.map((caption) => ({ value: caption.lang, label: caption.label }))], subs,
      (language) => { store.set('subs', language); showSubtitles(language); });
    options(el.speed, SPEEDS.map((speed) => ({ value: String(speed), label: `${speed}×` })), store.get('speed', '1'),
      (speed) => { store.set('speed', speed); el.video.playbackRate = Number(speed); });
    renderList();
    setVoice(voice, false);
  }

  function show() {
    if (!root) build();
    setAuto();
    root.classList.add('on');
    document.documentElement.style.overflow = 'hidden';
  }

  function toggleFullScreen() {
    // (The panel of modules goes full screen too, hidden at the left edge until the pointer comes to it.)
    const main = root.querySelector('.dv-body');
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    else if (main.requestFullscreen) main.requestFullscreen().catch(() => {});
    else if (el.video.webkitEnterFullscreen) el.video.webkitEnterFullscreen();   // (iPhone: the video alone)
  }

  function close() {
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    stopCountdown();
    el.video.pause();
    el.video.removeAttribute('src');
    el.video.load();
    root.classList.remove('on');
    document.documentElement.style.overflow = '';
  }

  async function open(id) {
    await load();
    const position = list.findIndex((video) => video.id === id);
    if (position < 0) return false;
    full = false;
    show();
    play(position);
    return true;
  }

  async function openFull() {
    await load();
    if (!list.length) return false;
    full = true;
    show();
    play(0);
    return true;
  }

  // -- the Help: a card for the video of a chapter's module, and the cards of every video -----------------------------
  function videoCard(video, label) {
    const item = document.createElement('article');
    item.className = 'presentation-card dv-card';
    item.innerHTML = `<button type="button" class="presentation-card-open" title="Watch the demo video of ${esc(video.title)}">
        <img class="presentation-card-cover" alt="" loading="lazy" src="${esc(video.poster)}">
        <span class="dv-play"><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg></span>
        <span class="presentation-card-badge">Video · ${minutes(video.seconds)}</span>
        <span class="presentation-card-body"><strong class="presentation-card-title">${esc(label || `${video.title} — Demo video`)}</strong>
        <span class="presentation-card-description">The module used live, narrated in ${video.audio.length} language${video.audio.length === 1 ? '' : 's'}, with subtitles in ${video.captions.length}.</span></span></button>
      <div class="presentation-card-actions"><button type="button" class="presentation-card-link" data-dv-full>Watch the full demo</button></div>`;
    item.querySelector('.presentation-card-open').addEventListener('click', () => open(video.id));
    item.querySelector('[data-dv-full]').addEventListener('click', openFull);
    return item;
  }

  function enhanceBlocks(container) {
    container.querySelectorAll('.presentation-block[data-presentation-ids]:not([data-dv-done])').forEach((block) => {
      const gallery = block.querySelector('.presentation-gallery');
      if (!gallery) return;
      block.dataset.dvDone = '1';
      const ids = block.dataset.presentationIds.split(/\s+/);
      // (Only the blocks of a module chapter, the presentation beside its guide: Product Presentations has its own.)
      if (!ids.some((id) => id.startsWith('guide:'))) return;
      list.filter((video) => ids.includes(video.id)).forEach((video) => gallery.prepend(videoCard(video)));
    });
    // Every presentation card of a module with a video (Product Presentations, Help Home, the chapters): Watch video first.
    container.querySelectorAll('.presentation-card[data-presentation-id]:not([data-dv-watch])').forEach((item) => {
      const video = list.find((entry) => entry.id === item.dataset.presentationId);
      const actions = item.querySelector('.presentation-card-actions');
      if (!video || !actions) return;
      item.dataset.dvWatch = '1';
      const watch = document.createElement('button');
      watch.type = 'button';
      watch.className = 'presentation-card-link dv-watch';
      watch.title = `Watch the demo video of ${video.title}`;
      watch.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg>Watch video · ${minutes(video.seconds)}`;
      watch.addEventListener('click', () => open(video.id));
      actions.prepend(watch);
    });
    container.querySelectorAll('pre > code.language-demo-videos').forEach((code) => {
      const block = document.createElement('div');
      block.className = 'presentation-block';
      const gallery = document.createElement('div');
      gallery.className = 'presentation-gallery';
      list.forEach((video) => gallery.append(videoCard(video)));
      block.append(gallery);
      if (!list.length) block.innerHTML = '<p class="presentation-updating">The demo videos have not been recorded yet.</p>';
      code.parentElement.replaceWith(block);
    });
  }

  // (The Help draws its chapter after the page loads: the cards come once its blocks are there.)
  function enhanceHelp() {
    const content = document.querySelector('main') || document.body;
    const candidates = () => content.querySelector('pre > code.language-demo-videos, .presentation-block[data-presentation-ids]:not([data-dv-done]), .presentation-card[data-presentation-id]:not([data-dv-watch])');
    let started = false;
    const run = () => {
      if (!candidates()) return;
      if (!started) { started = true; load().then(() => enhanceBlocks(content)).catch(() => {}); return; }
      if (list.length) enhanceBlocks(content);
    };
    new MutationObserver(run).observe(content, { childList: true, subtree: true });
    run();
  }

  window.DemoVideos = { open, openFull, load };
  addStyle();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', enhanceHelp); else enhanceHelp();
})();
