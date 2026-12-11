// The demo of the AI Assistant (see recorder.js). The demo instance has no AI engine, so the tour shows the chat as it
// is without one and an earlier conversation (seeds/assistant.py: answered by a scripted demo engine, named as such,
// with the real tools of the assistant). Each step says its line (English, with the subtitles in other languages)
// while it does what it shows; a `section` step shows the title card of a section with the music alone.

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// Scrolls the chat to the element (the chat scrolls inside its own box).
const chatTo = (selector, text = '') => async (r) => {
  await r.evaluate(`(() => { const box = document.querySelector('#assistant-messages');
    const el = [...box.querySelectorAll(${JSON.stringify(selector)})].find((item) => item.innerText.includes(${JSON.stringify(text)}));
    if (el) box.scrollTo({ top: el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - 40, behavior: 'smooth' }); })()`);
  await wait(900);
};

module.exports = {
  id: 'assistant',
  title: 'AI Assistant',
  order: 11,
  accent: '#0E7490',
  start: '/assistant',
  cover: { kicker: 'Module demo', text: 'Ask your workspace in your own words, and see how every figure was calculated.' },
  steps: [
    { say: {
      en: "Hi! This is the AI Assistant. I can ask the workspace anything in my own words, in any language... the scoring, the Non-Qualified Calls, the radio, the charts of a Design... and it answers right here, with tables and charts.",
      es: '¡Hola! Este es el AI Assistant. Puedo preguntarle al workspace lo que quiera con mis propias palabras, en cualquier idioma… el scoring, las llamadas no cualificadas, la radio, los gráficos de un Design… y responde aquí mismo, con tablas y gráficos.',
      fr: "Bonjour ! Voici l'AI Assistant. Je peux demander n'importe quoi au workspace avec mes propres mots, dans n'importe quelle langue… le scoring, les Non-Qualified Calls, la radio, les graphiques d'un Design… et il répond ici même, avec des tableaux et des graphiques.",
      de: 'Hallo! Das ist der AI Assistant. Ich kann den Workspace in meinen eigenen Worten alles fragen, in jeder Sprache… das Scoring, die Non-Qualified Calls, den Funk, die Diagramme eines Designs… und er antwortet direkt hier, mit Tabellen und Diagrammen.',
      it: "Ciao! Questo è l'AI Assistant. Posso chiedere al workspace qualsiasi cosa con parole mie, in qualsiasi lingua… lo scoring, le Non-Qualified Calls, la radio, i grafici di un Design… e risponde proprio qui, con tabelle e grafici.",
      pt: 'Olá! Este é o AI Assistant. Posso perguntar ao workspace o que quiser, com as minhas palavras, em qualquer língua… o scoring, as Non-Qualified Calls, o rádio, os gráficos de um Design… e responde aqui mesmo, com tabelas e gráficos.',
    }, do: async (r) => { await r.hover('#assistant h2, #assistant h1'); await r.hover('#assistant-new'); } },
    { say: {
      en: "And something important: the names of the operators, vendors, areas and campaigns leave this server only as codes. The AI engine never sees them... and I see the real names.",
      es: 'Y algo importante: los nombres de operadores, vendors, zonas y campañas salen de este servidor solo como códigos. El motor de IA nunca los ve… y yo veo los nombres reales.',
      fr: "Et c'est important : les noms des opérateurs, des fournisseurs, des zones et des campagnes ne quittent ce serveur que sous forme de codes. Le moteur d'IA ne les voit jamais… et moi, je vois les vrais noms.",
      de: 'Und ganz wichtig: Die Namen der Betreiber, Hersteller, Gebiete und Kampagnen verlassen diesen Server nur als Codes. Die KI-Engine sieht sie nie… und ich sehe die echten Namen.',
      it: "E una cosa importante: i nomi di operatori, vendor, aree e campagne escono da questo server solo come codici. Il motore di IA non li vede mai… e io vedo i nomi veri.",
      pt: 'E uma coisa importante: os nomes dos operadores, fornecedores, zonas e campanhas só saem deste servidor como códigos. O motor de IA nunca os vê… e eu vejo os nomes reais.',
    }, do: async (r) => { await r.hover('#assistant p'); await wait(1500); } },

    { section: { title: 'Ask a question', text: 'As you would ask a colleague' },
      do: async (r) => { await r.evaluate("document.querySelector('#assistant-new').click()"); await wait(1200); } },
    { say: {
      en: "A new conversation starts with some examples to get going... the scoring of each operator, where one loses points against another, the JOIN_IDs of the calls in a cluster... I write my question below and press Enter.",
      es: 'Una conversación nueva empieza con algunos ejemplos para arrancar… el scoring de cada operador, dónde pierde puntos uno frente a otro, los JOIN_ID de las llamadas de un cluster… Escribo mi pregunta abajo y pulso Enter.',
      fr: "Une nouvelle conversation commence avec quelques exemples… le scoring de chaque opérateur, où l'un perd des points face à un autre, les JOIN_ID des appels d'un cluster… J'écris ma question en bas et j'appuie sur Entrée.",
      de: 'Ein neues Gespräch beginnt mit ein paar Beispielen zum Einstieg… das Scoring jedes Betreibers, wo einer gegenüber einem anderen Punkte verliert, die JOIN_IDs der Anrufe in einem Cluster… Ich schreibe meine Frage unten und drücke Enter.',
      it: "Una nuova conversazione parte con qualche esempio… lo scoring di ogni operatore, dove uno perde punti rispetto a un altro, i JOIN_ID delle chiamate di un cluster… Scrivo la mia domanda qui sotto e premo Invio.",
      pt: 'Uma conversa nova começa com alguns exemplos para arrancar… o scoring de cada operador, onde um perde pontos face a outro, os JOIN_ID das chamadas de um cluster… Escrevo a pergunta em baixo e carrego em Enter.',
    }, do: async (r) => { await r.hover('#assistant-examples button'); await r.hover('#assistant-examples button', 'JOIN_IDs'); await r.hover('#assistant-question'); } },
    { say: {
      en: "On this demo server no AI engine is enabled, so the box tells me so... and nothing is sent anywhere. In your tool, a super-admin enables Kiro CLI or Claude in AI Comment Writers, and you pick the engine right here.",
      es: 'En este servidor de demo no hay ningún motor de IA activado, así que la caja me lo dice… y no se envía nada a ningún sitio. En tu herramienta, un super-admin activa Kiro CLI o Claude en AI Comment Writers, y eliges el motor aquí mismo.',
      fr: "Sur ce serveur de démo, aucun moteur d'IA n'est activé : la zone me le dit… et rien n'est envoyé nulle part. Dans votre outil, un super-admin active Kiro CLI ou Claude dans AI Comment Writers, et vous choisissez le moteur ici.",
      de: 'Auf diesem Demo-Server ist keine KI-Engine aktiviert, also sagt mir das Feld genau das… und nichts wird irgendwohin gesendet. In deinem Tool aktiviert ein Super-Admin Kiro CLI oder Claude unter AI Comment Writers, und du wählst die Engine direkt hier.',
      it: "Su questo server demo non c'è nessun motore di IA attivo, quindi il riquadro me lo dice… e non viene inviato nulla. Nel tuo strumento, un super-admin attiva Kiro CLI o Claude in AI Comment Writers, e scegli il motore proprio qui.",
      pt: 'Neste servidor de demonstração não há nenhum motor de IA ativo, por isso a caixa diz-mo… e nada é enviado para lado nenhum. Na tua ferramenta, um super-admin ativa o Kiro CLI ou o Claude em AI Comment Writers, e escolhes o motor aqui mesmo.',
    }, do: async (r) => { await r.hover('#assistant-status'); await wait(1500); await r.hover('#assistant-engine'); } },

    { section: { title: 'Read an answer', text: 'The direct answer first, then the detail' },
      do: async (r) => { await r.evaluate("document.querySelector('.assistant-conversation').click()"); await wait(2000);
        await r.evaluate("document.querySelector('#assistant-messages').scrollTo({ top: 0 })"); await wait(500); } },
    { say: {
      en: "Here's an earlier conversation of mine. I asked for the scoring of each operator in the latest campaign... and the answer leads with who's first and by how much, with the chart and the table right below.",
      es: 'Aquí tengo una conversación anterior. Pedí el scoring de cada operador en la última campaña… y la respuesta empieza diciendo quién va primero y por cuánto, con el gráfico y la tabla justo debajo.',
      fr: "Voici une de mes conversations précédentes. J'ai demandé le scoring de chaque opérateur dans la dernière campagne… et la réponse commence par qui est en tête et de combien, avec le graphique et le tableau juste en dessous.",
      de: 'Hier ist ein früheres Gespräch von mir. Ich habe nach dem Scoring jedes Betreibers in der letzten Kampagne gefragt… und die Antwort sagt zuerst, wer vorne liegt und mit wie viel Abstand, mit Diagramm und Tabelle direkt darunter.',
      it: "Ecco una mia conversazione precedente. Ho chiesto lo scoring di ogni operatore nell'ultima campagna… e la risposta parte da chi è primo e con quanto vantaggio, con il grafico e la tabella subito sotto.",
      pt: 'Aqui está uma conversa anterior minha. Pedi o scoring de cada operador na última campanha… e a resposta começa por quem vai à frente e por quanto, com o gráfico e a tabela logo abaixo.',
    }, do: async (r) => { await r.hover('#assistant-messages strong'); await r.scroll(300, '#assistant-messages'); await r.hover('#assistant-messages canvas, #assistant-messages svg'); } },
    { say: {
      en: "Every chart can be opened larger... every table downloads as a CSV... and the follow-up questions are one click away.",
      es: 'Cada gráfico se puede abrir en grande… cada tabla se descarga en CSV… y las preguntas de seguimiento están a un clic.',
      fr: "Chaque graphique s'ouvre en grand… chaque tableau se télécharge en CSV… et les questions de suivi sont à un clic.",
      de: 'Jedes Diagramm lässt sich größer öffnen… jede Tabelle als CSV herunterladen… und die Folgefragen sind nur einen Klick entfernt.',
      it: 'Ogni grafico si apre in grande… ogni tabella si scarica in CSV… e le domande successive sono a un clic.',
      pt: 'Cada gráfico abre em grande… cada tabela descarrega-se em CSV… e as perguntas seguintes estão à distância de um clique.',
    }, do: async (r) => { await r.click('#assistant-messages .assistant-link', 'Expand'); await wait(2500); await r.key('Escape'); await wait(600); await r.hover('#assistant-messages .assistant-link', 'Download CSV'); await chatTo('.assistant-chip')(r); await r.hover('#assistant-messages .assistant-chip'); } },
    { say: {
      en: "The conversation keeps its context, so I just asked: and the Non-Qualified Calls of that campaign? It counted them by operator and by the root category of the DT Analyzer RCA.",
      es: 'La conversación mantiene el contexto, así que solo pregunté: ¿y las llamadas no cualificadas de esa campaña? Las contó por operador y por la categoría raíz del DT Analyzer RCA.',
      fr: "La conversation garde son contexte, alors j'ai simplement demandé : et les Non-Qualified Calls de cette campagne ? Il les a comptés par opérateur et par catégorie racine du DT Analyzer RCA.",
      de: 'Das Gespräch behält seinen Kontext, also habe ich einfach gefragt: Und die Non-Qualified Calls dieser Kampagne? Er hat sie nach Betreiber und nach der Root Category der DT Analyzer RCA gezählt.',
      it: "La conversazione mantiene il contesto, quindi ho chiesto solo: e le Non-Qualified Calls di quella campagna? Le ha contate per operatore e per categoria radice del DT Analyzer RCA.",
      pt: 'A conversa mantém o contexto, por isso só perguntei: e as Non-Qualified Calls dessa campanha? Contou-as por operador e pela categoria raiz do DT Analyzer RCA.',
    }, do: async (r) => { await chatTo('.assistant-user', 'And how many Non-Qualified Calls')(r); await r.scroll(400, '#assistant-messages'); await r.scroll(500); } },

    { section: { title: 'Every figure traced', text: 'Nothing invented, nothing hidden' }, do: chatTo('details.assistant-trace') },
    { say: {
      en: "Now, can I trust these figures? Every figure must come from the tools of the assistant, which calculate exactly as the modules do. How it was calculated lists each tool it used, with its arguments.",
      es: '¿Puedo fiarme de estas cifras? Cada cifra tiene que venir de las herramientas del asistente, que calculan exactamente igual que los módulos. How it was calculated muestra cada herramienta que usó, con sus argumentos.',
      fr: "Alors, puis-je faire confiance à ces chiffres ? Chaque chiffre doit venir des outils de l'assistant, qui calculent exactement comme les modules. How it was calculated liste chaque outil utilisé, avec ses arguments.",
      de: 'Kann ich diesen Zahlen trauen? Jede Zahl muss aus den Werkzeugen des Assistenten stammen, die genau wie die Module rechnen. How it was calculated listet jedes verwendete Werkzeug mit seinen Argumenten auf.',
      it: "Posso fidarmi di questi numeri? Ogni numero deve venire dagli strumenti dell'assistente, che calcolano esattamente come i moduli. How it was calculated elenca ogni strumento usato, con i suoi argomenti.",
      pt: 'Posso confiar nestes números? Cada número tem de vir das ferramentas do assistente, que calculam exatamente como os módulos. O How it was calculated mostra cada ferramenta que usou, com os seus argumentos.',
    }, do: async (r) => { await r.click('#assistant-messages details.assistant-trace summary'); await wait(1200); await r.scroll(300, '#assistant-messages'); } },
    { say: {
      en: "And What was sent shows every request the engine received, exactly as it was sent... with the codes, and the real names they stand for, which never left the server.",
      es: 'Y What was sent muestra cada petición que recibió el motor, tal cual se envió… con los códigos y los nombres reales que representan, que nunca salieron del servidor.',
      fr: "Et What was sent montre chaque requête reçue par le moteur, exactement telle qu'envoyée… avec les codes, et les vrais noms qu'ils remplacent, qui n'ont jamais quitté le serveur.",
      de: 'Und What was sent zeigt jede Anfrage, die die Engine erhalten hat, genau so, wie sie gesendet wurde… mit den Codes und den echten Namen dahinter, die den Server nie verlassen haben.',
      it: 'E What was sent mostra ogni richiesta ricevuta dal motore, esattamente come è stata inviata… con i codici e i nomi veri che sostituiscono, che non hanno mai lasciato il server.',
      pt: 'E o What was sent mostra cada pedido que o motor recebeu, exatamente como foi enviado… com os códigos e os nomes reais que representam, que nunca saíram do servidor.',
    }, do: async (r) => { await r.click('#assistant-messages .assistant-link', 'What was sent'); await wait(3500); await r.hover('.assistant-sent-panel'); await wait(2500); await r.scroll(300); await wait(3000); await r.key('Escape'); await wait(600); } },

    { section: { title: 'Teach it your words', text: 'Feedback and the glossary' }, do: chatTo('.assistant-feedback') },
    { say: {
      en: "I can rate each answer... and teach the assistant what the data doesn't say: Suggest a glossary term sends a word and its meaning to the editors of the workspace.",
      es: 'Puedo valorar cada respuesta… y enseñarle al asistente lo que los datos no dicen: Suggest a glossary term envía una palabra y su significado a los editores del workspace.',
      fr: "Je peux noter chaque réponse… et apprendre à l'assistant ce que les données ne disent pas : Suggest a glossary term envoie un mot et sa signification aux éditeurs du workspace.",
      de: 'Ich kann jede Antwort bewerten… und dem Assistenten beibringen, was die Daten nicht sagen: Suggest a glossary term schickt einen Begriff und seine Bedeutung an die Editoren des Workspaces.',
      it: "Posso valutare ogni risposta… e insegnare all'assistente quello che i dati non dicono: Suggest a glossary term invia una parola e il suo significato agli editor del workspace.",
      pt: 'Posso avaliar cada resposta… e ensinar ao assistente o que os dados não dizem: o Suggest a glossary term envia uma palavra e o seu significado aos editores do workspace.',
    }, do: async (r) => { await r.hover('#assistant-messages .assistant-feedback'); await r.click('#assistant-messages .assistant-feedback:not(.chosen)', '👍'); await wait(800); await r.hover('#assistant-messages .assistant-link', 'Suggest a glossary term'); await wait(1500); } },
    { say: {
      en: "The editors keep that glossary in Workspace Config, and every question takes it from then on. So that's the AI Assistant: your workspace, in your own words, with every figure traced and every name kept private.",
      es: 'Los editores mantienen ese glosario en Workspace Config, y cada pregunta lo usa desde ese momento. Eso es el AI Assistant: tu workspace, con tus propias palabras, con cada cifra trazada y cada nombre protegido.',
      fr: "Les éditeurs tiennent ce glossaire dans Workspace Config, et chaque question l'utilise dès lors. Voilà l'AI Assistant : votre workspace, avec vos propres mots, chaque chiffre tracé et chaque nom protégé.",
      de: 'Die Editoren pflegen dieses Glossar in Workspace Config, und jede Frage nutzt es ab dann. Das ist der AI Assistant: dein Workspace in deinen eigenen Worten, jede Zahl nachvollziehbar und jeder Name geschützt.',
      it: "Gli editor gestiscono quel glossario in Workspace Config, e ogni domanda lo usa da quel momento. Questo è l'AI Assistant: il tuo workspace, con parole tue, ogni numero tracciato e ogni nome protetto.",
      pt: 'Os editores mantêm esse glossário em Workspace Config, e cada pergunta passa a usá-lo. Isto é o AI Assistant: o teu workspace, nas tuas palavras, com cada número rastreado e cada nome protegido.',
    }, do: async (r) => { await r.hover('#assistant a', 'Edit the glossary'); await wait(2500); await r.evaluate("document.querySelector('#assistant-messages').scrollTo({ top: 0, behavior: 'smooth' })"); await wait(1500); await r.hover('.assistant-conversation'); } },
  ],
};
