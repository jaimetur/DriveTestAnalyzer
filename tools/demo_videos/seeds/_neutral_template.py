"""The assets of the demo instance without the branding of real operators (see tools/demo_videos/demo_instance.py).

The demo videos are public, so the demo instance uses a copy of the assets without real operators:

- The PowerPoint master every export of the tool starts from (assets/powerpoint-templates) carries the logo of a real
  operator on its master and layouts: each such picture is replaced by a neutral placeholder of the same proportions,
  so the pictures keep their size and place and no layout moves.
- The starter content (JSON, CSV and text files) names real operators: each name is mapped to a fictitious one, the
  same everywhere (Vodafone → Operator A, Three → Operator B, EE → Operator C, O2 → Operator D, Lebara → Operator E),
  and the Operator Maps of every country of the catalogue get fictitious operators.

The assets of the repository are never changed.

    neutralise(Path('assets'), root / 'assets')
"""
from __future__ import annotations

import json
import re
import shutil
import zipfile
from pathlib import Path

# Pictures that carry the branding of a real operator: recognised by the names their SVG gives its parts.
BRANDED_SVG = re.compile(rb'vodafone|three_symbol|\bthree\b|\bO2\b|\bEE\b|telefonica|virgin', re.IGNORECASE)
TEMPLATE_SUFFIXES = {'.pptx', '.potx', '.pptm'}
TEXT_SUFFIXES = {'.json', '.csv', '.md', '.txt'}
# Real operator names (whole labels or words, never inside other words) and the fictitious operator each becomes.
_EDGE_BEFORE, _EDGE_AFTER = r'(?<![A-Za-z0-9])', r'(?![A-Za-z0-9])'
OPERATOR_NAMES = (
    (r'Vodafone(?:[ _]?UK)?|VF(?:[ _]?UK)?', 'Operator A'),
    (r'Three(?:[ _]?UK)?|H3G|3[ _]?UK|Hutchison', 'Operator B'),
    (r'EE(?:[ _]?UK)?|Everything[ _]Everywhere', 'Operator C'),
    (r'VMO2|Virgin Media O2|Telef[oó]nica(?: O2)?|O2(?: ?\(UK\)|[ _]UK)?', 'Operator D'),
    (r'Lebara(?:_UK)?', 'Operator E'),
)
_OPERATOR_PATTERN = re.compile('|'.join(f'{_EDGE_BEFORE}(?P<n{index}>{pattern}){_EDGE_AFTER}'
                                         for index, (pattern, _name) in enumerate(OPERATOR_NAMES)))
OPERATOR_CATALOGUE = 'operators-by-country.json'
# What is left of a real name inside an alias of the catalogue (VFSA, LEB, LUK, 3…): such aliases are dropped.
_REAL_LEFT = re.compile(r'VF|Vodafone|Three|EE|O2|Lebara|LEB|LUK|^3$', re.IGNORECASE)


def fictitious_text(text: str) -> str:
    """``text`` with every real operator name replaced by its fictitious operator."""
    return _OPERATOR_PATTERN.sub(lambda match: OPERATOR_NAMES[int(match.lastgroup[1:])][1], text)


def _fictitious_json(value):
    if isinstance(value, str):
        return fictitious_text(value)
    if isinstance(value, list):
        return [_fictitious_json(item) for item in value]
    if isinstance(value, dict):
        return {fictitious_text(key): _fictitious_json(item) for key, item in value.items()}
    return value


def fictitious_catalogue(catalogue: dict) -> dict:
    """The Operator Maps of every country with fictitious operators: Operator A, B… in their order, with the names of
    the United Kingdom mapped as everywhere else (each fictitious operator keeps the colour and NR Modes of its place)."""
    for code, country in catalogue.items():
        operators = country.get('operators') or []
        if code == 'GBR':
            for operator in operators:
                operator['canonical'] = fictitious_text(operator['canonical'])
            canonicals = {operator['canonical'] for operator in operators}
            for operator in operators:
                # Only the aliases that name no real operator any more and no other operator of the country.
                operator['aliases'] = list(dict.fromkeys(
                    alias for alias in (fictitious_text(alias) for alias in operator.get('aliases') or [])
                    if alias not in canonicals and not _REAL_LEFT.search(alias)))
            continue
        for index, operator in enumerate(operators):
            operator['canonical'] = f'Operator {chr(ord("A") + index)}'
            operator['aliases'] = [f'{operator["canonical"]} {code}']
    return catalogue


def neutralise_text(path: Path) -> bool:
    """Replace, in place, the real operator names of a text file; whether it changed."""
    original = path.read_text(encoding='utf-8')
    if path.suffix.lower() == '.json':
        data = json.loads(original)
        data = fictitious_catalogue(data) if path.name == OPERATOR_CATALOGUE else _fictitious_json(data)
        text = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
        if json.loads(original) == data:
            return False
    else:
        text = fictitious_text(original)
        if text == original:
            return False
    path.write_text(text, encoding='utf-8')
    return True


def _view_box(svg: bytes) -> tuple[float, float, float, float]:
    match = re.search(rb'viewBox="\s*([-\d.]+)[\s,]+([-\d.]+)[\s,]+([-\d.]+)[\s,]+([-\d.]+)\s*"', svg)
    if match:
        return tuple(float(value) for value in match.groups())  # type: ignore[return-value]
    width = re.search(rb'\bwidth="([\d.]+)', svg)
    height = re.search(rb'\bheight="([\d.]+)', svg)
    return 0.0, 0.0, float(width.group(1)) if width else 400.0, float(height.group(1)) if height else 200.0


def placeholder_svg(svg: bytes, label: str = 'Operator A') -> bytes:
    """A neutral label in the place of a branded picture: same view box, so it keeps its proportions."""
    x, y, width, height = _view_box(svg)
    radius = min(width, height) * .3
    font = min(height * .42, width / max(len(label), 1) * 1.55)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x:g} {y:g} {width:g} {height:g}" width="{width:g}" height="{height:g}">'
        f'<rect x="{x + width * .02:g}" y="{y + height * .03:g}" width="{width * .96:g}" height="{height * .94:g}" '
        f'rx="{radius:g}" ry="{radius:g}" fill="#334155" stroke="#FFFFFF" stroke-width="{max(height * .03, 1):g}"/>'
        f'<text x="{x + width / 2:g}" y="{y + height / 2:g}" fill="#FFFFFF" font-family="Arial, Helvetica, sans-serif" '
        f'font-weight="700" font-size="{font:g}" text-anchor="middle" dominant-baseline="central">{label}</text></svg>'
    ).encode('utf-8')


def neutralise_template(path: Path) -> list[str]:
    """Replace, in place, every branded picture of a PowerPoint template; the names of those replaced."""
    with zipfile.ZipFile(path) as source:
        entries = [(info, source.read(info.filename)) for info in source.infolist()]
    replaced = []
    rewritten = []
    for info, content in entries:
        if info.filename.lower().endswith('.svg') and BRANDED_SVG.search(content):
            content = placeholder_svg(content)
            replaced.append(info.filename)
        rewritten.append((info, content))
    if replaced:
        temporary = path.with_suffix(path.suffix + '.tmp')
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as target:
            for info, content in rewritten:
                target.writestr(info, content)
        temporary.replace(path)
    return replaced


def neutralise(src_assets: Path, dst_assets: Path) -> dict[str, list[str]]:
    """Copy ``src_assets`` to ``dst_assets`` and neutralise the copy only: its branded pictures and operator names."""
    src_assets, dst_assets = Path(src_assets).resolve(), Path(dst_assets).resolve()
    if src_assets == dst_assets:
        raise ValueError('The assets are neutralised in a copy, never in place.')
    shutil.copytree(src_assets, dst_assets, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.DS_Store'))
    changes: dict[str, list[str]] = {}
    for file in sorted(dst_assets.rglob('*')):
        relative = str(file.relative_to(dst_assets))
        if file.suffix.lower() in TEMPLATE_SUFFIXES:
            replaced = neutralise_template(file)
            if replaced:
                changes[relative] = replaced
        elif file.suffix.lower() in TEXT_SUFFIXES and file.is_file():
            if neutralise_text(file):
                changes[relative] = ['operator names']
        elif file.suffix.lower() == '.svg' and BRANDED_SVG.search(file.read_bytes()):
            file.write_bytes(placeholder_svg(file.read_bytes()))
            changes[relative] = [file.name]
    return changes
