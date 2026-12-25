#Requires -Version 7.3
[CmdletBinding(DefaultParameterSetName = 'Full')]
param(
    [ValidateRange(1, 256)][int]$Jobs = 12,
    [Parameter(ParameterSetName = 'Dev', Mandatory)][switch]$Dev,
    [Parameter(ParameterSetName = 'Dev')][ValidatePattern('^[A-Za-z0-9_][A-Za-z0-9_.-]*$')][string]$Target
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Run ./setup.ps1 before building.' }
$previousJobs = $env:KRITA_JOBS
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:KRITA_JOBS = "$Jobs"
    if ($Dev) {
        if (!(Test-Path -LiteralPath 'build/T001/qt6/obj/build.ninja')) {
            throw 'No configured build. Run ./build.ps1 once before using -Dev.'
        }
        if ($Target) {
            & $python tools/build.py build --target $Target
        } else {
            & $python tools/build.py build
        }
        return
    }
    & $python tools/fetch.py
    & $python tools/build.py prepare deps configure build install smoke package verify
    & $python tools/publish.py
} finally {
    $env:KRITA_JOBS = $previousJobs
    Pop-Location
}
