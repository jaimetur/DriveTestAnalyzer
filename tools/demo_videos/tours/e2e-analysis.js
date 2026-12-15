// The demo of E2E Analysis (see recorder.js): the dashboards of the Data tests, the gateways of the core network, the radio
// of every second and one test in full, over the sources seeds/e2e-analysis.py loads. Each step says its line (English,
// with the subtitles in other languages) while it does what it shows; a `section` step shows the title card of a section.

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Waits until the dashboard asked for is drawn.
async function drawn(r) {
  const deadline = Date.now() + 120000;
  await wait(400);
  while (Date.now() < deadline) {
    if (await r.evaluate("(() => { const l = document.querySelector('#ep-loading'), s = document.querySelector('#ep-results'); return !!l && l.hidden && !!s && !s.hidden; })()").catch(() => false)) { await wait(500); return; }
    await wait(300);
  }
  throw new Error(`The dashboard was not drawn: ${await r.evaluate("(document.querySelector('#ep-status') || {}).innerText || ''")}`);
}

// Waits until the statistics of a source are loaded.
async function statistics(r) {
  const deadline = Date.now() + 120000;
  while (Date.now() < deadline) {
    if (await r.evaluate("!document.querySelector('#e2-loading') && !!document.querySelector('.e2-panels .e2e-panel')").catch(() => false)) { await wait(500); return; }
    await wait(300);
  }
  throw new Error('The statistics of the source did not load.');
}

// Brings an element to the top of the window, below the sticky header, as a smooth scroll.
async function bring(r, selector, offset = 230) {
  await r.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) throw new Error('Not found: ' + ${JSON.stringify(selector)});
    window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - ${offset}, behavior: 'smooth' }); })()`);
  await wait(1000);
}

// Tags an element found by a script, so that the pointer can go to it.
const mark = (r, find, name) => r.evaluate(`(() => { document.querySelectorAll('[data-demo="${name}"]').forEach((el) => el.removeAttribute('data-demo'));
  const el = ${find}; if (!el) throw new Error('Not found for the demo: ${name}'); el.setAttribute('data-demo', '${name}'); })()`);

const dashboard = async (r, name) => { await bring(r, '#ep-gallery', 240); await r.click(`#ep-gallery [data-view="${name}"]`); await drawn(r); };
// The chart of a KPI, by the start of its title.
const chart = (r, title, name = 'chart') => mark(r, `[...document.querySelectorAll('#ep-charts article')].find((el) => (el.querySelector('h4') || {}).innerText?.startsWith(${JSON.stringify(title)}))`, name);
const evidence = (r, title) => mark(r, `[...document.querySelectorAll('#ep-insight > details')].find((el) => el.querySelector('summary').innerText.startsWith(${JSON.stringify(title)}))`, 'evidence');

// Tags a download carried by LTE and NR at once (both of its lines move), of the operator whose core network is loaded
// too, and returns its JOIN_ID: Test Explorer opens it again later. The first of them in the list, so it is in sight.
const markTestWithBothRadios = (r) => r.evaluate(`(async () => {
  const rows = [...document.querySelectorAll('.e2e-test-list tbody tr')].filter((tr) => tr.cells.length > 3
    && tr.cells[1].innerText.trim() === 'Operator A' && tr.cells[3].innerText.trim() === 'DL');
  const moves = (path) => new Set([...(path?.getAttribute('d') || '').matchAll(/[ML] ?[\\d.-]+[ ,]([\\d.-]+)/g)].map((point) => point[1])).size > 2;
  for (const row of rows.slice(0, 15)) {
    const url = new URL(row.querySelector('a').href); url.searchParams.set('panels', 'true');
    const page = new DOMParser().parseFromString(await (await fetch(url)).text(), 'text/html');
    if (!moves(page.querySelector('.e2e-series-lte')) || !moves(page.querySelector('.e2e-series-nr'))) continue;
    row.querySelector('a').setAttribute('data-demo', 'test');
    return row.cells[0].innerText.trim();
  }
  throw new Error('No download with LTE and NR in the list');
})()`);

module.exports = {
  id: 'e2e-analysis',
  title: 'E2E Analysis',
  order: 8.6,
  accent: '#0F7C8C',
  start: '/e2e-analysis',
  cover: { kicker: 'Module demo', text: 'The whole path of each test: the device, the radio of every second and the core network behind it.' },
  steps: [
    { say: {
      en: "Hi! Let me show you E2E Analysis. When a test is slow, the question is always the same: was it the device, the radio... or the core network? Here I follow the test along its whole path to find out.",
      es: '¡Hola! Te enseño E2E Analysis. Cuando un test va lento, la pregunta es siempre la misma: ¿fue el dispositivo, la radio… o la red troncal? Aquí sigo el test por todo su camino para averiguarlo.',
      fr: "Bonjour ! Je vous montre E2E Analysis. Quand un test est lent, la question est toujours la même : est-ce l'appareil, la radio… ou le cœur de réseau ? Ici, je suis le test sur tout son parcours pour le savoir.",
      de: 'Hallo! Ich zeige dir E2E Analysis. Wenn ein Test langsam ist, lautet die Frage immer gleich: War es das Gerät, der Funk… oder das Kernnetz? Hier verfolge ich den Test auf seinem ganzen Weg, um es herauszufinden.',
      it: 'Ciao! Ti mostro E2E Analysis. Quando un test è lento, la domanda è sempre la stessa: è stato il dispositivo, la radio… o la rete core? Qui seguo il test lungo tutto il suo percorso per scoprirlo.',
      pt: 'Olá! Vou mostrar-te o E2E Analysis. Quando um teste é lento, a pergunta é sempre a mesma: foi o dispositivo, o rádio… ou a rede core? Aqui sigo o teste por todo o seu percurso para descobrir.',
    }, do: async (r) => { await drawn(r); await r.hover('.module-tab-e2e-analysis'); await wait(600); await r.hover('a.e2-mode.e2-sources'); await wait(500); await r.hover('a.e2-mode.e2-performance'); } },

    { section: { title: 'Performance Dashboards', text: 'Eight dashboards, each with its question' },
      do: async (r) => { await bring(r, '#ep-gallery', 240); } },
    { say: {
      en: "These are the dashboards, and each one answers a question. What did the device measure? Do gateways differ? Does signal track speed? I pick the question, and the filters come with me.",
      es: 'Estos son los paneles, y cada uno responde a una pregunta. ¿Qué midió el dispositivo? ¿Hay diferencias entre pasarelas? ¿La velocidad sigue a la señal? Elijo la pregunta, y los filtros vienen conmigo.',
      fr: "Voici les tableaux de bord, et chacun répond à une question. Qu'a mesuré l'appareil ? Les passerelles diffèrent-elles ? Le débit suit-il le signal ? Je choisis la question, et les filtres me suivent.",
      de: 'Das sind die Dashboards, und jedes beantwortet eine Frage. Was hat das Gerät gemessen? Unterscheiden sich die Gateways? Folgt die Geschwindigkeit dem Signal? Ich wähle die Frage, und die Filter kommen mit.',
      it: 'Queste sono le dashboard, e ognuna risponde a una domanda. Cosa ha misurato il dispositivo? I gateway sono diversi tra loro? La velocità segue il segnale? Scelgo la domanda, e i filtri mi seguono.',
      pt: 'Estes são os painéis, e cada um responde a uma pergunta. O que mediu o dispositivo? Há diferenças entre gateways? A velocidade segue o sinal? Escolho a pergunta, e os filtros vêm comigo.',
    }, do: async (r) => { for (const view of ['E2E Overview', 'CDR Performance', 'Core Network', 'Radio & Core Correlation', 'Test Explorer']) { await r.hover(`#ep-gallery [data-view="${view}"]`); await wait(450); } } },
    { say: {
      en: "It opens on the latest campaign, with the completed download tests. I can narrow it by operator, city or NR mode... and these quick filters jump straight to streaming, browsing or ping.",
      es: 'Se abre con la última campaña y los tests de descarga completados. Puedo acotar por operador, ciudad o NR mode… y estos filtros rápidos saltan directamente a streaming, navegación o ping.',
      fr: "Il s'ouvre sur la dernière campagne, avec les tests de téléchargement terminés. Je peux affiner par opérateur, ville ou mode NR… et ces filtres rapides mènent directement au streaming, à la navigation ou au ping.",
      de: 'Es öffnet sich mit der neuesten Kampagne und den abgeschlossenen Download-Tests. Ich kann nach Betreiber, Stadt oder NR-Modus eingrenzen… und diese Schnellfilter springen direkt zu Streaming, Browsing oder Ping.',
      it: "Si apre sull'ultima campagna, con i test di download completati. Posso restringere per operatore, città o modalità NR… e questi filtri rapidi portano subito a streaming, navigazione o ping.",
      pt: 'Abre na última campanha, com os testes de download concluídos. Posso restringir por operador, cidade ou modo NR… e estes filtros rápidos saltam diretamente para streaming, navegação ou ping.',
    }, do: async (r) => { await bring(r, '#ep-form', 230); await r.hover('#ep-active'); await wait(500); await r.hover('#ep-primary .e2-field', 'City'); await wait(500); await r.hover('#ep-streaming'); await wait(400); await r.hover('#ep-city-drive'); } },
    { say: {
      en: "The Overview gives the medians of everything we could measure... throughput, access times, signal, and also the core. And every chart says how many tests are behind each bar.",
      es: 'El Overview da las medianas de todo lo que se pudo medir… velocidad, tiempos de acceso, señal, y también la red troncal. Y cada gráfico dice cuántos tests hay detrás de cada barra.',
      fr: "L'Overview donne les médianes de tout ce qu'on a pu mesurer… débit, temps d'accès, signal, et aussi le cœur de réseau. Et chaque graphique indique combien de tests se cachent derrière chaque barre.",
      de: 'Der Overview zeigt die Mediane von allem, was gemessen werden konnte… Durchsatz, Zugriffszeiten, Signal und auch das Kernnetz. Und jedes Diagramm sagt, wie viele Tests hinter jedem Balken stehen.',
      it: "L'Overview dà le mediane di tutto ciò che si è potuto misurare… velocità, tempi di accesso, segnale e anche la rete core. E ogni grafico dice quanti test ci sono dietro ogni barra.",
      pt: 'O Overview dá as medianas de tudo o que se conseguiu medir… velocidade, tempos de acesso, sinal, e também a rede core. E cada gráfico diz quantos testes há por trás de cada barra.',
    }, do: async (r) => { await bring(r, '#ep-charts', 230); await chart(r, 'Throughput (Mbps)'); await r.hover('[data-demo="chart"] .ep-breakdown'); await wait(700); await r.scroll(500); await r.scroll(500); } },

    { section: { title: 'What the device measured', text: 'The whole distribution, not just the average' },
      do: async (r) => { await dashboard(r, 'CDR Performance'); await bring(r, '#ep-charts', 230); } },
    { say: {
      en: "CDR Performance draws the whole distribution: one curve per operator, in its own colour. The further right, the faster. I point at a curve to read it... and underneath are the percentiles.",
      es: 'CDR Performance dibuja la distribución completa: una curva por operador, con su color. Cuanto más a la derecha, más rápido. Paso el ratón por una curva para leerla… y debajo están los percentiles.',
      fr: "CDR Performance trace toute la distribution : une courbe par opérateur, dans sa couleur. Plus elle est à droite, plus c'est rapide. Je survole une courbe pour la lire… et en dessous se trouvent les percentiles.",
      de: 'CDR Performance zeichnet die ganze Verteilung: eine Kurve pro Betreiber, in seiner Farbe. Je weiter rechts, desto schneller. Ich fahre über eine Kurve, um sie abzulesen… und darunter stehen die Perzentile.',
      it: 'CDR Performance disegna tutta la distribuzione: una curva per operatore, con il suo colore. Più è a destra, più è veloce. Passo il mouse su una curva per leggerla… e sotto ci sono i percentili.',
      pt: 'O CDR Performance desenha a distribuição toda: uma curva por operador, com a sua cor. Quanto mais à direita, mais rápido. Passo o rato por uma curva para a ler… e por baixo estão os percentis.',
    }, do: async (r) => { await chart(r, 'Throughput (Mbps)'); await r.hover('[data-demo="chart"] svg'); await wait(600); await r.moveTo(r.pointer.x + 60, r.pointer.y - 40); await wait(600); await r.click('[data-demo="chart"] details > summary', 'Percentiles'); await wait(500); } },
    { say: {
      en: "And I can group by almost anything. In Advanced comparison I switch from operator to NR mode... apply... and now every chart compares NSA with SA.",
      es: 'Y puedo agrupar casi por cualquier cosa. En Advanced comparison cambio de operador a NR mode… aplico… y ahora todos los gráficos comparan NSA con SA.',
      fr: "Et je peux regrouper par presque tout. Dans Advanced comparison, je passe de l'opérateur au NR mode… j'applique… et maintenant tous les graphiques comparent NSA et SA.",
      de: 'Und ich kann nach fast allem gruppieren. In Advanced comparison wechsle ich vom Betreiber zum NR mode… anwenden… und jetzt vergleicht jedes Diagramm NSA mit SA.',
      it: "E posso raggruppare per quasi qualunque cosa. In Advanced comparison passo dall'operatore all'NR mode… applico… e ora ogni grafico confronta NSA con SA.",
      pt: 'E posso agrupar por quase tudo. Em Advanced comparison mudo de operador para NR mode… aplico… e agora todos os gráficos comparam NSA com SA.',
    }, do: async (r) => {
      await bring(r, '#ep-form', 230);
      await r.click('#ep-advanced > summary');
      await mark(r, "document.querySelector('#ep-split').closest('.e2-field').querySelector('.multiselect-trigger')", 'split');
      await r.click('[data-demo="split"]');
      await r.click('.multiselect-menu .multiselect-option', 'NR mode');
      await r.click('#ep-apply');
      await drawn(r);
      await bring(r, '#ep-charts', 230);
      await chart(r, 'Throughput (Mbps)');
      await r.hover('[data-demo="chart"] svg');
    } },

    { section: { title: 'Core Network', text: 'Is it the radio, or the gateway?' },
      do: async (r) => {
        await bring(r, '#ep-form', 230);
        await r.evaluate("(() => { const s = document.querySelector('#ep-split'); for (const o of s.options) o.selected = o.value === 'Operator'; s.dispatchEvent(new Event('change', { bubbles: true })); s.dispatchEvent(new Event('multiselect:options-updated')); document.querySelector('#ep-advanced').open = false; })()");
        await dashboard(r, 'Core Network'); await bring(r, '#ep-charts', 230);
      } },
    { say: {
      en: "Now the part you can't see from the device. Core Network compares the packet gateways that carried these tests: the first round trip to the server, the one to the user, the handovers... each with its curve.",
      es: 'Ahora la parte que no se ve desde el dispositivo. Core Network compara las pasarelas que llevaron estos tests: el primer viaje de ida y vuelta al servidor, el del usuario, los traspasos… cada uno con su curva.',
      fr: "Maintenant, la partie invisible depuis l'appareil. Core Network compare les passerelles qui ont transporté ces tests : le premier aller-retour vers le serveur, celui vers l'utilisateur, les handovers… chacun avec sa courbe.",
      de: 'Jetzt der Teil, den man vom Gerät aus nicht sieht. Core Network vergleicht die Gateways, über die diese Tests liefen: die erste Umlaufzeit zum Server, die zum Nutzer, die Handover… jeweils mit ihrer Kurve.',
      it: "Ora la parte che dal dispositivo non si vede. Core Network confronta i gateway che hanno trasportato questi test: il primo tempo di andata e ritorno verso il server, quello verso l'utente, gli handover… ognuno con la sua curva.",
      pt: 'Agora a parte que não se vê a partir do dispositivo. O Core Network compara os gateways que transportaram estes testes: o primeiro tempo de ida e volta ao servidor, o do utilizador, os handovers… cada um com a sua curva.',
    }, do: async (r) => { await chart(r, 'Initial TCP RTT · server'); await r.hover('[data-demo="chart"] svg'); await wait(900); await chart(r, 'Initial TCP RTT · user', 'chart2'); await r.hover('[data-demo="chart2"] svg'); await wait(700); await r.scroll(500); } },
    { say: {
      en: "Performance by PCG puts it in figures. And look: one gateway in the north stays well below the other two, with a round trip twice as long.",
      es: 'Performance by PCG lo pone en cifras. Y fíjate: una pasarela del norte se queda muy por debajo de las otras dos, con un viaje de ida y vuelta el doble de largo.',
      fr: "Performance by PCG le met en chiffres. Et regardez : une passerelle du nord reste bien en dessous des deux autres, avec un aller-retour deux fois plus long.",
      de: 'Performance by PCG bringt es in Zahlen. Und schau: Ein Gateway im Norden bleibt deutlich unter den anderen beiden, mit einer doppelt so langen Umlaufzeit.',
      it: 'Performance by PCG lo mette in cifre. E guarda: un gateway del nord resta ben al di sotto degli altri due, con un tempo di andata e ritorno doppio.',
      pt: 'O Performance by PCG põe isso em números. E repara: um gateway do norte fica bem abaixo dos outros dois, com um tempo de ida e volta duas vezes maior.',
    }, do: async (r) => { await bring(r, '#ep-context', 230); await evidence(r, 'Performance by PCG'); await r.click('[data-demo="evidence"] > summary'); await wait(500); await bring(r, '[data-demo="evidence"]', 240); await r.hover('[data-demo="evidence"] tbody tr', 'PCG-NORTH-02'); } },
    { say: {
      en: "But is that fair? It could just be serving worse areas. So this table compares them only within the same city, technology, carriers and signal. And it's honest about it: an amber row means too few tests to be sure, so I'd add more campaigns.",
      es: 'Pero ¿es justo? Podría ser que atendiera peores zonas. Por eso esta tabla las compara solo con la misma ciudad, tecnología, portadoras y señal. Y es sincera: una fila en ámbar avisa de que hay pocos tests para estar seguros, así que yo añadiría más campañas.',
      fr: "Mais est-ce équitable ? Elle dessert peut-être simplement de moins bonnes zones. Alors ce tableau ne les compare qu'à ville, technologie, porteuses et signal égaux. Et il est honnête : une ligne ambre signale trop peu de tests pour en être sûr, j'ajouterais donc des campagnes.",
      de: 'Aber ist das fair? Vielleicht versorgt es einfach schlechtere Gebiete. Deshalb vergleicht diese Tabelle nur bei gleicher Stadt, Technologie, gleichen Trägern und gleichem Signal. Und sie ist ehrlich: Eine gelbe Zeile heißt zu wenige Tests, um sicher zu sein, also würde ich weitere Kampagnen hinzunehmen.',
      it: 'Ma è giusto? Magari serve solo zone peggiori. Per questo la tabella li confronta solo a parità di città, tecnologia, portanti e segnale. Ed è onesta: una riga ambra avvisa che i test sono troppo pochi per esserne sicuri, quindi aggiungerei altre campagne.',
      pt: 'Mas será justo? Pode simplesmente servir zonas piores. Por isso esta tabela só os compara com a mesma cidade, tecnologia, portadoras e sinal. E é honesta: uma linha âmbar avisa que há poucos testes para ter a certeza, por isso eu juntaria mais campanhas.',
    }, do: async (r) => { await evidence(r, 'Comparable radio conditions'); await r.click('[data-demo="evidence"] > summary'); await wait(500); await bring(r, '[data-demo="evidence"]', 240); await r.hover('[data-demo="evidence"] thead th', 'Band start'); await wait(600); await r.hover('[data-demo="evidence"] thead th', 'P50 Mbps'); } },

    { section: { title: 'Every second of the radio', text: 'Data Sources & Statistics: Smart Orchestrator' },
      do: async (r) => { await r.scrollTop(); await r.click('a.e2-mode.e2-sources'); await r.settle(); await r.dismissNotices(); await statistics(r); await bring(r, '.e2-panels', 230); } },
    { say: {
      en: "The other half of the module shows the sources themselves. Smart Orchestrator brings the radio of every second of the capacity tests... and first of all, how many tests have it, per campaign and operator.",
      es: 'La otra mitad del módulo enseña las propias fuentes. Smart Orchestrator trae la radio de cada segundo de los tests de capacidad… y lo primero, cuántos tests la tienen, por campaña y operador.',
      fr: "L'autre moitié du module montre les sources elles-mêmes. Smart Orchestrator apporte la radio de chaque seconde des tests de capacité… et d'abord, combien de tests l'ont, par campagne et opérateur.",
      de: 'Die andere Hälfte des Moduls zeigt die Quellen selbst. Smart Orchestrator liefert den Funk jeder Sekunde der Kapazitätstests… und zuerst, wie viele Tests ihn haben, pro Kampagne und Betreiber.',
      it: "L'altra metà del modulo mostra le fonti stesse. Smart Orchestrator porta la radio di ogni secondo dei test di capacità… e prima di tutto, quanti test ce l'hanno, per campagna e operatore.",
      pt: 'A outra metade do módulo mostra as próprias fontes. O Smart Orchestrator traz o rádio de cada segundo dos testes de capacidade… e antes de mais, quantos testes o têm, por campanha e operador.',
    }, do: async (r) => { await r.hover('.e2e-figures > div'); await wait(700); await r.hover('.e2-panels .e2e-bar-cell'); await wait(700); } },
    { say: {
      en: "Then the KPIs by operator and direction, and what each carrier really gives: the primary one, every secondary one, and 5G on top.",
      es: 'Después, los KPIs por operador y sentido, y lo que da de verdad cada portadora: la primaria, cada secundaria, y el 5G encima.',
      fr: "Ensuite les KPIs par opérateur et par sens, et ce que chaque porteuse donne réellement : la principale, chacune des secondaires, et la 5G par-dessus.",
      de: 'Dann die KPIs pro Betreiber und Richtung und was jeder Träger wirklich bringt: der primäre, jeder sekundäre und 5G obendrauf.',
      it: "Poi i KPI per operatore e direzione, e quanto dà davvero ogni portante: la primaria, ogni secondaria, e il 5G in aggiunta.",
      pt: 'Depois os KPIs por operador e sentido, e o que cada portadora dá de facto: a primária, cada secundária, e o 5G por cima.',
    }, do: async (r) => { await mark(r, "[...document.querySelectorAll('.e2-panels .e2e-panel')].find((el) => /Each Second By Operator/.test(el.innerText))", 'kpis'); await bring(r, '[data-demo="kpis"]', 230); await r.hover('[data-demo="kpis"] tbody tr'); await wait(800); await bring(r, '.e2e-carriers', 220); await r.hover('.e2e-carriers .e2e-carrier-row', 'NR PCC'); } },
    { say: {
      en: "And this is my favourite part. I click one test... and there it is, second by second: the total, LTE in blue, 5G in orange, with the signal underneath. You can see exactly when it dropped.",
      es: 'Y esta es mi parte favorita. Hago clic en un test… y ahí está, segundo a segundo: el total, LTE en azul, 5G en naranja, con la señal debajo. Se ve exactamente cuándo cayó.',
      fr: "Et voici ma partie préférée. Je clique sur un test… et le voilà, seconde par seconde : le total, la LTE en bleu, la 5G en orange, avec le signal en dessous. On voit exactement quand il a chuté.",
      de: 'Und das ist mein Lieblingsteil. Ich klicke auf einen Test… und da ist er, Sekunde für Sekunde: die Summe, LTE in Blau, 5G in Orange, mit dem Signal darunter. Man sieht genau, wann er eingebrochen ist.',
      it: "E questa è la mia parte preferita. Clicco su un test… ed eccolo, secondo per secondo: il totale, LTE in blu, 5G in arancione, con il segnale sotto. Si vede esattamente quando è calato.",
      pt: 'E esta é a minha parte favorita. Clico num teste… e aí está, segundo a segundo: o total, LTE a azul, 5G a laranja, com o sinal por baixo. Vê-se exatamente quando caiu.',
    }, do: async (r) => {
      r.demoTest = await markTestWithBothRadios(r);
      await r.click('[data-demo="test"]');
      await r.waitFor('svg.e2e-series', 120000); await r.settle();
      await bring(r, 'svg.e2e-series', 260);
      await r.hover('svg.e2e-series'); await wait(500); await r.moveTo(r.pointer.x + 260, r.pointer.y); await wait(600);
    } },

    { section: { title: 'Every event of the core', text: 'Data Sources & Statistics: TMA Logs' },
      do: async (r) => { await r.scrollTop(); await r.click('a.e2-source.e2-tma-logs'); await r.settle(); await statistics(r); await bring(r, '.e2-panels', 230); } },
    { say: {
      en: "TMA Logs is the same idea for the core. How many tests have their gateway report, their mobility and their sessions... how many handovers failed, and the causes behind them, the most frequent first.",
      es: 'TMA Logs es la misma idea para la red troncal. Cuántos tests tienen su informe de pasarela, su movilidad y sus sesiones… cuántos traspasos fallaron, y las causas, la más frecuente primero.',
      fr: "TMA Logs, c'est la même idée pour le cœur de réseau. Combien de tests ont leur rapport de passerelle, leur mobilité et leurs sessions… combien de handovers ont échoué, et leurs causes, la plus fréquente en premier.",
      de: 'TMA Logs ist dieselbe Idee für das Kernnetz. Wie viele Tests ihren Gateway-Bericht, ihre Mobilität und ihre Sitzungen haben… wie viele Handover fehlschlugen, und die Ursachen dafür, die häufigste zuerst.',
      it: 'TMA Logs è la stessa idea per la rete core. Quanti test hanno il report del gateway, la mobilità e le sessioni… quanti handover sono falliti, e le cause, la più frequente per prima.',
      pt: 'O TMA Logs é a mesma ideia para a rede core. Quantos testes têm o relatório do gateway, a mobilidade e as sessões… quantos handovers falharam, e as causas, a mais frequente primeiro.',
    }, do: async (r) => { await r.hover('.e2e-figures > div'); await wait(700); await mark(r, "[...document.querySelectorAll('.e2-panels .e2e-panel')].find((el) => /Mobility During The Tests/.test(el.innerText))", 'amf'); await bring(r, '[data-demo="amf"]', 230); await r.hover('[data-demo="amf"] tbody tr'); await wait(700); await r.hover('[data-demo="amf"] .e2e-failures tbody tr'); } },
    { say: {
      en: "Here too, one click opens a test: every event of its SIM, in order, with the result, the cause and the node. The failed ones are in red... that's usually where the story is.",
      es: 'Aquí también, un clic abre un test: todos los eventos de su SIM, en orden, con el resultado, la causa y el nodo. Los fallidos salen en rojo… y ahí suele estar la historia.',
      fr: "Ici aussi, un clic ouvre un test : chaque événement de sa SIM, dans l'ordre, avec le résultat, la cause et le nœud. Les échecs sont en rouge… et c'est souvent là que tout se joue.",
      de: 'Auch hier öffnet ein Klick einen Test: jedes Ereignis seiner SIM, der Reihe nach, mit Ergebnis, Ursache und Knoten. Die fehlgeschlagenen sind rot… und genau da steckt meist die Geschichte.',
      it: 'Anche qui, un clic apre un test: ogni evento della sua SIM, in ordine, con il risultato, la causa e il nodo. Quelli falliti sono in rosso… e di solito la storia è lì.',
      pt: 'Aqui também, um clique abre um teste: todos os eventos do seu SIM, por ordem, com o resultado, a causa e o nó. Os falhados aparecem a vermelho… e é normalmente aí que está a história.',
    }, do: async (r) => {
      await mark(r, "document.querySelector('#tma-test-detail .e2e-test-list tbody a')", 'event');
      await r.click('[data-demo="event"]');
      await r.waitFor('.e2e-events tbody tr', 120000); await r.settle();
      await bring(r, '#tma-test-detail', 230);
      await r.hover('.e2e-events tbody tr.is-failed');
      await wait(500);
    } },

    { section: { title: 'One test, in full', text: 'Test Explorer: the device, the radio and the core together' },
      do: async (r) => { await r.goto('/e2e-analysis'); await r.dismissNotices(); await drawn(r); await r.evaluate("document.querySelector('#ep-http').click()"); await drawn(r); await dashboard(r, 'Test Explorer'); await bring(r, '#ep-explorer', 230); } },
    { say: {
      en: "Back in the dashboards, Test Explorer puts it all together. I paste the JOIN ID of a test, search... and open it: its speed, its gateway, its radio second by second, and its core events, in one window.",
      es: 'De vuelta en los paneles, Test Explorer lo junta todo. Pego el JOIN ID de un test, busco… y lo abro: su velocidad, su pasarela, su radio segundo a segundo y sus eventos de la red troncal, en una sola ventana.',
      fr: "De retour dans les tableaux de bord, Test Explorer réunit tout. Je colle le JOIN ID d'un test, je cherche… et je l'ouvre : son débit, sa passerelle, sa radio seconde par seconde et ses événements du cœur, dans une seule fenêtre.",
      de: 'Zurück in den Dashboards bringt Test Explorer alles zusammen. Ich füge die JOIN ID eines Tests ein, suche… und öffne ihn: seine Geschwindigkeit, sein Gateway, sein Funk Sekunde für Sekunde und seine Kernnetz-Ereignisse, in einem Fenster.',
      it: 'Di nuovo nelle dashboard, Test Explorer mette tutto insieme. Incollo il JOIN ID di un test, cerco… e lo apro: la sua velocità, il suo gateway, la sua radio secondo per secondo e i suoi eventi del core, in una sola finestra.',
      pt: 'De volta aos painéis, o Test Explorer junta tudo. Colo o JOIN ID de um teste, procuro… e abro-o: a velocidade, o gateway, o rádio segundo a segundo e os eventos da rede core, numa só janela.',
    }, do: async (r) => {
      if (r.demoTest) { await r.type('#ep-search', r.demoTest); await r.click('#ep-find'); await drawn(r); await bring(r, '#ep-explorer', 230); }
      await r.click('#ep-rows tbody button', 'View');
      await r.waitFor('#ep-detail[open] .ep-facts');
      await r.hover('#ep-detail .ep-facts > div'); await wait(900);
      await r.evaluate("(() => { const d = document.querySelector('#ep-detail'); const s = d.querySelector('svg.e2e-series'); if (s) d.scrollTo({ top: s.offsetTop - 90, behavior: 'smooth' }); })()");
      await wait(2600);
      await r.evaluate("(() => { const d = document.querySelector('#ep-detail'); const t = [...d.querySelectorAll('h4')].find((h) => h.innerText.startsWith('Core')); if (t) d.scrollTo({ top: t.offsetTop - 60, behavior: 'smooth' }); })()");
      await wait(2200);
    } },

    { section: { title: 'Share it', text: 'PowerPoint, CSV and the quarterly report' },
      do: async (r) => { await r.evaluate("document.querySelector('#ep-detail').close()"); await r.evaluate("document.querySelector('#ep-search').value = ''"); await dashboard(r, 'CDR Performance'); await bring(r, '#ep-context', 230); } },
    { say: {
      en: "To share it, Export PowerPoint. I tick the dashboards I want... and before exporting, it tells me how many slides and charts there will be, and the title of each one.",
      es: 'Para compartirlo, Export PowerPoint. Marco los paneles que quiero… y antes de exportar me dice cuántas diapositivas y gráficos habrá, y el título de cada una.',
      fr: "Pour le partager, Export PowerPoint. Je coche les tableaux de bord voulus… et avant d'exporter, il m'indique combien de diapositives et de graphiques il y aura, et le titre de chacune.",
      de: 'Zum Teilen: Export PowerPoint. Ich hake die gewünschten Dashboards an… und vor dem Export sagt es mir, wie viele Folien und Diagramme es werden, und den Titel jeder einzelnen.',
      it: 'Per condividerlo, Export PowerPoint. Spunto le dashboard che voglio… e prima di esportare mi dice quante slide e quanti grafici ci saranno, e il titolo di ognuna.',
      pt: 'Para partilhar, Export PowerPoint. Marco os painéis que quero… e antes de exportar diz-me quantos diapositivos e gráficos haverá, e o título de cada um.',
    }, do: async (r) => {
      await r.click('#ep-ppt');
      await r.waitFor('#ep-builder[open] #ep-dashboards');
      // (The preview moves the dialog when it is drawn: the dashboard is ticked once it is there.)
      await r.waitFor('#ep-preview strong', 60000); await wait(800);
      await r.click('#ep-dashboards label', 'Core Network'); await wait(1500);
      await r.waitFor('#ep-preview strong', 60000);
      await r.hover('#ep-preview strong'); await wait(600);
      await r.click('#ep-preview details > summary'); await wait(900);
    } },
    { say: {
      en: "And every quarter, the full report of the main cities can generate itself in Reporting. That's E2E Analysis: from the curve to the test, and from the test to the part of the network that held it back.",
      es: 'Y cada trimestre, el informe completo de las ciudades principales se puede generar solo en Reporting. Eso es E2E Analysis: de la curva al test, y del test a la parte de la red que lo frenó.',
      fr: "Et chaque trimestre, le rapport complet des grandes villes peut se générer tout seul dans Reporting. Voilà E2E Analysis : de la courbe au test, et du test à la partie du réseau qui l'a freiné.",
      de: 'Und jedes Quartal kann sich der vollständige Bericht der wichtigsten Städte in Reporting selbst erstellen. Das ist E2E Analysis: von der Kurve zum Test, und vom Test zu dem Teil des Netzes, der ihn gebremst hat.',
      it: "E ogni trimestre, il report completo delle città principali può generarsi da solo in Reporting. Questo è E2E Analysis: dalla curva al test, e dal test alla parte di rete che l'ha frenato.",
      pt: 'E todos os trimestres, o relatório completo das principais cidades pode gerar-se sozinho no Reporting. Isto é o E2E Analysis: da curva ao teste, e do teste à parte da rede que o travou.',
    }, do: async (r) => { await r.evaluate("document.querySelector('#ep-builder').close()"); await wait(600); await r.scrollTop(); await r.hover('.module-tab-report-jobs'); } },
  ],
};
