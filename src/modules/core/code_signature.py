"""Which code of the application a piece of work ran, so a result kept from it is made again only when that code changes.

A result kept for later (a section of a report, a composed document) depends on the code that made it. Its identity used
to hold a digest of every Python module of the application, so any deployment threw away every result kept; the version
alone would keep results that a change of their own code should make again. Here the work records, while it runs, the
functions of the application it executes (``recording()``, with ``sys.monitoring``: each function is noted the first time
it starts, at almost no cost), and the result keeps a digest of each of them (``signature()``). ``matches()`` tells, in a
later process, whether every one of them is still the same: a change elsewhere (another module, a page, a comment, a
function moved) keeps the result.

A function's digest is its bytecode, names and constants, without its line numbers. Work done in another process is not
seen: it is identified by its own versions.
"""
from __future__ import annotations

import hashlib
import sys
import threading
import types
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from src.version import __version__

# The folder whose code is recorded: the application (src/), not the libraries.
SOURCE_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_PREFIX = str(SOURCE_ROOT) + '/'
# A tool id of sys.monitoring that no debugger, coverage or profiler takes.
TOOL_ID = 4
TOOL_NAME = 'drivetest-code-signature'
# Key of a signature recorded without sys.monitoring: the version of the application stands for the code.
VERSION_KEY = '__version__'

_lock = threading.Lock()
_recorders: list[set[types.CodeType]] = []
_available: bool | None = None
_index: dict[str, dict[str, str]] = {}


def _on_start(code: types.CodeType, offset: int) -> Any:
    if code.co_filename.startswith(_SOURCE_PREFIX):
        for recorded in list(_recorders):
            recorded.add(code)
    # Each function once: started again only when a new recording starts (restart_events).
    return sys.monitoring.DISABLE


def _start_monitoring() -> bool:
    global _available
    monitoring = getattr(sys, 'monitoring', None)
    if monitoring is None:
        _available = False
        return False
    if _available is None:
        current = monitoring.get_tool(TOOL_ID)
        if current not in (None, TOOL_NAME):
            _available = False
            return False
        if current is None:
            monitoring.use_tool_id(TOOL_ID, TOOL_NAME)
        monitoring.register_callback(TOOL_ID, monitoring.events.PY_START, _on_start)
        _available = True
    if not _available:
        return False
    monitoring.set_events(TOOL_ID, monitoring.events.PY_START)
    # (Functions noted by an earlier recording start reporting again, for this one.)
    monitoring.restart_events()
    return True


class Recording:
    def __init__(self) -> None:
        self.codes: set[types.CodeType] = set()
        self.monitored = False

    def signature(self) -> dict[str, str]:
        """The digest of every function of the application that ran, by file and qualified name."""
        if not self.monitored:
            return {VERSION_KEY: str(__version__)}
        signature: dict[str, str] = {}
        for code in self.codes:
            key = _code_key(code)
            relative, _, qualname = key.partition('::')
            # As matches() reads it later: the functions of that name in the file together (two lambdas of a function
            # count as one). A function it cannot find in its module (made at run time) is left out.
            digest = current_digest(relative, qualname)
            if digest is not None:
                signature[key] = digest
        return dict(sorted(signature.items()))


@contextmanager
def recording() -> Iterator[Recording]:
    """Record the functions of the application executed in the block (by any thread while it lasts: more, never less)."""
    record = Recording()
    with _lock:
        record.monitored = _start_monitoring()
        if record.monitored:
            _recorders.append(record.codes)
    try:
        yield record
    finally:
        if record.monitored:
            with _lock:
                _recorders.remove(record.codes)
                if not _recorders:
                    sys.monitoring.set_events(TOOL_ID, 0)


def matches(signature: Any) -> bool:
    """Whether the code a result was made with is the code running now: every function it ran is unchanged."""
    if not isinstance(signature, dict) or not signature:
        return False
    if VERSION_KEY in signature:
        return signature[VERSION_KEY] == str(__version__)
    for key, digest in signature.items():
        relative, _, qualname = str(key).partition('::')
        if current_digest(relative, qualname) != digest:
            return False
    return True


def current_digest(relative: str, qualname: str) -> str | None:
    """The digest the function has now in the code of the application, or None when it is not there any more."""
    with _lock:
        index = _index.get(relative)
        if index is None:
            index = _index[relative] = _index_file(relative)
    return index.get(qualname)


def _code_key(code: types.CodeType) -> str:
    return f'{Path(code.co_filename).resolve().relative_to(SOURCE_ROOT).as_posix()}::{code.co_qualname}'


def _code_digest(code: types.CodeType) -> str:
    digest = hashlib.sha256()
    digest.update(code.co_code)
    digest.update(repr((code.co_names, code.co_varnames, code.co_freevars, code.co_cellvars, code.co_argcount,
                        code.co_kwonlyargcount, code.co_flags)).encode('utf-8'))
    for constant in code.co_consts:
        # A nested function counts by its name: its own code is recorded when it runs.
        digest.update((f'<code {constant.co_qualname}>' if isinstance(constant, types.CodeType) else repr(constant)).encode('utf-8'))
    return digest.hexdigest()


def _combined(digests: list[str]) -> str:
    # (Functions with the same qualified name in a file, such as two lambdas of a function, count together.)
    return digests[0] if len(digests) == 1 else hashlib.sha256('|'.join(sorted(digests)).encode('utf-8')).hexdigest()


def _index_file(relative: str) -> dict[str, str]:
    """Every function of a file of the application, as it is loaded now, by its qualified name."""
    path = (SOURCE_ROOT / relative).resolve()
    module = next((module for module in list(sys.modules.values())
                   if getattr(module, '__file__', None) and Path(module.__file__).resolve() == path), None)
    if module is None:
        return {}
    grouped: dict[str, list[str]] = {}
    seen: set[int] = set()

    def add(code: types.CodeType) -> None:
        if id(code) in seen or Path(code.co_filename).resolve() != path:
            return
        seen.add(id(code))
        grouped.setdefault(code.co_qualname, []).append(_code_digest(code))
        for constant in code.co_consts:
            if isinstance(constant, types.CodeType):
                add(constant)

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        for candidate in (value, getattr(value, '__wrapped__', None), getattr(value, '__func__', None),
                          getattr(value, 'fget', None), getattr(value, 'fset', None)):
            code = getattr(candidate, '__code__', None)
            if isinstance(code, types.CodeType):
                add(code)
        if isinstance(value, type) and getattr(value, '__module__', None) == module.__name__:
            for member in vars(value).values():
                visit(member, depth + 1)

    for value in list(vars(module).values()):
        visit(value)
    return {qualname: _combined(digests) for qualname, digests in grouped.items()}
