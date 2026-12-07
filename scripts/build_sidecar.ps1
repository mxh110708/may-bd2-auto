param(
    [string]$OutputDir = "dist\MayBD2Sidecar",
    [string]$ZipPath = "dist\may-bd2-auto-sidecar-win64.zip",
    [string]$Version = "",
    [switch]$NoRestore,
    [switch]$SkipTests,
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$repoPrefix = $repoRoot + [IO.Path]::DirectorySeparatorChar
$sidecarRoot = Join-Path $repoRoot "tools\sidecar"
$solution = Join-Path $sidecarRoot "MayBD2Sidecar.sln"
$project = Join-Path $sidecarRoot "MayBD2Sidecar\MayBD2Sidecar.csproj"
$utf8NoBom = [Text.UTF8Encoding]::new($false)

function Resolve-OutputPath([string]$Path) {
    if (-not [IO.Path]::IsPathRooted($Path)) {
        $Path = Join-Path $repoRoot $Path
    }
    $absolute = [IO.Path]::GetFullPath($Path).TrimEnd('\', '/')
    if (-not $absolute.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Sidecar output must be inside the repository. Path: $absolute"
    }

    for ($current = $absolute; $current -ne $repoRoot; $current = Split-Path -Parent $current) {
        $item = Get-Item -LiteralPath $current -Force -ErrorAction SilentlyContinue
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Sidecar output path crosses a filesystem link. Path: $current"
        }
    }
    return $absolute
}

function Invoke-Checked([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable $($Arguments -join ' ') failed with exit code $LASTEXITCODE."
    }
}

$absOut = Resolve-OutputPath $OutputDir
if (-not $SkipZip) {
    $absZip = Resolve-OutputPath $ZipPath
    $shaPath = Resolve-OutputPath "$absZip.sha256"
    $outputPrefix = $absOut + [IO.Path]::DirectorySeparatorChar
    if ($absZip -eq $absOut -or $absZip.StartsWith($outputPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "ZipPath must be outside the publish directory."
    }
}

if ([string]::IsNullOrWhiteSpace($Version)) {
    $pyproject = Join-Path $repoRoot "pyproject.toml"
    if (Test-Path -LiteralPath $pyproject) {
        $match = Select-String -LiteralPath $pyproject -Pattern '^\s*version\s*=\s*"([^"]+)"' | Select-Object -First 1
        if ($match) {
            $Version = $match.Matches[0].Groups[1].Value.Trim()
        }
    }
}
if ([string]::IsNullOrWhiteSpace($Version)) {
    $projectXml = [xml](Get-Content -LiteralPath $project -Raw)
    $versionNode = $projectXml.SelectSingleNode("/Project/PropertyGroup/Version[not(@Condition)]")
    $Version = if ($versionNode) { $versionNode.InnerText } else { "0.1.0" }
}
$restoreArgs = @()
if ($NoRestore) {
    $restoreArgs += "--no-restore"
}

Push-Location -LiteralPath $repoRoot
try {
    if (-not $SkipTests) {
        Invoke-Checked "dotnet" (@("test", $solution, "-c", "Release") + $restoreArgs)
    }

    if (Test-Path -LiteralPath $absOut) {
        if (-not (Test-Path -LiteralPath $absOut -PathType Container)) {
            throw "OutputDir must be a directory. Path: $absOut"
        }
        $linkedChild = Get-ChildItem -LiteralPath $absOut -Force -Recurse -Attributes ReparsePoint |
            Select-Object -First 1
        if ($linkedChild) {
            throw "Publish directory contains a filesystem link. Path: $($linkedChild.FullName)"
        }
        Remove-Item -LiteralPath $absOut -Recurse -Force
    }
    New-Item -ItemType Directory -Path $absOut -Force | Out-Null

    $publishArgs = @(
        "publish", $project, "-c", "Release", "-r", "win-x64", "--self-contained", "true",
        "-o", $absOut, "-p:MayBD2SidecarVersion=$Version"
    ) + $restoreArgs
    Invoke-Checked "dotnet" $publishArgs

    Copy-Item -LiteralPath (Join-Path $sidecarRoot "LICENSE-dustweave-MIT.txt") -Destination $absOut
    $manifest = [ordered]@{
        id       = "dotnet-sidecar"
        version  = $Version
        built_at = [DateTimeOffset]::UtcNow.ToString("o")
        entry    = "MayBD2Sidecar.exe"
        features = @("soul", "lastnight", "fishing", "territory", "territorydefense")
    }
    $manifestJson = ($manifest | ConvertTo-Json) + "`n"
    [IO.File]::WriteAllText((Join-Path $absOut "plugin_manifest.json"), $manifestJson, $utf8NoBom)
    $utilityHostPath = Join-Path $absOut "utility-host.json"
    [IO.File]::WriteAllText($utilityHostPath, '{"protocol": 1}', $utf8NoBom)

    $executable = Join-Path $absOut $manifest.entry
    Invoke-Checked $executable @("--version")
    Invoke-Checked $executable @("--soul-self-check")
    Invoke-Checked $executable @("--self-check")
    if (-not (Test-Path -LiteralPath $utilityHostPath -PathType Leaf)) {
        throw "Missing utility-host.json in the publish directory."
    }
    $utilityHost = Get-Content -LiteralPath $utilityHostPath -Raw | ConvertFrom-Json
    if (($utilityHost.protocol -isnot [int] -and $utilityHost.protocol -isnot [long]) -or $utilityHost.protocol -ne 1) {
        throw "utility-host.json must declare protocol 1."
    }

    if (-not $SkipZip) {
        New-Item -ItemType Directory -Path (Split-Path -Parent $absZip) -Force | Out-Null
        if (Test-Path -LiteralPath $absZip -PathType Leaf) {
            Remove-Item -LiteralPath $absZip -Force
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::CreateFromDirectory($absOut, $absZip)
        $hash = (Get-FileHash -LiteralPath $absZip -Algorithm SHA256).Hash.ToLowerInvariant()
        $fileName = [IO.Path]::GetFileName($absZip)
        [IO.File]::WriteAllText($shaPath, "$hash  $fileName`n", $utf8NoBom)
    }
}
finally {
    Pop-Location
}
