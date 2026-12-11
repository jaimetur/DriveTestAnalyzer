// The demo of Workspace Config (see recorder.js). Each step says its line (English, with the subtitles in other
// languages) while it does what it shows; a `section` step shows the title card of a section with the music alone.
// The settings are shown being edited but never saved, so the other demos find the workspace as it was seeded.

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// The KPI the demo adds to its new methodology: its row is found by its label, as the table is drawn again on changes.
const NEW_KPI = 'CALLS SET UP WITHIN 5 s [%]';
let newKpi = '';
async function newKpiRow(r, label = NEW_KPI) {
  const code = await r.evaluate(`[...document.querySelectorAll('[data-scoring-kpi-rows] tr[data-kpi-code]')].filter((row) => row.querySelector('textarea')?.value === ${JSON.stringify(label)}).map((row) => row.dataset.kpiCode).pop() || ''`);
  return `[data-scoring-kpi-rows] tr[data-kpi-code="${code || newKpi}"]`;
}

// Scrolls a panel to the top of the page, under the sticky header and the section bar.
const scrollToElement = (selector, offset = 250) => `(() => { const el = document.querySelector(${JSON.stringify(selector)});
  window.scrollTo(0, el.getBoundingClientRect().top + scrollY - ${offset}); })()`;

// A native select changed as a person would: the pointer goes to it, then the option is chosen.
async function choose(r, selector, optionText, text) {
  await r.hover(selector, text);
  await r.evaluate(`(() => { const all = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => el.offsetParent);
    const wanted = ${JSON.stringify(text || '')}.toLowerCase();
    const select = wanted ? all.find((el) => (el.getAttribute('aria-label') || '').toLowerCase().includes(wanted)) : all[0];
    const option = [...select.options].find((item) => item.text.trim().startsWith(${JSON.stringify(optionText)}));
    select.value = option.value; select.dispatchEvent(new Event('input', { bubbles: true })); select.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  await wait(800);
}

// Replaces the text of a field (selected, then typed over), as a person would.
async function retype(r, selector, text) {
  await r.click(selector);
  await r.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); el.select(); })()`);
  await wait(250);
  for (const character of text) {
    await r.send('Input.insertText', { text: character });
    await wait(60 + Math.random() * 70);
  }
  await wait(400);
}

const setValue = (selector, value) => `(() => { const el = document.querySelector(${JSON.stringify(selector)});
  el.value = ${JSON.stringify(value)}; el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); })()`;

module.exports = {
  id: 'workspace-config',
  title: 'Workspace Config',
  order: 2,
  accent: '#0F766E',
  start: '/workspace-config',
  cover: { kicker: 'Module demo', text: 'Name, colour and order the operators, vendors and campaigns, and set up how the workspace scores.' },
  steps: [
    { say: {
      en: "Hi! This is Workspace Config, where I set up a workspace before its first analysis. Everything here belongs to the active workspace... and every filter, chart, table and report of every module follows it.",
      es: '¡Hola! Esto es Workspace Config, donde preparo un workspace antes de su primer análisis. Todo lo de aquí pertenece al workspace activo… y cada filtro, gráfico, tabla e informe de cada módulo lo sigue.',
      fr: "Bonjour ! Voici Workspace Config, où je prépare un workspace avant sa première analyse. Tout ici appartient au workspace actif… et chaque filtre, graphique, tableau et rapport de chaque module le suit.",
      de: 'Hallo! Das ist Workspace Config, wo ich einen Workspace vor seiner ersten Analyse einrichte. Alles hier gehört zum aktiven Workspace… und jeder Filter, jedes Diagramm, jede Tabelle und jeder Bericht jedes Moduls folgt ihm.',
      it: "Ciao! Questo è Workspace Config, dove preparo un workspace prima della sua prima analisi. Tutto qui appartiene al workspace attivo… e ogni filtro, grafico, tabella e report di ogni modulo lo segue.",
      pt: 'Olá! Isto é o Workspace Config, onde preparo um workspace antes da primeira análise. Tudo aqui pertence ao workspace ativo… e cada filtro, gráfico, tabela e relatório de cada módulo segue-o.',
    }, do: async (r) => { await r.hover('select[name="cdr_type"]'); await wait(1200); await r.hover('.page-panel-nav a, nav a, a', 'Main Cities'); } },
    { say: {
      en: "The CDR type says which provider's files the workspace reads. And this bar jumps to each panel: there are quite a few, so I'll go through them one by one.",
      es: 'El tipo de CDR dice de qué proveedor son los archivos que lee el workspace. Y esta barra salta a cada panel: hay bastantes, así que los voy a recorrer uno a uno.',
      fr: "Le type de CDR indique de quel fournisseur sont les fichiers que lit le workspace. Et cette barre saute vers chaque panneau : il y en a pas mal, je vais donc les parcourir un par un.",
      de: 'Der CDR-Typ sagt, von welchem Anbieter die Dateien stammen, die der Workspace liest. Und diese Leiste springt zu jedem Panel: es gibt einige, also gehe ich sie einzeln durch.',
      it: 'Il tipo di CDR dice di quale fornitore sono i file che legge il workspace. E questa barra salta a ogni pannello: sono parecchi, quindi li vedo uno per uno.',
      pt: 'O tipo de CDR diz de que fornecedor são os ficheiros que o workspace lê. E esta barra salta para cada painel: são bastantes, por isso vou percorrê-los um a um.',
    }, do: async (r) => { await r.hover('.page-panel-nav a, nav a, a', 'Auto-calculated Fields'); await wait(700); await r.hover('.page-panel-nav a, nav a, a', 'Scoring Export Panels'); } },

    { section: { title: 'Main Cities', text: 'The first choice of every City filter' },
      do: async (r) => { await r.evaluate(scrollToElement('#main-cities', 240)); } },
    { say: {
      en: "Main Cities are the cities every City filter offers first. I pick them from the cities found in the CDRs... London, Birmingham and Manchester... and move them across.",
      es: 'Las Main Cities son las ciudades que cada filtro de City ofrece primero. Las elijo entre las ciudades encontradas en los CDRs… London, Birmingham y Manchester… y las paso al otro lado.',
      fr: "Les Main Cities sont les villes que chaque filtre City propose en premier. Je les choisis parmi les villes trouvées dans les CDRs… London, Birmingham et Manchester… et je les fais passer de l'autre côté.",
      de: 'Main Cities sind die Städte, die jeder City-Filter zuerst anbietet. Ich wähle sie aus den Städten in den CDRs… London, Birmingham und Manchester… und schiebe sie hinüber.',
      it: "Le Main Cities sono le città che ogni filtro City offre per prime. Le scelgo tra le città trovate nei CDR… London, Birmingham e Manchester… e le sposto dall'altra parte.",
      pt: 'As Main Cities são as cidades que cada filtro de City oferece primeiro. Escolho-as entre as cidades encontradas nos CDRs… London, Birmingham e Manchester… e passo-as para o outro lado.',
    }, do: async (r) => {
      for (const city of ['London', 'Birmingham', 'Manchester']) {
        await r.click('#main-cities-available option', city); await wait(300);
        await r.click('#main-cities button[aria-label="Add selected cities"], #main-cities button[title="Add selected cities"]').catch(async () => { await r.click('#main-cities button'); });
        await wait(500);
      }
    } },
    { say: {
      en: "Save Main Cities would keep them for the workspace. For now, I'll leave them as they are.",
      es: 'Save Main Cities las guardaría para el workspace. Por ahora, las dejo como están.',
      fr: "Save Main Cities les garderait pour le workspace. Pour l'instant, je les laisse telles quelles.",
      de: 'Save Main Cities würde sie für den Workspace speichern. Fürs Erste lasse ich sie so.',
      it: 'Save Main Cities le salverebbe per il workspace. Per ora le lascio come sono.',
      pt: 'O Save Main Cities guardava-as para o workspace. Por agora, deixo-as como estão.',
    }, do: async (r) => { await r.hover('#main-cities button', 'Save Main Cities'); await wait(1200); } },

    { section: { title: 'Operator Maps', text: 'One name, colour and role per operator' },
      do: async (r) => { await r.evaluate(scrollToElement('#operator-maps', 240)); } },
    { say: {
      en: "Operator Maps decide how each operator is named, coloured and ordered. Up top, a summary tells what's out of scope in this workspace. Then, every operator name found in the CDRs gets a label... so different spellings across campaigns become the same operator.",
      es: 'Operator Maps deciden cómo se nombra, se colorea y se ordena cada operador. Arriba, un resumen dice qué queda fuera del alcance en este workspace. Después, cada nombre de operador encontrado en los CDRs recibe una etiqueta… así las distintas formas de escribirlo en cada campaña son el mismo operador.',
      fr: "Les Operator Maps décident comment chaque opérateur est nommé, coloré et ordonné. En haut, un résumé indique ce qui est hors périmètre dans ce workspace. Ensuite, chaque nom d'opérateur trouvé dans les CDRs reçoit une étiquette… ainsi les différentes orthographes d'une campagne à l'autre deviennent le même opérateur.",
      de: 'Operator Maps legen fest, wie jeder Betreiber benannt, eingefärbt und sortiert wird. Oben fasst eine Übersicht zusammen, was in diesem Workspace außen vor bleibt. Dann bekommt jeder Betreibername aus den CDRs ein Label… so werden unterschiedliche Schreibweisen über die Kampagnen hinweg derselbe Betreiber.',
      it: "Le Operator Maps decidono come ogni operatore viene chiamato, colorato e ordinato. In alto, un riepilogo dice cosa è fuori ambito in questo workspace. Poi, ogni nome di operatore trovato nei CDR riceve un'etichetta… così le diverse grafie tra le campagne diventano lo stesso operatore.",
      pt: 'Os Operator Maps decidem como cada operador é nomeado, colorido e ordenado. Em cima, um resumo diz o que fica fora de âmbito neste workspace. Depois, cada nome de operador encontrado nos CDRs recebe uma etiqueta… assim as diferentes grafias entre campanhas passam a ser o mesmo operador.',
    }, do: async (r) => { await r.hover('#operator-maps', 'Out of scope'); await wait(800); await r.scroll(500); await r.hover('#operator-assignments select'); await wait(700); await r.hover('#operator-assignments td', 'Assigned'); } },
    { say: {
      en: "Below are the labels themselves. Each one has its colour for every chart, its place in every list... and a role. Let me make Operator C a Focus operator: the Scoring exports then focus on it first.",
      es: 'Debajo están las etiquetas. Cada una tiene su color en todos los gráficos, su posición en todas las listas… y un rol. Voy a hacer de Operator C un operador Focus: así los exports de Scoring se centran primero en él.',
      fr: "En dessous se trouvent les étiquettes. Chacune a sa couleur dans tous les graphiques, sa place dans toutes les listes… et un rôle. Je fais d'Operator C un opérateur Focus : les exports de Scoring se concentrent alors d'abord sur lui.",
      de: 'Darunter stehen die Labels selbst. Jedes hat seine Farbe in allen Diagrammen, seinen Platz in allen Listen… und eine Rolle. Ich mache Operator C zum Focus-Betreiber: die Scoring-Exporte konzentrieren sich dann zuerst auf ihn.',
      it: "Sotto ci sono le etichette vere e proprie. Ognuna ha il suo colore in ogni grafico, il suo posto in ogni elenco… e un ruolo. Rendo Operator C un operatore Focus: così gli export di Scoring si concentrano prima su di lui.",
      pt: 'Em baixo estão as próprias etiquetas. Cada uma tem a sua cor em todos os gráficos, o seu lugar em todas as listas… e um papel. Vou tornar o Operator C um operador Focus: assim os exports do Scoring focam-se primeiro nele.',
    }, do: async (r) => {
      await r.evaluate(scrollToElement('#operator-labels', 240)); await wait(500); await r.scroll(500);
      await r.hover('#operator-labels input[type="color"]'); await wait(800);
      await choose(r, '#operator-labels select.mapping-role-select[aria-label*="Operator C"]', 'Focus');
      await wait(800);
    } },
    { say: {
      en: "An excluded operator would be left out of every module, and NR Modes leave out an operator that has no SA network. Save Labels applies it all... but I'll put it back for now.",
      es: 'Un operador excluido quedaría fuera de todos los módulos, y los NR Modes dejan fuera a un operador sin red SA. Save Labels lo aplica todo… pero por ahora lo dejo como estaba.',
      fr: "Un opérateur exclu serait écarté de tous les modules, et les NR Modes écartent un opérateur qui n'a pas de réseau SA. Save Labels applique tout… mais pour l'instant je remets comme avant.",
      de: 'Ein ausgeschlossener Betreiber würde aus jedem Modul herausfallen, und die NR Modes lassen einen Betreiber ohne SA-Netz weg. Save Labels übernimmt alles… aber fürs Erste stelle ich es zurück.',
      it: "Un operatore escluso resterebbe fuori da ogni modulo, e gli NR Modes escludono un operatore che non ha rete SA. Save Labels applica tutto… ma per ora rimetto com'era.",
      pt: 'Um operador excluído ficaria fora de todos os módulos, e os NR Modes deixam de fora um operador sem rede SA. O Save Labels aplica tudo… mas por agora volto a pôr como estava.',
    }, do: async (r) => {
      await r.hover('#operator-labels select[aria-label*="NR Modes"], #operator-labels select', 'NSA'); await wait(800);
      await r.hover('#operator-labels button', 'Save Labels'); await wait(900);
      await choose(r, '#operator-labels select.mapping-role-select[aria-label*="Operator C"]', 'Include');
    } },

    { section: { title: 'Vendors and campaigns', text: 'Named once, followed everywhere' },
      do: async (r) => { await r.evaluate(scrollToElement('#vendor-maps', 240)); } },
    { say: {
      en: "Vendor Maps work exactly the same way, for the RAN vendors. And Campaign Maps name the campaigns with a pattern, not a list... so campaigns uploaded later follow it on their own.",
      es: 'Vendor Maps funcionan exactamente igual, para los vendors de RAN. Y Campaign Maps nombran las campañas con un patrón, no con una lista… así las campañas que se suban después lo siguen solas.',
      fr: "Les Vendor Maps fonctionnent exactement pareil, pour les vendors RAN. Et les Campaign Maps nomment les campagnes avec un modèle, pas une liste… les campagnes importées plus tard le suivent donc toutes seules.",
      de: 'Vendor Maps funktionieren genauso, für die RAN-Vendors. Und Campaign Maps benennen die Kampagnen mit einem Muster statt einer Liste… so folgen später hochgeladene Kampagnen ihm von selbst.',
      it: 'Le Vendor Maps funzionano esattamente allo stesso modo, per i vendor RAN. E le Campaign Maps danno il nome alle campagne con uno schema, non con un elenco… così le campagne caricate in seguito lo seguono da sole.',
      pt: 'Os Vendor Maps funcionam exatamente da mesma forma, para os vendors de RAN. E os Campaign Maps dão nome às campanhas com um padrão, não com uma lista… assim as campanhas carregadas depois seguem-no sozinhas.',
    }, do: async (r) => { await r.scroll(500); await wait(400); await r.evaluate(scrollToElement('#campaign-maps', 240)); await wait(500); await r.hover('[data-campaign-format]'); } },
    { say: {
      en: "Watch the preview. If I change the format to show the full year... every label follows at once. And Exceptions give their own label to a campaign that doesn't fit the pattern.",
      es: 'Mira la vista previa. Si cambio el formato para mostrar el año completo… todas las etiquetas cambian a la vez. Y Exceptions da su propia etiqueta a una campaña que no encaja en el patrón.',
      fr: "Regardez l'aperçu. Si je change le format pour afficher l'année complète… toutes les étiquettes suivent aussitôt. Et Exceptions donne sa propre étiquette à une campagne qui ne suit pas le modèle.",
      de: 'Achte auf die Vorschau. Wenn ich das Format auf das volle Jahr umstelle… folgen alle Labels sofort. Und Exceptions geben einer Kampagne, die nicht ins Muster passt, ein eigenes Label.',
      it: "Guarda l'anteprima. Se cambio il formato per mostrare l'anno intero… tutte le etichette si adeguano subito. E Exceptions dà un'etichetta propria a una campagna che non segue lo schema.",
      pt: 'Repara na pré-visualização. Se mudar o formato para mostrar o ano completo… todas as etiquetas mudam de imediato. E o Exceptions dá uma etiqueta própria a uma campanha que não encaixa no padrão.',
    }, do: async (r) => {
      const original = await r.evaluate("document.querySelector('[data-campaign-format]').value");
      await retype(r, '[data-campaign-format]', '{year}-Q{quarter}{-mode}');
      await r.evaluate(scrollToElement('#campaign-maps h3:nth-of-type(1)', 240)).catch(() => {});
      await r.hover('#campaign-maps button', 'Add exception'); await wait(600);
      await r.scroll(400); await wait(1500);
      await r.evaluate(setValue('[data-campaign-format]', original));
    } },

    { section: { title: 'Places and networks', text: 'Map areas, spectrum and serving networks' },
      do: async (r) => { await r.evaluate(scrollToElement('#map-areas', 240)); } },
    { say: {
      en: "Map Areas are the areas the Points Lost Map colours. The tool finds the countries of the tests, here the United Kingdom, with its areas already included. For any other country, I'd download them or import my own file... and postal codes work the same way.",
      es: 'Map Areas son las zonas que colorea el Points Lost Map. La herramienta encuentra los países de los tests, aquí el Reino Unido, con sus zonas ya incluidas. Para cualquier otro país, las descargaría o importaría mi propio archivo… y los códigos postales funcionan igual.',
      fr: "Les Map Areas sont les zones que colore la Points Lost Map. L'outil trouve les pays des tests, ici le Royaume-Uni, avec ses zones déjà incluses. Pour tout autre pays, je les téléchargerais ou j'importerais mon propre fichier… et les codes postaux fonctionnent de la même façon.",
      de: 'Map Areas sind die Gebiete, die die Points Lost Map einfärbt. Das Tool findet die Länder der Tests, hier das Vereinigte Königreich, dessen Gebiete schon enthalten sind. Für jedes andere Land würde ich sie herunterladen oder eine eigene Datei importieren… und Postleitzahlen funktionieren genauso.',
      it: "Le Map Areas sono le aree che colora la Points Lost Map. Lo strumento trova i paesi dei test, qui il Regno Unito, con le sue aree già incluse. Per qualsiasi altro paese le scaricherei o importerei un mio file… e i codici postali funzionano allo stesso modo.",
      pt: 'As Map Areas são as zonas que o Points Lost Map colora. A ferramenta encontra os países dos testes, aqui o Reino Unido, com as zonas já incluídas. Para qualquer outro país, descarregava-as ou importava o meu próprio ficheiro… e os códigos postais funcionam da mesma forma.',
    }, do: async (r) => { await r.scroll(400); await r.hover('#map-areas td', 'United Kingdom'); await wait(800); await r.hover('#map-areas button', 'Choose areas'); await wait(800); await r.scroll(500); } },
    { say: {
      en: "Spectrum Holdings list the bands each operator holds, for the Spectrum panel of Network Insights. I can paste them straight from a spreadsheet, one band per row.",
      es: 'Spectrum Holdings recoge las bandas de cada operador, para el panel Spectrum de Network Insights. Puedo pegarlas directamente de una hoja de cálculo, una banda por fila.',
      fr: "Spectrum Holdings liste les bandes de chaque opérateur, pour le panneau Spectrum de Network Insights. Je peux les coller directement depuis un tableur, une bande par ligne.",
      de: 'Spectrum Holdings listen die Bänder jedes Betreibers auf, für das Spectrum-Panel von Network Insights. Ich kann sie direkt aus einer Tabelle einfügen, ein Band pro Zeile.',
      it: 'Spectrum Holdings elenca le bande di ogni operatore, per il pannello Spectrum di Network Insights. Posso incollarle direttamente da un foglio di calcolo, una banda per riga.',
      pt: 'O Spectrum Holdings lista as bandas de cada operador, para o painel Spectrum do Network Insights. Posso colá-las diretamente de uma folha de cálculo, uma banda por linha.',
    }, do: async (r) => {
      await r.evaluate(scrollToElement('#spectrum-holdings', 240)); await wait(500);
      const original = await r.evaluate("document.querySelector('#spectrum-holdings textarea').value");
      await r.click('#spectrum-holdings textarea');
      await r.evaluate("(() => { const t = document.querySelector('#spectrum-holdings textarea'); t.setSelectionRange(t.value.length, t.value.length); })()");
      for (const character of '\nOperator A,n78,TDD,High (TDD),80,') { await r.send('Input.insertText', { text: character }); await wait(55 + Math.random() * 60); }
      await wait(900);
      await r.evaluate(setValue('#spectrum-holdings textarea', original));
    } },
    { say: {
      en: "And Serving Networks tell which networks' cells can serve each operator... its own, the one it shares its RAN with, or its host network. The vendor mapping and the Non-Qualified Calls rely on it.",
      es: 'Y Serving Networks dice qué redes pueden servir a cada operador con sus celdas… la suya, la que comparte su RAN o su red anfitriona. El mapeo de vendor y las Non-Qualified Calls se basan en ello.',
      fr: "Et Serving Networks indique quels réseaux peuvent servir chaque opérateur avec leurs cellules… le sien, celui avec qui il partage sa RAN, ou son réseau hôte. Le mapping des vendors et les Non-Qualified Calls s'en servent.",
      de: 'Und Serving Networks sagen, welche Netze mit ihren Zellen jeden Betreiber versorgen können… sein eigenes, das, mit dem er sein RAN teilt, oder sein Gastnetz. Das Vendor-Mapping und die Non-Qualified Calls bauen darauf auf.',
      it: 'E Serving Networks dice quali reti possono servire ogni operatore con le loro celle… la sua, quella con cui condivide la RAN, o la rete ospitante. Il mapping dei vendor e le Non-Qualified Calls si basano su questo.',
      pt: 'E o Serving Networks diz que redes podem servir cada operador com as suas células… a sua, a que partilha a RAN, ou a rede anfitriã. O mapeamento de vendor e as Non-Qualified Calls baseiam-se nisso.',
    }, do: async (r) => { await r.evaluate(scrollToElement('#serving-networks', 240)); await wait(600); await r.scroll(300); await r.hover('#serving-networks input[type="number"], #serving-networks input'); } },

    { section: { title: 'CDR fields', text: 'Where each field is read, and new fields from rules' },
      do: async (r) => { await r.evaluate(scrollToElement('#cdr-field-dictionary', 240)); } },
    { say: {
      en: "The CDR Field Dictionary tells which columns of the CDR files each field is read from, in order of preference. It's long, so I just search... say, RSRP.",
      es: 'El CDR Field Dictionary dice de qué columnas de los archivos CDR se lee cada campo, por orden de preferencia. Es largo, así que simplemente busco… por ejemplo, RSRP.',
      fr: "Le CDR Field Dictionary indique de quelles colonnes des fichiers CDR chaque champ est lu, par ordre de préférence. Il est long, alors je cherche simplement… disons, RSRP.",
      de: 'Das CDR Field Dictionary zeigt, aus welchen Spalten der CDR-Dateien jedes Feld gelesen wird, in der Reihenfolge der Präferenz. Es ist lang, also suche ich einfach… sagen wir, RSRP.',
      it: 'Il CDR Field Dictionary dice da quali colonne dei file CDR viene letto ogni campo, in ordine di preferenza. È lungo, quindi cerco semplicemente… diciamo, RSRP.',
      pt: 'O CDR Field Dictionary diz de que colunas dos ficheiros CDR se lê cada campo, por ordem de preferência. É longo, por isso pesquiso simplesmente… por exemplo, RSRP.',
    }, do: async (r) => { await r.type('[data-cdr-field-dictionary-filter]', 'RSRP'); await wait(1200); await r.scroll(300); } },
    { say: {
      en: "If the CDRs carry a field in another column, I add it here. Only the changed fields are saved, and Use default brings a field back.",
      es: 'Si los CDRs traen un campo en otra columna, la añado aquí. Solo se guardan los campos cambiados, y Use default devuelve un campo a su valor por defecto.',
      fr: "Si les CDRs portent un champ dans une autre colonne, je l'ajoute ici. Seuls les champs modifiés sont enregistrés, et Use default remet un champ par défaut.",
      de: 'Wenn die CDRs ein Feld in einer anderen Spalte haben, ergänze ich sie hier. Nur geänderte Felder werden gespeichert, und Use default setzt ein Feld zurück.',
      it: 'Se i CDR hanno un campo in un’altra colonna, la aggiungo qui. Si salvano solo i campi modificati, e Use default riporta un campo al valore predefinito.',
      pt: 'Se os CDRs trazem um campo noutra coluna, acrescento-a aqui. Só se guardam os campos alterados, e o Use default repõe um campo.',
    }, do: async (r) => { await r.hover('#cdr-field-dictionary input[type="text"], #cdr-field-dictionary textarea'); await wait(1200); await r.evaluate(setValue('[data-cdr-field-dictionary-filter]', '')); } },
    { say: {
      en: "Auto-calculated Fields add new fields to every CDR, worked out from rules. Each card shows the CDR types it applies to, the values it gives with their share of rows... and where it's used.",
      es: 'Los Auto-calculated Fields añaden campos nuevos a cada CDR, calculados a partir de reglas. Cada tarjeta muestra los tipos de CDR a los que se aplica, los valores que da con su porcentaje de filas… y dónde se usa.',
      fr: "Les Auto-calculated Fields ajoutent de nouveaux champs à chaque CDR, calculés à partir de règles. Chaque carte montre les types de CDR concernés, les valeurs qu'il donne avec leur part de lignes… et où il est utilisé.",
      de: 'Auto-calculated Fields fügen jedem CDR neue Felder hinzu, die aus Regeln berechnet werden. Jede Karte zeigt die CDR-Typen, für die das Feld gilt, die Werte mit ihrem Anteil an Zeilen… und wo es verwendet wird.',
      it: "Gli Auto-calculated Fields aggiungono nuovi campi a ogni CDR, calcolati da regole. Ogni scheda mostra i tipi di CDR a cui si applica, i valori che dà con la loro quota di righe… e dove viene usato.",
      pt: 'Os Auto-calculated Fields acrescentam campos novos a cada CDR, calculados a partir de regras. Cada cartão mostra os tipos de CDR a que se aplica, os valores que dá com a sua percentagem de linhas… e onde é usado.',
    }, do: async (r) => { await r.evaluate(scrollToElement('#auto-calculated-fields', 240)); await wait(600); await r.click('#auto-calculated-fields .acf-type', 'Data'); await wait(1200); await r.click('#auto-calculated-fields .acf-type', 'Data'); await wait(700); await r.hover('.acf-card', 'Test_Family'); } },
    { say: {
      en: "Let me open one. The rules are tried from top to bottom, and the first one that holds gives the value. I can also write it as a formula, the Tableau way. Saving updates only its column, in the background.",
      es: 'Abro uno. Las reglas se prueban de arriba abajo, y la primera que se cumple da el valor. También puedo escribirlo como fórmula, al estilo Tableau. Al guardar se actualiza solo su columna, en segundo plano.',
      fr: "J'en ouvre un. Les règles sont essayées de haut en bas, et la première qui est vraie donne la valeur. Je peux aussi l'écrire comme une formule, à la manière de Tableau. L'enregistrement ne met à jour que sa colonne, en arrière-plan.",
      de: 'Ich öffne eins. Die Regeln werden von oben nach unten geprüft, und die erste, die zutrifft, liefert den Wert. Ich kann es auch als Formel schreiben, wie in Tableau. Beim Speichern wird nur seine Spalte aktualisiert, im Hintergrund.',
      it: 'Ne apro uno. Le regole vengono provate dall’alto in basso, e la prima che vale dà il valore. Posso anche scriverlo come formula, alla maniera di Tableau. Salvando si aggiorna solo la sua colonna, in background.',
      pt: 'Vou abrir um. As regras são testadas de cima para baixo, e a primeira que se cumpre dá o valor. Também o posso escrever como fórmula, ao estilo do Tableau. Ao guardar, só a sua coluna é atualizada, em segundo plano.',
    }, do: async (r) => {
      await r.click('.acf-card', 'Test_Family'); await wait(1500);
      await r.hover('.acf-dialog .acf-tab', 'Rules'); await wait(900);
      await r.click('.acf-dialog .acf-tab', 'Formula'); await wait(2200);
      await r.click('.acf-dialog .acf-tab', 'Rules'); await wait(900);
      await r.click('.acf-dialog .acf-icon-close'); await wait(800);
      const asked = await r.evaluate(`[...document.querySelectorAll('.confirm-panel button')].some((b) => b.offsetParent && /discard/i.test(b.innerText))`);
      if (asked) await r.click('.confirm-panel button', 'Discard');
    } },

    { section: { title: 'A new methodology', text: 'How the tests of a campaign become points' },
      do: async (r) => { await r.evaluate(scrollToElement('#scoring-gap-analysis-setup', 240)); } },
    { say: {
      en: "Now, the most important part: the scoring methodology. It's the recipe that turns thousands of tests into points... which KPIs count, how each one is measured, and how much it weighs. The easiest way to build a new one is to start from the shipped methodology, so I'll duplicate it and give it a name.",
      es: 'Ahora, la parte más importante: la metodología de scoring. Es la receta que convierte miles de tests en puntos… qué KPIs cuentan, cómo se mide cada uno y cuánto pesa. Lo más fácil para crear una nueva es partir de la metodología que viene con la herramienta, así que la duplico y le pongo un nombre.',
      fr: "Maintenant, la partie la plus importante : la méthodologie de scoring. C'est la recette qui transforme des milliers de tests en points… quels KPIs comptent, comment chacun est mesuré et combien il pèse. Le plus simple pour en créer une, c'est de partir de la méthodologie fournie : je la duplique et je lui donne un nom.",
      de: 'Jetzt der wichtigste Teil: die Scoring-Methodik. Sie ist das Rezept, das Tausende von Tests in Punkte verwandelt… welche KPIs zählen, wie jeder gemessen wird und wie viel er wiegt. Am einfachsten baue ich eine neue, indem ich von der mitgelieferten Methodik ausgehe: ich dupliziere sie und gebe ihr einen Namen.',
      it: 'Ora, la parte più importante: la metodologia di scoring. È la ricetta che trasforma migliaia di test in punti… quali KPI contano, come si misura ognuno e quanto pesa. Il modo più semplice per crearne una nuova è partire dalla metodologia fornita: la duplico e le do un nome.',
      pt: 'Agora, a parte mais importante: a metodologia de scoring. É a receita que transforma milhares de testes em pontos… que KPIs contam, como se mede cada um e quanto pesa. A forma mais fácil de criar uma nova é partir da metodologia que vem com a ferramenta, por isso duplico-a e dou-lhe um nome.',
    }, do: async (r) => {
      await r.hover('#scoring-gap-analysis-setup select[data-scoring-profile-select]'); await wait(900);
      await r.click('[data-scoring-profile-action="copy"]'); await wait(900);
      // A name no methodology of the workspace has yet.
      const name = await r.evaluate(`(() => { const taken = [...document.querySelectorAll('[data-scoring-profile-select] option')].map((o) => o.text.replace(/ · Default$/, ''));
        let name = 'Demo Methodology 2027'; for (let n = 2; taken.includes(name); n += 1) name = 'Demo Methodology 2027 (' + n + ')'; return name; })()`);
      await retype(r, '[data-profile-dialog-name]', name);
      await r.click('[data-profile-dialog-confirm]'); await wait(1500);
    } },
    { say: {
      en: "The copy opens for editing, and the shipped one stays exactly as it was. I describe it in the title... and leave its campaigns open, with no start and no end, so it doesn't replace the methodology my campaigns are scored with. And I won't make it the default either: Set Default is what Scoring would use for future calculations.",
      es: 'La copia se abre para editarla, y la original se queda exactamente como estaba. La describo en el título… y dejo sus campañas abiertas, sin inicio ni fin, para que no sustituya a la metodología con la que se puntúan mis campañas. Y tampoco la hago predeterminada: Set Default es la que Scoring usaría en los próximos cálculos.',
      fr: "La copie s'ouvre pour être modifiée, et l'originale reste exactement comme elle était. Je la décris dans le titre… et je laisse ses campagnes ouvertes, sans début ni fin, pour qu'elle ne remplace pas la méthodologie avec laquelle mes campagnes sont notées. Et je ne la mets pas par défaut non plus : Set Default, c'est celle que Scoring utiliserait pour les prochains calculs.",
      de: 'Die Kopie öffnet sich zum Bearbeiten, und das Original bleibt genau, wie es war. Ich beschreibe sie im Titel… und lasse ihre Kampagnen offen, ohne Anfang und Ende, damit sie nicht die Methodik ersetzt, mit der meine Kampagnen bewertet werden. Und zum Standard mache ich sie auch nicht: Set Default ist die, die Scoring für künftige Berechnungen nehmen würde.',
      it: "La copia si apre in modifica, e l'originale resta esattamente com'era. La descrivo nel titolo… e lascio le sue campagne aperte, senza inizio né fine, così non sostituisce la metodologia con cui vengono valutate le mie campagne. E non la rendo nemmeno predefinita: Set Default è quella che Scoring userebbe nei prossimi calcoli.",
      pt: 'A cópia abre-se para edição, e a original fica exatamente como estava. Descrevo-a no título… e deixo as campanhas em aberto, sem início nem fim, para não substituir a metodologia com que as minhas campanhas são pontuadas. E também não a torno predefinida: o Set Default é a que o Scoring usaria nos próximos cálculos.',
    }, do: async (r) => {
      await retype(r, '[data-methodology-title]', 'Demo scoring: city and road drives, with a stricter call setup');
      for (const select of ['[data-methodology-campaign-from]', '[data-methodology-campaign-to]']) {
        await r.hover(select); await wait(500);
        await r.evaluate(setValue(select, ''));
      }
      await wait(500); await r.hover('[data-scoring-profile-action="default"]'); await wait(1000);
    } },

    { section: { title: 'Environments and weights', text: 'Where each point comes from' },
      do: async (r) => { await r.evaluate(scrollToElement('#scoring-methodology-environments', 240)); } },
    { say: {
      en: "A methodology is split into environments: the drive in the cities, on the connecting roads, or a walk. Each one takes its tests from the CDRs with these filters, G Level 1 and G Level 2... and has its own total of points. The city drive here is worth six hundred and fifty points: sixty-five percent of the whole score.",
      es: 'Una metodología se divide en entornos: el drive en las ciudades, en las carreteras que las unen, o un walk. Cada uno toma sus tests de los CDRs con estos filtros, G Level 1 y G Level 2… y tiene su propio total de puntos. Aquí el drive en ciudad vale seiscientos cincuenta puntos: el sesenta y cinco por ciento de la puntuación total.',
      fr: "Une méthodologie est divisée en environnements : le drive en ville, sur les routes de liaison, ou une marche. Chacun prend ses tests dans les CDRs avec ces filtres, G Level 1 et G Level 2… et a son propre total de points. Ici, le drive en ville vaut six cent cinquante points : soixante-cinq pour cent du score total.",
      de: 'Eine Methodik ist in Umgebungen aufgeteilt: die Fahrt in den Städten, auf den Verbindungsstraßen oder ein Walk. Jede nimmt ihre Tests aus den CDRs über diese Filter, G Level 1 und G Level 2… und hat ihre eigene Punktsumme. Die Stadtfahrt ist hier sechshundertfünfzig Punkte wert: fünfundsechzig Prozent der Gesamtpunktzahl.',
      it: "Una metodologia è divisa in ambienti: il drive nelle città, sulle strade di collegamento, o un walk. Ognuno prende i suoi test dai CDR con questi filtri, G Level 1 e G Level 2… e ha il suo totale di punti. Qui il drive in città vale seicentocinquanta punti: il sessantacinque per cento del punteggio totale.",
      pt: 'Uma metodologia divide-se em ambientes: o drive nas cidades, nas estradas de ligação, ou um walk. Cada um vai buscar os testes aos CDRs com estes filtros, G Level 1 e G Level 2… e tem o seu próprio total de pontos. Aqui o drive em cidade vale seiscentos e cinquenta pontos: sessenta e cinco por cento da pontuação total.',
    }, do: async (r) => {
      await r.hover('#scoring-methodology-environments select[data-scoring-environment]'); await wait(800);
      await r.hover('select[data-environment-g1]'); await wait(600); await r.hover('select[data-environment-g2]'); await wait(600);
      await r.hover('[data-environment-total-points]'); await wait(900);
      await r.click('.scoring-config-weight-help > summary'); await wait(1500);
      await r.click('.scoring-config-weight-help > summary'); await wait(400);
    } },
    { say: {
      en: "Inside an environment, the KPIs are grouped by category: classic calls, WhatsApp calls, data transfers and so on. Each category shows its points, its weight in the environment, and its weight in the whole score. If I give the city drive seven hundred points... every KPI grows in proportion, and the percentages follow.",
      es: 'Dentro de un entorno, los KPIs se agrupan por categoría: llamadas clásicas, llamadas de WhatsApp, transferencias de datos… Cada categoría muestra sus puntos, su peso en el entorno y su peso en la puntuación total. Si le doy al drive en ciudad setecientos puntos… cada KPI crece en proporción, y los porcentajes se ajustan.',
      fr: "Dans un environnement, les KPIs sont regroupés par catégorie : appels classiques, appels WhatsApp, transferts de données, etc. Chaque catégorie affiche ses points, son poids dans l'environnement et son poids dans le score total. Si je donne sept cents points au drive en ville… chaque KPI augmente en proportion, et les pourcentages suivent.",
      de: 'Innerhalb einer Umgebung sind die KPIs nach Kategorien gruppiert: klassische Anrufe, WhatsApp-Anrufe, Datenübertragungen und so weiter. Jede Kategorie zeigt ihre Punkte, ihr Gewicht in der Umgebung und ihr Gewicht in der Gesamtpunktzahl. Wenn ich der Stadtfahrt siebenhundert Punkte gebe… wächst jeder KPI anteilig mit, und die Prozente passen sich an.',
      it: "Dentro un ambiente, i KPI sono raggruppati per categoria: chiamate classiche, chiamate WhatsApp, trasferimenti di dati e così via. Ogni categoria mostra i suoi punti, il peso nell'ambiente e il peso nel punteggio totale. Se do al drive in città settecento punti… ogni KPI cresce in proporzione, e le percentuali si adeguano.",
      pt: 'Dentro de um ambiente, os KPIs agrupam-se por categoria: chamadas clássicas, chamadas de WhatsApp, transferências de dados… Cada categoria mostra os seus pontos, o peso no ambiente e o peso na pontuação total. Se der setecentos pontos ao drive em cidade… cada KPI cresce na mesma proporção, e as percentagens acompanham.',
    }, do: async (r) => {
      await r.evaluate("document.querySelector('[data-scoring-kpi-panel]').open = true"); await wait(600);
      await r.evaluate(scrollToElement('[data-scoring-kpi-panel]', 240)); await wait(700);
      await r.hover('[data-scoring-kpi-rows] tr', 'points in'); await wait(1200);
      await r.evaluate(scrollToElement('[data-environment-total-points]', 300)); await wait(600);
      await retype(r, '[data-environment-total-points]', '700');
      await r.evaluate("document.querySelector('[data-environment-total-points]').dispatchEvent(new Event('change', { bubbles: true }))"); await wait(1200);
      await r.hover('[data-environment-total-summary]'); await wait(800);
      await r.evaluate(scrollToElement('[data-scoring-kpi-panel]', 240)); await wait(1000);
    } },
    { say: {
      en: "I can also think in percentages instead of points. With Weight, each KPI is a share of its environment: raising one takes the difference from the others, so the total never changes.",
      es: 'También puedo pensar en porcentajes en lugar de puntos. Con Weight, cada KPI es una parte de su entorno: si subo uno, la diferencia sale de los demás, así que el total nunca cambia.',
      fr: "Je peux aussi raisonner en pourcentages plutôt qu'en points. Avec Weight, chaque KPI est une part de son environnement : si j'en augmente un, la différence est prise sur les autres, et le total ne change jamais.",
      de: 'Ich kann auch in Prozent statt in Punkten denken. Mit Weight ist jeder KPI ein Anteil seiner Umgebung: erhöhe ich einen, kommt die Differenz von den anderen, die Summe ändert sich also nie.',
      it: "Posso anche ragionare in percentuali invece che in punti. Con Weight, ogni KPI è una quota del suo ambiente: se ne alzo uno, la differenza viene tolta agli altri, quindi il totale non cambia mai.",
      pt: 'Também posso pensar em percentagens em vez de pontos. Com o Weight, cada KPI é uma parte do seu ambiente: se subir um, a diferença sai dos outros, por isso o total nunca muda.',
    }, do: async (r) => {
      await r.evaluate(scrollToElement('[data-scoring-weight-mode]', 300)); await wait(500);
      await choose(r, '[data-scoring-weight-mode]', 'Weight (%)');
      await r.evaluate(scrollToElement('[data-scoring-kpi-panel]', 240)); await wait(600);
      await r.hover('[data-scoring-kpi-rows] input[aria-label^="Weight percentage for CALL SUCCESS RATIO"]'); await wait(1500);
      await r.evaluate(scrollToElement('[data-scoring-weight-mode]', 300)); await wait(400);
      await choose(r, '[data-scoring-weight-mode]', 'Points');
    } },

    { section: { title: 'Define a KPI', text: 'What it measures, and how it scores' },
      do: async (r) => { await r.evaluate("document.querySelector('[data-scoring-kpi-panel]').open = true"); await r.evaluate(scrollToElement('[data-scoring-kpi-panel]', 240)); } },
    { say: {
      en: "Let's read one KPI, from left to right. The call success ratio has a code and a name, its category, and its type: Reliable KPIs also count in the Most Reliable Network score. Higher is better here, and the points grow in a straight line between the thresholds.",
      es: 'Vamos a leer un KPI, de izquierda a derecha. El ratio de éxito de llamadas tiene un código y un nombre, su categoría y su tipo: los KPIs Reliable cuentan también en la puntuación de la red más fiable. Aquí, cuanto más alto mejor, y los puntos crecen en línea recta entre los umbrales.',
      fr: "Lisons un KPI, de gauche à droite. Le taux de réussite des appels a un code et un nom, sa catégorie et son type : les KPIs Reliable comptent aussi dans le score du réseau le plus fiable. Ici, plus c'est haut, mieux c'est, et les points augmentent en ligne droite entre les seuils.",
      de: 'Lesen wir einen KPI von links nach rechts. Die Anruf-Erfolgsquote hat einen Code und einen Namen, ihre Kategorie und ihren Typ: Reliable-KPIs zählen auch für die Wertung des zuverlässigsten Netzes. Hier gilt: je höher, desto besser, und die Punkte steigen zwischen den Schwellen linear an.',
      it: "Leggiamo un KPI, da sinistra a destra. Il tasso di successo delle chiamate ha un codice e un nome, la sua categoria e il suo tipo: i KPI Reliable contano anche nel punteggio della rete più affidabile. Qui più alto è meglio, e i punti crescono in linea retta tra le soglie.",
      pt: 'Vamos ler um KPI, da esquerda para a direita. A taxa de sucesso das chamadas tem um código e um nome, a sua categoria e o seu tipo: os KPIs Reliable contam também na pontuação da rede mais fiável. Aqui, quanto mais alto melhor, e os pontos crescem em linha reta entre os limiares.',
    }, do: async (r) => {
      const kpi = 'CALL SUCCESS RATIO [%]';
      for (const label of ['KPI code for', 'Category for', 'Type of KPI for', 'Scoring direction for', 'Mapping method for']) {
        await r.hover(`[data-scoring-kpi-rows] [aria-label="${label} ${kpi}"]`); await wait(650);
      }
    } },
    { say: {
      en: "Then the thresholds, which decide the points. Below eighty-five percent, the KPI gets nothing. At ninety-eight, it gets eighty percent of its maximum points... and at a hundred, all of them. Those percentages are the score anchors, and an Ultra threshold can reward the very best results.",
      es: 'Después, los umbrales, que deciden los puntos. Por debajo del ochenta y cinco por ciento, el KPI no recibe nada. Con el noventa y ocho, recibe el ochenta por ciento de sus puntos máximos… y con el cien, todos. Esos porcentajes son los anclajes de la puntuación, y un umbral Ultra puede premiar los mejores resultados.',
      fr: "Ensuite, les seuils, qui décident des points. En dessous de quatre-vingt-cinq pour cent, le KPI n'obtient rien. À quatre-vingt-dix-huit, il obtient quatre-vingts pour cent de ses points maximum… et à cent, la totalité. Ces pourcentages sont les ancres du score, et un seuil Ultra peut récompenser les tout meilleurs résultats.",
      de: 'Dann die Schwellen, die über die Punkte entscheiden. Unter fünfundachtzig Prozent bekommt der KPI nichts. Bei achtundneunzig bekommt er achtzig Prozent seiner Höchstpunkte… und bei hundert alle. Diese Prozente sind die Score-Anker, und eine Ultra-Schwelle kann die allerbesten Ergebnisse belohnen.',
      it: "Poi le soglie, che decidono i punti. Sotto l'ottantacinque per cento, il KPI non prende nulla. Al novantotto, prende l'ottanta per cento dei suoi punti massimi… e al cento, tutti. Quelle percentuali sono gli ancoraggi del punteggio, e una soglia Ultra può premiare i risultati migliori.",
      pt: 'Depois, os limiares, que decidem os pontos. Abaixo dos oitenta e cinco por cento, o KPI não recebe nada. Com noventa e oito, recebe oitenta por cento dos pontos máximos… e com cem, todos. Essas percentagens são as âncoras da pontuação, e um limiar Ultra pode premiar os melhores resultados.',
    }, do: async (r) => {
      const kpi = 'CALL SUCCESS RATIO [%]';
      for (const label of ['low KPI threshold for', 'Low score interpolation anchor for', 'medium KPI threshold for', 'Medium score interpolation anchor for', 'high KPI threshold for', 'High score interpolation anchor for', 'Ultra threshold type for']) {
        await r.hover(`[data-scoring-kpi-rows] [aria-label="${label} ${kpi}"]`); await wait(700);
      }
    } },
    { say: {
      en: "And the pencil opens how it's calculated: the CDR type it reads, a formula, here the completed calls over all calls... and the filters that choose which tests count, only classic and multi RAB calls.",
      es: 'Y el lápiz abre cómo se calcula: el tipo de CDR que lee, una fórmula, aquí las llamadas completadas entre todas las llamadas… y los filtros que eligen qué tests cuentan, solo las llamadas clásicas y multi RAB.',
      fr: "Et le crayon ouvre la façon dont il est calculé : le type de CDR qu'il lit, une formule, ici les appels aboutis sur tous les appels… et les filtres qui choisissent les tests pris en compte, seulement les appels classiques et multi RAB.",
      de: 'Und der Stift öffnet, wie er berechnet wird: der CDR-Typ, den er liest, eine Formel, hier die erfolgreichen Anrufe durch alle Anrufe… und die Filter, die bestimmen, welche Tests zählen, nur klassische und Multi-RAB-Anrufe.',
      it: 'E la matita apre come viene calcolato: il tipo di CDR che legge, una formula, qui le chiamate completate su tutte le chiamate… e i filtri che scelgono quali test contano, solo le chiamate classiche e multi RAB.',
      pt: 'E o lápis abre a forma como é calculado: o tipo de CDR que lê, uma fórmula, aqui as chamadas concluídas sobre todas as chamadas… e os filtros que escolhem que testes contam, só as chamadas clássicas e multi RAB.',
    }, do: async (r) => {
      await r.click('[data-scoring-kpi-rows] [aria-label="Edit formula and filters for CALL SUCCESS RATIO [%]"]'); await wait(1000);
      await r.hover('[aria-label="Source kind for CALL SUCCESS RATIO [%]"]'); await wait(900);
      await r.hover('[aria-label="Formula for CALL SUCCESS RATIO [%]"]'); await wait(1500);
      await r.hover('[aria-label="Filter rules for CALL SUCCESS RATIO [%]"]'); await wait(1500);
      await r.click('[aria-label="Close formula and filters for CALL SUCCESS RATIO [%]"]'); await wait(600);
    } },
    { say: {
      en: "Now let me add a KPI of my own, right below the call setup time: the share of calls set up within five seconds. I give it its name... higher is better, as it's already set... and its thresholds: ninety percent or less gets nothing, ninety-eight gets most of the points, and a hundred gets them all.",
      es: 'Ahora voy a añadir un KPI propio, justo debajo del tiempo de establecimiento: el porcentaje de llamadas establecidas en cinco segundos o menos. Le pongo su nombre… cuanto más alto mejor, como ya está puesto… y sus umbrales: un noventa por ciento o menos no recibe nada, un noventa y ocho recibe casi todos los puntos, y el cien, todos.',
      fr: "Maintenant j'ajoute un KPI à moi, juste sous le temps d'établissement : la part des appels établis en cinq secondes ou moins. Je lui donne son nom… plus c'est haut, mieux c'est, c'est déjà réglé… et ses seuils : quatre-vingt-dix pour cent ou moins n'obtient rien, quatre-vingt-dix-huit obtient presque tous les points, et cent les obtient tous.",
      de: 'Jetzt füge ich einen eigenen KPI hinzu, direkt unter der Verbindungsaufbauzeit: den Anteil der Anrufe, die in höchstens fünf Sekunden aufgebaut werden. Ich gebe ihm seinen Namen… je höher, desto besser, das ist schon eingestellt… und seine Schwellen: neunzig Prozent oder weniger bekommen nichts, achtundneunzig fast alle Punkte und hundert alle.',
      it: "Ora aggiungo un KPI mio, proprio sotto il tempo di instaurazione: la quota di chiamate instaurate entro cinque secondi. Gli do il nome… più alto è meglio, è già impostato… e le soglie: dal novanta per cento in giù non prende nulla, il novantotto prende quasi tutti i punti, e il cento li prende tutti.",
      pt: 'Agora vou acrescentar um KPI meu, logo abaixo do tempo de estabelecimento: a percentagem de chamadas estabelecidas em cinco segundos ou menos. Dou-lhe o nome… quanto mais alto melhor, como já está… e os limiares: noventa por cento ou menos não recebe nada, noventa e oito recebe quase todos os pontos, e cem recebe todos.',
    }, do: async (r) => {
      await r.click('[data-scoring-kpi-rows] [aria-label="Add KPI below CALL SETUP TIME [s] in this category"]'); await wait(900);
      newKpi = await r.evaluate(`[...document.querySelectorAll('[data-scoring-kpi-rows] tr[data-kpi-code]')].filter((row) => row.querySelector('textarea')?.value === 'New KPI').map((row) => row.dataset.kpiCode).pop()`);
      const row = `[data-scoring-kpi-rows] tr[data-kpi-code="${newKpi}"]`;
      await retype(r, `${row} textarea[aria-label^="KPI label for"]`, NEW_KPI);
      await retype(r, `${await newKpiRow(r)} input[aria-label^="Type of KPI for"]`, 'Diff');
      await r.hover(`${await newKpiRow(r)} select[aria-label^="Scoring direction for"]`); await wait(700);
      await retype(r, `${await newKpiRow(r)} input[aria-label^="low KPI threshold for"]`, '90');
      await retype(r, `${await newKpiRow(r)} input[aria-label^="medium KPI threshold for"]`, '98');
      await retype(r, `${await newKpiRow(r)} input[aria-label^="high KPI threshold for"]`, '100');
    } },
    { say: {
      en: "In its formula, it reads the Voice CDRs and counts the calls set up within five seconds, among the classic and multi RAB calls. Then I give it six points... and the weights of the environment update right away.",
      es: 'En su fórmula, lee los CDRs de Voice y cuenta las llamadas establecidas en cinco segundos o menos, entre las llamadas clásicas y multi RAB. Después le doy seis puntos… y los pesos del entorno se actualizan al momento.',
      fr: "Dans sa formule, il lit les CDRs Voice et compte les appels établis en cinq secondes ou moins, parmi les appels classiques et multi RAB. Puis je lui donne six points… et les poids de l'environnement se mettent à jour aussitôt.",
      de: 'In seiner Formel liest er die Voice-CDRs und zählt die Anrufe, die in höchstens fünf Sekunden aufgebaut werden, unter den klassischen und Multi-RAB-Anrufen. Dann gebe ich ihm sechs Punkte… und die Gewichte der Umgebung aktualisieren sich sofort.',
      it: "Nella sua formula, legge i CDR Voice e conta le chiamate instaurate entro cinque secondi, tra le chiamate classiche e multi RAB. Poi gli do sei punti… e i pesi dell'ambiente si aggiornano subito.",
      pt: 'Na fórmula, lê os CDRs de Voice e conta as chamadas estabelecidas em cinco segundos ou menos, entre as chamadas clássicas e multi RAB. Depois dou-lhe seis pontos… e os pesos do ambiente atualizam-se logo.',
    }, do: async (r) => {
      let row = await newKpiRow(r);
      await r.click(`${row} .scoring-config-calculation-edit`); await wait(900);
      await choose(r, `${row} select[aria-label^="Source kind for"]`, 'Voice');
      row = await newKpiRow(r);
      await retype(r, `${row} textarea[aria-label^="Formula for"]`, '100 * SUM(Call_Setup_Time <= 5) / COUNT(Call_Status)');
      await retype(r, `${row} textarea[aria-label^="Filter rules for"]`, '{"Session_Type": ["CALL", "MultiRAB CALL"], "Call_Status": ["Completed", "Dropped"]}');
      await wait(600); await r.click(`${row} .scoring-config-calculation-close`); await wait(600);
      row = await newKpiRow(r);
      await retype(r, `${row} input[aria-label^="Maximum points for"]`, '6');
      await r.evaluate(`document.querySelector('${row} input[aria-label^="Maximum points for"]').dispatchEvent(new Event('change', { bubbles: true }))`);
      row = await newKpiRow(r);
      await wait(900); await r.hover(`${row} .scoring-config-weight`).catch(() => r.hover(`${row} input[aria-label^="Maximum points for"]`)); await wait(900);
    } },
    { say: {
      en: "Save Methodology checks everything and keeps it, with all its environments and KPIs. From now on, I can choose it in Scoring and GAP Analysis... and compare it with the shipped one.",
      es: 'Save Methodology lo comprueba todo y lo guarda, con todos sus entornos y KPIs. A partir de ahora, puedo elegirla en Scoring and GAP Analysis… y compararla con la original.',
      fr: "Save Methodology vérifie tout et l'enregistre, avec tous ses environnements et KPIs. Désormais, je peux la choisir dans Scoring and GAP Analysis… et la comparer avec celle fournie.",
      de: 'Save Methodology prüft alles und speichert sie, mit allen Umgebungen und KPIs. Ab jetzt kann ich sie in Scoring and GAP Analysis auswählen… und mit der mitgelieferten vergleichen.',
      it: 'Save Methodology controlla tutto e la salva, con tutti i suoi ambienti e KPI. Da ora posso sceglierla in Scoring and GAP Analysis… e confrontarla con quella fornita.',
      pt: 'O Save Methodology verifica tudo e guarda-a, com todos os ambientes e KPIs. A partir de agora, posso escolhê-la no Scoring and GAP Analysis… e compará-la com a original.',
    }, do: async (r) => {
      await r.click('.scoring-config-actions [data-scoring-kpi-save]'); await wait(1500);
      await r.hover('[data-scoring-kpi-status]').catch(() => {}); await wait(1200);
    } },
    { section: { title: 'Exports and the AI Assistant', text: 'What the reports show, and what the assistant knows' },
      do: async (r) => { await r.evaluate(scrollToElement('#scoring-export-panels', 240)); } },
    { say: {
      en: "Scoring Export Panels choose which panels of Scoring and GAP Analysis go into the PowerPoint and Word reports, tab by tab... and for each panel, whether it shows every operator or just the Focus operators.",
      es: 'Scoring Export Panels elige qué paneles de Scoring and GAP Analysis van a los informes de PowerPoint y Word, pestaña a pestaña… y para cada panel, si muestra todos los operadores o solo los Focus.',
      fr: "Scoring Export Panels choisit quels panneaux de Scoring and GAP Analysis vont dans les rapports PowerPoint et Word, onglet par onglet… et pour chaque panneau, s'il montre tous les opérateurs ou seulement les opérateurs Focus.",
      de: 'Scoring Export Panels wählen, welche Panels aus Scoring and GAP Analysis in die PowerPoint- und Word-Berichte kommen, Tab für Tab… und für jedes Panel, ob es alle Betreiber oder nur die Focus-Betreiber zeigt.',
      it: 'Scoring Export Panels sceglie quali pannelli di Scoring and GAP Analysis vanno nei report PowerPoint e Word, scheda per scheda… e per ogni pannello, se mostra tutti gli operatori o solo quelli Focus.',
      pt: 'O Scoring Export Panels escolhe que painéis do Scoring and GAP Analysis entram nos relatórios de PowerPoint e Word, separador a separador… e, para cada painel, se mostra todos os operadores ou só os Focus.',
    }, do: async (r) => { await r.scroll(300); await r.hover('#scoring-export-panels input[type="checkbox"], #scoring-export-panels [role="switch"]'); await wait(800); await r.hover('#scoring-export-panels button, #scoring-export-panels label', 'Focus Operators'); await wait(800); await r.scroll(500); } },
    { say: {
      en: "And the AI Assistant Glossary teaches the assistant the words of the team: what a region, a label or a term means here. I can add a new term in a moment.",
      es: 'Y el AI Assistant Glossary enseña al asistente las palabras del equipo: qué significa aquí una región, una etiqueta o un término. Puedo añadir un término nuevo en un momento.',
      fr: "Et l'AI Assistant Glossary apprend à l'assistant les mots de l'équipe : ce que signifie ici une région, une étiquette ou un terme. Je peux ajouter un nouveau terme en un instant.",
      de: 'Und das AI Assistant Glossary bringt dem Assistenten die Begriffe des Teams bei: was eine Region, ein Label oder ein Wort hier bedeutet. Einen neuen Begriff füge ich im Handumdrehen hinzu.',
      it: "E l'AI Assistant Glossary insegna all'assistente le parole del team: cosa significa qui una regione, un'etichetta o un termine. Posso aggiungere un nuovo termine in un attimo.",
      pt: 'E o AI Assistant Glossary ensina ao assistente as palavras da equipa: o que significa aqui uma região, uma etiqueta ou um termo. Posso acrescentar um termo novo num instante.',
    }, do: async (r) => {
      await r.evaluate(scrollToElement('#assistant-glossary', 240)); await wait(600);
      await r.hover('#assistant-glossary textarea'); await wait(700);
      await r.click('#assistant-glossary .create-dialog-open', 'New term'); await wait(900);
      await r.type('.create-dialog-panel input[name="term"]', 'Weekly drive');
      await r.type('.create-dialog-panel textarea', 'A short drive of the Weekly CDRs during a campaign.');
      await wait(800); await r.click('.create-dialog-panel button', 'Cancel');
    } },
    { say: {
      en: "So that's Workspace Config: set up once, when the workspace is new... and from then on, every module shows the same names, colours and order, and scores the same way.",
      es: 'Eso es Workspace Config: se prepara una vez, cuando el workspace es nuevo… y desde entonces, cada módulo muestra los mismos nombres, colores y orden, y puntúa de la misma forma.',
      fr: "Voilà Workspace Config : on le règle une fois, quand le workspace est nouveau… et dès lors, chaque module affiche les mêmes noms, couleurs et ordre, et note de la même façon.",
      de: 'Das ist Workspace Config: einmal eingerichtet, wenn der Workspace neu ist… und ab dann zeigt jedes Modul dieselben Namen, Farben und Reihenfolge und bewertet auf dieselbe Weise.',
      it: 'Questo è Workspace Config: si imposta una volta, quando il workspace è nuovo… e da lì in poi ogni modulo mostra gli stessi nomi, colori e ordine, e assegna i punteggi allo stesso modo.',
      pt: 'Isto é o Workspace Config: prepara-se uma vez, quando o workspace é novo… e a partir daí, cada módulo mostra os mesmos nomes, cores e ordem, e pontua da mesma forma.',
    }, do: async (r) => { await r.scrollTop(); } },
  ],
};
