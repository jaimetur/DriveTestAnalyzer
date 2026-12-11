// The demo of Administration (see recorder.js): Super Admin (users and their access, Modules Profiles, Workspace Groups,
// Interface Settings, presentations, databases and backups), Admin (packages, transfers, email delivery, datasets) and
// App Logs. Nothing leaves the demo instance: the transfer, the email and the restore are shown, never run.

// Tags an element found by a script with data-demo="<name>", so the pointer can glide to it.
const mark = (r, find, name) => r.evaluate(`(() => {
  document.querySelectorAll('[data-demo="${name}"]').forEach((el) => el.removeAttribute('data-demo'));
  const el = (${find});
  if (el) el.setAttribute('data-demo', '${name}');
  return !!el;
})()`);
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
// Scrolls an element into the middle of the screen and waits until the scroll has ended, so the pointer lands on it
// (the recorder waits a fixed moment after its own smooth scroll, too short for a long way down the page).
const bring = async (r, selector, text) => {
  const far = await r.evaluate(`(() => {
    const wanted = ${JSON.stringify(String(text || '').toLowerCase())};
    const all = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => { const box = el.getBoundingClientRect(); return box.width > 0 && box.height > 0; });
    const el = wanted ? all.find((item) => (item.innerText || item.value || item.getAttribute('aria-label') || '').toLowerCase().includes(wanted)) : all[0];
    if (!el) return false;
    const box = el.getBoundingClientRect();
    if (box.top > 230 && box.bottom < innerHeight - 60) return false;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return true;
  })()`);
  if (far) await new Promise((resolve) => setTimeout(resolve, 1500));
};
const tap = async (r, selector, text) => { await bring(r, selector, text); await r.click(selector, text); };
const point = async (r, selector, text) => { await bring(r, selector, text); await r.hover(selector, text); };
// Brings a section of the page under the floating section bar, as its link in that bar does.
const section = (r, id) => r.evaluate(`(() => { const el = document.querySelector('${id}'); if (!el) return false;
  window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 230); return true; })()`);
// Chooses an option of a select through the list the tool opens below it (opened again if a click did not open it).
const choose = async (r, selector, option) => {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await tap(r, selector);
    await wait(700);
    if (await r.evaluate("[...document.querySelectorAll('.native-select-option')].some((item) => item.getBoundingClientRect().height > 0)")) break;
  }
  await mark(r, `(() => { const items = [...document.querySelectorAll('.native-select-option')].filter((item) => item.getBoundingClientRect().height > 0);
    return items.find((item) => item.innerText.trim() === ${JSON.stringify(option)}) || items.find((item) => item.innerText.includes(${JSON.stringify(option)})); })()`, 'choice');
  await r.click('[data-demo="choice"]');
  await wait(400);
};
// The card of a Modules Profile or Workspace Group by its name.
const card = (container, name) => `[...document.querySelectorAll('${container} .access-card-name')].find((input) => input.value === '${name}')?.closest('.access-card')`;
const PROFILE = 'Field Team';
const GROUP = 'Field Workspaces';

module.exports = {
  id: 'administration',
  title: 'Administration',
  order: 13,
  accent: '#B84343',
  start: '/super-admin',
  cover: { kicker: 'Module demo', text: 'Users and their access, the look of the tool, backups, transfers and every action on record.' },
  steps: [
    { say: {
      en: "Hi! In this demo I'll show you how the tool is run. Super Admin is where I manage who can use it and what they see... plus the tabs of the modules, and the databases with their backups. Then we'll take a quick look at Admin and App Logs.",
      es: '¡Hola! En esta demo te enseño cómo se administra la herramienta. Super Admin es donde gestiono quién puede usarla y qué ve… además de las pestañas de los módulos, y las bases de datos con sus copias de seguridad. Después echaremos un vistazo a Admin y App Logs.',
      fr: "Bonjour ! Dans cette démo, je vous montre comment on administre l'outil. Super Admin, c'est là que je gère qui peut l'utiliser et ce qu'il voit… plus les onglets des modules, et les bases de données avec leurs sauvegardes. Ensuite, un coup d'œil à Admin et App Logs.",
      de: 'Hallo! In dieser Demo zeige ich dir, wie das Tool verwaltet wird. In Super Admin lege ich fest, wer es nutzen darf und was er sieht… dazu die Tabs der Module und die Datenbanken mit ihren Backups. Danach schauen wir kurz in Admin und App Logs.',
      it: "Ciao! In questa demo ti mostro come si amministra lo strumento. Super Admin è dove gestisco chi può usarlo e cosa vede… più le schede dei moduli, e i database con i loro backup. Poi daremo un'occhiata ad Admin e App Logs.",
      pt: 'Olá! Nesta demo mostro-te como se administra a ferramenta. O Super Admin é onde gero quem a pode usar e o que vê… além dos separadores dos módulos, e das bases de dados com as suas cópias de segurança. Depois espreitamos o Admin e o App Logs.',
    }, do: async (r) => { await point(r, '.section-bar a[href="#section-users"]'); await point(r, '.section-bar a[href="#section-database-management"]'); } },

    { section: { title: 'Users', text: 'Every account, changed in place' },
      do: async (r) => { await section(r, '#users'); } },
    { say: {
      en: "Every account has one row. Its role says what it can do, its Modules Profile which modules it sees, and its workspaces which data it opens. And every change here is saved the moment I make it. New people can also ask for access from the login page... they wait, inactive, until a super-admin approves them.",
      es: 'Cada cuenta tiene una fila. Su rol dice qué puede hacer, su Modules Profile qué módulos ve, y sus espacios de trabajo qué datos abre. Y cada cambio aquí se guarda en el momento en que lo hago. Las personas nuevas también pueden pedir acceso desde la página de inicio de sesión… y esperan, inactivas, hasta que un super-admin las aprueba.',
      fr: "Chaque compte a sa ligne. Son rôle dit ce qu'il peut faire, son Modules Profile quels modules il voit, et ses espaces de travail quelles données il ouvre. Et chaque changement ici est enregistré à l'instant. Les nouveaux peuvent aussi demander un accès depuis la page de connexion… ils attendent, inactifs, qu'un super-admin les approuve.",
      de: 'Jedes Konto hat eine Zeile. Die Rolle sagt, was es tun darf, das Modules Profile, welche Module es sieht, und die Workspaces, welche Daten es öffnet. Jede Änderung hier wird sofort gespeichert. Neue Leute können auch auf der Anmeldeseite Zugang anfragen… sie warten inaktiv, bis ein Super-Admin sie freigibt.',
      it: "Ogni account ha una riga. Il ruolo dice cosa può fare, il Modules Profile quali moduli vede, e i workspace quali dati apre. E ogni modifica qui si salva nel momento stesso in cui la faccio. Le persone nuove possono anche chiedere l'accesso dalla pagina di login… e restano inattive finché un super-admin non le approva.",
      pt: 'Cada conta tem uma linha. O papel diz o que pode fazer, o Modules Profile que módulos vê, e os workspaces que dados abre. E cada alteração aqui fica guardada no momento em que a faço. As pessoas novas também podem pedir acesso na página de início de sessão… e ficam inativas até um super-admin as aprovar.',
    }, do: async (r) => {
      await point(r, '#users select.user-role-select');
      await point(r, '#users select.user-profile-select');
      await point(r, '#users .users-sort-button[data-users-sort="workspaces"]');
    } },
    { say: {
      en: "The filters above find anyone in seconds. Let me show only the admins... and back to everyone. Clicking a column title sorts by it, for example by the last sign-in.",
      es: 'Los filtros de arriba encuentran a cualquiera en segundos. Voy a mostrar solo los admins… y vuelta a todos. Al pulsar el título de una columna se ordena por ella, por ejemplo por el último inicio de sesión.',
      fr: "Les filtres du haut trouvent n'importe qui en quelques secondes. J'affiche seulement les admins… et je reviens à tout le monde. Un clic sur le titre d'une colonne trie par celle-ci, par exemple par la dernière connexion.",
      de: 'Die Filter oben finden jeden in Sekunden. Ich zeige nur die Admins… und wieder alle. Ein Klick auf einen Spaltentitel sortiert danach, zum Beispiel nach der letzten Anmeldung.',
      it: "I filtri in alto trovano chiunque in pochi secondi. Mostro solo gli admin… e torno a tutti. Cliccando il titolo di una colonna si ordina per quella, per esempio per l'ultimo accesso.",
      pt: 'Os filtros de cima encontram qualquer pessoa em segundos. Mostro só os admins… e volto a todos. Clicar no título de uma coluna ordena por ela, por exemplo pelo último início de sessão.',
    }, do: async (r) => {
      await choose(r, '#users select[data-users-filter="role"]', 'admin');
      await wait(900);
      await choose(r, '#users select[data-users-filter="role"]', 'All roles');
      await tap(r, '#users .users-sort-button[data-users-sort="last-login"]');
      await wait(700);
    } },
    { say: {
      en: "Now a new colleague joins the team. New user... first name, last name, username and email. I make them a user-editor with the Reporting profile, and open them the demo workspace.",
      es: 'Ahora se une un compañero nuevo al equipo. New user… nombre, apellido, nombre de usuario y correo. Le doy el rol user-editor con el perfil Reporting, y le abro el espacio de trabajo de la demo.',
      fr: "Maintenant, un nouveau collègue rejoint l'équipe. New user… prénom, nom, identifiant et e-mail. Je lui donne le rôle user-editor avec le profil Reporting, et je lui ouvre l'espace de travail de la démo.",
      de: 'Jetzt kommt ein neuer Kollege ins Team. New user… Vorname, Nachname, Benutzername und E-Mail. Ich mache ihn zum user-editor mit dem Profil Reporting und öffne ihm den Demo-Workspace.',
      it: 'Ora entra un nuovo collega nel team. New user… nome, cognome, username ed email. Gli do il ruolo user-editor con il profilo Reporting, e gli apro il workspace della demo.',
      pt: 'Agora entra um colega novo na equipa. New user… nome, apelido, utilizador e email. Dou-lhe o papel user-editor com o perfil Reporting, e abro-lhe o workspace da demo.',
    }, do: async (r) => {
      await tap(r, '#users button.create-dialog-open');
      await r.waitFor('.create-dialog-panel input[name="first_name"]');
      await r.type('.create-dialog-panel input[name="first_name"]', 'User');
      await r.type('.create-dialog-panel input[name="last_name"]', 'T');
      await r.type('.create-dialog-panel input[name="username"]', 'EUSER20');
      await r.evaluate("(() => { const email = document.querySelector('.create-dialog-panel input[name=\"email\"]'); email.value = ''; email.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
      await r.type('.create-dialog-panel input[name="email"]', 'user.t@example.com');
      await r.type('.create-dialog-panel input[name="password"]', 'Demo-pass-20');
      await choose(r, '.create-dialog-panel select[name="role"]', 'user-editor');
      await choose(r, '.create-dialog-panel select[name="modules_profile_id"]', 'Reporting');
      await tap(r, '.create-dialog-panel details summary');
      await wait(500);
      // The list of the picker opens over the page, outside the dialog: the workspace is found by its box.
      await mark(r, "[...document.querySelectorAll('input[name=\"workspace_ids\"]')].map((input) => input.closest('label')).find((label) => label && label.getBoundingClientRect().height > 0)", 'workspace');
      // A real click on that list, outside the dialog, would close the dialog: the pointer goes there and the box is ticked.
      await point(r, '[data-demo="workspace"]');
      await r.evaluate("(() => { const box = document.querySelector('[data-demo=\"workspace\"] input'); if (box && !box.checked) box.click(); return true; })()");
      await wait(500);
      await r.evaluate("document.querySelectorAll('.create-dialog-panel details').forEach((details) => { details.open = false; }); true");
    } },
    { say: {
      en: "Create user... and there they are. To change several people at once, I tick them, and a bar appears to change their profile, groups, role or status together.",
      es: 'Create user… y ahí está. Para cambiar a varias personas a la vez, las marco, y aparece una barra para cambiar juntos su perfil, grupos, rol o estado.',
      fr: "Create user… et le voilà. Pour modifier plusieurs personnes à la fois, je les coche, et une barre apparaît pour changer ensemble leur profil, leurs groupes, leur rôle ou leur statut.",
      de: 'Create user… und da ist er. Um mehrere Personen auf einmal zu ändern, hake ich sie an, und eine Leiste erscheint, um Profil, Gruppen, Rolle oder Status gemeinsam zu ändern.',
      it: 'Create user… ed eccolo. Per cambiare più persone insieme, le spunto, e compare una barra per cambiarne insieme profilo, gruppi, ruolo o stato.',
      pt: 'Create user… e aí está. Para mudar várias pessoas de uma vez, marco-as, e aparece uma barra para mudar juntos o perfil, os grupos, o papel ou o estado.',
    }, do: async (r) => {
      await tap(r, '.create-dialog-panel button[type="submit"]');
      await wait(1500);
      await r.settle();
      // Recorded again on the same instance, the user exists already: the dialog that says so is closed.
      await r.evaluate("(() => { const cancel = [...document.querySelectorAll('.create-dialog-panel button')].find((button) => /^Cancel$/.test(button.innerText.trim()) && button.getBoundingClientRect().height > 0); if (cancel) cancel.click(); return true; })()");
      await section(r, '#users');
      await r.type('#users input[data-users-filter-text]', 'User');
      await wait(700);
      await tap(r, '#users input[data-user-select]');
      await r.evaluate("(() => { const boxes = [...document.querySelectorAll('#users input[data-user-select]')].filter((box) => box.getBoundingClientRect().height > 0); return true; })()");
      await mark(r, "[...document.querySelectorAll('#users input[data-user-select]')].filter((box) => box.getBoundingClientRect().height > 0)[1]", 'second');
      await tap(r, '[data-demo="second"]');
      await wait(1500);
      await tap(r, '#users input[data-user-select]');
      await tap(r, '[data-demo="second"]');
      await r.evaluate("(() => { const search = document.querySelector('#users input[data-users-filter-text]'); search.value = ''; search.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
    } },

    { section: { title: 'Modules Profiles', text: 'Which modules each team sees' },
      do: async (r) => { await section(r, '#modules-profiles'); } },
    { say: {
      en: "A Modules Profile is a set of modules for a kind of user. Every card is one profile, with its modules as chips, and the users who have it. Let me create one for the field team.",
      es: 'Un Modules Profile es un conjunto de módulos para un tipo de usuario. Cada tarjeta es un perfil, con sus módulos como etiquetas, y los usuarios que lo tienen. Voy a crear uno para el equipo de campo.',
      fr: "Un Modules Profile est un ensemble de modules pour un type d'utilisateur. Chaque carte est un profil, avec ses modules en puces, et les utilisateurs qui l'ont. J'en crée un pour l'équipe terrain.",
      de: 'Ein Modules Profile ist eine Auswahl von Modulen für eine Art von Nutzer. Jede Karte ist ein Profil, mit seinen Modulen als Chips und den Nutzern, die es haben. Ich lege eins für das Außendienst-Team an.',
      it: 'Un Modules Profile è un insieme di moduli per un tipo di utente. Ogni scheda è un profilo, con i suoi moduli come etichette, e gli utenti che lo hanno. Ne creo uno per il team sul campo.',
      pt: 'Um Modules Profile é um conjunto de módulos para um tipo de utilizador. Cada cartão é um perfil, com os módulos como etiquetas, e os utilizadores que o têm. Vou criar um para a equipa de terreno.',
    }, do: async (r) => {
      await point(r, '#modules-profiles .access-card .access-chip');
      await tap(r, '#modules-profiles button.create-dialog-open');
      await r.waitFor('.create-dialog-panel input[name="name"]');
      await r.type('.create-dialog-panel input[name="name"]', PROFILE);
      await r.type('.create-dialog-panel input[name="description"]', 'Drive test engineers in the field.');
      await tap(r, '.create-dialog-panel button.create-dialog-submit');
      await wait(1200);
      await r.settle();
      await r.evaluate("(() => { const cancel = [...document.querySelectorAll('.create-dialog-panel button')].find((button) => /^Cancel$/.test(button.innerText.trim()) && button.getBoundingClientRect().height > 0); if (cancel) cancel.click(); return true; })()");
    } },
    { say: {
      en: "It starts empty. One click on a chip adds a module... the workspace, the non-qualified calls, Reporting and Ticket Center. Everyone with this profile sees the change straight away.",
      es: 'Empieza vacío. Un clic en una etiqueta añade un módulo… el espacio de trabajo, las llamadas no cualificadas, Reporting y Ticket Center. Todos los que tienen este perfil ven el cambio al instante.',
      fr: "Il démarre vide. Un clic sur une puce ajoute un module… l'espace de travail, les appels non qualifiés, Reporting et Ticket Center. Tous ceux qui ont ce profil voient le changement tout de suite.",
      de: 'Es startet leer. Ein Klick auf einen Chip fügt ein Modul hinzu… den Workspace, die nicht qualifizierten Anrufe, Reporting und Ticket Center. Alle mit diesem Profil sehen die Änderung sofort.',
      it: "Parte vuoto. Un clic su un'etichetta aggiunge un modulo… il workspace, le chiamate non qualificate, Reporting e Ticket Center. Chi ha questo profilo vede subito la modifica.",
      pt: 'Começa vazio. Um clique numa etiqueta junta um módulo… o workspace, as chamadas não qualificadas, o Reporting e o Ticket Center. Todos os que têm este perfil veem a mudança logo.',
    }, do: async (r) => {
      await mark(r, card('#modules-profiles', PROFILE), 'profile');
      for (const module of ['Workspace', 'Non-Qualified Calls', 'Reporting', 'Ticket Center']) {
        await tap(r, '[data-demo="profile"] .access-chip', module);
        await wait(500);
      }
    } },

    { section: { title: 'Workspace Groups', text: 'Which data each team opens' },
      do: async (r) => { await section(r, '#workspace-groups'); } },
    { say: {
      en: "Workspace Groups work the same way, but for data. A group opens its workspaces to all its members. I'll create one... and add the demo workspace to it with a click.",
      es: 'Los Workspace Groups funcionan igual, pero para los datos. Un grupo abre sus espacios de trabajo a todos sus miembros. Creo uno… y le añado el espacio de trabajo de la demo con un clic.',
      fr: "Les Workspace Groups fonctionnent pareil, mais pour les données. Un groupe ouvre ses espaces de travail à tous ses membres. J'en crée un… et j'y ajoute l'espace de travail de la démo d'un clic.",
      de: 'Workspace Groups funktionieren genauso, aber für Daten. Eine Gruppe öffnet ihre Workspaces für alle Mitglieder. Ich lege eine an… und füge den Demo-Workspace mit einem Klick hinzu.',
      it: 'I Workspace Groups funzionano allo stesso modo, ma per i dati. Un gruppo apre i suoi workspace a tutti i membri. Ne creo uno… e ci aggiungo il workspace della demo con un clic.',
      pt: 'Os Workspace Groups funcionam da mesma forma, mas para os dados. Um grupo abre os seus workspaces a todos os membros. Crio um… e junto-lhe o workspace da demo com um clique.',
    }, do: async (r) => {
      await tap(r, '#workspace-groups button.create-dialog-open');
      await r.waitFor('.create-dialog-panel input[name="name"]');
      await r.type('.create-dialog-panel input[name="name"]', GROUP);
      await r.type('.create-dialog-panel input[name="description"]', 'The workspaces of the field team.');
      await tap(r, '.create-dialog-panel button.create-dialog-submit');
      await wait(1200);
      await r.settle();
      await r.evaluate("(() => { const cancel = [...document.querySelectorAll('.create-dialog-panel button')].find((button) => /^Cancel$/.test(button.innerText.trim()) && button.getBoundingClientRect().height > 0); if (cancel) cancel.click(); return true; })()");
      await mark(r, card('#workspace-groups', GROUP), 'group');
      await tap(r, '[data-demo="group"] .access-chip');
      await wait(600);
    } },
    { say: {
      en: "Access only ever adds up: a person opens the workspaces of all their groups, plus any given to them on their own. So nobody loses access by mistake.",
      es: 'El acceso solo se suma: una persona abre los espacios de trabajo de todos sus grupos, más los que se le den a título individual. Así nadie pierde acceso por error.',
      fr: "L'accès ne fait que s'additionner : une personne ouvre les espaces de travail de tous ses groupes, plus ceux qu'on lui donne individuellement. Personne ne perd donc d'accès par erreur.",
      de: 'Zugriff addiert sich nur: Eine Person öffnet die Workspaces all ihrer Gruppen plus die, die ihr einzeln gegeben werden. So verliert niemand aus Versehen den Zugriff.',
      it: "L'accesso si somma soltanto: una persona apre i workspace di tutti i suoi gruppi, più quelli dati a lei personalmente. Così nessuno perde l'accesso per errore.",
      pt: 'O acesso só se soma: uma pessoa abre os workspaces de todos os seus grupos, mais os que lhe forem dados individualmente. Assim ninguém perde acesso por engano.',
    }, do: async (r) => { await point(r, '[data-demo="group"]'); await r.scroll(200); } },

    { section: { title: 'Interface Settings', text: 'The tabs of the tool, your way' },
      do: async (r) => { await section(r, '#interface-settings'); } },
    { say: {
      en: "Interface Settings decide how the main tabs look for everyone: their order, title, short title for narrow screens, icon and colour... and a small label in their corner, like NEW or BETA. The preview on the right shows each tab as it will look.",
      es: 'Interface Settings decide cómo se ven las pestañas principales para todos: su orden, título, título corto para pantallas estrechas, icono y color… y una pequeña etiqueta en la esquina, como NEW o BETA. La vista previa de la derecha muestra cada pestaña tal como se verá.',
      fr: "Interface Settings décide de l'aspect des onglets principaux pour tous : leur ordre, leur titre, un titre court pour les écrans étroits, l'icône et la couleur… et une petite étiquette dans le coin, comme NEW ou BETA. L'aperçu à droite montre chaque onglet tel qu'il apparaîtra.",
      de: 'Interface Settings legen fest, wie die Haupt-Tabs für alle aussehen: Reihenfolge, Titel, Kurztitel für schmale Bildschirme, Icon und Farbe… und ein kleines Label in der Ecke, etwa NEW oder BETA. Die Vorschau rechts zeigt jeden Tab so, wie er aussehen wird.',
      it: "Interface Settings decide come appaiono a tutti le schede principali: ordine, titolo, titolo breve per gli schermi stretti, icona e colore… e una piccola etichetta nell'angolo, come NEW o BETA. L'anteprima a destra mostra ogni scheda come apparirà.",
      pt: 'O Interface Settings decide como os separadores principais aparecem para todos: ordem, título, título curto para ecrãs estreitos, ícone e cor… e uma pequena etiqueta no canto, como NEW ou BETA. A pré-visualização à direita mostra cada separador como vai ficar.',
    }, do: async (r) => {
      await point(r, '#interface-settings .module-labels-move');
      await point(r, '#interface-settings input.module-labels-title');
      await point(r, '#interface-settings select.module-labels-tab-icon');
      await r.scroll(300);
      await point(r, '#interface-settings input.module-labels-text');
    } },

    { section: { title: 'Presentations and AI', text: 'The Help decks, the videos and the comment writers' },
      do: async (r) => { await section(r, '#presentations'); } },
    { say: {
      en: "Presentations chooses which workspaces feed the figures of the Help presentations, and shows the demo videos like this one. Just below, AI Comment Writers sets up the writers that turn the figures of a chart into comments.",
      es: 'Presentations elige qué espacios de trabajo alimentan las cifras de las presentaciones de la Ayuda, y muestra los vídeos de demostración como este. Justo debajo, AI Comment Writers configura los redactores que convierten las cifras de un gráfico en comentarios.',
      fr: "Presentations choisit les espaces de travail qui alimentent les chiffres des présentations de l'Aide, et montre les vidéos de démonstration comme celle-ci. Juste en dessous, AI Comment Writers configure les rédacteurs qui transforment les chiffres d'un graphique en commentaires.",
      de: 'Presentations wählt, welche Workspaces die Zahlen der Help-Präsentationen liefern, und zeigt die Demo-Videos wie dieses. Direkt darunter richtet AI Comment Writers die Schreiber ein, die aus den Zahlen eines Diagramms Kommentare machen.',
      it: "Presentations sceglie quali workspace alimentano i numeri delle presentazioni dell'Help, e mostra i video demo come questo. Subito sotto, AI Comment Writers configura chi trasforma i numeri di un grafico in commenti.",
      pt: 'O Presentations escolhe que workspaces alimentam os números das apresentações da Ajuda, e mostra os vídeos de demonstração como este. Logo abaixo, o AI Comment Writers configura quem transforma os números de um gráfico em comentários.',
    }, do: async (r) => {
      await r.scroll(250);
      await wait(800);
      await section(r, '#comment-writers');
      await wait(600);
      await r.scroll(250);
    } },

    { section: { title: 'Database Management', text: 'Backups on a schedule, and every table' },
      do: async (r) => { await mark(r, "document.querySelector('.database-backup-now')?.closest('details, section')", 'database'); await section(r, '[data-demo="database"]'); } },
    { say: {
      en: "Backup Protection keeps the data safe. I choose what goes into a backup, and the folder on the server... and Backup Now makes one straight away, in the background.",
      es: 'Backup Protection mantiene los datos a salvo. Elijo qué entra en una copia de seguridad y la carpeta del servidor… y Backup Now hace una en el acto, en segundo plano.',
      fr: "Backup Protection garde les données en sécurité. Je choisis ce qui entre dans une sauvegarde, et le dossier sur le serveur… et Backup Now en fait une tout de suite, en arrière-plan.",
      de: 'Backup Protection hält die Daten sicher. Ich wähle, was ins Backup kommt, und den Ordner auf dem Server… und Backup Now erstellt sofort eins, im Hintergrund.',
      it: 'Backup Protection tiene i dati al sicuro. Scelgo cosa va nel backup, e la cartella sul server… e Backup Now ne fa uno subito, in background.',
      pt: 'O Backup Protection mantém os dados seguros. Escolho o que entra numa cópia de segurança e a pasta no servidor… e o Backup Now faz uma de imediato, em segundo plano.',
    }, do: async (r) => {
      await tap(r, 'label.database-backup-components .multiselect-trigger');
      await wait(1500);
      await r.key('Escape');
      await r.evaluate('document.body.click(); true');
      await point(r, '.database-backup-path input');
      await point(r, '.database-backup-now');
    } },
    { say: {
      en: "Restore reads a backup, and lets me bring back only the parts and workspaces I choose. And with recurring backups, light ones run every few hours, with a full one every week, kept for the days, weeks and months I set.",
      es: 'Restore lee una copia, y me deja recuperar solo las partes y los espacios de trabajo que elija. Y con las copias periódicas, cada pocas horas se hace una ligera, con una completa cada semana, guardadas los días, semanas y meses que indique.',
      fr: "Restore lit une sauvegarde, et me laisse ne restaurer que les parties et les espaces de travail que je choisis. Et avec les sauvegardes récurrentes, des légères tournent toutes les quelques heures, avec une complète chaque semaine, gardées les jours, semaines et mois que je fixe.",
      de: 'Restore liest ein Backup und stellt nur die Teile und Workspaces wieder her, die ich wähle. Und mit wiederkehrenden Backups laufen alle paar Stunden leichte, jede Woche ein volles, aufbewahrt für die Tage, Wochen und Monate, die ich festlege.',
      it: 'Restore legge un backup, e mi fa ripristinare solo le parti e i workspace che scelgo. E con i backup ricorrenti, ogni poche ore ne parte uno leggero, con uno completo ogni settimana, conservati per i giorni, le settimane e i mesi che imposto.',
      pt: 'O Restore lê uma cópia, e deixa-me recuperar só as partes e os workspaces que escolher. E com as cópias periódicas, de poucas em poucas horas corre uma leve, com uma completa todas as semanas, guardadas os dias, semanas e meses que definir.',
    }, do: async (r) => {
      await point(r, '.database-backup-restore');
      await tap(r, 'label.backup-schedule-switch');
      await wait(1200);
      await r.scroll(350);
      await wait(1500);
      await tap(r, 'label.backup-schedule-switch');
      await wait(600);
    } },
    { say: {
      en: "The Database Viewer opens any table, a hundred rows at a time, with filters like in Excel. Here are the tickets, for example. I can fix a single row here if I need to, but labels and maps are changed in Workspace Config, so everything stays consistent.",
      es: 'El Database Viewer abre cualquier tabla, de cien en cien filas, con filtros como en Excel. Aquí están los tickets, por ejemplo. Aquí puedo corregir una fila suelta si hace falta, pero las etiquetas y los mapeos se cambian en Workspace Config, para que todo siga coherente.',
      fr: "Le Database Viewer ouvre n'importe quelle table, cent lignes à la fois, avec des filtres comme dans Excel. Voici les tickets, par exemple. Je peux corriger une ligne ici si besoin, mais les libellés et les correspondances se changent dans Workspace Config, pour que tout reste cohérent.",
      de: 'Der Database Viewer öffnet jede Tabelle, hundert Zeilen auf einmal, mit Filtern wie in Excel. Hier zum Beispiel die Tickets. Hier kann ich bei Bedarf eine einzelne Zeile korrigieren, aber Labels und Zuordnungen ändert man in Workspace Config, damit alles stimmig bleibt.',
      it: 'Il Database Viewer apre qualsiasi tabella, cento righe alla volta, con filtri come in Excel. Ecco i ticket, per esempio. Qui posso correggere una singola riga se serve, ma etichette e mappature si cambiano in Workspace Config, così tutto resta coerente.',
      pt: 'O Database Viewer abre qualquer tabela, cem linhas de cada vez, com filtros como no Excel. Aqui estão os tickets, por exemplo. Posso corrigir uma linha aqui se for preciso, mas as etiquetas e os mapeamentos mudam-se no Workspace Config, para tudo ficar coerente.',
    }, do: async (r) => {
      await tap(r, '.database-table-picker-trigger');
      await wait(500);
      await r.type('.database-table-picker-search', 'Tick');
      await tap(r, '.database-table-picker-item[data-value="tickets"]');
      for (let i = 0; i < 30; i += 1) {
        await wait(500);
        if (await r.evaluate("document.querySelectorAll('.database-table-picker-trigger ~ * tr, [class*=database] tbody tr').length > 1")) break;
      }
      await wait(800);
      await r.scroll(400);
    } },

    { section: { title: 'Admin', text: 'Packages, transfers, email and datasets' },
      do: async (r) => { await r.goto('/admin'); await r.evaluate('window.scrollTo(0, 380); true'); } },
    { say: {
      en: "Admin moves content between workspaces and servers. I pick what to export, from the application settings to whole workspaces, and download it as a ZIP. Another server imports it, with a preview of what each package changes.",
      es: 'Admin mueve contenido entre espacios de trabajo y servidores. Elijo qué exportar, desde los ajustes de la aplicación hasta espacios de trabajo completos, y lo descargo como ZIP. Otro servidor lo importa, con una vista previa de lo que cambia cada paquete.',
      fr: "Admin déplace du contenu entre espaces de travail et serveurs. Je choisis quoi exporter, des réglages de l'application jusqu'à des espaces de travail entiers, et je le télécharge en ZIP. Un autre serveur l'importe, avec un aperçu de ce que change chaque paquet.",
      de: 'Admin verschiebt Inhalte zwischen Workspaces und Servern. Ich wähle, was exportiert wird, von den Einstellungen der Anwendung bis zu ganzen Workspaces, und lade es als ZIP herunter. Ein anderer Server importiert es, mit einer Vorschau dessen, was jedes Paket ändert.',
      it: "Admin sposta contenuti tra workspace e server. Scelgo cosa esportare, dalle impostazioni dell'applicazione a workspace interi, e lo scarico come ZIP. Un altro server lo importa, con un'anteprima di cosa cambia ogni pacchetto.",
      pt: 'O Admin move conteúdo entre workspaces e servidores. Escolho o que exportar, das definições da aplicação a workspaces inteiros, e descarrego-o como ZIP. Outro servidor importa-o, com uma pré-visualização do que cada pacote muda.',
    }, do: async (r) => {
      await tap(r, '.multiselect-trigger', 'Application Config');
      await wait(1800);
      await r.key('Escape');
      await r.evaluate('document.body.click(); true');
      await point(r, 'button', 'Export ZIP');
    } },
    { say: {
      en: "Or I can send it straight to another server. The super-admin over there approves it first... In the demo I'll just cancel. Below, Email Delivery sets up the mail server for the reports and notifications.",
      es: 'O puedo enviarlo directamente a otro servidor. El super-admin de allí lo aprueba primero… En la demo, simplemente cancelo. Debajo, Email Delivery configura el servidor de correo para los informes y avisos.',
      fr: "Ou je peux l'envoyer directement à un autre serveur. Le super-admin de là-bas l'approuve d'abord… Dans la démo, j'annule simplement. En dessous, Email Delivery configure le serveur de messagerie pour les rapports et les notifications.",
      de: 'Oder ich schicke es direkt an einen anderen Server. Der Super-Admin dort genehmigt es zuerst… In der Demo breche ich einfach ab. Darunter richtet Email Delivery den Mailserver für Berichte und Benachrichtigungen ein.',
      it: "Oppure posso inviarlo direttamente a un altro server. Il super-admin di là lo approva prima… Nella demo annullo e basta. Sotto, Email Delivery configura il server di posta per i report e le notifiche.",
      pt: 'Ou posso enviá-lo diretamente para outro servidor. O super-admin de lá aprova-o primeiro… Na demo, simplesmente cancelo. Mais abaixo, o Email Delivery configura o servidor de email para os relatórios e notificações.',
    }, do: async (r) => {
      await tap(r, 'button', 'Transfer to other server');
      await wait(1800);
      await tap(r, '[data-server-transfer-cancel]');
      await r.evaluate("(() => { const el = [...document.querySelectorAll('h2')].find((heading) => heading.innerText.trim() === 'Email Delivery'); window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 230); return true; })()");
      await wait(800);
      await r.scroll(300);
    } },

    { section: { title: 'App Logs', text: 'Every action, on record' },
      do: async (r) => { await r.goto('/app-logs'); await r.evaluate('window.scrollTo(0, 420); true'); } },
    { say: {
      en: "And finally, App Logs. App Events records every action of every user, and the work that runs for them... who did it, from where, and exactly what changed. That's what I look at when something needs explaining.",
      es: 'Y por último, App Logs. App Events registra cada acción de cada usuario, y el trabajo que se ejecuta para ellos… quién lo hizo, desde dónde, y qué cambió exactamente. Es lo que miro cuando algo necesita una explicación.',
      fr: "Et pour finir, App Logs. App Events enregistre chaque action de chaque utilisateur, et le travail qui tourne pour eux… qui l'a fait, d'où, et ce qui a changé exactement. C'est là que je regarde quand quelque chose doit être expliqué.",
      de: 'Und zum Schluss App Logs. App Events zeichnet jede Aktion jedes Nutzers auf und die Arbeit, die für ihn läuft… wer es war, von wo, und was sich genau geändert hat. Da schaue ich nach, wenn etwas erklärt werden muss.',
      it: "E infine App Logs. App Events registra ogni azione di ogni utente, e il lavoro che gira per loro… chi l'ha fatto, da dove, e cosa è cambiato esattamente. È lì che guardo quando qualcosa va spiegato.",
      pt: 'E por fim, o App Logs. O App Events regista cada ação de cada utilizador, e o trabalho que corre por eles… quem fez, de onde, e o que mudou exatamente. É aí que olho quando algo precisa de explicação.',
    }, do: async (r) => { await point(r, '.app-logs-refresh-button'); await r.scroll(300); } },
    { say: {
      en: "The filters narrow it down in a second. Say I want every sign-in... I pick the login action, and there they are. The Execution Log, just below, shows the live output of the server.",
      es: 'Los filtros lo acotan en un segundo. Digamos que quiero cada inicio de sesión… elijo la acción login, y ahí están. El Execution Log, justo debajo, muestra la salida en directo del servidor.',
      fr: "Les filtres le réduisent en une seconde. Disons que je veux chaque connexion… je choisis l'action login, et les voilà. L'Execution Log, juste en dessous, montre la sortie en direct du serveur.",
      de: 'Die Filter grenzen es in einer Sekunde ein. Sagen wir, ich will jede Anmeldung… ich wähle die Aktion login, und da sind sie. Das Execution Log direkt darunter zeigt die Live-Ausgabe des Servers.',
      it: "I filtri restringono tutto in un secondo. Diciamo che voglio ogni accesso… scelgo l'azione login, ed eccoli. L'Execution Log, subito sotto, mostra l'output in diretta del server.",
      pt: 'Os filtros reduzem tudo num segundo. Digamos que quero cada início de sessão… escolho a ação login, e aí estão. O Execution Log, logo abaixo, mostra a saída em direto do servidor.',
    }, do: async (r) => {
      await r.scrollTop();
      await r.evaluate('window.scrollTo(0, 420); true');
      await wait(600);
      await tap(r, '.multiselect-trigger', 'All actions');
      await wait(500);
      await r.type('.multiselect-search', 'login');
      await mark(r, "[...document.querySelectorAll('.multiselect-option')].find((option) => option.getBoundingClientRect().height > 0 && option.innerText.trim() === 'login')", 'login');
      await tap(r, '[data-demo="login"]');
      await wait(800);
      await r.key('Escape');
      await r.evaluate('document.body.click(); true');
      await wait(1500);
      await r.scroll(500);
    } },
    { say: {
      en: "That's administration: the right access for every person, the look of the tool, safe backups, content that travels between servers... and every action on record.",
      es: 'Eso es la administración: el acceso justo para cada persona, el aspecto de la herramienta, copias de seguridad seguras, contenido que viaja entre servidores… y cada acción registrada.',
      fr: "Voilà l'administration : le bon accès pour chaque personne, l'aspect de l'outil, des sauvegardes sûres, du contenu qui voyage entre serveurs… et chaque action enregistrée.",
      de: 'Das ist die Verwaltung: der richtige Zugriff für jede Person, das Aussehen des Tools, sichere Backups, Inhalte, die zwischen Servern reisen… und jede Aktion protokolliert.',
      it: "Questa è l'amministrazione: l'accesso giusto per ogni persona, l'aspetto dello strumento, backup sicuri, contenuti che viaggiano tra server… e ogni azione registrata.",
      pt: 'Isto é a administração: o acesso certo para cada pessoa, o aspeto da ferramenta, cópias de segurança seguras, conteúdo que viaja entre servidores… e cada ação registada.',
    }, do: async (r) => { await r.scroll(400); await wait(800); await r.scrollTop(); } },
  ],
};
