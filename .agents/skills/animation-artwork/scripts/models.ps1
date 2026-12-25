# Optional public SAM 2.1 weights. This command never runs when the skill is loaded.
param(
    [ValidateSet("small", "large")][string]$Size = "small",
    [string]$Root = (Join-Path $HOME '.cache/artlab/segmentation'),
    [switch]$Download
)
$ErrorActionPreference = "Stop"
$spec = @{
    small = @("ee5bba1d82bb8749febdf90f45e84b687142ba03", "0a4067b11ce1e23d5229203f11c718a823060d15a4b23fa2372a7d4b77cbbc60", 184305280)
    large = @("665f8e2ad61cf5f53d65644ff27c8ee525124610", "dc407dce21301fd94abb395c5099b4f2c455fdc8a8f261ac3d0ea6d4cd197230", 897897416)
}
$revision, $hash, $bytes = $spec[$Size]
$folder = Join-Path $Root "sam2.1-hiera-$Size"
$url = "https://huggingface.co/facebook/sam2.1-hiera-$Size/resolve/$revision"
if ($Download -and !(Test-Path -LiteralPath $folder)) {
    New-Item -ItemType Directory -Path $folder | Out-Null
}
foreach ($name in 'config.json','processor_config.json','preprocessor_config.json','README.md','model.safetensors') {
    $path = Join-Path $folder $name
    $existing = Test-Path -LiteralPath $path -PathType Leaf
    $file = $path
    if (!$existing) {
        if (!$Download) { throw "Missing $path. Use -Download for the public Meta files." }
        $file = "$path.partial"
        if ($name -ne 'model.safetensors' -or !(Test-Path -LiteralPath $file) -or (Get-Item -LiteralPath $file).Length -lt $bytes) {
            & curl.exe --fail --silent --show-error --location --retry 2 --connect-timeout 20 --max-time 600 --continue-at - --output $file "$url/$name"
            if ($LASTEXITCODE -ne 0) { throw "Interrupted downloading $name. Partial data stays in $file." }
        }
    }
    if ($name -eq 'model.safetensors') {
        if ((Get-Item -LiteralPath $file).Length -ne $bytes -or (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $hash) {
            throw "Weight integrity mismatch. Check $file before use."
        }
    } elseif ($name.EndsWith('.json')) {
        $null = Get-Content -LiteralPath $file -Raw | ConvertFrom-Json
    }
    if (!$existing) { Move-Item -LiteralPath $file -Destination $path }
}
Write-Output "Verified $folder @ $revision ($hash)"
