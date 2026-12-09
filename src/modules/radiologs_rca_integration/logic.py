"""The versions of the RCA logic of RadioLogs RCA (RadioLogs RCA → RCA Logic): kept, chosen, compared and edited in the tool.

The RCA logic is Yuri's scripts (stage 1, stage 2, merge, KMZ…), one folder per version: ``radiologs_rca/V1.1`` (his
version as he sent it), ``radiologs_rca/V1.2``… in the package of the image. The runner, the download and the
integration are not part of it.

- **Versions:** those of the image (the repository) and those published on this server (``<data>/radiologs-rca/logic/
  versions/<name>``, with their author, note and pull request) until the image brings them. Each workspace runs the one it
  chose in its settings (``latest`` by default: the highest version).
- **Editing** (its editors only: the super-admins and the users named in RCA Logic → Settings): one draft of the server,
  made from a version, edited file by file in the browser; **Validate** (the scripts compile and the pipeline starts);
  **Publish** as a new version (a new name: the versions are never changed), on this server at once and, with GitHub
  set, as a pull request adding its folder to the repository for approval: once merged, every deployment brings it.
- **Compare** two versions: their code (the differences file by file) and their results on days already processed
  (stage 2 of each version run again on the saved Consolidated_Dataset of those days, with the rules of the workspace).
"""
from __future__ import annotations

import base64
import csv
import difflib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

STATE_KEY = 'radiologs_rca_logic_v1'
PACKAGE_VERSIONS = Path(__file__).resolve().parent.parent / 'radiologs_rca' / 'radiologs_rca'
REPO_VERSIONS_PATH = 'src/modules/radiologs_rca/radiologs_rca'
PIPELINE_SCRIPT = 'radiologs_rca_cdr_pipeline.py'
STAGE2_SCRIPT = 'radiologs_rca_aggregation.py'
PIPELINE_SCRIPTS = (PIPELINE_SCRIPT, STAGE2_SCRIPT, 'radiologs_rca_merge_outputs.py')
# The files of a version edited in the browser (text). Its other files (the requirements, the guide) come with it.
EDITABLE_SUFFIXES = ('.py', '.txt', '.md', '.json')
EDITABLE_NAMES = ('VERSION',)
NOT_EDITABLE = ('requirements.txt',)
VERSION_NAME = re.compile(r'V\d+(\.\d+){1,3}')
MAX_FILE_BYTES = 2 * 1024 * 1024
LATEST = 'latest'
DEFAULTS: dict[str, Any] = {'editors': [], 'github': {'repository': 'jaimetur/DriveTestAnalyzer', 'base': '', 'token': ''}}
COMPARE_JOBS: dict[str, dict[str, Any]] = {}
COMPARE_LOCK = threading.Lock()


def now() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def root(data_dir: Path) -> Path:
    return Path(data_dir) / 'radiologs-rca' / 'logic'


def editable(name: str) -> bool:
    return (name.endswith(EDITABLE_SUFFIXES) or name in EDITABLE_NAMES) and name not in NOT_EDITABLE \
        and '/' not in name and '\\' not in name and not name.startswith('.')


def version_key(name: str) -> tuple:
    return tuple(int(part) for part in re.findall(r'\d+', name)) or (0,)


# --- settings ------------------------------------------------------------------------------------------------------

def stored(repository: Any) -> dict[str, Any]:
    try:
        data = json.loads(repository.get_application_state(STATE_KEY) or '{}')
    except ValueError:
        data = {}
    out = json.loads(json.dumps(DEFAULTS))
    out['editors'] = list(data.get('editors') or [])
    out['github'].update(data.get('github') or {})
    return out


def save_state(repository: Any, state: dict[str, Any]) -> None:
    repository.set_application_state(STATE_KEY, json.dumps(state))


def can_edit(user: Any, repository: Any) -> bool:
    """Super-admins and the users named editors of the RCA logic."""
    if getattr(user, 'role', '') == 'super-admin':
        return True
    names = {str(name).casefold() for name in stored(repository)['editors']}
    return str(getattr(user, 'username', '')).casefold() in names


def save_settings(repository: Any, config_dir: Path, form: dict[str, Any]) -> dict[str, Any]:
    """The editors and the GitHub repository of the pull requests (super-admins). An empty token keeps the saved one."""
    from src.modules.core import secret_store

    state = stored(repository)
    state['editors'] = sorted({item.strip() for item in re.split(r'[,;\n]', str(form.get('editors') or '')) if item.strip()},
                              key=str.casefold)
    repository_name = str(form.get('github_repository') or '').strip()
    if repository_name and repository_name.count('/') != 1:
        raise ValueError('The GitHub repository is owner/name, for example jaimetur/DriveTestAnalyzer.')
    state['github'].update(repository=repository_name, base=str(form.get('github_base') or '').strip())
    if form.get('clear_github_token'):
        state['github']['token'] = ''
    elif str(form.get('github_token') or '').strip():
        state['github']['token'] = secret_store.encrypt(config_dir, str(form['github_token']).strip())
    save_state(repository, state)
    return {'editors': state['editors'], 'github': {key: value for key, value in state['github'].items() if key != 'token'},
            'token_set': bool(state['github']['token'])}


# --- versions ------------------------------------------------------------------------------------------------------

def _files(folder: Path) -> dict[str, str]:
    """The editable files of a version folder with their text."""
    out = {}
    if folder.is_dir():
        for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
            if path.is_file() and editable(path.name):
                out[path.name] = path.read_text(encoding='utf-8', errors='replace')
    return out


def _server_dir(data_dir: Path, name: str) -> Path:
    return root(data_dir) / 'versions' / name


def versions(data_dir: Path) -> list[dict[str, Any]]:
    """Every version, newest first: those of the image (the repository) and those published on this server only."""
    found: dict[str, dict[str, Any]] = {}
    if PACKAGE_VERSIONS.is_dir():
        for path in PACKAGE_VERSIONS.iterdir():
            if (path / PIPELINE_SCRIPT).is_file():
                found[path.name] = {'name': path.name, 'in_image': True, 'on_server': False, 'author': '', 'note': '',
                                    'published_at': '', 'pull_request': None, 'changed': []}
    folder = root(data_dir) / 'versions'
    if folder.is_dir():
        for path in folder.iterdir():
            manifest = path / 'manifest.json'
            if not manifest.is_file():
                continue
            try:
                info = json.loads(manifest.read_text(encoding='utf-8'))
            except ValueError:
                continue
            entry = found.setdefault(path.name, {'name': path.name, 'in_image': False})
            entry.update({key: info.get(key) for key in ('author', 'note', 'published_at', 'pull_request', 'changed', 'base')},
                         on_server=True)
    return sorted(found.values(), key=lambda item: version_key(item['name']), reverse=True)


def latest(data_dir: Path) -> str:
    items = versions(data_dir)
    return items[0]['name'] if items else ''


def resolve(data_dir: Path, wanted: str | None) -> str:
    """The version a choice stands for (latest: the highest; an unknown one: the highest too)."""
    names = [item['name'] for item in versions(data_dir)]
    if wanted and wanted != LATEST and wanted in names:
        return wanted
    return names[0] if names else ''


def version_dir(data_dir: Path, name: str) -> Path:
    """The folder of a version: the image's when the image has it, else the server's."""
    image = PACKAGE_VERSIONS / name
    if (image / PIPELINE_SCRIPT).is_file():
        return image
    return _server_dir(data_dir, name) / 'files'


def version_files(data_dir: Path, name: str) -> dict[str, str]:
    return _files(version_dir(data_dir, name))


def code_diff(data_dir: Path, old: str, new: str) -> list[dict[str, Any]]:
    """The differences of the code of two versions, file by file (unified diff of each file that changed)."""
    before, after = version_files(data_dir, old), version_files(data_dir, new)
    out = []
    for name in sorted(set(before) | set(after), key=str.casefold):
        if before.get(name) == after.get(name):
            continue
        lines = list(difflib.unified_diff(before.get(name, '').splitlines(), after.get(name, '').splitlines(),
                                          fromfile=f'{old}/{name}', tofile=f'{new}/{name}', lineterm='', n=3))
        added = sum(1 for line in lines if line.startswith('+') and not line.startswith('+++'))
        removed = sum(1 for line in lines if line.startswith('-') and not line.startswith('---'))
        out.append({'file': name, 'status': 'added' if name not in before else 'removed' if name not in after else 'changed',
                    'added': added, 'removed': removed, 'lines': lines[2:]})
    return out


# --- draft ---------------------------------------------------------------------------------------------------------

def draft_dir(data_dir: Path) -> Path:
    return root(data_dir) / 'draft'


def _draft_meta(data_dir: Path) -> dict[str, Any]:
    path = root(data_dir) / 'draft.json'
    try:
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    except ValueError:
        return {}


def next_name(data_dir: Path) -> str:
    """The name proposed for a new version: the highest one with its last number plus one (V1.2 → V1.3)."""
    highest = latest(data_dir) or 'V1.0'
    numbers = list(version_key(highest))
    numbers[-1] += 1
    names = {item['name'] for item in versions(data_dir)}
    name = 'V' + '.'.join(map(str, numbers))
    while name in names:
        numbers[-1] += 1
        name = 'V' + '.'.join(map(str, numbers))
    return name


def start_draft(data_dir: Path, base: str, username: str) -> dict[str, Any]:
    """A new draft from a version (the draft there before is replaced)."""
    source = version_dir(data_dir, base)
    if not (source / PIPELINE_SCRIPT).is_file():
        raise ValueError(f'Version {base} not found.')
    discard_draft(data_dir)
    shutil.copytree(source, draft_dir(data_dir), ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '._*', '*.docx'))
    meta = {'base': base, 'name': next_name(data_dir), 'created_at': now(), 'created_by': username}
    (root(data_dir) / 'draft.json').write_text(json.dumps(meta), encoding='utf-8')
    return meta


def draft(data_dir: Path) -> dict[str, Any] | None:
    """The draft and what changed in it from its base version, or None."""
    meta = _draft_meta(data_dir)
    if not meta or not (draft_dir(data_dir) / PIPELINE_SCRIPT).is_file():
        return None
    files, base = _files(draft_dir(data_dir)), version_files(data_dir, meta['base'])
    changed = sorted(name for name in set(files) | set(base) if files.get(name) != base.get(name))
    return {'files': files, 'meta': meta, 'changed': changed}


def save_file(data_dir: Path, name: str, text: str, username: str) -> None:
    if not editable(name):
        raise ValueError(f'{name} cannot be edited here.')
    if len(text.encode('utf-8')) > MAX_FILE_BYTES:
        raise ValueError(f'{name} is larger than {MAX_FILE_BYTES // 1024 ** 2} MB.')
    meta = _draft_meta(data_dir)
    if not meta:
        raise ValueError('Start a draft from a version first.')
    if name.endswith('.json'):
        try:
            json.loads(text)
        except ValueError as exc:
            raise ValueError(f'{name} is not valid JSON: {exc}')
    (draft_dir(data_dir) / name).write_text(text.replace('\r\n', '\n'), encoding='utf-8')
    meta.update(updated_at=now(), updated_by=username)
    (root(data_dir) / 'draft.json').write_text(json.dumps(meta), encoding='utf-8')


def discard_draft(data_dir: Path) -> None:
    shutil.rmtree(draft_dir(data_dir), ignore_errors=True)
    (root(data_dir) / 'draft.json').unlink(missing_ok=True)


def draft_diff(data_dir: Path) -> list[dict[str, Any]]:
    current = draft(data_dir)
    if not current:
        return []
    before, after = version_files(data_dir, current['meta']['base']), current['files']
    out = []
    for name in current['changed']:
        lines = list(difflib.unified_diff(before.get(name, '').splitlines(), after.get(name, '').splitlines(),
                                          fromfile=f"{current['meta']['base']}/{name}", tofile=f'draft/{name}', lineterm='', n=3))
        out.append({'file': name, 'status': 'added' if name not in before else 'removed' if name not in after else 'changed',
                    'added': sum(1 for line in lines if line.startswith('+') and not line.startswith('+++')),
                    'removed': sum(1 for line in lines if line.startswith('-') and not line.startswith('---')),
                    'lines': lines[2:]})
    return out


def validate(folder: Path) -> list[dict[str, Any]]:
    """Every script compiles, and the scripts of the pipeline start with the Python of the tool (their imports work)."""
    checks = []
    for path in sorted(folder.glob('*.py')):
        result = subprocess.run([sys.executable, '-c', 'import sys; compile(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1], "exec")',
                                 str(path)], capture_output=True, text=True, timeout=120)
        checks.append({'check': f'{path.name} compiles', 'ok': result.returncode == 0,
                       'detail': (result.stderr or result.stdout).strip()[-1500:]})
    for name in PIPELINE_SCRIPTS:
        if not (folder / name).is_file():
            checks.append({'check': f'{name} is there', 'ok': False, 'detail': 'The pipeline needs it.'})
            continue
        result = subprocess.run([sys.executable, str(folder / name), '--help'], capture_output=True, text=True, timeout=180,
                                cwd=str(folder))
        checks.append({'check': f'{name} starts', 'ok': result.returncode == 0,
                       'detail': (result.stderr if result.returncode else '').strip()[-1500:]})
    config = folder / 'radiologs_rca_config.json'
    if config.is_file():
        try:
            json.loads(config.read_text(encoding='utf-8'))
            checks.append({'check': 'radiologs_rca_config.json is valid JSON', 'ok': True, 'detail': ''})
        except ValueError as exc:
            checks.append({'check': 'radiologs_rca_config.json is valid JSON', 'ok': False, 'detail': str(exc)})
    shutil.rmtree(folder / '__pycache__', ignore_errors=True)
    return checks


def publish(data_dir: Path, username: str, name: str, note: str) -> dict[str, Any]:
    """The draft as a new version of this server (a new name: versions are never changed). Refused when nothing changed
    or a check fails."""
    name = name.strip()
    if not VERSION_NAME.fullmatch(name):
        raise ValueError('The name of a version is V followed by its numbers, for example V1.3.')
    if name in {item['name'] for item in versions(data_dir)}:
        raise ValueError(f'Version {name} already exists: versions are never changed, give the new one another name.')
    if not note.strip():
        raise ValueError('Describe the change (it is the note of the version and of its pull request).')
    current = draft(data_dir)
    if not current:
        raise ValueError('There is no draft to publish.')
    if not current['changed']:
        raise ValueError('The draft has no change from its version.')
    (draft_dir(data_dir) / 'VERSION').write_text(name + '\n', encoding='utf-8')
    checks = validate(draft_dir(data_dir))
    failed = [item for item in checks if not item['ok']]
    if failed:
        raise ValueError('Not published: ' + '; '.join(f"{item['check']}: {item['detail'][:300]}" for item in failed))
    target = _server_dir(data_dir, name)
    shutil.copytree(draft_dir(data_dir), target / 'files', ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '._*'))
    base = current['meta']['base']
    # The files of the base version that are not edited here (its requirements) come with the new version.
    for path in version_dir(data_dir, base).iterdir():
        if path.is_file() and not editable(path.name) and path.suffix.lower() != '.docx' and not (target / 'files' / path.name).exists():
            shutil.copy2(path, target / 'files' / path.name)
    manifest = {'name': name, 'base': base, 'author': username, 'note': note.strip(), 'published_at': now(),
                'changed': sorted(set(current['changed']) | {'VERSION'}), 'pull_request': None}
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    discard_draft(data_dir)
    return manifest


def update_manifest(data_dir: Path, name: str, **values: Any) -> dict[str, Any]:
    path = _server_dir(data_dir, name) / 'manifest.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    manifest.update(values)
    path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return manifest


# --- GitHub --------------------------------------------------------------------------------------------------------

def _github(token: str, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    request = urllib.request.Request(
        'https://api.github.com' + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json',
                 'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'DriveTestAnalyzer-RadioLogsRCA'})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read() or b'null')
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', 'replace')[:400]
        raise RuntimeError(f'GitHub {method} {path.split("?")[0]}: {exc.code} {detail}') from None


def open_pull_request(data_dir: Path, repository: Any, config_dir: Path, name: str) -> dict[str, Any]:
    """A branch adding the folder of the version (every file) to the repository and its pull request, for approval."""
    from src.modules.core import secret_store

    github = stored(repository)['github']
    if not github.get('repository') or not github.get('token'):
        raise ValueError('GitHub is not set (repository and token, in RCA Logic → Settings).')
    token = secret_store.decrypt(config_dir, github['token'])
    owner_repo = github['repository']
    folder = _server_dir(data_dir, name)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    base = github.get('base') or _github(token, 'GET', f'/repos/{owner_repo}')['default_branch']
    base_sha = _github(token, 'GET', f'/repos/{owner_repo}/git/ref/heads/{urllib.parse.quote(base)}')['object']['sha']
    branch = f'radiologs-rca-logic/{name}-{datetime.now().strftime("%Y%m%d%H%M%S")}'
    _github(token, 'POST', f'/repos/{owner_repo}/git/refs', {'ref': f'refs/heads/{branch}', 'sha': base_sha})
    for path in sorted((folder / 'files').iterdir()):
        if not path.is_file():
            continue
        target = urllib.parse.quote(f'{REPO_VERSIONS_PATH}/{name}/{path.name}')
        _github(token, 'PUT', f'/repos/{owner_repo}/contents/{target}', {
            'message': f'RadioLogs RCA {name}: {path.name}', 'branch': branch,
            'content': base64.b64encode(path.read_bytes()).decode()})
    body = (f"RadioLogs RCA logic **{name}**, made from {manifest['base']} and published in DT-Analyzer by "
            f"**{manifest['author']}** on {manifest['published_at']}.\n\n{manifest['note']}\n\n"
            f"Changed from {manifest['base']}: " + ', '.join(f'`{item}`' for item in manifest['changed'])
            + f"\n\nIt adds the folder `{REPO_VERSIONS_PATH}/{name}` (the versions before stay as they are). It already "
              'runs on the server it was published on; merge it so every deployment and new server brings it.')
    pull = _github(token, 'POST', f'/repos/{owner_repo}/pulls', {
        'title': f"RadioLogs RCA {name}: {manifest['note'].splitlines()[0][:80]}", 'head': branch, 'base': base, 'body': body})
    info = {'number': pull['number'], 'url': pull['html_url'], 'branch': branch, 'base': base, 'state': 'open'}
    update_manifest(data_dir, name, pull_request=info)
    return info


def refresh_pull_requests(data_dir: Path, repository: Any, config_dir: Path) -> None:
    """The state of the open pull requests (open, merged, closed)."""
    from src.modules.core import secret_store

    github = stored(repository)['github']
    if not github.get('repository') or not github.get('token'):
        return
    token = secret_store.decrypt(config_dir, github['token'])
    for item in versions(data_dir):
        pull = item.get('pull_request') or {}
        if item.get('on_server') and pull.get('number') and pull.get('state') == 'open':
            data = _github(token, 'GET', f"/repos/{github['repository']}/pulls/{pull['number']}")
            state = 'merged' if data.get('merged') else data.get('state', 'open')
            if state != 'open':
                update_manifest(data_dir, item['name'], pull_request={**pull, 'state': state})


# --- results compared ----------------------------------------------------------------------------------------------

def comparable_days(output_dir: Path) -> list[str]:
    """The days of a pipeline whose Consolidated_Dataset is kept (its latest result), newest first."""
    days = Path(output_dir) / 'days'
    if not days.is_dir():
        return []
    return sorted((path.name for path in days.iterdir() if (path / 'Consolidated_Dataset.csv').is_file()), reverse=True)


def _summary(path: Path) -> dict[tuple[str, str], dict[str, str]]:
    out = {}
    if path.is_file():
        with path.open(newline='', encoding='utf-8-sig') as handle:
            for row in csv.DictReader(handle):
                out[(str(row.get('JoinID') or ''), str(row.get('UE') or ''))] = row
    return out


def _label(row: dict[str, str] | None) -> str:
    if not row:
        return '(none)'
    # The final classification of the call when there is one (a side's own subcategory may belong to another category).
    final = bool(row.get('Final_RCA_Category'))
    category = (row.get('Final_RCA_Category') if final else row.get('RCA_Category')) or ''
    sub = (row.get('Final_RCA_Subcategory') if final else row.get('RCA_Subcategory')) or ''
    return f'{category} · {sub}' if sub else (category or '(empty)')


def compare_results(data_dir: Path, output_dir: Path, rules_file: Path, days: list[str], old: str, new: str,
                    work_dir: Path, progress: Any = None) -> dict[str, Any]:
    """Stage 2 of two versions run again on the saved Consolidated_Dataset of days, with the same rules; their RCA of
    each call and side (JoinID and UE) compared."""
    report = progress or (lambda _text: None)
    out: dict[str, Any] = {'old': old, 'new': new, 'days': [], 'transitions': [], 'changes': [], 'calls': 0, 'changed': 0,
                           'note': 'Stage 2 (the classification) of each version, run again on the Consolidated_Dataset '
                                   'stage 1 left for each day; a change of stage 1 (the parsing of the logs) needs the '
                                   'days processed again with that version.'}
    transitions: Counter = Counter()
    shutil.rmtree(work_dir, ignore_errors=True)
    for index, day in enumerate(days):
        consolidated = Path(output_dir) / 'days' / day / 'Consolidated_Dataset.csv'
        if not consolidated.is_file():
            out['days'].append({'day': day, 'error': 'No Consolidated_Dataset kept for this day.'})
            continue
        rows = {}
        for version in (old, new):
            report(f'{day}: stage 2 of {version} ({index + 1} of {len(days)})')
            target = work_dir / version / day
            target.mkdir(parents=True, exist_ok=True)
            folder = version_dir(data_dir, version)
            result = subprocess.run([sys.executable, str(folder / STAGE2_SCRIPT), '--input', str(consolidated), '--config',
                                     str(rules_file), '--output-dir', str(target)], capture_output=True, text=True,
                                    cwd=str(folder), timeout=3600)
            rows[version] = _summary(target / 'RCA_Summary.csv')
            if result.returncode != 0 and not rows[version]:
                out['days'].append({'day': day, 'error': f'Stage 2 of {version} failed: {(result.stderr or result.stdout)[-400:]}'})
                rows = {}
                break
        if not rows:
            continue
        keys = sorted(set(rows[old]) | set(rows[new]))
        changed = 0
        for key in keys:
            before, after = _label(rows[old].get(key)), _label(rows[new].get(key))
            transitions[(before, after)] += 1
            if before != after:
                changed += 1
                if len(out['changes']) < 1000:
                    row = rows[new].get(key) or rows[old].get(key) or {}
                    out['changes'].append({'day': day, 'join_id': key[0], 'ue': key[1], 'campaign': row.get('Campaign', ''),
                                           'old': before, 'new': after,
                                           'evidence': (rows[new].get(key) or {}).get('RCA_Evidence', '')[:300]})
        out['days'].append({'day': day, 'calls': len(keys), 'changed': changed})
        out['calls'] += len(keys)
        out['changed'] += changed
    out['transitions'] = [{'old': before, 'new': after, 'count': count, 'same': before == after}
                          for (before, after), count in transitions.most_common()]
    shutil.rmtree(work_dir, ignore_errors=True)
    return out


def start_compare(key: str, **kwargs: Any) -> dict[str, Any]:
    """The comparison of results in the background (one at a time per workspace)."""
    with COMPARE_LOCK:
        job = COMPARE_JOBS.get(key)
        if job and job.get('state') == 'running':
            return job
        job = {'state': 'running', 'step': 'Starting', 'started_at': now(), 'old': kwargs['old'], 'new': kwargs['new'],
               'days': list(kwargs['days'])}
        COMPARE_JOBS[key] = job

    def work() -> None:
        try:
            job['result'] = compare_results(progress=lambda text: job.update(step=text), **kwargs)
            job.update(state='done', step='', finished_at=now())
        except Exception as exc:  # noqa: BLE001 - shown on the page
            job.update(state='failed', step='', error=str(exc), finished_at=now())

    threading.Thread(target=work, name='radiologs-rca-compare', daemon=True).start()
    return job


def signature(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode() + b'\0' + files[name].encode() + b'\0')
    return digest.hexdigest()
