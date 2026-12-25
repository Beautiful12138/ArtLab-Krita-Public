$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = "1"
& "$PSScriptRoot\.venv\Scripts\python.exe" -B "$PSScriptRoot\tools\studio.py" @args
exit $LASTEXITCODE
