"""Read-only connections to the SQL Server database of Smart Orchestrator, and their step-by-step diagnosis.

The driver is python-tds (pure Python, TLS through pyOpenSSL). ``Encrypt`` follows SQL Server Management Studio:
``mandatory`` encrypts the whole connection, ``optional`` only the sign-in. ``TrustServerCertificate`` accepts the
certificate of the server without checking it (SQL Server usually has a self-signed one); without it the certificate
must be issued by a known authority for the host name entered.
"""
from __future__ import annotations

import socket
import time
from dataclasses import dataclass
from typing import Any, Callable

import certifi
import OpenSSL.SSL
import pytds
from pytds import tls as pytds_tls

ENCRYPT_MODES = ('mandatory', 'optional')
DEFAULT_PORT = 1433
DEFAULT_LOGIN_TIMEOUT = 15
DEFAULT_QUERY_TIMEOUT = 600
APPLICATION_NAME = 'DriveTest Analyzer'
# Tables every Smart Orchestrator database has (the extraction reads them).
EXPECTED_TABLES = ('FactTest', 'DmnTest', 'DmnSession', 'DmnFile')

# Given as the CA file, it asks for a TLS context that accepts any certificate (TrustServerCertificate).
_TRUST_SERVER_CERTIFICATE = '<trust-server-certificate>'
_original_create_context = pytds_tls.create_context


def _create_context(cafile: str) -> OpenSSL.SSL.Context:
    if cafile != _TRUST_SERVER_CERTIFICATE:
        return _original_create_context(cafile)
    context = OpenSSL.SSL.Context(OpenSSL.SSL.TLS_CLIENT_METHOD)
    context.set_options(OpenSSL.SSL.OP_NO_SSLv2 | OpenSSL.SSL.OP_NO_SSLv3)
    context.set_verify(OpenSSL.SSL.VERIFY_NONE, lambda *_args: True)
    return context


pytds_tls.create_context = _create_context


@dataclass(frozen=True)
class ConnectionSettings:
    host: str
    database: str
    username: str
    password: str
    port: int = DEFAULT_PORT
    encrypt: str = 'mandatory'
    trust_server_certificate: bool = True
    login_timeout: int = DEFAULT_LOGIN_TIMEOUT
    query_timeout: int = DEFAULT_QUERY_TIMEOUT
    name: str = ''


# The capacity tests of a database: their first and last dates, how many log files and one of their names. (No
# parameter: its % is written as it is.)
COVERAGE_SQL = ("SELECT MIN(DmnDateTime.[Date]), MAX(DmnDateTime.[Date]), COUNT(DISTINCT DmnFile.FileName), "
                "MIN(DmnFile.FileName) FROM FactTest "
                "JOIN DmnDateTime ON FactTest.DmnIdDateTime = DmnDateTime.DmnId "
                "JOIN DmnFile ON FactTest.DmnIdFile = DmnFile.DmnId "
                "JOIN DmnTest ON FactTest.DmnIdTest = DmnTest.DmnId WHERE DmnTest.Service LIKE 'Capacity%'")
# The databases of the server the user can read (besides those of SQL Server).
DATABASES_SQL = 'SELECT name FROM sys.databases WHERE database_id > 4 AND HAS_DBACCESS(name) = 1 ORDER BY name'


def coverage_text(row: Any) -> str:
    first, last, files, example = (list(row) + [None] * 4)[:4] if row else (None, None, 0, None)
    if not files:
        return 'no capacity test'
    return (f'capacity tests from {str(first)[:10]} to {str(last)[:10]} in {int(files):,} log files'
            + (f' (such as {example})' if example else ''))


def database_coverage(settings: ConnectionSettings, *, connector: Callable[..., Any] | None = None) -> dict[str, Any]:
    """What a database holds: the dates and log files of its capacity tests, and the other databases the user reads."""
    connection = (connector or connect)(settings)
    try:
        with connection.cursor() as cursor:
            cursor.execute(COVERAGE_SQL)
            row = cursor.fetchone()
            cursor.execute(DATABASES_SQL)
            databases = [str(item[0]) for item in cursor.fetchall()]
    finally:
        try:
            connection.close()
        except Exception:
            pass
    return {'text': coverage_text(row), 'files': int(row[2] or 0) if row else 0, 'databases': databases}


def connect(settings: ConnectionSettings, *, database: str | None = None) -> Any:
    """A read-only connection (autocommit, no transaction left open) to the database of the settings, or another."""
    return pytds.connect(
        server=settings.host, port=int(settings.port), database=database or settings.database,
        user=settings.username, password=settings.password,
        login_timeout=float(settings.login_timeout), timeout=float(settings.query_timeout) or None,
        appname=APPLICATION_NAME, autocommit=True, readonly=True, as_dict=False,
        cafile=_TRUST_SERVER_CERTIFICATE if settings.trust_server_certificate else certifi.where(),
        validate_host=not settings.trust_server_certificate,
        enc_login_only=settings.encrypt == 'optional',
        disable_connect_retry=True,
    )


def quote_name(name: str) -> str:
    """A SQL Server identifier between brackets."""
    return '[' + str(name).replace(']', ']]') + ']'


@dataclass
class Step:
    key: str
    label: str
    status: str = 'skipped'  # ok, warning, failed or skipped
    detail: str = ''
    hint: str = ''
    elapsed_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {'key': self.key, 'label': self.label, 'status': self.status, 'detail': self.detail,
                'hint': self.hint, 'elapsed_ms': self.elapsed_ms}


def _error_number(exc: BaseException) -> int:
    for attribute in ('msg_no', 'number'):
        value = getattr(exc, attribute, None)
        if isinstance(value, int):
            return value
    return 0


def _is_tls_error(exc: BaseException) -> bool:
    text = str(exc)
    return isinstance(exc, OpenSSL.SSL.Error) or 'Certificate does not match host name' in text or 'TLS' in text


def _short(exc: BaseException) -> str:
    # (The errors of SQL Server carry their message first: never shown as a tuple of the arguments.)
    message = exc.args[0] if exc.args and isinstance(exc.args[0], str) else str(exc)
    text = ' '.join(message.split()) or type(exc).__name__
    return text[:400]


def diagnose(settings: ConnectionSettings, *, connector: Callable[..., Any] = connect,
             resolver: Callable[..., Any] = socket.getaddrinfo,
             opener: Callable[..., Any] = socket.create_connection) -> list[dict[str, Any]]:
    """Test the connection step by step and say, for the first step that fails, what to check.

    1. Host name: the address resolves. 2. Network: the port answers. 3. Encryption: TLS as configured.
    4. Sign-in: the user and password. 5. Database: it exists and the user has access. 6. Read access: the user can
    read it (and it looks like a Smart Orchestrator database). Nothing is written.
    """
    steps = [
        Step('dns', 'Host name'), Step('tcp', 'Network'), Step('tls', 'Encryption'), Step('login', 'Sign-in'),
        Step('database', 'Database'), Step('read', 'Read access'),
    ]
    by_key = {step.key: step for step in steps}
    timeout = max(1, int(settings.login_timeout))

    def run(step: Step, action: Callable[[], None]) -> bool:
        started = time.monotonic()
        step.status = 'running'
        try:
            action()
        except Exception as exc:  # each step reports its own failure
            step.status = 'failed'
            step.detail = step.detail or _short(exc)
        finally:
            step.elapsed_ms = int((time.monotonic() - started) * 1000)
        # (A step the action did not judge itself went well.)
        if step.status == 'running':
            step.status = 'ok'
        return step.status not in {'failed', 'skipped'}

    addresses: list[str] = []

    def resolve() -> None:
        try:
            infos = resolver(settings.host, int(settings.port), type=socket.SOCK_STREAM)
        except OSError as exc:
            by_key['dns'].hint = ('The host name is not known from this server. Use the private IP address of the '
                                  'Smart Orchestrator machine, or a name its DNS resolves.')
            raise exc
        addresses.extend(dict.fromkeys(str(info[4][0]) for info in infos))
        by_key['dns'].detail = f'{settings.host} → {", ".join(addresses)}'

    def reach() -> None:
        try:
            with opener((addresses[0], int(settings.port)), timeout):
                pass
        except TimeoutError as exc:
            by_key['tcp'].detail = f'No answer from {addresses[0]}:{settings.port} in {timeout} s.'
            by_key['tcp'].hint = (f'The traffic is dropped on the way: allow TCP {settings.port} from this server in the '
                                  'Security Group of the Smart Orchestrator machine and in its Windows Firewall.')
            raise exc
        except ConnectionRefusedError as exc:
            by_key['tcp'].detail = f'{addresses[0]}:{settings.port} refused the connection.'
            by_key['tcp'].hint = ('The machine answers but nothing listens on that port: enable TCP/IP for the instance '
                                  f'in SQL Server Configuration Manager, on port {settings.port}, and restart SQL Server.')
            raise exc
        except OSError as exc:
            by_key['tcp'].hint = 'Check the address, the port and the routes between this server and Smart Orchestrator.'
            raise exc
        by_key['tcp'].detail = f'{addresses[0]}:{settings.port} answers.'

    connection: list[Any] = []

    def sign_in() -> None:
        try:
            connection.append(connector(settings, database='master'))
        except Exception as exc:
            if _is_tls_error(exc):
                by_key['tls'].status = 'failed'
                by_key['tls'].detail = _short(exc)
                by_key['tls'].hint = ('The encrypted connection failed. With a self-signed certificate (the usual one of '
                                      'SQL Server) turn on Trust Server Certificate; otherwise check Encrypt.')
                by_key['login'].status = 'skipped'
                return
            by_key['tls'].status = 'ok'
            by_key['tls'].detail = 'Encrypted connection established.' if settings.encrypt == 'mandatory' else 'Sign-in encrypted.'
            login = by_key['login']
            login.status = 'failed'
            login.detail = _short(exc)
            if _error_number(exc) == 18456 or 'Login failed' in str(exc):
                login.hint = ('SQL Server rejected the user or the password. Check them, and that the server accepts '
                              'SQL Server authentication.')
            elif isinstance(exc, (TimeoutError, socket.timeout)):
                login.hint = 'The sign-in did not finish in time: raise the login timeout or check the load of the server.'
            else:
                login.hint = 'Check the user, the password and the Encrypt setting.'
            return
        by_key['tls'].status = 'ok'
        by_key['tls'].detail = ('Encrypted connection established' if settings.encrypt == 'mandatory' else 'Sign-in encrypted') + (
            ' (certificate trusted without checking).' if settings.trust_server_certificate else ' (certificate checked).')
        with connection[0].cursor() as cursor:
            cursor.execute("SELECT SUSER_SNAME(), CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(64)), "
                           "CAST(SERVERPROPERTY('Edition') AS nvarchar(128)), IS_SRVROLEMEMBER('sysadmin')")
            login_name, version, edition, sysadmin = cursor.fetchone()
        login = by_key['login']
        login.detail = f'Signed in as {login_name} · SQL Server {version} ({edition}).'
        if sysadmin == 1:
            login.status = 'warning'
            login.hint = ('This login is a sysadmin of the server. The tool only reads: ask for a login of its own with '
                          'read access only (db_datareader on the Smart Orchestrator databases).')
        else:
            login.status = 'ok'

    def open_database() -> None:
        with connection[0].cursor() as cursor:
            cursor.execute('SELECT DB_ID(%s), HAS_DBACCESS(%s)', (settings.database, settings.database))
            database_id, access = cursor.fetchone()
        if database_id is None:
            by_key['database'].detail = f'There is no database {settings.database} on the server (or the user cannot see it).'
            by_key['database'].hint = 'Check the name of the database of the campaign (for example VFUK_DB_5).'
            raise LookupError(by_key['database'].detail)
        if access != 1:
            by_key['database'].detail = f'The user has no access to {settings.database}.'
            by_key['database'].hint = f'Map the login to a user of {settings.database} (db_datareader).'
            raise PermissionError(by_key['database'].detail)
        by_key['database'].detail = f'{settings.database} exists and the user has access.'

    def read() -> None:
        step = by_key['read']
        with connection[0].cursor() as cursor:
            cursor.execute(f'USE {quote_name(settings.database)}')
            cursor.execute("SELECT HAS_PERMS_BY_NAME(DB_NAME(), 'DATABASE', 'SELECT')")
            (can_select,) = cursor.fetchone()
            if can_select != 1:
                step.detail = f'The user cannot read {settings.database}.'
                step.hint = f'Grant db_datareader on {settings.database} to the login.'
                raise PermissionError(step.detail)
            names = ', '.join('%s' for _ in EXPECTED_TABLES)
            cursor.execute(f'SELECT name FROM sys.tables WHERE name IN ({names})', EXPECTED_TABLES)
            found = {str(row[0]).casefold() for row in cursor.fetchall()}
            cursor.execute('SELECT COUNT(*) FROM sys.tables')
            (tables,) = cursor.fetchone()
        missing = [name for name in EXPECTED_TABLES if name.casefold() not in found]
        step.detail = f'The user can read {settings.database} ({tables} tables).'
        if missing:
            step.status = 'warning'
            step.hint = f'Tables of Smart Orchestrator not found: {", ".join(missing)}. Is it the right database?'
            return
        # What it holds, to choose the database of a campaign: its capacity tests, and the other databases it reads.
        with connection[0].cursor() as cursor:
            cursor.execute(COVERAGE_SQL)
            covered = cursor.fetchone()
            cursor.execute(DATABASES_SQL)
            databases = [str(item[0]) for item in cursor.fetchall()]
        step.detail += f' It has {coverage_text(covered)}.'
        others = [name for name in databases if name.casefold() != settings.database.casefold()]
        if others:
            step.detail += f' Other databases the user reads: {", ".join(others)}.'

    try:
        for key, action in (('dns', resolve), ('tcp', reach)):
            if not run(by_key[key], action):
                return [step.as_dict() for step in steps]
        run(by_key['login'], sign_in)
        if not connection:
            return [step.as_dict() for step in steps]
        if run(by_key['database'], open_database):
            run(by_key['read'], read)
    finally:
        for opened in connection:
            try:
                opened.close()
            except Exception:
                pass
    return [step.as_dict() for step in steps]
