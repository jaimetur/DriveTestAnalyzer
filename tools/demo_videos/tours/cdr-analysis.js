// The demo of CDR Analysis (see recorder.js). Each step says its line (English, with the subtitles in other languages)
// while it does what it shows; a `section` step shows the title card of a section with the music alone.

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const scrollToElement = (selector, offset = 250) => `(() => { const el = document.querySelector(${JSON.stringify(selector)});
  window.scrollTo(0, el.getBoundingClientRect().top + scrollY - ${offset}); })()`;

// A native select changed as a person would: the pointer goes to it, then the first option whose text contains
// ``optionText`` is chosen.
async function choose(r, selector, optionText, nth = 0) {
  await r.evaluate(`(() => { const select = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => el.offsetParent)[${nth}];
    select.scrollIntoView({ block: 'center', behavior: 'smooth' }); })()`);
  await wait(700);
  const point = await r.evaluate(`(() => { const select = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => el.offsetParent)[${nth}];
    const box = select.getBoundingClientRect(); return { x: Math.round(box.left + Math.min(box.width / 2, 160)), y: Math.round(box.top + box.height / 2) }; })()`);
  await r.moveTo(point.x, point.y);
  await wait(400);
  await r.evaluate(`(() => { const select = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => el.offsetParent)[${nth}];
    const option = [...select.options].find((item) => item.text.includes(${JSON.stringify(optionText)}));
    select.value = option.value; select.dispatchEvent(new Event('input', { bubbles: true })); select.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  await wait(900);
}

const FILTERS = '#datasets-analysis-filters-form';

module.exports = {
  id: 'cdr-analysis',
  title: 'CDR Analysis',
  order: 3,
  accent: '#1F6FBF',
  start: '/datasets-analysis',
  cover: { kicker: 'Module demo', text: 'The KPIs of one CDR: distributions, benchmarks and percentiles, filtered and exported in seconds.' },
  steps: [
    { say: {
      en: "Hi! Let me show you CDR Analysis. It's where I answer quick questions about one CDR: how its KPIs are distributed, how the operators compare... and what's behind the numbers.",
      es: '¡Hola! Te enseño CDR Analysis. Aquí respondo preguntas rápidas sobre un CDR: cómo se distribuyen sus KPIs, cómo se comparan los operadores… y qué hay detrás de las cifras.',
      fr: "Bonjour ! Je vous montre CDR Analysis. C'est là que je réponds à des questions rapides sur un CDR : comment ses KPIs se répartissent, comment les opérateurs se comparent… et ce qu'il y a derrière les chiffres.",
      de: 'Hallo! Ich zeige dir CDR Analysis. Hier beantworte ich schnelle Fragen zu einem CDR: wie seine KPIs verteilt sind, wie sich die Betreiber vergleichen… und was hinter den Zahlen steckt.',
      it: "Ciao! Ti mostro CDR Analysis. È qui che rispondo a domande veloci su un CDR: come si distribuiscono i suoi KPI, come si confrontano gli operatori… e cosa c'è dietro i numeri.",
      pt: 'Olá! Vou mostrar-te o CDR Analysis. É aqui que respondo a perguntas rápidas sobre um CDR: como se distribuem os seus KPIs, como se comparam os operadores… e o que está por trás dos números.',
    }, do: async (r) => { await r.hover('a', 'One CDR'); await wait(900); await r.hover('a', 'Route Comparison'); } },

    { section: { title: 'Pick a CDR', text: 'Any processed Data, Voice or Speech CDR' },
      do: async (r) => { await r.evaluate(scrollToElement('#datasets-analysis-dataset-form', 330)); } },
    { say: {
      en: "First I choose the CDR. The Input Type narrows the list, so I pick Data... then the NSA Data CDR of the latest campaign, and open it.",
      es: 'Primero elijo el CDR. El Input Type acota la lista, así que elijo Data… luego el CDR de Data NSA de la última campaña, y lo abro.',
      fr: "D'abord je choisis le CDR. L'Input Type réduit la liste, je prends donc Data… puis le CDR Data NSA de la dernière campagne, et je l'ouvre.",
      de: 'Zuerst wähle ich den CDR. Der Input Type grenzt die Liste ein, also nehme ich Data… dann den NSA-Data-CDR der letzten Kampagne, und öffne ihn.',
      it: "Prima scelgo il CDR. L'Input Type restringe l'elenco, quindi scelgo Data… poi il CDR Data NSA dell'ultima campagna, e lo apro.",
      pt: 'Primeiro escolho o CDR. O Input Type restringe a lista, por isso escolho Data… depois o CDR de Data NSA da última campanha, e abro-o.',
    }, do: async (r) => {
      await choose(r, 'select[data-input-kind-select]', 'CDR-Data');
      // (The list of the CDRs, by campaign and stage, newest first.)
      await r.click('.cdr-source-single > button'); await wait(700);
      await r.click('#cdr-analysis-options label[title*="Data_NSA"]'); await wait(700);
      await r.click('#datasets-analysis-dataset-form button', 'Open Dataset');
      await r.settle(); await r.waitFor(`${FILTERS} button[type="submit"]`); await wait(800);
      await r.evaluate(scrollToElement('#datasets-analysis-dataset-form', 330));
    } },
    { say: {
      en: "The analysis shows straight away. Up top, the CDR itself: its rows and columns, who uploaded it... and below, the global figures: the tests, the operators, the success and failure rates.",
      es: 'El análisis aparece enseguida. Arriba, el propio CDR: sus filas y columnas, quién lo subió… y debajo, las cifras globales: los tests, los operadores, las tasas de éxito y de fallo.',
      fr: "L'analyse s'affiche tout de suite. En haut, le CDR lui-même : ses lignes et colonnes, qui l'a importé… et en dessous, les chiffres globaux : les tests, les opérateurs, les taux de succès et d'échec.",
      de: 'Die Analyse erscheint sofort. Oben der CDR selbst: Zeilen und Spalten, wer ihn hochgeladen hat… und darunter die Gesamtzahlen: die Tests, die Betreiber, die Erfolgs- und Fehlerquoten.',
      it: "L'analisi compare subito. In alto, il CDR stesso: righe e colonne, chi l'ha caricato… e sotto, i dati globali: i test, gli operatori, i tassi di successo e di errore.",
      pt: 'A análise aparece logo. Em cima, o próprio CDR: as linhas e colunas, quem o carregou… e em baixo, os números globais: os testes, os operadores, as taxas de sucesso e de falha.',
    }, do: async (r) => { await r.hover('article', 'Rows'); await wait(900); await r.scroll(700); await wait(600); } },

    { section: { title: 'Metrics and filters', text: 'Keep what matters, then Update Analysis' },
      do: async (r) => { await r.evaluate(scrollToElement(FILTERS, 260)); } },
    { say: {
      en: "On the right are the Analysis Controls. Every metric the CDR has is selected by default... I'll keep just the Mean Data Rate and the LTE RSRP.",
      es: 'A la derecha están los Analysis Controls. Todas las métricas del CDR están seleccionadas por defecto… Me quedo solo con el Mean Data Rate y el RSRP de LTE.',
      fr: "À droite se trouvent les Analysis Controls. Toutes les métriques du CDR sont sélectionnées par défaut… Je ne garde que le Mean Data Rate et le RSRP LTE.",
      de: 'Rechts sind die Analysis Controls. Alle Metriken des CDR sind standardmäßig ausgewählt… Ich behalte nur die Mean Data Rate und den LTE-RSRP.',
      it: "A destra ci sono gli Analysis Controls. Tutte le metriche del CDR sono selezionate per default… Tengo solo il Mean Data Rate e l'RSRP LTE.",
      pt: 'À direita estão os Analysis Controls. Todas as métricas do CDR estão selecionadas por predefinição… Fico só com o Mean Data Rate e o RSRP de LTE.',
    }, do: async (r) => {
      const shell = `${FILTERS} select[name="metric"] + .multiselect-shell`;
      await r.click(`${shell} .multiselect-trigger`); await wait(900);
      await r.click(`${shell} .multiselect-action`); await wait(500);
      const some = await r.evaluate(`[...document.querySelectorAll('${shell} .multiselect-option input')].some((el) => el.checked)`);
      if (some) { await r.click(`${shell} .multiselect-action`); await wait(500); }
      await r.click(`${shell} .multiselect-option`, 'Mean_Data_Rate'); await wait(500);
      await r.click(`${shell} .multiselect-option`, 'LTE_PCell_RSRP_Avg'); await wait(500);
      await r.click(`${shell} .multiselect-trigger`); await wait(600);
    } },
    { say: {
      en: "The filters follow a fixed order: Operator, vendor, region, city, test name... each listing only the values found in this CDR. Let me compare just Operator A and Operator C... and press Update Analysis.",
      es: 'Los filtros siguen un orden fijo: Operator, vendor, región, ciudad, nombre del test… y cada uno lista solo los valores de este CDR. Voy a comparar solo Operator A y Operator C… y pulso Update Analysis.',
      fr: "Les filtres suivent un ordre fixe : Operator, vendor, région, ville, nom du test… chacun ne listant que les valeurs de ce CDR. Je compare seulement Operator A et Operator C… et j'appuie sur Update Analysis.",
      de: 'Die Filter folgen einer festen Reihenfolge: Operator, Vendor, Region, Stadt, Testname… und jeder listet nur die Werte dieses CDR. Ich vergleiche nur Operator A und Operator C… und klicke auf Update Analysis.',
      it: "I filtri seguono un ordine fisso: Operator, vendor, regione, città, nome del test… e ognuno elenca solo i valori di questo CDR. Confronto solo Operator A e Operator C… e premo Update Analysis.",
      pt: 'Os filtros seguem uma ordem fixa: Operator, vendor, região, cidade, nome do teste… e cada um lista só os valores deste CDR. Vou comparar só o Operator A e o Operator C… e carrego em Update Analysis.',
    }, do: async (r) => {
      await r.hover(`${FILTERS} select[name="vendor"] + .multiselect-shell .multiselect-trigger`); await wait(700);
      const shell = `${FILTERS} select[name="operator"] + .multiselect-shell`;
      await r.click(`${shell} .multiselect-trigger`); await wait(800);
      await r.click(`${shell} .multiselect-action`); await wait(400);
      const some = await r.evaluate(`[...document.querySelectorAll('${shell} .multiselect-option input')].some((el) => el.checked)`);
      if (some) { await r.click(`${shell} .multiselect-action`); await wait(400); }
      await r.click(`${shell} .multiselect-option`, 'Operator A'); await wait(400);
      await r.click(`${shell} .multiselect-option`, 'Operator C'); await wait(400);
      await r.click(`${shell} .multiselect-trigger`); await wait(500);
      // The controls stay beside the analysis as it scrolls: their button shows at the end of it.
      await r.evaluate(`(() => { const head = [...document.querySelectorAll('h2')].find((el) => el.innerText.trim() === 'Processed Metrics');
        window.scrollTo({ top: head.getBoundingClientRect().top + scrollY - 120, behavior: 'smooth' }); })()`);
      await wait(1200);
      await r.click(`${FILTERS} button[type="submit"]`, 'Update Analysis');
      await r.settle(); await r.waitFor('.chart-card-cdf'); await wait(800);
    } },

    { section: { title: 'Charts and scorecards', text: 'Distributions, benchmarks and percentiles' },
      do: async (r) => { await r.evaluate(scrollToElement('.chart-card-cdf', 330)); } },
    { say: {
      en: "For each metric, the CDF curve shows how the values are spread, one curve per operator. Hovering it gives the probability of every curve at that value... and the handles below trim the nearly empty tails.",
      es: 'Para cada métrica, la curva CDF muestra cómo se reparten los valores, una curva por operador. Al pasar el ratón veo la probabilidad de cada curva en ese valor… y los controles de abajo recortan las colas casi vacías.',
      fr: "Pour chaque métrique, la courbe CDF montre comment les valeurs se répartissent, une courbe par opérateur. En survolant, j'ai la probabilité de chaque courbe à cette valeur… et les poignées en dessous coupent les extrémités presque vides.",
      de: 'Für jede Metrik zeigt die CDF-Kurve, wie die Werte verteilt sind, eine Kurve pro Betreiber. Beim Darüberfahren sehe ich die Wahrscheinlichkeit jeder Kurve bei diesem Wert… und die Regler darunter schneiden die fast leeren Ränder ab.',
      it: 'Per ogni metrica, la curva CDF mostra come si distribuiscono i valori, una curva per operatore. Passandoci sopra vedo la probabilità di ogni curva a quel valore… e i cursori sotto tagliano le code quasi vuote.',
      pt: 'Para cada métrica, a curva CDF mostra como os valores se distribuem, uma curva por operador. Ao passar o rato vejo a probabilidade de cada curva nesse valor… e os controlos em baixo cortam as caudas quase vazias.',
    }, do: async (r) => {
      const box = await r.evaluate(`(() => { const b = document.querySelector('.chart-card-cdf svg').getBoundingClientRect(); return { x: b.left, y: b.top, w: b.width, h: b.height }; })()`);
      for (const share of [0.3, 0.45, 0.6]) { await r.moveTo(Math.round(box.x + box.w * share), Math.round(box.y + box.h * 0.5)); await wait(900); }
      await r.hover('[data-cdf-range-control] input[type="range"]').catch(() => {}); await wait(700);
    } },
    { say: {
      en: "Compare CDF by changes the curves to any other dimension, like the city or the vendor. And next to it, the Group Benchmark compares the operators side by side.",
      es: 'Compare CDF by cambia las curvas a cualquier otra dimensión, como la ciudad o el vendor. Y al lado, el Group Benchmark compara los operadores uno junto a otro.',
      fr: "Compare CDF by change les courbes vers n'importe quelle autre dimension, comme la ville ou le vendor. Et à côté, le Group Benchmark compare les opérateurs côte à côte.",
      de: 'Compare CDF by stellt die Kurven auf jede andere Dimension um, etwa die Stadt oder den Vendor. Und daneben vergleicht der Group Benchmark die Betreiber direkt nebeneinander.',
      it: "Compare CDF by cambia le curve con qualsiasi altra dimensione, come la città o il vendor. E accanto, il Group Benchmark confronta gli operatori fianco a fianco.",
      pt: 'O Compare CDF by muda as curvas para qualquer outra dimensão, como a cidade ou o vendor. E ao lado, o Group Benchmark compara os operadores lado a lado.',
    }, do: async (r) => {
      await r.hover('.chart-aggregation-control select'); await wait(900);
      await r.evaluate(scrollToElement('.chart-aggregation-control:not(:first-of-type) select, .wide-visual + .wide-visual', 330)).catch(() => {});
      await wait(700);
      const bars = await r.evaluate(`(() => { const cards = [...document.querySelectorAll('.wide-visual .chart-card:not(.chart-card-cdf) svg')]; const b = cards[0] && cards[0].getBoundingClientRect(); return b ? { x: b.left, y: b.top, w: b.width, h: b.height } : null; })()`);
      if (bars) { for (const share of [0.2, 0.45, 0.7]) { await r.moveTo(Math.round(bars.x + bars.w * share), Math.round(bars.y + bars.h * 0.7)); await wait(800); } }
    } },
    { say: {
      en: "Below, the Grouped Percentiles give the figures behind the charts: P10, median, P90 and mean, per operator, in the order of the Operator Maps.",
      es: 'Debajo, los Grouped Percentiles dan las cifras detrás de los gráficos: P10, mediana, P90 y media, por operador, en el orden de los Operator Maps.',
      fr: "En dessous, les Grouped Percentiles donnent les chiffres derrière les graphiques : P10, médiane, P90 et moyenne, par opérateur, dans l'ordre des Operator Maps.",
      de: 'Darunter liefern die Grouped Percentiles die Zahlen hinter den Diagrammen: P10, Median, P90 und Mittelwert pro Betreiber, in der Reihenfolge der Operator Maps.',
      it: "Sotto, i Grouped Percentiles danno i numeri dietro i grafici: P10, mediana, P90 e media, per operatore, nell'ordine delle Operator Maps.",
      pt: 'Em baixo, os Grouped Percentiles dão os números por trás dos gráficos: P10, mediana, P90 e média, por operador, pela ordem dos Operator Maps.',
    }, do: async (r) => { await r.evaluate(scrollToElement('.grouped-scorecard-table', 330)); await wait(700); await r.hover('.grouped-scorecard-table td'); await wait(900); await r.scroll(500); } },

    { section: { title: 'Check and share', text: 'The rows behind it, and the documents' },
      do: async (r) => { await r.evaluate(`(() => { const head = [...document.querySelectorAll('h2')].find((el) => el.innerText.trim() === 'Processed Metrics'); window.scrollTo(0, head.getBoundingClientRect().top + scrollY - 300); })()`); } },
    { say: {
      en: "Processed Metrics lists the calculated records of the analysis, so I can check that the charts and cards share the same scope. And these filters are kept for this CDR, for everyone in the workspace.",
      es: 'Processed Metrics recoge los registros calculados del análisis, así compruebo que los gráficos y las tarjetas comparten el mismo alcance. Y estos filtros se guardan para este CDR, para todo el workspace.',
      fr: "Processed Metrics liste les enregistrements calculés de l'analyse, pour vérifier que les graphiques et les cartes ont le même périmètre. Et ces filtres sont conservés pour ce CDR, pour tout le workspace.",
      de: 'Processed Metrics listet die berechneten Datensätze der Analyse, damit ich prüfen kann, dass Diagramme und Karten denselben Umfang haben. Und diese Filter bleiben für diesen CDR gespeichert, für alle im Workspace.',
      it: "Processed Metrics elenca i record calcolati dell'analisi, così verifico che grafici e schede abbiano lo stesso perimetro. E questi filtri restano salvati per questo CDR, per tutto il workspace.",
      pt: 'O Processed Metrics lista os registos calculados da análise, para confirmar que os gráficos e os cartões têm o mesmo âmbito. E estes filtros ficam guardados para este CDR, para todo o workspace.',
    }, do: async (r) => { await r.scroll(400); await wait(1200); } },
    { say: {
      en: "To share it, Export PowerPoint or Export Word turn exactly what's on screen into a document... in the theme I've chosen up here.",
      es: 'Para compartirlo, Export PowerPoint o Export Word convierten exactamente lo que hay en pantalla en un documento… con el tema que elegí aquí arriba.',
      fr: "Pour le partager, Export PowerPoint ou Export Word transforment exactement ce qui est à l'écran en document… avec le thème choisi ici en haut.",
      de: 'Zum Teilen machen Export PowerPoint oder Export Word genau das, was auf dem Bildschirm ist, zu einem Dokument… im Theme, das ich hier oben gewählt habe.',
      it: "Per condividerlo, Export PowerPoint o Export Word trasformano esattamente ciò che è sullo schermo in un documento… con il tema scelto qui in alto.",
      pt: 'Para o partilhar, o Export PowerPoint ou o Export Word transformam exatamente o que está no ecrã num documento… com o tema que escolhi aqui em cima.',
    }, do: async (r) => {
      await r.evaluate(scrollToElement('#datasets-analysis-dataset-form', 330)); await wait(900);
      await r.click('[data-dataset-summary-open="powerpoint"]'); await wait(1500);
      await r.hover('[data-export-current]'); await wait(1500);
      await r.hover('[data-dataset-summary-dialog] .query-builder-dataset-option'); await wait(1000);
      await r.click('[data-dataset-summary-cancel]'); await wait(600);
      await r.hover('#cdr-theme').catch(() => {});
    } },

    { section: { title: 'Route Comparison', text: 'Where two campaigns drove' },
      do: async (r) => { await r.scrollTop(); } },
    { say: {
      en: "And Route Comparison shows, operator by operator on the map, where two campaigns drove: the roads driven in both, and the ones only one of them drove.",
      es: 'Y Route Comparison muestra, operador a operador sobre el mapa, por dónde condujeron dos campañas: las carreteras recorridas en ambas y las que solo recorrió una.',
      fr: "Et Route Comparison montre, opérateur par opérateur sur la carte, où deux campagnes ont roulé : les routes parcourues par les deux, et celles qu'une seule a parcourues.",
      de: 'Und Route Comparison zeigt auf der Karte, Betreiber für Betreiber, wo zwei Kampagnen gefahren sind: die Straßen, die beide gefahren sind, und die, die nur eine gefahren ist.',
      it: 'E Route Comparison mostra sulla mappa, operatore per operatore, dove hanno guidato due campagne: le strade percorse da entrambe e quelle percorse da una sola.',
      pt: 'E o Route Comparison mostra, operador a operador no mapa, por onde andaram duas campanhas: as estradas percorridas em ambas e as que só uma percorreu.',
    }, do: async (r) => { await r.click('a', 'Route Comparison'); await r.settle(); await wait(2500); await r.scroll(500); await wait(1500); } },
    { say: {
      en: "So that's CDR Analysis: one CDR, its KPIs filtered and compared in seconds, and a document ready to share.",
      es: 'Eso es CDR Analysis: un CDR, sus KPIs filtrados y comparados en segundos, y un documento listo para compartir.',
      fr: "Voilà CDR Analysis : un CDR, ses KPIs filtrés et comparés en quelques secondes, et un document prêt à partager.",
      de: 'Das ist CDR Analysis: ein CDR, seine KPIs in Sekunden gefiltert und verglichen, und ein Dokument, das bereit zum Teilen ist.',
      it: 'Questo è CDR Analysis: un CDR, i suoi KPI filtrati e confrontati in pochi secondi, e un documento pronto da condividere.',
      pt: 'Isto é o CDR Analysis: um CDR, os seus KPIs filtrados e comparados em segundos, e um documento pronto a partilhar.',
    }, do: async (r) => { await r.scroll(400); await wait(1000); } },
  ],
};
