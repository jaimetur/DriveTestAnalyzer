(() => {
  'use strict';
  const $ = key => document.getElementById('ep-' + key);
  const config = JSON.parse($('config').textContent);
  const filters = new Map();
  $('toggle').onclick = () => {
    $('controls').hidden = !$('controls').hidden;
    $('toggle').setAttribute('aria-expanded',String(!$('controls').hidden));
  };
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
      start:$('start').value || null, end:$('end').value || null, sinr:$('sinr').value || null, handovers:$('handovers').value || null,
      search:$('view').value === 'Test Explorer' ? $('search').value.trim() : '', order:$('order').value, page:0};
  }
  function detail(row) {
    const panel = $('test');
    panel.replaceChildren();
    add(panel, 'h3', row.Test_Name || 'CDR test');
    add(panel,'p',[row.Operator,row.Campaign,row.city,row['NR Mode']].filter(Boolean).join(' · '));
    const facts = add(panel,'div','','ep-facts');
    for (const [title,value] of [['Throughput (Mbps)',row.Mean_Data_Rate],['Duration (s)',row.Transfer_Duration],['Packet gateway',row.TMA_PCG_ME]]) {
      const item = add(facts,'div');
      add(item,'small',title);
      add(item,'strong',fmt(value));
    }
    if (row.JOIN_ID != null) {
      for (const [tab, title] of [['smart-orchestrator','Radio timeline'],['tma-logs','Core events']]) {
        const link = add(panel, 'a', title + ' ↗');
        link.target = '_blank';
        link.rel = 'noopener';
        link.href = '/e2e-analysis?' + new URLSearchParams({tab, test:row.JOIN_ID,
          nr_mode:row['NR Mode'] || '', operator:row.Operator || '', campaign:row.Campaign || ''});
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
    const sections = new Map();
    for (const [key,value] of Object.entries(row)) {
      if (value == null) continue;
      const name = key.startsWith('TMA_') ? 'Core network' : /^(LTE|NR)_/.test(key) ? 'Radio' :
        /^(ETNA|TWAMP)_/.test(key) ? 'Transport and TCP' : 'Test information';
      if (!sections.has(name)) sections.set(name,[]);
      sections.get(name).push([config.labels[key] || config.dimensions[key] || key,value]);
    }
    for (const [name,items] of sections) {
      const section = add(panel,'details');
      section.open = name === 'Test information';
      add(section,'summary',name+' · '+items.length);
      table(section,['Field','Value'],items);
    }
    $('detail').showModal();
  }
  function includeControl(parent, chart, caption) {
    const title = add(parent, 'label');
    const check = add(title, 'input');
    check.type = 'checkbox';
    check.value = chart.index;
    check.checked = !!chart.series.length;
    check.disabled = !check.checked;
    add(title, 'small', caption);
  }

  // The Designer rank determines emphasis, independent of the SVG viewport size.
  const curveWidth = series => [1.8, 1, 1.35, 1.7, 2.2][series.width || 0];

  function sampleControl(parent, chart) {
    add(parent,'button','View samples','secondary ep-samples').onclick = async () => {
      const query = {...applied, sample_chart:chart.index};
      const dialog = $('detail'), panel = $('test');
      dialog.showModal();
      async function page(index) {
        panel.replaceChildren();
        add(panel,'p','Loading chart samples…');
        try {
          const result = await api('samples',{...query,page:index});
          if (!dialog.open) return;
          panel.replaceChildren();
          add(panel,'h3',fmt(result.count)+' valid tests · page '+(index+1));
          const prev = add(panel,'button','Previous','secondary');
          prev.disabled = !index;
          prev.onclick = () => page(index-1);
          const next = add(panel,'button','Next','secondary');
          next.disabled = (index+1)*50 >= result.count;
          next.onclick = () => page(index+1);
          add(panel,'button','Download all valid tests').onclick = () => api('csv',query)
            .then(blob => download(blob,chart.keys.join('-')+'.csv')).catch(e => add(panel,'p',e.message));
          const keys = [...new Set(['Operator','Campaign',query.split,'city','JOIN_ID',...chart.keys])];
          table(panel,[...keys.map(k => config.labels[k] || config.dimensions[k] || k),'Test'],result.rows.map((row,i) => {
            const open = document.createElement('button');
            open.textContent = 'Inspect';
            open.onclick = () => api('detail',{...query,page:index*50+i}).then(detail).catch(e => add(panel,'p',e.message));
            return [...keys.map(k => row[k]),open];
          }));
        } catch(e) { panel.textContent = e.message; }
      }
      await page(0);
    };
  }

  function analysis(parent,result,next,charts) {
    const section = title => {
      const node = add(parent,'details');
      add(node,'summary',title);
      return node;
    };
    const catalogue = section('KPI catalogue · '+fmt(result.operators)+' operators');
    add(catalogue,'p','Valid tests have finite measurements for the selected KPI. Scatter plots require both values. Units follow the source unless stated. Higher and lower indicate the preferred direction.','form-note');
    table(catalogue,['Metric','Source','Preferred','Field or formula','Valid tests'],result.catalogue || []);
    if (next.view === 'E2E Overview') {
      const ref = section('Quarterly overview · distributions and sample quality');
      ref.open = true;
      table(ref,['Metric','Valid tests','Missing','Distribution'],Object.entries(result.reference || {}).map(([key,owner]) => {
        const n = result.catalogue.find(row => row[0] === config.labels[key])?.[4] || 0;
        const open = document.createElement('button');
        open.textContent = n ? owner : 'Unavailable';
        open.disabled = !n || !owner;
        open.onclick = () => choose(owner,{...next,page:0,focus:key});
        return [config.labels[key],n,result.count-n,open];
      }));
    }
    const notes = [];
    for (const chart of charts) {
      const field = chart.keys[0], lines = chart.series;
      if (chart.kind === 'scatter') {
        const ranked = lines.filter(l => l.rho != null).sort((a,b) => Math.abs(b.rho)-Math.abs(a.rho));
        const top = ranked[0];
        if (top) notes.push([...chart.keys.map(k => config.labels[k]).reverse()].join(' vs ')+' · '+top.label+' · Spearman ρ '+top.rho+' · n='+fmt(top.n)+(top.n < 30 ? ' · small sample' : ''));
        continue;
      }
      for (const l of lines) if (l.above20 != null) notes.push(l.label+' · NR SINR > 20 dB in '+l.above20+'% of '+fmt(l.n)+' tests');
      if (!['Operator','Campaign','TMA_PCG_ME'].includes(next.split)) continue;
      const families = new Map();
      for (const l of lines) {
        const group = next.by_operator ? l.operator : '';
        if (!families.has(group)) families.set(group,[]);
        families.get(group).push(l);
      }
      for (const family of families.values()) {
        if (family.length < 2) continue;
        const trend = next.split === 'Campaign';
        if (trend && family.some(l => l.period < 0)) continue;
        family.sort((a,b) => trend ? b.period-a.period : b.percentiles[3]-a.percentiles[3]);
        const a = family[0], b = trend ? family[1] : family.at(-1);
        const delta = [1,3,5].map(i => {
          const value = a.percentiles[i]-b.percentiles[i];
          return ['P10','P50','P90'][(i-1)/2]+' '+(value>0?'+':'')+fmt(value);
        });
        const preference = result.catalogue?.find(row => row[0] === config.labels[field])?.[2];
        const losses = [0,1,3,5,6].map(i => ({p:[5,10,25,50,75,90,95][i],
          loss:(a.percentiles[i]-b.percentiles[i])*(preference === 'Higher' ? -1 : 1)}));
        const worst = losses.sort((x,y) => y.loss-x.loss)[0];
        const flag = trend && preference && preference !== 'Context' && worst.loss > 0
          ? ' · largest adverse change at P'+worst.p+' ('+fmt(worst.loss)+')' : '';
        notes.push(config.labels[field]+' · '+a.label+' (n='+fmt(a.n)+') minus '+b.label+' (n='+fmt(b.n)+') · '+delta.join(' / ')+flag+(Math.min(a.n,b.n)<30?' · small sample':''));
      }
    }
    if (notes.length) {
      const list = section('Measured differences and correlations');
      add(list,'p','Latest versus previous campaign, or highest versus lowest median. Correlations show the strongest absolute value per pair. Associations do not establish causes.','form-note');
      for (const note of notes) add(list,'p',note);
    }
    const stats = ['Tests','With rate','P50 Mbps','SINR > 20','P50 Mbps > 20 dB','With RTT > 20 dB SINR','P50 TCP user RTT (ms) > 20 dB SINR'];
    for (const [key,title,fields] of [
      ['peers','Selected PCGs vs other PCGs of the same operator',['Group']],
      ['gateways','Performance by PCG',['PCG']],
      ['cities','Geographic distribution by PCG',['PCG','City']],
      ['matched','Comparable radio conditions · NR SINR in 5 dB bands',['Campaign','City','RAT','Mode','Band start (dB)','LTE carriers','NR carriers','Group']]
    ]) {
      const rows = result.pcg?.[key];
      if (!rows) continue;
      const box = section(title);
      box.open = key === 'peers';
      if (!rows.length) { add(box,'p','No comparable groups with these measurements.'); continue; }
      add(box,'p','Amber rows have fewer than 30 tests. Missing carrier counts are unknown. Strong signal uses NR PCell SINR above 20 dB.','form-note');
      if (key === 'gateways') {
        const sets = new Map();
        for (const row of rows.filter(r => r[4] > 0)) {
          const label = row.slice(0,2).join(' · ');
          if (!sets.has(label)) sets.set(label,[]);
          sets.get(label).push(row);
        }
        for (const [label,group] of sets) {
          if (group.length < 2) continue;
          const low = Math.min(...group.map(r => r[5]));
          const names = group.filter(r => r[5] === low).map(r => r[2]+' (n='+fmt(r[4])+(r[4]<30?', small sample':'')+')');
          add(box,'p',label+' · lowest median throughput '+fmt(low)+' Mbps · '+names.join(', '));
        }
      }
      const area = add(box,'div');
      let offset = 0;
      const more = add(box,'button','Show more');
      function drawRows() {
        table(area,['Operator','Test',...fields,...stats],rows.slice(offset,offset+50));
        for (const [i,row] of Array.from(area.lastChild.querySelectorAll('tbody tr')).entries())
          row.classList.toggle('ep-warning',rows[offset+i].at(-7)<30);
        offset += 50;
        more.hidden = offset >= rows.length;
      }
      more.onclick = drawRows;
      drawRows();
    }
  }

  function renderChart(chart, colors, sharedPoints = null, parent = $('charts')) {
    const scatter = chart.keys.length === 2;
    const label = [...chart.keys].reverse().map(k => config.labels[k]).join(' vs ');
    const sources = [...new Set(chart.keys.map(k => /^(ETNA|TWAMP|TMA)_/.exec(k)?.[1] || 'CDR'))].join(' · ');
    if (scatter && chart.series.length > 1) {
      const group = add(parent,'article','','panel ep-scatter-group');
      const heading = add(group,'div','','ep-scatter-heading');
      add(heading,'h4',label);
      sampleControl(group,chart);
      includeControl(heading,chart,'Include all groups in PPT');
      add(group,'p',sources+' · Scatter · '+chart.series.length+' groups','eyebrow');
      const grid = add(group,'div','','ep-scatter-grid');
      const points = chart.series.flatMap(s => s.points);
      for (const series of chart.series)
        renderChart({...chart, operator:series.label, series:[series]}, colors, points, grid);
      return;
    }
    const card = sharedPoints ? add(parent,'section','','ep-scatter-cell') : add(parent,'article','','panel');
    if (!sharedPoints) {
      includeControl(card, chart, 'Include in PPT');
      add(card, 'h4', label);
      card.dataset.metric = chart.keys[0];
      sampleControl(card,chart);
    }
    if (chart.kind === 'percentiles') {
      add(card,'p',sources+' · Campaign percentiles','eyebrow');
      table(card,['Series','Tests','P10','Median','P90'],chart.series.map(s =>
        [s.label,s.n,s.percentiles[1],s.percentiles[3],s.percentiles[5]]));
      return;
    }
    if (chart.kind === 'median') {
      const info = add(card,'details','','ep-percentiles');
      add(info,'summary','Percentiles');
      table(info,['Series','P5','P10','P50','P90','P95'],chart.series.map(l => [l.label,...[0,1,3,5,6].map(i => l.percentiles[i])]));
      add(card,'p',sources+' · Median','eyebrow');
      const summary = add(card,'div','','ep-breakdown');
      const maximum = Math.max(...chart.series.map(s => Math.abs(s.percentiles[3]))) || 1;
      for (const s of chart.series) {
        const line = add(summary,'div');
        add(line,'span',s.label);
        const bar = add(line,'i');
        bar.style.width = 100*Math.abs(s.percentiles[3])/maximum+'%';
        bar.style.background = colors.get(s.label);
        add(line,'b',fmt(s.percentiles[3]));
        add(line,'small',fmt(s.n)+' tests');
      }
      return;
    }
    if (!sharedPoints) add(card, 'p', sources + ' · ' + (scatter ? 'Scatter' : 'Cumulative distribution'), 'eyebrow');
    if (!chart.series.length) {
      card.classList.add('ep-missing');
      add(card, 'p', 'No matching measurements. Required fields: ' + chart.keys.join(', '), 'form-note');
      return;
    }
    const log = (action, state={}) => api(action, {...applied, charts:[chart.index], ...state}).catch(error);
    const legend = add(card, 'div', '', 'ep-legend');
    const plot = add(card, 'div');
    const readout = add(card, 'p', scatter ? 'Select a point to inspect its test.' : 'Hover to read the curve.', 'form-note');
    let inspection, dialog;
    const hidden = new Set();
    function draw() {
      plot.replaceChildren();
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox','0 0 560 320');
      svg.setAttribute('aria-label', chart.operator ? chart.operator+' · '+label : label);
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
      const points = sharedPoints || series.flatMap(s => s.points);
      function bounds(index) {
        let low = Infinity, high = -Infinity;
        for (const p of points) { low = Math.min(low,p[index]); high = Math.max(high,p[index]); }
        return low === high ? [low-1,high+1] : [low,high];
      }
      const [a,b] = chart.domain || bounds(0), [c,d] = scatter ? bounds(1) : [0,1];
      const X = v => 74 + 448 * (v-a)/(b-a), Y = v => 266 - 224 * (v-c)/(d-c);
      for (let i=0; i<=5; i++) {
        const y = 266 - i*44.8;
        shape('line',{x1:74,x2:522,y1:y,y2:y,stroke:'#dce4ec'});
        text(66,y+4,scatter ? fmt(+(c+i*(d-c)/5).toPrecision(4)) : i*20+'%','end');
        const tick = +(a+i*(b-a)/5).toPrecision(4);
        const shown = fmt(tick);
        text(74+i*89.6,286,shown.length > 10 || (tick && +shown === 0) ? tick.toExponential(2) : shown);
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
          'stroke-width':scatter ? 5 : curveWidth(s),'stroke-linecap':'round',
          'vector-effect':scatter ? 'none' : 'non-scaling-stroke'});
      }
      const marker = shape('circle',{r:5,fill:'none',stroke:'white','pointer-events':'none',visibility:'hidden'});
      function closest(e) {
        const p = new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse());
        let best, distance = 400;
        for (const v of positions) {
          const delta = (p.x-v.px)**2+(p.y-v.py)**2;
          if (delta < distance) { best = v; distance = delta; }
        }
        marker.setAttribute('visibility',best ? 'visible':'hidden');
        if (best) {
          marker.setAttribute('fill',colors.get(best.name));
          marker.setAttribute('cx',best.px);
          marker.setAttribute('cy',best.py);
          readout.textContent = best.name+' · '+fmt(best.x)+' / '+(scatter ? fmt(best.y) : fmt(best.y*100)+'%');
        }
        return best;
      }
      svg.onpointermove = closest;
      if (scatter) svg.onclick = e => {
        const point = closest(e);
        clearTimeout(inspection);
        if (point && e.detail < 2) inspection = setTimeout(() => {
          if (!svg.isConnected) return;
          dialog?.close();
          api('detail',{...applied,page:point.index}).then(detail).catch(error);
        }, 350);
      };
    }
    for (const s of chart.series) {
      const toggle = add(legend,'button',s.label + ' · ' + fmt(s.n));
      toggle.style.borderBottom = (scatter ? 4 : curveWidth(s))+'px solid ' + colors.get(s.label);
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
    if (scatter) {
      table(details,['Series','N','ρ'],chart.series.map(s => [s.label,s.n,s.rho]));
    } else {
      details.className = 'ep-percentiles';
      table(details,['Series','P5','P10','P50','P90','P95'],chart.series.map(s => {
        const name = document.createElement('span');
        name.textContent = s.label;
        add(name,'small','n = '+fmt(s.n));
        return [name,...[0,1,3,5,6].map(i => {
          const value = s.percentiles[i];
          const cell = document.createElement('span');
          cell.title = String(value);
          cell.textContent = value == null ? '—' : Number(value.toPrecision(4)).toString();
          return cell;
        })];
      }));
    }
    if (chart.trimmed) add(card,'p','Auto scale · Converged tail hidden. Percentiles include all observations.','form-note');
    if (chart.series.some(s => s.sampled ?? (s.points.length < s.n)))
      add(card,'p','Plot sampled for display. Statistics use all valid observations.','form-note');
    if (chart.series.some(s => s.n < 30)) add(card,'p','Small sample · fewer than 30 tests in a series.','form-note');
    const footer = add(card,'footer');
    const expand = add(footer,'button','Expand','secondary');
    expand.setAttribute('aria-haspopup','dialog');
    plot.className = 'ep-plot';
    plot.title = 'Double-click to expand';
    function toggleChart() {
      clearTimeout(inspection);
      if (dialog) return dialog.close();
      dialog = add(card,'dialog','','ep-zoom');
      const heading = add(dialog,'div','','ep-zoom-heading');
      const name = chart.operator ? chart.operator+' · '+label : label;
      dialog.setAttribute('aria-label',name);
      add(heading,'strong',name);
      add(heading,'button','Close ×','secondary').onclick = () => dialog.close();
      dialog.append(legend,plot,readout);
      plot.title = 'Double-click to close';
      dialog.onclose = () => {
        clearTimeout(inspection);
        details.before(legend,plot,readout);
        plot.title = 'Double-click to expand';
        dialog.remove();
        dialog = null;
        log('expand',{visible:false});
      };
      dialog.showModal();
      log('expand',{visible:true});
    }
    expand.onclick = plot.ondblclick = toggleChart;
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
      download(new Blob([new XMLSerializer().serializeToString(svg)],{type:'image/svg+xml'}),[...chart.keys,chart.operator].filter(Boolean).join('-')+'.svg');
      log('chart');
    };
  }
  function showSelection(next) {
    const link = document.querySelector('.e2-sources');
    const url = new URL(link.href);
    $('active').replaceChildren();
    for (const [key, values] of Object.entries(next.filters)) {
      if (['Campaign','Operator','NR Mode'].includes(key)) {
        const param = key === 'NR Mode' ? 'nr_mode' : key.toLowerCase();
        url.searchParams.delete(param);
        if (key === 'Campaign' && !values.length) url.searchParams.set(param,'');
        for (const value of values) url.searchParams.append(param, value);
      }
      if (!values.length) continue;
      const summary = values.length > 2 ? values.length + ' selected' : values.map(v => config.presets[v] || v).join(', ');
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
  const gallery = Array.from($('gallery').querySelectorAll('button'));
  const explorer = 'Test Explorer';
  function syncBreakdown() {
    const locked = $('split').value === 'Operator';
    $('breakdown-controls').disabled = locked;
    $('pair-hint').hidden = !locked;
    if (locked && $('pair').value !== 'single') {
      $('pair').value = 'single';
      $('pair').dispatchEvent(new Event('change'));
    }
  }
  $('split').addEventListener('change',syncBreakdown);
  syncBreakdown();
  function choose(view, saved = null) {
    if (busy) return;
    $('view').value = view;
    $('pair').value = saved ? (saved.by_operator ? 'pair' : 'single') : (view === 'Campaign Comparison' ? 'pair' : 'single');
    $('split').value = saved?.split || ({'Campaign Comparison':'Campaign','Core Network':'TMA_PCG_ME'})[view] || 'Operator';
    for (const key of ['split','pair']) $(key).dispatchEvent(new Event('change'));
    for (const card of gallery) card.setAttribute('aria-pressed',String(card.dataset.view === view));
    for (const field of ['split','pair']) $(field).parentElement.hidden = view === explorer;
    if (view === explorer && $('population').value === 'Common') $('population').value = 'All';
    $('population').querySelector('[value="Common"]').disabled = view === explorer;
    $('population').dispatchEvent(new Event('multiselect:options-updated'));
    refresh({...selection(),page:saved?.page || 0}).then(() => {
      if (saved?.focus) Array.from($('charts').querySelectorAll('[data-metric]')).find(el => el.dataset.metric === saved.focus)?.scrollIntoView();
    });
  }
  gallery.forEach(card => { card.onclick = () => choose(card.dataset.view); });
  $('explore').onclick = () => {
    choose(explorer);
    $('explorer').scrollIntoView({block:'nearest'});
  };
  $('find').onclick = $('order').onchange = () => refresh(selection());
  $('search').onkeydown = event => { if (event.key === 'Enter') refresh(selection()); };
  $('search').onsearch = () => refresh(selection());

  function showContext(result, next) {
    const card = gallery.find(el => el.dataset.view === next.view);
    const tests = next.view === explorer;
    $('results').style.setProperty('--tone',card.style.getPropertyValue('--tone'));
    $('heading').textContent = next.view+' · '+fmt(result.count)+' CDR tests'+
      (next.view === 'Core Network' ? ' · '+fmt(result.tma_count)+' with TMA measurements' : '');
    $('guide').textContent = card.dataset.guide;
    if (!tests) {
      const by = (next.by_operator && next.split !== 'Operator' ? 'Operator × ' : '') + config.dimensions[next.split];
      add($('guide'),'strong',' Grouped by '+by+'.');
    }
    $('explore').hidden = tests;
    $('explorer').hidden = !tests;
    $('ppt').hidden = tests;
    $('csv').disabled = $('ppt').disabled = !result.count;
    $('counts').replaceChildren();
    const descriptions = {TMA:'Core measurements or events',PCG:'Identified packet gateway',
      ETNA:'TCP measurements',TWAMP:'Active transport probes'};
    for (const [source,description] of Object.entries(descriptions)) {
      const n = result.counts[source] || 0;
      const item = add($('counts'),'div');
      add(item,'strong',source+' · '+description);
      add(item,'span',n ? fmt(n)+' of '+fmt(result.counts.CDR)+' tests' :
        (['ETNA','TWAMP'].includes(source) ? 'Integration pending' : 'No matches in this selection'));
      const bar = add(item,'progress');
      bar.max = result.counts.CDR || 1;
      bar.value = n;
    }
    const insight = $('insight');
    insight.replaceChildren();
    const charts = result.charts.filter(c => c.series.length);
    const unavailable = result.charts.filter(c => !c.series.length);
    $('missing').hidden = !unavailable.length || !result.count;
    $('missing').querySelector('summary').textContent = unavailable.length+' charts without measurements · View requirements';
    const list = $('missing').querySelector('div');
    list.replaceChildren();
    for (const chart of unavailable) {
      const name = [...chart.keys].reverse().map(k => config.labels[k]).join(' vs ');
      const fields = chart.keys.filter(k => !result.coverage?.[k]);
      const sources = [...new Set(fields.map(field => /^(ETNA|TWAMP|TMA)_/.exec(field)?.[1] || 'CDR'))];
      const message = sources.length ? 'Requires '+sources.join(' and ')+' measurements' : 'No tests with all required values';
      add(list,'p',name+' — '+message).title = fields.join(', ');
    }
    if (!result.count) {
      add(insight,'p','No tests match this selection. Clear a filter or choose All CDR tests.');
      return;
    }
    if (tests) return;
    analysis(insight,result,next,charts);
    if (next.view === 'Core Network' && charts.length && !result.counts.PCG)
      add(insight,'p','No matched PCG in this selection. Showing available measurements by '+config.dimensions[next.split]+'. Gateway comparisons require TMA reports.','ep-note');
    if (!charts.length) {
      $('ppt').hidden = true;
      add(insight,'p',next.view === 'Core Network' ?
        'No usable TMA measurements for these tests. Check TMA Logs in Data Sources & Statistics or change the campaign. Device measurements are in CDR Performance.' :
        next.view === 'TCP Performance' ? 'TCP analysis requires ETNA. Use CDR Performance for measured transfer and access times.' :
        next.view === 'Transport' ? 'No ETNA or TWAMP measurements are available. See the required fields below.' :
        'No measurements for these charts. Check source coverage or broaden the filters.','ep-note');
      return;
    }
    const groups = new Map();
    for (const chart of charts) {
      const key = chart.keys[0];
      const category = chart.keys.length === 2 ? 'Relationships · scatter plots' :
        ['TCP_RTT_Service_Access_Delay','DNS_Service_Access_Delay','IP_Service_Access_Delay','DNS_Avg_Resolution_Time','DNS_Resolution_Success_Ratio'].includes(key) ? 'TCP, IP and DNS access · CDR' :
        key.startsWith('TWAMP') ? 'Active transport probes' :
        key.startsWith('TMA_PCG') ? 'User plane · gateway measurements' :
        key.startsWith('TMA_AMF') || key.startsWith('TMA_SMF') ? 'Mobility and sessions' :
        key.startsWith('TMA') ? 'TCP segment retransmissions' :
        key.startsWith('ETNA') ? 'TCP analysis · ETNA' :
        ['packet_loss_pct','jitter_ms'].includes(key) ? 'Device packet measurements · CDR' :
        /^(NR|LTE)_/.test(key) ? 'Radio conditions' : 'Transfer and access · CDR';
      if (!groups.has(category)) groups.set(category,[]);
      groups.get(category).push(chart);
    }
    const jump = add(insight,'nav','','ep-jump');
    add(jump,'strong',charts.length+' charts');
    jump.setAttribute('aria-label','Chart groups');
    let index = 0;
    for (const [name,items] of groups) {
      const anchor = 'ep-group-'+index++;
      add(jump,'a',name+' ('+items.length+')').href = '#'+anchor;
      const heading = add($('charts'),'h3',name);
      heading.id = anchor;
      items.forEach(chart => renderChart(chart,seriesColors));
    }
  }
  const seriesColors = new Map();
  function showTests(result,next) {
    $('rows').replaceChildren();
    if (next.view !== explorer) return;
    const maximum = Math.max(1,...result.rows.map(row => row.Mean_Data_Rate || 0));
    const grid = add($('rows'),'table','','ep-grid');
    grid.setAttribute('aria-label','Selected CDR tests');
    const header = grid.createTHead().insertRow();
    const columns = [['Operator','Operator'],['Campaign','Campaign'],['NR Mode','NR mode'],['city','City'],
      ['Test_Name','Test name'],['JOIN_ID','JOIN_ID'],['Mean_Data_Rate','Throughput (Mbps)'],
      ['Transfer_Duration','Duration (s)'],['TMA_PCG_ME','PCG'],['open','Details']];
    for (const [,title] of columns) add(header,'th',title).scope = 'col';
    const body = grid.createTBody();
    result.rows.forEach((row,index) => {
      const tr = body.insertRow();
      const inspect = () => api('detail',{...applied,page:next.page*50+index}).then(detail).catch(error);
      tr.onclick = () => { if (!window.getSelection()?.toString()) inspect(); };
      for (const [key,title] of columns) {
        const cell = tr.insertCell();
        cell.dataset.label = title;
        if (key === 'open') {
          const button = add(cell,'button','View');
          button.setAttribute('aria-label','View test '+(row.JOIN_ID || index+1));
          button.onclick = event => { event.stopPropagation(); inspect(); };
        } else {
          const value = row[key];
          add(cell,'span',value == null || value === '' ? (key === 'TMA_PCG_ME' ? 'No match' : '—') : fmt(value));
          if (key === 'Mean_Data_Rate' && value != null) {
            const meter = add(cell,'progress');
            meter.max = maximum;
            meter.value = value;
            meter.title = 'Relative to the fastest test on this page';
            meter.setAttribute('aria-hidden','true');
          }
        }
      }
    });
    if (!result.rows.length) add($('rows'),'p','No matching tests.','form-note');
    $('prev').disabled = !next.page;
    $('next').disabled = (next.page+1)*50 >= result.count;
    $('page').textContent = 'Page '+(next.page+1)+' of '+Math.max(1,Math.ceil(result.count/50));
    $('rows').scrollTop = 0;
  }
  // A reload belongs to this history entry. A new module visit starts with server defaults.
  function rememberSelection(requested) {
    const url = new URL(location.href);
    for (const param of ['campaign','operator','nr_mode']) url.searchParams.delete(param);
    const state = {...history.state, e2eSelection:{scope:config.scope, requested}};
    try {
      history.replaceState(state, '', url.href);
    } catch {
      // Some embedded browsers restrict URL changes.
      try { history.replaceState(state, ''); } catch { /* History disabled. */ }
    }
  }

  async function refresh(next) {
    if (busy) return;
    busy = true;
    gallery.forEach(card => { card.disabled = true; });
    $('apply').disabled = true;
    $('results').hidden = true;
    $('results').setAttribute('aria-busy','true');
    status('');
    const loading = $('loading');
    loading.style.setProperty('--tone',gallery.find(el => el.dataset.view === next.view).style.getPropertyValue('--tone'));
    $('loading-label').textContent = 'Loading '+next.view+'…';
    loading.hidden = false;
    try {
      const {fingerprint: ignored, ...requested} = next;
      const result = await api('view',next);
      if (result.split && result.split !== next.split) {
        next = {...next,split:result.split};
      }
      const same = applied && next.page !== applied.page && next.filters === applied.filters;
      applied = {...next,fingerprint:result.fingerprint};
      showSelection(next);
      showShortcuts(next.filters);
      if (!same) {
        $('charts').replaceChildren();
        const colors = seriesColors;
        colors.clear();
        const palette = ['#006b70','#bf4630','#3458ba','#9557a0','#ae7400','#32823e'];
        const series = result.charts.flatMap(c => c.series);
        const family = s => s.operator || (next.split === 'Campaign' ? 'All operators' : s.label);
        const names = [...new Set(series.map(family))].sort();
        for (const s of series) {
          const i = names.indexOf(family(s));
          const mapped = s.operator && config.colors[s.operator];
          colors.set(s.label,/^#[0-9a-f]{6}$/i.test(mapped) ? mapped : palette[i] || 'hsl('+(i*137.5%360)+' 65% 38%)');
        }
        showContext(result,next);
      }
      showTests(result,next);
      rememberSelection(requested);
      $('results').hidden = false;
      status('');
    } catch (e) { error(e); $('results').hidden = true; }
    finally {
      busy = false;
      $('apply').disabled = false;
      loading.hidden = true;
      $('results').setAttribute('aria-busy','false');
      gallery.forEach(card => { card.disabled = false; });
    }
  }
  let preview, revision = 0;
  const reports = {
    'Executive Summary':'All selected cities together, with an overview for each test type.',
    'City Performance':'Transfer performance by operator for each city and test.',
    'SA vs NSA':'Compare network modes within each operator.',
    'Campaign Evolution':'Compare campaigns within each operator.',
    'Core Network Split':'Separate matched gateways, routes and access points.',
    'RAT & Vendor Split':'Compare radio technologies, vendors and shared networks.',
    'TCP Deep Dive':'Explore retransmissions, delays, gaps and their correlations using ETNA.',
    'CDR Performance':'Show device throughput, transfer duration, access delays and radio quality.',
    'Radio & Core Correlation':'Compare radio conditions and core events with test performance.',
    'Transport':'Show available TCP delay and active probe distributions.',
    'Full Quarterly Report':'Include every available section for the selected cities and test types.'
  };
  const dashboardChecks = [...$('dashboards').querySelectorAll('input')];
  function selectDashboards(all) {
    for (const box of dashboardChecks) box.checked = all || box.value === applied.view;
    prepareSlides();
  }
  $('only').onclick = () => selectDashboards(false);
  $('all').onclick = () => selectDashboards(true);
  $('dashboards').onchange = () => prepareSlides();
  async function prepareSlides() {
    const token = ++revision;
    const report = $('report').value;
    const charts = Array.from($('charts').querySelectorAll('input:checked'), el => Number(el.value));
    const dashboards = report === config.reports[0] ? dashboardChecks.filter(box => box.checked).map(box => box.value) : null;
    $('dashboards').hidden = !dashboards;
    const title = dashboards ? (dashboards.length === 1 ? dashboards[0] : 'Selected dashboards') : report;
    const name = 'E2E - '+title+' '+new Date().toISOString().slice(0,19);
    $('name').placeholder = name;
    $('description').textContent = reports[report] ?
      reports[report]+' Missing measurements are skipped.' :
      'The current dashboard uses checked charts. Other dashboards include all available charts with their default grouping. Summaries export as curves. Scatter plots split by operator.';
    $('export').disabled = true;
    $('preview').textContent = 'Checking available slides…';
    $('saved').replaceChildren();
    preview = null;
    try {
      if (dashboards && !dashboards.length) throw new Error('Select at least one dashboard.');
      const params = {...applied,charts,report,name,dashboards};
      const result = await api('preview',params);
      if (token !== revision) return;
      preview = params;
      const slides = result.slides;
      $('preview').replaceChildren();
      const count = slides.reduce((n,s) => n+s.charts,0);
      add($('preview'),'strong',slides.length+' slides · '+count+' charts');
      for (const part of result.sections)
        add($('preview'),'p',part.view+' · '+(part.charts ? part.charts+' charts by '+part.comparison : 'Skipped · no selected charts with data'));
      const details = add($('preview'),'details');
      add(details,'summary','Review slides and chart titles');
      const list = add(details,'ol');
      for (const slide of slides.slice(1)) {
        const item = add(list,'li',slide.title+' · '+slide.charts+' charts');
        add(item,'p',slide.titles.join(' · '));
      }
      list.start = 2;
      $('export').disabled = false;
    } catch (e) { if (token === revision) $('preview').textContent = e.message; }
  }
  $('ppt').onclick = () => {
    if (exporting) { $('builder').showModal(); return; }
    $('scope').textContent = $('heading').textContent+' · Uses the applied filters.';
    $('report').selectedIndex = 0;
    $('name').value = '';
    $('builder').showModal();
    selectDashboards(false);
  };
  $('report').onchange = prepareSlides;
  let exporting = false;
  $('export').onclick = async () => {
    if (!preview || exporting) return;
    exporting = true;
    $('dashboards').disabled = $('report').disabled = $('export').disabled = $('name').disabled = true;
    $('saved').textContent = 'Preparing PowerPoint…';
    try {
      const job = await api('export',{...preview,name:$('name').value.trim() || preview.name});
      const path = '/api/e2e-analysis/exports/'+job.job_id;
      for (;;) {
        const state = await request(path);
        if (state.status === 'ready') {
          $('saved').replaceChildren();
          if (state.rendered != null) add($('saved'),'p',state.rendered+' charts rendered'+
            (state.missing.length ? ' · Unavailable: '+state.missing.join(', ') : ''));
          const link = add($('saved'),'a','Download PPTX');
          link.href = path+'?download=true';
          link.click();
          break;
        }
        if (!['processing','queued'].includes(state.status)) throw new Error(state.error || 'Export stopped.');
        $('saved').textContent = 'PowerPoint #'+job.job_id+' · '+state.status+' · '+state.progress+'%';
        await new Promise(resolve => setTimeout(resolve,2500));
      }
    } catch (e) { $('saved').textContent = e.message; }
    finally {
      exporting = false;
      $('dashboards').disabled = $('report').disabled = $('export').disabled = $('name').disabled = false;
    }
  };
  $('csv').onclick = () => api('csv',applied).then(blob => download(blob,'E2E-tests.csv')).catch(error);
  $('prev').onclick = () => refresh({...applied,page:applied.page-1});
  $('next').onclick = () => refresh({...applied,page:applied.page+1});
  const cityKey = value => value.trim().toLocaleLowerCase();
  const workspaceCities = new Set(config.cities.map(cityKey));
  function mainCities(values) {
    return values.filter(value => workspaceCities.has(cityKey(value)));
  }
  let facetVersion = 0, facetTimer;
  function offer(key, values) {
    const field = filters.get(key);
    if (!field || field.disabled || !values) return;
    const allowed = new Set(values);
    let changed = false;
    for (const option of field.options) {
      const excluded = !option.selected && !option.dataset.campaignPreset && !allowed.has(option.value);
      if (option.disabled !== excluded) {
        option.disabled = excluded;
        changed = true;
      }
    }
    const label = !allowed.size ? 'No matches' : key === 'Test_Name' && allowed.size < field.options.length
      ? 'All matching tests ('+allowed.size+')' : 'All values';
    if (field.dataset.multiselectEmptyLabel !== label) {
      field.dataset.multiselectEmptyLabel = label;
      changed = true;
    }
    if (changed) field.dispatchEvent(new Event('multiselect:options-updated'));
  }

  function cascade() {
    const version = ++facetVersion;
    clearTimeout(facetTimer);
    facetTimer = setTimeout(async () => {
      const current = selection();
      try {
        const choices = await api('facets',current);
        if (version !== facetVersion) return;
        for (const key of filters.keys()) offer(key, choices[key]);
      } catch (e) {
        if (version === facetVersion) error(e);
      }
    },120);
  }

  const shortcuts = new Map();
  function configureShortcuts(options) {
    const types = options.Type_of_Test || [];
    const families = {ping:/(?:^|[^a-z])ping(?:$|[^a-z])|^icmp(?:ping)?$/i, streaming:/video[ _-]*streaming/i, browsing:/brows(?:er|ing)/i, interactivity:/interactivity/i};
    for (const button of document.querySelectorAll('#ep-form [data-test-family]')) {
      const key = button.dataset.testFamily;
      const pattern = families[key];
      const matchingTypes = pattern ? types.filter(v => pattern.test(v)) : [];
      if (key === 'streaming' && !matchingTypes.length) matchingTypes.push(...types.filter(v => /^streaming$/i.test(v)));
      const names = matchingTypes.length ? [] : options.Test_Name.filter(name =>
        pattern ? (key === 'streaming' ? /streaming/i : pattern).test(name) : name.toLowerCase().split(/[^a-z0-9]+/).includes(key));
      shortcuts.set(button, {Test_Name:names, Type_of_Test:matchingTypes});
      button.disabled = !names.length && !matchingTypes.length;
      button.title = button.disabled ? 'No matching tests in this workspace.' :
        'Apply '+[...matchingTypes,...names].join(', ')+'. Keep geography and other filters.';
    }
    const type = filters.get('Type_of_Test');
    const tests = filters.get('Test_Name');
    type.addEventListener('change', () => {
      if (!options.tests_by_type) return;
      const kinds = Array.from(type.selectedOptions, o => o.value);
      const names = kinds.length ? kinds.flatMap(k => options.tests_by_type[k] || []) : options.Test_Name;
      const allowed = new Set(names);
      for (const option of Array.from(tests.selectedOptions)) {
        if (!allowed.has(option.value)) option.selected = false;
      }
      offer('Test_Name',names);
      tests.dispatchEvent(new Event('change',{bubbles:true}));
    });
    const cities = mainCities(options.city);
    shortcuts.set($('city-drive'), {city:cities});
    $('city-drive').disabled = !cities.length;
    const syncCities = () => {
      const field = filters.get('city');
      const active = cities.length > 0 && cities.length === field.selectedOptions.length &&
        Array.from(field.selectedOptions).every(option => workspaceCities.has(cityKey(option.value)));
      $('city-drive').setAttribute('aria-pressed',String(active));
    };
    filters.get('city').addEventListener('change',syncCities);
    syncCities();
    for (const [button,choices] of shortcuts) {
      button.onclick = () => {
        if (busy) return;
        for (const [key,values] of Object.entries(choices)) {
          const field = filters.get(key);
          offer(key,Array.from(field.options, option => option.value));
          for (const option of field.options) option.selected = values.includes(option.value);
          field.dispatchEvent(new Event('change', {bubbles:true}));
        }
        refresh(selection());
      };
    }
  }
  function showShortcuts(values) {
    for (const [button,choices] of shortcuts) {
      const active = !button.disabled && Object.entries(choices).every(([key,wanted]) =>
        values[key]?.length === wanted.length && wanted.every(value => values[key].includes(value)));
      button.setAttribute('aria-pressed',String(active));
    }
  }
  $('form').onsubmit = e => {
    e.preventDefault();
    if (busy) return;
    refresh(selection());
  };
  $('form').onchange = event => {
    if (event.target.dataset.e2Facet || ['ep-start','ep-end','ep-handovers','ep-sinr'].includes(event.target.id)) cascade();
    if (applied) status('Filters changed. Apply to update charts and exports.');
  };
  gallery.forEach(card => { card.disabled = true; });
  $('apply').disabled = true;
  request('/api/e2e-analysis/options').then(options => {
    const entry = history.state?.e2eSelection;
    const saved = entry?.scope === config.scope && config.views.includes(entry?.requested?.view)
      ? entry.requested : null;
    const defaults = saved?.filters || {Campaign:config.campaigns,Operator:config.operators,'NR Mode':config.modes,
      Test_Name:[config.tests[0]],Test_Result:['Completed']};
    const coreNodes = new Map([
      ['TMA_PCG_ME','PCG / User Plane'],
      ['TMA_AMF_Node','AMF / MME / Mobility'],
      ['TMA_SMF_Node','SMF / Session Management']
    ]);
    const fields = Object.entries(config.dimensions).filter(([key]) => !coreNodes.has(key));
    const apn = fields.findIndex(([key]) => key === 'TMA_SMF_APN');
    fields.splice(apn < 0 ? fields.length : apn, 0, ...coreNodes);
    for (const [key,label] of fields) {
      const primary = ['Campaign','Operator','city','Test_Name','NR Mode'].includes(key);
      const field = add($(primary ? 'primary':'extra'),'div',label,'e2-field');
      const select = add(field,'select');
      select.dataset.e2Facet = key;
      select.dataset.multiselectEmptyLabel = options[key].length ? 'All values' : 'Unavailable';
      select.setAttribute('aria-label','Select '+label+' values');
      select.multiple = true;
      select.size = 1;
      select.disabled = !options[key].length;
      if (select.disabled) select.add(new Option('Unavailable',''));
      if (key === 'Campaign') {
        select.dataset.e2Campaign = 'true';
        select.dataset.mappedLabels = '';
        for (const value of config.preset_order) {
          const title = config.presets[value];
          const option = new Option(title,value,false,defaults[key].includes(value));
          option.dataset.campaignPreset = 'true';
          option.dataset.optionClass = 'campaign-preset';
          select.add(option);
        }
        for (const section of config.groups) {
          const group = add(select,'optgroup');
          group.label = section.name;
          for (const value of section.labels) group.append(new Option(value,value,false,defaults[key].includes(value)));
        }
      } else {
        for (const value of options[key]) select.add(new Option(value,value,false,defaults[key]?.includes(value)));
      }
      if (key === 'city') {
        select.dataset.multiselectPresetLabel = 'Main Cities';
        select.dataset.multiselectPresetValues = mainCities(options[key]).join('|');
      }
      if (key === 'Campaign') window.e2CampaignPresets(select);
      if (['Operator','NR Mode'].includes(key)) window.e2Direct(select);
      filters.set(key,select);
    }
    setupCustomMultiSelects();
    configureShortcuts(options);
    cascade();
    $('reset').onclick = () => {
      if (busy) return;
      for (const field of filters.values()) {
        field.selectedIndex = -1;
        field.dispatchEvent(new Event('change', {bubbles:true}));
      }
      for (const key of ['start','end','sinr','handovers','search']) $(key).value = '';
      $('population').value = 'All';
      $('population').dispatchEvent(new Event('change'));
      refresh(selection());
    };
    if (saved) {
      for (const key of ['start','end','sinr','handovers','search','order','population']) {
        $(key).value = saved[key] ?? '';
        if (key === 'population') $(key).dispatchEvent(new Event('change'));
      }
      choose(saved.view, saved);
    } else {
      refresh(selection());
    }
  }).catch(e => { $('loading').hidden = true; error(e); });
})();
