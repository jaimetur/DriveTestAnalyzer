// The demo of Scoring & GAP Analysis (see recorder.js). Each step says its line (English, with the subtitles in other
// languages) while it does what it shows; a `section` step shows the title card of a section with the music alone.

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// The Showing line of the scoring shown (its name and status).
const showing = (r) => r.evaluate("(document.querySelector('.scoring-showing') || {}).innerText || ''");

// Waits until the scoring shown is calculated and its results are drawn (after a calculation or an opening).
async function scored(r, timeout = 240000) {
  const deadline = Date.now() + timeout;
  // The calculation asked for starts first (Starting, Waiting, Calculating or Opening).
  for (let i = 0; i < 16 && !/Calculating|Opening|Starting|Waiting/i.test(await showing(r)); i += 1) await sleep(250);
  while (Date.now() < deadline) {
    const text = await showing(r);
    if (/Calculated/.test(text) && !/Calculating|Opening|Starting|Waiting|not calculated/i.test(text)) {
      await r.settle();
      return;
    }
    await sleep(500);
  }
  throw new Error('The scoring was not calculated in time.');
}

// Opens the scoring chosen; when its saved result is out of date (its CDRs changed since), calculates it again first.
async function opened(r) {
  for (let i = 0; i < 24; i += 1) {
    const text = await showing(r);
    if (/Calculated/.test(text) && !/Calculating|Opening|Starting|Waiting|not calculated/i.test(text)) break;
    if (/Calculating|Starting|Waiting/i.test(text)) break;
    await sleep(500);
  }
  const stale = await r.evaluate(`(() => { const text = (document.querySelector('.scoring-showing') || {}).innerText || '';
    const calculate = [...document.querySelectorAll('button')].some((b) => b.offsetParent && !b.disabled && /^Calculate Scoring$/.test(b.innerText.trim()));
    return calculate && !/Calculated/.test(text) && !/Calculating|Starting|Waiting/i.test(text); })()`);
  if (stale) await r.click('button', 'Calculate Scoring');
  await scored(r, 420000);
}

// Brings an element to the top of the window, below the sticky header and the section bar.
async function toTop(r, selector, offset = 260) {
  await r.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}) || document.querySelector('.scoring-result-tabs'); const top = el.getBoundingClientRect().top + window.scrollY - ${offset}; window.scrollTo({ top, behavior: 'smooth' }); })()`);
  await sleep(1000);
}

// Opens a results tab, as a click on it does, and brings its content into view.
async function openTab(r, tab) {
  await toTop(r, '.scoring-results-tabbed', 330);
  await r.click(`.scoring-result-tab[data-result-tab="${tab}"]`);
  await r.settle();
}

// Chooses a value in one of the app's own dropdowns (a select opens its list below the field).
async function choose(r, select, option) {
  await r.click(select);
  await r.click('.native-select-menu .native-select-option', option);
}

module.exports = {
  id: 'scoring-gap-analysis',
  title: 'Scoring & GAP Analysis',
  order: 4,
  accent: '#176E77',
  start: '/scoring',
  cover: { kicker: 'Module demo', text: 'Who wins, by how much, and where to win the points back.' },
  steps: [
    { say: {
      en: "Hi! Let me show you Scoring and GAP Analysis. This is where the drive test CDRs become a score per operator, with the NetCheck methodology... and where I find out who's winning, by how much, and where the points are being lost.",
      es: '¡Hola! Te enseño Scoring & GAP Analysis. Aquí los CDR de las campañas de medidas se convierten en una puntuación por operador, con la metodología NetCheck… y aquí descubro quién gana, por cuánto y dónde se pierden los puntos.',
      fr: "Bonjour ! Je vous montre Scoring & GAP Analysis. C'est ici que les CDR des campagnes de mesure deviennent un score par opérateur, avec la méthodologie NetCheck… et que je découvre qui gagne, de combien, et où se perdent les points.",
      de: 'Hallo! Ich zeige dir Scoring & GAP Analysis. Hier werden die CDRs der Messfahrten mit der NetCheck-Methodik zu einem Score pro Betreiber… und hier sehe ich, wer gewinnt, mit welchem Abstand und wo die Punkte verloren gehen.',
      it: 'Ciao! Ti mostro Scoring & GAP Analysis. Qui i CDR delle campagne di misura diventano un punteggio per operatore, con la metodologia NetCheck… e qui scopro chi vince, di quanto e dove si perdono i punti.',
      pt: 'Olá! Vou mostrar-te o Scoring & GAP Analysis. É aqui que os CDR das campanhas de medidas se tornam uma pontuação por operador, com a metodologia NetCheck… e onde descubro quem ganha, por quanto e onde se perdem os pontos.',
    }, do: async (r) => { await r.hover('.module-tab-scoring'); await r.scroll(400); await r.hover('.scoring-showing-name'); } },
    { say: {
      en: "The panel reads from top to bottom. The Showing line names the scoring on screen... the numbered blocks say how it was calculated... and the results sit right below.",
      es: 'El panel se lee de arriba abajo. La línea Showing dice qué puntuación está en pantalla… los bloques numerados cuentan cómo se calculó… y los resultados están justo debajo.',
      fr: "Le panneau se lit de haut en bas. La ligne Showing nomme le scoring affiché… les blocs numérotés disent comment il a été calculé… et les résultats sont juste en dessous.",
      de: 'Das Panel liest sich von oben nach unten. Die Zeile Showing nennt das angezeigte Scoring… die nummerierten Blöcke sagen, wie es berechnet wurde… und die Ergebnisse stehen direkt darunter.',
      it: 'Il pannello si legge dall’alto in basso. La riga Showing dice quale scoring è a schermo… i blocchi numerati dicono come è stato calcolato… e i risultati sono subito sotto.',
      pt: 'O painel lê-se de cima para baixo. A linha Showing diz que pontuação está no ecrã… os blocos numerados dizem como foi calculada… e os resultados estão logo abaixo.',
    }, do: async (r) => { await r.hover('.scoring-config-pill.is-setup'); await r.hover('.scoring-config-pill.is-context'); await r.hover('.scoring-config-pill.is-split'); } },

    { section: { title: 'Favourite Scorings', text: 'Start from a scoring the team already uses' },
      do: async (r) => { await r.scrollTop(); await toTop(r, '.scoring-main-favourites', 330); } },
    { say: {
      en: "The quickest way in is a Favourite Scoring. The Filter Navigator groups them by area, NR Mode and campaign... and I can just type to find one. Let me open the latest NSA campaign.",
      es: 'La forma más rápida de empezar es una Favourite Scoring. El Filter Navigator las agrupa por zona, NR Mode y campaña… y basta con escribir para encontrar una. Abro la última campaña NSA.',
      fr: "Le plus rapide, c'est une Favourite Scoring. Le Filter Navigator les range par zone, NR Mode et campagne… et il suffit de taper pour en trouver une. J'ouvre la dernière campagne NSA.",
      de: 'Am schnellsten geht es mit einem Favourite Scoring. Der Filter Navigator ordnet sie nach Gebiet, NR Mode und Kampagne… und ich tippe einfach, um eines zu finden. Ich öffne die neueste NSA-Kampagne.',
      it: 'Il modo più rapido è una Favourite Scoring. Il Filter Navigator le raggruppa per area, NR Mode e campagna… e basta scrivere per trovarne una. Apro l’ultima campagna NSA.',
      pt: 'A forma mais rápida é uma Favourite Scoring. O Filter Navigator agrupa-as por zona, NR Mode e campanha… e basta escrever para encontrar uma. Abro a última campanha NSA.',
    }, do: async (r) => {
      await r.click('.scoring-main-favourites');
      await r.type('[data-saved-scoring-navigator-search]', 'nsa latest camp');
      await r.click('.saved-scoring-navigator-leaf', 'Latest campaign');
      await opened(r);
    } },
    { say: {
      en: "Every scoring calculated here is kept as a Saved Scoring for the whole team, so opening it again is instant.",
      es: 'Cada puntuación que se calcula aquí se guarda como Saved Scoring para todo el equipo, así que volver a abrirla es inmediato.',
      fr: "Chaque scoring calculé ici est gardé comme Saved Scoring pour toute l'équipe : le rouvrir est instantané.",
      de: 'Jedes hier berechnete Scoring wird als Saved Scoring für das ganze Team gespeichert, also öffnet es sich beim nächsten Mal sofort.',
      it: 'Ogni scoring calcolato qui viene conservato come Saved Scoring per tutto il team, quindi riaprirlo è immediato.',
      pt: 'Cada pontuação calculada aqui fica guardada como Saved Scoring para toda a equipa, por isso reabri-la é instantâneo.',
    }, do: async (r) => { await toTop(r, '.scoring-showing', 330); await r.hover('.scoring-showing-star'); await r.hover('.scoring-showing-details'); } },

    { section: { title: 'Context Filters', text: 'Which tests the scoring counts' },
      do: async (r) => { await toTop(r, '.scoring-main-context', 330); } },
    { say: {
      en: "Context Filters decide what gets scored. The NR Mode and the campaign pick the CDRs on their own... Latest campaign always means the newest one, so a saved scoring follows every new drive.",
      es: 'Context Filters decide qué se puntúa. El NR Mode y la campaña eligen solos los CDR… Latest campaign siempre es la más reciente, así que una puntuación guardada sigue cada nueva campaña.',
      fr: "Les Context Filters décident de ce qui est noté. Le NR Mode et la campagne choisissent tout seuls les CDR… Latest campaign, c'est toujours la plus récente : un scoring enregistré suit chaque nouvelle campagne.",
      de: 'Die Context Filters bestimmen, was bewertet wird. NR Mode und Kampagne wählen die CDRs von selbst… Latest campaign ist immer die neueste, so folgt ein gespeichertes Scoring jeder neuen Messfahrt.',
      it: 'I Context Filters decidono cosa viene valutato. L’NR Mode e la campagna scelgono da soli i CDR… Latest campaign è sempre la più recente, così uno scoring salvato segue ogni nuova campagna.',
      pt: 'Os Context Filters decidem o que é pontuado. O NR Mode e a campanha escolhem sozinhos os CDR… Latest campaign é sempre a mais recente, por isso uma pontuação guardada acompanha cada nova campanha.',
    }, do: async (r) => {
      await r.click('.scoring-main-context');
      await r.waitFor('dialog[open]');
      await r.hover('dialog[open] [data-scoring-config-key="nr_mode"], dialog[open] select');
      await r.click('dialog[open] .multiselect-trigger');
      await r.hover('.multiselect-menu .multiselect-option', 'Latest 2 campaigns');
      await r.click('dialog[open] .multiselect-trigger');
    } },
    { say: {
      en: "Below, I can narrow it down: operators, vendors, regions, cities... or leave some tests out. Every CDR used is listed, so there are no surprises. I'll keep it as it is.",
      es: 'Debajo puedo acotar: operadores, fabricantes, regiones, ciudades… o dejar fuera algunos tests. Cada CDR usado aparece en la lista, así no hay sorpresas. Lo dejo como está.',
      fr: "En dessous, je peux affiner : opérateurs, constructeurs, régions, villes… ou écarter certains tests. Chaque CDR utilisé est listé, donc pas de surprise. Je laisse tel quel.",
      de: 'Darunter kann ich eingrenzen: Betreiber, Hersteller, Regionen, Städte… oder Tests weglassen. Jeder verwendete CDR wird aufgelistet, also keine Überraschungen. Ich lasse es so.',
      it: 'Sotto posso restringere: operatori, vendor, regioni, città… o escludere alcuni test. Ogni CDR usato è elencato, quindi niente sorprese. Lascio così.',
      pt: 'Por baixo posso restringir: operadores, fabricantes, regiões, cidades… ou deixar alguns testes de fora. Cada CDR usado aparece na lista, por isso não há surpresas. Deixo como está.',
    }, do: async (r) => { await r.scroll(400, 'dialog[open] .scoring-config-dialog-close'); await r.scroll(400); await r.click('dialog[open] .scoring-config-dialog-cancel'); } },

    { section: { title: 'Scoring Setup & Break down by', text: 'The methodology, the reference and the groups' },
      do: async (r) => { await toTop(r, '.scoring-config-pill.is-setup', 330); } },
    { say: {
      en: "Scoring Setup holds the methodology, by default each campaign with its own... and the GAP reference: the operator everyone is compared with. Here it's Operator C, our benchmark. Any change here is applied with Apply and Calculate.",
      es: 'Scoring Setup guarda la metodología, por defecto cada campaña con la suya… y la referencia del GAP: el operador con el que se compara a todos. Aquí es Operator C, nuestra referencia. Cualquier cambio se aplica con Apply & Calculate.',
      fr: "Scoring Setup contient la méthodologie, par défaut chaque campagne avec la sienne… et la référence du GAP : l'opérateur auquel tout le monde est comparé. Ici, c'est Operator C, notre référence. Tout changement s'applique avec Apply & Calculate.",
      de: 'Scoring Setup enthält die Methodik, standardmäßig jede Kampagne mit ihrer eigenen… und die GAP-Referenz: den Betreiber, mit dem alle verglichen werden. Hier ist es Operator C, unser Maßstab. Jede Änderung wird mit Apply & Calculate übernommen.',
      it: 'Scoring Setup contiene la metodologia, di default ogni campagna con la sua… e il riferimento del GAP: l’operatore con cui si confrontano tutti. Qui è Operator C, il nostro riferimento. Ogni modifica si applica con Apply & Calculate.',
      pt: 'O Scoring Setup guarda a metodologia, por defeito cada campanha com a sua… e a referência do GAP: o operador com quem todos são comparados. Aqui é o Operator C, a nossa referência. Qualquer alteração aplica-se com Apply & Calculate.',
    }, do: async (r) => {
      await r.click('.scoring-config-pill.is-setup');
      await r.waitFor('dialog[open]');
      await r.hover('dialog[open] select');
      await r.click('dialog[open] [data-baseline-operator]');
      await r.hover('.native-select-menu .native-select-option', 'Operator C');
      await r.key('Escape');
      await r.hover('dialog[open] .scoring-config-dialog-calculate');
      await r.click('dialog[open] .scoring-config-dialog-cancel');
    } },
    { say: {
      en: "And calculating is quick: the Scoring History keeps the parts of every KPI, so a new scoring doesn't read every row again. A favourite is never changed by a calculation, either... only when I choose Update Favourite.",
      es: 'Y calcular es rápido: el Scoring History guarda las partes de cada KPI, así que una nueva puntuación no vuelve a leer todas las filas. Además, un cálculo nunca cambia una favorita… solo cuando elijo Update Favourite.',
      fr: "Et le calcul est rapide : le Scoring History garde les éléments de chaque KPI, donc un nouveau scoring ne relit pas toutes les lignes. Et un calcul ne modifie jamais une favorite… seulement quand je choisis Update Favourite.",
      de: 'Und das Rechnen geht schnell: Die Scoring History hält die Bestandteile jedes KPI bereit, also liest ein neues Scoring nicht alle Zeilen neu. Und eine Berechnung ändert nie einen Favoriten… nur wenn ich Update Favourite wähle.',
      it: 'E calcolare è veloce: lo Scoring History conserva le parti di ogni KPI, quindi un nuovo scoring non rilegge tutte le righe. E un calcolo non cambia mai un preferito… solo quando scelgo Update Favourite.',
      pt: 'E calcular é rápido: o Scoring History guarda as partes de cada KPI, por isso uma nova pontuação não volta a ler todas as linhas. E um cálculo nunca altera uma favorita… só quando escolho Update Favourite.',
    }, do: async (r) => { await toTop(r, '.scoring-showing', 330); await r.hover('.scoring-showing-name'); await r.hover('.scoring-save-favourite, .scoring-showing-details'); } },
    { say: {
      en: "Break down by sets the groups of the results. Operator is always there, Campaign too... and adding City would split every result city by city. Every change waits for Calculate, so I can prepare several at once.",
      es: 'Break down by fija los grupos de los resultados. Operator siempre está, y Campaign también… y añadir City dividiría cada resultado ciudad a ciudad. Cada cambio espera a Calculate, así que puedo preparar varios a la vez.',
      fr: "Break down by fixe les groupes des résultats. Operator est toujours là, Campaign aussi… et ajouter City découperait chaque résultat ville par ville. Chaque changement attend Calculate, je peux donc en préparer plusieurs d'un coup.",
      de: 'Break down by legt die Gruppen der Ergebnisse fest. Operator ist immer dabei, Campaign auch… und mit City würde jedes Ergebnis Stadt für Stadt aufgeteilt. Jede Änderung wartet auf Calculate, so kann ich mehrere auf einmal vorbereiten.',
      it: 'Break down by stabilisce i gruppi dei risultati. Operator c’è sempre, e anche Campaign… e aggiungendo City ogni risultato si dividerebbe città per città. Ogni modifica aspetta Calculate, così posso prepararne diverse insieme.',
      pt: 'O Break down by define os grupos dos resultados. O Operator está sempre lá, e o Campaign também… e juntar City dividiria cada resultado cidade a cidade. Cada alteração espera pelo Calculate, por isso posso preparar várias de uma vez.',
    }, do: async (r) => {
      await r.click('.scoring-config-pill.is-split');
      await r.waitFor('dialog[open]');
      await r.hover('dialog[open] .scoring-level-option', 'Operator');
      await r.hover('dialog[open] .scoring-level-option', 'City');
      await r.hover('dialog[open] .scoring-level-option', 'Campaign');
      await r.click('dialog[open] .scoring-config-dialog-cancel');
    } },
    { say: {
      en: "The optional blocks add whole analyses: Country Areas and Trends are on by default... NNS Break-down, GAP by Core Node and Methodology Impact switch on with a click. Each little i explains what it does.",
      es: 'Los bloques opcionales añaden análisis completos: Country Areas y Trends vienen activados… NNS Break-down, GAP by Core Node y Methodology Impact se activan con un clic. Cada pequeña i explica qué hace.',
      fr: "Les blocs optionnels ajoutent des analyses entières : Country Areas et Trends sont activés par défaut… NNS Break-down, GAP by Core Node et Methodology Impact s'activent d'un clic. Chaque petit i explique ce qu'il fait.",
      de: 'Die optionalen Blöcke fügen ganze Analysen hinzu: Country Areas und Trends sind standardmäßig an… NNS Break-down, GAP by Core Node und Methodology Impact schaltet ein Klick ein. Jedes kleine i erklärt, was es tut.',
      it: 'I blocchi opzionali aggiungono analisi intere: Country Areas e Trends sono attivi di default… NNS Break-down, GAP by Core Node e Methodology Impact si attivano con un clic. Ogni piccola i spiega cosa fa.',
      pt: 'Os blocos opcionais juntam análises inteiras: Country Areas e Trends vêm ligados… NNS Break-down, GAP by Core Node e Methodology Impact ligam-se com um clique. Cada pequeno i explica o que faz.',
    }, do: async (r) => {
      await r.hover('.scoring-config-pill.is-areas');
      await r.hover('.scoring-config-pill.is-trends');
      await r.hover('.scoring-config-pill.is-nns');
      await r.hover('.scoring-config-pill.is-impact');
      await r.click('.scoring-config-pill-wrap.is-areas .scoring-config-pill-info');
      await sleep(2500);
      await r.key('Escape');
    } },

    { section: { title: 'Summary', text: 'Where each operator stands' },
      do: async (r) => { await r.key('Escape'); await toTop(r, '.scoring-results-tabbed', 330); await r.evaluate("document.querySelector('.scoring-result-tab[data-result-tab=\"summary\"]').click()"); } },
    { say: {
      en: "The results open on the Summary. First, how the measurements ran: campaigns, dates, places and the tests of each operator. Right above, I can switch the environment, or the scoring, between Best Network and Most Reliable.",
      es: 'Los resultados se abren en el Summary. Primero, cómo fueron las medidas: campañas, fechas, lugares y los tests de cada operador. Justo encima puedo cambiar el entorno, o la puntuación, entre Best Network y Most Reliable.',
      fr: "Les résultats s'ouvrent sur le Summary. D'abord, comment se sont passées les mesures : campagnes, dates, lieux et tests de chaque opérateur. Juste au-dessus, je peux changer d'environnement, ou de scoring, entre Best Network et Most Reliable.",
      de: 'Die Ergebnisse öffnen sich im Summary. Zuerst, wie die Messungen liefen: Kampagnen, Daten, Orte und die Tests jedes Betreibers. Direkt darüber kann ich die Umgebung wechseln, oder das Scoring, zwischen Best Network und Most Reliable.',
      it: 'I risultati si aprono sul Summary. Prima, come sono andate le misure: campagne, date, luoghi e i test di ogni operatore. Appena sopra posso cambiare l’ambiente, o lo scoring, tra Best Network e Most Reliable.',
      pt: 'Os resultados abrem no Summary. Primeiro, como correram as medidas: campanhas, datas, locais e os testes de cada operador. Logo acima posso mudar o ambiente, ou a pontuação, entre Best Network e Most Reliable.',
    }, do: async (r) => {
      await r.scroll(300);
      await r.evaluate("window.scrollBy({ top: -520, behavior: 'smooth' })");
      await sleep(900);
      await r.hover('.scoring-view select, [data-scoring-environment], select', 'All Environments');
      await r.scroll(500);
    } },
    { say: {
      en: "Then, Where to act. For each operator it lists what costs the most points... voice failures, failed data tests, slow ones... and the sites to review. Let me look at Operator B.",
      es: 'Luego, Where to act. Para cada operador enumera lo que más puntos cuesta… fallos de voz, tests de datos fallidos, lentos… y los emplazamientos que revisar. Miro Operator B.',
      fr: "Ensuite, Where to act. Pour chaque opérateur, il liste ce qui coûte le plus de points… échecs voix, tests data ratés, trop lents… et les sites à revoir. Je regarde Operator B.",
      de: 'Dann Where to act. Für jeden Betreiber listet es auf, was die meisten Punkte kostet… Sprachfehler, fehlgeschlagene und langsame Datentests… und die zu prüfenden Standorte. Ich schaue mir Operator B an.',
      it: 'Poi, Where to act. Per ogni operatore elenca ciò che costa più punti… errori voce, test dati falliti, quelli lenti… e i siti da rivedere. Guardo Operator B.',
      pt: 'Depois, Where to act. Para cada operador lista o que custa mais pontos… falhas de voz, testes de dados falhados, os lentos… e os sites a rever. Vejo o Operator B.',
    }, do: async (r) => {
      await r.click('.scoring-loss-operator', 'Operator B');
      await r.settle();
      await r.scroll(300);
      await r.hover('.scoring-act-link');
    } },
    { say: {
      en: "And Where each operator stands ranks them, with the Data and Voice points, the gap to the leader and the lead to defend... city by city.",
      es: 'Y Where each operator stands los ordena, con los puntos de Data y Voice, la distancia al líder y la ventaja que defender… ciudad a ciudad.',
      fr: "Et Where each operator stands les classe, avec les points Data et Voice, l'écart avec le leader et l'avance à défendre… ville par ville.",
      de: 'Und Where each operator stands reiht sie, mit den Data- und Voice-Punkten, dem Abstand zum Führenden und dem Vorsprung, den es zu verteidigen gilt… Stadt für Stadt.',
      it: 'E Where each operator stands li mette in classifica, con i punti Data e Voice, il distacco dal leader e il vantaggio da difendere… città per città.',
      pt: 'E o Where each operator stands ordena-os, com os pontos de Data e Voice, a distância ao líder e a vantagem a defender… cidade a cidade.',
    }, do: async (r) => { await r.scroll(700); await r.scroll(400); } },

    { section: { title: 'Scoring Charts & Tables', text: 'The scorecards, service by service' },
      do: async (r) => { await toTop(r, '.scoring-results-tabbed', 330); await r.evaluate("document.querySelector('.scoring-result-tab[data-result-tab=\"charts\"]').click()"); } },
    { say: {
      en: "Scoring Charts split each score into its Voice and Data parts, service by service... and every chart opens larger with a double click, or goes to the clipboard as an image.",
      es: 'Scoring Charts divide cada puntuación en su parte de Voice y de Data, servicio a servicio… y cada gráfico se abre en grande con doble clic, o se copia como imagen.',
      fr: "Scoring Charts décompose chaque score en sa part Voice et Data, service par service… et chaque graphique s'ouvre en grand d'un double-clic, ou part dans le presse-papiers en image.",
      de: 'Scoring Charts zerlegt jeden Score in Voice- und Data-Anteil, Dienst für Dienst… und jedes Diagramm öffnet sich per Doppelklick groß oder landet als Bild in der Zwischenablage.',
      it: 'Scoring Charts divide ogni punteggio nella parte Voice e Data, servizio per servizio… e ogni grafico si apre in grande con un doppio clic, o va negli appunti come immagine.',
      pt: 'O Scoring Charts divide cada pontuação na parte de Voice e de Data, serviço a serviço… e cada gráfico abre em grande com duplo clique, ou vai para a área de transferência como imagem.',
    }, do: async (r) => { await r.scroll(300); await r.scroll(300); } },
    { say: {
      en: "Scoring Tables are the classic scorecards: every KPI, its value and its points, with the Campaign Comparison to see what moved since last time.",
      es: 'Scoring Tables son las tarjetas de puntuación de siempre: cada KPI, su valor y sus puntos, con la Campaign Comparison para ver qué ha cambiado desde la última vez.',
      fr: "Les Scoring Tables sont les tableaux de scores classiques : chaque KPI, sa valeur et ses points, avec la Campaign Comparison pour voir ce qui a bougé depuis la dernière fois.",
      de: 'Scoring Tables sind die klassischen Scorecards: jeder KPI, sein Wert und seine Punkte, mit dem Campaign Comparison, um zu sehen, was sich seit dem letzten Mal bewegt hat.',
      it: 'Le Scoring Tables sono le classiche scorecard: ogni KPI, il suo valore e i suoi punti, con la Campaign Comparison per vedere cosa è cambiato dall’ultima volta.',
      pt: 'As Scoring Tables são as scorecards de sempre: cada KPI, o seu valor e os seus pontos, com a Campaign Comparison para ver o que mudou desde a última vez.',
    }, do: async (r) => { await openTab(r, 'scoring'); await r.scroll(400); await r.scroll(300); } },

    { section: { title: 'GAP Analysis', text: 'Point by point against the reference' },
      do: async (r) => { await toTop(r, '.scoring-results-tabbed', 330); await r.evaluate("document.querySelector('.scoring-result-tab[data-result-tab=\"gap\"]').click()"); } },
    { say: {
      en: "GAP Analysis compares every operator with the reference, KPI by KPI. Red is where they're behind Operator C... green where they're ahead. The worst gaps come first in each category.",
      es: 'GAP Analysis compara cada operador con la referencia, KPI a KPI. En rojo, donde va por detrás de Operator C… en verde, donde va por delante. Los peores GAP salen primero en cada categoría.',
      fr: "GAP Analysis compare chaque opérateur à la référence, KPI par KPI. En rouge, là où il est derrière Operator C… en vert, là où il est devant. Les pires écarts sortent en premier dans chaque catégorie.",
      de: 'GAP Analysis vergleicht jeden Betreiber mit der Referenz, KPI für KPI. Rot, wo er hinter Operator C liegt… grün, wo er vorne liegt. Die größten Lücken stehen in jeder Kategorie oben.',
      it: 'GAP Analysis confronta ogni operatore con il riferimento, KPI per KPI. In rosso dove è dietro Operator C… in verde dove è davanti. I GAP peggiori vengono prima in ogni categoria.',
      pt: 'O GAP Analysis compara cada operador com a referência, KPI a KPI. A vermelho, onde está atrás do Operator C… a verde, onde está à frente. Os piores GAP aparecem primeiro em cada categoria.',
    }, do: async (r) => { await r.scroll(400); await r.scroll(500); } },
    { say: {
      en: "Further down, the KPI GAP Profile shows the same story as a picture: where each operator wins and loses against the reference.",
      es: 'Más abajo, el KPI GAP Profile cuenta lo mismo en una imagen: dónde gana y dónde pierde cada operador frente a la referencia.',
      fr: "Plus bas, le KPI GAP Profile raconte la même histoire en image : où chaque opérateur gagne et perd face à la référence.",
      de: 'Weiter unten erzählt das KPI GAP Profile dasselbe als Bild: wo jeder Betreiber gegenüber der Referenz gewinnt und verliert.',
      it: 'Più in basso, il KPI GAP Profile racconta la stessa storia in un’immagine: dove ogni operatore vince e perde rispetto al riferimento.',
      pt: 'Mais abaixo, o KPI GAP Profile conta a mesma história numa imagem: onde cada operador ganha e perde face à referência.',
    }, do: async (r) => { await r.scroll(1500); await r.scroll(800); } },

    { section: { title: 'Points Lost', text: 'Why, where, and which sites' },
      do: async (r) => { await toTop(r, '.scoring-results-tabbed', 330); await r.evaluate("document.querySelector('.scoring-result-tab[data-result-tab=\"points\"]').click()"); } },
    { say: {
      en: "Points Lost is my favourite tab. It explains why each KPI lost its points: failures, slow tests or results below the minimum... and how many points that is, per operator.",
      es: 'Points Lost es mi pestaña favorita. Explica por qué cada KPI perdió sus puntos: fallos, tests lentos o resultados por debajo del mínimo… y cuántos puntos son, por operador.',
      fr: "Points Lost, c'est mon onglet préféré. Il explique pourquoi chaque KPI a perdu ses points : échecs, tests lents ou résultats sous le minimum… et combien de points ça représente, par opérateur.",
      de: 'Points Lost ist mein Lieblingsreiter. Er erklärt, warum jeder KPI seine Punkte verloren hat: Fehler, langsame Tests oder Werte unter dem Minimum… und wie viele Punkte das sind, pro Betreiber.',
      it: 'Points Lost è la mia scheda preferita. Spiega perché ogni KPI ha perso i suoi punti: errori, test lenti o risultati sotto il minimo… e quanti punti sono, per operatore.',
      pt: 'O Points Lost é o meu separador preferido. Explica porque é que cada KPI perdeu os pontos: falhas, testes lentos ou resultados abaixo do mínimo… e quantos pontos são, por operador.',
    }, do: async (r) => { await r.scroll(400); await r.scroll(500); } },
    { say: {
      en: "Then the map puts every lost point where it happened... and the tables below name the vendors, the sites and the road stretches that cost the most. That's my to-do list for the next campaign.",
      es: 'Luego el mapa coloca cada punto perdido donde ocurrió… y las tablas de abajo nombran los fabricantes, los emplazamientos y los tramos de carretera que más cuestan. Esa es mi lista de tareas para la próxima campaña.',
      fr: "Ensuite, la carte place chaque point perdu là où il s'est produit… et les tableaux en dessous nomment les constructeurs, les sites et les tronçons de route qui coûtent le plus. C'est ma liste de tâches pour la prochaine campagne.",
      de: 'Dann setzt die Karte jeden verlorenen Punkt dorthin, wo er passiert ist… und die Tabellen darunter nennen die Hersteller, Standorte und Straßenabschnitte, die am meisten kosten. Das ist meine To-do-Liste für die nächste Kampagne.',
      it: 'Poi la mappa mette ogni punto perso dove è successo… e le tabelle sotto indicano i vendor, i siti e i tratti di strada che costano di più. È la mia lista di cose da fare per la prossima campagna.',
      pt: 'Depois o mapa coloca cada ponto perdido onde aconteceu… e as tabelas por baixo indicam os fabricantes, os sites e os troços de estrada que mais custam. É a minha lista de tarefas para a próxima campanha.',
    }, do: async (r) => { await r.scroll(500); await r.scroll(600); await r.scroll(600); } },

    { section: { title: 'Country Areas & Trends', text: 'Across the country, and over time' },
      do: async (r) => { await toTop(r, '.scoring-results-tabbed', 330); await r.evaluate("document.querySelector('.scoring-result-tab[data-result-tab=\"geographical-areas\"]').click()"); } },
    { say: {
      en: "Country Areas always scores the whole country: the national result, then every region and city on its own, ranked... so I see at once where each operator is strong.",
      es: 'Country Areas siempre puntúa el país entero: el resultado nacional y luego cada región y ciudad por separado, ordenadas… así veo de un vistazo dónde es fuerte cada operador.',
      fr: "Country Areas note toujours tout le pays : le résultat national, puis chaque région et chaque ville à part, classées… je vois d'un coup où chaque opérateur est fort.",
      de: 'Country Areas bewertet immer das ganze Land: das nationale Ergebnis, dann jede Region und Stadt für sich, gereiht… so sehe ich sofort, wo jeder Betreiber stark ist.',
      it: 'Country Areas valuta sempre tutto il paese: il risultato nazionale, poi ogni regione e città da sola, in classifica… così vedo subito dove ogni operatore è forte.',
      pt: 'O Country Areas pontua sempre o país inteiro: o resultado nacional e depois cada região e cidade em separado, ordenadas… assim vejo logo onde cada operador é forte.',
    }, do: async (r) => { await r.scroll(400); await r.scroll(400); } },
    { say: {
      en: "And Scoring Trends follows each operator campaign after campaign... so a fix in the network shows up as a line going up.",
      es: 'Y Scoring Trends sigue a cada operador campaña tras campaña… así una mejora en la red se ve como una línea que sube.',
      fr: "Et Scoring Trends suit chaque opérateur campagne après campagne… une amélioration du réseau se voit comme une courbe qui monte.",
      de: 'Und Scoring Trends verfolgt jeden Betreiber Kampagne für Kampagne… so zeigt sich eine Verbesserung im Netz als steigende Linie.',
      it: 'E Scoring Trends segue ogni operatore campagna dopo campagna… così un miglioramento della rete si vede come una linea che sale.',
      pt: 'E o Scoring Trends acompanha cada operador campanha após campanha… assim uma melhoria na rede aparece como uma linha a subir.',
    }, do: async (r) => { await openTab(r, 'trends'); await r.scroll(500); await r.scroll(500); } },

    { section: { title: 'Themes & Reports', text: 'From the screen to the meeting room' },
      do: async (r) => { await r.scrollTop(); } },
    { say: {
      en: "The theme up here colours every chart and table, and the exports too. Look, Midnight... and back to Ericsson.",
      es: 'El tema de aquí arriba colorea cada gráfico y tabla, y también las exportaciones. Mira, Midnight… y de vuelta a Ericsson.',
      fr: "Le thème, ici en haut, colore chaque graphique et tableau, et les exports aussi. Regardez, Midnight… et retour à Ericsson.",
      de: 'Das Theme hier oben färbt jedes Diagramm und jede Tabelle, auch die Exporte. Schau, Midnight… und zurück zu Ericsson.',
      it: 'Il tema qui in alto colora ogni grafico e tabella, e anche le esportazioni. Guarda, Midnight… e di nuovo Ericsson.',
      pt: 'O tema aqui em cima dá cor a cada gráfico e tabela, e também às exportações. Olha, Midnight… e de volta ao Ericsson.',
    }, do: async (r) => {
      await toTop(r, '.scoring-results-tabbed', 330);
      const theme = await r.evaluate("(document.querySelector('.section-bar-theme select') || {}).value || ''");
      const label = await r.evaluate("(() => { const s = document.querySelector('.section-bar-theme select'); return s ? s.options[s.selectedIndex].text : 'Ericsson'; })()");
      await choose(r, '.section-bar-theme select', 'Midnight');
      await r.settle();
      await sleep(1500);
      await choose(r, '.section-bar-theme select', theme ? label : 'Ericsson');
      await r.settle();
    } },
    { say: {
      en: "And Report, PPT or Word, turns the scoring into a presentation: Export this scoring as it is, or a Custom report with the scenarios I choose... national, the main cities, or by vendor.",
      es: 'Y Report, PPT o Word, convierte la puntuación en una presentación: Export this scoring tal cual, o un Custom report con los escenarios que elija… nacional, las ciudades principales o por fabricante.',
      fr: "Et Report, PPT ou Word, transforme le scoring en présentation : Export this scoring tel quel, ou un Custom report avec les scénarios de mon choix… national, les grandes villes ou par constructeur.",
      de: 'Und Report, PPT oder Word, macht aus dem Scoring eine Präsentation: Export this scoring so wie es ist, oder einen Custom report mit den Szenarien meiner Wahl… national, die Großstädte oder nach Hersteller.',
      it: 'E Report, PPT o Word, trasforma lo scoring in una presentazione: Export this scoring così com’è, o un Custom report con gli scenari che scelgo… nazionale, le città principali o per vendor.',
      pt: 'E o Report, PPT ou Word, transforma a pontuação numa apresentação: Export this scoring tal como está, ou um Custom report com os cenários que eu escolher… nacional, as cidades principais ou por fabricante.',
    }, do: async (r) => {
      await r.click('.scoring-report-menu-button');
      await r.hover('[data-export-ppt]');
      await r.hover('[data-generate-report]');
      await r.click('.scoring-report-menu-button');
    } },
    { say: {
      en: "So that's Scoring and GAP Analysis: who wins, by how much, and exactly where to win the points back... ready for the next campaign, and for the next meeting.",
      es: 'Eso es Scoring & GAP Analysis: quién gana, por cuánto y dónde recuperar exactamente los puntos… listo para la próxima campaña y para la próxima reunión.',
      fr: "Voilà Scoring & GAP Analysis : qui gagne, de combien, et exactement où reprendre les points… prêt pour la prochaine campagne, et pour la prochaine réunion.",
      de: 'Das ist Scoring & GAP Analysis: wer gewinnt, mit welchem Abstand und wo genau die Punkte zurückzuholen sind… bereit für die nächste Kampagne und das nächste Meeting.',
      it: 'Questo è Scoring & GAP Analysis: chi vince, di quanto e dove esattamente riprendersi i punti… pronto per la prossima campagna e per la prossima riunione.',
      pt: 'Isto é o Scoring & GAP Analysis: quem ganha, por quanto e exatamente onde recuperar os pontos… pronto para a próxima campanha e para a próxima reunião.',
    }, do: async (r) => { await r.scrollTop(); } },
  ],
};
