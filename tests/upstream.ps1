#Requires -Version 7.3
param([string]$Pattern = 'test*.py')
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path -Parent $PSScriptRoot
$previousExe = $env:KRITA_AGENT_EXE
$previousMode = $env:ARTLAB_TEST_REFERENCE
$previousEncoding = $env:PYTHONUTF8
Push-Location -LiteralPath $root
try {
    & .venv/Scripts/python.exe -B tests/fixtures/reference/check.py
    $package = Get-Content -LiteralPath 'tests/fixtures/reference/package.json' -Raw | ConvertFrom-Json
    $release = $package.name
    $path = "runtime/$release/bin/krita.exe"
    if (!(Test-Path -LiteralPath $path -PathType Leaf)) {
        $archive = "build/$release.zip"
        if (!(Test-Path -LiteralPath $archive)) {
            curl.exe -fLsS --retry 3 $package.url -o "$archive.part"
            if ((Get-FileHash -LiteralPath "$archive.part").Hash -ne $package.zip_sha256) { throw 'Unexpected reference ZIP' }
            Rename-Item -LiteralPath "$archive.part" -NewName "$release.zip"
        }
        if ((Get-FileHash -LiteralPath $archive).Hash -ne $package.zip_sha256) { throw 'Unexpected reference ZIP' }
        if (Test-Path -LiteralPath "runtime/$release") { throw "Incomplete installation in runtime/$release" }
        tar.exe -xf $archive -C runtime
    }
    $env:KRITA_AGENT_EXE = (Resolve-Path -LiteralPath $path).Path
    $env:ARTLAB_TEST_REFERENCE = '1'
    $env:PYTHONUTF8 = '1'
    & .venv/Scripts/python.exe -B -m unittest discover -s tests/native -p $Pattern -v
} finally {
    $env:KRITA_AGENT_EXE = $previousExe
    $env:ARTLAB_TEST_REFERENCE = $previousMode
    $env:PYTHONUTF8 = $previousEncoding
    Pop-Location
}
