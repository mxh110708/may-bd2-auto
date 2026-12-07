param(
    [string]$PortableDir = "dist\MayBD2Auto",
    [string]$SidecarDir = "dist\MayBD2Sidecar",
    [string]$OutputDir = "dist\MayBD2Auto-Full",
    [string]$ZipPath = "dist\may-bd2-auto-full-win64.zip",
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
function Resolve-BuildPath([string]$Value) {
    if ([System.IO.Path]::IsPathRooted($Value)) {
        return [System.IO.Path]::GetFullPath($Value)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $repoRoot $Value))
}
$absPortable = Resolve-BuildPath $PortableDir
$absSidecar = Resolve-BuildPath $SidecarDir
$absOut = Resolve-BuildPath $OutputDir
$absZip = Resolve-BuildPath $ZipPath

if (-not (Test-Path -LiteralPath (Join-Path $absPortable "MayBD2Auto.exe"))) {
    throw "Invalid PortableDir (MayBD2Auto.exe not found): $absPortable"
}
foreach ($required in @("MayBD2Sidecar.exe", "plugin_manifest.json", "utility-host.json")) {
    if (-not (Test-Path -LiteralPath (Join-Path $absSidecar $required))) {
        throw "Invalid SidecarDir ($required not found): $absSidecar"
    }
}

Write-Host "[1/4] Preparing full output directory: $absOut"
if (Test-Path -LiteralPath $absOut) {
    Remove-Item -LiteralPath $absOut -Recurse -Force
}
Copy-Item -LiteralPath $absPortable -Destination $absOut -Recurse -Force

Write-Host "[2/4] Bundling .NET 8 sidecar plugin into plugins\dotnet-sidecar..."
$pluginDst = Join-Path $absOut "plugins\dotnet-sidecar"
New-Item -ItemType Directory -Path (Split-Path -Parent $pluginDst) -Force | Out-Null
Copy-Item -LiteralPath $absSidecar -Destination $pluginDst -Recurse -Force

$configsDir = Join-Path $absOut "configs"
New-Item -ItemType Directory -Path $configsDir -Force | Out-Null
$pluginsState = [ordered]@{
    "dotnet-sidecar" = [ordered]@{
        enabled = $true
    }
}
$pluginsJson = ($pluginsState | ConvertTo-Json -Depth 4) + "`n"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $configsDir "plugins.json"), $pluginsJson, $utf8NoBom)

Write-Host "[3/4] Running full-package plugin verification..."
$runtimePython = Join-Path $absOut "runtime\python.exe"
if (Test-Path -LiteralPath $runtimePython) {
    Push-Location $absOut
    try {
        & $runtimePython -c "from pathlib import Path; from src.utils import plugin_manager; st = plugin_manager.inspect_plugin('dotnet-sidecar', root=Path('.')); assert st.installed and st.healthy and st.enabled, st; feats = [f.key for f in plugin_manager.active_features(root=Path('.'))]; assert 'soul' in feats, feats; print('FULL PACKAGE PLUGIN OK:', st.version, feats)"
        if ($LASTEXITCODE -ne 0) {
            throw "Full package plugin verification failed (exit $LASTEXITCODE)."
        }
    } finally {
        Pop-Location
    }
}

if (-not $SkipZip) {
    Write-Host "[4/4] Creating full archive: $absZip"
    $zipParent = Split-Path -Parent $absZip
    if (-not (Test-Path -LiteralPath $zipParent)) {
        New-Item -ItemType Directory -Path $zipParent -Force | Out-Null
    }
    if (Test-Path -LiteralPath $absZip) {
        Remove-Item -LiteralPath $absZip -Force
    }
    Compress-Archive -Path $absOut -DestinationPath $absZip -CompressionLevel Optimal
    $hash = (Get-FileHash -LiteralPath $absZip -Algorithm SHA256).Hash.ToLowerInvariant()
    $shaPath = "$absZip.sha256"
    "$hash  $(Split-Path -Leaf $absZip)" | Set-Content -LiteralPath $shaPath -Encoding ASCII
    Write-Host "SHA256: $hash"
} else {
    Write-Host "[4/4] Skipping zip creation (-SkipZip)."
}

Write-Host "Full build complete: $absOut"
