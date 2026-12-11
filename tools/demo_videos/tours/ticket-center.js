// The demo of Ticket Center (see recorder.js). Each step says its line (English, with the subtitles in other languages)
// while it does what it shows; a `section` step shows the title card of a section with the music alone.
module.exports = {
  id: 'ticket-center',
  title: 'Ticket Center',
  order: 12,
  accent: '#DC2626',
  start: '/tickets',
  cover: { kicker: 'Module demo', text: 'Report a bug or an idea, follow it to the fix and see how the tickets are going.' },
  steps: [
    { say: {
      en: "Hi! Let me show you Ticket Center. It's where everyone reports the bugs they find, suggests improvements, and asks for new features. And then, follows each one until it's fixed.",
      es: '¡Hola! Te enseño Ticket Center. Aquí todo el mundo informa de los errores que encuentra, sugiere mejoras y pide nuevas funciones. Y después sigue cada una hasta que se resuelve.',
      fr: "Bonjour ! Je vous montre Ticket Center. C'est là que chacun signale les bugs qu'il trouve, propose des améliorations et demande de nouvelles fonctions, puis suit chacune jusqu'à sa correction.",
      de: 'Hallo! Ich zeige dir das Ticket Center. Hier meldet jeder gefundene Fehler, schlägt Verbesserungen vor und wünscht sich neue Funktionen. Und verfolgt dann jedes Ticket, bis es gelöst ist.',
      it: 'Ciao! Ti mostro Ticket Center. È qui che tutti segnalano i bug che trovano, suggeriscono miglioramenti e chiedono nuove funzioni. E poi seguono ognuno finché non viene risolto.',
      pt: 'Olá! Vou mostrar-te o Ticket Center. É aqui que todos reportam os erros que encontram, sugerem melhorias e pedem novas funcionalidades. E depois acompanham cada um até ser resolvido.',
    }, do: async (r) => { await r.hover('#tickets-tab-dashboard'); await r.scroll(200); } },

    { section: { title: 'The Dashboard', text: 'What is going on, at a glance' },
      do: async (r) => { await r.evaluate("document.querySelector('#tickets-tab-dashboard').click()"); await r.evaluate('window.scrollTo(0, 420)'); } },
    { say: {
      en: "I always start on the Dashboard. Here I can see how many tickets were created and resolved, which ones are still open... and, most importantly, what needs my attention first.",
      es: 'Yo siempre empiezo por el Dashboard. Aquí veo cuántos tickets se han creado y resuelto, cuáles siguen abiertos… y, sobre todo, qué necesita mi atención primero.',
      fr: "Je commence toujours par le Dashboard. J'y vois combien de tickets ont été créés et résolus, lesquels sont encore ouverts… et surtout, ce qui demande mon attention en premier.",
      de: 'Ich beginne immer mit dem Dashboard. Hier sehe ich, wie viele Tickets erstellt und gelöst wurden, welche noch offen sind… und vor allem, was zuerst meine Aufmerksamkeit braucht.',
      it: 'Comincio sempre dalla Dashboard. Qui vedo quanti ticket sono stati creati e risolti, quali sono ancora aperti… e soprattutto cosa richiede prima la mia attenzione.',
      pt: 'Começo sempre pelo Dashboard. Aqui vejo quantos tickets foram criados e resolvidos, quais continuam abertos… e, sobretudo, o que precisa primeiro da minha atenção.',
    }, do: async (r) => { await r.scroll(500); await r.hover('.tickets-period-option', 'This month'); } },
    { say: {
      en: 'The period up here drives every chart. So, if I switch to this month... everything follows.',
      es: 'El periodo de aquí arriba manda en todos los gráficos. Así que, si cambio a este mes… todo le sigue.',
      fr: 'La période, ici en haut, pilote tous les graphiques. Si je passe à ce mois-ci… tout suit.',
      de: 'Der Zeitraum hier oben steuert alle Diagramme. Wenn ich also auf diesen Monat wechsle… zieht alles mit.',
      it: 'Il periodo qui in alto guida tutti i grafici. Quindi, se passo a questo mese… tutto si adegua.',
      pt: 'O período aqui em cima comanda todos os gráficos. Por isso, se mudar para este mês… tudo acompanha.',
    }, do: async (r) => { await r.click('.tickets-period-option', 'This month'); await r.scroll(400); await r.click('.tickets-period-option', 'All time'); } },

    { section: { title: 'New Ticket', text: 'Report it well, the first time' },
      do: async (r) => { await r.evaluate("document.querySelector('#tickets-tab-new-ticket').click()"); await r.evaluate('window.scrollTo(0, 380)'); } },
    { say: {
      en: "Reporting something takes about a minute. I choose the type, say, an improvement, give it a clear title, and set how urgent it is.",
      es: 'Informar de algo lleva más o menos un minuto. Elijo el tipo, por ejemplo una mejora, le pongo un título claro y digo lo urgente que es.',
      fr: "Signaler quelque chose prend environ une minute. Je choisis le type, disons une amélioration, je lui donne un titre clair et j'indique son urgence.",
      de: 'Etwas zu melden dauert etwa eine Minute. Ich wähle den Typ, zum Beispiel eine Verbesserung, gebe einen klaren Titel ein und lege fest, wie dringend es ist.',
      it: "Segnalare qualcosa richiede circa un minuto. Scelgo il tipo, diciamo un miglioramento, gli do un titolo chiaro e indico quanto è urgente.",
      pt: 'Reportar algo leva mais ou menos um minuto. Escolho o tipo, por exemplo uma melhoria, dou-lhe um título claro e indico a urgência.',
    }, do: async (r) => {
      await r.click('#section-new-ticket label', 'Improvement');
      await r.type('#section-new-ticket input[name="title"]', 'Show the samples of each KPI in the GAP table');
      await r.click('#section-new-ticket label', 'P3');
    } },
    { say: {
      en: 'Then I describe it, with screenshots or files if they help. The ticket keeps the version of the tool and the date on its own.',
      es: 'Luego lo describo, con capturas o archivos si ayudan. El ticket guarda por sí solo la versión de la herramienta y la fecha.',
      fr: "Ensuite je le décris, avec des captures ou des fichiers si cela aide. Le ticket garde tout seul la version de l'outil et la date.",
      de: 'Dann beschreibe ich es, mit Screenshots oder Dateien, wenn sie helfen. Das Ticket merkt sich Version und Datum ganz von selbst.',
      it: "Poi lo descrivo, con screenshot o file se servono. Il ticket conserva da solo la versione dello strumento e la data.",
      pt: 'Depois descrevo-o, com capturas ou ficheiros se ajudarem. O ticket guarda sozinho a versão da ferramenta e a data.',
    }, do: async (r) => { await r.type('#section-new-ticket [contenteditable="true"]', 'It would help to see how many samples each KPI is calculated from.'); } },

    { section: { title: 'All Tickets', text: 'Find any ticket in seconds' },
      do: async (r) => { await r.evaluate("document.querySelector('#tickets-tab-tickets').click()"); await r.evaluate('window.scrollTo(0, 260)'); } },
    { say: {
      en: 'All Tickets lists every ticket, the latest activity first. Each chip filters the list. Let me keep only the bugs.',
      es: 'All Tickets muestra todos los tickets, con la última actividad primero. Cada etiqueta filtra la lista. Me quedo solo con los errores.',
      fr: "All Tickets liste tous les tickets, la dernière activité en premier. Chaque puce filtre la liste. Je ne garde que les bugs.",
      de: 'All Tickets listet alle Tickets auf, die neueste Aktivität zuerst. Jeder Chip filtert die Liste. Ich behalte nur die Fehler.',
      it: "All Tickets elenca tutti i ticket, con l'attività più recente per prima. Ogni etichetta filtra l'elenco. Tengo solo i bug.",
      pt: 'All Tickets mostra todos os tickets, a atividade mais recente primeiro. Cada etiqueta filtra a lista. Fico só com os erros.',
    }, do: async (r) => { await r.hover('a.tickets-title'); await r.click('button.tickets-chip[data-value="bug"]'); } },
    { say: {
      en: "And here's the one that worries me most. I open it... and its page tells the whole story: what happened, the version it was found in, and every change since.",
      es: 'Y aquí está el que más me preocupa. Lo abro… y su página cuenta toda la historia: qué pasó, la versión en la que se encontró y cada cambio desde entonces.',
      fr: "Et voici celui qui m'inquiète le plus. Je l'ouvre… et sa page raconte toute l'histoire : ce qui s'est passé, la version où il a été trouvé, et chaque changement depuis.",
      de: 'Und hier ist das, was mir am meisten Sorgen macht. Ich öffne es… und seine Seite erzählt die ganze Geschichte: was passiert ist, in welcher Version es gefunden wurde, und jede Änderung seitdem.',
      it: "Ed ecco quello che mi preoccupa di più. Lo apro… e la sua pagina racconta tutta la storia: cosa è successo, la versione in cui è stato trovato e ogni modifica da allora.",
      pt: 'E aqui está o que mais me preocupa. Abro-o… e a página conta a história toda: o que aconteceu, a versão em que foi encontrado e cada alteração desde então.',
    }, do: async (r) => { await r.click('a.tickets-title', 'wrong city'); await r.settle(); await r.scroll(300); } },
    { say: {
      en: "I'll leave a comment for the team. It's written in Markdown, so it reads just as I type it.",
      es: 'Dejo un comentario para el equipo. Se escribe en Markdown, así que se lee tal como lo escribo.',
      fr: "Je laisse un commentaire pour l'équipe. Il s'écrit en Markdown, donc il se lit exactement comme je le tape.",
      de: 'Ich hinterlasse dem Team einen Kommentar. Er wird in Markdown geschrieben, also liest er sich genau so, wie ich ihn tippe.',
      it: 'Lascio un commento per il team. Si scrive in Markdown, quindi si legge esattamente come lo digito.',
      pt: 'Deixo um comentário para a equipa. Escreve-se em Markdown, por isso lê-se tal como o escrevo.',
    }, do: async (r) => {
      await r.type('form [contenteditable="true"]', 'Reproduced in Glasgow: the map opens on London. Looking into it now.');
      await r.click('form button[type="submit"]', 'Comment');
      await r.settle();
    } },
    { say: {
      en: "And since I'm on it... I click Attend this ticket. It moves to In Progress, assigned to me, and the reporter gets told.",
      es: 'Y como me encargo yo… pulso Attend this ticket. Pasa a In Progress, asignado a mí, y se avisa a quien lo reportó.',
      fr: "Et comme je m'en occupe… je clique sur Attend this ticket. Il passe en In Progress, à mon nom, et la personne qui l'a signalé est prévenue.",
      de: 'Und da ich mich darum kümmere… klicke ich auf Attend this ticket. Es wechselt auf In Progress, mir zugewiesen, und wer es gemeldet hat, wird informiert.',
      it: 'E visto che me ne occupo io… clicco Attend this ticket. Passa a In Progress, assegnato a me, e chi lo ha segnalato viene avvisato.',
      pt: 'E como sou eu que trato dele… clico em Attend this ticket. Passa para In Progress, atribuído a mim, e quem o reportou é avisado.',
    }, do: async (r) => { await r.click('button', 'Attend this ticket'); await r.settle(); await r.scroll(-300); } },

    { section: { title: 'Statistics', text: 'How the tickets are going' },
      do: async (r) => { await r.goto('/tickets'); await r.evaluate("document.querySelector('#tickets-tab-statistics').click()"); await r.evaluate('window.scrollTo(0, 420)'); } },
    { say: {
      en: "Statistics is where I check how we're doing: the resolution rate, how long tickets take to resolve, the backlog over time, and which versions fixed what.",
      es: 'En Statistics veo cómo vamos: el porcentaje de resolución, cuánto tardan los tickets en resolverse, la evolución del backlog y qué versiones arreglaron qué.',
      fr: "Statistics me montre où nous en sommes : le taux de résolution, le temps de résolution des tickets, l'évolution du backlog, et quelles versions ont corrigé quoi.",
      de: 'In Statistics sehe ich, wie wir vorankommen: die Lösungsquote, wie lange Tickets bis zur Lösung brauchen, den Rückstand im Zeitverlauf und welche Versionen was behoben haben.',
      it: 'In Statistics vedo come stiamo andando: il tasso di risoluzione, quanto ci mettono i ticket a essere risolti, il backlog nel tempo e quali versioni hanno corretto cosa.',
      pt: 'Em Statistics vejo como estamos: a taxa de resolução, quanto tempo os tickets demoram a ser resolvidos, a evolução do backlog e que versões corrigiram o quê.',
    }, do: async (r) => { await r.scroll(500); await r.scroll(500); } },
    { say: {
      en: 'Every figure is compared with the period before... and clicking any bar lists its tickets, right there in All Tickets.',
      es: 'Cada cifra se compara con el periodo anterior… y al pulsar cualquier barra aparecen sus tickets, directamente en All Tickets.',
      fr: "Chaque chiffre est comparé à la période précédente… et un clic sur une barre liste ses tickets, directement dans All Tickets.",
      de: 'Jede Zahl wird mit dem vorherigen Zeitraum verglichen… und ein Klick auf einen Balken listet seine Tickets direkt in All Tickets auf.',
      it: "Ogni cifra è confrontata con il periodo precedente… e cliccando su una barra compaiono i suoi ticket, direttamente in All Tickets.",
      pt: 'Cada número é comparado com o período anterior… e ao clicar numa barra aparecem os seus tickets, diretamente em All Tickets.',
    }, do: async (r) => { await r.scroll(600); await r.scroll(-400); } },

    { section: { title: 'Time Spent', text: 'Where the time to resolve goes' },
      do: async (r) => { await r.evaluate("document.querySelector('#tickets-tab-time-spent').click()"); await r.evaluate('window.scrollTo(0, 420)'); } },
    { say: {
      en: "And Time Spent adds up the time from opened to resolved: by module, by type, by priority and by person. It's a great way to see where the effort really goes.",
      es: 'Y Time Spent suma el tiempo desde que se abre hasta que se resuelve: por módulo, por tipo, por prioridad y por persona. Es una forma estupenda de ver adónde va realmente el esfuerzo.',
      fr: "Et Time Spent additionne le temps entre l'ouverture et la résolution : par module, par type, par priorité et par personne. C'est idéal pour voir où va vraiment l'effort.",
      de: 'Und Time Spent addiert die Zeit vom Öffnen bis zur Lösung: nach Modul, Typ, Priorität und Person. So sieht man wunderbar, wohin der Aufwand wirklich geht.',
      it: "E Time Spent somma il tempo dall'apertura alla risoluzione: per modulo, per tipo, per priorità e per persona. È un ottimo modo per vedere dove va davvero l'impegno.",
      pt: 'E Time Spent soma o tempo desde a abertura até à resolução: por módulo, por tipo, por prioridade e por pessoa. É uma ótima forma de ver para onde vai realmente o esforço.',
    }, do: async (r) => { await r.scroll(500); await r.scroll(500); } },
    { say: {
      en: "That's Ticket Center: every bug, every idea and every improvement in one place, followed until it's done.",
      es: 'Eso es Ticket Center: cada error, cada idea y cada mejora en un solo sitio, seguidos hasta que están hechos.',
      fr: "Voilà Ticket Center : chaque bug, chaque idée et chaque amélioration au même endroit, suivis jusqu'au bout.",
      de: 'Das ist das Ticket Center: jeder Fehler, jede Idee und jede Verbesserung an einem Ort, verfolgt bis zur Erledigung.',
      it: 'Questo è Ticket Center: ogni bug, ogni idea e ogni miglioramento in un unico posto, seguiti fino alla fine.',
      pt: 'Isto é o Ticket Center: cada erro, cada ideia e cada melhoria num só lugar, acompanhados até estarem feitos.',
    }, do: async (r) => { await r.scrollTop(); } },
  ],
};
