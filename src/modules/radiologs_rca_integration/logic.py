"""The versions of the RCA logic of RadioLogs RCA (RadioLogs RCA → RCA Logic): kept, chosen, compared and edited in the tool.

The RCA logic is Yuri's scripts (stage 1, stage 2, merge, KMZ…), one folder per version: ``radiologs_rca/V1.1`` (his
version as he sent it), ``radiologs_rca/V1.2``… in the package of the image. The runner, the download and the
integration are not part of it.

- **Versions:** those of the image (the repository) and those published on this server (``<data>/radiologs-rca/logic/
  versions/<name>``, with their author, note and pull request) until the image brings them. Each workspace runs the one it
  chose in its settings (``latest`` by default: the highest version).
- **Editing** (its editors only: the super-admins and the users named in RCA Logic → Settings): one draft of the server,
  made from a version, edited file by file in the browser; **Validate** (the scripts compile and the pipeline starts);
  **Publish** as a new version (a new name: the versions are never changed), on this server at once. The versions of the
  server are kept in its data (with its backups); **Download** gives a version as a ZIP and **Import Version** adds one
  (to another server); ``tools/sync_radiologs_rca_versions.sh`` brings those of a server into the repository, so every
  deployment has them (the server itself never writes to GitHub).
- **Compare** two versions: their code (the differences file by file) and their results on days already processed
  (stage 2 of each version run again on the saved Consolidated_Dataset of those days, with the rules of the workspace).
"""
from __future__ import annotations

import csv
import difflib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import threading
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any
from src.modules.core import job_times, workspace_context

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
DEFAULTS: dict[str, Any] = {'access': {}}
# The access of a user to the RCA Logic page: edit (and view), view (and compare), or none. The super-admins always edit;
# the admins view unless given another access; the other users have none unless given one.
ACCESS_LEVELS = ('edit', 'view', 'none')
MAX_ZIP_BYTES = 20 * 1024 * 1024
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
    access = {str(name): str(level) for name, level in (data.get('access') or {}).items() if level in ACCESS_LEVELS}
    for name in data.get('editors') or []:  # the editors chosen before the access of each user
        access.setdefault(str(name), 'edit')
    return {'access': access, 'editors': sorted((name for name, level in access.items() if level == 'edit'), key=str.casefold)}


def save_state(repository: Any, state: dict[str, Any]) -> None:
    repository.set_application_state(STATE_KEY, json.dumps(state))


ROLE_RANK = {'user-viewer': 0, 'user-editor': 1, 'admin': 2, 'super-admin': 3}


def can_manage(manager_role: str, target_role: str) -> bool:
    """Whether a user of a role may give, change or take away the access of a user of another role: only of a lower role
    (an admin manages the user-editors and user-viewers, a super-admin also the admins; nobody the super-admins, who always
    edit)."""
    return ROLE_RANK.get(manager_role, -1) >= ROLE_RANK['admin'] and \
        ROLE_RANK.get(target_role, 0) < ROLE_RANK.get(manager_role, -1) and target_role != 'super-admin'


def access_level(user: Any, repository: Any) -> str:
    """edit, view or none for a user (an account with its username and role)."""
    role = str(getattr(user, 'role', '') or '')
    if role == 'super-admin':
        return 'edit'
    chosen = {name.casefold(): level for name, level in stored(repository)['access'].items()}
    level = chosen.get(str(getattr(user, 'username', '')).casefold())
    if level:
        return level
    return 'view' if role == 'admin' else 'none'


def can_edit(user: Any, repository: Any) -> bool:
    return access_level(user, repository) == 'edit'


def can_view(user: Any, repository: Any) -> bool:
    return access_level(user, repository) in ('edit', 'view')


def save_access(repository: Any, access: dict[str, str]) -> dict[str, str]:
    """The access given to users (super-admins only); a level equal to the one of their role is not kept."""
    kept = {str(name): str(level) for name, level in access.items() if str(level) in ACCESS_LEVELS and str(name).strip()}
    save_state(repository, {'access': kept})
    return kept


def save_editors(repository: Any, usernames: list[str]) -> list[str]:
    """The users who edit the RCA logic besides the super-admins (kept for the scripts and tests of before)."""
    access = {name: level for name, level in stored(repository)['access'].items() if level != 'edit'}
    access.update({str(name).strip(): 'edit' for name in usernames if str(name).strip()})
    return sorted(name for name, level in save_access(repository, access).items() if level == 'edit')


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
                                    'published_at': '', 'changed': []}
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
            entry.update({key: info.get(key) for key in ('author', 'note', 'published_at', 'changed', 'base')},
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
    """The folder of a version: the image's when the image has it, else the server's (``draft``: the new version being
    edited)."""
    if name == 'draft':
        return draft_dir(data_dir)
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


def start_draft(data_dir: Path, base: str, username: str, name: str = '') -> dict[str, Any]:
    """A new draft from a version, to publish as the version ``name`` (the next one by default); the draft there before
    is replaced."""
    name = (name or '').strip() or next_name(data_dir)
    if not VERSION_NAME.fullmatch(name):
        raise ValueError('The name of a version is V followed by its numbers, for example V1.3.')
    if name in {item['name'] for item in versions(data_dir)}:
        raise ValueError(f'Version {name} already exists: give the new one another name.')
    source = version_dir(data_dir, base)
    if not (source / PIPELINE_SCRIPT).is_file():
        raise ValueError(f'Version {base} not found.')
    discard_draft(data_dir)
    shutil.copytree(source, draft_dir(data_dir), ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '._*', '*.docx'))
    meta = {'base': base, 'name': name, 'created_at': now(), 'created_by': username}
    (draft_dir(data_dir) / 'VERSION').write_text(name + '\n', encoding='utf-8')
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


def rename_draft(data_dir: Path, name: str, username: str) -> dict[str, Any]:
    """The version number the draft will be published as (its VERSION file too)."""
    name = name.strip()
    meta = _draft_meta(data_dir)
    if not meta:
        raise ValueError('There is no draft.')
    if not VERSION_NAME.fullmatch(name):
        raise ValueError('The name of a version is V followed by its numbers, for example V1.3.')
    if name in {item['name'] for item in versions(data_dir)}:
        raise ValueError(f'Version {name} already exists: give the new one another name.')
    meta.update(name=name, updated_at=now(), updated_by=username)
    (draft_dir(data_dir) / 'VERSION').write_text(name + '\n', encoding='utf-8')
    (root(data_dir) / 'draft.json').write_text(json.dumps(meta), encoding='utf-8')
    return meta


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


def undefined_names(source: str, filename: str) -> list[tuple[int, str]]:
    """The names a script uses that nothing defines (no assignment, import, function, class or builtin), with their line:
    what Python would only find when running that line (NameError). Empty when the script imports with *."""
    import ast
    import builtins
    import symtable

    try:
        top = symtable.symtable(source, filename, 'exec')
        tree = ast.parse(source, filename)
    except SyntaxError:
        return []
    if any(isinstance(node, ast.ImportFrom) and any(alias.name == '*' for alias in node.names) for node in ast.walk(tree)):
        return []
    known = set(dir(builtins)) | {'__file__', '__name__', '__doc__', '__builtins__', '__spec__', '__loader__', '__package__',
                                  '__path__', '__annotations__', '__dict__', '__module__', '__qualname__', '__class__'}
    defined = {symbol.get_name() for symbol in top.get_symbols()
               if symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace()}
    missing: set[str] = set()

    def visit(table: Any) -> None:
        for symbol in table.get_symbols():
            if symbol.is_declared_global() and symbol.is_assigned():
                defined.add(symbol.get_name())
        for child in table.get_children():
            visit(child)

    def check(table: Any) -> None:
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if not symbol.is_referenced() or name in known or name in defined:
                continue
            local = symbol.is_assigned() or symbol.is_imported() or symbol.is_parameter() or symbol.is_namespace()
            if table.get_type() == 'module' and not local:
                missing.add(name)
            elif table.get_type() != 'module' and symbol.is_global() and not local:
                missing.add(name)
        for child in table.get_children():
            check(child)

    visit(top)
    check(top)
    lines = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in missing and isinstance(node.ctx, ast.Load):
            lines.setdefault(node.id, node.lineno)
    return sorted(((line, name) for name, line in lines.items()))


def validate(folder: Path) -> list[dict[str, Any]]:
    """Every script compiles, and the scripts of the pipeline start with the Python of the tool (their imports work)."""
    checks = []
    for path in sorted(folder.glob('*.py')):
        result = subprocess.run([sys.executable, '-c', 'import sys; compile(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1], "exec")',
                                 str(path)], capture_output=True, text=True, timeout=120)
        checks.append({'check': f'{path.name} compiles', 'ok': result.returncode == 0,
                       'detail': (result.stderr or result.stdout).strip()[-1500:]})
        if result.returncode == 0:
            missing = undefined_names(path.read_text(encoding='utf-8', errors='replace'), path.name)
            checks.append({'check': f'{path.name}: every name it uses is defined', 'ok': not missing,
                           'detail': '\n'.join(f'line {line}: {name} is not defined' for line, name in missing)})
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
                'changed': sorted(set(current['changed']) | {'VERSION'})}
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    discard_draft(data_dir)
    return manifest


def update_manifest(data_dir: Path, name: str, **values: Any) -> dict[str, Any]:
    path = _server_dir(data_dir, name) / 'manifest.json'
    manifest = json.loads(path.read_text(encoding='utf-8'))
    manifest.update(values)
    path.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return manifest


# --- versions as ZIP files ------------------------------------------------------------------------------------------

def export_zip(data_dir: Path, name: str) -> bytes:
    """A version as a ZIP (its folder, every file), to keep apart or import on another server."""
    import io
    import zipfile

    folder = version_dir(data_dir, name)
    if not (folder / PIPELINE_SCRIPT).is_file():
        raise ValueError(f'Version {name} not found.')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.iterdir()):
            if path.is_file() and not path.name.startswith(('.', '_')) and path.suffix != '.pyc':
                archive.write(path, f'{name}/{path.name}')
        manifest = _server_dir(data_dir, name) / 'manifest.json'
        if manifest.is_file():
            archive.write(manifest, f'{name}/.manifest.json')
    return buffer.getvalue()


def import_zip(data_dir: Path, content: bytes, username: str) -> dict[str, Any]:
    """A version from a ZIP made by Download (or any ZIP of a version folder): added to this server under its name."""
    import io
    import zipfile

    if len(content) > MAX_ZIP_BYTES:
        raise ValueError('The ZIP is too large for a version of the RCA logic.')
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise ValueError('The file is not a ZIP.')
    members = [item for item in archive.infolist() if not item.is_dir() and '__MACOSX' not in item.filename
               and not Path(item.filename).name.startswith('._')]
    script = next((item for item in members if Path(item.filename).name == PIPELINE_SCRIPT), None)
    if script is None:
        raise ValueError(f'The ZIP has no {PIPELINE_SCRIPT}: it is not a version of the RCA logic.')
    prefix = str(Path(script.filename).parent)
    files = {Path(item.filename).name: item for item in members
             if str(Path(item.filename).parent) == prefix and '..' not in Path(item.filename).parts}
    name = (archive.read(files['VERSION']).decode('utf-8', 'replace').strip() if 'VERSION' in files else '') or Path(prefix).name
    if not VERSION_NAME.fullmatch(name):
        raise ValueError(f'The version of the ZIP ({name or "none"}) is not a name like V1.3 (its VERSION file).')
    if name in {item['name'] for item in versions(data_dir)}:
        raise ValueError(f'Version {name} is already on this server.')
    target = _server_dir(data_dir, name)
    staging = target.with_name(f'.{name}.importing')
    shutil.rmtree(staging, ignore_errors=True)
    (staging / 'files').mkdir(parents=True)
    manifest: dict[str, Any] = {}
    for file_name, item in files.items():
        if file_name == '.manifest.json':
            try:
                manifest = json.loads(archive.read(item))
            except ValueError:
                manifest = {}
            continue
        (staging / 'files' / file_name).write_bytes(archive.read(item))
    checks = validate(staging / 'files')
    failed = [item for item in checks if not item['ok']]
    if failed:
        shutil.rmtree(staging, ignore_errors=True)
        raise ValueError('Not imported: ' + '; '.join(f"{item['check']}: {item['detail'][:300]}" for item in failed))
    manifest = {'name': name, 'base': manifest.get('base', ''), 'author': manifest.get('author') or username,
                'note': manifest.get('note') or 'Imported from a ZIP', 'published_at': manifest.get('published_at') or now(),
                'changed': manifest.get('changed') or [], 'imported_by': username, 'imported_at': now()}
    (staging / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    staging.rename(target)
    return manifest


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
                    work_dir: Path, progress: Any = None, new_label: str = '') -> dict[str, Any]:
    """Stage 2 of two versions run again on the saved Consolidated_Dataset of days, with the same rules; their RCA of
    each call and side (JoinID and UE) compared."""
    report = progress or (lambda _text: None)
    out: dict[str, Any] = {'old': old, 'new': new_label or new, 'days': [], 'transitions': [], 'changes': [], 'calls': 0, 'changed': 0,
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
            report(f"{day}: stage 2 of {new_label or version if version == new else version} ({index + 1} of {len(days)})")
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
        job = {'state': 'running', 'step': 'Starting', 'started_at': now(), 'old': kwargs['old'],
               'new': kwargs.get('new_label') or kwargs['new'], 'days': list(kwargs['days'])}
        COMPARE_JOBS[key] = job

    def work() -> None:
        try:
            job['result'] = compare_results(progress=lambda text: job.update(step=text), **kwargs)
            job.update(state='done', step='', finished_at=now())
        except Exception as exc:  # noqa: BLE001 - shown on the page
            job.update(state='failed', step='', error=str(exc), finished_at=now())

    threading.Thread(target=workspace_context.bind(job_times.bind(work)), name='radiologs-rca-compare', daemon=True).start()
    return job


def signature(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode() + b'\0' + files[name].encode() + b'\0')
    return digest.hexdigest()
