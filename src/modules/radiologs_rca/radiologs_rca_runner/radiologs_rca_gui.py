"""RadioLogs RCA settings and monitor window (tkinter, part of Python: nothing to install).

Edits radiologs_rca_settings.json, the passwords (radiologs_rca_secrets.json, encrypted with Windows DPAPI) and the RCA rules
(radiologs_rca_config.json of the pipeline), and runs the runner (check, one cycle, watch) showing its output and the days.
"""
from __future__ import annotations

import json
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import radiologs_rca_settings as S  # noqa: E402

PASSWORD_KEPT = '•' * 8
TITLE = 'RadioLogs RCA'


class Form:
    """Tk variables bound to keys of the settings (section, key)."""

    def __init__(self) -> None:
        self.vars: dict[tuple[str, str], tuple[tk.Variable, type]] = {}

    def var(self, section: str, key: str, value: Any) -> tk.Variable:
        kind = type(value)
        variable: tk.Variable = tk.BooleanVar(value=bool(value)) if kind is bool else tk.StringVar(value='' if value is None else str(value))
        self.vars[(section, key)] = (variable, kind)
        return variable

    def apply(self, settings: dict[str, Any]) -> None:
        for (section, key), (variable, kind) in self.vars.items():
            value = variable.get()
            if kind is bool:
                settings[section][key] = bool(value)
            elif kind is int:
                try:
                    settings[section][key] = int(str(value).strip() or 0)
                except ValueError:
                    raise ValueError(f'{section} → {key} must be a whole number.')
            elif kind is list:
                settings[section][key] = json.loads(value) if str(value).strip().startswith('[') else str(value).split()
            else:
                settings[section][key] = str(value).strip()


class App(tk.Tk):
    def __init__(self, settings_file: str | None) -> None:
        super().__init__()
        self.settings_file = settings_file
        self.settings = S.load_settings(settings_file)
        self.form = Form()
        self.passwords: dict[str, tk.StringVar] = {}
        self.rules: dict[tuple[str, str], tuple[tk.Variable, Any]] = {}
        self.output: queue.Queue[str] = queue.Queue()
        self.process: subprocess.Popen[str] | None = None
        self.title(f'{TITLE} — settings and runs')
        self.geometry('980x720')
        self.minsize(860, 600)
        style = ttk.Style(self)
        if 'vista' in style.theme_names():
            style.theme_use('vista')
        style.configure('Hint.TLabel', foreground='#5b6b76')
        style.configure('Head.TLabel', font=('Segoe UI', 11, 'bold'))
        notebook = ttk.Notebook(self)
        notebook.pack(fill='both', expand=True, padx=10, pady=(10, 0))
        self.notebook = notebook
        self._tab_paths(notebook)
        self._tab_download(notebook)
        self._tab_database(notebook)
        self._tab_schedule(notebook)
        self._tab_rules(notebook)
        self._tab_runs(notebook)
        bar = ttk.Frame(self)
        bar.pack(fill='x', padx=10, pady=10)
        ttk.Label(bar, text=f'Settings: {self.settings["_file"]}', style='Hint.TLabel').pack(side='left')
        ttk.Button(bar, text='Save', command=self.save).pack(side='right')
        ttk.Button(bar, text='Reload', command=self.reload).pack(side='right', padx=6)
        self.after(200, self._drain)
        self.after(1000, self.refresh_runs)

    # --- building blocks ---------------------------------------------------------------------------------------------

    def _page(self, notebook: ttk.Notebook, title: str, hint: str) -> ttk.Frame:
        outer = ttk.Frame(notebook, padding=14)
        notebook.add(outer, text=title)
        ttk.Label(outer, text=hint, style='Hint.TLabel', wraplength=900, justify='left').grid(row=0, column=0, columnspan=3, sticky='w', pady=(0, 10))
        outer.columnconfigure(1, weight=1)
        outer._row = 1  # type: ignore[attr-defined]
        return outer

    def _row(self, page: ttk.Frame) -> int:
        row = page._row  # type: ignore[attr-defined]
        page._row = row + 1  # type: ignore[attr-defined]
        return row

    def _entry(self, page: ttk.Frame, label: str, section: str, key: str, browse: str = '', hint: str = '', width: int = 60) -> None:
        row = self._row(page)
        ttk.Label(page, text=label).grid(row=row, column=0, sticky='w', pady=3, padx=(0, 10))
        variable = self.form.var(section, key, self.settings[section][key])
        if isinstance(self.settings[section][key], list):
            variable.set(json.dumps(self.settings[section][key]))
        ttk.Entry(page, textvariable=variable, width=width).grid(row=row, column=1, sticky='we', pady=3)
        if browse:
            ttk.Button(page, text='Browse…', command=lambda: self._browse(variable, browse)).grid(row=row, column=2, padx=(6, 0))
        if hint:
            ttk.Label(page, text=hint, style='Hint.TLabel').grid(row=self._row(page), column=1, sticky='w')

    def _check(self, page: ttk.Frame, label: str, section: str, key: str) -> None:
        variable = self.form.var(section, key, self.settings[section][key])
        ttk.Checkbutton(page, text=label, variable=variable).grid(row=self._row(page), column=0, columnspan=3, sticky='w', pady=3)

    def _combo(self, page: ttk.Frame, label: str, section: str, key: str, values: tuple[str, ...]) -> None:
        row = self._row(page)
        ttk.Label(page, text=label).grid(row=row, column=0, sticky='w', pady=3)
        variable = self.form.var(section, key, self.settings[section][key])
        ttk.Combobox(page, textvariable=variable, values=values, state='readonly', width=20).grid(row=row, column=1, sticky='w', pady=3)

    def _password(self, page: ttk.Frame, label: str, name: str) -> None:
        row = self._row(page)
        ttk.Label(page, text=label).grid(row=row, column=0, sticky='w', pady=3)
        variable = tk.StringVar(value=S.get_secret(self.settings, name))
        self.passwords[name] = variable
        ttk.Entry(page, textvariable=variable, width=30).grid(row=row, column=1, sticky='w', pady=3)
        env = self.settings[name].get('password_env')
        ttk.Label(page, text=f'Kept in plain text in radiologs_rca_settings.json. The environment variable {env}, when set, wins.',
                  style='Hint.TLabel').grid(row=self._row(page), column=1, sticky='w')

    def _browse(self, variable: tk.Variable, kind: str) -> None:
        start = str(S.resolve(self.settings, variable.get() or '.'))
        chosen = filedialog.askdirectory(initialdir=start) if kind == 'dir' else filedialog.askopenfilename(initialdir=str(Path(start).parent))
        if chosen:
            variable.set(chosen)

    # --- tabs --------------------------------------------------------------------------------------------------------

    def _tab_paths(self, notebook: ttk.Notebook) -> None:
        page = self._page(notebook, 'Folders', 'Where the CDR files and the SQC logfiles are read, where the runner keeps its '
                          'work and where the results are written. Relative paths are relative to the package folder.')
        self._entry(page, 'CDR folder', 'paths', 'cdr_dir', 'dir', 'Voice and Data CDR .csv files (a name containing "Data" is read as data sessions).')
        self._entry(page, 'Logfiles folder', 'paths', 'logs_dir', 'dir', '.sqc logfiles, sub folders included (the download writes one folder per day here).')
        self._entry(page, 'Work folder', 'paths', 'work_dir', 'dir', 'Staging of each day, state of the days and runs, runner logs.')
        self._entry(page, 'Output folder', 'paths', 'output_dir', 'dir', 'runs/<run>/ (run.json, merged/), days/<day>/ and _MERGED/ (every day).')
        ttk.Separator(page).grid(row=self._row(page), column=0, columnspan=3, sticky='we', pady=10)
        ttk.Label(page, text='Pipeline', style='Head.TLabel').grid(row=self._row(page), column=0, sticky='w')
        self._entry(page, 'Pipeline folder', 'pipeline', 'dir', 'dir', 'The radiologs_rca folder (the RCA logic, maintained apart).')
        self._entry(page, 'Logic version', 'pipeline', 'version', width=12,
                    hint='latest (the highest), or a version of the pipeline folder: ' + ', '.join(S.logic_versions(S.resolve(self.settings, self.settings['pipeline']['dir']))) + '.')
        self._entry(page, 'RCA rules file', 'pipeline', 'config', 'file', 'Empty: the radiologs_rca_config.json of the version run.')
        self._entry(page, 'Python of the pipeline', 'pipeline', 'python', 'file', 'Empty: the Python running this window.')
        self._combo(page, 'Rebuild KMZ from merged data', 'pipeline', 'rebuild_kmz', ('auto', 'always', 'never'))
        self._check(page, 'Keep OUTPUT/_MERGED with every day processed so far', 'pipeline', 'merge_all_days')
        self._check(page, 'Keep the results in the output folder (off: only in the database)', 'output', 'folder')
        self._entry(page, 'Runs to keep', 'output', 'keep_runs', width=8)

    def _tab_download(self, notebook: ttk.Notebook) -> None:
        page = self._page(notebook, 'Download', 'The logs are downloaded from a server that keeps a folder per campaign with a folder '
                          'per day (/2026 Q4/Logs/2026-11-18/...), found by themselves. Each cycle downloads only the days with failed calls in the CDR '
                          'that are not processed yet, by FTP first and by SFTP when FTP fails.')
        self._check(page, 'Download the logs before processing', 'download', 'enabled')
        self._combo(page, 'Protocol', 'download', 'protocol', ('ftp_then_sftp', 'sftp', 'ftp'))
        self._entry(page, 'Host', 'download', 'host')
        self._entry(page, 'FTP port', 'download', 'ftp_port', width=8)
        self._entry(page, 'SFTP port', 'download', 'sftp_port', width=8)
        self._entry(page, 'Username', 'download', 'username')
        self._password(page, 'Password', 'download')
        self._entry(page, 'SFTP private key file', 'download', 'key_file', 'file', 'Optional, instead of the password (SFTP only).')
        self._entry(page, 'Remote base folder', 'download', 'remote_base', hint='/ finds the campaigns by itself: <campaign>/<folder of logs>/<YYYY-MM-DD>/ (or a folder holding the day folders).')
        self._check(page, 'Delete the downloaded logs of a day once it is processed (downloaded again if it is processed again)',
                    'download', 'delete_logs_after_processing')
        self._check(page, 'Download only the logfiles holding the failed calls of the CDR', 'download', 'only_failed_call_logs')
        self._entry(page, 'Remote CDR folder', 'download', 'remote_cdr_dir', hint='Optional: a folder of CDR files to download too.')
        self._entry(page, 'CDR pattern', 'download', 'cdr_pattern', width=20)
        self._entry(page, 'Download command', 'download', 'command', hint='JSON list. Placeholders: {python}, {package}, {job_file}.')
        self._entry(page, 'Timeout (minutes)', 'download', 'timeout_minutes', width=8)
        button = ttk.Button(page, text='Test download server', command=lambda: self.run_runner(['--check']))
        button.grid(row=self._row(page), column=1, sticky='w', pady=10)

    def _tab_database(self, notebook: ttk.Notebook) -> None:
        page = self._page(notebook, 'Database', 'Each finished run is also written to SQL Server, where DT-Analyzer reads it '
                          '(table radiologs_rca_runs and one table per merged file). A run is complete only once all its rows are in.')
        self._check(page, 'Write the results to SQL Server', 'database', 'enabled')
        self._entry(page, 'Host', 'database', 'host')
        self._entry(page, 'Port', 'database', 'port', width=8)
        self._entry(page, 'Database', 'database', 'database')
        self._entry(page, 'Username', 'database', 'username')
        self._password(page, 'Password', 'database')
        self._combo(page, 'Encryption', 'database', 'encrypt', ('mandatory', 'optional', 'disabled'))
        self._check(page, 'Trust the server certificate', 'database', 'trust_server_certificate')
        self._entry(page, 'Rows per batch', 'database', 'batch_rows', width=8)
        button = ttk.Button(page, text='Test connection', command=lambda: self.run_runner(['--check']))
        button.grid(row=self._row(page), column=1, sticky='w', pady=10)

    def _tab_schedule(self, notebook: ttk.Notebook) -> None:
        page = self._page(notebook, 'Schedule', 'Watch checks for new logfiles and CDRs every few minutes and processes each day '
                          'as soon as it is ready; nightly does it once a day. Both retry failed days at the nightly time.')
        self._combo(page, 'Mode', 'schedule', 'mode', ('watch', 'nightly', 'manual'))
        self._entry(page, 'Check every (minutes)', 'schedule', 'poll_minutes', width=8)
        self._entry(page, 'Nightly at (HH:MM)', 'schedule', 'nightly_at', width=8)
        self._entry(page, 'Day ready after no change for (minutes)', 'schedule', 'settle_minutes', width=8)
        self._check(page, 'Process a day again when its logfiles, CDR rows or the RCA rules change', 'schedule', 'reprocess_on_change')
        self._entry(page, 'Days back to process (0: all)', 'schedule', 'max_days_back', width=8)
        if os.name == 'nt':
            ttk.Separator(page).grid(row=self._row(page), column=0, columnspan=3, sticky='we', pady=10)
            row = self._row(page)
            ttk.Button(page, text='Install as a Windows scheduled task', command=lambda: self._task('install')).grid(row=row, column=0, sticky='w')
            ttk.Button(page, text='Remove the scheduled task', command=lambda: self._task('remove')).grid(row=row, column=1, sticky='w')
            ttk.Label(page, text='The task starts the watch when the computer starts (run as administrator to install it).',
                      style='Hint.TLabel').grid(row=self._row(page), column=0, columnspan=3, sticky='w')

    def _tab_rules(self, notebook: ttk.Notebook) -> None:
        page = self._page(notebook, 'RCA rules', 'Thresholds and switches of the RCA (radiologs_rca_config.json of the pipeline). '
                          'Saving them makes the next cycle process every day again when "process again on change" is on.')
        canvas = tk.Canvas(page, highlightthickness=0)
        holder = ttk.Frame(canvas)
        scroll = ttk.Scrollbar(page, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        canvas.grid(row=1, column=0, columnspan=2, sticky='nsew')
        scroll.grid(row=1, column=2, sticky='ns')
        page.rowconfigure(1, weight=1)
        canvas.create_window((0, 0), window=holder, anchor='nw')
        holder.bind('<Configure>', lambda _e: canvas.configure(scrollregion=canvas.bbox('all')))
        self.rules_holder = holder
        self._load_rules()

    def _load_rules(self) -> None:
        for child in self.rules_holder.winfo_children():
            child.destroy()
        self.rules.clear()
        file = S.rules_path(self.settings)
        if not file.is_file():
            ttk.Label(self.rules_holder, text=f'Rules file not found: {file}').grid(row=0, column=0)
            return
        config = json.loads(file.read_text(encoding='utf-8'))
        row = 0
        for section, items in config.items():
            if not isinstance(items, dict):
                continue
            ttk.Label(self.rules_holder, text=items.get('_section', section), style='Head.TLabel').grid(row=row, column=0, columnspan=3, sticky='w', pady=(10, 4))
            row += 1
            for key, item in items.items():
                if key.startswith('_') or not isinstance(item, dict) or 'value' not in item:
                    continue
                value = item['value']
                ttk.Label(self.rules_holder, text=key.replace('_', ' ')).grid(row=row, column=0, sticky='w', padx=(0, 10))
                if isinstance(value, bool):
                    variable: tk.Variable = tk.BooleanVar(value=value)
                    ttk.Checkbutton(self.rules_holder, variable=variable).grid(row=row, column=1, sticky='w')
                else:
                    variable = tk.StringVar(value=str(value))
                    ttk.Entry(self.rules_holder, textvariable=variable, width=10, justify='right').grid(row=row, column=1, sticky='w')
                ttk.Label(self.rules_holder, text=item.get('unit', '')).grid(row=row, column=2, sticky='w', padx=6)
                ttk.Label(self.rules_holder, text=item.get('description', ''), style='Hint.TLabel', wraplength=520,
                          justify='left').grid(row=row, column=3, sticky='w', pady=2)
                self.rules[(section, key)] = (variable, value)
                row += 1
        self.rules_config = config

    def _tab_runs(self, notebook: ttk.Notebook) -> None:
        page = ttk.Frame(notebook, padding=10)
        notebook.add(page, text='Runs')
        buttons = ttk.Frame(page)
        buttons.pack(fill='x')
        for text, args in (('Check', ['--check']), ('Run once now', ['--once']), ('Run once (no download)', ['--once', '--no-fetch']),
                           ('Start watching', ['--watch'])):
            ttk.Button(buttons, text=text, command=lambda a=args: self.run_runner(a)).pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text='Stop', command=self.stop).pack(side='left', padx=(0, 6))
        ttk.Button(buttons, text='Open output folder', command=self.open_output).pack(side='right')
        self.status_line = ttk.Label(page, text='', style='Hint.TLabel')
        self.status_line.pack(fill='x', pady=6)
        columns = ('day', 'status', 'logfiles', 'cdr_rows', 'calls', 'run', 'message')
        self.days = ttk.Treeview(page, columns=columns, show='headings', height=9)
        for column, width in zip(columns, (95, 95, 70, 80, 60, 130, 380)):
            self.days.heading(column, text=column.replace('_', ' ').capitalize())
            self.days.column(column, width=width, anchor='e' if column in ('logfiles', 'cdr_rows', 'calls') else 'w')
        self.days.pack(fill='x')
        self.console = tk.Text(page, height=14, wrap='none', font=('Consolas', 9))
        self.console.pack(fill='both', expand=True, pady=(8, 0))

    # --- actions -----------------------------------------------------------------------------------------------------

    def collect(self) -> dict[str, Any]:
        settings = S.load_settings(self.settings_file)
        self.form.apply(settings)
        return settings

    def save(self) -> bool:
        try:
            settings = self.collect()
            problems = S.validate(settings)
            if problems and not messagebox.askyesno(TITLE, 'Save anyway?\n\n' + '\n'.join(problems)):
                return False
            S.save_settings(settings, self.settings_file)
            for name, variable in self.passwords.items():
                if variable.get() != S.get_secret(settings, name):
                    S.set_secret(settings, name, variable.get())
            self._save_rules(settings)
            self.settings = S.load_settings(self.settings_file)
            self.status_line.configure(text='Saved.')
            return True
        except (ValueError, OSError) as exc:
            messagebox.showerror(TITLE, str(exc))
            return False

    def _save_rules(self, settings: dict[str, Any]) -> None:
        if not self.rules:
            return
        changed = False
        for (section, key), (variable, original) in self.rules.items():
            raw = variable.get()
            if isinstance(original, bool):
                value: Any = bool(raw)
            else:
                text = str(raw).strip()
                try:
                    value = int(text) if isinstance(original, int) and text.lstrip('-').isdigit() else float(text)
                except ValueError:
                    raise ValueError(f'RCA rule {section} → {key} must be a number.')
            if value != original:
                self.rules_config[section][key]['value'] = value
                changed = True
        if changed:
            file = S.rules_path(settings)
            tmp = file.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.rules_config, indent=4, ensure_ascii=False) + '\n', encoding='utf-8')
            os.replace(tmp, file)
            self._load_rules()

    def reload(self) -> None:
        self.settings = S.load_settings(self.settings_file)
        for (section, key), (variable, kind) in self.form.vars.items():
            value = self.settings[section][key]
            variable.set(json.dumps(value) if kind is list else value)
        for name, variable in self.passwords.items():
            variable.set(S.get_secret(self.settings, name))
        self._load_rules()
        self.status_line.configure(text='Reloaded from disk.')

    def run_runner(self, args: list[str]) -> None:
        if self.process and self.process.poll() is None:
            messagebox.showinfo(TITLE, 'A run is going on. Stop it first.')
            return
        if not self.save():
            return
        command = [*S.runner_command(), *args]
        if self.settings_file:
            command += ['--settings', self.settings_file]
        self.console.insert('end', f'\n> {" ".join(args)}\n')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding='utf-8', errors='replace', creationflags=flags,
                                        env=dict(os.environ, PYTHONUNBUFFERED='1'))
        threading.Thread(target=self._pump, args=(self.process,), daemon=True).start()
        self.notebook.select(len(self.notebook.tabs()) - 1)

    def _pump(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            self.output.put(line)
        self.output.put(f'[ended with exit code {process.wait()}]\n')

    def _drain(self) -> None:
        while not self.output.empty():
            self.console.insert('end', self.output.get())
            self.console.see('end')
        self.after(200, self._drain)

    def stop(self) -> None:
        work = S.resolve(self.settings, self.settings['paths']['work_dir'])
        work.mkdir(parents=True, exist_ok=True)
        (work / 'radiologs_rca.stop').write_text('stop', encoding='utf-8')
        if self.process and self.process.poll() is None:
            self.process.terminate()
        self.console.insert('end', '[stop requested: a running watch, also the scheduled task, ends within 10 seconds]\n')

    def open_output(self) -> None:
        folder = S.resolve(self.settings, self.settings['paths']['output_dir'])
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == 'nt':
            os.startfile(folder)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(folder)])

    def _task(self, action: str) -> None:
        script = S.PACKAGE_ROOT / 'deploy' / 'windows' / ('install_task.ps1' if action == 'install' else 'remove_task.ps1')
        subprocess.Popen(['powershell', '-ExecutionPolicy', 'Bypass', '-Command',
                          f'Start-Process powershell -Verb RunAs -ArgumentList \'-ExecutionPolicy Bypass -File "{script}"\''])

    def refresh_runs(self) -> None:
        work = S.resolve(self.settings, self.settings['paths']['work_dir'])
        status_file = work / 'radiologs_rca_status.json'
        if status_file.is_file():
            try:
                status = json.loads(status_file.read_text(encoding='utf-8'))
                parts = [f"State: {status.get('state', '')}", status.get('step') or '',
                         f"next check {status['next_check']}" if status.get('next_check') else '',
                         f"last run {status['last_run']} ({status.get('last_run_status', '')})" if status.get('last_run') else '',
                         f"last error: {status['last_error']}" if status.get('last_error') else '']
                self.status_line.configure(text='  ·  '.join(part for part in parts if part))
            except ValueError:
                pass
        state = work / 'radiologs_rca_state.sqlite'
        if state.is_file():
            try:
                conn = sqlite3.connect(f'file:{state}?mode=ro', uri=True, timeout=2)
                rows = conn.execute('SELECT day, status, logfiles, cdr_rows, calls, last_run_id, message FROM days ORDER BY day DESC').fetchall()
                conn.close()
                self.days.delete(*self.days.get_children())
                for row in rows:
                    self.days.insert('', 'end', values=['' if value is None else value for value in row])
            except sqlite3.Error:
                pass
        self.after(5000, self.refresh_runs)


def main() -> None:
    settings_file = None
    if '--settings' in sys.argv:
        settings_file = sys.argv[sys.argv.index('--settings') + 1]
    App(settings_file).mainloop()


if __name__ == '__main__':
    main()
