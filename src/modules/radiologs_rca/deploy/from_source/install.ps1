# Windows, without the executable: creates .venv with Python 3.15 (the version of DT-Analyzer) and the packages.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$venv = Join-Path $root '.venv'
if (-not (Test-Path (Join-Path $venv 'Scripts\python.exe'))) {
    if (Get-Command py -ErrorAction SilentlyContinue) { & py -3.15 -m venv $venv }
    elseif (Get-Command uv -ErrorAction SilentlyContinue) { & uv venv --python 3.15 $venv }
    else { Write-Host 'Install Python 3.15 from https://www.python.org/downloads/ (with the py launcher) and run this again.'; exit 1 }
}
$python = Join-Path $venv 'Scripts\python.exe'
& $python -m pip install --upgrade pip
& $python -m pip install -r (Join-Path $root 'radiologs_rca\requirements.txt') -r (Join-Path $root 'radiologs_rca_runner\requirements.txt')
& $python (Join-Path $root 'radiologs_rca_runner\radiologs_rca_run.py') --check
Write-Host 'Installed. Open the window with: .venv\Scripts\pythonw.exe radiologs_rca_runner\radiologs_rca_app.py'
