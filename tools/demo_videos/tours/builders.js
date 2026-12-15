// The demo of Builders: Chart Builder and Query Builder (see recorder.js). Each step says its line (English, with the
// subtitles in other languages) while it does what it shows; a `section` step shows the title card of a section.

// Ticks the newest NSA Data CDRs of the list of CDRs (by campaign and stage, newest first), each found by its name.
async function tickNewestNsaData(r, box, count) {
  const names = await r.evaluate(`[...document.querySelectorAll(${JSON.stringify(box)})].filter((el) => el.closest('label').offsetParent)
    .map((el) => el.getAttribute('aria-label') || '').filter((name) => /Data_NSA/i.test(name)).slice(0, ${count})`);
  if (names.length < count) throw new Error(`Not enough NSA Data CDRs in the list: ${names.join(', ')}`);
  for (const name of names) await r.click(`label.query-builder-dataset-option:has(input[aria-label="${name}"])`);
}

// Sends a field of the Chart Builder to a shelf, as a person does: search it, click it, choose the shelf.
async function fieldToShelf(r, field, shelf) {
  await r.evaluate(`(() => { const input = document.querySelector('.ds-cb-search'); input.value = ''; input.dispatchEvent(new Event('input', { bubbles: true })); })()`);
  await r.type('.ds-cb-search', field);
  await r.click('.ds-cb-field', field);
  await r.click('.ds-design-menu button', shelf);
  await r.settle();
}

// Chooses a value in one of the app's own dropdowns (a select opens its list below the field).
async function choose(r, select, option) {
  await r.click(select);
  await r.click('.native-select-menu .native-select-option', option);
}

module.exports = {
  id: 'builders',
  title: 'Builders',
  order: 10,
  accent: '#B85B20',
  start: '/chart-builder',
  cover: { kicker: 'Module demo', text: 'Chart Builder and Query Builder: your own charts and your own questions, straight on the CDRs.' },
  steps: [
    { say: {
      en: "Hi! Let me show you Builders. It's two tools in one menu: Chart Builder, to draw any chart from the CDRs in a few clicks... and Query Builder, to ask the CDRs anything with SQL.",
      es: '¡Hola! Te enseño Builders. Son dos herramientas en un mismo menú: Chart Builder, para dibujar cualquier gráfico de los CDR en unos pocos clics… y Query Builder, para preguntar lo que quieras a los CDR con SQL.',
      fr: "Bonjour ! Je vous montre Builders. Ce sont deux outils dans un même menu : Chart Builder, pour tracer n'importe quel graphique à partir des CDR en quelques clics… et Query Builder, pour interroger les CDR en SQL.",
      de: 'Hallo! Ich zeige dir Builders. Das sind zwei Werkzeuge in einem Menü: Chart Builder, um mit wenigen Klicks jedes Diagramm aus den CDRs zu zeichnen… und Query Builder, um die CDRs mit SQL alles zu fragen.',
      it: 'Ciao! Ti mostro Builders. Sono due strumenti in un unico menu: Chart Builder, per disegnare qualsiasi grafico dai CDR in pochi clic… e Query Builder, per chiedere ai CDR qualunque cosa in SQL.',
      pt: 'Olá! Vou mostrar-te os Builders. São duas ferramentas no mesmo menu: o Chart Builder, para desenhar qualquer gráfico a partir dos CDR em poucos cliques… e o Query Builder, para perguntar o que quiseres aos CDR com SQL.',
    }, do: async (r) => { await r.hover('.module-tab-chart-builder'); await r.hover('[data-chart-builder-type]'); } },

    { section: { title: 'Chart Builder', text: 'Any chart, from any CDR, in a few clicks' },
      do: async (r) => { await r.evaluate('window.scrollTo(0, 380)'); } },
    { say: {
      en: "First, I pick the CDR type, Data here... and the CDRs I want to look at. I'll take the two latest NSA campaigns.",
      es: 'Primero elijo el tipo de CDR, aquí Data… y los CDR que quiero ver. Me quedo con las dos últimas campañas NSA.',
      fr: "D'abord, je choisis le type de CDR, ici Data… puis les CDR à analyser. Je prends les deux dernières campagnes NSA.",
      de: 'Zuerst wähle ich den CDR-Typ, hier Data… und die CDRs, die ich ansehen will. Ich nehme die beiden neuesten NSA-Kampagnen.',
      it: 'Per prima cosa scelgo il tipo di CDR, qui Data… e i CDR che voglio guardare. Prendo le ultime due campagne NSA.',
      pt: 'Primeiro escolho o tipo de CDR, aqui Data… e os CDR que quero ver. Fico com as duas últimas campanhas NSA.',
    }, do: async (r) => {
      await r.hover('[data-chart-builder-type]');
      await r.waitFor('.query-builder-dataset-option');
      await tickNewestNsaData(r, '.query-builder-dataset-option input', 2);
      await r.settle();
    } },
    { say: {
      en: "Now the fields. I search for the mean data rate... click it, and send it to Measure. Then Operator goes to Columns, so each operator gets its own colour.",
      es: 'Ahora los campos. Busco la velocidad media de datos… hago clic y la mando a Measure. Luego Operator va a Columns, así cada operador tiene su propio color.',
      fr: "Maintenant les champs. Je cherche le débit moyen… je clique dessus et je l'envoie dans Measure. Puis Operator va dans Columns, pour que chaque opérateur ait sa couleur.",
      de: 'Jetzt die Felder. Ich suche die mittlere Datenrate… klicke darauf und schicke sie nach Measure. Dann kommt Operator in Columns, so bekommt jeder Betreiber seine eigene Farbe.',
      it: 'Ora i campi. Cerco la velocità media dei dati… ci clicco e la mando in Measure. Poi Operator va in Columns, così ogni operatore ha il suo colore.',
      pt: 'Agora os campos. Procuro a velocidade média de dados… clico e envio-a para Measure. Depois o Operator vai para Columns, para cada operador ter a sua cor.',
    }, do: async (r) => {
      await fieldToShelf(r, 'Mean_Data_Rate', 'Measure');
      await fieldToShelf(r, 'Operator', 'Columns');
      await r.waitFor('.ds-cb-shelf.is-columns_split .ds-cb-shelf-items:not(.is-empty)');
    } },
    { say: {
      en: "And there it is: a CDF per operator, drawn as I build it. I can point at the curves to read any value.",
      es: 'Y ahí está: una CDF por operador, dibujada mientras la construyo. Puedo pasar el ratón por las curvas para leer cualquier valor.',
      fr: "Et voilà : une CDF par opérateur, tracée au fur et à mesure. Je peux survoler les courbes pour lire n'importe quelle valeur.",
      de: 'Und da ist sie: eine CDF pro Betreiber, gezeichnet während ich sie baue. Ich kann über die Kurven fahren und jeden Wert ablesen.',
      it: 'Ed eccola: una CDF per operatore, disegnata mentre la costruisco. Posso passare sulle curve per leggere qualsiasi valore.',
      pt: 'E aqui está: uma CDF por operador, desenhada à medida que a construo. Posso passar o rato pelas curvas para ler qualquer valor.',
    }, do: async (r) => {
      await r.evaluate("document.querySelector('.ds-cb-host')?.scrollIntoView({ block: 'start' }); window.scrollBy(0, -260)");
      await r.hover('.ds-design-types-tab');
    } },
    { say: {
      en: "Want another view? The Chart Type tab offers every type... and greys out the ones that don't fit these fields. Let me switch to median bars.",
      es: '¿Quieres otra vista? La pestaña Chart Type ofrece todos los tipos… y atenúa los que no encajan con estos campos. Cambio a barras de mediana.',
      fr: "Envie d'une autre vue ? L'onglet Chart Type propose tous les types… et grise ceux qui ne conviennent pas à ces champs. Je passe aux barres de médiane.",
      de: 'Lieber eine andere Ansicht? Der Reiter Chart Type bietet alle Typen… und graut die aus, die nicht zu diesen Feldern passen. Ich wechsle zu Median-Balken.',
      it: "Vuoi un'altra vista? La scheda Chart Type offre tutti i tipi… e oscura quelli che non vanno bene con questi campi. Passo alle barre della mediana.",
      pt: 'Queres outra vista? O separador Chart Type oferece todos os tipos… e esbate os que não servem para estes campos. Mudo para barras de mediana.',
    }, do: async (r) => {
      await r.click('.ds-design-types-tab');
      await r.hover('.ds-design-types .ds-cb-types button', 'Box Plot');
      await r.click('.ds-design-types .ds-cb-types button', 'Median Vertical Bars');
      await r.settle();
    } },
    { say: {
      en: "I give it a proper title... and in Format I can change colours, labels, legend and axes. Nothing here touches any report.",
      es: 'Le pongo un título como es debido… y en Format puedo cambiar colores, etiquetas, leyenda y ejes. Nada de esto toca ningún informe.',
      fr: "Je lui donne un vrai titre… et dans Format je peux changer les couleurs, les étiquettes, la légende et les axes. Rien ici ne touche aux rapports.",
      de: 'Ich gebe ihm einen richtigen Titel… und unter Format kann ich Farben, Beschriftungen, Legende und Achsen ändern. Nichts davon berührt einen Bericht.',
      it: 'Gli do un titolo come si deve… e in Format posso cambiare colori, etichette, legenda e assi. Niente di tutto questo tocca i report.',
      pt: 'Dou-lhe um título a sério… e em Format posso mudar cores, rótulos, legenda e eixos. Nada disto mexe em nenhum relatório.',
    }, do: async (r) => {
      await r.evaluate(`(() => { const input = document.querySelector('.ds-cb-title input, input[value="Ad-hoc chart"]'); if (input) { input.select(); } })()`);
      await r.evaluate(`(() => { const input = document.querySelector('.ds-cb-title input, input[value="Ad-hoc chart"]'); if (input) { input.value = ''; input.dispatchEvent(new Event('input', { bubbles: true })); } })()`);
      await r.type('.ds-cb-title input', 'Median data rate per operator');
      await r.key('Enter');
      await r.click('.ds-cb-host button', 'Format');
      await r.scroll(300);
      await r.click('.ds-cb-host button', 'Data');
    } },
    { say: {
      en: "And when a chart is worth keeping, Add to PPT Design or Template puts it, with its format, on a slide of a PowerPoint design.",
      es: 'Y cuando un gráfico merece la pena, Add to PPT Design or Template lo lleva, con su formato, a una diapositiva de un diseño de PowerPoint.',
      fr: "Et quand un graphique vaut la peine d'être gardé, Add to PPT Design or Template le place, avec son format, sur une diapositive d'un design PowerPoint.",
      de: 'Und wenn ein Diagramm es wert ist, legt Add to PPT Design or Template es mitsamt Format auf eine Folie eines PowerPoint-Designs.',
      it: 'E quando un grafico vale la pena tenerlo, Add to PPT Design or Template lo mette, con il suo formato, su una slide di un design PowerPoint.',
      pt: 'E quando um gráfico vale a pena, o Add to PPT Design or Template coloca-o, com o formato, num diapositivo de um design de PowerPoint.',
    }, do: async (r) => { await r.hover('.ds-cb-add'); } },

    { section: { title: 'Query Builder', text: 'Ask the CDRs anything, without writing SQL… or with it' },
      do: async (r) => { await r.goto('/query-builder'); await r.evaluate('window.scrollTo(0, 420)'); } },
    { say: {
      en: "Query Builder starts the same way: I tick the CDRs to query. Let me take the latest NSA Data CDR.",
      es: 'Query Builder empieza igual: marco los CDR que quiero consultar. Me quedo con el último CDR de Data NSA.',
      fr: "Query Builder commence de la même façon : je coche les CDR à interroger. Je prends le dernier CDR Data NSA.",
      de: 'Query Builder beginnt genauso: Ich hake die CDRs an, die ich abfragen will. Ich nehme den neuesten NSA-Data-CDR.',
      it: "Query Builder parte allo stesso modo: spunto i CDR da interrogare. Prendo l'ultimo CDR Data NSA.",
      pt: 'O Query Builder começa da mesma forma: marco os CDR a consultar. Fico com o último CDR de Data NSA.',
    }, do: async (r) => {
      await tickNewestNsaData(r, '[data-sql-dataset-check]', 1);
      await r.settle();
    } },
    { say: {
      en: "In Assistance Mode I don't write any SQL. I choose the fields to show... operator, city, test name and the failure category.",
      es: 'En Assistance Mode no escribo nada de SQL. Elijo los campos que quiero ver… operador, ciudad, nombre del test y la categoría del fallo.',
      fr: "En Assistance Mode, je n'écris pas de SQL. Je choisis les champs à afficher… opérateur, ville, nom du test et catégorie d'échec.",
      de: 'Im Assistance Mode schreibe ich kein SQL. Ich wähle die anzuzeigenden Felder… Betreiber, Stadt, Testname und die Fehlerkategorie.',
      it: "In Assistance Mode non scrivo SQL. Scelgo i campi da mostrare… operatore, città, nome del test e categoria dell'errore.",
      pt: 'No Assistance Mode não escrevo SQL nenhum. Escolho os campos a mostrar… operador, cidade, nome do teste e a categoria da falha.',
    }, do: async (r) => {
      await r.click('.multiselect-trigger', 'selected');
      for (const field of ['Operator', 'City', 'Test_Name', 'Failure_Category']) await r.click('.multiselect-menu .multiselect-option', field);
      await r.click('.multiselect-trigger', 'selected');
    } },
    { say: {
      en: "Then a filter: Test Result... is... Failed. See how the SQL preview below writes itself as I go?",
      es: 'Luego un filtro: Test Result… es… Failed. ¿Ves cómo la vista previa del SQL de abajo se va escribiendo sola?',
      fr: "Puis un filtre : Test Result… est… Failed. Vous voyez l'aperçu SQL en dessous s'écrire tout seul ?",
      de: 'Dann ein Filter: Test Result… ist… Failed. Siehst du, wie sich die SQL-Vorschau darunter von selbst schreibt?',
      it: "Poi un filtro: Test Result… è… Failed. Vedi come l'anteprima SQL qui sotto si scrive da sola?",
      pt: 'Depois um filtro: Test Result… é… Failed. Vês como a pré-visualização do SQL lá em baixo se escreve sozinha?',
    }, do: async (r) => {
      await r.click('[data-sql-add-filter]');
      await choose(r, '[data-sql-filter-field]', 'Test_Result');
      await r.type('[data-sql-filter-value]', 'Failed');
      await r.hover('[data-sql-editor]');
    } },
    { say: {
      en: "I run it... and here are the failed tests, a page at a time. Each column can be filtered, and Copy or Export CSV takes the result to Excel.",
      es: 'Lo ejecuto… y aquí están los tests fallidos, página a página. Cada columna se puede filtrar, y Copy o Export CSV llevan el resultado a Excel.',
      fr: "Je l'exécute… et voici les tests en échec, page par page. Chaque colonne peut être filtrée, et Copy ou Export CSV envoient le résultat vers Excel.",
      de: 'Ich führe sie aus… und hier sind die fehlgeschlagenen Tests, Seite für Seite. Jede Spalte lässt sich filtern, und Copy oder Export CSV bringen das Ergebnis nach Excel.',
      it: "La eseguo… ed ecco i test falliti, una pagina alla volta. Ogni colonna si può filtrare, e Copy o Export CSV portano il risultato in Excel.",
      pt: 'Executo-a… e aqui estão os testes falhados, uma página de cada vez. Cada coluna pode ser filtrada, e o Copy ou o Export CSV levam o resultado para o Excel.',
    }, do: async (r) => {
      await r.click('[data-sql-run]');
      await r.waitFor('[data-sql-results] table tbody tr', 60000);
      await r.settle();
      await r.evaluate("document.querySelector('[data-sql-results]').scrollIntoView({ block: 'start' }); window.scrollBy(0, -300)");
      await r.scroll(300);
      await r.hover('[data-sql-export]');
    } },
    { section: { title: 'SQL Mode', text: 'Your own SQL, read-only and safe' },
      do: async (r) => { await r.evaluate("document.querySelector('[data-sql-mode=\"sql\"]').scrollIntoView({ block: 'center' })"); } },
    { say: {
      en: "For anything the form can't do, there's SQL Mode. It's read-only, so nothing can break. Let me count the failures per operator and city.",
      es: 'Para todo lo que el formulario no puede hacer, está SQL Mode. Es de solo lectura, así que no se puede romper nada. Voy a contar los fallos por operador y ciudad.',
      fr: "Pour tout ce que le formulaire ne sait pas faire, il y a SQL Mode. C'est en lecture seule, donc rien ne peut casser. Je compte les échecs par opérateur et par ville.",
      de: 'Für alles, was das Formular nicht kann, gibt es den SQL Mode. Er ist schreibgeschützt, es kann also nichts kaputtgehen. Ich zähle die Fehler pro Betreiber und Stadt.',
      it: 'Per tutto ciò che il modulo non sa fare, c’è SQL Mode. È in sola lettura, quindi non si può rompere niente. Conto i fallimenti per operatore e città.',
      pt: 'Para tudo o que o formulário não faz, há o SQL Mode. É só de leitura, por isso nada se estraga. Vou contar as falhas por operador e cidade.',
    }, do: async (r) => {
      await r.click('[data-sql-mode="sql"]');
      await r.evaluate(`(() => { const editor = document.querySelector('[data-sql-editor]'); editor.scrollIntoView({ block: 'center' }); editor.value = ''; editor.dispatchEvent(new Event('input', { bubbles: true })); })()`);
      await r.type('[data-sql-editor]', "SELECT Operator, City, COUNT(*) AS failed FROM selected_data WHERE Test_Result = 'Failed' GROUP BY Operator, City ORDER BY failed DESC");
    } },
    { say: {
      en: "Run... and the worst places come first. That's exactly the kind of quick question I'd ask before a meeting.",
      es: 'Ejecutar… y los peores sitios salen primero. Es justo el tipo de pregunta rápida que me hago antes de una reunión.',
      fr: "J'exécute… et les pires endroits sortent en premier. C'est exactement le genre de question rapide que je pose avant une réunion.",
      de: 'Ausführen… und die schlechtesten Orte kommen zuerst. Genau so eine schnelle Frage stelle ich mir vor einem Meeting.',
      it: 'Eseguo… e i posti peggiori escono per primi. È proprio il tipo di domanda veloce che mi faccio prima di una riunione.',
      pt: 'Executar… e os piores sítios aparecem primeiro. É mesmo o tipo de pergunta rápida que faço antes de uma reunião.',
    }, do: async (r) => {
      await r.click('[data-sql-run]');
      await r.waitFor('[data-sql-results] table tbody tr', 60000);
      await r.settle();
      await r.evaluate("document.querySelector('[data-sql-results]').scrollIntoView({ block: 'start' }); window.scrollBy(0, -300)");
      await r.hover('[data-sql-results] table tbody tr');
    } },
    { say: {
      en: "I'll keep it: a name, and Save query. Saved queries stay in the workspace for everyone, ready to load and run again.",
      es: 'Me la guardo: un nombre y Save query. Las consultas guardadas quedan en el espacio de trabajo para todos, listas para cargarlas y volver a ejecutarlas.',
      fr: "Je la garde : un nom, et Save query. Les requêtes enregistrées restent dans l'espace de travail pour tout le monde, prêtes à être rechargées et relancées.",
      de: 'Die behalte ich: ein Name und Save query. Gespeicherte Abfragen bleiben für alle im Workspace, bereit zum Laden und erneuten Ausführen.',
      it: 'La tengo: un nome e Save query. Le query salvate restano nel workspace per tutti, pronte da caricare e rieseguire.',
      pt: 'Vou guardá-la: um nome e Save query. As consultas guardadas ficam no workspace para todos, prontas a carregar e executar de novo.',
    }, do: async (r) => {
      await r.type('[data-sql-name]', 'Failed tests per operator and city');
      await r.click('[data-sql-save]');
      await r.settle();
      await r.evaluate("document.querySelector('[data-sql-load]')?.scrollIntoView({ block: 'center' })");
      await r.hover('[data-sql-load]');
    } },
    { say: {
      en: "So that's Builders: Chart Builder to see your data your way, and Query Builder to ask it anything, in a couple of minutes.",
      es: 'Eso es Builders: Chart Builder para ver tus datos a tu manera y Query Builder para preguntarles lo que quieras, en un par de minutos.',
      fr: "Voilà Builders : Chart Builder pour voir vos données à votre façon, et Query Builder pour leur demander n'importe quoi, en quelques minutes.",
      de: 'Das sind die Builders: Chart Builder, um deine Daten so zu sehen, wie du willst, und Query Builder, um sie in ein paar Minuten alles zu fragen.',
      it: 'Questo è Builders: Chart Builder per vedere i tuoi dati a modo tuo e Query Builder per chiedere loro qualsiasi cosa, in un paio di minuti.',
      pt: 'Isto é o Builders: o Chart Builder para ver os teus dados à tua maneira e o Query Builder para lhes perguntar o que quiseres, em poucos minutos.',
    }, do: async (r) => { await r.scrollTop(); } },
  ],
};
