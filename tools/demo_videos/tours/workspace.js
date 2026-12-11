// The demo of Workspace Management (see recorder.js). Each step says its line (English, with the subtitles in other
// languages) while it does what it shows; a `section` step shows the title card of a section with the music alone.
// Nothing here changes the seeded data: the new workspace is cancelled and the files chosen are never uploaded.

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// The Dataset preview opens in a frame of the page: its controls are reached through the frame, with the same pointer.
const FRAME = '#dataset-preview-dialog-frame';

async function inFrame(r, selector, text) {
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    const point = await r.evaluate(`(() => {
      const frame = document.querySelector(${JSON.stringify(FRAME)});
      const doc = frame && frame.contentDocument;
      if (!doc || doc.readyState !== 'complete') return null;
      const wanted = ${JSON.stringify(text || '')}.toLowerCase();
      const all = [...doc.querySelectorAll(${JSON.stringify(selector)})].filter((el) => el.getBoundingClientRect().width > 0);
      const el = wanted ? all.find((item) => (item.innerText || item.value || item.getAttribute('aria-label') || '').toLowerCase().includes(wanted)) : all[0];
      if (!el) return null;
      el.scrollIntoView({ block: 'nearest' });
      const box = frame.getBoundingClientRect(), rect = el.getBoundingClientRect();
      return { x: Math.round(box.left + rect.left + Math.min(rect.width / 2, 160)), y: Math.round(box.top + rect.top + rect.height / 2) };
    })()`).catch(() => null);
    if (point) return point;
    await wait(250);
  }
  throw new Error(`Not found in the preview: ${selector} ${text || ''}`);
}

async function frameClick(r, selector, text) {
  const { x, y } = await inFrame(r, selector, text);
  await r.moveTo(x, y);
  await wait(180);
  await r.evaluate(`window.__demo.ripple(${x}, ${y})`);
  await r.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', clickCount: 1 });
  await wait(90);
  await r.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', clickCount: 1 });
  await wait(350);
}

async function frameType(r, selector, text) {
  await frameClick(r, selector);
  for (const character of text) {
    await r.send('Input.insertText', { text: character });
    await wait(70 + Math.random() * 80);
  }
  await wait(300);
}

// A native select changed as a person would: the pointer goes to it, then the option is chosen.
async function choose(r, selector, optionText) {
  await r.hover(selector);
  await r.evaluate(`(() => { const select = [...document.querySelectorAll(${JSON.stringify(selector)})].find((el) => el.offsetParent);
    const option = [...select.options].find((item) => item.text.trim().startsWith(${JSON.stringify(optionText)}));
    select.value = option.value; select.dispatchEvent(new Event('input', { bubbles: true })); select.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  await wait(700);
}

const scrollToElement = (selector, offset = 240) => `(() => { const el = document.querySelector(${JSON.stringify(selector)});
  window.scrollTo(0, el.getBoundingClientRect().top + scrollY - ${offset}); })()`;

module.exports = {
  id: 'workspace',
  title: 'Workspace',
  order: 1,
  accent: '#08736D',
  start: '/workspace',
  cover: { kicker: 'Module demo', text: 'Isolated workspaces with their CDRs, logs and reference data, ready for every other module.' },
  steps: [
    { say: {
      en: "Hi! Let me show you Workspace, the place where everything starts. Every analysis in DriveTest Analyzer works on the active workspace... and this is where I create workspaces, upload the CDRs, and check that every dataset is ready.",
      es: '¡Hola! Te enseño Workspace, el sitio donde empieza todo. Cada análisis de DriveTest Analyzer trabaja sobre el workspace activo… y aquí es donde creo los workspaces, subo los CDRs y compruebo que cada dataset está listo.',
      fr: "Bonjour ! Je vous montre Workspace, l'endroit où tout commence. Chaque analyse de DriveTest Analyzer travaille sur le workspace actif… et c'est ici que je crée les workspaces, que j'importe les CDRs et que je vérifie que chaque dataset est prêt.",
      de: 'Hallo! Ich zeige dir Workspace, den Ort, an dem alles beginnt. Jede Analyse in DriveTest Analyzer arbeitet mit dem aktiven Workspace… und hier lege ich Workspaces an, lade die CDRs hoch und prüfe, ob jedes Dataset bereit ist.',
      it: "Ciao! Ti mostro Workspace, il punto in cui inizia tutto. Ogni analisi di DriveTest Analyzer lavora sul workspace attivo… ed è qui che creo i workspace, carico i CDR e controllo che ogni dataset sia pronto.",
      pt: 'Olá! Vou mostrar-te o Workspace, o sítio onde tudo começa. Cada análise do DriveTest Analyzer trabalha sobre o workspace ativo… e é aqui que crio os workspaces, carrego os CDRs e verifico que cada dataset está pronto.',
    }, do: async (r) => { await r.hover('.topnav-workspace-badge'); await wait(1200); await r.hover('[data-status-bar]'); await wait(1200); await r.hover('.page-panel-nav a, a', 'Datasets').catch(() => {}); } },
    { say: {
      en: "Up here I always see which workspace is open, and the status bar tells me what's running in the background. The page has three parts: the workspaces, the data ingestion, and the datasets.",
      es: 'Aquí arriba siempre veo qué workspace está abierto, y la barra de estado me dice qué se está ejecutando en segundo plano. La página tiene tres partes: los workspaces, la ingesta de datos y los datasets.',
      fr: "Ici en haut, je vois toujours quel workspace est ouvert, et la barre d'état m'indique ce qui tourne en arrière-plan. La page a trois parties : les workspaces, l'ingestion des données et les datasets.",
      de: 'Hier oben sehe ich immer, welcher Workspace offen ist, und die Statusleiste zeigt mir, was im Hintergrund läuft. Die Seite hat drei Teile: die Workspaces, die Datenaufnahme und die Datasets.',
      it: "Qui in alto vedo sempre quale workspace è aperto, e la barra di stato mi dice cosa sta girando in background. La pagina ha tre parti: i workspace, l'acquisizione dei dati e i dataset.",
      pt: 'Aqui em cima vejo sempre que workspace está aberto, e a barra de estado diz-me o que está a correr em segundo plano. A página tem três partes: os workspaces, a ingestão de dados e os datasets.',
    }, do: async (r) => { await r.hover('[data-workspace-select]'); } },

    { section: { title: 'Workspaces', text: 'One isolated world per team or country' },
      do: async (r) => { await r.evaluate(scrollToElement('.workspace-select-form', 420)); } },
    { say: {
      en: "Each workspace keeps its own CDRs, settings, designs and reports, completely apart from the others. Here I pick the one to open... and Manage workspaces shows all of them in a table.",
      es: 'Cada workspace guarda sus propios CDRs, ajustes, diseños e informes, totalmente separados de los demás. Aquí elijo cuál abrir… y Manage workspaces los muestra todos en una tabla.',
      fr: "Chaque workspace garde ses propres CDRs, réglages, designs et rapports, complètement à part des autres. Ici je choisis celui à ouvrir… et Manage workspaces les affiche tous dans un tableau.",
      de: 'Jeder Workspace hat seine eigenen CDRs, Einstellungen, Designs und Berichte, komplett getrennt von den anderen. Hier wähle ich den, den ich öffnen will… und Manage workspaces zeigt alle in einer Tabelle.',
      it: "Ogni workspace conserva i propri CDR, impostazioni, design e report, completamente separati dagli altri. Qui scelgo quale aprire… e Manage workspaces li mostra tutti in una tabella.",
      pt: 'Cada workspace guarda os seus próprios CDRs, definições, designs e relatórios, totalmente separados dos outros. Aqui escolho qual abrir… e o Manage workspaces mostra-os todos numa tabela.',
    }, do: async (r) => { await r.hover('[data-workspace-select]'); await wait(800); await r.click('details.workspace-management > summary'); await wait(900); await r.scroll(300); } },
    { say: {
      en: "For each one I can see its CDR type, its country, who has access, and how much space it takes. I can rename it, duplicate it, clear its cache or close it, right from its row.",
      es: 'De cada uno veo su tipo de CDR, su país, quién tiene acceso y cuánto espacio ocupa. Puedo renombrarlo, duplicarlo, limpiar su caché o cerrarlo, directamente desde su fila.',
      fr: "Pour chacun, je vois son type de CDR, son pays, qui y a accès et la place qu'il occupe. Je peux le renommer, le dupliquer, vider son cache ou le fermer, directement depuis sa ligne.",
      de: 'Bei jedem sehe ich den CDR-Typ, das Land, wer Zugriff hat und wie viel Platz er belegt. Ich kann ihn direkt in seiner Zeile umbenennen, duplizieren, den Cache leeren oder schließen.',
      it: 'Per ognuno vedo il tipo di CDR, il paese, chi ha accesso e quanto spazio occupa. Posso rinominarlo, duplicarlo, svuotarne la cache o chiuderlo, direttamente dalla sua riga.',
      pt: 'Em cada um vejo o tipo de CDR, o país, quem tem acesso e quanto espaço ocupa. Posso mudar-lhe o nome, duplicá-lo, limpar a cache ou fechá-lo, diretamente na sua linha.',
    }, do: async (r) => {
      await r.hover('.workspace-library-table select[name="cdr_type"]'); await wait(700);
      await r.hover('.workspace-library-table select[name="country"]'); await wait(700);
      await r.click('.workspace-library-table .workspace-user-picker > summary'); await wait(1600);
      await r.click('.workspace-library-table .workspace-user-picker > summary'); await wait(500);
      await r.hover('.workspace-action-duplicate'); await wait(700); await r.hover('.workspace-action-clear-cache');
    } },
    { say: {
      en: "Creating a new one takes seconds. I give it a name, choose the CDR type, and the country... which brings the operators of that country, already with their colours. For super-admins, Access decides which groups and users can open it.",
      es: 'Crear uno nuevo lleva segundos. Le pongo un nombre, elijo el tipo de CDR y el país… que trae los operadores de ese país, ya con sus colores. Para los super-admins, Access decide qué grupos y usuarios pueden abrirlo.',
      fr: "En créer un nouveau prend quelques secondes. Je lui donne un nom, je choisis le type de CDR et le pays… qui apporte les opérateurs de ce pays, déjà avec leurs couleurs. Pour les super-admins, Access décide quels groupes et utilisateurs peuvent l'ouvrir.",
      de: 'Ein neuer ist in Sekunden angelegt. Ich gebe ihm einen Namen, wähle den CDR-Typ und das Land… das die Betreiber dieses Landes mitbringt, schon mit ihren Farben. Für Super-Admins legt Access fest, welche Gruppen und Benutzer ihn öffnen dürfen.',
      it: "Crearne uno nuovo richiede pochi secondi. Gli do un nome, scelgo il tipo di CDR e il paese… che porta gli operatori di quel paese, già con i loro colori. Per i super-admin, Access decide quali gruppi e utenti possono aprirlo.",
      pt: 'Criar um novo demora segundos. Dou-lhe um nome, escolho o tipo de CDR e o país… que traz os operadores desse país, já com as suas cores. Para os super-admins, o Access decide que grupos e utilizadores o podem abrir.',
    }, do: async (r) => {
      await r.click('.create-dialog-open', 'New workspace'); await wait(900);
      await r.type('.create-dialog-panel input[name="name"]', 'Benchmark 2027');
      await choose(r, '.create-dialog-panel select[name="cdr_type"]', 'NetCheck CDR');
      await choose(r, '.create-dialog-panel select[name="country"]', 'United Kingdom');
      await r.click('.create-dialog-panel .workspace-user-picker > summary'); await wait(1500);
      await r.click('.create-dialog-panel .workspace-user-picker > summary'); await wait(400);
    } },
    { say: {
      en: "A new workspace also gets the starter content: methodologies, templates, designs and reports, so it's useful from day one. I won't create it now, so I'll just cancel.",
      es: 'Un workspace nuevo también recibe el contenido inicial: metodologías, plantillas, diseños e informes, así que sirve desde el primer día. Ahora no lo voy a crear, así que cancelo.',
      fr: "Un nouveau workspace reçoit aussi le contenu de départ : méthodologies, modèles, designs et rapports, il est donc utile dès le premier jour. Je ne vais pas le créer maintenant, alors j'annule.",
      de: 'Ein neuer Workspace bekommt auch die Startinhalte: Methodiken, Vorlagen, Designs und Berichte, damit er vom ersten Tag an nützlich ist. Ich lege ihn jetzt nicht an, also breche ich ab.',
      it: "Un nuovo workspace riceve anche i contenuti iniziali: metodologie, template, design e report, così è utile fin dal primo giorno. Ora non lo creo, quindi annullo.",
      pt: 'Um workspace novo também recebe o conteúdo inicial: metodologias, modelos, designs e relatórios, por isso é útil desde o primeiro dia. Agora não o vou criar, por isso cancelo.',
    }, do: async (r) => { await r.hover('.create-dialog-panel button[type="submit"]'); await wait(1500); await r.click('.create-dialog-panel button', 'Cancel'); } },

    { section: { title: 'Data Ingestion', text: 'From a file to a dataset, in the background' },
      do: async (r) => { await r.evaluate(scrollToElement('[data-file-picker-input]', 420)); } },
    { say: {
      en: "Now, the data. I can drop workbooks here, or select files or a whole folder: CDRs, Layer3 Logs, network inventories, vendor mappings, region polygons... Let me pick the three CDRs of a new campaign.",
      es: 'Ahora, los datos. Puedo soltar aquí los ficheros, o seleccionar archivos o una carpeta entera: CDRs, Layer3 Logs, inventarios de red, mappings de vendor, polígonos de regiones… Voy a elegir los tres CDRs de una campaña nueva.',
      fr: "Maintenant, les données. Je peux déposer les fichiers ici, ou sélectionner des fichiers ou un dossier entier : CDRs, Layer3 Logs, inventaires réseau, mappings de vendors, polygones de régions… Je prends les trois CDRs d'une nouvelle campagne.",
      de: 'Jetzt die Daten. Ich kann Dateien hier ablegen oder Dateien oder einen ganzen Ordner auswählen: CDRs, Layer3 Logs, Netzinventare, Vendor-Mappings, Regionspolygone… Ich nehme die drei CDRs einer neuen Kampagne.',
      it: 'Ora, i dati. Posso trascinare qui i file, oppure selezionare file o una cartella intera: CDR, Layer3 Logs, inventari di rete, mapping dei vendor, poligoni delle regioni… Scelgo i tre CDR di una nuova campagna.',
      pt: 'Agora, os dados. Posso largar aqui os ficheiros, ou selecionar ficheiros ou uma pasta inteira: CDRs, Layer3 Logs, inventários de rede, mapeamentos de vendor, polígonos de regiões… Vou escolher os três CDRs de uma campanha nova.',
    }, do: async (r) => {
      await r.hover('[data-file-picker-input]'); await wait(1200);
      await r.click('label, button', 'Select files').catch(() => {});
      await r.evaluate(`(() => { const input = document.querySelector('[data-file-picker-input]'); const files = new DataTransfer();
        for (const name of ['NetCheck_CDR_Data_NSA_2026_Q4.xlsx', 'NetCheck_CDR_Voice_NSA_2026_Q4.xlsx', 'NetCheck_CDR_Speech_NSA_2026_Q4.xlsx']) files.items.add(new File(['demo'], name));
        input.files = files.files; input.dispatchEvent(new Event('change', { bubbles: true })); })()`);
      await wait(1200); await r.scroll(400);
    } },
    { say: {
      en: "Each file gets its type from its name: Data, Voice and Speech. I just confirm the NR Mode, NSA or SA, and the stage. A Weekly CDR follows a campaign while it's running, until the Final one arrives.",
      es: 'Cada archivo recibe su tipo a partir del nombre: Data, Voice y Speech. Solo confirmo el NR Mode, NSA o SA, y la etapa. Un CDR Weekly sigue una campaña mientras está en curso, hasta que llega el Final.',
      fr: "Chaque fichier reçoit son type d'après son nom : Data, Voice et Speech. Je confirme juste le NR Mode, NSA ou SA, et l'étape. Un CDR Weekly suit une campagne pendant qu'elle se déroule, jusqu'à l'arrivée du Final.",
      de: 'Jede Datei bekommt ihren Typ aus dem Namen: Data, Voice und Speech. Ich bestätige nur den NR Mode, NSA oder SA, und die Stufe. Ein Weekly-CDR begleitet eine Kampagne, solange sie läuft, bis der Final-CDR kommt.',
      it: "Ogni file prende il tipo dal nome: Data, Voice e Speech. Confermo solo l'NR Mode, NSA o SA, e lo stadio. Un CDR Weekly segue una campagna mentre è in corso, finché non arriva quello Final.",
      pt: 'Cada ficheiro recebe o tipo a partir do nome: Data, Voice e Speech. Só confirmo o NR Mode, NSA ou SA, e a fase. Um CDR Weekly acompanha uma campanha enquanto decorre, até chegar o Final.',
    }, do: async (r) => {
      await r.hover('select[name="dataset_kinds"]'); await wait(900);
      await r.hover('select[name="nr_modes"]'); await wait(700);
      await choose(r, 'select[name="cdr_stages"]', 'Weekly');
      await r.hover('select[name="flex_choices"]');
      await wait(1200);
    } },
    { say: {
      en: "Upload and process sends them in the background, so I can keep working, even in another module. I won't upload these now... the workspace already has plenty of CDRs.",
      es: 'Upload and process los envía en segundo plano, así que puedo seguir trabajando, incluso en otro módulo. Ahora no los voy a subir… el workspace ya tiene muchos CDRs.',
      fr: "Upload and process les envoie en arrière-plan, je peux donc continuer à travailler, même dans un autre module. Je ne vais pas les importer maintenant… le workspace a déjà beaucoup de CDRs.",
      de: 'Upload and process schickt sie im Hintergrund, sodass ich weiterarbeiten kann, sogar in einem anderen Modul. Ich lade sie jetzt nicht hoch… der Workspace hat schon genug CDRs.',
      it: 'Upload and process li invia in background, così posso continuare a lavorare, anche in un altro modulo. Ora non li carico… il workspace ha già molti CDR.',
      pt: 'O Upload and process envia-os em segundo plano, por isso posso continuar a trabalhar, até noutro módulo. Agora não os vou carregar… o workspace já tem muitos CDRs.',
    }, do: async (r) => { await r.hover('button', 'Upload and process'); await wait(1500); } },

    { section: { title: 'Datasets', text: 'Every CDR, its campaign and its status' },
      do: async (r) => {
        await r.evaluate(`(() => { const input = document.querySelector('[data-file-picker-input]'); input.files = new DataTransfer().files; input.dispatchEvent(new Event('change', { bubbles: true })); })()`);
        await r.evaluate(scrollToElement('#workspace-tab-button-cdrs', 330));
      } },
    { say: {
      en: "Here are all the datasets, in three tabs: the CDRs, the test enrichment, and the network and reference data. The pills at the top count the campaigns, the CDRs and the rest.",
      es: 'Aquí están todos los datasets, en tres pestañas: los CDRs, el enriquecimiento de los tests, y los datos de red y de referencia. Las etiquetas de arriba cuentan las campañas, los CDRs y lo demás.',
      fr: "Voici tous les datasets, en trois onglets : les CDRs, l'enrichissement des tests, et les données réseau et de référence. Les pastilles en haut comptent les campagnes, les CDRs et le reste.",
      de: 'Hier sind alle Datasets, in drei Tabs: die CDRs, die Testanreicherung und die Netz- und Referenzdaten. Die Pillen oben zählen die Kampagnen, die CDRs und den Rest.',
      it: "Qui ci sono tutti i dataset, in tre schede: i CDR, l'arricchimento dei test, e i dati di rete e di riferimento. Le etichette in alto contano le campagne, i CDR e il resto.",
      pt: 'Aqui estão todos os datasets, em três separadores: os CDRs, o enriquecimento dos testes, e os dados de rede e de referência. As etiquetas em cima contam as campanhas, os CDRs e o resto.',
    }, do: async (r) => { await r.hover('#workspace-tab-button-cdrs'); await wait(700); await r.hover('#workspace-tab-button-test-enrichment'); await wait(700); await r.hover('#workspace-tab-button-network-reference'); await wait(700); await r.scroll(450, '#workspace-tab-cdrs .queue-sort-button'); } },
    { say: {
      en: "The CDRs are grouped by campaign, the latest first. For each one I see its NR Mode, its type, its stage and whether it's active, with its rows, status and progress. A campaign folds and unfolds with a click.",
      es: 'Los CDRs se agrupan por campaña, la más reciente primero. De cada uno veo su NR Mode, su tipo, su etapa y si está activo, con sus filas, estado y progreso. Una campaña se pliega y despliega con un clic.',
      fr: "Les CDRs sont regroupés par campagne, la plus récente d'abord. Pour chacun je vois son NR Mode, son type, son étape et s'il est actif, avec ses lignes, son statut et sa progression. Une campagne se replie et se déplie d'un clic.",
      de: 'Die CDRs sind nach Kampagne gruppiert, die neueste zuerst. Bei jedem sehe ich NR Mode, Typ, Stufe und ob er aktiv ist, mit Zeilen, Status und Fortschritt. Eine Kampagne klappt mit einem Klick auf und zu.',
      it: 'I CDR sono raggruppati per campagna, la più recente per prima. Di ognuno vedo NR Mode, tipo, stadio e se è attivo, con righe, stato e avanzamento. Una campagna si chiude e si apre con un clic.',
      pt: 'Os CDRs estão agrupados por campanha, a mais recente primeiro. De cada um vejo o NR Mode, o tipo, a fase e se está ativo, com as linhas, o estado e o progresso. Uma campanha fecha-se e abre-se com um clique.',
    }, do: async (r) => {
      await r.hover('#workspace-tab-cdrs .queue-nr-mode-select'); await wait(800);
      await r.hover('#workspace-tab-cdrs .status-pill, #workspace-tab-cdrs td', 'Processed'); await wait(800);
      await r.click('#workspace-tab-cdrs .queue-campaign-group-toggle'); await wait(1200);
      await r.click('#workspace-tab-cdrs .queue-campaign-group-toggle'); await wait(1000);
    } },
    { say: {
      en: "When there are many, the Dataset Type filter keeps only what I need. Let me show just the Data CDRs of the Final stage... and then everything again.",
      es: 'Cuando hay muchos, el filtro Dataset Type deja solo lo que necesito. Voy a mostrar solo los CDRs de Data de la etapa Final… y luego todo otra vez.',
      fr: "Quand il y en a beaucoup, le filtre Dataset Type ne garde que ce dont j'ai besoin. Je n'affiche que les CDRs Data de l'étape Final… puis de nouveau tout.",
      de: 'Wenn es viele sind, behält der Filter Dataset Type nur, was ich brauche. Ich zeige nur die Data-CDRs der Final-Stufe… und dann wieder alles.',
      it: 'Quando sono tanti, il filtro Dataset Type tiene solo quello che mi serve. Mostro solo i CDR Data dello stadio Final… e poi di nuovo tutto.',
      pt: 'Quando são muitos, o filtro Dataset Type deixa só o que preciso. Vou mostrar só os CDRs de Data da fase Final… e depois tudo outra vez.',
    }, do: async (r) => {
      await r.click('#workspace-tab-cdrs .multiselect-trigger'); await wait(900);
      await r.click('#workspace-tab-cdrs .multiselect-option', 'Final · CDR-Data'); await wait(1500);
      await r.click('#workspace-tab-cdrs .multiselect-option', 'Final · CDR-Data'); await wait(800);
      await r.evaluate(`(() => { const select = document.querySelector('#workspace-tab-cdrs select.multiselect-native');
        if (![...select.options].some((option) => option.selected)) return; [...select.options].forEach((option) => { option.selected = false; });
        select.dispatchEvent(new Event('change', { bubbles: true })); })()`);
      await wait(600); await r.click('#workspace-tab-cdrs .multiselect-trigger'); await wait(600);
    } },

    { section: { title: 'Preview a CDR', text: 'Every row and every field, read-only' },
      do: async (r) => { await r.evaluate(scrollToElement('#workspace-tab-cdrs .queue-campaign-group-toggle', 300)); } },
    { say: {
      en: "To check what's inside a CDR, I open its preview. It shows every processed row, page by page, with all its columns.",
      es: 'Para ver qué hay dentro de un CDR, abro su vista previa. Muestra cada fila procesada, página a página, con todas sus columnas.',
      fr: "Pour voir ce qu'il y a dans un CDR, j'ouvre son aperçu. Il montre chaque ligne traitée, page par page, avec toutes ses colonnes.",
      de: 'Um zu sehen, was in einem CDR steckt, öffne ich seine Vorschau. Sie zeigt jede verarbeitete Zeile, Seite für Seite, mit allen Spalten.',
      it: "Per vedere cosa c'è dentro un CDR, apro la sua anteprima. Mostra ogni riga elaborata, pagina per pagina, con tutte le colonne.",
      pt: 'Para ver o que há dentro de um CDR, abro a pré-visualização. Mostra cada linha processada, página a página, com todas as colunas.',
    }, do: async (r) => {
      await r.click('#workspace-tab-cdrs a.action-link-preview'); await wait(900);
      const asked = await r.evaluate(`[...document.querySelectorAll('button')].some((b) => b.offsetParent && b.innerText.trim() === 'Current tab')`);
      if (asked) await r.click('button', 'Current tab');
      await inFrame(r, '[data-server-preview-column-search]'); await wait(1200);
    } },
    { say: {
      en: "The colours tell where each field comes from: the light green ones are fixed fields, amber are analysis fields, and purple are the auto-calculated ones. I can look for a column by name... say, the data rate.",
      es: 'Los colores dicen de dónde viene cada campo: los verde claro son campos fijos, los ámbar son de análisis y los morados son los autocalculados. Puedo buscar una columna por su nombre… por ejemplo, la velocidad de datos.',
      fr: "Les couleurs indiquent d'où vient chaque champ : vert clair pour les champs fixes, ambre pour les champs d'analyse, violet pour les champs auto-calculés. Je peux chercher une colonne par son nom… disons, le débit.",
      de: 'Die Farben zeigen, woher jedes Feld kommt: hellgrün sind feste Felder, bernsteinfarben Analysefelder und lila die automatisch berechneten. Ich kann eine Spalte nach Namen suchen… sagen wir, die Datenrate.',
      it: "I colori dicono da dove viene ogni campo: verde chiaro i campi fissi, ambra quelli di analisi, viola quelli auto-calcolati. Posso cercare una colonna per nome… diciamo, la velocità dei dati.",
      pt: 'As cores dizem de onde vem cada campo: verde claro são campos fixos, âmbar são de análise e roxo são os auto-calculados. Posso procurar uma coluna pelo nome… por exemplo, a taxa de dados.',
    }, do: async (r) => { await frameType(r, '[data-server-preview-column-search]', 'Rate'); await wait(1500); } },
    { say: {
      en: "And from here, Show Analysis takes me straight to CDR Analysis with this CDR. Let me close it.",
      es: 'Y desde aquí, Show Analysis me lleva directamente a CDR Analysis con este CDR. Lo cierro.',
      fr: "Et d'ici, Show Analysis m'emmène directement dans CDR Analysis avec ce CDR. Je le ferme.",
      de: 'Und von hier bringt mich Show Analysis direkt zu CDR Analysis mit diesem CDR. Ich schließe sie.',
      it: 'E da qui, Show Analysis mi porta direttamente in CDR Analysis con questo CDR. La chiudo.',
      pt: 'E daqui, o Show Analysis leva-me diretamente ao CDR Analysis com este CDR. Vou fechá-la.',
    }, do: async (r) => {
      const { x, y } = await inFrame(r, 'a, button', 'Show Analysis'); await r.moveTo(x, y); await wait(1500);
      await r.click('#dataset-preview-dialog-close'); await wait(600);
    } },

    { section: { title: 'Many CDRs at once', text: 'Select, then act on all of them' },
      do: async (r) => { await r.evaluate(scrollToElement('#workspace-tab-cdrs .queue-group-select', 300)); } },
    { say: {
      en: "When I need to act on several CDRs, I tick them... or a whole campaign with one box. A floating bar counts them and offers what they share: mapping vendor, region and cluster, making them active or not, reprocessing, stopping or deleting.",
      es: 'Cuando tengo que actuar sobre varios CDRs, los marco… o una campaña entera con una sola casilla. Una barra flotante los cuenta y ofrece lo que comparten: mapear vendor, región y clúster, activarlos o no, reprocesar, parar o borrar.',
      fr: "Quand je dois agir sur plusieurs CDRs, je les coche… ou toute une campagne avec une seule case. Une barre flottante les compte et propose ce qu'ils ont en commun : mapper vendor, région et cluster, les activer ou non, retraiter, arrêter ou supprimer.",
      de: 'Wenn ich mehrere CDRs bearbeiten muss, hake ich sie an… oder eine ganze Kampagne mit einem Kästchen. Eine schwebende Leiste zählt sie und bietet an, was sie gemeinsam haben: Vendor, Region und Cluster mappen, aktiv schalten oder nicht, neu verarbeiten, stoppen oder löschen.',
      it: "Quando devo agire su più CDR, li spunto… o un'intera campagna con una sola casella. Una barra mobile li conta e offre ciò che hanno in comune: mappare vendor, regione e cluster, attivarli o no, rielaborarli, fermarli o eliminarli.",
      pt: 'Quando tenho de agir sobre vários CDRs, marco-os… ou uma campanha inteira com uma só caixa. Uma barra flutuante conta-os e oferece o que têm em comum: mapear vendor, região e cluster, ativá-los ou não, reprocessar, parar ou apagar.',
    }, do: async (r) => {
      await r.click('#workspace-tab-cdrs tbody input.queue-select:not(.queue-group-select)'); await wait(900);
      await r.click('#workspace-tab-cdrs .queue-group-select'); await wait(1200);
      await r.hover('.queue-selection-action', 'Map Vendor'); await wait(700);
      await r.hover('.queue-selection-action', 'Auto'); await wait(700);
      await r.hover('.queue-selection-action', 'Reprocess'); await wait(700);
    } },
    { say: {
      en: "Every change is recorded in App Events, dataset by dataset. I'll just clear the selection.",
      es: 'Cada cambio queda registrado en App Events, dataset a dataset. Solo voy a quitar la selección.',
      fr: 'Chaque changement est enregistré dans App Events, dataset par dataset. Je vais juste effacer la sélection.',
      de: 'Jede Änderung wird in App Events festgehalten, Dataset für Dataset. Ich hebe einfach die Auswahl auf.',
      it: 'Ogni modifica viene registrata in App Events, dataset per dataset. Tolgo solo la selezione.',
      pt: 'Cada alteração fica registada nos App Events, dataset a dataset. Só vou limpar a seleção.',
    }, do: async (r) => { await r.click('.queue-selection-clear'); await wait(600); } },

    { section: { title: 'Combined tables', text: 'One table per CDR type, always up to date' },
      do: async (r) => { await r.evaluate(scrollToElement('.dataset-card-combined', 300)); } },
    { say: {
      en: "Further down are the combined CDR tables: one each for Data, Voice and Speech, joining every active CDR of that type. They're what the other modules read, and they're rebuilt on their own whenever a CDR changes.",
      es: 'Más abajo están las tablas combinadas de CDRs: una para Data, otra para Voice y otra para Speech, que juntan cada CDR activo de ese tipo. Son lo que leen los demás módulos, y se reconstruyen solas cada vez que cambia un CDR.',
      fr: "Plus bas se trouvent les tables combinées : une pour Data, une pour Voice et une pour Speech, qui réunissent chaque CDR actif de ce type. C'est ce que lisent les autres modules, et elles se reconstruisent toutes seules dès qu'un CDR change.",
      de: 'Weiter unten sind die kombinierten CDR-Tabellen: je eine für Data, Voice und Speech, die alle aktiven CDRs dieses Typs zusammenführen. Sie lesen die anderen Module, und sie bauen sich von selbst neu auf, sobald sich ein CDR ändert.',
      it: 'Più in basso ci sono le tabelle combinate dei CDR: una per Data, una per Voice e una per Speech, che uniscono ogni CDR attivo di quel tipo. Sono quelle che leggono gli altri moduli, e si ricostruiscono da sole ogni volta che cambia un CDR.',
      pt: 'Mais abaixo estão as tabelas combinadas de CDRs: uma para Data, outra para Voice e outra para Speech, que juntam cada CDR ativo desse tipo. São elas que os outros módulos leem, e reconstroem-se sozinhas sempre que um CDR muda.',
    }, do: async (r) => { await r.hover('.dataset-card-combined td', 'CDR-Data (combined)'); await wait(900); await r.hover('.dataset-card-combined td', 'Ready'); await wait(900); await r.scroll(400); } },
    { say: {
      en: "And CDR Tables Updates shows a progress bar for every update running: the auto-calculated fields, the combined tables, or an Active change. Right now, everything's up to date.",
      es: 'Y CDR Tables Updates muestra una barra de progreso por cada actualización en marcha: los campos autocalculados, las tablas combinadas o un cambio de Active. Ahora mismo, todo está al día.',
      fr: "Et CDR Tables Updates affiche une barre de progression pour chaque mise à jour en cours : les champs auto-calculés, les tables combinées ou un changement d'Active. Pour l'instant, tout est à jour.",
      de: 'Und CDR Tables Updates zeigt für jede laufende Aktualisierung einen Fortschrittsbalken: die automatisch berechneten Felder, die kombinierten Tabellen oder eine Active-Änderung. Gerade ist alles aktuell.',
      it: "E CDR Tables Updates mostra una barra di avanzamento per ogni aggiornamento in corso: i campi auto-calcolati, le tabelle combinate o un cambio di Active. In questo momento è tutto aggiornato.",
      pt: 'E o CDR Tables Updates mostra uma barra de progresso por cada atualização em curso: os campos auto-calculados, as tabelas combinadas ou uma mudança de Active. Neste momento, está tudo atualizado.',
    }, do: async (r) => { await r.hover('#cdr-tables-updates'); await wait(1500); } },

    { section: { title: 'Enrichment and reference', text: 'Logs, inventories, mappings and maps' },
      do: async (r) => { await r.evaluate(scrollToElement('#workspace-tab-button-cdrs', 330)); } },
    { say: {
      en: "Test Enrichment is everything that adds detail to the tests of the CDRs: the carrier aggregation appendix, the radio logs of Smart Orchestrator, the Layer3 Logs of each campaign... and the core network logs. The top row tells how many tests each source covers.",
      es: 'Test Enrichment es todo lo que añade detalle a los tests de los CDRs: el apéndice de agregación de portadoras, los logs de radio de Smart Orchestrator, los Layer3 Logs de cada campaña… y los logs del core. La fila de arriba dice cuántos tests cubre cada fuente.',
      fr: "Test Enrichment, c'est tout ce qui ajoute du détail aux tests des CDRs : l'annexe d'agrégation de porteuses, les logs radio de Smart Orchestrator, les Layer3 Logs de chaque campagne… et les logs du cœur de réseau. La ligne du haut indique combien de tests chaque source couvre.",
      de: 'Test Enrichment ist alles, was den Tests der CDRs Details hinzufügt: der Carrier-Aggregation-Anhang, die Funklogs von Smart Orchestrator, die Layer3 Logs jeder Kampagne… und die Logs des Kernnetzes. Die obere Zeile zeigt, wie viele Tests jede Quelle abdeckt.',
      it: "Test Enrichment è tutto ciò che aggiunge dettaglio ai test dei CDR: l'appendice di carrier aggregation, i log radio di Smart Orchestrator, i Layer3 Logs di ogni campagna… e i log della core network. La riga in alto dice quanti test copre ogni fonte.",
      pt: 'O Test Enrichment é tudo o que acrescenta detalhe aos testes dos CDRs: o apêndice de agregação de portadoras, os logs de rádio do Smart Orchestrator, os Layer3 Logs de cada campanha… e os logs do core. A linha de cima diz quantos testes cobre cada fonte.',
    }, do: async (r) => { await r.click('#workspace-tab-button-test-enrichment'); await wait(1200); await r.scroll(500); await wait(600); await r.scroll(500); } },
    { say: {
      en: "And Network and Reference holds the site grid, the vendor mappings, the network inventories and the region, cluster and vendor polygons that give every test its place.",
      es: 'Y Network and Reference guarda la rejilla de sitios, los mappings de vendor, los inventarios de red y los polígonos de región, clúster y vendor que dan a cada test su sitio.',
      fr: "Et Network and Reference contient la grille des sites, les mappings de vendors, les inventaires réseau et les polygones de régions, clusters et vendors qui donnent à chaque test sa place.",
      de: 'Und Network and Reference enthält das Site-Raster, die Vendor-Mappings, die Netzinventare und die Region-, Cluster- und Vendor-Polygone, die jedem Test seinen Platz geben.',
      it: 'E Network and Reference contiene la griglia dei siti, i mapping dei vendor, gli inventari di rete e i poligoni di regioni, cluster e vendor che danno a ogni test il suo posto.',
      pt: 'E o Network and Reference guarda a grelha de sites, os mapeamentos de vendor, os inventários de rede e os polígonos de região, cluster e vendor que dão a cada teste o seu lugar.',
    }, do: async (r) => { await r.scrollTop(); await r.evaluate(scrollToElement('#workspace-tab-button-cdrs', 330)); await wait(500); await r.click('#workspace-tab-button-network-reference'); await wait(1200); await r.scroll(500); } },
    { say: {
      en: "So that's Workspace: isolated workspaces, files uploaded and processed in the background, and every dataset checked and ready... before any other module reads it.",
      es: 'Eso es Workspace: workspaces aislados, archivos subidos y procesados en segundo plano, y cada dataset revisado y listo… antes de que lo lea cualquier otro módulo.',
      fr: "Voilà Workspace : des workspaces isolés, des fichiers importés et traités en arrière-plan, et chaque dataset vérifié et prêt… avant qu'un autre module ne le lise.",
      de: 'Das ist Workspace: isolierte Workspaces, Dateien, die im Hintergrund hochgeladen und verarbeitet werden, und jedes Dataset geprüft und bereit… bevor ein anderes Modul es liest.',
      it: 'Questo è Workspace: workspace isolati, file caricati ed elaborati in background, e ogni dataset controllato e pronto… prima che qualsiasi altro modulo lo legga.',
      pt: 'Isto é o Workspace: workspaces isolados, ficheiros carregados e processados em segundo plano, e cada dataset verificado e pronto… antes de qualquer outro módulo o ler.',
    }, do: async (r) => { await r.click('#workspace-tab-button-cdrs'); await wait(600); await r.scrollTop(); } },
  ],
};
