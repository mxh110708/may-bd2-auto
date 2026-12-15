param(
    [string]$OutputDir = "dist\MayBD2Auto",
    [string]$ZipPath = "dist\may-bd2-auto-portable-win64.zip",
    [string]$PythonVersion = "3.12",
    [string]$PythonSourceDir = "",
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path -LiteralPath (Split-Path -Parent $PSScriptRoot)).Path
$absOut = [System.IO.Path]::GetFullPath((Join-Path $repoRoot $OutputDir))
$absZip = [System.IO.Path]::GetFullPath((Join-Path $repoRoot $ZipPath))

function Resolve-UvCommand {
    $cmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($cmd) { return , @($cmd.Source) }
    $py = Get-Command python -ErrorAction SilentlyContinue
    if ($py) {
        & $py.Source -m uv --version 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { return , @($py.Source, "-m", "uv") }
    }
    throw "uv is required to build the portable bundle. Install uv first (e.g. python -m pip install uv)."
}

function Invoke-Uv {
    param([string[]]$UvCmd, [string[]]$UvArgs)
    if ($UvCmd.Count -eq 1) {
        & $UvCmd[0] @UvArgs
    } else {
        & $UvCmd[0] $UvCmd[1..($UvCmd.Count - 1)] @UvArgs
    }
    if ($LASTEXITCODE -ne 0) {
        throw "uv failed (exit $LASTEXITCODE): $($UvArgs -join ' ')"
    }
}

[string[]]$uvCmd = @(Resolve-UvCommand)

Write-Host "[1/6] Locating standalone Python $PythonVersion..."
if ([string]::IsNullOrWhiteSpace($PythonSourceDir)) {
    Invoke-Uv -UvCmd $uvCmd -UvArgs @("python", "install", $PythonVersion, "--managed-python")
    $pyExe = if ($uvCmd.Count -eq 1) {
        & $uvCmd[0] python find $PythonVersion --managed-python
    } else {
        & $uvCmd[0] $uvCmd[1..($uvCmd.Count - 1)] python find $PythonVersion --managed-python
    }
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($pyExe)) {
        throw "Could not locate uv managed Python $PythonVersion."
    }
    $PythonSourceDir = Split-Path -Parent ($pyExe.Trim())
}
if (-not (Test-Path -LiteralPath (Join-Path $PythonSourceDir "python.exe"))) {
    throw "Invalid PythonSourceDir (python.exe not found): $PythonSourceDir"
}
Write-Host "Using standalone Python at: $PythonSourceDir"

Write-Host "[2/6] Preparing output directory: $absOut"
if (Test-Path -LiteralPath $absOut) {
    Remove-Item -LiteralPath $absOut -Recurse -Force
}
New-Item -ItemType Directory -Path $absOut -Force | Out-Null
$runtimeDir = Join-Path $absOut "runtime"
Copy-Item -LiteralPath $PythonSourceDir -Destination $runtimeDir -Recurse -Force
$extManaged = Join-Path $runtimeDir "EXTERNALLY-MANAGED"
if (Test-Path -LiteralPath $extManaged) {
    Remove-Item -LiteralPath $extManaged -Force
}
$runtimePython = Join-Path $runtimeDir "python.exe"

Write-Host "[3/6] Installing runtime dependencies into portable runtime..."
$reqFile = Join-Path $repoRoot "requirements.txt"
Invoke-Uv -UvCmd $uvCmd -UvArgs @("pip", "install", "--python", $runtimePython, "--break-system-packages", "--no-deps", "-r", $reqFile)

Write-Host "[4/6] Copying application files..."
$copyItems = @(
    "main.py",
    "main_debug.py",
    "pyproject.toml",
    "requirements.txt",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "src",
    "icons",
    "assets",
    "i18n",
    "ok_templates",
    "recognition-assets\template-assets",
    "tools\clone_desktop"
)
foreach ($rel in $copyItems) {
    $srcPath = Join-Path $repoRoot $rel
    if (-not (Test-Path -LiteralPath $srcPath)) {
        continue
    }
    $dstPath = Join-Path $absOut $rel
    $dstParent = Split-Path -Parent $dstPath
    if (-not (Test-Path -LiteralPath $dstParent)) {
        New-Item -ItemType Directory -Path $dstParent -Force | Out-Null
    }
    Copy-Item -LiteralPath $srcPath -Destination $dstPath -Recurse -Force
}

# Remove __pycache__ and .pyc before clean compile
Get-ChildItem -LiteralPath $absOut -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Where-Object { -not $_.FullName.StartsWith($runtimeDir, [System.StringComparison]::OrdinalIgnoreCase) } |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

New-Item -ItemType Directory -Path (Join-Path $absOut "configs") -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $absOut "logs") -Force | Out-Null

# Write .portable_version.json from current git HEAD for built-in updater
$updateBranch = & $runtimePython -c "import sys,tomllib; print('beta' if '-beta.' in tomllib.load(open(sys.argv[1], 'rb'))['project']['version'] else 'main')" (Join-Path $absOut 'pyproject.toml')
if ($LASTEXITCODE -ne 0 -or $updateBranch -notin @('main', 'beta')) {
    throw 'Could not determine portable update channel.'
}
$gitMeta = & git -C $repoRoot log -1 --format="%H`n%h`n%an`n%cI`n%s" 2>$null
if ($LASTEXITCODE -eq 0 -and $gitMeta) {
    $lines = @($gitMeta -split "`r?`n")
    if ($lines.Count -ge 5) {
        $metaObj = [ordered]@{
            repo      = "mxh110708/may-bd2-auto"
            branch    = $updateBranch
            sha       = $lines[0].Trim()
            short_sha = $lines[1].Trim()
            author    = $lines[2].Trim()
            date      = $lines[3].Trim()
            message   = $lines[4].Trim()
            built_at  = (Get-Date).ToString("o")
        }
        $metaJson = ($metaObj | ConvertTo-Json -Depth 4) + "`n"
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText((Join-Path $absOut ".portable_version.json"), $metaJson, $utf8NoBom)
    }
}

Write-Host "[5/6] Compiling MayBD2Auto.exe launcher..."
$csc = Join-Path $env:SystemRoot "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $csc)) {
    $csc = Join-Path $env:SystemRoot "Microsoft.NET\Framework\v4.0.30319\csc.exe"
}
if (-not (Test-Path -LiteralPath $csc)) {
    throw "csc.exe (.NET Framework 4) not found."
}
$launcherSrc = Join-Path $repoRoot "tools\portable\MayBD2AutoLauncher.cs"
$launcherManifest = Join-Path $repoRoot "tools\portable\MayBD2Auto.manifest"
$iconFile = Join-Path $repoRoot "icons\icon.ico"
$launcherExe = Join-Path $absOut "MayBD2Auto.exe"

$cscArgs = @(
    "/nologo",
    "/optimize+",
    "/codepage:65001",
    "/target:winexe",
    "/out:$launcherExe",
    "/win32manifest:$launcherManifest"
)
if (Test-Path -LiteralPath $iconFile) {
    $cscArgs += "/win32icon:$iconFile"
}
$cscArgs += @(
    "/r:System.Windows.Forms.dll",
    $launcherSrc
)
& $csc @cscArgs
if ($LASTEXITCODE -ne 0) {
    throw "Failed to compile MayBD2Auto.exe (exit $LASTEXITCODE)."
}

Write-Host "[6/6] Pre-compiling bytecode and running smoke check..."
& $runtimePython -m compileall -q (Join-Path $absOut "main.py") (Join-Path $absOut "src")
if ($LASTEXITCODE -ne 0) {
    throw "Bytecode compilation failed."
}

Push-Location $absOut
try {
    $env:QT_QPA_PLATFORM = "offscreen"
    & $runtimePython -c "import win32api, win32gui, win32ui, PySide6, cv2, openvino, onnxocr, ok, src.config, src.ui.shell.home, src.ui.shell.about_page, src.ui.shell.problem_page, src.utils.clone_desktop, src.utils.clone_quality, src.utils.portable_updater; print('PORTABLE OK:', src.config.config['gui_title'], src.config.config['version'])"
    if ($LASTEXITCODE -ne 0) {
        throw "Portable runtime smoke check failed (exit $LASTEXITCODE)."
    }
} finally {
    Pop-Location
}

if (-not $SkipZip) {
    $zipParent = Split-Path -Parent $absZip
    if (-not (Test-Path -LiteralPath $zipParent)) {
        New-Item -ItemType Directory -Path $zipParent -Force | Out-Null
    }
    if (Test-Path -LiteralPath $absZip) {
        Remove-Item -LiteralPath $absZip -Force
    }
    Write-Host "Creating portable archive: $absZip"
    Compress-Archive -Path $absOut -DestinationPath $absZip -CompressionLevel Optimal
    $hash = (Get-FileHash -LiteralPath $absZip -Algorithm SHA256).Hash.ToLowerInvariant()
    $shaPath = "$absZip.sha256"
    "$hash  $(Split-Path -Leaf $absZip)" | Set-Content -LiteralPath $shaPath -Encoding ASCII
    Write-Host "SHA256: $hash"
}

Write-Host "Portable build complete: $absOut"
