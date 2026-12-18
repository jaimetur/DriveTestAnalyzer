// Route Comparison (ticket #212), a section of the Scoring Trends tab: where two campaigns drove, operator by operator, on a
// web map of OpenStreetMap. The route is grouped in square cells driven in both campaigns, only in the previous one or only
// in the current one, with the kilometres of each part and the stretches that differ most. (Previous and Current, not A and B,
// which would read as the Regions Vendor A and Vendor B.)
(() => {
  const TILE = 256;
  const MAX_ZOOM = 17;
  const TILE_URL = (z, x, y) => `https://tile.openstreetmap.org/${z}/${x}/${y}.png`;
  // The colours of the parts: the first campaign blue, the second orange (as the Tableau maps of the team), both grey.
  const PARTS = [
    {key: 'both', label: 'Driven in both', color: '#6b7280'},
    {key: 'only_a', label: 'Only in the previous campaign (no longer driven)', color: '#2563eb'},
    {key: 'only_b', label: 'Only in the current campaign (new)', color: '#f97316'},
  ];
  const PART_INDEX = {both: 0, only_a: 1, only_b: 2};
  const SELECTION_KEY = 'scoring-route-comparison';
  const LABELS_KEY = `${SELECTION_KEY}:stretch-numbers`;
  const CALLS_KEY = `${SELECTION_KEY}:nq-calls`;
  const ONLY_NQ_KEY = `${SELECTION_KEY}:only-nq`;
  const NQ_COLOR = '#111827';
  // The Non-Qualified Calls by service (the number of each point): Voice, Data and Speech, each in its colour.
  const NQ_SERVICES = [{label: 'Voice', color: '#7e22ce'}, {label: 'Data', color: '#06b6d4'}, {label: 'Speech', color: '#facc15'}];
  const options = new Map();
  const routes = new Map();
  // The comparison drawn for each choice, so that the Operators chips (which draw the tab again) do not ask for it again.
  const drawn = new Map();
  const tiles = new Map();
  // The Regions of the comparison of each Saved Scoring, for its Region filter (those of the last comparison drawn).
  const regionsOf = new Map();
  let regionTimer = 0;
  let renderToken = 0;
  let pollTimer = 0;

  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const number = (value, digits = 0) => Number(value || 0).toLocaleString('en-GB', {maximumFractionDigits: digits, minimumFractionDigits: digits});

  const storedSelection = (id) => {
    try { return JSON.parse(window.localStorage.getItem(`${SELECTION_KEY}:${id}`) || 'null'); } catch (_error) { return null; }
  };
  const rememberSelection = (id, selection) => {
    try { window.localStorage.setItem(`${SELECTION_KEY}:${id}`, JSON.stringify(selection)); } catch (_error) { /* per viewer only */ }
  };

  // ---- Web Mercator ------------------------------------------------------------------------------------------------
  const world = (lon, lat, zoom) => {
    const scale = TILE * 2 ** zoom;
    const sin = Math.sin(Math.max(-85.05, Math.min(85.05, lat)) * Math.PI / 180);
    return [(lon + 180) / 360 * scale, (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * scale];
  };
  const tileImage = (z, x, y, redraw) => {
    const key = `${z}/${x}/${y}`;
    let image = tiles.get(key);
    if (!image) {
      image = new Image();
      image.crossOrigin = 'anonymous';
      image.onload = redraw;
      image.src = TILE_URL(z, x, y);
      tiles.set(key, image);
      if (tiles.size > 600) tiles.delete(tiles.keys().next().value);
    } else if (!image.complete) {
      image.addEventListener('load', redraw, {once: true});
    }
    return image;
  };

  // A map of the cells of one operator: drag to move, the wheel to zoom towards the pointer, + − and Fit, and a larger view.
  // (``labels``: the new stretches, each with its number where it is written when ``labelsShown()``, ticket #280.)
  // (``points``: the Non-Qualified Calls of the current campaign, drawn as dots when ``pointsShown()``.)
  // (``hiddenServices``: the services of the calls hidden with their entry of the legend.)
  function routeMap(cells, cellMetres, hidden, legend = null, labels = [], labelsShown = () => false, points = [], pointsShown = () => false,
    hiddenServices = new Set()) {
    const box = element('div', 'scoring-route-map');
    const canvas = element('canvas', 'scoring-route-canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', 'Route Comparison map');
    const tools = element('div', 'scoring-route-tools');
    const button = (text, title, action) => {
      const item = element('button', 'scoring-route-tool', text);
      item.type = 'button';
      item.title = title;
      item.addEventListener('click', action);
      tools.append(item);
      return item;
    };
    const attribution = element('span', 'scoring-route-attribution', '© OpenStreetMap contributors');
    box.append(canvas, tools, attribution);
    // The legend inside the map (folded and unfolded), so that the screenshots and downloads of the map carry it.
    if (legend) box.append(legend);
    const lons = cells.map(cell => cell[0]);
    const lats = cells.map(cell => cell[1]);
    const whole = cells.length ? [Math.min(...lons), Math.min(...lats), Math.max(...lons), Math.max(...lats)] : [-8, 50, 2, 59];
    const view = {zoom: 6, x: 0, y: 0};
    // The new stretches chosen in the table (their numbers), highlighted on the map.
    let selected = new Set();
    const size = () => [canvas.clientWidth || 600, canvas.clientHeight || 420];
    const draw = () => {
      const [width, height] = size();
      const ratio = window.devicePixelRatio || 1;
      if (canvas.width !== Math.round(width * ratio)) canvas.width = Math.round(width * ratio);
      if (canvas.height !== Math.round(height * ratio)) canvas.height = Math.round(height * ratio);
      const context = canvas.getContext('2d');
      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.fillStyle = '#eef1f4';
      context.fillRect(0, 0, width, height);
      const zoom = Math.max(0, Math.min(MAX_ZOOM, Math.round(view.zoom)));
      const factor = 2 ** (view.zoom - zoom);
      const left = view.x / factor - width / 2 / factor;
      const top = view.y / factor - height / 2 / factor;
      const count = 2 ** zoom;
      // The streets in grey under a light veil, so that the route stands out.
      context.save();
      context.filter = 'grayscale(1)';
      for (let tx = Math.floor(left / TILE); tx <= Math.floor((left + width / factor) / TILE); tx += 1) {
        for (let ty = Math.floor(top / TILE); ty <= Math.floor((top + height / factor) / TILE); ty += 1) {
          if (ty < 0 || ty >= count) continue;
          const image = tileImage(zoom, ((tx % count) + count) % count, ty, draw);
          if (image.complete && image.naturalWidth) {
            context.drawImage(image, (tx * TILE - left) * factor, (ty * TILE - top) * factor, TILE * factor + .5, TILE * factor + .5);
          }
        }
      }
      context.restore();
      context.fillStyle = 'rgba(255,255,255,.45)';
      context.fillRect(0, 0, width, height);
      // Each cell as a square of its size on the ground (at least 3 px), the parts in their order: both, then A, then B on top.
      const scale = TILE * 2 ** view.zoom;
      const metresPerPixel = 40075016.686 * Math.cos((whole[1] + whole[3]) / 2 * Math.PI / 180) / scale;
      const side = Math.max(3, cellMetres / metresPerPixel);
      const originX = view.x - width / 2;
      const originY = view.y - height / 2;
      for (const part of [0, 1, 2]) {
        if (hidden.has(part)) continue;
        context.fillStyle = PARTS[part].color;
        context.globalAlpha = part === 0 ? .75 : .9;
        for (const [lon, lat, cellPart] of cells) {
          if (cellPart !== part) continue;
          const [x, y] = world(lon, lat, view.zoom);
          const px = x - originX;
          const py = y - originY;
          if (px < -side || py < -side || px > width + side || py > height + side) continue;
          context.fillRect(px - side / 2, py - side / 2, side, side);
        }
      }
      context.globalAlpha = 1;
      // The Non-Qualified Calls of the current campaign where they started: dots over the route.
      const radius = Math.max(4, Math.min(6.5, side / 2 + 2));
      // (Each one in the colour of its service, with a white ring and a dark edge that part it from the route below.)
      const dots = (chosen, size) => {
        if (!pointsShown() || !points.length) return;
        for (const edge of [true, false]) {
          for (const [lon, lat, stretch, service = 0] of points) {
            // (A call follows the part of the route it is on: hidden with the new routes, or with the route driven in both.)
            if (hidden.has(stretch ? 2 : 0) || hiddenServices.has(service) || !chosen(stretch)) continue;
            const [x, y] = world(lon, lat, view.zoom);
            const px = x - originX;
            const py = y - originY;
            if (px < -size - 4 || py < -size - 4 || px > width + size + 4 || py > height + size + 4) continue;
            context.beginPath();
            context.arc(px, py, edge ? size + 2.6 : size, 0, 2 * Math.PI);
            if (edge) {
              context.fillStyle = NQ_COLOR;
              context.fill();
            } else {
              context.fillStyle = (NQ_SERVICES[service] || NQ_SERVICES[0]).color;
              context.strokeStyle = '#fff';
              context.lineWidth = 2;
              context.fill();
              context.stroke();
            }
          }
        }
      };
      if (!selected.size) dots(() => true, radius);
      else {
        // The stretches chosen in the table stand out: the rest of the map under a veil, their squares larger with a dark
        // edge and their Non-Qualified Calls larger, with a dark ring.
        dots(stretch => !selected.has(stretch), radius);
        context.fillStyle = 'rgba(255,255,255,.55)';
        context.fillRect(0, 0, width, height);
        const large = Math.max(side + 2, 6);
        for (const [color, size] of [['#111827', large + 4], [PARTS[2].color, large]]) {
          context.fillStyle = color;
          for (const [lon, lat, , stretch] of cells) {
            if (!selected.has(stretch)) continue;
            const [x, y] = world(lon, lat, view.zoom);
            const px = x - originX;
            const py = y - originY;
            if (px < -size || py < -size || px > width + size || py > height + size) continue;
            context.fillRect(px - size / 2, py - size / 2, size, size);
          }
        }
        dots(stretch => selected.has(stretch), radius + 2.5);
      }
      // The number of each new stretch (NR-01 is 01): the 20 longest always, the others from the zoom of a region on.
      if (labelsShown() && !hidden.has(2) && labels.length) {
        context.font = '700 11px system-ui, sans-serif';
        context.textAlign = 'center';
        context.textBaseline = 'middle';
        for (const label of labels) {
          if (label.number > 20 && view.zoom < 9) continue;
          const [x, y] = world(label.center[0], label.center[1], view.zoom);
          const px = x - originX;
          const py = y - originY - side / 2 - 10;
          if (px < -20 || py < -20 || px > width + 20 || py > height + 20) continue;
          const text = String(label.number).padStart(2, '0');
          const boxWidth = context.measureText(text).width + 8;
          context.fillStyle = '#fff';
          context.strokeStyle = PARTS[2].color;
          context.lineWidth = 1.5;
          context.beginPath();
          context.roundRect(px - boxWidth / 2, py - 8, boxWidth, 16, 5);
          context.fill();
          context.stroke();
          context.fillStyle = '#9a3412';
          context.fillText(text, px, py + .5);
        }
      }
    };
    const fit = (bounds = whole) => {
      const [width, height] = size();
      const span = (zoom) => {
        const [x0, y1] = world(bounds[0], bounds[1], zoom);
        const [x1, y0] = world(bounds[2], bounds[3], zoom);
        return [x1 - x0, y1 - y0];
      };
      let zoom = MAX_ZOOM;
      while (zoom > 1) {
        const [w, h] = span(zoom);
        if (w <= width * .9 && h <= height * .9) break;
        zoom -= 1;
      }
      view.zoom = Math.min(zoom, 14);
      const [x0, y1] = world(bounds[0], bounds[1], view.zoom);
      const [x1, y0] = world(bounds[2], bounds[3], view.zoom);
      view.x = (x0 + x1) / 2;
      view.y = (y0 + y1) / 2;
      draw();
    };
    const zoomBy = (delta, anchorX = null, anchorY = null) => {
      const [width, height] = size();
      const ax = anchorX ?? width / 2;
      const ay = anchorY ?? height / 2;
      const next = Math.max(2, Math.min(MAX_ZOOM, view.zoom + delta));
      const factor = 2 ** (next - view.zoom);
      const worldX = view.x - width / 2 + ax;
      const worldY = view.y - height / 2 + ay;
      view.x = worldX * factor - ax + width / 2;
      view.y = worldY * factor - ay + height / 2;
      view.zoom = next;
      draw();
    };
    button('+', 'Zoom in', () => zoomBy(1));
    button('−', 'Zoom out', () => zoomBy(-1));
    button('Fit', 'The whole route', () => fit());
    // The larger view: a floating panel over the page, all of it but 2% on each side (a double click opens it too). A modal
    // dialog, so that no container of the page holds it, and the screenshot and download buttons of the page come with it.
    let dialog = null;
    const expand = (open) => {
      if (open === box.classList.contains('is-expanded')) return;
      if (open) {
        dialog = element('dialog', 'scoring-route-dialog');
        dialog.addEventListener('click', (event) => { if (event.target === dialog) expand(false); });
        dialog.addEventListener('cancel', (event) => { event.preventDefault(); expand(false); });
        box.replaceWith(dialog);
        dialog.append(box);
        box.classList.add('is-expanded');
        dialog.showModal();
      } else {
        box.classList.remove('is-expanded');
        dialog.close();
        dialog.replaceWith(box);
        dialog = null;
      }
      window.requestAnimationFrame(() => fit());
    };
    button('⤢', 'Larger view (a double click on the map opens it too; Esc closes it)', () => expand(!box.classList.contains('is-expanded')));
    let drag = null;
    canvas.addEventListener('pointerdown', (event) => {
      drag = {x: event.clientX, y: event.clientY, viewX: view.x, viewY: view.y};
      canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener('pointermove', (event) => {
      if (!drag) return;
      view.x = drag.viewX - (event.clientX - drag.x);
      view.y = drag.viewY - (event.clientY - drag.y);
      draw();
    });
    const stop = () => { drag = null; };
    canvas.addEventListener('pointerup', stop);
    canvas.addEventListener('pointercancel', stop);
    canvas.addEventListener('wheel', (event) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      zoomBy(event.deltaY < 0 ? .5 : -.5, event.clientX - rect.left, event.clientY - rect.top);
    }, {passive: false});
    // A double click opens the larger view; in the larger view it zooms in where it is.
    canvas.addEventListener('dblclick', (event) => {
      if (!box.classList.contains('is-expanded')) {
        expand(true);
        return;
      }
      const rect = canvas.getBoundingClientRect();
      zoomBy(1, event.clientX - rect.left, event.clientY - rect.top);
    });
    if (typeof ResizeObserver === 'function') {
      let first = true;
      new ResizeObserver(() => { if (first) { first = false; fit(); } else draw(); }).observe(canvas);
    } else {
      window.requestAnimationFrame(() => fit());
    }
    const select = (numbers) => { selected = new Set(numbers); draw(); };
    return {box, fit, draw, select};
  }

  // ---- The section ---------------------------------------------------------------------------------------------------
  function selectControl(label, values, current, onChange) {
    const wrapper = element('label', 'scoring-route-choice');
    wrapper.append(element('span', '', label));
    const select = element('select');
    for (const [value, text] of values) {
      const option = element('option', '', text);
      option.value = String(value);
      option.selected = String(value) === String(current);
      select.append(option);
    }
    select.addEventListener('change', () => onChange(select.value));
    wrapper.append(select);
    return wrapper;
  }

  // The Regions shown, as the other filters of the tool: the app's list of several values, Include keeping only the ticked
  // Regions and Exclude every Region but them (for example Vendor A + VMO2 North).
  function regionControl(regions, selection, change) {
    const wrapper = element('label', 'scoring-route-choice scoring-route-regions');
    wrapper.append(element('span', '', 'Region'));
    const select = element('select');
    select.multiple = true;
    select.size = 1;
    select.dataset.multiselectAutoClose = '1000';
    select.dataset.multiselectExclude = '';
    if (selection.region_exclude) select.dataset.multiselectExcluding = 'true';
    select.dataset.multiselectEmptyLabel = `All (${regions.length})`;
    select.setAttribute('aria-label', 'Show the Route Comparison of some Regions');
    const values = [...new Set([...regions, ...selection.regions])].sort((left, right) => left.localeCompare(right, undefined, {numeric: true}));
    for (const value of values) select.append(new Option(value, value, false, selection.regions.includes(value)));
    select.addEventListener('change', () => {
      const chosen = [...select.selectedOptions].map(option => option.value);
      window.clearTimeout(regionTimer);
      // (Drawn again once its list closes: drawing the bar while the list is open would close it under the pointer.)
      const apply = () => {
        if (wrapper.querySelector('.multiselect-menu:not([hidden])')) {
          regionTimer = window.setTimeout(apply, 400);
          return;
        }
        change({...selection, regions: chosen, region_exclude: chosen.length > 0 && select.dataset.multiselectExcluding === 'true'});
      };
      regionTimer = window.setTimeout(apply, 1100);
    });
    wrapper.append(select);
    return wrapper;
  }

  function controlsBar(offered, selection, ctx, change) {
    const campaigns = (offered.campaigns[selection.nr_mode] || []).map(entry => [entry.value, entry.label]);
    const choices = [];
    if (offered.nr_modes.length > 1) {
      choices.push(selectControl('NR Mode', offered.nr_modes.map(mode => [mode, mode]), selection.nr_mode,
        value => change({...selection, nr_mode: value, ...(offered.by_nr_mode[value] || {})})));
    }
    choices.push(selectControl('Previous Campaign', campaigns, selection.campaign_a, value => change({...selection, campaign_a: value})));
    choices.push(selectControl('Current Campaign', campaigns, selection.campaign_b, value => change({...selection, campaign_b: value})));
    choices.push(selectControl('Service', [['all', 'All services'], ['data', 'Data'], ['voice', 'Voice'], ['speech', 'Speech']],
      selection.service, value => change({...selection, service: value})));
    // (A page that sets the cell size in its settings, as CDR Analysis, has no list of it here.)
    if (!ctx.cell) choices.push(selectControl('Cell size', offered.cell_choices.map(value => [value, value >= 1000 ? `${value / 1000} km` : `${value} m`]),
      selection.cell, value => change({...selection, cell: Number(value)})));
    // (The Regions come with the comparison: until then the filter is not shown.)
    const regions = regionsOf.get(ctx.savedScoringId) || [];
    if (regions.length || selection.regions.length) choices.push(regionControl(regions, selection, change));
    const bar = ctx.insightControls(...choices);
    return bar;
  }

  function selectionOf(id, offered) {
    const stored = storedSelection(id) || {};
    const nrMode = offered.nr_modes.includes(stored.nr_mode) ? stored.nr_mode : offered.defaults.nr_mode;
    const values = new Set((offered.campaigns[nrMode] || []).map(entry => entry.value));
    const defaults = {...offered.defaults, ...(offered.by_nr_mode[nrMode] || {}), nr_mode: nrMode};
    return {
      nr_mode: nrMode,
      campaign_a: values.has(stored.campaign_a) ? stored.campaign_a : defaults.campaign_a,
      campaign_b: values.has(stored.campaign_b) ? stored.campaign_b : defaults.campaign_b,
      service: ['all', 'data', 'voice', 'speech'].includes(stored.service) ? stored.service : 'all',
      cell: offered.cell_choices.includes(Number(stored.cell)) ? Number(stored.cell) : defaults.cell,
      regions: Array.isArray(stored.regions) ? stored.regions.map(String) : [],
      region_exclude: Array.isArray(stored.regions) && stored.regions.length > 0 && Boolean(stored.region_exclude),
    };
  }

  const queryOf = selection => new URLSearchParams({
    nr_mode: selection.nr_mode, campaign_a: selection.campaign_a, campaign_b: selection.campaign_b,
    service: selection.service, cell: String(selection.cell),
    ...((selection.regions || []).length ? {regions: selection.regions.join('|'), region_exclude: selection.region_exclude ? 'true' : ''} : {}),
  }).toString();

  function progressNote(body, state) {
    body.replaceChildren(element('div', 'scoring-empty',
      `Comparing the routes… ${Math.round(state.progress || 0)}%${state.message ? ` · ${state.message}` : ''}`));
  }

  function summaryCards(summary, route, nq = null) {
    const cards = element('div', 'scoring-route-cards');
    const card = (title, value, detail, color) => {
      const item = element('div', 'scoring-route-card');
      if (color) item.style.setProperty('--route-color', color);
      item.append(element('span', 'scoring-route-card-title', title), element('strong', '', value));
      if (detail) item.append(element('small', '', detail));
      cards.append(item);
    };
    const a = route.campaigns.a.label;
    const b = route.campaigns.b.label;
    card(`Route of ${a} (previous)`, `${number(summary.km_a)} km`, `${number(summary.tests_a)} tests`);
    card(`Route of ${b} (current)`, `${number(summary.km_b)} km`, `${number(summary.tests_b)} tests`);
    card('In common', `${number(summary.common_share, 1)}%`, `${number(summary.km_both)} km driven in both`, PARTS[0].color);
    card(`Only in ${a}`, `${number(summary.km_only_a)} km`, `No longer driven in ${b}`, PARTS[1].color);
    card(`Only in ${b}`, `${number(summary.km_only_b)} km`, `New in ${b}`, PARTS[2].color);
    // The Non-Qualified Calls of the current campaign on its new routes (ticket #280).
    if (nq) {
      const share = nq.campaign ? ` · ${number(100 * nq.new / nq.campaign, 1)}% of the ${number(nq.campaign)} of ${b}` : '';
      const item = element('div', 'scoring-route-card scoring-route-card-nq');
      item.style.setProperty('--route-color', NQ_COLOR);
      item.append(element('span', 'scoring-route-card-title', 'NQ Calls in new routes'), element('strong', '', number(nq.new)),
        element('small', '', `${rate(nq.rate_new)} of their tests${share}`),
        element('small', '', `Routes driven in both: ${number(nq.common)} NQ Calls, ${rate(nq.rate_common)}`));
      if (nq.unlocated) item.append(element('small', '', `${number(nq.unlocated)} NQ Calls without a position are in neither`));
      cards.append(item);
    }
    return cards;
  }

  const rate = value => (value === null || value === undefined ? '—' : `${number(value, 2)}%`);

  // The new stretches of an operator (ticket #280): "All new routes", then each route of the CDR (those with most new
  // Non-Qualified Calls first, then most new kilometres) with its stretches, and a subtotal when it has several. A click
  // zooms the map to the stretch.
  function newRoutesTable(item, route, map, shared) {
    const stretches = item.new_routes || [];
    const box = element('div', 'scoring-route-table scoring-route-new');
    const title = element('div', 'scoring-route-new-head');
    title.append(element('h5', '', `New routes of ${route.campaigns.b.label}`));
    box.append(title);
    if (!stretches.length) {
      box.append(element('p', 'scoring-chart-footnote', `${route.campaigns.b.label} drove no route that ${route.campaigns.a.label} did not.`));
      return box;
    }
    const withNq = Boolean(item.nq);
    const table = element('table', 'scoring-route-stretches scoring-route-new-table');
    const head = element('tr');
    for (const title of ['New Route', 'CDR Route', 'Type', 'km', 'Tests', ...(withNq ? ['NQ Calls', 'NQ rate', ''] : [])]) head.append(element('th', '', title));
    const thead = element('thead');
    thead.append(head);
    table.append(thead);
    const body = element('tbody');
    table.append(body);
    const zoomTo = (bounds) => {
      const [west, south, east, north] = bounds;
      const pad = .02;
      map.fit([west - pad, south - pad, east + pad, north + pad]);
      map.box.scrollIntoView({block: 'nearest', behavior: 'smooth'});
    };
    const boundsOf = items => [Math.min(...items.map(entry => entry.bounds[0])), Math.min(...items.map(entry => entry.bounds[1])),
      Math.max(...items.map(entry => entry.bounds[2])), Math.max(...items.map(entry => entry.bounds[3]))];
    const sum = (items, key) => items.reduce((total, entry) => total + Number(entry[key] || 0), 0);
    // The row chosen: its stretches stand out on the map with their Non-Qualified Calls; a second click, or All new routes,
    // shows the map as it was.
    let chosenKey = '';
    const line = (className, name, cdrRoute, zone, items, url, hint, key) => {
      const row = element('tr', className);
      row.tabIndex = 0;
      row.title = hint;
      row.setAttribute('aria-selected', String(Boolean(key) && key === chosenKey));
      const tests = sum(items, 'tests');
      const calls = sum(items, 'nq_calls');
      const cells = [name, cdrRoute, zone || '—', number(sum(items, 'km'), 1), number(tests)];
      if (withNq) cells.push(number(calls), rate(tests ? 100 * calls / tests : null));
      for (const value of cells) row.append(element('td', '', value));
      if (withNq) {
        const cell = element('td');
        if (url && calls) {
          const link = element('a', 'scoring-route-nq-link', 'Open');
          link.href = url;
          link.target = '_blank';
          link.rel = 'noopener';
          link.title = 'Open these calls in Non-Qualified Calls';
          link.addEventListener('click', event => event.stopPropagation());
          cell.append(link);
        }
        row.append(cell);
      }
      const choose = () => {
        const again = Boolean(key) && key === chosenKey;
        chosenKey = key && !again ? key : '';
        map.select(chosenKey ? items.map(entry => entry.number) : []);
        body.querySelectorAll('tr').forEach(other => other.setAttribute('aria-selected', String(other === row && Boolean(chosenKey))));
        if (!again) zoomTo(boundsOf(items));
      };
      row.addEventListener('click', choose);
      row.addEventListener('keydown', (event) => { if (event.key === 'Enter') choose(); });
      body.append(row);
    };
    const groups = new Map();
    for (const stretch of stretches) {
      if (!groups.has(stretch.cdr_route)) groups.set(stretch.cdr_route, []);
      groups.get(stretch.cdr_route).push(stretch);
    }
    // The routes with Non-Qualified Calls first (most calls first), then by their new kilometres; so their stretches.
    const ordered = [...groups.entries()].sort((left, right) => sum(right[1], 'nq_calls') - sum(left[1], 'nq_calls')
      || sum(right[1], 'km') - sum(left[1], 'km') || left[0].localeCompare(right[0]));
    for (const [, items] of ordered) items.sort((left, right) => Number(right.nq_calls || 0) - Number(left.nq_calls || 0) || left.number - right.number);
    const rows = () => {
      body.replaceChildren();
      const only = withNq && shared.onlyNq;
      line('is-total', 'All new routes', '', '', stretches, item.nq?.url, 'Click to zoom the map to every new route', '');
      for (const [cdrRoute, items] of ordered) {
        const listed = only ? items.filter(entry => entry.nq_calls) : items;
        if (!listed.length) continue;
        // (The subtotal of a route is that of all its new stretches, also when only those with calls are listed.)
        if (listed.length > 1) {
          line('is-subtotal', `${cdrRoute} (${items.length} stretches)`, cdrRoute, items[0].zone, items, items[0].nq_route_url,
            'Click to highlight the new stretches of this route on the map and zoom to them', `route:${cdrRoute}`);
        }
        for (const stretch of listed) {
          line(listed.length > 1 ? 'is-nested' : '', stretch.name, stretch.cdr_route, stretch.zone, [stretch], stretch.nq_url,
            'Click to highlight this stretch and its Non-Qualified Calls on the map and zoom to it', `stretch:${stretch.number}`);
        }
      }
    };
    if (withNq) {
      // Only the routes and stretches with Non-Qualified Calls: a switch for every table, remembered on this browser.
      const only = element('button', 'scoring-route-new-switch', 'Only with NQ Calls');
      only.type = 'button';
      only.setAttribute('role', 'switch');
      only.setAttribute('aria-checked', String(shared.onlyNq));
      only.title = 'List only the routes and stretches with Non-Qualified Calls (in every table)';
      only.addEventListener('click', () => shared.setOnlyNq(!shared.onlyNq));
      title.append(only);
      shared.tables.push(() => { only.setAttribute('aria-checked', String(shared.onlyNq)); rows(); });
    }
    rows();
    const scroll = element('div', 'scoring-route-new-scroll');
    scroll.append(table);
    box.append(scroll);
    const notes = ['A new stretch: the squares driven only in the current campaign about 5 km or less from each other, in one route of the CDR; its pieces of less than 1 km are one stretch. Click a row to highlight it on the map (again to stop).'];
    if (withNq) notes.push('NQ rate: the NQ Calls of the stretch over its tests.');
    if (item.nq?.note) notes.push(item.nq.note);
    box.append(element('p', 'scoring-chart-footnote', notes.join(' ')));
    return box;
  }

  function stretchesTable(stretches, map) {
    if (!stretches.length) return element('p', 'scoring-chart-footnote', 'Both campaigns drove the same route.');
    const table = element('table', 'scoring-route-stretches');
    const head = element('tr');
    for (const title of ['Stretch', 'Region', 'Part', 'km', 'Tests']) head.append(element('th', '', title));
    const thead = element('thead');
    thead.append(head);
    table.append(thead);
    const body = element('tbody');
    for (const stretch of stretches) {
      const row = element('tr');
      row.tabIndex = 0;
      row.title = 'Click to zoom the map to this stretch';
      const part = PARTS[PART_INDEX[stretch.part]];
      const tag = element('span', 'scoring-route-part', part.label);
      tag.style.setProperty('--route-color', part.color);
      const cellOf = (content) => { const cell = element('td'); cell.append(content); return cell; };
      row.append(cellOf(stretch.place), cellOf(stretch.region || '—'), cellOf(tag), cellOf(number(stretch.km, 1)), cellOf(number(stretch.tests)));
      const zoom = () => {
        const [west, south, east, north] = stretch.bounds;
        const pad = .02;
        map.fit([west - pad, south - pad, east + pad, north + pad]);
        map.box.scrollIntoView({block: 'nearest', behavior: 'smooth'});
      };
      row.addEventListener('click', zoom);
      row.addEventListener('keydown', (event) => { if (event.key === 'Enter') zoom(); });
      body.append(row);
    }
    table.append(body);
    const box = element('div', 'scoring-route-table');
    box.append(element('h5', '', 'Stretches that differ most'), table);
    return box;
  }

  function drawRoute(body, route, ctx, onRegions = null) {
    body.replaceChildren();
    // (The Region filter lists the Regions of this comparison.)
    const regions = (route.regions || []).map(String);
    const known = regionsOf.get(ctx.savedScoringId) || [];
    if (regions.length && (regions.length !== known.length || regions.some((value, index) => value !== known[index]))) {
      regionsOf.set(ctx.savedScoringId, regions);
      onRegions?.();
    }
    if (!route.operators?.length) {
      body.append(element('div', 'scoring-empty', route.region_filter?.values?.length
        ? 'No operator drove in the Regions chosen.' : 'The tests of these campaigns have no positions to place on a map.'));
      return;
    }
    const items = route.operators.map(item => ({operator: item.operator, label: item.label || item.operator, color: item.color,
      is_reference: false, focus: Boolean(item.focus)}));
    const {control, chosen} = ctx.insightOperatorChips('route-comparison', items);
    const hidden = new Set();
    const maps = [];
    // A legend in each map: a click on a part hides or shows it on every map; the header folds them all.
    const entries = PARTS.map(() => []);
    const legends = [];
    let folded = false;
    try { folded = window.localStorage.getItem(`${SELECTION_KEY}:legend-folded`) === '1'; } catch (_error) { /* per viewer only */ }
    const fold = (value) => {
      folded = value;
      try { window.localStorage.setItem(`${SELECTION_KEY}:legend-folded`, value ? '1' : '0'); } catch (_error) { /* per viewer only */ }
      for (const legend of legends) {
        legend.classList.toggle('is-folded', folded);
        legend.querySelector('.scoring-route-legend-head')?.setAttribute('aria-expanded', String(!folded));
      }
    };
    // The numbers of the new stretches on the maps: hidden at first, shown with the switch of the legend (on every map,
    // remembered on this browser; the PowerPoint and Word follow it).
    let numbered = false;
    try { numbered = window.localStorage.getItem(LABELS_KEY) === '1'; } catch (_error) { /* per viewer only */ }
    const numberSwitches = [];
    // The tables of new routes list only those with Non-Qualified Calls when their switch is on (off at first).
    const tableState = {onlyNq: false, tables: [], setOnlyNq(value) {
      tableState.onlyNq = value;
      try { window.localStorage.setItem(ONLY_NQ_KEY, value ? '1' : '0'); } catch (_error) { /* per viewer only */ }
      tableState.tables.forEach(update => update());
    }};
    try { tableState.onlyNq = window.localStorage.getItem(ONLY_NQ_KEY) === '1'; } catch (_error) { /* per viewer only */ }
    // The Non-Qualified Calls of the current campaign on the maps: shown at first, hidden with their switch.
    let callsDrawn = true;
    try { callsDrawn = window.localStorage.getItem(CALLS_KEY) !== '0'; } catch (_error) { /* per viewer only */ }
    const callSwitches = [];
    const withCalls = route.operators.some(item => item.nq);
    // The services of the calls hidden on the maps (a click on Voice, Data or Speech in the legend), and their entries.
    const hiddenServices = new Set();
    const serviceEntries = NQ_SERVICES.map(() => []);
    const mapLegend = (points = []) => {
      const legend = element('div', 'scoring-route-legend');
      legend.classList.toggle('is-folded', folded);
      const head = element('button', 'scoring-route-legend-head', 'Legend');
      head.type = 'button';
      head.title = 'Fold or unfold the legend (on every map)';
      head.setAttribute('aria-expanded', String(!folded));
      head.addEventListener('click', () => fold(!folded));
      const list = element('div', 'scoring-route-legend-list');
      for (const [index, part] of PARTS.entries()) {
        const entry = element('button', 'scoring-route-legend-entry', [`Driven in both`, `Only in ${route.campaigns.a.label} (previous, no longer driven)`, `Only in ${route.campaigns.b.label} (current, new)`][index]);
        entry.type = 'button';
        entry.style.setProperty('--route-color', part.color);
        entry.setAttribute('aria-pressed', String(!hidden.has(index)));
        entry.title = 'Click to hide or show this part on every map';
        entry.addEventListener('click', () => {
          if (hidden.has(index)) hidden.delete(index); else hidden.add(index);
          entries[index].forEach(item => item.setAttribute('aria-pressed', String(!hidden.has(index))));
          maps.forEach(map => map.draw());
        });
        entries[index].push(entry);
        list.append(entry);
      }
      const numbers = element('button', 'scoring-route-legend-entry scoring-route-legend-switch', 'Numbers of the new routes');
      numbers.type = 'button';
      numbers.setAttribute('role', 'switch');
      numbers.setAttribute('aria-checked', String(numbered));
      numbers.title = 'Show or hide the number of each new stretch (NR-01 is 01) on every map, to find it in the table below';
      numbers.addEventListener('click', () => {
        numbered = !numbered;
        try { window.localStorage.setItem(LABELS_KEY, numbered ? '1' : '0'); } catch (_error) { /* per viewer only */ }
        numberSwitches.forEach(item => item.setAttribute('aria-checked', String(numbered)));
        maps.forEach(map => map.draw());
      });
      numberSwitches.push(numbers);
      if (withCalls) {
        const calls = element('button', 'scoring-route-legend-entry scoring-route-legend-switch scoring-route-legend-calls', `NQ Calls of ${route.campaigns.b.label}`);
        calls.type = 'button';
        calls.setAttribute('role', 'switch');
        calls.setAttribute('aria-checked', String(callsDrawn));
        calls.title = 'Show or hide the Non-Qualified Calls of the current campaign (dots where each one started: Voice purple, Data cyan, Speech yellow) on every map';
        calls.addEventListener('click', () => {
          callsDrawn = !callsDrawn;
          try { window.localStorage.setItem(CALLS_KEY, callsDrawn ? '1' : '0'); } catch (_error) { /* per viewer only */ }
          callSwitches.forEach(item => item.setAttribute('aria-checked', String(callsDrawn)));
          maps.forEach(map => map.draw());
        });
        callSwitches.push(calls);
        list.append(calls);
        // Each service of the calls of this operator, in its colour, with its calls: a click hides or shows it on every map.
        const services = element('div', 'scoring-route-legend-services');
        for (const [index, service] of NQ_SERVICES.entries()) {
          const count = points.filter(point => (point[3] || 0) === index).length;
          if (!count) continue;
          const entry = element('button', 'scoring-route-legend-entry scoring-route-legend-service', `${service.label} (${number(count)})`);
          entry.type = 'button';
          entry.style.setProperty('--route-color', service.color);
          entry.setAttribute('aria-pressed', String(!hiddenServices.has(index)));
          entry.title = `Click to hide or show the Non-Qualified Calls of ${service.label} on every map`;
          entry.addEventListener('click', () => {
            if (hiddenServices.has(index)) hiddenServices.delete(index); else hiddenServices.add(index);
            serviceEntries[index].forEach(item => item.setAttribute('aria-pressed', String(!hiddenServices.has(index))));
            maps.forEach(map => map.draw());
          });
          serviceEntries[index].push(entry);
          services.append(entry);
        }
        if (services.childElementCount) list.append(services);
      }
      list.append(numbers);
      legend.append(head, list);
      legends.push(legend);
      return legend;
    };
    body.append(control);
    const grid = element('div', 'scoring-route-grid');
    for (const item of route.operators.filter(entry => chosen.includes(entry.operator))) {
      const card = element('article', 'scoring-route-operator');
      const title = element('h5', 'scoring-route-operator-name', item.label || item.operator);
      const color = ctx.safeHexColor(item.color);
      if (color) title.style.color = color;
      const map = routeMap(item.cells, route.cell_metres, hidden, mapLegend(item.nq_points || []), item.new_routes || [], () => numbered,
        item.nq_points || [], () => callsDrawn, hiddenServices);
      maps.push(map);
      card.append(title, summaryCards(item.summary, route, item.nq), map.box, newRoutesTable(item, route, map, tableState), stretchesTable(item.stretches, map));
      grid.append(card);
    }
    body.append(grid);
    body.append(element('p', 'scoring-chart-footnote',
      'The route: every test (Data tests, Voice calls and Speech samples) at its start position, grouped in cells of '
      + `${route.cell_metres} m: a cell stands for ${route.cell_metres} m of route. `
      + (route.selection.service === 'all' ? '' : `The tests and Non-Qualified Calls counted are those of ${route.selection.service} only. `)
      + 'Scored on the whole country with the filters of the Saved Scoring (its Region, Cluster and City filters aside)'
      + (route.region_filter?.values?.length
        ? `; shown for ${route.region_filter.exclude ? 'every Region but' : 'the Regions'} ${route.region_filter.values.join(', ')} (each cell in the Region most of its tests name).`
        : '.')));
  }

  // The address of the comparisons: those of a Saved Scoring, or of CDR Analysis (``ctx.baseUrl``).
  const baseOf = ctx => ctx.baseUrl || `/api/scoring/saved-scorings/${encodeURIComponent(ctx.savedScoringId)}/route-comparison`;

  function load(body, selection, ctx, token, retry = false, onRegions = null) {
    const base = baseOf(ctx);
    // (The options of CDR Analysis, sent with each request; a Saved Scoring keeps its own.)
    const extra = ctx.extraQuery ? `&${ctx.extraQuery}` : '';
    const show = (state) => {
      if (token !== renderToken) return;
      if (state.status === 'completed' && state.route) {
        routes.set(state.key, state.route);
        drawn.set(`${ctx.savedScoringId}:${ctx.routeOptions || ''}?${queryOf(selection)}`, state.route);
        if (drawn.size > 12) drawn.delete(drawn.keys().next().value);
        drawRoute(body, state.route, ctx, onRegions);
        return;
      }
      if (state.status === 'failed') {
        body.replaceChildren(element('div', 'scoring-empty', state.error || 'The Route Comparison could not be calculated.'));
        const again = element('button', 'scoring-route-tool', 'Try again');
        again.type = 'button';
        again.addEventListener('click', () => load(body, selection, ctx, token, true, onRegions));
        body.append(again);
        return;
      }
      progressNote(body, state);
      pollTimer = window.setTimeout(async () => {
        try {
          const regions = (selection.regions || []).length
            ? `&regions=${encodeURIComponent(selection.regions.join('|'))}&region_exclude=${selection.region_exclude ? 'true' : ''}` : '';
          show(await ctx.requestJson(`${base}/status?key=${encodeURIComponent(state.key)}${regions}`));
        } catch (error) {
          if (token === renderToken) body.replaceChildren(element('div', 'scoring-empty', error.message || 'The Route Comparison could not be read.'));
        }
      }, 2000);
    };
    ctx.requestJson(`${base}?${queryOf(selection)}${extra}${retry ? '&retry=true' : ''}`).then((state) => {
      if (state.status === 'completed' && !state.route && routes.has(state.key)) state.route = routes.get(state.key);
      show(state);
    }, (error) => {
      if (token === renderToken) body.replaceChildren(element('div', 'scoring-empty', error.message || 'The Route Comparison could not be opened.'));
    });
  }

  async function render(section, ctx) {
    const token = ++renderToken;
    window.clearTimeout(pollTimer);
    if (!ctx.savedScoringId) {
      section.append(element('div', 'scoring-empty', 'Save the scoring to compare the routes of its campaigns.'));
      return;
    }
    const body = element('div', 'scoring-route-body');
    let offered = options.get(ctx.savedScoringId);
    if (!offered) {
      section.append(body);
      body.append(element('div', 'scoring-empty', 'Loading the Route Comparison…'));
      try {
        offered = await ctx.requestJson(`${baseOf(ctx)}/options`);
      } catch (error) {
        if (token === renderToken) body.replaceChildren(element('div', 'scoring-empty', error.message || 'The Route Comparison could not be opened.'));
        return;
      }
      if (token !== renderToken) return;
      options.set(ctx.savedScoringId, offered);
    }
    const open = (selection) => {
      rememberSelection(ctx.savedScoringId, selection);
      renderToken += 1;
      const current = renderToken;
      window.clearTimeout(pollTimer);
      const bar = controlsBar(offered, selection, ctx, open);
      section.querySelector('.scoring-loss-controls')?.remove();
      body.remove();
      section.append(bar, body);
      // The list of several values of the app for the Region filter (not the browser's).
      const enhance = () => { if (typeof window.setupCustomMultiSelects === 'function') window.setupCustomMultiSelects(); };
      enhance();
      // When the comparison brings other Regions, the bar is drawn again with them.
      const onRegions = () => {
        if (current !== renderToken) return;
        const next = controlsBar(offered, selection, ctx, open);
        section.querySelector('.scoring-loss-controls')?.replaceWith(next);
        enhance();
      };
      if (!selection.campaign_a || !selection.campaign_b || selection.campaign_a === selection.campaign_b) {
        body.replaceChildren(element('div', 'scoring-empty', 'Choose two different campaigns to compare their routes.'));
        return;
      }
      // (With other options of step 7 the comparison is another one.)
      const known = drawn.get(`${ctx.savedScoringId}:${ctx.routeOptions || ''}?${queryOf(selection)}`);
      if (known) {
        drawRoute(body, known, ctx, onRegions);
        return;
      }
      body.replaceChildren(element('div', 'scoring-empty', 'Looking for this comparison…'));
      load(body, selection, ctx, current, false, onRegions);
    };
    const first = selectionOf(ctx.savedScoringId, offered);
    // (The cell size of the settings of the page, when it has one.)
    if (ctx.cell && offered.cell_choices.includes(Number(ctx.cell))) first.cell = Number(ctx.cell);
    open(first);
  }

  // The comparison chosen for a Saved Scoring, as the exports send it ([NR Mode, campaign A, campaign B, service, cell size,
  // the Regions shown joined by |, 'exclude' when they are the Regions left out]).
  const exportSelection = (id) => {
    const stored = id ? storedSelection(id) : null;
    const regions = Array.isArray(stored?.regions) ? stored.regions : [];
    return stored && stored.campaign_a && stored.campaign_b
      ? [stored.nr_mode, stored.campaign_a, stored.campaign_b, stored.service || 'all', String(stored.cell || 250),
        regions.join('|'), regions.length && stored.region_exclude ? 'exclude' : ''].map(String) : null;
  };

  // Whether the maps show the numbers of the new stretches, as the exports draw them.
  const numbersShown = () => { try { return window.localStorage.getItem(LABELS_KEY) === '1'; } catch (_error) { return false; } };

  const callsShown = () => { try { return window.localStorage.getItem(CALLS_KEY) !== '0'; } catch (_error) { return true; } };

  window.ScoringRouteComparison = {render, selection: exportSelection, numbersShown, callsShown};
})();
