#Requires -Version 7.3
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = $PSScriptRoot
Push-Location -LiteralPath $root
try {
    foreach ($file in 'pyproject.toml','src/krita/CMakeLists.txt','src/artlab/__init__.py','src/artlab/native/integrate.cmake','tools/native/locks/kde-packages.json') {
        if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Incomplete checkout, missing $file" }
    }
    foreach ($dir in 'build','runtime','artworks','work','.codex') {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    if (!(Test-Path -LiteralPath '.venv/Scripts/python.exe')) { python -m venv .venv }
    $py = (Resolve-Path -LiteralPath '.venv/Scripts/python.exe').Path
    & $py -m pip install --disable-pip-version-check -r requirements.txt
    & .venv/Scripts/uv.exe pip install --link-mode copy --python $py -e .
    & $py -B tests/selection.py --schema

    # Codex needs absolute paths. Leave an existing local configuration untouched.
    if (!(Test-Path -LiteralPath '.codex/config.toml')) {
        $command = ConvertTo-Json -InputObject $py -Compress
        $script = ConvertTo-Json -InputObject (Join-Path $root 'tools/studio.py') -Compress
        $cwd = ConvertTo-Json -InputObject $root -Compress
        @"
[mcp_servers.krita_artlab]
command = $command
args = ["-B", $script, "mcp"]
cwd = $cwd
startup_timeout_sec = 45
tool_timeout_sec = 180
"@ | Set-Content -LiteralPath '.codex/config.toml' -Encoding utf8NoBOM
    }
} finally {
    Pop-Location
}
