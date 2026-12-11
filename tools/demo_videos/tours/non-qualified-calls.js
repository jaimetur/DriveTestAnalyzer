// The demo of Non-Qualified Calls (see recorder.js). Each step says its line (English, with the subtitles in other
// languages) while it does what it shows; a `section` step shows the title card of a section with the music alone.

// Goes to a panel of the page with its link in the section bar (hidden behind a section card).
const panel = (href) => async (r) => {
  await r.evaluate(`document.querySelector('#nq-view-switch a[href="${href}"]').click()`);
  await new Promise((resolve) => setTimeout(resolve, 1500));
};
// Opens a tab of the call drawer and brings its content into view.
const drawerTab = async (r, tab) => {
  await r.click(`#nq-drawer-tabs [data-nq-tab="${tab}"]`);
  await r.settle();
  await r.evaluate(`(() => { const d = document.querySelector('#nq-drawer'); const t = document.querySelector('#nq-drawer-tabs');
    d.scrollTo({ top: t.getBoundingClientRect().top - d.getBoundingClientRect().top + d.scrollTop - 70, behavior: 'smooth' }); })()`);
  await new Promise((resolve) => setTimeout(resolve, 900));
};

module.exports = {
  id: 'non-qualified-calls',
  title: 'Non-Qualified Calls',
  order: 6,
  accent: '#B0234F',
  start: '/non-qualified-calls',
  cover: { kicker: 'Module demo', text: 'Every call and test that did not complete: what to analyse first, why it failed, where, and who follows it up.' },
  steps: [
    { say: {
      en: "Hi! Today I'll walk you through Non-Qualified Calls, our NQ Analysis Center. Every Voice call, Speech sample and Data test that didn't complete lands here... failed, dropped, cut off... and the whole team follows each one up, from the root cause to the fix.",
      es: '¡Hola! Hoy te enseño Non-Qualified Calls, nuestro NQ Analysis Center. Aquí llega cada llamada de voz, muestra de Speech y test de datos que no se completó… fallida, caída, cortada… y todo el equipo hace el seguimiento de cada una, desde la causa raíz hasta la solución.',
      fr: "Bonjour ! Aujourd'hui je vous présente Non-Qualified Calls, notre NQ Analysis Center. Chaque appel Voice, échantillon Speech et test Data qui n'a pas abouti arrive ici… échoué, coupé, interrompu… et toute l'équipe suit chacun, de la cause racine jusqu'à la correction.",
      de: 'Hallo! Heute zeige ich dir Non-Qualified Calls, unser NQ Analysis Center. Jeder Voice-Anruf, jede Speech-Probe und jeder Datentest, der nicht abgeschlossen wurde, landet hier… fehlgeschlagen, abgebrochen, unterbrochen… und das ganze Team verfolgt jeden Fall, von der Ursache bis zur Lösung.',
      it: "Ciao! Oggi ti mostro Non-Qualified Calls, il nostro NQ Analysis Center. Qui arriva ogni chiamata Voice, campione Speech e test Data che non si è completato… fallito, caduto, interrotto… e tutto il team segue ognuno, dalla causa radice fino alla soluzione.",
      pt: 'Olá! Hoje mostro-te o Non-Qualified Calls, o nosso NQ Analysis Center. Aqui chega cada chamada de voz, amostra de Speech e teste de dados que não terminou… falhada, caída, cortada… e toda a equipa acompanha cada uma, da causa raiz até à solução.',
    }, do: async (r) => { await r.hover('#nq-view-switch a[href="#section-filters"]'); await r.hover('#nq-view-switch a[href="#section-progress-view"]'); } },
    { say: {
      en: "The page is one long analysis center. This bar takes me to any panel... and the count up here always tells me how many calls my filters keep, and how many are waiting in the queues.",
      es: 'La página es un gran centro de análisis. Esta barra me lleva a cualquier panel… y el contador de aquí arriba siempre me dice cuántas llamadas dejan mis filtros y cuántas esperan en las colas.',
      fr: "La page est un grand centre d'analyse. Cette barre m'amène à n'importe quel panneau… et le compteur, ici, me dit toujours combien d'appels gardent mes filtres et combien attendent dans les files.",
      de: 'Die Seite ist ein einziges großes Analysezentrum. Diese Leiste bringt mich zu jedem Panel… und der Zähler hier oben sagt mir immer, wie viele Anrufe meine Filter behalten und wie viele in den Warteschlangen warten.',
      it: "La pagina è un unico grande centro di analisi. Questa barra mi porta a qualsiasi pannello… e il contatore qui in alto mi dice sempre quante chiamate tengono i miei filtri e quante aspettano nelle code.",
      pt: 'A página é um grande centro de análise. Esta barra leva-me a qualquer painel… e o contador aqui em cima diz-me sempre quantas chamadas os meus filtros mantêm e quantas esperam nas filas.',
    }, do: async (r) => { await r.scroll(500); await r.hover('#nq-sync'); } },

    { section: { title: 'Filters', text: 'Choose the calls you want to look at' }, do: panel('#section-filters') },
    { say: {
      en: "Filters come in families: the general ones, like campaign, operator or service... then what each RCA source found... the fields the tool fills on its own... and what the analysts wrote.",
      es: 'Los filtros van por familias: los generales, como campaña, operador o servicio… luego lo que encontró cada fuente de RCA… los campos que la herramienta rellena sola… y lo que escribieron los analistas.',
      fr: "Les filtres sont regroupés par familles : les généraux, comme la campagne, l'opérateur ou le service… puis ce qu'a trouvé chaque source de RCA… les champs que l'outil remplit seul… et ce qu'ont écrit les analystes.",
      de: 'Die Filter sind in Familien gruppiert: die allgemeinen wie Kampagne, Betreiber oder Dienst… dann, was jede RCA-Quelle gefunden hat… die Felder, die das Tool selbst füllt… und was die Analysten geschrieben haben.',
      it: "I filtri sono divisi in famiglie: quelli generali, come campagna, operatore o servizio… poi quello che ha trovato ogni fonte RCA… i campi che lo strumento compila da solo… e quello che hanno scritto gli analisti.",
      pt: 'Os filtros estão organizados por famílias: os gerais, como campanha, operador ou serviço… depois o que cada fonte de RCA encontrou… os campos que a ferramenta preenche sozinha… e o que os analistas escreveram.',
    }, do: async (r) => { await r.scroll(400); await r.scroll(500); await r.scroll(500); } },
    { say: {
      en: "And if I just want to find something quickly, I type it here. Let's say... Glasgow. Every panel follows at once. Reset brings everything back.",
      es: 'Y si solo quiero encontrar algo rápido, lo escribo aquí. Por ejemplo… Glasgow. Todos los paneles siguen al instante. Reset lo devuelve todo como estaba.',
      fr: "Et si je veux juste trouver quelque chose vite, je le tape ici. Disons… Glasgow. Tous les panneaux suivent aussitôt. Reset remet tout comme avant.",
      de: 'Und wenn ich nur schnell etwas finden will, tippe ich es hier ein. Sagen wir… Glasgow. Alle Panels ziehen sofort mit. Reset stellt alles wieder her.',
      it: 'E se voglio solo trovare qualcosa al volo, lo scrivo qui. Diciamo… Glasgow. Tutti i pannelli si aggiornano subito. Reset riporta tutto com’era.',
      pt: 'E se só quiser encontrar algo depressa, escrevo-o aqui. Por exemplo… Glasgow. Todos os painéis acompanham de imediato. Reset repõe tudo.',
    }, do: async (r) => { await r.type('#nq-search', 'Glasgow'); await r.settle(); await r.hover('#nq-search'); await new Promise((s) => setTimeout(s, 1500)); await r.click('#nq-reset'); await r.settle(); } },

    { section: { title: 'NQ Hotspots', text: 'Failures rarely come alone' }, do: panel('#section-nq-hotspots-clustered-time-window-issues') },
    { say: {
      en: "Failures rarely come alone, so the tool groups them. A cluster is calls failing close together... a time-window issue is the same car failing again and again... and a hotspot puts both together. One analysis can explain them all.",
      es: 'Los fallos rara vez vienen solos, así que la herramienta los agrupa. Un cluster son llamadas que fallan muy cerca… un time-window issue es el mismo coche fallando una y otra vez… y un hotspot junta las dos cosas. Un solo análisis puede explicarlas todas.',
      fr: "Les échecs arrivent rarement seuls, alors l'outil les regroupe. Un cluster, ce sont des appels qui échouent tout près les uns des autres… un time-window issue, la même voiture qui échoue encore et encore… et un hotspot réunit les deux. Une seule analyse peut tout expliquer.",
      de: 'Fehler kommen selten allein, deshalb gruppiert das Tool sie. Ein Cluster sind Anrufe, die nah beieinander scheitern… ein Time-Window-Issue ist dasselbe Auto, das immer wieder scheitert… und ein Hotspot fasst beides zusammen. Eine einzige Analyse kann alle erklären.',
      it: "I fallimenti raramente arrivano da soli, quindi lo strumento li raggruppa. Un cluster sono chiamate che falliscono vicine… un time-window issue è la stessa auto che fallisce più volte di fila… e un hotspot mette insieme le due cose. Una sola analisi può spiegarle tutte.",
      pt: 'As falhas raramente vêm sozinhas, por isso a ferramenta agrupa-as. Um cluster são chamadas que falham muito perto… um time-window issue é o mesmo carro a falhar uma e outra vez… e um hotspot junta as duas coisas. Uma só análise pode explicá-las todas.',
    }, do: async (r) => { await r.scroll(400); await r.hover('#nq-clusters table tbody tr'); await r.scroll(600); } },

    { section: { title: 'NQ Prioritization & Queues', text: 'What to analyse first' }, do: panel('#section-nq-prioritization-queues') },
    { say: {
      en: "Now, nobody can analyse thousands of calls at once. NQ Prioritization works out how many scoring points each call costs, spots repeated issues, and a strategy fills a Priority for every call.",
      es: 'Nadie puede analizar miles de llamadas a la vez. NQ Prioritization calcula cuántos puntos de scoring cuesta cada llamada, detecta los problemas repetidos y una estrategia le pone una prioridad a cada una.',
      fr: "Personne ne peut analyser des milliers d'appels d'un coup. NQ Prioritization calcule combien de points de scoring coûte chaque appel, repère les problèmes répétés, et une stratégie donne une priorité à chacun.",
      de: 'Niemand kann Tausende Anrufe auf einmal analysieren. NQ Prioritization berechnet, wie viele Scoring-Punkte jeder Anruf kostet, erkennt wiederholte Probleme, und eine Strategie vergibt jedem Anruf eine Priorität.',
      it: 'Nessuno può analizzare migliaia di chiamate tutte insieme. NQ Prioritization calcola quanti punti di scoring costa ogni chiamata, individua i problemi ripetuti e una strategia assegna una priorità a ciascuna.',
      pt: 'Ninguém consegue analisar milhares de chamadas de uma vez. O NQ Prioritization calcula quantos pontos de scoring custa cada chamada, deteta problemas repetidos e uma estratégia dá uma prioridade a cada uma.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#nq-priority-kpis'); await r.scroll(400); } },
    { say: {
      en: "Then the calls wait in a Voice queue and a Data queue, the most valuable first. From here I can take a call myself, or assign it to an analyst of my team.",
      es: 'Después las llamadas esperan en una cola de Voice y otra de Data, las más valiosas primero. Desde aquí puedo quedarme una llamada o asignársela a un analista de mi equipo.',
      fr: "Ensuite, les appels attendent dans une file Voice et une file Data, les plus importants d'abord. D'ici, je peux prendre un appel moi-même ou l'attribuer à un analyste de mon équipe.",
      de: 'Dann warten die Anrufe in einer Voice- und einer Data-Warteschlange, die wertvollsten zuerst. Von hier aus kann ich einen Anruf selbst übernehmen oder einem Analysten meines Teams zuweisen.',
      it: 'Poi le chiamate aspettano in una coda Voice e in una coda Data, le più importanti per prime. Da qui posso prendere una chiamata io stesso o assegnarla a un analista del mio team.',
      pt: 'Depois as chamadas esperam numa fila de Voice e noutra de Data, as mais valiosas primeiro. Daqui posso ficar com uma chamada ou atribuí-la a um analista da minha equipa.',
    }, do: async (r) => { await r.scroll(500); await r.click('.nq-queue-view', 'Unassigned'); await r.settle(); await r.hover('.nq-queue-assign-one'); } },
    { say: {
      en: "And Scoring Impact shows exactly which KPIs those calls make us lose points in.",
      es: 'Y Scoring Impact muestra exactamente en qué KPI nos hacen perder puntos esas llamadas.',
      fr: "Et Scoring Impact montre exactement sur quels KPI ces appels nous font perdre des points.",
      de: 'Und Scoring Impact zeigt genau, in welchen KPIs uns diese Anrufe Punkte kosten.',
      it: 'E Scoring Impact mostra esattamente in quali KPI quelle chiamate ci fanno perdere punti.',
      pt: 'E o Scoring Impact mostra exatamente em que KPI essas chamadas nos fazem perder pontos.',
    }, do: async (r) => { await r.click('.nq-queue-view', 'All'); await r.scroll(900); } },

    { section: { title: 'NQ Calls', text: 'Every call, with its follow-up' }, do: panel('#section-nq-calls') },
    { say: {
      en: "This is the list of the calls. Each row has its failure, the root cause the sources recommend, the points it loses, its priority, the analyst, the team and the status. I can even change most of them right here, in the row.",
      es: 'Esta es la lista de llamadas. Cada fila tiene su fallo, la causa raíz que recomiendan las fuentes, los puntos que pierde, su prioridad, el analista, el equipo y el estado. Casi todo se puede cambiar aquí mismo, en la fila.',
      fr: "Voici la liste des appels. Chaque ligne a son échec, la cause racine recommandée par les sources, les points perdus, sa priorité, l'analyste, l'équipe et le statut. Je peux même changer presque tout ici, dans la ligne.",
      de: 'Das ist die Liste der Anrufe. Jede Zeile zeigt den Fehler, die von den Quellen empfohlene Ursache, die verlorenen Punkte, die Priorität, den Analysten, das Team und den Status. Das meiste kann ich direkt hier in der Zeile ändern.',
      it: "Questa è la lista delle chiamate. Ogni riga ha il suo errore, la causa radice consigliata dalle fonti, i punti persi, la priorità, l'analista, il team e lo stato. Quasi tutto si può cambiare direttamente qui, nella riga.",
      pt: 'Esta é a lista das chamadas. Cada linha tem a falha, a causa raiz que as fontes recomendam, os pontos que perde, a prioridade, o analista, a equipa e o estado. Quase tudo se pode mudar aqui mesmo, na linha.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#nq-rows .nq-root-suggestion'); await r.hover('#nq-rows .nq-points-lost'); await r.hover('#nq-rows .nq-pill-status'); } },
    { say: {
      en: "Every column has its own filter. Let me keep only the calls whose analysis is finished...",
      es: 'Cada columna tiene su propio filtro. Me quedo solo con las llamadas cuyo análisis ya ha terminado…',
      fr: "Chaque colonne a son propre filtre. Je ne garde que les appels dont l'analyse est terminée…",
      de: 'Jede Spalte hat ihren eigenen Filter. Ich behalte nur die Anrufe, deren Analyse abgeschlossen ist…',
      it: "Ogni colonna ha il suo filtro. Tengo solo le chiamate con l'analisi già finita…",
      pt: 'Cada coluna tem o seu próprio filtro. Fico só com as chamadas cuja análise já terminou…',
    }, do: async (r) => {
      await r.click('button[aria-label="Filter by Global Status"]');
      await r.click('.nq-column-filter-list label', 'Analysis Finished');
      await r.click('.nq-column-filter-actions button', 'Apply');
      await r.settle();
    } },

    { section: { title: 'Inside a call', text: 'Six steps, from the map to the plan' },
      do: async (r) => { await r.evaluate("document.querySelector('#nq-rows tr td.nq-stacked').click()"); await new Promise((s) => setTimeout(s, 2500)); } },
    { say: {
      en: "A click opens the call. On top, its status, priority, team, analyst and reviewer... the root cause decided... why it was prioritized... and its six phases, from the map to the planning.",
      es: 'Un clic abre la llamada. Arriba, su estado, prioridad, equipo, analista y revisor… la causa raíz decidida… por qué se priorizó… y sus seis fases, del mapa a la planificación.',
      fr: "Un clic ouvre l'appel. En haut, son statut, sa priorité, l'équipe, l'analyste et le relecteur… la cause racine décidée… pourquoi il a été priorisé… et ses six phases, de la carte à la planification.",
      de: 'Ein Klick öffnet den Anruf. Oben sein Status, die Priorität, Team, Analyst und Reviewer… die festgelegte Ursache… warum er priorisiert wurde… und seine sechs Phasen, von der Karte bis zur Planung.',
      it: "Un clic apre la chiamata. In alto, lo stato, la priorità, il team, l'analista e il revisore… la causa radice decisa… perché è stata prioritizzata… e le sue sei fasi, dalla mappa alla pianificazione.",
      pt: 'Um clique abre a chamada. Em cima, o estado, a prioridade, a equipa, o analista e o revisor… a causa raiz decidida… porque foi priorizada… e as suas seis fases, do mapa ao planeamento.',
    }, do: async (r) => { await r.hover('#nq-drawer .nq-pill-status'); await r.hover('#nq-drawer .nq-pill-analyst'); await r.hover('#nq-drawer .nq-phase-step'); } },
    { say: {
      en: "Step one is the Activity: everything that happened to the call, and a comment thread for the whole team. Let me leave a note.",
      es: 'El paso uno es la actividad: todo lo que le ha pasado a la llamada y un hilo de comentarios para todo el equipo. Dejo una nota.',
      fr: "La première étape, c'est l'activité : tout ce qui est arrivé à l'appel, et un fil de commentaires pour toute l'équipe. Je laisse une note.",
      de: 'Schritt eins ist die Aktivität: alles, was mit dem Anruf passiert ist, und ein Kommentar-Thread für das ganze Team. Ich hinterlasse eine Notiz.',
      it: "Il primo passo è l'attività: tutto ciò che è successo alla chiamata e un thread di commenti per tutto il team. Lascio una nota.",
      pt: 'O passo um é a atividade: tudo o que aconteceu à chamada e um fio de comentários para toda a equipa. Deixo uma nota.',
    }, do: async (r) => {
      await drawerTab(r, 'general');
      await r.type('#nq-composer [contenteditable="true"]', 'Checked in the demo: same cause as the other calls of this site.');
      await r.click('#nq-composer .nq-primary-action', 'Add Comment');
      await r.settle();
    } },
    { say: {
      en: "Step two, Map Analysis. Here's where it failed, its way, and the other Non-Qualified Calls around it... I can zoom, change the radius, or colour them by site or call type.",
      es: 'Paso dos, Map Analysis. Aquí se ve dónde falló, su recorrido y las otras llamadas no cualificadas de alrededor… puedo hacer zoom, cambiar el radio o colorearlas por emplazamiento o tipo de llamada.',
      fr: "Deuxième étape, Map Analysis. On voit où il a échoué, son trajet et les autres Non-Qualified Calls autour… je peux zoomer, changer le rayon ou les colorer par site ou type d'appel.",
      de: 'Schritt zwei, Map Analysis. Hier sehe ich, wo er gescheitert ist, seinen Weg und die anderen Non-Qualified Calls ringsum… ich kann zoomen, den Radius ändern oder sie nach Standort oder Anruftyp einfärben.',
      it: "Passo due, Map Analysis. Qui vedo dove è fallita, il suo percorso e le altre Non-Qualified Calls intorno… posso zoomare, cambiare il raggio o colorarle per sito o tipo di chiamata.",
      pt: 'Passo dois, Map Analysis. Aqui vejo onde falhou, o seu percurso e as outras Non-Qualified Calls à volta… posso fazer zoom, mudar o raio ou colori-las por site ou tipo de chamada.',
    }, do: async (r) => { await drawerTab(r, 'map'); await r.waitFor('#nq-drawer .nq-map-canvas', 45000); await r.settle(); await r.hover('#nq-drawer .nq-map-canvas'); await new Promise((s) => setTimeout(s, 1500)); await r.scroll(500); await r.hover('#nq-drawer .nq-map-diagnosis'); await r.scroll(-500); } },
    { say: {
      en: "Step three, the RCA. Every source proposes its root cause side by side: the DT Analyzer RCA, the NetCheck RCA and the RadioLogs RCA. Where they agree, the tool recommends the cause... and the analyst decides.",
      es: 'Paso tres, el RCA. Cada fuente propone su causa raíz, una al lado de la otra: el DT Analyzer RCA, el NetCheck RCA y el RadioLogs RCA. Donde coinciden, la herramienta recomienda la causa… y el analista decide.',
      fr: "Troisième étape, le RCA. Chaque source propose sa cause racine, côte à côte : le DT Analyzer RCA, le NetCheck RCA et le RadioLogs RCA. Quand elles concordent, l'outil recommande la cause… et l'analyste décide.",
      de: 'Schritt drei, die RCA. Jede Quelle schlägt ihre Ursache vor, nebeneinander: die DT Analyzer RCA, die NetCheck RCA und die RadioLogs RCA. Wo sie übereinstimmen, empfiehlt das Tool die Ursache… und der Analyst entscheidet.',
      it: "Passo tre, l'RCA. Ogni fonte propone la sua causa radice, una accanto all'altra: il DT Analyzer RCA, il NetCheck RCA e il RadioLogs RCA. Dove concordano, lo strumento consiglia la causa… e decide l'analista.",
      pt: 'Passo três, o RCA. Cada fonte propõe a sua causa raiz, lado a lado: o DT Analyzer RCA, o NetCheck RCA e o RadioLogs RCA. Onde concordam, a ferramenta recomenda a causa… e o analista decide.',
    }, do: async (r) => { await drawerTab(r, 'rca'); await r.scroll(300); await r.hover('#nq-drawer .nq-source-card.is-dta'); await r.click('#nq-drawer .nq-evidence-link'); await r.settle(); } },
    { say: {
      en: "Then Failure Details, with the radio and the cells at the moment it failed... the Analysis, with the findings and the proposed measure... and Implementation and Planning, until the fix is on air.",
      es: 'Luego Failure Details, con la radio y las celdas en el momento del fallo… el Analysis, con los hallazgos y la medida propuesta… e Implementation y Planning, hasta que la solución está en el aire.',
      fr: "Ensuite Failure Details, avec la radio et les cellules au moment de l'échec… l'Analysis, avec les constats et la mesure proposée… puis Implementation et Planning, jusqu'à ce que la correction soit en service.",
      de: 'Dann Failure Details, mit dem Funk und den Zellen im Moment des Fehlers… die Analysis, mit den Befunden und der vorgeschlagenen Maßnahme… und Implementation und Planning, bis die Lösung live ist.',
      it: "Poi Failure Details, con la radio e le celle al momento del fallimento… l'Analysis, con i risultati e la misura proposta… e Implementation e Planning, finché la soluzione è in onda.",
      pt: 'Depois Failure Details, com o rádio e as células no momento da falha… a Analysis, com as conclusões e a medida proposta… e Implementation e Planning, até a solução estar no ar.',
    }, do: async (r) => { await drawerTab(r, 'failure_event'); await r.scroll(300); await drawerTab(r, 'analysis'); await r.scroll(300); await drawerTab(r, 'implementation'); } },
    { say: {
      en: "And with these arrows I move to the next call, without closing anything.",
      es: 'Y con estas flechas paso a la siguiente llamada, sin cerrar nada.',
      fr: "Et avec ces flèches, je passe à l'appel suivant sans rien fermer.",
      de: 'Und mit diesen Pfeilen springe ich zum nächsten Anruf, ohne etwas zu schließen.',
      it: 'E con queste frecce passo alla chiamata successiva, senza chiudere nulla.',
      pt: 'E com estas setas passo para a chamada seguinte, sem fechar nada.',
    }, do: async (r) => { await r.click('#nq-drawer-next'); await r.settle(); await r.click('#nq-drawer-close'); await r.settle(); } },

    { section: { title: 'Summary & NQ Rate', text: 'The big picture, for management' }, do: async (r) => { await r.evaluate("document.querySelector('#nq-reset').click()"); await new Promise((s) => setTimeout(s, 1500)); await panel('#section-summary')(r); } },
    { say: {
      en: "The Summary is the executive view: open, closed, attended... and a breakdown by service, result, status, team, root cause and much more. Any bar drills straight down into its calls.",
      es: 'El Summary es la vista ejecutiva: abiertas, cerradas, atendidas… y el desglose por servicio, resultado, estado, equipo, causa raíz y mucho más. Cualquier barra baja directamente a sus llamadas.',
      fr: "Le Summary, c'est la vue de direction : ouverts, clos, traités… et la répartition par service, résultat, statut, équipe, cause racine et bien plus. Chaque barre mène directement à ses appels.",
      de: 'Die Summary ist die Management-Sicht: offen, geschlossen, bearbeitet… und die Aufteilung nach Dienst, Ergebnis, Status, Team, Ursache und vielem mehr. Jeder Balken führt direkt zu seinen Anrufen.',
      it: 'Il Summary è la vista per il management: aperte, chiuse, gestite… e la ripartizione per servizio, risultato, stato, team, causa radice e molto altro. Ogni barra porta direttamente alle sue chiamate.',
      pt: 'O Summary é a vista executiva: abertas, fechadas, atendidas… e a divisão por serviço, resultado, estado, equipa, causa raiz e muito mais. Qualquer barra leva diretamente às suas chamadas.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#nq-kpis'); await r.scroll(500); await r.scroll(400); } },
    { say: {
      en: "NQ Rate compares the share of Non-Qualified Calls of every campaign and operator... and Failures shows how they fail, by technology and by serving cell.",
      es: 'NQ Rate compara el porcentaje de llamadas no cualificadas de cada campaña y operador… y Failures muestra cómo fallan, por tecnología y por celda servidora.',
      fr: "NQ Rate compare la part de Non-Qualified Calls de chaque campagne et opérateur… et Failures montre comment ils échouent, par technologie et par cellule serveuse.",
      de: 'NQ Rate vergleicht den Anteil der Non-Qualified Calls jeder Kampagne und jedes Betreibers… und Failures zeigt, wie sie scheitern, nach Technologie und versorgender Zelle.',
      it: 'NQ Rate confronta la quota di Non-Qualified Calls di ogni campagna e operatore… e Failures mostra come falliscono, per tecnologia e per cella servente.',
      pt: 'O NQ Rate compara a percentagem de Non-Qualified Calls de cada campanha e operador… e o Failures mostra como falham, por tecnologia e por célula servidora.',
    }, do: async (r) => { await panel('#section-nq-rate-by-campaign-and-operator')(r); await r.click('#nq-rate-tabs .nq-rate-tab', 'Data'); await r.settle(); await r.scroll(500); await r.click('#nq-rate-tabs .nq-rate-tab', 'Voice'); await panel('#section-failures-by-type-technology-serving-cell')(r); await r.scroll(500); } },

    { section: { title: 'Root Causes', text: 'Four sources, one decision' }, do: panel('#section-root-cause-sources') },
    { say: {
      en: "RCA Sources puts the sources side by side: how many calls each one explains, and how often they agree with each other and with the analysts.",
      es: 'RCA Sources pone las fuentes una al lado de la otra: cuántas llamadas explica cada una y cuántas veces coinciden entre ellas y con los analistas.',
      fr: "RCA Sources met les sources côte à côte : combien d'appels chacune explique, et à quelle fréquence elles s'accordent entre elles et avec les analystes.",
      de: 'RCA Sources stellt die Quellen nebeneinander: wie viele Anrufe jede erklärt und wie oft sie untereinander und mit den Analysten übereinstimmen.',
      it: 'RCA Sources mette le fonti una accanto all’altra: quante chiamate spiega ciascuna e quanto spesso concordano tra loro e con gli analisti.',
      pt: 'O RCA Sources põe as fontes lado a lado: quantas chamadas cada uma explica e quantas vezes concordam entre si e com os analistas.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#nq-sources-kpis'); await r.scroll(500); } },
    { say: {
      en: "And Root Cause Analysis breaks them down by domain, category and cause... by call type, NR Mode and technology. I just pick the source I want to read.",
      es: 'Y Root Cause Analysis las desglosa por dominio, categoría y causa… por tipo de llamada, NR Mode y tecnología. Solo elijo la fuente que quiero ver.',
      fr: "Et Root Cause Analysis les répartit par domaine, catégorie et cause… par type d'appel, NR Mode et technologie. Je choisis simplement la source que je veux lire.",
      de: 'Und Root Cause Analysis schlüsselt sie nach Domäne, Kategorie und Ursache auf… nach Anruftyp, NR Mode und Technologie. Ich wähle einfach die Quelle, die ich sehen will.',
      it: 'E Root Cause Analysis le suddivide per dominio, categoria e causa… per tipo di chiamata, NR Mode e tecnologia. Scelgo solo la fonte che voglio leggere.',
      pt: 'E o Root Cause Analysis divide-as por domínio, categoria e causa… por tipo de chamada, NR Mode e tecnologia. Só escolho a fonte que quero ver.',
    }, do: async (r) => { await panel('#section-root-cause-analysis')(r); await r.click('[data-nq-root-source="netcheck"]'); await r.settle(); await r.scroll(500); await r.click('[data-nq-root-source="dta"]'); await r.settle(); } },

    { section: { title: 'Lifecycle & Progress', text: 'Follow the team, week by week' }, do: panel('#section-lifecycle-phases') },
    { say: {
      en: "Lifecycle shows the calls moving through their statuses, from Not Attended to Closed... how long they stay in each one, and which ones are stalled.",
      es: 'Lifecycle muestra las llamadas pasando por sus estados, de Not Attended a Closed… cuánto tiempo pasan en cada uno y cuáles están paradas.',
      fr: "Lifecycle montre les appels qui passent d'un statut à l'autre, de Not Attended à Closed… combien de temps ils restent dans chacun, et lesquels sont bloqués.",
      de: 'Lifecycle zeigt, wie die Anrufe durch ihre Status wandern, von Not Attended bis Closed… wie lange sie in jedem bleiben und welche feststecken.',
      it: 'Lifecycle mostra le chiamate che passano da uno stato all’altro, da Not Attended a Closed… quanto restano in ciascuno e quali sono ferme.',
      pt: 'O Lifecycle mostra as chamadas a passar pelos estados, de Not Attended a Closed… quanto tempo ficam em cada um e quais estão paradas.',
    }, do: async (r) => { await r.scroll(400); await r.hover('#nq-life-pipeline'); await r.scroll(500); } },
    { say: {
      en: "And Progress View follows the work week by week: what was detected, attended and closed, the backlog, and the workload of every team and analyst.",
      es: 'Y Progress View sigue el trabajo semana a semana: lo detectado, atendido y cerrado, el backlog y la carga de cada equipo y analista.',
      fr: "Et Progress View suit le travail semaine après semaine : ce qui a été détecté, traité et clos, le backlog, et la charge de chaque équipe et analyste.",
      de: 'Und Progress View verfolgt die Arbeit Woche für Woche: was erkannt, bearbeitet und geschlossen wurde, den Rückstand und die Auslastung jedes Teams und Analysten.',
      it: 'E Progress View segue il lavoro settimana per settimana: cosa è stato rilevato, gestito e chiuso, il backlog e il carico di ogni team e analista.',
      pt: 'E o Progress View acompanha o trabalho semana a semana: o que foi detetado, atendido e fechado, o backlog e a carga de cada equipa e analista.',
    }, do: async (r) => { await panel('#section-progress-view')(r); await r.scroll(500); await r.hover('#nq-timeline-chart'); await r.scroll(600); } },

    { section: { title: 'Configure & Export', text: 'Built around your team' }, do: async (r) => { await r.scrollTop(); await panel('#section-filters')(r); } },
    { say: {
      en: "Admins shape all of this in NQ Analysis Configuration: the fields and sections, the statuses and teams, the rules that move the status, the Root Cause Catalog... and the rules of the DT Analyzer RCA.",
      es: 'Los administradores configuran todo esto en NQ Analysis Configuration: los campos y secciones, los estados y equipos, las reglas que mueven el estado, el Root Cause Catalog… y las reglas del DT Analyzer RCA.',
      fr: "Les administrateurs règlent tout cela dans NQ Analysis Configuration : les champs et sections, les statuts et équipes, les règles qui font avancer le statut, le Root Cause Catalog… et les règles du DT Analyzer RCA.",
      de: 'Admins gestalten all das in der NQ Analysis Configuration: Felder und Abschnitte, Status und Teams, die Regeln, die den Status weiterschalten, den Root Cause Catalog… und die Regeln der DT Analyzer RCA.',
      it: "Gli amministratori configurano tutto questo in NQ Analysis Configuration: campi e sezioni, stati e team, le regole che fanno avanzare lo stato, il Root Cause Catalog… e le regole del DT Analyzer RCA.",
      pt: 'Os administradores configuram tudo isto em NQ Analysis Configuration: os campos e secções, os estados e equipas, as regras que fazem avançar o estado, o Root Cause Catalog… e as regras do DT Analyzer RCA.',
    }, do: async (r) => {
      await r.hover('#nq-config-toggle');
      await r.evaluate("document.querySelector('#nq-options-open').click()");
      await r.settle();
      await r.hover('#nq-options-dialog');
      await r.scroll(400);
      await new Promise((s) => setTimeout(s, 1200));
      await r.key('Escape');
      await r.evaluate("document.querySelector('#nq-status-rules-open').click()");
      await r.settle();
      await r.hover('#nq-status-rules-dialog');
      await r.scroll(400);
      await new Promise((s) => setTimeout(s, 1200));
      await r.key('Escape');
    } },
    { say: {
      en: "And when it's time to report, the calls go to Excel, PowerPoint or Word in one click. So that's Non-Qualified Calls: every failure found, prioritized, explained and followed up by the whole team... no call left behind.",
      es: 'Y cuando toca informar, las llamadas salen a Excel, PowerPoint o Word con un clic. Eso es Non-Qualified Calls: cada fallo encontrado, priorizado, explicado y seguido por todo el equipo… sin dejar ninguna llamada atrás.',
      fr: "Et au moment du reporting, les appels partent vers Excel, PowerPoint ou Word en un clic. Voilà Non-Qualified Calls : chaque échec trouvé, priorisé, expliqué et suivi par toute l'équipe… aucun appel oublié.",
      de: 'Und wenn es ans Berichten geht, landen die Anrufe mit einem Klick in Excel, PowerPoint oder Word. Das ist Non-Qualified Calls: jeder Fehler gefunden, priorisiert, erklärt und vom ganzen Team verfolgt… kein Anruf bleibt zurück.',
      it: 'E quando è il momento del report, le chiamate vanno in Excel, PowerPoint o Word con un clic. Questo è Non-Qualified Calls: ogni fallimento trovato, prioritizzato, spiegato e seguito da tutto il team… nessuna chiamata lasciata indietro.',
      pt: 'E quando chega a hora do relatório, as chamadas vão para Excel, PowerPoint ou Word com um clique. Isto é o Non-Qualified Calls: cada falha encontrada, priorizada, explicada e acompanhada por toda a equipa… nenhuma chamada fica para trás.',
    }, do: async (r) => { await r.hover('button', 'Export PPT'); await r.hover('button', 'Export Word'); await r.scrollTop(); } },
  ],
};
