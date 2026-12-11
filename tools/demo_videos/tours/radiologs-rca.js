// The demo of RadioLogs RCA (see recorder.js): the root cause of each failed call found in its radio logs, the RadioLogs
// RCA panel of Workspace Config with the days of the pipeline, the RCA Logic page with its versions (a new version made,
// validated, dry-run and discarded, so the instance is left as found) and the results in a call of Non-Qualified Calls.
// Each step says its line (English, with the subtitles in other languages) while it does what it shows; a `section` step
// shows the title card of a section. The pipeline never runs on the demo instance (seeds/radiologs-rca.py).

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// Brings an element under the header of the page (opening it when it is a collapsible panel).
const bring = (selector, offset = 130) => async (r) => {
  await r.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (el.tagName === 'DETAILS') el.open = true;
    window.scrollTo({ top: el.getBoundingClientRect().top + scrollY - ${offset}, behavior: 'smooth' }); })()`);
  await wait(900);
};
// Opens a collapsible part of the RadioLogs RCA panel by its summary, as a click would.
const openPart = (name) => async (r) => {
  await r.click(`#radiologs-rca [data-radiologs-rca-results="${name}"] > summary`);
  await wait(700);
};
// Types into the editor of the RCA logic at the start of the file, key by key, as a person would.
const typeAtStart = (text) => `(async () => { const area = document.querySelector('[data-rlogic-text]'); area.focus();
  area.setSelectionRange(0, 0); area.scrollTop = 0;
  for (const character of ${JSON.stringify(text)}) { document.execCommand('insertText', false, character);
    await new Promise((resolve) => setTimeout(resolve, 45 + Math.random() * 70)); } })()`;
// Waits until a job of the RCA Logic page (a dry run or a comparison) shows its result.
const untilDone = (selector) => async (r) => {
  for (let tries = 0; tries < 60; tries += 1) {
    if (await r.evaluate(`!!document.querySelector(${JSON.stringify(`${selector} .rlogic-summary`)})`)) break;
    await wait(1000);
  }
  await wait(800);
};

module.exports = {
  id: 'radiologs-rca',
  title: 'RadioLogs RCA',
  order: 7.5,
  accent: '#B45309',
  start: '/workspace-config',
  cover: { kicker: 'Module demo', text: 'The root cause of every failed call, found in the radio logs of the drive test, day after day.' },
  // A new version left by a recording that stopped half way is discarded first, so the tour always starts the same.
  prepare: async (r) => {
    await r.evaluate("fetch('/radiologs-rca/logic/draft/discard', { method: 'POST', credentials: 'same-origin' }).then(() => true)");
  },
  steps: [
    { say: {
      en: "Hi! Let me show you RadioLogs RCA. While the DT Analyzer RCA reads the CDR of each call, RadioLogs RCA reads something much richer: the radio logs that both phones recorded during the drive test. It finds why each failed call failed... and brings that answer to every call in Non-Qualified Calls.",
      es: '¡Hola! Te enseño RadioLogs RCA. Mientras el DT Analyzer RCA lee el CDR de cada llamada, RadioLogs RCA lee algo mucho más rico: los logs de radio que grabaron los dos teléfonos durante el drive test. Averigua por qué falló cada llamada… y lleva esa respuesta a cada llamada en Non-Qualified Calls.',
      fr: "Bonjour ! Je vous présente RadioLogs RCA. Alors que le DT Analyzer RCA lit le CDR de chaque appel, RadioLogs RCA lit quelque chose de bien plus riche : les logs radio enregistrés par les deux téléphones pendant le drive test. Il trouve pourquoi chaque appel a échoué… et apporte cette réponse à chaque appel dans Non-Qualified Calls.",
      de: 'Hallo! Ich zeige dir RadioLogs RCA. Während die DT Analyzer RCA den CDR jedes Anrufs liest, liest RadioLogs RCA etwas viel Reichhaltigeres: die Funk-Logs, die beide Telefone während des Drive Tests aufgezeichnet haben. Es findet heraus, warum jeder fehlgeschlagene Anruf gescheitert ist… und bringt diese Antwort zu jedem Anruf in Non-Qualified Calls.',
      it: "Ciao! Ti mostro RadioLogs RCA. Mentre il DT Analyzer RCA legge il CDR di ogni chiamata, RadioLogs RCA legge qualcosa di molto più ricco: i log radio registrati dai due telefoni durante il drive test. Scopre perché ogni chiamata è fallita… e porta questa risposta a ogni chiamata in Non-Qualified Calls.",
      pt: 'Olá! Vou mostrar-te o RadioLogs RCA. Enquanto o DT Analyzer RCA lê o CDR de cada chamada, o RadioLogs RCA lê algo muito mais rico: os logs de rádio que os dois telefones gravaram durante o drive test. Descobre porque falhou cada chamada… e leva essa resposta a cada chamada em Non-Qualified Calls.',
    }, do: async (r) => { await bring('#radiologs-rca', 110)(r); await r.hover('#radiologs-rca .collapsible-summary h2'); await r.hover('#radiologs-rca .pill'); } },
    { say: {
      en: "It works one day of drive tests at a time. Before each run, the tool takes the failed calls from the CDRs of the workspace, downloads only the logfiles that hold them, reads them... classifies each side of each call with its rules, and imports the results. All of it on its own, every night.",
      es: 'Trabaja un día de drive test cada vez. Antes de cada ejecución, la herramienta toma las llamadas fallidas de los CDR del workspace, descarga solo los logs que las contienen, los lee… clasifica cada lado de cada llamada con sus reglas e importa los resultados. Todo por sí sola, cada noche.',
      fr: "Il travaille un jour de drive test à la fois. Avant chaque exécution, l'outil prend les appels en échec des CDR du workspace, télécharge seulement les logs qui les contiennent, les lit… classe chaque côté de chaque appel avec ses règles et importe les résultats. Tout seul, chaque nuit.",
      de: 'Es arbeitet einen Drive-Test-Tag nach dem anderen ab. Vor jedem Lauf nimmt das Tool die fehlgeschlagenen Anrufe aus den CDRs des Workspaces, lädt nur die Logdateien herunter, die sie enthalten, liest sie… klassifiziert jede Seite jedes Anrufs mit seinen Regeln und importiert die Ergebnisse. Alles von selbst, jede Nacht.',
      it: "Lavora un giorno di drive test alla volta. Prima di ogni esecuzione, lo strumento prende le chiamate fallite dai CDR del workspace, scarica solo i log che le contengono, li legge… classifica ogni lato di ogni chiamata con le sue regole e importa i risultati. Tutto da solo, ogni notte.",
      pt: 'Trabalha um dia de drive test de cada vez. Antes de cada execução, a ferramenta tira as chamadas falhadas dos CDR do workspace, descarrega só os logs que as contêm, lê-os… classifica cada lado de cada chamada com as suas regras e importa os resultados. Tudo sozinha, todas as noites.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#radiologs-rca .rlogic-card'); } },

    { section: { title: 'The RadioLogs RCA panel', text: 'Every day of the pipeline at a glance' }, do: bring('#radiologs-rca .rlrca-overview', 120) },
    { say: {
      en: "This is the panel of the workspace, in Workspace Config. At the top, how the days are going: seventeen imported, one failed, one still waiting. And each day of the campaign has its own chip, in the colour of its state.",
      es: 'Este es el panel del workspace, en Workspace Config. Arriba, cómo van los días: diecisiete importados, uno fallido y uno todavía en espera. Y cada día de la campaña tiene su propia ficha, del color de su estado.',
      fr: "Voici le panneau du workspace, dans Workspace Config. En haut, l'état des jours : dix-sept importés, un en échec, un encore en attente. Et chaque jour de la campagne a sa propre pastille, de la couleur de son état.",
      de: 'Das ist das Panel des Workspaces in Workspace Config. Oben sieht man, wie es mit den Tagen steht: siebzehn importiert, einer fehlgeschlagen, einer wartet noch. Und jeder Tag der Kampagne hat seinen eigenen Chip in der Farbe seines Zustands.',
      it: "Questo è il pannello del workspace, in Workspace Config. In alto, come vanno i giorni: diciassette importati, uno fallito e uno ancora in attesa. E ogni giorno della campagna ha il suo chip, del colore del suo stato.",
      pt: 'Este é o painel do workspace, em Workspace Config. Em cima, como estão os dias: dezassete importados, um falhado e um ainda à espera. E cada dia da campanha tem o seu próprio chip, da cor do seu estado.',
    }, do: async (r) => { await r.hover('#radiologs-rca .rlrca-tile.rlrca-imported'); await r.hover('#radiologs-rca .rlrca-tile.rlrca-failed'); await r.hover('#radiologs-rca .rlrca-chip.rlrca-waiting'); } },
    { say: {
      en: "The table tells the story of every day: the NQ calls in its CDRs, how many were found in the logs, the results and Layer3 rows imported... and the version of the logic that processed it. The newest day isn't on the download server yet, and the one before failed in stage one: the note says so, and it's tried again once a day.",
      es: 'La tabla cuenta la historia de cada día: las llamadas NQ de sus CDR, cuántas se encontraron en los logs, los resultados y las filas de Layer3 importadas… y la versión de la lógica que lo procesó. El día más reciente aún no está en el servidor de descarga, y el anterior falló en la primera etapa: la nota lo dice, y se reintenta una vez al día.',
      fr: "Le tableau raconte l'histoire de chaque jour : les appels NQ de ses CDR, combien ont été trouvés dans les logs, les résultats et les lignes Layer3 importés… et la version de la logique qui l'a traité. Le jour le plus récent n'est pas encore sur le serveur de téléchargement, et celui d'avant a échoué à l'étape un : la note le dit, et il est réessayé une fois par jour.",
      de: 'Die Tabelle erzählt die Geschichte jedes Tages: die NQ-Anrufe seiner CDRs, wie viele in den Logs gefunden wurden, die importierten Ergebnisse und Layer3-Zeilen… und die Version der Logik, die ihn verarbeitet hat. Der neueste Tag ist noch nicht auf dem Download-Server, und der davor ist in Stufe eins gescheitert: Die Notiz sagt es, und er wird einmal am Tag erneut versucht.',
      it: "La tabella racconta la storia di ogni giorno: le chiamate NQ dei suoi CDR, quante sono state trovate nei log, i risultati e le righe Layer3 importati… e la versione della logica che lo ha elaborato. Il giorno più recente non è ancora sul server di download, e quello prima è fallito nella fase uno: la nota lo dice, e si riprova una volta al giorno.",
      pt: 'A tabela conta a história de cada dia: as chamadas NQ dos seus CDR, quantas foram encontradas nos logs, os resultados e as linhas de Layer3 importados… e a versão da lógica que o processou. O dia mais recente ainda não está no servidor de descarga, e o anterior falhou na etapa um: a nota di-lo, e volta a ser tentado uma vez por dia.',
    }, do: async (r) => {
      await bring('#radiologs-rca .rlrca-table', 160)(r);
      await r.hover('#radiologs-rca .rlrca-table thead th', 'Found In Logs');
      await r.hover('#radiologs-rca .rlrca-table thead th', 'Version');
      await r.hover('#radiologs-rca .rlrca-row-waiting td.table-help');
      await r.hover('#radiologs-rca .rlrca-row-failed td.table-help');
    } },
    { say: {
      en: "When I choose a day, I can process it again and import it at once... or delete what it imported. I'll leave them as they are.",
      es: 'Si elijo un día, puedo procesarlo de nuevo e importarlo al momento… o borrar lo que importó. Los dejo como están.',
      fr: "Quand je choisis un jour, je peux le retraiter et l'importer aussitôt… ou supprimer ce qu'il a importé. Je les laisse tels quels.",
      de: 'Wenn ich einen Tag auswähle, kann ich ihn neu verarbeiten und sofort importieren… oder löschen, was er importiert hat. Ich lasse sie, wie sie sind.',
      it: 'Quando scelgo un giorno, posso rielaborarlo e importarlo subito… oppure cancellare ciò che ha importato. Li lascio come sono.',
      pt: 'Quando escolho um dia, posso processá-lo de novo e importá-lo de imediato… ou apagar o que importou. Deixo-os como estão.',
    }, do: async (r) => {
      await r.click('#radiologs-rca .rlrca-row-failed [data-rlrca-day]');
      await r.hover('#radiologs-rca [data-rlrca-action]', 'Process');
      await r.hover('#radiologs-rca [data-rlrca-action]', 'Delete');
      await r.click('#radiologs-rca .rlrca-row-failed [data-rlrca-day]');
    } },
    { say: {
      en: "Below, the technical details: every complete run the pipeline left, with its days and rows... and every run this workspace imported, with the NQ calls each one matched.",
      es: 'Debajo, los detalles técnicos: cada ejecución completa que dejó el pipeline, con sus días y filas… y cada ejecución que importó este workspace, con las llamadas NQ que casó cada una.',
      fr: "En dessous, les détails techniques : chaque exécution complète laissée par le pipeline, avec ses jours et ses lignes… et chaque exécution importée par ce workspace, avec les appels NQ qu'elle a retrouvés.",
      de: 'Darunter die technischen Details: jeder vollständige Lauf der Pipeline mit seinen Tagen und Zeilen… und jeder Lauf, den dieser Workspace importiert hat, mit den NQ-Anrufen, die er zugeordnet hat.',
      it: 'Sotto, i dettagli tecnici: ogni esecuzione completa lasciata dalla pipeline, con i suoi giorni e le sue righe… e ogni esecuzione importata da questo workspace, con le chiamate NQ che ha abbinato.',
      pt: 'Em baixo, os detalhes técnicos: cada execução completa que o pipeline deixou, com os seus dias e linhas… e cada execução que este workspace importou, com as chamadas NQ que cada uma encontrou.',
    }, do: async (r) => {
      await openPart('source-runs')(r);
      await r.scroll(300);
      await openPart('source-runs')(r);
      await openPart('imported-runs')(r);
      await r.scroll(300);
      await openPart('imported-runs')(r);
    } },
    { say: {
      en: "And the settings. This workspace runs its pipeline in this server... it downloads its logs from the server of its drive tests, only those of the failed calls, and deletes them once processed. It runs every night at two, goes back sixty days, and runs the Latest version of the logic.",
      es: 'Y los ajustes. Este workspace ejecuta su pipeline en este servidor… descarga los logs del servidor de sus drive tests, solo los de las llamadas fallidas, y los borra una vez procesados. Se ejecuta cada noche a las dos, mira sesenta días atrás y usa la versión Latest de la lógica.',
      fr: "Et les réglages. Ce workspace exécute son pipeline sur ce serveur… il télécharge ses logs depuis le serveur de ses drive tests, seulement ceux des appels en échec, et les supprime une fois traités. Il tourne chaque nuit à deux heures, remonte soixante jours et exécute la version Latest de la logique.",
      de: 'Und die Einstellungen. Dieser Workspace führt seine Pipeline auf diesem Server aus… er lädt seine Logs vom Server seiner Drive Tests, nur die der fehlgeschlagenen Anrufe, und löscht sie nach der Verarbeitung. Er läuft jede Nacht um zwei, geht sechzig Tage zurück und nutzt die Version Latest der Logik.',
      it: 'E le impostazioni. Questo workspace esegue la sua pipeline su questo server… scarica i log dal server dei suoi drive test, solo quelli delle chiamate fallite, e li cancella una volta elaborati. Gira ogni notte alle due, guarda indietro di sessanta giorni e usa la versione Latest della logica.',
      pt: 'E as definições. Este workspace corre o seu pipeline neste servidor… descarrega os logs do servidor dos seus drive tests, só os das chamadas falhadas, e apaga-os depois de processados. Corre todas as noites às duas, vai sessenta dias atrás e usa a versão Latest da lógica.',
    }, do: async (r) => {
      await openPart('settings')(r);
      await bring('#radiologs-rca [data-radiologs-rca-results="settings"]', 120)(r);
      await r.hover('#radiologs-rca [name="mode"]');
      await r.scroll(400);
      await r.hover('#radiologs-rca label:has([name="download_only_failed"])');
      await r.scroll(400);
      await r.hover('#radiologs-rca [name="schedule_mode"]');
      await r.hover('#radiologs-rca [name="logic_version"]');
    } },
    { say: {
      en: "Each workspace also has its own RCA rules: the thresholds of RSRP, SINR and transmit power that decide each category. When they change, the days are processed again.",
      es: 'Cada workspace tiene además sus propias reglas RCA: los umbrales de RSRP, SINR y potencia de transmisión que deciden cada categoría. Cuando cambian, los días se procesan de nuevo.',
      fr: "Chaque workspace a aussi ses propres règles RCA : les seuils de RSRP, de SINR et de puissance d'émission qui décident de chaque catégorie. Quand ils changent, les jours sont retraités.",
      de: 'Jeder Workspace hat außerdem eigene RCA-Regeln: die Schwellen für RSRP, SINR und Sendeleistung, die jede Kategorie bestimmen. Wenn sie sich ändern, werden die Tage neu verarbeitet.',
      it: 'Ogni workspace ha anche le sue regole RCA: le soglie di RSRP, SINR e potenza di trasmissione che decidono ogni categoria. Quando cambiano, i giorni vengono rielaborati.',
      pt: 'Cada workspace tem também as suas próprias regras RCA: os limiares de RSRP, SINR e potência de transmissão que decidem cada categoria. Quando mudam, os dias voltam a ser processados.',
    }, do: async (r) => { await bring('#radiologs-rca form[action="/workspace-config/radiologs-rca/rules"]', 120)(r); await r.scroll(500); await r.hover('#radiologs-rca form[action="/workspace-config/radiologs-rca/rules"] input[type="number"], #radiologs-rca form[action="/workspace-config/radiologs-rca/rules"] input'); await r.scroll(400); } },

    { section: { title: 'RCA Logic', text: 'The scripts of the pipeline, version by version' }, do: async (r) => { await r.goto('/radiologs-rca/logic'); } },
    { say: {
      en: "The scripts of the pipeline are the RCA logic, and they have versions. Stage one reads the logs, stage two classifies the calls. Each version says where it comes from, who made it and which workspaces run it... and the highest one is Latest.",
      es: 'Los scripts del pipeline son la lógica RCA, y tienen versiones. La primera etapa lee los logs, la segunda clasifica las llamadas. Cada versión dice de dónde viene, quién la hizo y qué workspaces la ejecutan… y la más alta es Latest.',
      fr: "Les scripts du pipeline sont la logique RCA, et ils ont des versions. L'étape un lit les logs, l'étape deux classe les appels. Chaque version indique d'où elle vient, qui l'a faite et quels workspaces l'exécutent… et la plus haute est Latest.",
      de: 'Die Skripte der Pipeline sind die RCA-Logik, und sie haben Versionen. Stufe eins liest die Logs, Stufe zwei klassifiziert die Anrufe. Jede Version zeigt, woher sie kommt, wer sie erstellt hat und welche Workspaces sie nutzen… und die höchste ist Latest.',
      it: "Gli script della pipeline sono la logica RCA, e hanno versioni. La fase uno legge i log, la fase due classifica le chiamate. Ogni versione dice da dove viene, chi l'ha fatta e quali workspace la usano… e la più alta è Latest.",
      pt: 'Os scripts do pipeline são a lógica RCA, e têm versões. A etapa um lê os logs, a etapa dois classifica as chamadas. Cada versão diz de onde vem, quem a fez e que workspaces a correm… e a mais alta é a Latest.',
    }, do: async (r) => { await r.hover('#versions .rlogic-latest'); await r.hover('#versions tbody tr td:nth-child(7)'); await r.scroll(200); } },
    { say: {
      en: "A version is never changed. I can browse its files right here... see what changed from the version before... or download it, to take it to another server.",
      es: 'Una versión nunca se modifica. Puedo ver sus archivos aquí mismo… ver qué cambió respecto a la versión anterior… o descargarla para llevarla a otro servidor.',
      fr: "Une version n'est jamais modifiée. Je peux parcourir ses fichiers ici même… voir ce qui a changé depuis la version précédente… ou la télécharger pour l'emmener sur un autre serveur.",
      de: 'Eine Version wird nie verändert. Ich kann ihre Dateien direkt hier durchsehen… sehen, was sich gegenüber der vorherigen Version geändert hat… oder sie herunterladen, um sie auf einen anderen Server zu bringen.',
      it: "Una versione non si modifica mai. Posso sfogliarne i file proprio qui… vedere cosa è cambiato rispetto alla versione precedente… o scaricarla per portarla su un altro server.",
      pt: 'Uma versão nunca se altera. Posso ver os seus ficheiros aqui mesmo… ver o que mudou face à versão anterior… ou descarregá-la para a levar a outro servidor.',
    }, do: async (r) => {
      await r.click('[data-rlogic-browse]');
      await r.settle();
      await wait(800);
      await r.click('[data-rlogic-file="radiologs_rca_engine.py"]');
      await r.settle();
      await r.scroll(500, '[data-rlogic-text]');
      await r.scrollTop();
      await r.click('[data-rlogic-diff-old]');
      await r.settle();
      await wait(1800);
      await r.scroll(400);
    } },

    { section: { title: 'A new version', text: 'Edit, validate and dry-run it, safely' }, do: bring('#editor', 120) },
    { say: {
      en: "Editing is just as safe. Create New Version makes a copy of the version I choose, with its new number... and I edit its files right in the browser. I'll add a comment at the top of the engine, and save.",
      es: 'Editar es igual de seguro. Create New Version hace una copia de la versión que elijo, con su nuevo número… y edito sus archivos directamente en el navegador. Añado un comentario al principio del motor y guardo.',
      fr: "Modifier est tout aussi sûr. Create New Version fait une copie de la version choisie, avec son nouveau numéro… et je modifie ses fichiers directement dans le navigateur. J'ajoute un commentaire en haut du moteur, et j'enregistre.",
      de: 'Bearbeiten ist genauso sicher. Create New Version erstellt eine Kopie der gewählten Version mit ihrer neuen Nummer… und ich bearbeite ihre Dateien direkt im Browser. Ich füge oben in der Engine einen Kommentar ein und speichere.',
      it: "Modificare è altrettanto sicuro. Create New Version crea una copia della versione che scelgo, con il suo nuovo numero… e modifico i file direttamente nel browser. Aggiungo un commento in cima al motore e salvo.",
      pt: 'Editar é igualmente seguro. O Create New Version faz uma cópia da versão que escolho, com o seu novo número… e edito os ficheiros diretamente no navegador. Acrescento um comentário no topo do motor e guardo.',
    }, do: async (r) => {
      await r.hover('#editor .rlogic-start input[name="name"]');
      await r.click('#editor button.rlogic-publish-button', 'Create New Version');
      await r.settle();
      await bring('#editor', 120)(r);
      await r.hover('#editor [data-rlogic-name]');
      await r.click('[data-rlogic-file="radiologs_rca_engine.py"]');
      await r.settle();
      await r.click('[data-rlogic-text]');
      await r.evaluate(typeAtStart('# Demo: a comment to show how a version is edited.\n'));
      await r.click('[data-rlogic-save]');
      await r.settle();
    } },
    { say: {
      en: "Validate checks that every script compiles, every name it uses is defined and the pipeline starts... Every check passed.",
      es: 'Validate comprueba que todos los scripts compilan, que cada nombre que usan está definido y que el pipeline arranca… Todas las comprobaciones han pasado.',
      fr: "Validate vérifie que chaque script compile, que chaque nom utilisé est défini et que le pipeline démarre… Toutes les vérifications sont passées.",
      de: 'Validate prüft, ob jedes Skript kompiliert, jeder verwendete Name definiert ist und die Pipeline startet… Alle Prüfungen bestanden.',
      it: 'Validate controlla che ogni script compili, che ogni nome usato sia definito e che la pipeline parta… Tutti i controlli superati.',
      pt: 'O Validate verifica que todos os scripts compilam, que cada nome usado está definido e que o pipeline arranca… Todas as verificações passaram.',
    }, do: async (r) => {
      await bring('#editor .rlogic-release-actions', 160)(r);
      await r.click('[data-rlogic-validate]');
      for (let tries = 0; tries < 60; tries += 1) {
        if (await r.evaluate("!!document.querySelector('[data-rlogic-check-result] .rlogic-checks')")) break;
        await wait(1000);
      }
      await wait(1200);
      await r.hover('[data-rlogic-check-result] .alert');
    } },
    { say: {
      en: "And the Dry Run is my favourite part: it runs stage two of the new version, and of the one it comes from, on days this workspace already processed... and compares them, call by call. Nothing is imported. A comment changes nothing, and the dry run proves it: both versions classify every call the same way.",
      es: 'Y el Dry Run es mi parte favorita: ejecuta la segunda etapa de la nueva versión, y de la versión de la que viene, sobre días que este workspace ya procesó… y las compara, llamada a llamada. No se importa nada. Un comentario no cambia nada, y el dry run lo demuestra: las dos versiones clasifican cada llamada igual.',
      fr: "Et le Dry Run est ma partie préférée : il exécute l'étape deux de la nouvelle version, et de celle dont elle vient, sur des jours que ce workspace a déjà traités… et les compare, appel par appel. Rien n'est importé. Un commentaire ne change rien, et le dry run le prouve : les deux versions classent chaque appel de la même façon.",
      de: 'Und der Dry Run ist mein Lieblingsteil: Er führt Stufe zwei der neuen Version und der Version, aus der sie stammt, auf Tagen aus, die dieser Workspace schon verarbeitet hat… und vergleicht sie Anruf für Anruf. Nichts wird importiert. Ein Kommentar ändert nichts, und der Dry Run beweist es: Beide Versionen klassifizieren jeden Anruf gleich.',
      it: "E il Dry Run è la mia parte preferita: esegue la fase due della nuova versione, e di quella da cui deriva, su giorni che questo workspace ha già elaborato… e le confronta, chiamata per chiamata. Non si importa nulla. Un commento non cambia niente, e il dry run lo dimostra: le due versioni classificano ogni chiamata allo stesso modo.",
      pt: 'E o Dry Run é a minha parte preferida: corre a etapa dois da nova versão, e da versão de onde vem, em dias que este workspace já processou… e compara-as, chamada a chamada. Nada é importado. Um comentário não muda nada, e o dry run prova-o: as duas versões classificam cada chamada da mesma forma.',
    }, do: async (r) => {
      await bring('#editor .rlogic-dry-run', 160)(r);
      await r.hover('#editor .rlogic-dry-run-head');
      await r.click('[data-rlogic-dry-run]');
      await untilDone('[data-rlogic-dry-result]')(r);
      await bring('[data-rlogic-dry-result]', 200)(r);
      await r.hover('[data-rlogic-dry-result] .rlogic-summary');
      await r.hover('[data-rlogic-dry-result] .form-note');
    } },
    { say: {
      en: "Show Changes tells me exactly what I changed... and Publish, with a note, would make it run at once for every workspace on Latest. This was only a demo, so I'll discard it.",
      es: 'Show Changes me dice exactamente qué he cambiado… y Publish, con una nota, la pondría en marcha al momento en todos los workspaces que van con Latest. Esto era solo una demo, así que la descarto.',
      fr: "Show Changes me montre exactement ce que j'ai changé… et Publish, avec une note, la ferait tourner aussitôt pour chaque workspace sur Latest. Ce n'était qu'une démo, je la supprime.",
      de: 'Show Changes zeigt mir genau, was ich geändert habe… und Publish würde sie mit einer Notiz sofort für jeden Workspace auf Latest aktivieren. Das war nur eine Demo, also verwerfe ich sie.',
      it: 'Show Changes mi dice esattamente cosa ho cambiato… e Publish, con una nota, la farebbe girare subito per ogni workspace su Latest. Era solo una demo, quindi la scarto.',
      pt: 'O Show Changes diz-me exatamente o que mudei… e o Publish, com uma nota, pô-la-ia a correr de imediato em todos os workspaces em Latest. Isto era só uma demo, por isso descarto-a.',
    }, do: async (r) => {
      await bring('#editor .rlogic-release-actions', 160)(r);
      await r.click('[data-rlogic-draft-diff]');
      await r.settle();
      await wait(2000);
      await r.hover('#editor .rlogic-release-publish textarea');
      await r.hover('#editor button.rlogic-publish-button', 'Publish');
      await r.click('#editor button', 'Discard This Version');
      await r.click('.confirm-overlay:not([hidden]) button.danger-button', 'Discard');
      await r.settle();
    } },

    { section: { title: 'Compare two versions', text: 'What changes in the code, and in the results' }, do: bring('#compare', 120) },
    { say: {
      en: "Compare Two Versions does the same for any two of them. Code shows what changed in the scripts, file by file. But what I really want to know is what it changes in the results...",
      es: 'Compare Two Versions hace lo mismo con dos versiones cualesquiera. Code muestra qué cambió en los scripts, archivo por archivo. Pero lo que de verdad quiero saber es qué cambia en los resultados…',
      fr: "Compare Two Versions fait de même pour deux versions quelconques. Code montre ce qui a changé dans les scripts, fichier par fichier. Mais ce que je veux vraiment savoir, c'est ce que cela change dans les résultats…",
      de: 'Compare Two Versions macht dasselbe für zwei beliebige Versionen. Code zeigt, was sich in den Skripten geändert hat, Datei für Datei. Aber was ich wirklich wissen will, ist, was sich an den Ergebnissen ändert…',
      it: 'Compare Two Versions fa lo stesso per due versioni qualsiasi. Code mostra cosa è cambiato negli script, file per file. Ma quello che voglio davvero sapere è cosa cambia nei risultati…',
      pt: 'O Compare Two Versions faz o mesmo para duas versões quaisquer. O Code mostra o que mudou nos scripts, ficheiro a ficheiro. Mas o que quero mesmo saber é o que muda nos resultados…',
    }, do: async (r) => {
      await r.hover('#compare [data-rlogic-old]');
      await r.hover('#compare [data-rlogic-new]');
      await r.click('[data-rlogic-show-diff]');
      await r.settle();
      await wait(1500);
      await r.scroll(400);
      await bring('#compare', 120)(r);
    } },
    { say: {
      en: "So, Results On Days. I choose three days already processed and compare. Version one point two now says why a call has no radio cause: RSRP not available, or no radio rule matched... and here's every call that changed, with its evidence.",
      es: 'Así que, Results On Days. Elijo tres días ya procesados y comparo. La versión uno punto dos ahora dice por qué una llamada no tiene causa de radio: RSRP no disponible, o ninguna regla de radio cumplida… y aquí está cada llamada que cambió, con su evidencia.',
      fr: "Alors, Results On Days. Je choisis trois jours déjà traités et je compare. La version un point deux dit maintenant pourquoi un appel n'a pas de cause radio : RSRP non disponible, ou aucune règle radio remplie… et voici chaque appel qui a changé, avec ses preuves.",
      de: 'Also Results On Days. Ich wähle drei bereits verarbeitete Tage und vergleiche. Version eins Punkt zwei sagt jetzt, warum ein Anruf keine Funkursache hat: RSRP nicht verfügbar oder keine Funkregel erfüllt… und hier ist jeder Anruf, der sich geändert hat, mit seinen Belegen.',
      it: 'Quindi, Results On Days. Scelgo tre giorni già elaborati e confronto. La versione uno punto due ora dice perché una chiamata non ha una causa radio: RSRP non disponibile, o nessuna regola radio soddisfatta… ed ecco ogni chiamata cambiata, con le sue evidenze.',
      pt: 'Então, Results On Days. Escolho três dias já processados e comparo. A versão um ponto dois agora diz porque uma chamada não tem causa de rádio: RSRP não disponível, ou nenhuma regra de rádio cumprida… e aqui está cada chamada que mudou, com a sua evidência.',
    }, do: async (r) => {
      await r.click('[data-rlogic-tab="results"]');
      await wait(600);
      const field = 'select[data-rlogic-compare-days] + .multiselect-shell';
      await r.click(`${field} .multiselect-trigger`);
      await r.click(`${field} .multiselect-option`, '2026-08-18');
      await r.click(`${field} .multiselect-option`, '2026-08-17');
      await r.key('Escape');
      await r.click('[data-rlogic-compare]');
      await untilDone('[data-rlogic-compare-result]')(r);
      await bring('[data-rlogic-compare-result]', 200)(r);
      await r.hover('[data-rlogic-compare-result] .rlogic-summary .is-changed');
      await r.scroll(300);
      await r.hover('[data-rlogic-compare-result] table tbody tr');
      await r.scroll(500);
    } },
    { say: {
      en: "And Access decides who may see the logic and who may edit it. Here, User C edits it and User D only views it... Since editing runs code on the server, give it only to people you trust.",
      es: 'Y Access decide quién puede ver la lógica y quién puede editarla. Aquí, User C la edita y User D solo la ve… Como editar ejecuta código en el servidor, dalo solo a gente de confianza.',
      fr: "Et Access décide qui peut voir la logique et qui peut la modifier. Ici, User C la modifie et User D la consulte seulement… Comme modifier exécute du code sur le serveur, ne le donnez qu'à des personnes de confiance.",
      de: 'Und Access legt fest, wer die Logik sehen und wer sie bearbeiten darf. Hier bearbeitet User C sie und User D sieht sie nur… Da Bearbeiten Code auf dem Server ausführt, gib es nur Personen, denen du vertraust.',
      it: "E Access decide chi può vedere la logica e chi può modificarla. Qui User C la modifica e User D la vede soltanto… Visto che modificarla esegue codice sul server, dallo solo a persone di fiducia.",
      pt: 'E o Access decide quem pode ver a lógica e quem a pode editar. Aqui, o User C edita-a e o User D só a vê… Como editar corre código no servidor, dá-o só a pessoas de confiança.',
    }, do: async (r) => {
      await r.evaluate("document.querySelector('#compare').open = false");
      await bring('#settings', 120)(r);
      await r.hover('#settings tbody tr', 'User C');
      await r.hover('#settings tbody tr', 'User D');
      await r.hover('#settings .rlogic-access-add select');
      await wait(800);
    } },

    { section: { title: 'In the calls', text: 'Beside the DT Analyzer RCA and the NetCheck RCA' }, do: async (r) => { await r.goto('/non-qualified-calls'); await wait(1500); } },
    { say: {
      en: "Back in Non-Qualified Calls, the RadioLogs RCA has its own filters. Let me keep the calls whose logs point to coverage... and open one.",
      es: 'De vuelta en Non-Qualified Calls, el RadioLogs RCA tiene sus propios filtros. Me quedo con las llamadas cuyos logs apuntan a cobertura… y abro una.',
      fr: "De retour dans Non-Qualified Calls, le RadioLogs RCA a ses propres filtres. Je garde les appels dont les logs pointent vers la couverture… et j'en ouvre un.",
      de: 'Zurück in Non-Qualified Calls hat die RadioLogs RCA eigene Filter. Ich behalte die Anrufe, deren Logs auf Abdeckung hindeuten… und öffne einen.',
      it: 'Tornando a Non-Qualified Calls, il RadioLogs RCA ha i suoi filtri. Tengo le chiamate i cui log indicano la copertura… e ne apro una.',
      pt: 'De volta a Non-Qualified Calls, o RadioLogs RCA tem os seus próprios filtros. Fico com as chamadas cujos logs apontam para cobertura… e abro uma.',
    }, do: async (r) => {
      await r.evaluate("document.querySelector('#nq-view-switch a[href=\"#section-filters\"]').click()");
      await wait(1500);
      await r.evaluate(`(() => { const field = document.querySelector('select[data-nq-filter="field:rca_suggested_category"]').closest('label');
        window.scrollTo(0, field.getBoundingClientRect().top + scrollY - 380); })()`);
      await wait(800);
      // (Its values come once the calls are loaded; the list follows once the filter shows as chosen.)
      for (let tries = 0; tries < 60 && !(await r.evaluate("[...document.querySelectorAll('select[data-nq-filter=\"field:rca_suggested_category\"] option')].some((option) => option.value === 'Coverage')")); tries += 1) await wait(1000);
      const field = 'select[data-nq-filter="field:rca_suggested_category"] + .multiselect-shell';
      await r.click(`${field} .multiselect-trigger`);
      await r.click(`${field} .multiselect-option`, 'Coverage');
      await r.key('Escape');
      await r.settle();
      for (let tries = 0; tries < 30 && !(await r.evaluate("document.body.innerText.includes('RadioLogs RCA Suggested Category')")); tries += 1) await wait(1000);
      await r.evaluate("document.querySelector('#nq-view-switch a[href=\"#section-nq-calls\"]').click()");
      await wait(1500);
      await r.settle();
      await wait(1500);
      await r.click('#nq-rows tr td.nq-stacked');
      await r.settle();
      await r.click('#nq-drawer-tabs [data-nq-tab="rca"]');
      await r.settle();
      await r.evaluate(`(() => { const d = document.querySelector('#nq-drawer'); const t = document.querySelector('#nq-drawer-tabs');
        d.scrollTo({ top: t.getBoundingClientRect().top - d.getBoundingClientRect().top + d.scrollTop - 70, behavior: 'smooth' }); })()`);
      await wait(900);
    } },
    { say: {
      en: "Here are the three sources side by side: the DT Analyzer RCA, the NetCheck RCA... and the RadioLogs RCA, with its category and cause. When they agree, the recommendation is confident, and one click makes it the final decision.",
      es: 'Aquí están las tres fuentes una al lado de la otra: el DT Analyzer RCA, el NetCheck RCA… y el RadioLogs RCA, con su categoría y su causa. Cuando coinciden, la recomendación tiene confianza alta, y un clic la convierte en la decisión final.',
      fr: "Voici les trois sources côte à côte : le DT Analyzer RCA, le NetCheck RCA… et le RadioLogs RCA, avec sa catégorie et sa cause. Quand elles concordent, la recommandation est sûre, et un clic en fait la décision finale.",
      de: 'Hier sind die drei Quellen nebeneinander: die DT Analyzer RCA, die NetCheck RCA… und die RadioLogs RCA mit ihrer Kategorie und Ursache. Wenn sie übereinstimmen, ist die Empfehlung sicher, und ein Klick macht sie zur endgültigen Entscheidung.',
      it: "Ecco le tre fonti una accanto all'altra: il DT Analyzer RCA, il NetCheck RCA… e il RadioLogs RCA, con la sua categoria e la sua causa. Quando concordano, la raccomandazione è sicura, e un clic la rende la decisione finale.",
      pt: 'Aqui estão as três fontes lado a lado: o DT Analyzer RCA, o NetCheck RCA… e o RadioLogs RCA, com a sua categoria e causa. Quando concordam, a recomendação é confiante, e um clique torna-a a decisão final.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#nq-drawer .nq-source-card.is-dta'); await r.hover('#nq-drawer .nq-source-card.is-netcheck'); await r.hover('#nq-drawer .nq-source-card.is-script'); await r.hover('#nq-drawer .nq-source-card.is-script .nq-use-final'); } },
    { say: {
      en: "And its evidence: the radio each side measured right before the failure... the failed side with a weak signal and low SINR, the other side fine. The DT Analyzer RCA reads that radio too. So that's RadioLogs RCA: the radio logs of every failed call, read for you, day after day.",
      es: 'Y su evidencia: la radio que midió cada lado justo antes del fallo… el lado que falló con señal débil y SINR bajo, el otro lado bien. El DT Analyzer RCA también lee esa radio. Eso es RadioLogs RCA: los logs de radio de cada llamada fallida, leídos por ti, día tras día.',
      fr: "Et ses preuves : la radio que chaque côté a mesurée juste avant l'échec… le côté en échec avec un signal faible et un SINR bas, l'autre côté correct. Le DT Analyzer RCA lit aussi cette radio. Voilà RadioLogs RCA : les logs radio de chaque appel en échec, lus pour vous, jour après jour.",
      de: 'Und seine Belege: der Funk, den jede Seite kurz vor dem Fehler gemessen hat… die gescheiterte Seite mit schwachem Signal und niedrigem SINR, die andere Seite in Ordnung. Auch die DT Analyzer RCA liest diesen Funk. Das ist RadioLogs RCA: die Funk-Logs jedes fehlgeschlagenen Anrufs, für dich gelesen, Tag für Tag.',
      it: "E le sue evidenze: la radio misurata da ciascun lato appena prima del fallimento… il lato fallito con segnale debole e SINR basso, l'altro lato a posto. Anche il DT Analyzer RCA legge quella radio. Questo è RadioLogs RCA: i log radio di ogni chiamata fallita, letti per te, giorno dopo giorno.",
      pt: 'E a sua evidência: o rádio que cada lado mediu mesmo antes da falha… o lado que falhou com sinal fraco e SINR baixo, o outro lado bem. O DT Analyzer RCA também lê esse rádio. Isto é o RadioLogs RCA: os logs de rádio de cada chamada falhada, lidos por ti, dia após dia.',
    }, do: async (r) => {
      await r.click('#nq-drawer .nq-source-card.is-script .nq-evidence-link');
      await r.settle();
      await wait(1500);
      await r.scroll(300);
      await wait(2500);
    } },
  ],
};
