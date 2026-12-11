// The demo of Reporting (see recorder.js): the reports of the workspace, one generated live, a new report built step by
// step with its schedule, and History with the preview of what was generated.

// Tags an element found by a script with data-demo="<name>", so the pointer can glide to it.
const mark = (r, find, name) => r.evaluate(`(() => {
  document.querySelectorAll('[data-demo="${name}"]').forEach((el) => el.removeAttribute('data-demo'));
  const el = (${find});
  if (el) el.setAttribute('data-demo', '${name}');
  return !!el;
})()`);
// The picker (a details element) of a field of the report, by the label of the field, inside a container.
const picker = (container, label) => `[...document.querySelectorAll('${container} .rj-multi-field')]
  .find((field) => (field.querySelector('.rj-multi-label')?.innerText || '').trim() === '${label}')?.querySelector('summary')`;
// Ticks (or unticks) a checkbox by the text of its label, again if the section was drawn again under the click.
const check = async (r, scope, text, wanted = true) => {
  const state = `(() => { const label = [...document.querySelectorAll('${scope} label')].find((item) => item.getBoundingClientRect().height > 0 && item.innerText.trim() === ${JSON.stringify(text)}); return label ? label.querySelector('input').checked : null; })()`;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    if ((await r.evaluate(state)) === wanted) return;
    await mark(r, `[...document.querySelectorAll('${scope} label')].find((item) => item.getBoundingClientRect().height > 0 && item.innerText.trim() === ${JSON.stringify(text)})`, 'check');
    await tap(r, '[data-demo="check"]');
    await wait(1200);
  }
};
// Turns a switch on or off by clicking its label, again if a click did not reach it.
const toggle = async (r, input, wanted, label = `label:has(${input})`) => {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    if ((await r.evaluate(`document.querySelector('${input}').checked`)) === wanted) return;
    await tap(r, label);
    await wait(900);
  }
};
// The tool's own help of the operator pickers gives real operator names as examples: the demo shows its operators.
const NEUTRAL_EXAMPLES = `(() => {
  if (window.__demoNeutral) return true;
  const swap = (text) => text.replace(/\\bVF\\b/g, 'Operator A').replace(/Lebara/g, 'Operator E').replace(/\\bLeb\\*/g, 'Operator E*').replace(/VMO2/g, 'Operator D');
  const neutral = () => {
    document.querySelectorAll('input[placeholder]').forEach((input) => { const next = swap(input.placeholder); if (next !== input.placeholder) input.placeholder = next; });
    document.querySelectorAll('.rj-multi-menu, .brt-area').forEach((root) => {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) { const next = swap(node.nodeValue); if (next !== node.nodeValue) node.nodeValue = next; }
    });
  };
  window.__demoNeutral = new MutationObserver(neutral);
  window.__demoNeutral.observe(document.body, { childList: true, subtree: true, characterData: true });
  neutral();
  return true;
})()`;
// The dialog that says a report generated in the background is ready: the demo carries on with Later.
const dismissReady = (r) => r.evaluate("(() => { const later = [...document.querySelectorAll('button')].find((button) => button.innerText.trim() === 'Later' && button.getBoundingClientRect().height > 0); if (later) later.click(); return !!later; })()");
// The report generated live: a PPT report of the latest campaign, in NSA.
const LIVE_REPORT = `[...document.querySelectorAll('.rp-card')].find((card) => /Weekly PPT \\(@Latest campai\\w*\\) · NSA/.test(card.innerText))
  || [...document.querySelectorAll('.rp-card')].find((card) => /PPT/.test(card.innerText) && /NSA/.test(card.innerText))`;
const NEW_REPORT = 'Monthly Network Review';
// The notice of values without a label stays folded, out of the way of the cards.
const quiet = (r) => r.evaluate(`(() => { const toggle = document.querySelector('.unassigned-values-card-toggle[aria-expanded="true"]'); if (toggle) toggle.click(); return true; })()`);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// Scrolls an element into the middle of the screen and waits until the scroll has ended, so the pointer lands on it
// (the recorder waits a fixed moment after its own smooth scroll, too short for a long way down the page).
const bring = async (r, selector, text) => {
  const far = await r.evaluate(`(() => {
    const wanted = ${JSON.stringify(String(text || '').toLowerCase())};
    const all = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => { const box = el.getBoundingClientRect(); return box.width > 0 && box.height > 0; });
    const el = wanted ? all.find((item) => (item.innerText || item.value || item.getAttribute('aria-label') || '').toLowerCase().includes(wanted)) : all[0];
    if (!el) return false;
    const box = el.getBoundingClientRect();
    if (box.top > 230 && box.bottom < innerHeight - 60) return false;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return true;
  })()`);
  if (far) await new Promise((resolve) => setTimeout(resolve, 1500));
};
const tap = async (r, selector, text) => { await bring(r, selector, text); await r.click(selector, text); };
const point = async (r, selector, text) => { await bring(r, selector, text); await r.hover(selector, text); };
// Chooses an option of a select through the list the tool opens below it (opened again if a click did not open it).
const choose = async (r, selector, option) => {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await tap(r, selector);
    await wait(700);
    if (await r.evaluate("[...document.querySelectorAll('.native-select-option')].some((item) => item.getBoundingClientRect().height > 0)")) break;
  }
  await mark(r, `(() => { const items = [...document.querySelectorAll('.native-select-option')].filter((item) => item.getBoundingClientRect().height > 0);
    return items.find((item) => item.innerText.trim() === ${JSON.stringify(option)}) || items.find((item) => item.innerText.includes(${JSON.stringify(option)})); })()`, 'choice');
  await r.click('[data-demo="choice"]');
  await wait(400);
};
// Opens the picker tagged <name>, ticks the options whose text is given, and closes it.
const pick = async (r, name, options, scope) => {
  await tap(r, `[data-demo="${name}"]`);
  await wait(700);
  for (let i = 0; i < 120; i += 1) {
    const ready = await r.evaluate(`[...document.querySelector('[data-demo="${name}"]').closest('details').querySelectorAll('.rj-multi-option')].some((label) => label.innerText.trim() === ${JSON.stringify(options[0])})`);
    if (ready) break;
    await wait(500);
  }
  // A picker of every value starts with all of them ticked: Select All / None clears them first.
  const details = `document.querySelector('[data-demo="${name}"]').closest('details')`;
  const allTicked = await r.evaluate(`(() => { const boxes = [...${details}.querySelectorAll('.rj-multi-option:not(.rj-multi-exclusive):not(.rj-multi-preset) input')]; return boxes.length > 1 && boxes.every((box) => box.checked); })()`);
  if (allTicked) {
    await mark(r, `[...${details}.querySelectorAll('button, label')].find((item) => /Select All/i.test(item.innerText))`, 'select-all');
    await tap(r, '[data-demo="select-all"]');
    await wait(500);
  }
  for (const option of options) {
    const state = `[...${details}.querySelectorAll('.rj-multi-option')].find((label) => label.innerText.trim() === ${JSON.stringify(option)})?.querySelector('input')?.checked`;
    for (let attempt = 0; attempt < 3 && !(await r.evaluate(state)); attempt += 1) {
      await mark(r, `[...${details}.querySelectorAll('.rj-multi-option')].find((label) => label.innerText.trim() === ${JSON.stringify(option)})`, 'option');
      await tap(r, '[data-demo="option"]');
      await wait(400);
    }
  }
  await wait(600);
  await r.evaluate(`(() => { const details = document.querySelector('[data-demo="${name}"]').closest('details'); details.open = false; return true; })()`);
  await wait(400);
};

module.exports = {
  id: 'reporting',
  title: 'Reporting',
  order: 9,
  accent: '#2E8C58',
  start: '/reporting#reports',
  cover: { kicker: 'Module demo', text: 'One report with every module, generated in one click or on its schedule, and every run kept in History.' },
  // Before the recording: the weekly PPT report generated once, so History has a run ready to preview (a report takes
  // minutes to generate, longer than the tour has).
  prepare: async (r) => {
    await r.goto('/reporting');
    // A report this tour made in an earlier recording on the same instance goes, so its name is free again.
    await r.evaluate(`(async () => {
      const state = await (await fetch('/api/reporting/state', { credentials: 'same-origin' })).json();
      for (const report of (state.reports || []).filter((item) => item.name === '${NEW_REPORT}')) {
        await fetch('/api/reporting/bundle-report-template/favourites/' + report.id, { method: 'DELETE', credentials: 'same-origin' });
      }
      return true;
    })()`);
    const run = await r.evaluate(`(async () => {
      const state = await (await fetch('/api/reporting/state', { credentials: 'same-origin' })).json();
      if ((state.runs || []).some((item) => item.status === 'completed')) return 0;
      const report = (state.reports || []).find((item) => /Weekly PPT \\(@Latest campai\\w*\\) · NSA/.test(item.name)) || (state.reports || [])[0];
      const response = await fetch('/api/reporting/bundle-report-template/favourites/' + report.id + '/generate', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh: false }) });
      return (await response.json()).run_id || 0;
    })()`);
    for (let i = 0; run && i < 1200; i += 1) {
      const status = await r.evaluate(`fetch('/api/reporting/state', { credentials: 'same-origin' }).then((response) => response.json())
        .then((state) => (state.runs || []).find((item) => item.id === ${run})?.status || '')`);
      if (!['queued', 'running', 'stopping', ''].includes(status)) break;
      await wait(1000);
    }
    // The values of the filters of the editor are prepared by the server while nobody uses it: the check is rare, so
    // the server goes idle in between (up to 20 minutes).
    for (let i = 0; i < 8; i += 1) {
      const ready = await r.evaluate("fetch('/api/reporting/options', { credentials: 'same-origin' }).then((response) => response.json()).then((options) => !options.catalogues_pending && ((options.values || {}).Operator || []).length > 0).catch(() => false)");
      if (ready) break;
      await wait(150000);
    }
  },
  steps: [
    { say: {
      en: "Hi! Today I'll walk you through Reporting. This is where I put together one document with the parts I want from every module... Scoring, Network Insights, the non-qualified calls, my PPT Designs and CDR Analysis. Then I generate it in one click, or let it run on its own schedule.",
      es: '¡Hola! Hoy te enseño Reporting. Aquí monto un único documento con las partes que quiero de cada módulo… Scoring, Network Insights, las llamadas no cualificadas, mis PPT Designs y CDR Analysis. Y luego lo genero con un clic, o dejo que salga solo según su programación.',
      fr: "Bonjour ! Aujourd'hui je vous présente Reporting. C'est ici que je compose un seul document avec les parties que je veux de chaque module… Scoring, Network Insights, les appels non qualifiés, mes PPT Designs et CDR Analysis. Ensuite je le génère en un clic, ou je le laisse tourner selon son planning.",
      de: 'Hallo! Heute zeige ich dir Reporting. Hier stelle ich ein einziges Dokument mit den Teilen zusammen, die ich aus jedem Modul brauche… Scoring, Network Insights, die nicht qualifizierten Anrufe, meine PPT Designs und CDR Analysis. Dann erzeuge ich es mit einem Klick oder lasse es nach Zeitplan laufen.',
      it: 'Ciao! Oggi ti mostro Reporting. Qui metto insieme un unico documento con le parti che voglio di ogni modulo… Scoring, Network Insights, le chiamate non qualificate, i miei PPT Designs e CDR Analysis. Poi lo genero con un clic, oppure lo lascio partire da solo secondo la sua pianificazione.',
      pt: 'Olá! Hoje mostro-te o Reporting. É aqui que junto num só documento as partes que quero de cada módulo… Scoring, Network Insights, as chamadas não qualificadas, os meus PPT Designs e o CDR Analysis. Depois gero-o com um clique, ou deixo-o sair sozinho pelo seu agendamento.',
    }, do: async (r) => { await r.evaluate(NEUTRAL_EXAMPLES); await quiet(r); await point(r, '#rp-tab-reports'); await r.scroll(450); } },

    { section: { title: 'Your Reports', text: 'Every report on a card of its own' },
      do: async (r) => { await quiet(r); await r.evaluate("document.querySelector('#rp-tab-reports').click(); window.scrollTo(0, 380); true"); } },
    { say: {
      en: "Each report has its own card. The coloured tags tell me which modules it includes, its area and NR Mode, and its campaigns. Below that, its schedule... and how its last run went.",
      es: 'Cada informe tiene su propia tarjeta. Las etiquetas de colores me dicen qué módulos incluye, su zona y su NR Mode, y sus campañas. Debajo, su programación… y cómo fue su última ejecución.',
      fr: "Chaque rapport a sa propre carte. Les étiquettes de couleur m'indiquent les modules inclus, sa zone et son NR Mode, et ses campagnes. En dessous, son planning… et le résultat de sa dernière exécution.",
      de: 'Jeder Bericht hat seine eigene Karte. Die farbigen Tags zeigen mir, welche Module er enthält, sein Gebiet und NR Mode und seine Kampagnen. Darunter sein Zeitplan… und wie sein letzter Lauf war.',
      it: "Ogni report ha la sua scheda. Le etichette colorate mi dicono quali moduli include, la sua area e l'NR Mode, e le sue campagne. Sotto, la sua pianificazione… e com'è andata l'ultima esecuzione.",
      pt: 'Cada relatório tem o seu próprio cartão. As etiquetas coloridas dizem-me que módulos inclui, a sua zona e NR Mode, e as campanhas. Por baixo, o agendamento… e como correu a última execução.',
    }, do: async (r) => { await point(r, '.rp-card .rp-card-name'); await point(r, '.rp-card .rp-schedule, .rp-card .rp-card-schedule, .rp-card'); } },
    { say: {
      en: "The ones I use most, I star. Then the Favourites chip keeps just those... and the search box finds any report by its name. Let me look for the PPT ones.",
      es: 'Los que más uso los marco con una estrella. Así, el filtro Favourites deja solo esos… y el buscador encuentra cualquier informe por su nombre. Voy a buscar los de PPT.',
      fr: "Ceux que j'utilise le plus, je les mets en favori. Le filtre Favourites ne garde alors que ceux-là… et la recherche trouve n'importe quel rapport par son nom. Je cherche ceux de PPT.",
      de: 'Die, die ich am meisten nutze, markiere ich mit einem Stern. Dann zeigt der Chip Favourites nur diese… und die Suche findet jeden Bericht über seinen Namen. Ich suche mal die PPT-Berichte.',
      it: 'Quelli che uso di più li segno con la stella. Così il filtro Favourites mostra solo quelli… e la ricerca trova qualsiasi report per nome. Cerco quelli PPT.',
      pt: 'Os que uso mais marco com uma estrela. Assim o filtro Favourites mostra só esses… e a pesquisa encontra qualquer relatório pelo nome. Vou procurar os de PPT.',
    }, do: async (r) => {
      await mark(r, `(${LIVE_REPORT})?.querySelector('.rp-star')`, 'star');
      await tap(r, '[data-demo="star"]');
      await tap(r, '.rp-chip', 'Favourites');
      await wait(900);
      await tap(r, '.rp-chip', 'All');
      await r.type('#rp-search', 'PPT');
      await wait(700);
    } },

    { section: { title: 'A New Report', text: 'Step 1 · Its cover' },
      do: async (r) => {
        // The values of the filters arrive with the page: one opened while they were being prepared is opened again.
        const pending = () => r.evaluate("fetch('/api/reporting/options', { credentials: 'same-origin' }).then((response) => response.json()).then((options) => !!options.catalogues_pending || !((options.values || {}).Operator || []).length).catch(() => true)");
        if (await r.evaluate("/being prepared in the background/.test(document.body.innerText)")) {
          for (let i = 0; i < 120 && (await pending()); i += 1) await wait(1000);
          await r.goto('/reporting#reports');
          await r.evaluate(NEUTRAL_EXAMPLES);
        }
        await quiet(r);
        await r.evaluate("(() => { const search = document.querySelector('#rp-search'); search.value = ''; search.dispatchEvent(new Event('input', { bubbles: true })); window.scrollTo(0, 380); return true; })()");
      } },
    { say: {
      en: "Now let me build a new report from scratch. The editor goes in four steps... first, the cover. I give it a name, the title on its cover and a short subtitle.",
      es: 'Ahora voy a crear un informe nuevo desde cero. El editor va en cuatro pasos… primero, la portada. Le pongo un nombre, el título de la portada y un subtítulo corto.',
      fr: "Maintenant, je crée un nouveau rapport de zéro. L'éditeur se fait en quatre étapes… d'abord, la couverture. Je lui donne un nom, le titre de sa couverture et un court sous-titre.",
      de: 'Jetzt baue ich einen neuen Bericht von Grund auf. Der Editor hat vier Schritte… zuerst das Deckblatt. Ich gebe ihm einen Namen, den Titel auf dem Deckblatt und einen kurzen Untertitel.',
      it: 'Ora creo un nuovo report da zero. L’editor ha quattro passaggi… prima la copertina. Gli do un nome, il titolo della copertina e un breve sottotitolo.',
      pt: 'Agora vou criar um relatório novo de raiz. O editor tem quatro passos… primeiro, a capa. Dou-lhe um nome, o título da capa e um subtítulo curto.',
    }, do: async (r) => {
      await tap(r, '#rp-new');
      await r.waitFor('#brt-name');
      // The comparison is drawn against one of the demo operators.
      await r.evaluate(`(() => { const select = [...document.querySelectorAll('.brt-section-scoring select')].find((item) => [...item.options].some((option) => option.value === 'Operator C'));
        if (select) { select.value = 'Operator C'; select.dispatchEvent(new Event('change', { bubbles: true })); } return true; })()`);
      await r.type('#brt-name', NEW_REPORT);
      await r.type('#brt-title', 'Network Review');
      await r.type('#brt-subtitle', 'All operators · Latest campaigns');
    } },
    { say: {
      en: "One theme colours the whole report. Here I can also add slides written by hand, like an executive summary... and, for readers on an iPhone, keep pictures of the charts in the PowerPoint.",
      es: 'Un único tema da color a todo el informe. Aquí también puedo añadir diapositivas escritas a mano, como un resumen ejecutivo… y, para quien lo lea en un iPhone, guardar imágenes de los gráficos en el PowerPoint.',
      fr: "Un seul thème colore tout le rapport. Ici, je peux aussi ajouter des diapositives écrites à la main, comme une synthèse… et, pour ceux qui lisent sur iPhone, garder des images des graphiques dans le PowerPoint.",
      de: 'Ein Theme färbt den ganzen Bericht. Hier kann ich auch selbst geschriebene Folien hinzufügen, etwa eine Management-Zusammenfassung… und für Leser auf dem iPhone Bilder der Diagramme im PowerPoint mitgeben.',
      it: "Un solo tema colora tutto il report. Qui posso anche aggiungere slide scritte a mano, come un executive summary… e, per chi legge su iPhone, tenere le immagini dei grafici nel PowerPoint.",
      pt: 'Um só tema dá cor a todo o relatório. Aqui também posso juntar diapositivos escritos à mão, como um resumo executivo… e, para quem lê num iPhone, guardar imagens dos gráficos no PowerPoint.',
    }, do: async (r) => { await point(r, '#brt-theme'); await point(r, '.brt-slide-upload'); await toggle(r, '#brt-chart-pictures', true); } },

    { section: { title: 'Filters and Areas', text: 'Step 2 · The same selection for every module' },
      do: async (r) => {
        // The example in the empty name of an area names a real operator: the demo shows a city instead, before it paints.
        await r.evaluate(`(() => { const neutral = () => document.querySelectorAll('li.brt-area .brt-area-name input').forEach((input) => { if (input.placeholder !== 'London') input.placeholder = 'London'; });
          new MutationObserver(neutral).observe(document.body, { childList: true, subtree: true }); neutral(); return true; })()`);
        await r.evaluate("document.querySelector('#rp-step-next').click(); document.querySelector('.rp-editor').scrollIntoView({ block: 'start' }); window.scrollBy(0, -120); true"); } },
    { say: {
      en: "The common filters apply to every module of the report. Say I only want to compare Operator A and Operator C... I tick them here, and every section follows.",
      es: 'Los filtros comunes se aplican a todos los módulos del informe. Pongamos que solo quiero comparar Operator A y Operator C… los marco aquí, y todas las secciones lo siguen.',
      fr: "Les filtres communs s'appliquent à tous les modules du rapport. Disons que je veux comparer seulement Operator A et Operator C… je les coche ici, et toutes les sections suivent.",
      de: 'Die gemeinsamen Filter gelten für jedes Modul des Berichts. Angenommen, ich will nur Operator A und Operator C vergleichen… ich hake sie hier an, und alle Abschnitte ziehen mit.',
      it: 'I filtri comuni valgono per tutti i moduli del report. Diciamo che voglio confrontare solo Operator A e Operator C… li spunto qui, e tutte le sezioni si adeguano.',
      pt: 'Os filtros comuns aplicam-se a todos os módulos do relatório. Digamos que só quero comparar o Operator A e o Operator C… marco-os aqui, e todas as secções acompanham.',
    }, do: async (r) => {
      await mark(r, picker('#brt-filters', 'Operators'), 'operators');
      await pick(r, 'operators', ['Operator A', 'Operator C']);
    } },
    { say: {
      en: "And with Areas, a part of the report can be repeated for a region or a city. I'll add London... so any section can show the country first, and then London on its own.",
      es: 'Y con Areas, una parte del informe se puede repetir para una región o una ciudad. Añado London… así cualquier sección puede mostrar primero el país, y luego London por separado.',
      fr: "Et avec Areas, une partie du rapport peut se répéter pour une région ou une ville. J'ajoute London… ainsi chaque section peut montrer d'abord le pays, puis London à part.",
      de: 'Und mit Areas lässt sich ein Teil des Berichts für eine Region oder Stadt wiederholen. Ich füge London hinzu… so kann jeder Abschnitt erst das ganze Land zeigen und dann London für sich.',
      it: "E con Areas una parte del report si può ripetere per una regione o una città. Aggiungo London… così ogni sezione può mostrare prima il paese, e poi London a parte.",
      pt: 'E com Areas, uma parte do relatório pode repetir-se para uma região ou cidade. Acrescento London… assim qualquer secção pode mostrar primeiro o país, e depois London à parte.',
    }, do: async (r) => {
      await tap(r, '.brt-area-add');
      await r.waitFor('li.brt-area');
      await wait(400);
      await mark(r, `[...document.querySelectorAll('li.brt-area .brt-area-name input')].pop()`, 'area-name');
      await r.type('[data-demo="area-name"]', 'London');
      await mark(r, picker('li.brt-area', 'Cities'), 'area-cities');
      await pick(r, 'area-cities', ['London']);
    } },

    { section: { title: 'Modules', text: 'Step 3 · What each section includes' },
      do: async (r) => { await r.evaluate("document.querySelector('#rp-step-next').click(); document.querySelector('.rp-editor').scrollIntoView({ block: 'start' }); window.scrollBy(0, -120); true"); } },
    { say: {
      en: "Here are the five sections. Each module chooses its own campaigns, in amber... so Scoring can compare the latest two campaigns while the others show only the latest one.",
      es: 'Aquí están las cinco secciones. Cada módulo elige sus propias campañas, en ámbar… así Scoring puede comparar las dos últimas campañas mientras los demás muestran solo la última.',
      fr: "Voici les cinq sections. Chaque module choisit ses propres campagnes, en ambre… ainsi Scoring peut comparer les deux dernières campagnes pendant que les autres ne montrent que la dernière.",
      de: 'Hier sind die fünf Abschnitte. Jedes Modul wählt seine eigenen Kampagnen, in Bernstein… so kann Scoring die letzten zwei Kampagnen vergleichen, während die anderen nur die letzte zeigen.',
      it: "Ecco le cinque sezioni. Ogni modulo sceglie le proprie campagne, in ambra… così Scoring può confrontare le ultime due campagne mentre gli altri mostrano solo l'ultima.",
      pt: 'Aqui estão as cinco secções. Cada módulo escolhe as suas campanhas, a âmbar… assim o Scoring pode comparar as duas últimas campanhas enquanto os outros mostram só a última.',
    }, do: async (r) => {
      await mark(r, picker('.brt-section-scoring', 'Campaigns'), 'campaigns');
      await pick(r, 'campaigns', ['Latest 2 campaigns']);
    } },
    { say: {
      en: "Then the options of each module, like the scorings and environments of Scoring... and its sub-modules. Charts and tables unfolds a sub-module, to keep all of it or just a few of its charts.",
      es: 'Luego las opciones de cada módulo, como los scorings y entornos de Scoring… y sus submódulos. Charts & tables despliega un submódulo, para quedarme con todo o solo con algunos gráficos.',
      fr: "Ensuite, les options de chaque module, comme les scorings et environnements de Scoring… et ses sous-modules. Charts & tables déplie un sous-module, pour tout garder ou seulement quelques graphiques.",
      de: 'Dann die Optionen jedes Moduls, etwa die Scorings und Umgebungen von Scoring… und seine Untermodule. Charts & tables klappt ein Untermodul auf, um alles oder nur ein paar Diagramme zu behalten.',
      it: 'Poi le opzioni di ogni modulo, come gli scoring e gli ambienti di Scoring… e i suoi sottomoduli. Charts & tables apre un sottomodulo, per tenerlo tutto o solo alcuni grafici.',
      pt: 'Depois as opções de cada módulo, como os scorings e ambientes do Scoring… e os seus submódulos. Charts & tables abre um submódulo, para ficar com tudo ou só com alguns gráficos.',
    }, do: async (r) => {
      await check(r, '.brt-section-scoring', 'Most Reliable Network');
      await check(r, '.brt-section-scoring', 'Drive - City');
      await tap(r, '.brt-section-scoring .brt-expand');
      await wait(900);
      await r.scroll(300);
      await tap(r, '.brt-section-scoring .brt-expand');
    } },
    { say: {
      en: "Further down come Network Insights, the non-qualified calls, my PPT Designs, and CDR Analysis. This time I'll leave CDR Analysis out... one click, and it's gone.",
      es: 'Más abajo vienen Network Insights, las llamadas no cualificadas, mis PPT Designs y CDR Analysis. Esta vez dejo fuera CDR Analysis… un clic, y fuera.',
      fr: "Plus bas viennent Network Insights, les appels non qualifiés, mes PPT Designs et CDR Analysis. Cette fois je laisse CDR Analysis de côté… un clic, et c'est fait.",
      de: 'Weiter unten kommen Network Insights, die nicht qualifizierten Anrufe, meine PPT Designs und CDR Analysis. Diesmal lasse ich CDR Analysis weg… ein Klick, und weg ist es.',
      it: 'Più in basso ci sono Network Insights, le chiamate non qualificate, i miei PPT Designs e CDR Analysis. Questa volta lascio fuori CDR Analysis… un clic, ed è fatto.',
      pt: 'Mais abaixo vêm o Network Insights, as chamadas não qualificadas, os meus PPT Designs e o CDR Analysis. Desta vez deixo o CDR Analysis de fora… um clique, e pronto.',
    }, do: async (r) => {
      await point(r, '.brt-section-network_insights .brt-section-check');
      await point(r, '.brt-section-designs .brt-section-check');
      await check(r, '.brt-section-dataset_analysis', 'CDR Analysis', false);
    } },

    { section: { title: 'Schedule and Email', text: 'Step 4 · When it runs, and who gets it' },
      do: async (r) => { await r.evaluate("document.querySelector('#rp-step-next').click(); document.querySelector('.rp-editor').scrollIntoView({ block: 'start' }); window.scrollBy(0, -120); true"); } },
    { say: {
      en: "Last step, the schedule. I'd like it every week... on Monday and Friday, at eight in the morning. It runs on the server, even when nobody has the tool open.",
      es: 'Último paso, la programación. Lo quiero cada semana… los lunes y los viernes, a las ocho de la mañana. Se ejecuta en el servidor, aunque nadie tenga la herramienta abierta.',
      fr: "Dernière étape, le planning. Je le veux chaque semaine… le lundi et le vendredi, à huit heures du matin. Il tourne sur le serveur, même quand personne n'a l'outil ouvert.",
      de: 'Letzter Schritt, der Zeitplan. Ich möchte ihn jede Woche… montags und freitags, um acht Uhr morgens. Er läuft auf dem Server, auch wenn niemand das Tool geöffnet hat.',
      it: "Ultimo passaggio, la pianificazione. Lo voglio ogni settimana… il lunedì e il venerdì, alle otto del mattino. Gira sul server, anche quando nessuno ha lo strumento aperto.",
      pt: 'Último passo, o agendamento. Quero-o todas as semanas… à segunda e à sexta, às oito da manhã. Corre no servidor, mesmo quando ninguém tem a ferramenta aberta.',
    }, do: async (r) => {
      await choose(r, '#rp-mode', 'Weekly');
      await toggle(r, '#rp-weekdays input[value="4"]', true, '#rp-weekdays label:has(input[value="4"])');
      await point(r, '#rp-time');
    } },
    { say: {
      en: "I keep both formats, PowerPoint and Word. And with Email it, each run sends the links to view or download the files. Add users picks the recipients from the people of the tool... In this demo I won't send anything, so I'll switch it off again.",
      es: 'Mantengo los dos formatos, PowerPoint y Word. Y con Email it, cada ejecución envía los enlaces para ver o descargar los archivos. Add users elige los destinatarios entre los usuarios de la herramienta… En esta demo no voy a enviar nada, así que lo vuelvo a apagar.',
      fr: "Je garde les deux formats, PowerPoint et Word. Et avec Email it, chaque exécution envoie les liens pour voir ou télécharger les fichiers. Add users choisit les destinataires parmi les utilisateurs de l'outil… Dans cette démo je n'envoie rien, donc je le désactive.",
      de: 'Ich behalte beide Formate, PowerPoint und Word. Mit Email it verschickt jeder Lauf die Links zum Ansehen oder Herunterladen der Dateien. Add users wählt die Empfänger aus den Nutzern des Tools… In dieser Demo verschicke ich nichts, also schalte ich es wieder aus.',
      it: "Tengo entrambi i formati, PowerPoint e Word. E con Email it, ogni esecuzione invia i link per vedere o scaricare i file. Add users sceglie i destinatari tra gli utenti dello strumento… In questa demo non invio nulla, quindi lo spengo di nuovo.",
      pt: 'Mantenho os dois formatos, PowerPoint e Word. E com Email it, cada execução envia os links para ver ou descarregar os ficheiros. Add users escolhe os destinatários entre os utilizadores da ferramenta… Nesta demo não vou enviar nada, por isso volto a desligá-lo.',
    }, do: async (r) => {
      await point(r, 'label:has(#rp-format-word)');
      await toggle(r, '#rp-send-email', true);
      await tap(r, '#rp-add-users');
      await wait(1800);
      await tap(r, '#rp-users-done');
      await toggle(r, '#rp-send-email', false);
    } },
    { say: {
      en: "Save... and there's my new report, with its schedule on its card. The Scheduled chip lists only the reports that run on their own.",
      es: 'Guardo… y ahí está mi nuevo informe, con su programación en la tarjeta. El filtro Scheduled muestra solo los informes que se ejecutan solos.',
      fr: "J'enregistre… et voilà mon nouveau rapport, avec son planning sur sa carte. Le filtre Scheduled ne montre que les rapports qui tournent tout seuls.",
      de: 'Speichern… und da ist mein neuer Bericht, mit seinem Zeitplan auf der Karte. Der Chip Scheduled zeigt nur die Berichte, die von selbst laufen.',
      it: 'Salvo… ed ecco il mio nuovo report, con la pianificazione sulla scheda. Il filtro Scheduled mostra solo i report che partono da soli.',
      pt: 'Guardo… e aí está o meu novo relatório, com o agendamento no cartão. O filtro Scheduled mostra só os relatórios que correm sozinhos.',
    }, do: async (r) => {
      const saved = `fetch('/api/reporting/state', { credentials: 'same-origin' }).then((response) => response.json())
        .then((state) => (state.reports || []).some((item) => item.name === '${NEW_REPORT}'))`;
      for (let attempt = 0; attempt < 3 && !(await r.evaluate(saved)); attempt += 1) {
        await tap(r, '#brt-save');
        await wait(2500);
      }
      console.log('saved', await r.evaluate(saved), await r.evaluate("(document.querySelector('#brt-status')?.innerText || '').slice(0, 200)"));
      await tap(r, '#rp-editor-close');
      await wait(800);
      await quiet(r);
      await tap(r, '.rp-chip', 'Scheduled');
      await wait(800);
      await point(r, '.rp-card .rp-card-name', NEW_REPORT);
    } },
    { say: {
      en: "The three dots of a card duplicate, rename or delete a report. Duplicate is handy to start a variant of one I already like.",
      es: 'Los tres puntos de una tarjeta duplican, renombran o borran un informe. Duplicar viene muy bien para empezar una variante de uno que ya me gusta.',
      fr: "Les trois points d'une carte dupliquent, renomment ou suppriment un rapport. Dupliquer est pratique pour partir d'un rapport qui me plaît déjà.",
      de: 'Die drei Punkte einer Karte duplizieren, benennen um oder löschen einen Bericht. Duplizieren ist praktisch, um eine Variante eines Berichts zu starten, der mir schon gefällt.',
      it: 'I tre puntini di una scheda duplicano, rinominano o eliminano un report. Duplicare è comodo per partire da uno che mi piace già.',
      pt: 'Os três pontos de um cartão duplicam, mudam o nome ou apagam um relatório. Duplicar dá jeito para começar uma variante de um que já me agrada.',
    }, do: async (r) => {
      await mark(r, `[...document.querySelectorAll('.rp-card')].find((card) => card.innerText.includes('${NEW_REPORT}'))?.querySelector('.rp-more summary')`, 'more');
      await tap(r, '[data-demo="more"]');
      await wait(1600);
      await tap(r, '[data-demo="more"]');
      await tap(r, '.rp-chip', 'All');
    } },

    { section: { title: 'Generate in One Click', text: 'It keeps going in the background' },
      do: async (r) => {
        await quiet(r);
        await r.evaluate("(() => { document.querySelector('#rp-tab-reports').click(); const all = [...document.querySelectorAll('.rp-chip')].find((chip) => chip.innerText.trim() === 'All'); if (all) all.click(); window.scrollTo(0, 380); return true; })()");
        await wait(800);
      } },
    { say: {
      en: "This weekly PPT report is the one I send every Monday. I just press Generate... and a dialog shows me each step as it happens.",
      es: 'Este informe semanal de PPT es el que envío cada lunes. Solo pulso Generate… y un diálogo me enseña cada paso según va ocurriendo.',
      fr: "Ce rapport PPT hebdomadaire, c'est celui que j'envoie chaque lundi. J'appuie simplement sur Generate… et une fenêtre me montre chaque étape au fur et à mesure.",
      de: 'Diesen wöchentlichen PPT-Bericht verschicke ich jeden Montag. Ich drücke einfach auf Generate… und ein Dialog zeigt mir jeden Schritt, während er passiert.',
      it: 'Questo report PPT settimanale è quello che invio ogni lunedì. Premo semplicemente Generate… e una finestra mi mostra ogni passaggio man mano che avviene.',
      pt: 'Este relatório semanal de PPT é o que envio todas as segundas-feiras. Basta carregar em Generate… e uma janela mostra-me cada passo à medida que acontece.',
    }, do: async (r) => {
      await mark(r, `(${LIVE_REPORT})?.querySelector('.rp-primary')`, 'generate');
      await tap(r, '[data-demo="generate"]');
      await r.waitFor('#brt-dialog-message');
      await wait(1500);
      await point(r, '#brt-dialog-message');
    } },
    { say: {
      en: "I don't have to wait here. Hide closes the dialog, and the report keeps being generated on the server. If I press Generate on other reports meanwhile, they simply queue up. I'll come back to it in History. And with Reuse generated sections on, anything already generated is reused, so the next run takes seconds.",
      es: 'No tengo que esperar aquí. Hide cierra el diálogo y el informe se sigue generando en el servidor. Si mientras tanto pulso Generate en otros, simplemente se ponen en cola. Luego lo veré en History. Y con Reuse generated sections activado, lo que ya se generó se reutiliza, así que la siguiente ejecución tarda segundos.',
      fr: "Je n'ai pas besoin d'attendre ici. Hide ferme la fenêtre, et le rapport continue de se générer sur le serveur. Si j'appuie sur Generate pour d'autres entre-temps, ils se mettent simplement en file. Je le retrouverai dans History. Et avec Reuse generated sections activé, ce qui est déjà généré est réutilisé, donc l'exécution suivante prend quelques secondes.",
      de: 'Hier muss ich nicht warten. Hide schließt den Dialog, und der Bericht wird auf dem Server weiter erzeugt. Drücke ich in der Zwischenzeit Generate bei anderen, reihen sie sich einfach ein. Ich schaue später in History nach. Und mit Reuse generated sections wird bereits Erzeugtes wiederverwendet, sodass der nächste Lauf nur Sekunden dauert.',
      it: "Non devo aspettare qui. Hide chiude la finestra e il report continua a generarsi sul server. Se nel frattempo premo Generate su altri, si mettono semplicemente in coda. Lo ritroverò in History. E con Reuse generated sections attivo, quello che è già stato generato si riusa, quindi l'esecuzione successiva richiede pochi secondi.",
      pt: 'Não tenho de esperar aqui. Hide fecha a janela e o relatório continua a ser gerado no servidor. Se entretanto carregar em Generate noutros, ficam simplesmente em fila. Volto a ele no History. E com o Reuse generated sections ligado, o que já foi gerado é reutilizado, por isso a execução seguinte leva segundos.',
    }, do: async (r) => { await wait(2500); await tap(r, '#brt-dialog-hide'); await wait(600);
      // Its card is drawn again with every step of the run: the pointer finds it by its name.
      await point(r, '.rp-card .rp-card-name', 'Weekly PPT (@Latest campai');
    } },

    { section: { title: 'History', text: 'Every run, with its files and preview' },
      do: async (r) => {
        await r.evaluate("document.querySelector('#rp-tab-history').click(); window.scrollTo(0, 380); true");
        // The run started a moment ago may end while the preview is open: its "ready" dialog is answered Later at once.
        await r.evaluate("(() => { if (!window.__demoLater) window.__demoLater = setInterval(() => { const later = [...document.querySelectorAll('button')].find((button) => button.innerText.trim() === 'Later' && button.getBoundingClientRect().height > 0); if (later) later.click(); }, 300); return true; })()");
        await wait(1000);
      } },
    { say: {
      en: "History keeps every run, by hand or on its schedule. At the top, the one I just started, with its progress, or its files once it's ready. Below it, the one from this morning, with who started it, how long it took... and its PowerPoint and Word files.",
      es: 'History guarda cada ejecución, manual o programada. Arriba, la que acabo de lanzar, con su progreso, o con sus archivos cuando ya está lista. Debajo, la de esta mañana, con quién la lanzó, cuánto tardó… y sus archivos PowerPoint y Word.',
      fr: "History garde chaque exécution, manuelle ou planifiée. En haut, celle que je viens de lancer, avec son avancement, ou ses fichiers une fois prête. En dessous, celle de ce matin, avec qui l'a lancée, combien de temps elle a pris… et ses fichiers PowerPoint et Word.",
      de: 'History bewahrt jeden Lauf auf, manuell oder geplant. Oben der, den ich gerade gestartet habe, mit seinem Fortschritt, oder seinen Dateien, sobald er fertig ist. Darunter der von heute Morgen, mit wer ihn gestartet hat, wie lange er gedauert hat… und seinen PowerPoint- und Word-Dateien.',
      it: "History conserva ogni esecuzione, manuale o pianificata. In alto, quella che ho appena avviato, con il suo avanzamento, o con i suoi file quando è pronta. Sotto, quella di stamattina, con chi l'ha avviata, quanto ci ha messo… e i suoi file PowerPoint e Word.",
      pt: 'O History guarda cada execução, manual ou agendada. Em cima, a que acabei de lançar, com o progresso, ou com os ficheiros quando estiver pronta. Por baixo, a desta manhã, com quem a lançou, quanto tempo demorou… e os ficheiros PowerPoint e Word.',
    }, do: async (r) => {
      await point(r, '#rp-runs tbody tr');
      // History is drawn again while a run is in progress: the pointer finds the files by their class each time.
      await point(r, '#rp-runs .rp-file');
    } },
    { say: {
      en: "Every column filters like in Excel, by report, status or day. And to read a report online, without downloading anything, I just open its Preview.",
      es: 'Cada columna filtra como en Excel, por informe, estado o día. Y para leer un informe en línea, sin descargar nada, solo abro su Preview.',
      fr: "Chaque colonne filtre comme dans Excel, par rapport, statut ou jour. Et pour lire un rapport en ligne, sans rien télécharger, j'ouvre simplement son Preview.",
      de: 'Jede Spalte filtert wie in Excel, nach Bericht, Status oder Tag. Und um einen Bericht online zu lesen, ohne etwas herunterzuladen, öffne ich einfach seine Preview.',
      it: 'Ogni colonna filtra come in Excel, per report, stato o giorno. E per leggere un report online, senza scaricare nulla, apro semplicemente la sua Preview.',
      pt: 'Cada coluna filtra como no Excel, por relatório, estado ou dia. E para ler um relatório online, sem descarregar nada, basta abrir a sua Preview.',
    }, do: async (r) => {
      await tap(r, '.excel-column-filter-trigger', 'Status');
      await wait(1500);
      // The filter closes with its own Cancel, so the next click reaches the page.
      if (await mark(r, "[...document.querySelectorAll('button')].find((button) => button.innerText.trim() === 'Cancel' && button.getBoundingClientRect().height > 0)", 'cancel-filter')) {
        try { await tap(r, '[data-demo="cancel-filter"]'); } catch (error) { await r.evaluate('document.body.click(); true'); }
      }
      await wait(600);
      await dismissReady(r);
      // History is drawn again while a run is in progress: the run ready is found again just before the click.
      for (let attempt = 0; attempt < 3; attempt += 1) {
        await mark(r, "[...document.querySelectorAll('#rp-runs tbody tr')].find((row) => row.querySelector('.rp-file') && row.querySelector('.rp-preview-action'))?.querySelector('.rp-preview-action')", 'preview');
        try { await tap(r, '[data-demo="preview"]'); } catch (error) { continue; }
        let open = false;
        for (let i = 0; i < 20 && !open; i += 1) { await wait(500); open = await r.evaluate("[...document.querySelectorAll('.presentation-nav-slide')].some((item) => item.getBoundingClientRect().height > 0)"); }
        if (open) break;
      }
      await r.waitFor('.presentation-nav-slide');
      await wait(1500);
    } },
    { say: {
      en: "Its sections are on the left, with every slide. I can jump to any of them, zoom in, play it as a slideshow... or switch to the Word version with one click.",
      es: 'Sus secciones están a la izquierda, con cada diapositiva. Puedo saltar a cualquiera, hacer zoom, pasarlo como presentación… o cambiar a la versión Word con un clic.',
      fr: "Ses sections sont à gauche, avec chaque diapositive. Je peux aller à n'importe laquelle, zoomer, la lancer en diaporama… ou passer à la version Word en un clic.",
      de: 'Links stehen seine Abschnitte mit jeder Folie. Ich kann zu jeder springen, hineinzoomen, sie als Diashow abspielen… oder mit einem Klick zur Word-Version wechseln.',
      it: 'Le sue sezioni sono a sinistra, con ogni slide. Posso saltare a qualsiasi, fare zoom, avviarla come presentazione… o passare alla versione Word con un clic.',
      pt: 'As secções estão à esquerda, com cada diapositivo. Posso saltar para qualquer um, fazer zoom, passá-lo como apresentação… ou mudar para a versão Word com um clique.',
    }, do: async (r) => {
      await dismissReady(r);
      await tap(r, '.presentation-nav-slide[data-slide="4"]');
      await wait(1200);
      await tap(r, '.presentation-step-next');
      await wait(1200);
      await tap(r, '.presentation-dialog button', 'Word');
      await wait(2500);
    } },
    { say: {
      en: 'Every run has its actions: download all its files in one ZIP, rerun it if it failed, stop it while it runs, or delete it. And I can tick several runs to do the same to all of them at once.',
      es: 'Cada ejecución tiene sus acciones: descargar todos sus archivos en un ZIP, relanzarla si falló, detenerla mientras corre o borrarla. Y puedo marcar varias para hacer lo mismo con todas a la vez.',
      fr: "Chaque exécution a ses actions : télécharger tous ses fichiers dans un ZIP, la relancer si elle a échoué, l'arrêter pendant qu'elle tourne, ou la supprimer. Et je peux en cocher plusieurs pour faire de même avec toutes à la fois.",
      de: 'Jeder Lauf hat seine Aktionen: alle Dateien als ZIP herunterladen, ihn neu starten, wenn er fehlgeschlagen ist, ihn stoppen, während er läuft, oder ihn löschen. Und ich kann mehrere anhaken, um dasselbe mit allen auf einmal zu tun.',
      it: 'Ogni esecuzione ha le sue azioni: scaricare tutti i file in un ZIP, rilanciarla se è fallita, fermarla mentre gira o eliminarla. E posso spuntarne diverse per fare lo stesso con tutte insieme.',
      pt: 'Cada execução tem as suas ações: descarregar todos os ficheiros num ZIP, relançá-la se falhou, pará-la enquanto corre ou apagá-la. E posso marcar várias para fazer o mesmo a todas de uma vez.',
    }, do: async (r) => {
      await tap(r, '.presentation-dialog-close');
      await wait(800);
      await dismissReady(r);
      await point(r, '#rp-runs .rp-download');
      await point(r, '#rp-runs-select-all');
      await point(r, '#rp-runs-bulk, #rp-download-selected');
    } },
    { say: {
      en: "And that's Reporting: every module in one document, generated when you want or on its schedule... and every run kept in History, ready to read online.",
      es: 'Y eso es Reporting: todos los módulos en un solo documento, generado cuando quieras o según su programación… y cada ejecución guardada en History, lista para leer en línea.',
      fr: "Et voilà Reporting : tous les modules dans un seul document, généré quand vous voulez ou selon son planning… et chaque exécution gardée dans History, prête à lire en ligne.",
      de: 'Und das ist Reporting: alle Module in einem Dokument, erzeugt wann du willst oder nach Zeitplan… und jeder Lauf in History, bereit zum Online-Lesen.',
      it: 'Ed ecco Reporting: tutti i moduli in un unico documento, generato quando vuoi o secondo la pianificazione… e ogni esecuzione conservata in History, pronta da leggere online.',
      pt: 'E isto é o Reporting: todos os módulos num só documento, gerado quando quiseres ou pelo agendamento… e cada execução guardada no History, pronta a ler online.',
    }, do: async (r) => { await point(r, '#rp-runs tbody tr'); await r.scrollTop(); } },
  ],
};
