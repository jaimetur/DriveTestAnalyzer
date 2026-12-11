// The demo of DT Analyzer RCA (see recorder.js): the root cause of every Non-Qualified Call, its evidence, how the sources
// compare and its rules (the RadioLogs RCA has a demo of its own, tours/radiologs-rca.js). Each step says its line
// (English, with the subtitles in other languages) while it does what it shows; a `section` step shows the title card of
// a section.

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// Goes to a panel of Non-Qualified Calls with its link in the section bar.
const nqPanel = (href) => async (r) => {
  await r.evaluate(`document.querySelector('#nq-view-switch a[href="${href}"]').click()`);
  await wait(1500);
};

module.exports = {
  id: 'dt-analyzer-rca',
  title: 'DT Analyzer RCA',
  order: 7,
  accent: '#9D174D',
  start: '/non-qualified-calls',
  cover: { kicker: 'Module demo', text: 'The root cause of every Non-Qualified Call, from its CDR, the network around it and its radio logs.' },
  steps: [
    { say: {
      en: "Hi! Let me show you the DT Analyzer RCA... the engine that finds why each Non-Qualified Call failed. It reads the CDR of the call, the network around it and, when there are any, its radio logs... and gives every call a root domain, a root category and a root cause.",
      es: '¡Hola! Te enseño el DT Analyzer RCA… el motor que averigua por qué falló cada llamada no cualificada. Lee el CDR de la llamada, la red que la rodea y, cuando los hay, sus logs de radio… y le da a cada llamada un dominio, una categoría y una causa raíz.',
      fr: "Bonjour ! Je vous présente le DT Analyzer RCA… le moteur qui trouve pourquoi chaque Non-Qualified Call a échoué. Il lit le CDR de l'appel, le réseau autour et, s'il y en a, ses logs radio… et donne à chaque appel un domaine, une catégorie et une cause racine.",
      de: 'Hallo! Ich zeige dir die DT Analyzer RCA… die Engine, die herausfindet, warum jeder Non-Qualified Call gescheitert ist. Sie liest den CDR des Anrufs, das Netz ringsum und, falls vorhanden, seine Funk-Logs… und gibt jedem Anruf eine Domäne, eine Kategorie und eine Ursache.',
      it: "Ciao! Ti mostro il DT Analyzer RCA… il motore che scopre perché ogni Non-Qualified Call è fallita. Legge il CDR della chiamata, la rete intorno e, se ci sono, i suoi log radio… e dà a ogni chiamata un dominio, una categoria e una causa radice.",
      pt: 'Olá! Vou mostrar-te o DT Analyzer RCA… o motor que descobre porque falhou cada chamada não qualificada. Lê o CDR da chamada, a rede à volta e, quando existem, os seus logs de rádio… e dá a cada chamada um domínio, uma categoria e uma causa raiz.',
    }, do: async (r) => { await r.hover('#nq-view-switch a[href="#section-root-cause-sources"]'); await r.hover('#nq-view-switch a[href="#section-nq-calls"]'); } },
    { say: {
      en: "It's one of four sources of the root cause, together with the NetCheck RCA, the RadioLogs RCA and the analysts themselves. And it always comes first, because it never leaves a call without an answer.",
      es: 'Es una de las cuatro fuentes de la causa raíz, junto al NetCheck RCA, el RadioLogs RCA y los propios analistas. Y siempre va primero, porque nunca deja una llamada sin respuesta.',
      fr: "C'est l'une des quatre sources de la cause racine, avec le NetCheck RCA, le RadioLogs RCA et les analystes eux-mêmes. Et elle passe toujours en premier, car elle ne laisse jamais un appel sans réponse.",
      de: 'Sie ist eine von vier Ursachenquellen, neben der NetCheck RCA, der RadioLogs RCA und den Analysten selbst. Und sie steht immer an erster Stelle, weil sie keinen Anruf ohne Antwort lässt.',
      it: "È una delle quattro fonti della causa radice, insieme al NetCheck RCA, al RadioLogs RCA e agli analisti stessi. E viene sempre per prima, perché non lascia mai una chiamata senza risposta.",
      pt: 'É uma das quatro fontes da causa raiz, juntamente com o NetCheck RCA, o RadioLogs RCA e os próprios analistas. E aparece sempre primeiro, porque nunca deixa uma chamada sem resposta.',
    }, do: async (r) => { await r.scroll(400); } },

    { section: { title: 'The RCA of a call', text: 'Its cause, its rule and its evidence' },
      do: async (r) => {
        await nqPanel('#section-filters')(r);
        await r.evaluate(`(() => { const rule = document.querySelector('select[data-nq-filter="field:dta_rca_rule"]').closest('label');
          window.scrollTo(0, rule.getBoundingClientRect().top + scrollY - 380); })()`);
        await wait(800);
      } },
    { say: {
      en: "The DT Analyzer RCA has its own filters: the root domain, category and cause it found, the rule that decided, and its confidence. Let me keep the calls decided by one of the rules that read the radio logs... weak coverage on the side that failed.",
      es: 'El DT Analyzer RCA tiene sus propios filtros: el dominio, la categoría y la causa raíz que encontró, la regla que decidió y su confianza. Me quedo con las llamadas que decidió una de las reglas que leen los logs de radio… cobertura débil en el lado que falló.',
      fr: "Le DT Analyzer RCA a ses propres filtres : le domaine, la catégorie et la cause racine trouvés, la règle qui a décidé et sa confiance. Je garde les appels décidés par une des règles qui lisent les logs radio… couverture faible du côté qui a échoué.",
      de: 'Die DT Analyzer RCA hat eigene Filter: die gefundene Domäne, Kategorie und Ursache, die entscheidende Regel und ihre Sicherheit. Ich behalte die Anrufe, die eine der Regeln entschieden hat, die die Funk-Logs lesen… schwache Abdeckung auf der Seite, die gescheitert ist.',
      it: "Il DT Analyzer RCA ha i suoi filtri: il dominio, la categoria e la causa radice trovati, la regola che ha deciso e la sua confidenza. Tengo le chiamate decise da una delle regole che leggono i log radio… copertura debole sul lato che è fallito.",
      pt: 'O DT Analyzer RCA tem os seus próprios filtros: o domínio, a categoria e a causa raiz que encontrou, a regra que decidiu e a sua confiança. Fico com as chamadas decididas por uma das regras que leem os logs de rádio… cobertura fraca no lado que falhou.',
    }, do: async (r) => {
      const field = 'select[data-nq-filter="field:dta_rca_rule"] + .multiselect-shell';
      await r.hover('select[data-nq-filter="field:dta_rca_category"] + .multiselect-shell .multiselect-trigger');
      await r.click(`${field} .multiselect-trigger`);
      await r.type(`${field} .multiselect-search`, 'failed side');
      await r.click(`${field} .multiselect-option`, 'Weak LTE coverage on the failed side');
      await r.key('Escape');
      await r.settle();
    } },
    { say: {
      en: "In the list, every call already shows the cause the sources recommend... and how confident they are. Let me open one.",
      es: 'En la lista, cada llamada ya muestra la causa que recomiendan las fuentes… y con cuánta confianza. Abro una.',
      fr: "Dans la liste, chaque appel affiche déjà la cause recommandée par les sources… et leur degré de confiance. J'en ouvre un.",
      de: 'In der Liste zeigt jeder Anruf schon die Ursache, die die Quellen empfehlen… und wie sicher sie sind. Ich öffne einen.',
      it: 'Nella lista ogni chiamata mostra già la causa consigliata dalle fonti… e con quanta sicurezza. Ne apro una.',
      pt: 'Na lista, cada chamada já mostra a causa que as fontes recomendam… e com que confiança. Abro uma.',
    }, do: async (r) => {
      await nqPanel('#section-nq-calls')(r);
      await r.settle();
      await wait(1500);
      // A call nobody decided yet (it still shows the recommendation), else the first one; marked again before each
      // use, as the list may draw its rows again.
      const mark = () => r.evaluate(`(() => { if (document.querySelector('[data-demo-call]')) return; const rows = [...document.querySelectorAll('#nq-rows tr')];
        (rows.find((tr) => tr.querySelector('.nq-root-suggestion')) || rows[0]).setAttribute('data-demo-call', '1'); })()`);
      await mark();
      await r.hover('[data-demo-call] .nq-root-suggestion, [data-demo-call] .nq-root-cell');
      await wait(1200);
      await mark();
      await r.click('[data-demo-call] td.nq-stacked');
      await r.settle();
      await r.click('#nq-drawer-tabs [data-nq-tab="rca"]');
      await r.settle();
      await r.evaluate(`(() => { const d = document.querySelector('#nq-drawer'); const t = document.querySelector('#nq-drawer-tabs');
        d.scrollTo({ top: t.getBoundingClientRect().top - d.getBoundingClientRect().top + d.scrollTop - 70, behavior: 'smooth' }); })()`);
      await wait(900);
    } },
    { say: {
      en: "The RCA step puts every source side by side. The DT Analyzer RCA names the rule that decided, and its confidence... the NetCheck RCA and the RadioLogs RCA give theirs. When they agree, the tool recommends that cause.",
      es: 'El paso RCA pone todas las fuentes una al lado de la otra. El DT Analyzer RCA dice qué regla decidió y con qué confianza… el NetCheck RCA y el RadioLogs RCA dan la suya. Cuando coinciden, la herramienta recomienda esa causa.',
      fr: "L'étape RCA met toutes les sources côte à côte. Le DT Analyzer RCA nomme la règle qui a décidé et sa confiance… le NetCheck RCA et le RadioLogs RCA donnent la leur. Quand elles concordent, l'outil recommande cette cause.",
      de: 'Der RCA-Schritt stellt alle Quellen nebeneinander. Die DT Analyzer RCA nennt die Regel, die entschieden hat, und ihre Sicherheit… die NetCheck RCA und die RadioLogs RCA liefern ihre. Wenn sie übereinstimmen, empfiehlt das Tool diese Ursache.',
      it: "Il passo RCA mette tutte le fonti una accanto all'altra. Il DT Analyzer RCA indica la regola che ha deciso e la sua confidenza… il NetCheck RCA e il RadioLogs RCA danno la loro. Quando concordano, lo strumento consiglia quella causa.",
      pt: 'O passo RCA põe todas as fontes lado a lado. O DT Analyzer RCA diz que regra decidiu e com que confiança… o NetCheck RCA e o RadioLogs RCA dão a sua. Quando concordam, a ferramenta recomenda essa causa.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#nq-drawer .nq-source-card.is-dta'); await r.hover('#nq-drawer .nq-source-card.is-netcheck'); await r.hover('#nq-drawer .nq-source-card.is-script'); } },
    { say: {
      en: "And here's the part I like most: the evidence. The values that met the rule, what the provider said, and the radio each side measured right before the failure, from its logs... So nobody has to take the answer on trust.",
      es: 'Y esta es la parte que más me gusta: la evidencia. Los valores que cumplieron la regla, lo que dijo el proveedor y la radio que midió cada lado justo antes del fallo, desde sus logs… Así nadie tiene que fiarse a ciegas.',
      fr: "Et voici la partie que je préfère : les preuves. Les valeurs qui ont rempli la règle, ce qu'a dit le fournisseur, et la radio que chaque côté a mesurée juste avant l'échec, d'après ses logs… Personne n'a à croire la réponse sur parole.",
      de: 'Und das ist mein Lieblingsteil: die Belege. Die Werte, die die Regel erfüllt haben, was der Anbieter gemeldet hat, und der Funk, den jede Seite kurz vor dem Fehler gemessen hat, aus ihren Logs… Niemand muss der Antwort blind vertrauen.',
      it: "Ed ecco la parte che preferisco: le evidenze. I valori che hanno soddisfatto la regola, cosa ha detto il fornitore e la radio misurata da ciascun lato appena prima del fallimento, dai suoi log… Così nessuno deve fidarsi sulla parola.",
      pt: 'E esta é a parte de que mais gosto: a evidência. Os valores que cumpriram a regra, o que o fornecedor disse e o rádio que cada lado mediu mesmo antes da falha, a partir dos logs… Assim ninguém tem de acreditar às cegas.',
    }, do: async (r) => { await r.click('#nq-drawer .nq-evidence-link'); await r.settle(); await wait(1500); await r.scroll(300); } },
    { say: {
      en: "If I agree, one click accepts the recommendation as the final decision of the call.",
      es: 'Si estoy de acuerdo, un clic acepta la recomendación como decisión final de la llamada.',
      fr: "Si je suis d'accord, un clic accepte la recommandation comme décision finale de l'appel.",
      de: 'Wenn ich zustimme, übernimmt ein Klick die Empfehlung als endgültige Entscheidung des Anrufs.',
      it: 'Se sono d’accordo, un clic accetta la raccomandazione come decisione finale della chiamata.',
      pt: 'Se concordar, um clique aceita a recomendação como decisão final da chamada.',
    }, do: async (r) => {
      await r.scroll(-800);
      const accept = await r.evaluate("[...document.querySelectorAll('#nq-drawer .nq-section-panel button')].some((b) => b.innerText.trim() === 'Accept' && b.offsetParent)");
      if (accept) await r.click('#nq-drawer .nq-section-panel button', 'Accept'); else await r.click('#nq-drawer .nq-source-card.is-dta .nq-use-final');
      await r.settle();
      await wait(1200);
      await r.click('#nq-drawer-close');
      await r.settle();
    } },

    { section: { title: 'Sources compared', text: 'How often the sources agree' },
      do: async (r) => { await r.evaluate("document.querySelector('#nq-reset').click()"); await r.settle(); await wait(1500); await nqPanel('#section-root-cause-sources')(r); } },
    { say: {
      en: "RCA Sources compares the sources over all the filtered calls: how many each one explains, and how often they agree. The DT Analyzer RCA explains every single call.",
      es: 'RCA Sources compara las fuentes en todas las llamadas filtradas: cuántas explica cada una y cuántas veces coinciden. El DT Analyzer RCA explica todas y cada una de las llamadas.',
      fr: "RCA Sources compare les sources sur tous les appels filtrés : combien chacune en explique, et à quelle fréquence elles concordent. Le DT Analyzer RCA explique absolument chaque appel.",
      de: 'RCA Sources vergleicht die Quellen über alle gefilterten Anrufe: wie viele jede erklärt und wie oft sie übereinstimmen. Die DT Analyzer RCA erklärt jeden einzelnen Anruf.',
      it: 'RCA Sources confronta le fonti su tutte le chiamate filtrate: quante ne spiega ciascuna e quanto spesso concordano. Il DT Analyzer RCA spiega ogni singola chiamata.',
      pt: 'O RCA Sources compara as fontes em todas as chamadas filtradas: quantas cada uma explica e quantas vezes concordam. O DT Analyzer RCA explica todas as chamadas, sem exceção.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#nq-sources-kpis'); await r.scroll(500); } },
    { say: {
      en: "Below, each source by root domain, category and cause... and this matrix shows, for each cause it proposes, what the analysts finally chose.",
      es: 'Debajo, cada fuente por dominio, categoría y causa… y esta matriz muestra, para cada causa que propone, lo que eligieron al final los analistas.',
      fr: "En dessous, chaque source par domaine, catégorie et cause… et cette matrice montre, pour chaque cause proposée, ce que les analystes ont finalement choisi.",
      de: 'Darunter jede Quelle nach Domäne, Kategorie und Ursache… und diese Matrix zeigt für jede vorgeschlagene Ursache, was die Analysten am Ende gewählt haben.',
      it: 'Sotto, ogni fonte per dominio, categoria e causa… e questa matrice mostra, per ogni causa proposta, cosa hanno scelto alla fine gli analisti.',
      pt: 'Em baixo, cada fonte por domínio, categoria e causa… e esta matriz mostra, para cada causa proposta, o que os analistas escolheram no fim.',
    }, do: async (r) => { await r.scroll(700); await r.click('#nq-sources-matrix-tabs button', 'RadioLogs RCA'); await r.settle(); await r.click('#nq-sources-matrix-tabs button', 'DT Analyzer RCA'); } },
    { say: {
      en: "Root Cause Analysis reads the same calls by domain, call type, NR Mode and technology. I simply choose the DT Analyzer RCA as the source.",
      es: 'Root Cause Analysis lee las mismas llamadas por dominio, tipo de llamada, NR Mode y tecnología. Solo elijo el DT Analyzer RCA como fuente.',
      fr: "Root Cause Analysis lit les mêmes appels par domaine, type d'appel, NR Mode et technologie. Je choisis simplement le DT Analyzer RCA comme source.",
      de: 'Root Cause Analysis liest dieselben Anrufe nach Domäne, Anruftyp, NR Mode und Technologie. Ich wähle einfach die DT Analyzer RCA als Quelle.',
      it: 'Root Cause Analysis legge le stesse chiamate per dominio, tipo di chiamata, NR Mode e tecnologia. Scelgo semplicemente il DT Analyzer RCA come fonte.',
      pt: 'O Root Cause Analysis lê as mesmas chamadas por domínio, tipo de chamada, NR Mode e tecnologia. Só escolho o DT Analyzer RCA como fonte.',
    }, do: async (r) => { await nqPanel('#section-root-cause-analysis')(r); await r.click('[data-nq-root-source="analysts"]'); await r.settle(); await r.click('[data-nq-root-source="dta"]'); await r.settle(); await r.scroll(500); } },

    { section: { title: 'DT Analyzer RCA Rules', text: 'The first rule that holds decides' },
      do: async (r) => { await r.scrollTop(); await r.evaluate("document.querySelector('#nq-dta-rules-open').click()"); await wait(2000); } },
    { say: {
      en: "These are the rules. They're tried from top to bottom, and the first one that holds for the service of the call decides. Each rule has its conditions... and gives a Root Category and a Root Cause from the catalog of the workspace.",
      es: 'Estas son las reglas. Se prueban de arriba abajo y decide la primera que se cumple para el servicio de la llamada. Cada regla tiene sus condiciones… y da una Root Category y una Root Cause del catálogo del workspace.',
      fr: "Voici les règles. Elles sont essayées de haut en bas, et la première qui tient pour le service de l'appel décide. Chaque règle a ses conditions… et donne une Root Category et une Root Cause du catalogue du workspace.",
      de: 'Das sind die Regeln. Sie werden von oben nach unten geprüft, und die erste, die für den Dienst des Anrufs zutrifft, entscheidet. Jede Regel hat ihre Bedingungen… und liefert eine Root Category und eine Root Cause aus dem Katalog des Workspaces.',
      it: "Queste sono le regole. Si provano dall'alto verso il basso e decide la prima che vale per il servizio della chiamata. Ogni regola ha le sue condizioni… e dà una Root Category e una Root Cause dal catalogo del workspace.",
      pt: 'Estas são as regras. São testadas de cima para baixo e decide a primeira que se cumpre para o serviço da chamada. Cada regra tem as suas condições… e dá uma Root Category e uma Root Cause do catálogo do workspace.',
    }, do: async (r) => { await r.hover('#nq-dta-rules-dialog input[type="checkbox"]'); await r.scroll(500, '#nq-dta-rules-dialog .nq-dta-rule, #nq-dta-rules-dialog fieldset, #nq-dta-rules-dialog section'); await r.scroll(500); } },
    { say: {
      en: "They read everything the CDR knows: the failure, the signalling, the LTE and NR radio of both sides... and the network inventory: is the nearest site too far? Is the call served from a site that's overshooting? Is there a PCI collision?",
      es: 'Leen todo lo que sabe el CDR: el fallo, la señalización, la radio LTE y NR de los dos lados… y el inventario de red: ¿el emplazamiento más cercano está demasiado lejos? ¿La llamada la sirve un emplazamiento que se desborda? ¿Hay una colisión de PCI?',
      fr: "Elles lisent tout ce que sait le CDR : l'échec, la signalisation, la radio LTE et NR des deux côtés… et l'inventaire réseau : le site le plus proche est-il trop loin ? L'appel est-il servi par un site qui déborde ? Y a-t-il une collision de PCI ?",
      de: 'Sie lesen alles, was der CDR weiß: den Fehler, die Signalisierung, den LTE- und NR-Funk beider Seiten… und das Netzinventar: Ist der nächste Standort zu weit weg? Wird der Anruf von einem überreichenden Standort versorgt? Gibt es eine PCI-Kollision?',
      it: "Leggono tutto quello che sa il CDR: il fallimento, la segnalazione, la radio LTE e NR di entrambi i lati… e l'inventario di rete: il sito più vicino è troppo lontano? La chiamata è servita da un sito in overshooting? C'è una collisione di PCI?",
      pt: 'Leem tudo o que o CDR sabe: a falha, a sinalização, o rádio LTE e NR dos dois lados… e o inventário de rede: o site mais próximo está longe demais? A chamada é servida por um site em overshooting? Há uma colisão de PCI?',
    }, do: async (r) => { await r.scroll(800); await r.hover('#nq-dta-rules-dialog select'); await r.scroll(800); } },
    { say: {
      en: "The order matters... a broad rule high up hides the ones below. Admins can reorder them, change any threshold, add their own rules, or go back to the defaults. And if I turn on learning, the calls also learn from what the analysts decided for calls like them.",
      es: 'El orden importa… una regla amplia arriba tapa las de debajo. Los administradores pueden reordenarlas, cambiar cualquier umbral, añadir sus propias reglas o volver a las de fábrica. Y si activo el aprendizaje, las llamadas aprenden también de lo que decidieron los analistas en llamadas parecidas.',
      fr: "L'ordre compte… une règle large placée en haut masque celles du dessous. Les administrateurs peuvent les réordonner, changer n'importe quel seuil, ajouter leurs propres règles ou revenir aux règles par défaut. Et si j'active l'apprentissage, les appels apprennent aussi des décisions des analystes sur des appels similaires.",
      de: 'Die Reihenfolge zählt… eine breite Regel weit oben verdeckt die darunter. Admins können sie umsortieren, jede Schwelle ändern, eigene Regeln hinzufügen oder zu den Standardregeln zurückkehren. Und wenn ich das Lernen einschalte, lernen die Anrufe auch aus den Entscheidungen der Analysten bei ähnlichen Anrufen.',
      it: "L'ordine conta… una regola ampia in alto nasconde quelle sotto. Gli amministratori possono riordinarle, cambiare qualsiasi soglia, aggiungere regole proprie o tornare a quelle predefinite. E se attivo l'apprendimento, le chiamate imparano anche da ciò che gli analisti hanno deciso per chiamate simili.",
      pt: 'A ordem importa… uma regra ampla lá em cima esconde as de baixo. Os administradores podem reordená-las, mudar qualquer limiar, acrescentar regras próprias ou voltar às de origem. E se ativar a aprendizagem, as chamadas também aprendem com o que os analistas decidiram em chamadas parecidas.',
    }, do: async (r) => { await r.hover('#nq-dta-rules-dialog button[title], #nq-dta-rules-dialog .nq-dta-rule button'); await r.hover('#nq-dta-rules-dialog button', 'Default Rules'); await r.hover('#nq-dta-rules-dialog button', 'Add Rule'); await r.key('Escape'); await r.settle(); } },
    { say: {
      en: "The causes themselves live in the Root Cause Catalog: nine root domains, with their categories and causes, the same for every source.",
      es: 'Las causas en sí viven en el Root Cause Catalog: nueve dominios raíz, con sus categorías y causas, los mismos para todas las fuentes.',
      fr: "Les causes elles-mêmes sont dans le Root Cause Catalog : neuf domaines racines, avec leurs catégories et causes, les mêmes pour toutes les sources.",
      de: 'Die Ursachen selbst stehen im Root Cause Catalog: neun Root-Domänen mit ihren Kategorien und Ursachen, für alle Quellen dieselben.',
      it: 'Le cause stesse stanno nel Root Cause Catalog: nove domini radice, con le loro categorie e cause, uguali per tutte le fonti.',
      pt: 'As próprias causas vivem no Root Cause Catalog: nove domínios raiz, com as suas categorias e causas, iguais para todas as fontes.',
    }, do: async (r) => { await r.evaluate("document.querySelector('#nq-root-open').click()"); await r.settle(); await wait(800); await r.scroll(500, 'dialog[open]'); await r.scroll(500); await r.key('Escape'); await r.settle(); } },

    { say: {
      en: "And the radio logs have an RCA of their own, the RadioLogs RCA, with a demo of its own. So that's the DT Analyzer RCA: a clear, explained root cause for every call, with rules that your team controls.",
      es: 'Y los logs de radio tienen su propio RCA, el RadioLogs RCA, con su propia demo. Eso es el DT Analyzer RCA: una causa raíz clara y explicada para cada llamada, con reglas que controla tu equipo.',
      fr: "Et les logs radio ont leur propre RCA, le RadioLogs RCA, avec sa propre démo. Voilà le DT Analyzer RCA : une cause racine claire et expliquée pour chaque appel, avec des règles que votre équipe maîtrise.",
      de: 'Und die Funk-Logs haben ihre eigene RCA, die RadioLogs RCA, mit einer eigenen Demo. Das ist die DT Analyzer RCA: eine klare, erklärte Ursache für jeden Anruf, mit Regeln, die dein Team steuert.',
      it: "E i log radio hanno un RCA tutto loro, il RadioLogs RCA, con una demo dedicata. Questo è il DT Analyzer RCA: una causa radice chiara e spiegata per ogni chiamata, con regole che controlla il tuo team.",
      pt: 'E os logs de rádio têm o seu próprio RCA, o RadioLogs RCA, com uma demo própria. Isto é o DT Analyzer RCA: uma causa raiz clara e explicada para cada chamada, com regras que a tua equipa controla.',
    }, do: async (r) => { await nqPanel('#section-root-cause-sources')(r); await r.scroll(300); await wait(2500); } },
  ],
};
