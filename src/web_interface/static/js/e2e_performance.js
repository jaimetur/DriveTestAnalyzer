(() => {
  'use strict';
  const $ = key => document.getElementById('ep-' + key);
  const config = JSON.parse($('config').textContent);
  const filters = new Map();
  const status = text => { $('status').textContent = text; };
  const error = e => status(e.message);
  const fmt = n => typeof n === 'number' ? n.toLocaleString('en', {maximumFractionDigits: 4}) : n ?? '—';
  let applied, busy = false;

  function add(parent, tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    parent.append(node);
    return node;
  }
  function table(parent, headers, rows) {
    const t = add(add(parent, 'div', '', 'table-wrap'), 'table', '', 'e2e-table');
    const head = t.createTHead().insertRow();
    headers.forEach(h => add(head, 'th', h));
    const body = t.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      row.forEach(value => {
        const td = tr.insertCell();
        if (value instanceof Node) td.append(value);
        else td.textContent = fmt(value);
      });
    }
  }
  async function request(url, body, method = 'POST') {
    const response = await fetch(url, body ? {method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {});
    if (!response.ok) {
      const problem = await response.json().catch(() => ({}));
      throw new Error(typeof problem.detail === 'string' ? problem.detail : 'Request failed (' + response.status + ').');
    }
    return url.endsWith('/csv') ? response.blob() : response.json();
  }
  const api = (action, data) => request('/api/e2e-analysis/performance/' + action, data);
  function download(blob, file) {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = file;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  }
  function selection() {
    return {filters:Object.fromEntries([...filters].map(([key, select]) =>
      [key, Array.from(select.selectedOptions, opt => opt.value)])),
      view:$('view').value, by_operator:$('pair').value === 'pair', split:$('split').value, population:$('population').value,
      start:$('start').value || null, end:$('end').value || null, sinr:$('sinr').value || null,
      search:$('search').value.trim(), page:0};
  }
  function detail(row) {
    const panel = $('test');
    panel.replaceChildren();
    add(panel, 'h3', row.Test_Name || 'CDR test');
    if (row.JOIN_ID != null) {
      for (const [tab, title] of [['smart-orchestrator','Radio timeline'],['tma-logs','Core events']]) {
        const link = add(panel, 'a', title + ' ↗');
        link.target = '_blank';
        link.rel = 'noopener';
        link.href = '/e2e-analysis?' + new URLSearchParams({tab, test:row.JOIN_ID,
          operator:row.Operator || '', campaign:row.Campaign || ''});
      }
    }
    if (row.radio) {
      add(panel,'h4','Radio · '+row.radio.seconds+' seconds · '+fmt(row.radio.mean_mbps)+' Mbps mean');
      const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
      svg.setAttribute('viewBox','0 0 900 220');
      svg.classList.add('e2e-series');
      for (const [name,d] of Object.entries(row.radio.paths)) {
        const path = document.createElementNS(svg.namespaceURI,'path');
        path.setAttribute('d',d);
        path.classList.add('e2e-series-'+name);
        svg.append(path);
      }
      panel.append(svg);
      add(panel,'p','Total · LTE (blue) · NR (orange) · LTE RSRP (dashed). Peak '+fmt(row.radio.max_mbps)+' Mbps.');
    }
    if (row.core) {
      add(panel,'h4','Core · '+row.core.in_test+' events during test · '+row.core.failed+' failed');
      table(panel,['Time','Source','Event','Result','Cause','Node'],row.core.events.filter(e => e.in_test)
        .map(e => [e.time,e.source,e.event,e.result,e.cause,e.node]));
    }
    delete row.radio;
    delete row.core;
    table(panel, ['Field','Value'], Object.entries(row).filter(([,v]) => v != null)
      .map(([k,v]) => [config.labels[k] || config.dimensions[k] || k, v]));
    $('detail').showModal();
  }
  function renderChart(chart, colors) {
    const card = add($('charts'), 'article', '', 'panel');
    const scatter = chart.keys.length === 2;
    const label = [...chart.keys].reverse().map(k => config.labels[k]).join(' vs ');
    const title = add(card, 'label');
    const check = add(title, 'input');
    check.type = 'checkbox';
    check.value = chart.index;
    check.checked = !!chart.series.length;
    check.disabled = !check.checked;
    add(title, 'strong', label);
    const sources = [...new Set(chart.keys.map(k => /^(ETNA|TWAMP|TMA)_/.exec(k)?.[1] || 'CDR'))].join(' · ');
    add(card, 'p', sources + ' · ' + (scatter ? 'Scatter' : 'Cumulative distribution'), 'eyebrow');
    if (!chart.series.length) {
      card.classList.add('ep-missing');
      add(card, 'p', 'No matching measurements. Required fields: ' + chart.keys.join(', '), 'form-note');
      return;
    }
    const log = (action, state={}) => api(action, {...applied, charts:[chart.index], ...state}).catch(error);
    const legend = add(card, 'div', '', 'ep-legend');
    const plot = add(card, 'div');
    const readout = add(card, 'p', scatter ? 'Select a point to inspect its test.' : 'Hover to read the curve.', 'form-note');
    const hidden = new Set();
    function draw() {
      plot.replaceChildren();
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox','0 0 560 320');
      svg.setAttribute('aria-label', label);
      plot.append(svg);
      function shape(type, attrs, text) {
        const el = document.createElementNS(svg.namespaceURI, type);
        Object.entries(attrs).forEach(([k,v]) => el.setAttribute(k, v));
        if (text != null) el.textContent = text;
        svg.append(el);
        return el;
      }
      const text = (x,y,t,anchor='middle') => shape('text',{x,y,fill:'#40576c','font-size':12,
        'font-family':'Arial','text-anchor':anchor},t);
      const series = chart.series.filter(s => !hidden.has(s.label));
      if (!series.length) return;
      const points = series.flatMap(s => s.points);
      function bounds(index) {
        let low = Infinity, high = -Infinity;
        for (const p of points) { low = Math.min(low,p[index]); high = Math.max(high,p[index]); }
        return low === high ? [low-1,high+1] : [low,high];
      }
      const [a,b] = bounds(0), [c,d] = scatter ? bounds(1) : [0,1];
      const X = v => 74 + 448 * (v-a)/(b-a), Y = v => 266 - 224 * (v-c)/(d-c);
      for (let i=0; i<=5; i++) {
        const y = 266 - i*44.8;
        shape('line',{x1:74,x2:522,y1:y,y2:y,stroke:'#dce4ec'});
        text(66,y+4,scatter ? fmt(+(c+i*(d-c)/5).toPrecision(4)) : i*20+'%','end');
        text(74+i*89.6,286,fmt(+(a+i*(b-a)/5).toPrecision(4)));
      }
      text(298,310,config.labels[chart.keys[0]]);
      text(74,23,scatter ? config.labels[chart.keys[1]] : 'Cumulative share','start');
      const positions = [];
      for (const s of series) {
        const color = colors.get(s.label);
        const path = [];
        for (const [x,y,index] of s.points) {
          const px = X(x), py = Y(y);
          positions.push({px,py,x,y,index,name:s.label});
          if (scatter) path.push('M'+px+','+py+'h0.1');
          else path.push((path.length ? 'L' : 'M')+px+','+py);
        }
        shape('path',{d:path.join(' '),fill:'none',stroke:color,opacity:scatter ? .6 : 1,
          'stroke-width':scatter ? 5 : 2.3,'stroke-linecap':'round'});
      }
      const marker = shape('circle',{r:5,fill:'#142c42',stroke:'white',visibility:'hidden'});
      function closest(e) {
        const p = new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
        let best, distance = 400;
        for (const v of positions) {
          const delta = (p.x-v.px)**2+(p.y-v.py)**2;
          if (delta < distance) { best = v; distance = delta; }
        }
        marker.setAttribute('visibility',best ? 'visible':'hidden');
        if (best) {
          marker.setAttribute('cx',best.px);
          marker.setAttribute('cy',best.py);
          readout.textContent = best.name+' · '+fmt(best.x)+' / '+(scatter ? fmt(best.y) : fmt(best.y*100)+'%');
        }
        return best;
      }
      svg.onpointermove = closest;
      if (scatter) svg.onclick = e => {
        const point = closest(e);
        if (point) api('detail',{...applied,page:point.index}).then(detail).catch(error);
      };
    }
    for (const s of chart.series) {
      const toggle = add(legend,'button',s.label + ' · ' + fmt(s.n));
      toggle.style.borderBottom = '4px solid ' + colors.get(s.label);
      toggle.setAttribute('aria-pressed','true');
      toggle.onclick = () => {
        if (hidden.has(s.label)) hidden.delete(s.label); else hidden.add(s.label);
        toggle.setAttribute('aria-pressed',String(!hidden.has(s.label)));
        draw();
        log('series', {series:s.label,visible:!hidden.has(s.label)});
      };
    }
    draw();
    const details = add(card,'details');
    add(details,'summary',scatter ? 'Spearman correlation' : 'Percentiles');
    table(details,scatter ? ['Series','N','ρ'] : ['Series','N','P5','P10','P25','P50','P75','P90','P95'],
      chart.series.map(s => [s.label,s.n,...(scatter ? [s.rho] : s.percentiles)]));
    if (chart.series.some(s => s.points.length < s.n))
      add(card,'p','Plot sampled for display. Statistics use all valid observations.','form-note');
    if (chart.series.some(s => s.n < 30)) add(card,'p','Small sample · fewer than 30 tests in a series.','form-note');
    const footer = add(card,'footer');
    add(footer,'button','Expand / restore','secondary').onclick = () => { card.classList.toggle('wide'); log('expand'); };
    add(footer,'button','Export SVG','secondary').onclick = () => {
      const svg = plot.firstChild.cloneNode(true);
      svg.querySelector('circle')?.remove();
      const visible = chart.series.filter(s => !hidden.has(s.label));
      svg.setAttribute('viewBox','0 0 560 '+(340+visible.length*18));
      visible.forEach((s,i) => {
        const t = document.createElementNS(svg.namespaceURI,'text');
        t.setAttribute('x',74); t.setAttribute('y',338+18*i); t.setAttribute('fill',colors.get(s.label));
        t.textContent = s.label + ' · n=' + s.n;
        svg.append(t);
      });
      download(new Blob([new XMLSerializer().serializeToString(svg)],{type:'image/svg+xml'}),chart.keys.join('-')+'.svg');
      log('chart');
    };
  }
  function showSelection(next) {
    const link = document.querySelector('.e2-sources');
    const url = new URL(link.href);
    $('active').replaceChildren();
    for (const [key, values] of Object.entries(next.filters)) {
      if (key === 'Campaign' || key === 'Operator') {
        url.searchParams.delete(key.toLowerCase());
        for (const value of values) url.searchParams.append(key.toLowerCase(), value);
      }
      if (!values.length) continue;
      const summary = values.length > 2 ? values.length + ' selected' : values.join(', ');
      const chip = add($('active'),'button',config.dimensions[key]+' · '+summary+'  ×');
      chip.type = 'button';
      chip.title = 'Clear '+config.dimensions[key]+' · '+values.join(', ');
      chip.onclick = () => {
        if (busy) return;
        const field = filters.get(key);
        field.selectedIndex = -1;
        field.dispatchEvent(new Event('change', {bubbles:true}));
        refresh(selection());
      };
    }
    link.href = url.href;
  }
  async function refresh(next) {
    if (busy) return;
    busy = true;
    $('apply').disabled = true;
    status('Calculating distributions…');
    try {
      const result = await api('view',next);
      const same = applied && next.page !== applied.page && next.filters === applied.filters;
      applied = {...next,fingerprint:result.fingerprint};
      showSelection(next);
      $('results').hidden = false;
      $('counts').replaceChildren();
      for (const [label,n] of Object.entries(result.counts)) {
        const item = add($('counts'),'div');
        add(item,'strong',fmt(n));
        add(item,'span',label + (label === 'CDR' ? ' tests' : ' · '+fmt(result.counts.CDR ? Math.round(1000*n/result.counts.CDR)/10 : 0)+'%'));
      }
      if (!same) {
        $('charts').replaceChildren();
        const colors = new Map();
        const palette = ['#006b70','#bf4630','#3458ba','#9557a0','#ae7400','#32823e'];
        const names = [...new Set(result.charts.flatMap(c => c.series.map(s => s.label)))].sort();
        names.forEach((v,i) => {
          const mapped = next.split === 'Operator' && config.colors[v];
          colors.set(v,/^#[0-9a-f]{6}$/i.test(mapped) ? mapped : palette[i] || 'hsl('+(i*137.5%360)+' 65% 38%)');
        });
        result.charts.forEach(chart => renderChart(chart,colors));
      }
      $('rows').replaceChildren();
      table($('rows'),['JOIN_ID','Campaign','Operator','Mode','City','Test','PCG','Mbps','Seconds'],
        result.rows.map((row,index) => {
          const button = document.createElement('button');
          button.textContent = row.JOIN_ID || 'Inspect';
          button.onclick = () => api('detail',{...applied,page:next.page*50+index}).then(detail).catch(error);
          return [button,row.Campaign,row.Operator,row['NR Mode'],row.city,row.Test_Name,row.TMA_PCG_ME,row.Mean_Data_Rate,row.Transfer_Duration];
        }));
      $('prev').disabled = !next.page;
      $('next').disabled = (next.page+1)*50 >= result.count;
      $('page').textContent = (next.page+1)+' / '+Math.max(1,Math.ceil(result.count/50));
      status(next.view+' · '+fmt(result.count)+' selected tests · grouped by '+config.dimensions[next.split]);
    } catch (e) { error(e); $('results').hidden = true; }
    finally { busy = false; $('apply').disabled = false; }
  }
  async function save(generate) {
    $('save').disabled = $('export').disabled = true;
    $('saved').textContent = 'Preparing slides…';
    try {
      const report = $('report').value;
      const name = $('name').value.trim() || 'E2E - '+(report === config.reports[0] ? applied.view : report)+' '+new Date().toISOString().slice(0,19);
      const charts = Array.from($('charts').querySelectorAll('input:checked'), el => Number(el.value));
      const definition = await api('design',{...applied,charts,report,name});
      const id = 'e2e-'+Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-');
      const path = '/api/ppt-designer/'+id;
      await request(path,definition,'PUT');
      const url = '/ppt-designer?e2e_design='+id;
      $('saved').replaceChildren();
      add($('saved'),'a','Open '+name).href = url;
      if (!generate) { location.assign(url); return; }
      const job = await request(path+'/export-ppt',{auto_comments:'empty',auto_comments_engine:'rules'});
      add($('saved'),'span','PPT job #'+job.job_id+' queued. Follow it in PPT Designer.');
    } catch (e) { add($('saved'),'p',e.message); }
    finally { $('save').disabled = $('export').disabled = false; }
  }
  $('save').onclick = () => save(false);
  $('export').onclick = () => save(true);
  $('csv').onclick = () => api('csv',applied).then(blob => download(blob,'E2E-tests.csv')).catch(error);
  $('prev').onclick = () => refresh({...applied,page:applied.page-1});
  $('next').onclick = () => refresh({...applied,page:applied.page+1});
  $('city-drive').onclick = () => {
    const choices = {city:config.cities, G_Level_1:['Drive'], G_Level_2:['City']};
    const selected = new Map();
    for (const [field,values] of Object.entries(choices)) {
      const wanted = values.map(v => v.toLowerCase());
      const options = Array.from(filters.get(field)?.options || []);
      const matches = options.filter(opt => wanted.includes(opt.value.toLowerCase()));
      if (!matches.length) {
        status('No matching '+config.dimensions[field]+' values. Check the workspace Main Cities and CDR geography.');
        return;
      }
      selected.set(field,matches);
    }
    for (const [field,matches] of selected) {
      const select = filters.get(field);
      for (const opt of select.options) opt.selected = matches.includes(opt);
      select.dispatchEvent(new Event('change', {bubbles:true}));
    }
    refresh(selection());
  };
  $('http').onclick = () => {
    const wanted = config.tests.map(value => value.toLowerCase());
    const tests = filters.get('Test_Name');
    if (!tests || !Array.from(tests.options).some(opt => wanted.includes(opt.value.toLowerCase()))) {
      status('No quarterly HTTP tests available.');
      return;
    }
    for (const opt of tests.options) opt.selected = wanted.includes(opt.value.toLowerCase());
    tests.dispatchEvent(new Event('change', {bubbles:true}));
    refresh(selection());
  };
  $('view').onchange = () => {
    $('pair').value = $('view').value === 'Campaign Comparison' ? 'pair' : 'single';
    $('split').value = ({'Campaign Comparison':'Campaign','Core Network':'TMA_PCG_ME'})[$('view').value] || 'Operator';
  };
  $('form').onsubmit = e => { e.preventDefault(); refresh(selection()); };
  $('form').onchange = () => { if (applied) status('Filters changed. Apply to update charts and exports.'); };
  request('/api/e2e-analysis/options').then(options => {
    const defaults = {Campaign:config.campaigns,Operator:config.operators,
      Test_Name:[config.tests[0]],Test_Result:['Completed']};
    for (const [key,label] of Object.entries(config.dimensions)) {
      const primary = ['Campaign','Operator','city','Test_Name','NR Mode'].includes(key);
      const field = add($(primary ? 'primary':'extra'),'label',label);
      const select = add(field,'select');
      select.dataset.multiselectEmptyLabel = options[key].length ? 'All values' : 'Unavailable';
      select.setAttribute('aria-label','Select '+label+' values');
      select.multiple = true;
      select.size = 1;
      select.disabled = !options[key].length;
      if (select.disabled) select.add(new Option('Unavailable',''));
      for (const value of options[key]) select.add(new Option(value,value,false,defaults[key]?.includes(value)));
      filters.set(key,select);
    }
    setupCustomMultiSelects();
    $('reset').onclick = () => {
      if (busy) return;
      for (const field of filters.values()) {
        field.selectedIndex = -1;
        field.dispatchEvent(new Event('change', {bubbles:true}));
      }
      for (const key of ['start','end','sinr','search']) $(key).value = '';
      $('population').value = 'All';
      refresh(selection());
    };
    refresh(selection());
  }).catch(error);
})();
