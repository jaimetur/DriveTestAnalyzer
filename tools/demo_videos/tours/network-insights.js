// The demo of Network Insights (see recorder.js). Each step says its line (English, with the subtitles in other
// languages) while it does what it shows; a `section` step shows the title card of a section with the music alone.

// Chooses a value in one of the app's own dropdowns (a select opens its list below the field).
async function choose(r, select, option) {
  await r.click(select);
  await r.click('.native-select-menu .native-select-option', option);
}

// Waits until the analysis asked for is shown (its status starts with "Analysed").
async function analysed(r) {
  const deadline = Date.now() + 180000;
  while (Date.now() < deadline) {
    const status = await r.evaluate("(document.querySelector('#ni-status') || {}).innerText || ''");
    const busy = await r.evaluate("[...document.querySelectorAll('dialog[open], [role=dialog]')].some((el) => /in progress/i.test(el.innerText || '') && (el.open || el.offsetParent))");
    if (/^Analysed/.test(status.trim()) && !busy) return;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error('The network analysis did not end.');
}

// Brings a panel of the results to the top of the window, below the sticky header and the section bar.
async function toPanel(r, selector, offset = 250) {
  await r.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); const top = el.getBoundingClientRect().top + window.scrollY - ${offset}; window.scrollTo({ top, behavior: 'smooth' }); })()`);
  await new Promise((resolve) => setTimeout(resolve, 1000));
}

module.exports = {
  id: 'network-insights',
  title: 'Network Insights',
  order: 5,
  accent: '#4F46E5',
  start: '/network-insights',
  cover: { kicker: 'Module demo', text: 'The network behind the scores: radio quality, weak areas, serving cells, sites and spectrum.' },
  steps: [
    { say: {
      en: "Hi! Let me show you Network Insights. Scoring tells you who wins... and this module tells you why: the radio, the cells and the spectrum behind every measurement.",
      es: '¡Hola! Te enseño Network Insights. Scoring te dice quién gana… y este módulo te dice por qué: la radio, las celdas y el espectro detrás de cada medida.',
      fr: "Bonjour ! Je vous montre Network Insights. Le Scoring vous dit qui gagne… et ce module vous dit pourquoi : la radio, les cellules et le spectre derrière chaque mesure.",
      de: 'Hallo! Ich zeige dir Network Insights. Das Scoring sagt dir, wer gewinnt… und dieses Modul sagt dir, warum: Funk, Zellen und Spektrum hinter jeder Messung.',
      it: 'Ciao! Ti mostro Network Insights. Lo Scoring ti dice chi vince… e questo modulo ti dice perché: la radio, le celle e lo spettro dietro ogni misura.',
      pt: 'Olá! Vou mostrar-te o Network Insights. O Scoring diz-te quem ganha… e este módulo diz-te porquê: o rádio, as células e o espetro por trás de cada medida.',
    }, do: async (r) => { await r.hover('.module-tab-network-insights'); await r.scroll(300); } },

    { section: { title: 'Launch Analysis', text: 'Choose what to analyse, then one click' },
      do: async (r) => { await toPanel(r, '#ni-nr-mode', 330); } },
    { say: {
      en: "Everything starts here. I pick the NR Mode, NSA... the technology, LTE... and how to split the results. By default it's per operator and campaign.",
      es: 'Todo empieza aquí. Elijo el NR Mode, NSA… la tecnología, LTE… y cómo dividir los resultados. Por defecto, por operador y campaña.',
      fr: "Tout commence ici. Je choisis le NR Mode, NSA… la technologie, LTE… et comment découper les résultats. Par défaut, par opérateur et par campagne.",
      de: 'Alles beginnt hier. Ich wähle den NR Mode, NSA… die Technologie, LTE… und wie die Ergebnisse aufgeteilt werden. Standardmäßig nach Betreiber und Kampagne.',
      it: "Tutto parte da qui. Scelgo l'NR Mode, NSA… la tecnologia, LTE… e come suddividere i risultati. Di default, per operatore e campagna.",
      pt: 'Tudo começa aqui. Escolho o NR Mode, NSA… a tecnologia, LTE… e como dividir os resultados. Por defeito, por operador e campanha.',
    }, do: async (r) => {
      await r.hover('#ni-nr-mode');
      await choose(r, '#ni-technology', 'LTE');
      await r.click('#ni-group ~ .multiselect-shell .multiselect-trigger');
      await r.hover('.multiselect-menu .multiselect-option', 'Campaign');
      await r.click('#ni-group ~ .multiselect-shell .multiselect-trigger');
    } },
    { say: {
      en: "The thresholds say what counts as weak coverage or high interference. And in the filters, the campaign: the latest one, so it follows every new drive test on its own.",
      es: 'Los umbrales dicen qué cuenta como cobertura débil o interferencia alta. Y en los filtros, la campaña: la última, así sigue sola cada nueva campaña de medidas.',
      fr: "Les seuils définissent ce qui compte comme couverture faible ou forte interférence. Et dans les filtres, la campagne : la plus récente, pour suivre toute seule chaque nouvelle mesure.",
      de: 'Die Schwellwerte legen fest, was als schwache Abdeckung oder hohe Interferenz gilt. Und in den Filtern die Kampagne: die neueste, so folgt sie jeder neuen Messfahrt von selbst.',
      it: 'Le soglie dicono cosa conta come copertura debole o interferenza alta. E nei filtri, la campagna: l’ultima, così segue da sola ogni nuova campagna di misure.',
      pt: 'Os limiares dizem o que conta como cobertura fraca ou interferência alta. E nos filtros, a campanha: a mais recente, para acompanhar sozinha cada nova campanha de medidas.',
    }, do: async (r) => {
      await r.hover('#ni-coverage-threshold');
      await r.hover('#ni-interference-threshold');
      await choose(r, '#ni-campaigns', 'Latest campaign');
    } },
    { say: {
      en: "Then, Analyse Network. The first time, it prepares the samples of these CDRs... after that, any change takes just a few seconds.",
      es: 'Y después, Analyse Network. La primera vez prepara las muestras de estos CDR… a partir de ahí, cualquier cambio tarda solo unos segundos.',
      fr: "Ensuite, Analyse Network. La première fois, il prépare les échantillons de ces CDR… après, chaque changement ne prend que quelques secondes.",
      de: 'Dann Analyse Network. Beim ersten Mal bereitet es die Messpunkte dieser CDRs vor… danach dauert jede Änderung nur ein paar Sekunden.',
      it: 'Poi, Analyse Network. La prima volta prepara i campioni di questi CDR… dopo, ogni modifica richiede solo pochi secondi.',
      pt: 'Depois, Analyse Network. Da primeira vez prepara as amostras destes CDR… a partir daí, qualquer alteração demora só uns segundos.',
    }, do: async (r) => { await r.click('#ni-analyse'); await analysed(r); } },

    { section: { title: 'Summary', text: 'The headline radio quality of every operator' },
      do: async (r) => { await toPanel(r, '#section-overview'); } },
    { say: {
      en: "The Overview gives one card per operator: median RSRP and SINR, the share of samples below the thresholds, the eNodeBs seen and the samples behind it.",
      es: 'El Overview da una tarjeta por operador: RSRP y SINR medianos, el porcentaje de muestras por debajo de los umbrales, los eNodeB vistos y las muestras que lo respaldan.',
      fr: "L'Overview donne une carte par opérateur : RSRP et SINR médians, la part d'échantillons sous les seuils, les eNodeB vus et le nombre d'échantillons.",
      de: 'Der Overview zeigt eine Karte pro Betreiber: Median von RSRP und SINR, den Anteil der Messpunkte unter den Schwellwerten, die gesehenen eNodeBs und die Zahl der Messpunkte.',
      it: "L'Overview dà una scheda per operatore: RSRP e SINR mediani, la quota di campioni sotto le soglie, gli eNodeB visti e i campioni alla base.",
      pt: 'O Overview dá um cartão por operador: RSRP e SINR medianos, a parte das amostras abaixo dos limiares, os eNodeB vistos e as amostras por trás.',
    }, do: async (r) => { await r.hover('#ni-overview'); await r.scroll(200); } },
    { say: {
      en: "And Key Findings writes the headlines for me... signal, bandwidth, technology and bands, each with what it means. These go straight onto the slides.",
      es: 'Y Key Findings escribe los titulares por mí… señal, ancho de banda, tecnología y bandas, cada uno con lo que significa. Van directos a las diapositivas.',
      fr: "Et Key Findings écrit les titres à ma place… signal, bande passante, technologie et bandes, chacun avec ce qu'il signifie. Ils vont tout droit dans les diapositives.",
      de: 'Und Key Findings schreibt die Schlagzeilen für mich… Signal, Bandbreite, Technologie und Bänder, jeweils mit ihrer Bedeutung. Die landen direkt auf den Folien.',
      it: 'E Key Findings scrive i titoli al posto mio… segnale, banda, tecnologia e bande, ognuno con il suo significato. Finiscono dritti nelle slide.',
      pt: 'E o Key Findings escreve os títulos por mim… sinal, largura de banda, tecnologia e bandas, cada um com o que significa. Vão direitos para os diapositivos.',
    }, do: async (r) => { await toPanel(r, '#section-key-findings'); await r.scroll(500); await r.scroll(400); } },

    { section: { title: 'Radio Performance', text: 'Where it is weak, and why' },
      do: async (r) => { await toPanel(r, '#section-coverage-interference-maps'); } },
    { say: {
      en: "The maps show where coverage is weak and interference high, square by square, with the inventory sites on top. Let me switch to another operator.",
      es: 'Los mapas muestran dónde la cobertura es débil y la interferencia alta, cuadrícula a cuadrícula, con los emplazamientos del inventario encima. Cambio a otro operador.',
      fr: "Les cartes montrent où la couverture est faible et l'interférence forte, carré par carré, avec les sites de l'inventaire par-dessus. Je passe à un autre opérateur.",
      de: 'Die Karten zeigen Quadrat für Quadrat, wo die Abdeckung schwach und die Interferenz hoch ist, mit den Standorten des Inventars darüber. Ich wechsle zu einem anderen Betreiber.',
      it: "Le mappe mostrano dove la copertura è debole e l'interferenza alta, quadrato per quadrato, con i siti dell'inventario sopra. Passo a un altro operatore.",
      pt: 'Os mapas mostram onde a cobertura é fraca e a interferência alta, quadrado a quadrado, com os sites do inventário por cima. Mudo para outro operador.',
    }, do: async (r) => {
      await r.scroll(300);
      await choose(r, '#ni-map-operator', 'Operator B');
      await new Promise((resolve) => setTimeout(resolve, 800));
      await analysed(r);
      await r.settle();
      await r.scroll(300);
    } },
    { say: {
      en: "Below the maps, the weakest areas are ranked... and the cells around them that the snapshot shows locked or disabled. That's often the answer right there.",
      es: 'Debajo de los mapas, las zonas más débiles salen ordenadas… y las celdas de alrededor que el inventario muestra bloqueadas o deshabilitadas. Muchas veces la respuesta está justo ahí.',
      fr: "Sous les cartes, les zones les plus faibles sont classées… avec les cellules autour que l'inventaire montre verrouillées ou désactivées. Souvent, la réponse est là.",
      de: 'Unter den Karten werden die schwächsten Bereiche gereiht… und die Zellen drumherum, die das Inventar als gesperrt oder deaktiviert zeigt. Oft liegt die Antwort genau da.',
      it: "Sotto le mappe, le zone più deboli sono in classifica… con le celle intorno che l'inventario mostra bloccate o disabilitate. Spesso la risposta è proprio lì.",
      pt: 'Por baixo dos mapas, as zonas mais fracas aparecem ordenadas… e as células à volta que o inventário mostra bloqueadas ou desativadas. Muitas vezes a resposta está mesmo ali.',
    }, do: async (r) => { await r.scroll(600); await r.scroll(400); } },
    { say: {
      en: "RF Quality compares the whole distribution: a CDF per operator for RSRP and SINR, with the percentiles and quality classes underneath.",
      es: 'RF Quality compara la distribución completa: una CDF por operador para RSRP y SINR, con los percentiles y las clases de calidad debajo.',
      fr: "RF Quality compare toute la distribution : une CDF par opérateur pour le RSRP et le SINR, avec les percentiles et les classes de qualité en dessous.",
      de: 'RF Quality vergleicht die ganze Verteilung: eine CDF pro Betreiber für RSRP und SINR, mit Perzentilen und Qualitätsklassen darunter.',
      it: 'RF Quality confronta tutta la distribuzione: una CDF per operatore per RSRP e SINR, con i percentili e le classi di qualità sotto.',
      pt: 'O RF Quality compara a distribuição toda: uma CDF por operador para RSRP e SINR, com os percentis e as classes de qualidade por baixo.',
    }, do: async (r) => { await toPanel(r, '#section-rf-quality'); await r.scroll(400); await r.scroll(400); } },
    { say: {
      en: "Serving Cells finds the cell that served every sample: how far it was, and which cells overshoot. And 5G Availability shows the 5G sites whose samples never reached NR.",
      es: 'Serving Cells encuentra la celda que sirvió cada muestra: a qué distancia estaba y qué celdas se pasan de alcance. Y 5G Availability muestra los sitios 5G cuyas muestras nunca llegaron a NR.',
      fr: "Serving Cells retrouve la cellule qui a servi chaque échantillon : à quelle distance, et quelles cellules débordent. Et 5G Availability montre les sites 5G dont les échantillons n'ont jamais atteint le NR.",
      de: 'Serving Cells findet die Zelle, die jeden Messpunkt versorgt hat: wie weit sie entfernt war und welche Zellen überreichen. Und 5G Availability zeigt die 5G-Standorte, deren Messpunkte nie NR erreicht haben.',
      it: 'Serving Cells trova la cella che ha servito ogni campione: quanto era lontana e quali celle sconfinano. E 5G Availability mostra i siti 5G i cui campioni non hanno mai raggiunto l’NR.',
      pt: 'O Serving Cells encontra a célula que serviu cada amostra: a que distância estava e que células vão longe demais. E o 5G Availability mostra os sites 5G cujas amostras nunca chegaram ao NR.',
    }, do: async (r) => { await toPanel(r, '#section-serving-cells'); await r.scroll(400); await toPanel(r, '#section-5g-availability'); await r.scroll(300); } },

    { section: { title: 'Network & Spectrum', text: 'The network itself: sites, deployment and bands' },
      do: async (r) => { await toPanel(r, '#section-network-snapshot'); } },
    { say: {
      en: "This part reads the network inventories of the workspace. The Network Snapshot counts the sites and cells of every network, LTE and NR...",
      es: 'Esta parte lee los inventarios de red del espacio de trabajo. El Network Snapshot cuenta los emplazamientos y las celdas de cada red, LTE y NR…',
      fr: "Cette partie lit les inventaires réseau de l'espace de travail. Le Network Snapshot compte les sites et les cellules de chaque réseau, LTE et NR…",
      de: 'Dieser Teil liest die Netzinventare des Workspace. Der Network Snapshot zählt Standorte und Zellen jedes Netzes, LTE und NR…',
      it: 'Questa parte legge gli inventari di rete del workspace. Il Network Snapshot conta i siti e le celle di ogni rete, LTE e NR…',
      pt: 'Esta parte lê os inventários de rede do workspace. O Network Snapshot conta os sites e as células de cada rede, LTE e NR…',
    }, do: async (r) => { await r.hover('#ni-snapshot-panel'); await r.scroll(300); } },
    { say: {
      en: "...Network Deployment splits them by vendor, band or region... and Cluster Sites Density compares how dense each network is along the route.",
      es: '…Network Deployment los divide por fabricante, banda o región… y Cluster Sites Density compara lo densa que es cada red a lo largo de la ruta.',
      fr: "…Network Deployment les répartit par constructeur, bande ou région… et Cluster Sites Density compare la densité de chaque réseau le long du parcours.",
      de: '…Network Deployment teilt sie nach Hersteller, Band oder Region auf… und Cluster Sites Density vergleicht, wie dicht jedes Netz entlang der Strecke ist.',
      it: '…Network Deployment li suddivide per vendor, banda o regione… e Cluster Sites Density confronta quanto è densa ogni rete lungo il percorso.',
      pt: '…o Network Deployment divide-os por fabricante, banda ou região… e o Cluster Sites Density compara a densidade de cada rede ao longo do percurso.',
    }, do: async (r) => {
      await toPanel(r, '#section-network-deployment');
      await choose(r, '#ni-deployment-group', 'RAN Vendor');
      await r.settle();
      await r.scroll(300);
      await toPanel(r, '#section-cluster-sites-density');
      await r.scroll(300);
    } },
    { say: {
      en: "And Spectrum puts it all together: what each operator is licensed, what's deployed in the inventory... and the bandwidth the tests actually used.",
      es: 'Y Spectrum lo junta todo: lo que tiene licenciado cada operador, lo desplegado en el inventario… y el ancho de banda que usaron de verdad los tests.',
      fr: "Et Spectrum rassemble tout : ce que chaque opérateur a sous licence, ce qui est déployé dans l'inventaire… et la bande passante réellement utilisée par les tests.",
      de: 'Und Spectrum bringt alles zusammen: was jeder Betreiber lizenziert hat, was im Inventar ausgebaut ist… und welche Bandbreite die Tests wirklich genutzt haben.',
      it: "E Spectrum mette tutto insieme: cosa ha in licenza ogni operatore, cosa è installato nell'inventario… e la banda che i test hanno usato davvero.",
      pt: 'E o Spectrum junta tudo: o que cada operador tem licenciado, o que está instalado no inventário… e a largura de banda que os testes usaram de facto.',
    }, do: async (r) => { await toPanel(r, '#section-spectrum'); await r.scroll(400); await r.scroll(400); } },

    { section: { title: 'Share it', text: 'Themes, favourites and reports' },
      do: async (r) => { await r.scrollTop(); await toPanel(r, '#ni-favourite', 330); } },
    { say: {
      en: "When an analysis is worth keeping, I give it a name and save it as a favourite, so anyone in the workspace can open it again in one click.",
      es: 'Cuando un análisis merece la pena, le pongo un nombre y lo guardo como favorito, así cualquiera del espacio de trabajo lo vuelve a abrir con un clic.',
      fr: "Quand une analyse vaut le coup, je lui donne un nom et je l'enregistre en favori : n'importe qui dans l'espace de travail peut la rouvrir en un clic.",
      de: 'Wenn sich eine Analyse lohnt, gebe ich ihr einen Namen und speichere sie als Favorit, so kann sie jeder im Workspace mit einem Klick wieder öffnen.',
      it: "Quando un'analisi vale la pena, le do un nome e la salvo come preferito, così chiunque nel workspace la riapre con un clic.",
      pt: 'Quando uma análise vale a pena, dou-lhe um nome e guardo-a como favorito, para qualquer pessoa do workspace a voltar a abrir com um clique.',
    }, do: async (r) => {
      await r.type('#ni-favourite-name', 'Latest campaign - LTE by operator');
      await r.click('#ni-favourite-save');
      await r.settle();
    } },
    { say: {
      en: "The theme up here colours every chart, and Export PowerPoint or Word builds the whole summary in that same look. That's Network Insights: from the samples, all the way to the sites and the spectrum.",
      es: 'El tema de aquí arriba colorea todos los gráficos, y Export PowerPoint o Word crea el resumen completo con ese mismo estilo. Eso es Network Insights: de las muestras hasta los emplazamientos y el espectro.',
      fr: "Le thème, ici en haut, colore tous les graphiques, et Export PowerPoint ou Word produit tout le résumé dans le même style. Voilà Network Insights : des échantillons jusqu'aux sites et au spectre.",
      de: 'Das Theme hier oben färbt jedes Diagramm, und Export PowerPoint oder Word erstellt die ganze Zusammenfassung im selben Look. Das ist Network Insights: von den Messpunkten bis zu den Standorten und dem Spektrum.',
      it: 'Il tema qui in alto colora ogni grafico, ed Export PowerPoint o Word crea tutto il riepilogo con lo stesso stile. Questo è Network Insights: dai campioni fino ai siti e allo spettro.',
      pt: 'O tema aqui em cima dá cor a todos os gráficos, e o Export PowerPoint ou Word cria o resumo completo com o mesmo estilo. Isto é o Network Insights: das amostras até aos sites e ao espetro.',
    }, do: async (r) => { await r.hover('.section-bar-theme select'); await r.hover('[data-ni-export="powerpoint"]'); await r.hover('[data-ni-export="word"]'); } },
  ],
};
