// Nodes, in Super Admin: the servers of this portal, with their workspaces and how their contact goes (src/modules/nodes).
(() => {
  const panel = document.querySelector('[data-nodes-panel]');
  if (!panel) return;
  const find = (name) => panel.querySelector(`[data-nodes-${name}]`);
  const LABELS = {online: 'Online', offline: 'Not answering', waiting: 'Waiting for its first call', off: 'Off'};

  const problem = (message) => {
    const box = find('error');
    box.textContent = message || '';
    box.hidden = !message;
  };
  const ask = async (method, path = '', body) => {
    const response = await fetch(`/api/super-admin/nodes${path}`, {
      method, headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined,
    });
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof answer.detail === 'string' ? answer.detail : 'The change could not be made.');
    return answer;
  };
  const ago = (seconds) => seconds == null ? '' : seconds < 90 ? `${seconds} s ago` : seconds < 5400 ? `${Math.round(seconds / 60)} min ago`
    : seconds < 172800 ? `${Math.round(seconds / 3600)} h ago` : `${Math.round(seconds / 86400)} days ago`;
  const size = (bytes) => bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
  const element = (tag, text = '', className = '') => {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  };

  const showSecret = (node, secret) => {
    find('secret').hidden = false;
    find('secret-name').textContent = node.name;
    find('secret-text').textContent = [`DTA_PORTAL_URL=${location.origin}`, `DTA_NODE_CLIENT_ID=${node.client_id}`, `DTA_NODE_SECRET=${secret}`].join('\n');
    find('secret').scrollIntoView({block: 'nearest'});
  };

  const act = (label, work, className = 'admin-secondary-button') => {
    const button = element('button', label, className);
    button.type = 'button';
    button.addEventListener('click', async () => {
      problem('');
      button.disabled = true;
      try {
        await work();
        await load();
      } catch (error) {
        problem(error.message);
      } finally {
        button.disabled = false;
      }
    });
    return button;
  };

  const card = (node) => {
    const box = element('article', '', `nodes-card is-${node.status}`);
    const head = document.createElement('header');
    head.append(element('h3', node.name), element('small', [LABELS[node.status] || node.status,
      node.status === 'waiting' || node.status === 'off' ? '' : ago(node.seconds_since_seen), node.version ? `v${node.version}` : ''].filter(Boolean).join(' · ')));
    const address = element('p');
    const link = element('a', node.url);
    link.href = node.url;
    link.target = '_blank';
    link.rel = 'noopener';
    address.append(link);
    const workspaces = node.workspaces.map((item) => `${item.name} (${size(item.size_bytes)})`).join(', ');
    const state = node.state || {};
    const figures = [['CPU', state.cpu_percent], ['memory', state.memory_percent], ['disk', state.disk_percent]]
      .filter(([, value]) => value != null).map(([label, value]) => `${label} ${Math.round(value)}%`);
    if (state.users != null) figures.push(`${state.users} users`);
    const foot = document.createElement('footer');
    foot.append(
      act('Change address', async () => {
        const url = window.prompt(`Address of ${node.name}`, node.url);
        if (url && url !== node.url) await ask('PUT', `/${node.node_id}`, {url});
      }),
      act('New secret', async () => {
        if (!window.confirm(`Give ${node.name} a new secret? It stops reaching the portal until the new one is in its settings.`)) return;
        const answer = await ask('POST', `/${node.node_id}/secret`);
        showSecret(answer.node, answer.secret);
      }),
      act(node.active ? 'Turn off' : 'Turn on', async () => {
        if (node.active && !window.confirm(`Turn ${node.name} off? Nobody enters it through this portal until it is on again.`)) return;
        await ask('PUT', `/${node.node_id}`, {active: !node.active});
      }),
      act('Remove', async () => {
        if (window.confirm(`Remove ${node.name} from this portal? Its workspaces stay whole on that server, but nobody enters them through here.`)) {
          await ask('DELETE', `/${node.node_id}`);
        }
      }, 'admin-secondary-button danger'),
    );
    box.append(head, address, element('p', workspaces ? `Workspaces: ${workspaces}` : 'No workspaces yet'));
    if (figures.length) box.append(element('p', figures.join(' · ')));
    box.append(foot);
    return box;
  };

  const options = (select, items) => {
    const chosen = select.value;
    select.replaceChildren(...items.map(([value, label]) => new Option(label, value)));
    if (items.some(([value]) => value === chosen)) select.value = chosen;
  };

  // The workspaces of every server, where each can go, the moves made and the copies they left here.
  const showMoves = (answer) => {
    const online = answer.nodes.filter((node) => node.status === 'online');
    const names = Object.fromEntries([['portal', 'This server'], ...answer.nodes.map((node) => [node.node_id, node.name])]);
    find('moves').hidden = !online.length && !answer.moves.length;
    options(find('move-workspace'), [...answer.here.map((item) => [item.uid, `${item.name} · This server`]),
      ...online.flatMap((node) => node.workspaces.map((item) => [item.uid, `${item.name} · ${node.name}`]))]);
    options(find('move-target'), [['portal', 'This server'], ...online.map((node) => [node.node_id, node.name])]);
    find('moves-list').replaceChildren(...answer.moves.slice(0, 8).map((move) => element('li',
      [move.name, `${names[move.source] || move.source} → ${names[move.target] || move.target}`, move.step,
        move.size_bytes ? size(move.size_bytes) : '', move.detail].filter(Boolean).join(' · '), `is-${move.status}`)));
  };

  const showCopies = (copies) => {
    find('copies').hidden = !copies.length;
    find('copies-list').replaceChildren(...copies.map((copy) => {
      const row = element('li', copy.name);
      row.append(act('Delete this copy', async () => {
        if (!window.confirm(`Delete the copy of ${copy.name} left on this server, with its files? It cannot be undone. The workspace itself is on its new server.`)) return;
        const response = await fetch(`/api/super-admin/moves/copies/${copy.uid}`, {method: 'DELETE'});
        if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || 'The copy could not be deleted.');
      }, 'admin-secondary-button danger'));
      return row;
    }));
  };

  async function load() {
    const answer = await ask('GET');
    showCopies(answer.copies);
    find('portal').hidden = Boolean(answer.node);
    find('node').hidden = !answer.node;
    if (answer.node) {
      const told = answer.node.seconds_since_answer;
      find('pill').textContent = answer.node.error ? 'Portal not answering' : 'Node';
      find('node-state').textContent = `Portal: ${answer.node.portal} · ${answer.node.error || (told == null ? 'not asked yet by this process' : `answered ${ago(told)}`)}`;
      return;
    }
    const online = answer.nodes.filter((node) => node.status === 'online').length;
    find('pill').textContent = answer.nodes.length ? `${online} of ${answer.nodes.length} online` : 'Only this server';
    find('empty').hidden = answer.nodes.length > 0;
    find('list').replaceChildren(...answer.nodes.map(card));
    showMoves(answer);
  }

  find('new').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    problem('');
    try {
      const answer = await ask('POST', '', {name: form.elements.namedItem('name').value, url: form.elements.namedItem('url').value});
      form.reset();
      await load();
      showSecret(answer.node, answer.secret);
    } catch (error) {
      problem(error.message);
    }
  });
  find('move').addEventListener('submit', async (event) => {
    event.preventDefault();
    problem('');
    const [workspace, target] = [find('move-workspace'), find('move-target')];
    const label = (select) => select.selectedOptions[0]?.textContent || '';
    if (!window.confirm(`Move ${label(workspace)} to ${label(target)}? Nobody can use it until the move ends.`)) return;
    try {
      const response = await fetch('/api/super-admin/moves', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({uid: workspace.value, target: target.value}),
      });
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || 'The move could not begin.');
      await load();
    } catch (error) {
      problem(error.message);
    }
  });
  find('secret-copy').addEventListener('click', () => navigator.clipboard?.writeText(find('secret-text').textContent));
  load().catch((error) => problem(error.message));
  window.setInterval(() => {
    if (!document.hidden && panel.open) load().catch(() => {});
  }, 10000);
})();
