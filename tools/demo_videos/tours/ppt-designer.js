// The demo of PPT Designer (see recorder.js): the library of PPT Designs and PPT Templates, a Design created from a
// template, its Scope & Filters, the viewer with live charts, comments, the on-screen Designer and Generate PPT.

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
    if (box.top > 120 && box.bottom < innerHeight - 60) return false;
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return true;
  })()`);
  if (far) await wait(1500);
};
const tap = async (r, selector, text) => { await bring(r, selector, text); await r.click(selector, text); };
// Clicks until what it opens shows (a click while the page was still busy may not reach it).
const tapUntil = async (r, selector, shown, tries = 4) => {
  for (let attempt = 0; attempt < tries; attempt += 1) {
    await tap(r, selector);
    for (let i = 0; i < 16; i += 1) {
      if (await r.evaluate(`[...document.querySelectorAll(${JSON.stringify(shown)})].some((el) => el.getBoundingClientRect().height > 0)`)) return;
      await wait(500);
    }
  }
};
const point = async (r, selector, text) => { await bring(r, selector, text); await r.hover(selector, text); };
// Waits until the slides of the open Design are drawn (its slide chooser names the slide shown).
const slidesReady = async (r, seconds = 180) => {
  for (let i = 0; i < seconds; i += 1) {
    const ready = await r.evaluate("(() => { const picker = document.querySelector('.ds-slide-picker-trigger'); const busy = document.querySelector('#ds-preparing:not([hidden])'); return !!picker && /·/.test(picker.innerText) && !(busy && busy.getBoundingClientRect().height > 0); })()");
    if (ready) return;
    await wait(1000);
  }
};
const DESIGN = 'Network Review Deck';
const TEMPLATE = 'DT Analyzer - All Supported Chart Types';

module.exports = {
  id: 'ppt-designer',
  title: 'PPT Designer',
  order: 8,
  accent: '#7751B9',
  start: '/ppt-designer',
  cover: { kicker: 'Module demo', text: 'PowerPoint decks built on screen from your CDRs: live charts, a Designer like Tableau, and exports in the background.' },
  // A Design this tour made in an earlier recording on the same instance goes, so its name is free again.
  prepare: async (r) => {
    await r.goto('/ppt-designer');
    await r.evaluate(`(async () => {
      const ids = [...document.querySelectorAll('tr')].filter((row) => row.querySelector('input')?.value === '${DESIGN}')
        .map((row) => row.querySelector('[data-design-view-id]')?.dataset.designViewId).filter(Boolean);
      for (const id of ids) await fetch('/api/ppt-designer/' + id, { method: 'DELETE', credentials: 'same-origin' });
      return ids.length;
    })()`);
  },
  steps: [
    { say: {
      en: "Hi! Let me show you PPT Designer. It's where I build my PowerPoint decks straight from the CDRs... every chart is live on screen, I can change any slide like in PowerPoint, and when it looks right, I export it.",
      es: '¡Hola! Te enseño PPT Designer. Aquí construyo mis presentaciones de PowerPoint directamente a partir de los CDRs… cada gráfico está vivo en pantalla, puedo cambiar cualquier diapositiva como en PowerPoint y, cuando queda bien, la exporto.',
      fr: "Bonjour ! Je vous présente PPT Designer. C'est ici que je construis mes présentations PowerPoint directement à partir des CDRs… chaque graphique est vivant à l'écran, je peux modifier n'importe quelle diapositive comme dans PowerPoint, et quand c'est bon, je l'exporte.",
      de: 'Hallo! Ich zeige dir PPT Designer. Hier baue ich meine PowerPoint-Präsentationen direkt aus den CDRs… jedes Diagramm ist live auf dem Bildschirm, ich kann jede Folie wie in PowerPoint ändern, und wenn alles passt, exportiere ich sie.',
      it: 'Ciao! Ti mostro PPT Designer. Qui costruisco le mie presentazioni PowerPoint direttamente dai CDR… ogni grafico è vivo sullo schermo, posso cambiare qualsiasi slide come in PowerPoint e, quando va bene, la esporto.',
      pt: 'Olá! Vou mostrar-te o PPT Designer. É aqui que construo as minhas apresentações PowerPoint diretamente a partir dos CDRs… cada gráfico está vivo no ecrã, posso mudar qualquer diapositivo como no PowerPoint e, quando fica bem, exporto-o.',
    }, do: async (r) => { await point(r, '#ds-create-open'); await r.scroll(350); } },

    { section: { title: 'PPT Designs', text: 'Your library of decks' },
      do: async (r) => { await r.evaluate("(() => { const el = document.querySelector('#ds-templates-open'); window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 260); return true; })()"); } },
    { say: {
      en: "This is the library of PPT Designs. Each row is a Design: its name, the NR Mode it reads, NSA, SA or both... and the PPT Template it follows. From here I view it, edit it, generate its PowerPoint, duplicate it or export it. And the theme, up in the bar, colours every chart and title, here and in the PowerPoint.",
      es: 'Esta es la biblioteca de PPT Designs. Cada fila es un Design: su nombre, el NR Mode que lee, NSA, SA o ambos… y la PPT Template que sigue. Desde aquí lo veo, lo edito, genero su PowerPoint, lo duplico o lo exporto. Y el tema, arriba en la barra, da color a cada gráfico y título, aquí y en el PowerPoint.',
      fr: "Voici la bibliothèque des PPT Designs. Chaque ligne est un Design : son nom, le NR Mode qu'il lit, NSA, SA ou les deux… et la PPT Template qu'il suit. D'ici, je le vois, je le modifie, je génère son PowerPoint, je le duplique ou je l'exporte. Et le thème, en haut dans la barre, colore chaque graphique et chaque titre, ici et dans le PowerPoint.",
      de: 'Das ist die Bibliothek der PPT Designs. Jede Zeile ist ein Design: sein Name, der NR Mode, den es liest, NSA, SA oder beides… und die PPT Template, der es folgt. Von hier aus sehe ich es an, bearbeite es, erzeuge sein PowerPoint, dupliziere oder exportiere es. Und das Theme oben in der Leiste färbt jedes Diagramm und jeden Titel, hier und im PowerPoint.',
      it: "Questa è la libreria dei PPT Designs. Ogni riga è un Design: il nome, l'NR Mode che legge, NSA, SA o entrambi… e la PPT Template che segue. Da qui lo vedo, lo modifico, genero il suo PowerPoint, lo duplico o lo esporto. E il tema, in alto nella barra, colora ogni grafico e titolo, qui e nel PowerPoint.",
      pt: 'Esta é a biblioteca de PPT Designs. Cada linha é um Design: o nome, o NR Mode que lê, NSA, SA ou ambos… e a PPT Template que segue. Daqui vejo-o, edito-o, gero o seu PowerPoint, duplico-o ou exporto-o. E o tema, lá em cima na barra, dá cor a cada gráfico e título, aqui e no PowerPoint.',
    }, do: async (r) => {
      await point(r, '.ds-design-nr-mode-select');
      await point(r, '.ds-design-template-select');
      await point(r, '.ds-design-view');
      await point(r, '.ds-design-ppt');
    } },
    { say: {
      en: "The PPT Templates are the slides behind the Designs. One template serves any number of Designs, in any NR Mode... and when I change a template, every Design that follows it changes too. Each one can be edited on screen, or as a table with Find and Replace, and exported as a CSV.",
      es: 'Las PPT Templates son las diapositivas detrás de los Designs. Una plantilla sirve a cualquier número de Designs, en cualquier NR Mode… y cuando cambio una plantilla, cambian también todos los Designs que la siguen. Cada una se puede editar en pantalla, o como tabla con Buscar y reemplazar, y exportar como CSV.',
      fr: "Les PPT Templates sont les diapositives derrière les Designs. Un modèle sert à autant de Designs qu'on veut, dans n'importe quel NR Mode… et quand je change un modèle, tous les Designs qui le suivent changent aussi. Chacun se modifie à l'écran, ou sous forme de tableau avec Rechercher et remplacer, et s'exporte en CSV.",
      de: 'Die PPT Templates sind die Folien hinter den Designs. Eine Vorlage dient beliebig vielen Designs, in jedem NR Mode… und wenn ich eine Vorlage ändere, ändern sich alle Designs, die ihr folgen. Jede lässt sich auf dem Bildschirm bearbeiten, oder als Tabelle mit Suchen und Ersetzen, und als CSV exportieren.',
      it: 'Le PPT Templates sono le slide dietro i Designs. Un modello serve un numero qualsiasi di Designs, in qualsiasi NR Mode… e quando cambio un modello, cambiano anche tutti i Designs che lo seguono. Ognuno si modifica sullo schermo, o come tabella con Trova e sostituisci, e si esporta in CSV.',
      pt: 'As PPT Templates são os diapositivos por trás dos Designs. Um modelo serve qualquer número de Designs, em qualquer NR Mode… e quando mudo um modelo, mudam também todos os Designs que o seguem. Cada um pode ser editado no ecrã, ou como tabela com Localizar e substituir, e exportado em CSV.',
    }, do: async (r) => {
      await tap(r, '#ds-templates-open');
      await r.waitFor('.ds-templates-dialog');
      await wait(1200);
      await point(r, '.ds-templates-dialog tbody tr');
      await wait(1500);
      await r.key('Escape');
      await wait(500);
      await r.evaluate("(() => { const close = [...document.querySelectorAll('.ds-templates-dialog button')].find((button) => button.innerText.trim() === '×' && button.getBoundingClientRect().height > 0); if (close) close.click(); return true; })()");
    } },

    { section: { title: 'Create a Design', text: 'From a template, in seconds' },
      do: async (r) => { await r.evaluate("(() => { const el = document.querySelector('#ds-create-open'); window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 300); return true; })()"); } },
    { say: {
      en: "Let me create a new Design. I give it a name, choose the NR Mode... and pick its template from the gallery, where each template shows its first slides.",
      es: 'Voy a crear un Design nuevo. Le pongo un nombre, elijo el NR Mode… y escojo su plantilla en la galería, donde cada plantilla muestra sus primeras diapositivas.',
      fr: "Je crée un nouveau Design. Je lui donne un nom, je choisis le NR Mode… et je prends son modèle dans la galerie, où chaque modèle montre ses premières diapositives.",
      de: 'Ich lege ein neues Design an. Ich gebe ihm einen Namen, wähle den NR Mode… und suche seine Vorlage in der Galerie aus, wo jede Vorlage ihre ersten Folien zeigt.',
      it: 'Creo un nuovo Design. Gli do un nome, scelgo l’NR Mode… e prendo il suo modello dalla galleria, dove ogni modello mostra le sue prime slide.',
      pt: 'Vou criar um Design novo. Dou-lhe um nome, escolho o NR Mode… e escolho o modelo na galeria, onde cada modelo mostra os primeiros diapositivos.',
    }, do: async (r) => {
      await tap(r, '#ds-create-open');
      await r.waitFor('#ds-new-name');
      await r.evaluate("(() => { const input = document.querySelector('#ds-new-name'); input.value = ''; input.dispatchEvent(new Event('input', { bubbles: true })); return true; })()");
      await r.type('#ds-new-name', DESIGN);
      await point(r, '#ds-new-nr-mode');
      await tap(r, '#ds-new-template-gallery');
      await r.waitFor('.ds-template-gallery-card');
      await wait(800);
      await point(r, '.ds-template-gallery-card', 'NetCheck CDR Report');
    } },
    { say: {
      en: "I'll take the one with every chart type... and Create. A new Design opens straight on its Scope and Filters.",
      es: 'Me quedo con la que tiene todos los tipos de gráfico… y Create. Un Design nuevo se abre directamente en su Scope y sus filtros.',
      fr: "Je prends celui qui a tous les types de graphiques… et Create. Un nouveau Design s'ouvre directement sur son Scope et ses filtres.",
      de: 'Ich nehme die mit allen Diagrammtypen… und Create. Ein neues Design öffnet sich direkt mit Scope und Filtern.',
      it: 'Prendo quello con tutti i tipi di grafico… e Create. Un nuovo Design si apre direttamente su Scope e filtri.',
      pt: 'Fico com o que tem todos os tipos de gráfico… e Create. Um Design novo abre logo no seu Scope e filtros.',
    }, do: async (r) => {
      await tap(r, `.ds-template-gallery-card[data-value="${TEMPLATE}"]`);
      await wait(600);
      await tap(r, '#ds-create');
      await r.waitFor('#ds-scope', 180000);
      await wait(1500);
    } },

    { section: { title: 'Scope and Filters', text: 'Which CDRs every slide reads' },
      do: async (r) => { await r.waitFor('#ds-scope', 180000); } },
    { say: {
      en: "On the left, the Scope: compare operators, or vendors. Below it, the CDRs this Design uses, by type. They come from the NR Mode and the Campaign filter... so Latest 2 campaigns always follows the newest ones.",
      es: 'A la izquierda, el Scope: comparar operadores o vendors. Debajo, los CDRs que usa este Design, por tipo. Salen del NR Mode y del filtro Campaign… así Latest 2 campaigns siempre sigue a las más recientes.',
      fr: "À gauche, le Scope : comparer des opérateurs, ou des vendors. En dessous, les CDRs que ce Design utilise, par type. Ils viennent du NR Mode et du filtre Campaign… donc Latest 2 campaigns suit toujours les plus récentes.",
      de: 'Links der Scope: Betreiber oder Vendors vergleichen. Darunter die CDRs, die dieses Design nutzt, nach Typ. Sie ergeben sich aus dem NR Mode und dem Campaign-Filter… so folgt Latest 2 campaigns immer den neuesten.',
      it: "A sinistra, lo Scope: confrontare operatori o vendor. Sotto, i CDR che usa questo Design, per tipo. Vengono dall'NR Mode e dal filtro Campaign… così Latest 2 campaigns segue sempre le più recenti.",
      pt: 'À esquerda, o Scope: comparar operadores ou vendors. Por baixo, os CDRs que este Design usa, por tipo. Vêm do NR Mode e do filtro Campaign… assim o Latest 2 campaigns segue sempre as mais recentes.',
    }, do: async (r) => {
      await point(r, '#ds-scope');
      await point(r, '#ds-auto-cdrs');
      await r.waitFor('.multiselect-trigger', 90000);
      await tap(r, '.multiselect-trigger', 'Latest 2');
      await wait(1800);
      // Escape would close the whole panel: the list closes with its own button.
      await tap(r, '.multiselect-trigger', 'Latest 2');
      await wait(500);
    } },
    { say: {
      en: "Then the default filters: dates, operators, vendors, cities... and any extra filter I want. I close the panel, and the slides are drawn from those CDRs in a few seconds.",
      es: 'Luego los filtros por defecto: fechas, operadores, vendors, ciudades… y cualquier filtro extra que quiera. Cierro el panel, y las diapositivas se dibujan con esos CDRs en unos segundos.',
      fr: "Ensuite les filtres par défaut : dates, opérateurs, vendors, villes… et tout filtre supplémentaire que je veux. Je ferme le panneau, et les diapositives se dessinent avec ces CDRs en quelques secondes.",
      de: 'Dann die Standardfilter: Daten, Betreiber, Vendors, Städte… und jeder zusätzliche Filter, den ich möchte. Ich schließe das Panel, und die Folien werden in wenigen Sekunden aus diesen CDRs gezeichnet.',
      it: 'Poi i filtri predefiniti: date, operatori, vendor, città… e qualsiasi filtro in più che voglio. Chiudo il pannello, e le slide si disegnano da quei CDR in pochi secondi.',
      pt: 'Depois os filtros por defeito: datas, operadores, vendors, cidades… e qualquer filtro extra que queira. Fecho o painel, e os diapositivos desenham-se a partir desses CDRs em poucos segundos.',
    }, do: async (r) => {
      await point(r, '.multiselect-trigger', 'All values');
      await point(r, '#ds-add-filter');
      await tap(r, '#ds-filter-close');
      await slidesReady(r);
    } },

    { section: { title: 'View PPT', text: 'Live charts on 16:9 slides' },
      do: async (r) => {
        await slidesReady(r);
        await r.evaluate("(() => { const thumb = document.querySelector('.ds-slide-thumbnail[data-slide-index=\"1\"]'); if (thumb) thumb.click(); return true; })()");
        await wait(2500);
      } },
    { say: {
      en: "Every slide keeps its 16:9 layout, with the slides listed on the left. These charts aren't pictures: they're drawn live from the CDRs. Each one has its tools. Let me open this histogram larger.",
      es: 'Cada diapositiva mantiene su formato 16:9, con las diapositivas listadas a la izquierda. Estos gráficos no son imágenes: se dibujan en vivo a partir de los CDRs. Cada uno tiene sus herramientas. Voy a abrir este histograma en grande.',
      fr: "Chaque diapositive garde son format 16:9, avec la liste des diapositives à gauche. Ces graphiques ne sont pas des images : ils sont dessinés en direct à partir des CDRs. Chacun a ses outils. J'ouvre cet histogramme en grand.",
      de: 'Jede Folie behält ihr 16:9-Layout, links die Liste der Folien. Diese Diagramme sind keine Bilder: Sie werden live aus den CDRs gezeichnet. Jedes hat seine Werkzeuge. Ich öffne dieses Histogramm groß.',
      it: 'Ogni slide mantiene il formato 16:9, con le slide elencate a sinistra. Questi grafici non sono immagini: sono disegnati dal vivo dai CDR. Ognuno ha i suoi strumenti. Apro questo istogramma in grande.',
      pt: 'Cada diapositivo mantém o formato 16:9, com a lista dos diapositivos à esquerda. Estes gráficos não são imagens: são desenhados ao vivo a partir dos CDRs. Cada um tem as suas ferramentas. Vou abrir este histograma em grande.',
    }, do: async (r) => {
      await point(r, '.ds-slide-thumbnail[data-slide-index="1"]');
      await point(r, '#ds-charts article.ds-chart');
      await mark(r, "document.querySelectorAll('#ds-charts article.ds-chart')[2]", 'histogram');
      await point(r, '[data-demo="histogram"]');
      await tap(r, '[data-demo="histogram"] .ds-chart-expand');
      await r.waitFor('#ds-chart-expanded-close');
      await wait(1500);
    } },
    { say: {
      en: "Here I can zoom, move through the charts of the deck... and View dataset shows the exact rows behind a chart, after every filter, ready to download.",
      es: 'Aquí puedo hacer zoom, recorrer los gráficos de la presentación… y View dataset muestra las filas exactas detrás de un gráfico, después de todos los filtros, listas para descargar.',
      fr: "Ici je peux zoomer, parcourir les graphiques de la présentation… et View dataset montre les lignes exactes derrière un graphique, après tous les filtres, prêtes à télécharger.",
      de: 'Hier kann ich zoomen, durch die Diagramme der Präsentation blättern… und View dataset zeigt die genauen Zeilen hinter einem Diagramm, nach allen Filtern, bereit zum Herunterladen.',
      it: 'Qui posso fare zoom, scorrere i grafici della presentazione… e View dataset mostra le righe esatte dietro un grafico, dopo tutti i filtri, pronte da scaricare.',
      pt: 'Aqui posso fazer zoom, percorrer os gráficos da apresentação… e o View dataset mostra as linhas exatas por trás de um gráfico, depois de todos os filtros, prontas a descarregar.',
    }, do: async (r) => {
      await tap(r, '#ds-chart-expanded-next');
      await wait(1500);
      await tap(r, '#ds-chart-expanded-data');
      await r.waitFor('#ds-data-close');
      await wait(2500);
      await tap(r, '#ds-data-close');
      await wait(500);
      await tap(r, '#ds-chart-expanded-close');
      await wait(600);
    } },
    { say: {
      en: 'Slides with a comments area carry my comments too, and they end up in the PowerPoint. These two buttons generate comments from the figures of the charts, for this slide or for all of them... and Presentation plays the deck like a slideshow.',
      es: 'Las diapositivas con zona de comentarios llevan también mis comentarios, y acaban en el PowerPoint. Estos dos botones generan comentarios a partir de las cifras de los gráficos, para esta diapositiva o para todas… y Presentation reproduce la presentación como un pase de diapositivas.',
      fr: 'Les diapositives avec une zone de commentaires portent aussi mes commentaires, et ils finissent dans le PowerPoint. Ces deux boutons génèrent des commentaires à partir des chiffres des graphiques, pour cette diapositive ou pour toutes… et Presentation lance la présentation en diaporama.',
      de: 'Folien mit Kommentarbereich tragen auch meine Kommentare, und die landen im PowerPoint. Diese zwei Schaltflächen erzeugen Kommentare aus den Zahlen der Diagramme, für diese Folie oder für alle… und Presentation spielt die Präsentation als Diashow ab.',
      it: "Le slide con un'area commenti portano anche i miei commenti, e finiscono nel PowerPoint. Questi due pulsanti generano commenti dai numeri dei grafici, per questa slide o per tutte… e Presentation riproduce la presentazione come una proiezione.",
      pt: 'Os diapositivos com zona de comentários levam também os meus comentários, e acabam no PowerPoint. Estes dois botões geram comentários a partir dos números dos gráficos, para este diapositivo ou para todos… e o Presentation reproduz a apresentação como um diaporama.',
    }, do: async (r) => {
      await point(r, '#ds-comment-generate');
      await wait(600);
      await point(r, '#ds-comment-generate-all');
      await wait(600);
      await point(r, '#ds-presentation');
      await wait(600);
      await point(r, '#ds-next');
    } },

    { section: { title: 'The Designer', text: 'Lay it out like PowerPoint, build it like Tableau' },
      do: async (r) => { await r.evaluate("document.querySelector('#ds-design').click(); true"); await wait(2500); } },
    { say: {
      en: "Open Designer turns the viewer into a slide editor. A change can stay in this Design only... or go to its template, for every Design that follows it. Let me pick the histogram on the second slide. On the slide itself I can add slides, change the layout, merge places, and add KPI cards, text boxes or pictures.",
      es: 'Open Designer convierte el visor en un editor de diapositivas. Un cambio puede quedarse solo en este Design… o ir a su plantilla, para todos los Designs que la siguen. Elijo el histograma de la segunda diapositiva. En la propia diapositiva puedo añadir diapositivas, cambiar el diseño, unir huecos y añadir tarjetas KPI, cuadros de texto o imágenes.',
      fr: "Open Designer transforme la visionneuse en éditeur de diapositives. Un changement peut rester dans ce Design seulement… ou aller dans son modèle, pour tous les Designs qui le suivent. Je prends l'histogramme de la deuxième diapositive. Sur la diapositive même, je peux ajouter des diapositives, changer la mise en page, fusionner des emplacements, et ajouter des cartes KPI, des zones de texte ou des images.",
      de: 'Open Designer macht aus dem Viewer einen Folien-Editor. Eine Änderung kann nur in diesem Design bleiben… oder in die Vorlage gehen, für alle Designs, die ihr folgen. Ich wähle das Histogramm auf der zweiten Folie. Direkt auf der Folie kann ich Folien hinzufügen, das Layout ändern, Plätze zusammenführen und KPI-Karten, Textfelder oder Bilder einfügen.',
      it: "Open Designer trasforma il visualizzatore in un editor di slide. Una modifica può restare solo in questo Design… o andare nel modello, per tutti i Designs che lo seguono. Scelgo l'istogramma della seconda slide. Sulla slide stessa posso aggiungere slide, cambiare il layout, unire spazi e aggiungere schede KPI, caselle di testo o immagini.",
      pt: 'O Open Designer transforma o visualizador num editor de diapositivos. Uma alteração pode ficar só neste Design… ou ir para o modelo, para todos os Designs que o seguem. Escolho o histograma do segundo diapositivo. No próprio diapositivo posso juntar diapositivos, mudar o layout, unir espaços e acrescentar cartões KPI, caixas de texto ou imagens.',
    }, do: async (r) => {
      await point(r, '.ds-design-scope', 'This Design');
      await point(r, '.ds-design-scope', 'Template');
      await tap(r, '.ds-design-slide', 'Distribution');
      await wait(2500);
      await tap(r, '#ds-design-panel button', 'Histogram Bars');
      await wait(2000);
    } },
    { say: {
      en: "The panel works like Tableau: the measure, rows, columns, legend and filters of the chart. And Chart Type, on the edge of the chart, shows every type there is... I'll switch it to a box plot, and it's drawn again at once.",
      es: 'El panel funciona como Tableau: la medida, filas, columnas, leyenda y filtros del gráfico. Y Chart Type, en el borde del gráfico, muestra todos los tipos que hay… lo cambio a un diagrama de caja, y se vuelve a dibujar al momento.',
      fr: "Le panneau fonctionne comme Tableau : la mesure, les lignes, les colonnes, la légende et les filtres du graphique. Et Chart Type, au bord du graphique, montre tous les types disponibles… je le passe en boîte à moustaches, et il se redessine aussitôt.",
      de: 'Das Panel funktioniert wie Tableau: Kennzahl, Zeilen, Spalten, Legende und Filter des Diagramms. Und Chart Type am Rand des Diagramms zeigt alle Typen… ich stelle auf einen Boxplot um, und er wird sofort neu gezeichnet.',
      it: 'Il pannello funziona come Tableau: la misura, le righe, le colonne, la legenda e i filtri del grafico. E Chart Type, sul bordo del grafico, mostra tutti i tipi… lo cambio in un box plot, e si ridisegna subito.',
      pt: 'O painel funciona como o Tableau: a medida, as linhas, as colunas, a legenda e os filtros do gráfico. E o Chart Type, na borda do gráfico, mostra todos os tipos… mudo-o para um box plot, e volta a desenhar-se logo.',
    }, do: async (r) => {
      await point(r, '#ds-design-panel .ds-cb-pill-label', 'Mean_Data_Rate');
      await point(r, '#ds-design-panel .ds-cb-pill-label', 'Campaign');
      await tap(r, '.ds-design-types-tab');
      await r.waitFor('.ds-cb-type-button');
      await wait(1500);
      await tap(r, '.ds-cb-type-button[data-type="Box Plot"]');
      await wait(3000);
    } },
    { say: {
      en: "Format changes colours, legend, labels and axes, right on the chart. I can undo anything... and nothing is kept until I save. This time I'll just discard it.",
      es: 'Format cambia colores, leyenda, etiquetas y ejes, directamente sobre el gráfico. Puedo deshacer cualquier cosa… y nada se guarda hasta que lo salvo. Esta vez simplemente lo descarto.',
      fr: "Format change les couleurs, la légende, les étiquettes et les axes, directement sur le graphique. Je peux tout annuler… et rien n'est gardé tant que je n'enregistre pas. Cette fois, je l'abandonne simplement.",
      de: 'Format ändert Farben, Legende, Beschriftungen und Achsen direkt am Diagramm. Ich kann alles rückgängig machen… und nichts wird behalten, bis ich speichere. Diesmal verwerfe ich es einfach.',
      it: 'Format cambia colori, legenda, etichette e assi, direttamente sul grafico. Posso annullare tutto… e niente viene salvato finché non salvo. Questa volta lo scarto e basta.',
      pt: 'O Format muda cores, legenda, etiquetas e eixos, diretamente no gráfico. Posso desfazer tudo… e nada fica guardado até eu gravar. Desta vez simplesmente descarto.',
    }, do: async (r) => {
      await tap(r, '#ds-design-panel button', 'Format');
      await wait(2000);
      await r.scroll(300, '#ds-design-panel');
      await point(r, '.ds-design-tool', 'Undo');
      await tap(r, '.ds-design-action', 'Discard');
      await wait(1000);
      await r.evaluate("(() => { const confirm = [...document.querySelectorAll('.confirm-panel button, dialog[open] button')].find((button) => /^(Discard|Yes|Confirm)/i.test(button.innerText.trim()) && button.getBoundingClientRect().height > 0 && !button.classList.contains('ds-design-action')); if (confirm) confirm.click(); return true; })()");
      await wait(1500);
      await tap(r, '#ds-design');
      await wait(2000);
      await r.evaluate("(() => { const confirm = [...document.querySelectorAll('.confirm-panel button, dialog[open] button')].find((button) => /^(Discard|Close|Yes)/i.test(button.innerText.trim()) && button.getBoundingClientRect().height > 0 && !button.id); if (confirm) confirm.click(); return true; })()");
    } },

    { section: { title: 'Generate PPT', text: 'A PowerPoint that keeps the design' },
      do: async (r) => { await slidesReady(r, 60); } },
    { say: {
      en: 'When the deck is ready, Generate PPT. If I want, it also writes generated comments on the slides that have none... From the library, I can even export with another selection than the saved one. The PowerPoint keeps the layouts, the charts, the titles and my comments.',
      es: 'Cuando la presentación está lista, Generate PPT. Si quiero, también escribe comentarios generados en las diapositivas que no tienen… Desde la biblioteca incluso puedo exportar con otra selección distinta de la guardada. El PowerPoint conserva los diseños, los gráficos, los títulos y mis comentarios.',
      fr: "Quand la présentation est prête, Generate PPT. Si je veux, il écrit aussi des commentaires générés sur les diapositives qui n'en ont pas… Depuis la bibliothèque, je peux même exporter avec une autre sélection que celle enregistrée. Le PowerPoint garde les mises en page, les graphiques, les titres et mes commentaires.",
      de: 'Wenn die Präsentation fertig ist, Generate PPT. Auf Wunsch schreibt es auch erzeugte Kommentare auf die Folien, die keine haben… Aus der Bibliothek kann ich sogar mit einer anderen Auswahl als der gespeicherten exportieren. Das PowerPoint behält Layouts, Diagramme, Titel und meine Kommentare.',
      it: 'Quando la presentazione è pronta, Generate PPT. Se voglio, scrive anche commenti generati sulle slide che non ne hanno… Dalla libreria posso persino esportare con una selezione diversa da quella salvata. Il PowerPoint mantiene layout, grafici, titoli e i miei commenti.',
      pt: 'Quando a apresentação está pronta, Generate PPT. Se quiser, também escreve comentários gerados nos diapositivos que não têm… A partir da biblioteca posso até exportar com outra seleção diferente da guardada. O PowerPoint mantém os layouts, os gráficos, os títulos e os meus comentários.',
    }, do: async (r) => {
      const confirmFind = "[...document.querySelectorAll('.confirm-panel')].find((panel) => panel.getBoundingClientRect().height > 0 && /Generate a PowerPoint/.test(panel.innerText))";
      for (let attempt = 0; attempt < 4 && !(await r.evaluate(`!!(${confirmFind})`)); attempt += 1) {
        await tap(r, '#ds-viewer-export-ppt');
        for (let i = 0; i < 10 && !(await r.evaluate(`!!(${confirmFind})`)); i += 1) await wait(500);
      }
      await mark(r, `(${confirmFind})?.querySelector('label')`, 'auto-comments');
      await point(r, '[data-demo="auto-comments"]');
      await wait(1200);
      await mark(r, `[...(${confirmFind}).querySelectorAll('button')].find((button) => button.innerText.trim() === 'Generate PPT')`, 'generate-ppt');
      await tap(r, '[data-demo="generate-ppt"]');
      await r.waitFor('#ds-ppt-progress-overlay', 60000);
      await wait(2500);
    } },
    { say: {
      en: "The export runs on the server, step by step. I don't have to wait: Run in Background closes this, and the job carries on even if I leave the page.",
      es: 'La exportación se ejecuta en el servidor, paso a paso. No tengo que esperar: Run in Background cierra esto, y el trabajo sigue aunque salga de la página.',
      fr: "L'export tourne sur le serveur, étape par étape. Je n'ai pas à attendre : Run in Background ferme ceci, et la tâche continue même si je quitte la page.",
      de: 'Der Export läuft Schritt für Schritt auf dem Server. Ich muss nicht warten: Run in Background schließt das hier, und der Job läuft weiter, auch wenn ich die Seite verlasse.',
      it: "L'esportazione gira sul server, passo dopo passo. Non devo aspettare: Run in Background chiude questa finestra, e il lavoro continua anche se lascio la pagina.",
      pt: 'A exportação corre no servidor, passo a passo. Não tenho de esperar: o Run in Background fecha isto, e o trabalho continua mesmo que saia da página.',
    }, do: async (r) => {
      await point(r, '#ds-ppt-progress-stage');
      await wait(2500);
      await tap(r, '#ds-ppt-progress-close');
      await wait(800);
    } },

    { section: { title: 'PPT Generation Jobs', text: 'Every export, ready to download' },
      do: async (r) => {
        await r.evaluate("(() => { const close = document.querySelector('#ds-viewer-close'); if (close) close.click(); return true; })()");
        await wait(1500);
        await r.evaluate("(() => { const el = document.querySelector('#ds-ppt-jobs-body') || document.querySelector('#ds-ppt-jobs-count'); if (el) window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 320); return true; })()");
      } },
    { say: {
      en: "PPT Generation Jobs lists every export: who made it, with which filters, its slides and charts, and its progress. When it's done, I download it from its row... or open its snapshot exactly as it was exported. And the Charts Panel finds any chart of those exports, as it was in the PowerPoint.",
      es: 'PPT Generation Jobs lista cada exportación: quién la hizo, con qué filtros, sus diapositivas y gráficos, y su progreso. Cuando termina, la descargo desde su fila… o abro su instantánea tal como se exportó. Y el Charts Panel encuentra cualquier gráfico de esas exportaciones, tal como quedó en el PowerPoint.',
      fr: "PPT Generation Jobs liste chaque export : qui l'a fait, avec quels filtres, ses diapositives et graphiques, et son avancement. Quand c'est fini, je le télécharge depuis sa ligne… ou j'ouvre son instantané tel qu'il a été exporté. Et le Charts Panel retrouve n'importe quel graphique de ces exports, tel qu'il était dans le PowerPoint.",
      de: 'PPT Generation Jobs listet jeden Export: wer ihn gemacht hat, mit welchen Filtern, seine Folien und Diagramme und seinen Fortschritt. Wenn er fertig ist, lade ich ihn aus seiner Zeile herunter… oder öffne seinen Snapshot genau so, wie er exportiert wurde. Und das Charts Panel findet jedes Diagramm dieser Exporte, so wie es im PowerPoint war.',
      it: "PPT Generation Jobs elenca ogni esportazione: chi l'ha fatta, con quali filtri, le slide e i grafici, e l'avanzamento. Quando ha finito, la scarico dalla sua riga… o apro la sua istantanea esattamente com'era. E il Charts Panel trova qualsiasi grafico di quelle esportazioni, così com'era nel PowerPoint.",
      pt: 'O PPT Generation Jobs lista cada exportação: quem a fez, com que filtros, os diapositivos e gráficos, e o progresso. Quando termina, descarrego-a da sua linha… ou abro o seu instantâneo exatamente como foi exportado. E o Charts Panel encontra qualquer gráfico dessas exportações, tal como ficou no PowerPoint.',
    }, do: async (r) => {
      await point(r, '#ds-ppt-jobs-body tr');
      await point(r, '.excel-column-filter-trigger', 'Status');
      await r.scroll(300);
    } },
    { say: {
      en: "And that's PPT Designer: decks that follow your templates, live charts you can explore, a Designer to change any slide... and PowerPoints generated in the background.",
      es: 'Y eso es PPT Designer: presentaciones que siguen tus plantillas, gráficos vivos que puedes explorar, un Designer para cambiar cualquier diapositiva… y PowerPoints generados en segundo plano.',
      fr: "Et voilà PPT Designer : des présentations qui suivent vos modèles, des graphiques vivants à explorer, un Designer pour changer n'importe quelle diapositive… et des PowerPoint générés en arrière-plan.",
      de: 'Und das ist PPT Designer: Präsentationen, die deinen Vorlagen folgen, Live-Diagramme zum Erkunden, ein Designer, um jede Folie zu ändern… und PowerPoints, die im Hintergrund erzeugt werden.',
      it: 'Ed ecco PPT Designer: presentazioni che seguono i tuoi modelli, grafici vivi da esplorare, un Designer per cambiare qualsiasi slide… e PowerPoint generati in background.',
      pt: 'E isto é o PPT Designer: apresentações que seguem os teus modelos, gráficos vivos para explorar, um Designer para mudar qualquer diapositivo… e PowerPoints gerados em segundo plano.',
    }, do: async (r) => { await r.scrollTop(); } },
  ],
};
