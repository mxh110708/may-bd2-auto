# Offline tests. Load only the functions under test, never the installation entry point.
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot '..\tools\clone_desktop\setup.ps1'
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($source, [ref]$null, [ref]$errors)
if ($errors) { throw $errors[0] }
$names = @('Apply-RdpQualityPolicies', 'Restore-RdpQualityPolicies', 'Uninstall', 'Invoke-AdminPart')
foreach ($node in $ast.EndBlock.Statements) {
    if ($node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -in $names) {
        . ([scriptblock]::Create($node.Extent.Text))
    }
}

$winStationsKey = 'mock-interval'
$tsPolicyKey = 'mock-policy'
$clientKey = 'mock-client'
$tsKey = 'mock-service'
$DataDir = Join-Path $PSScriptRoot 'mock-display-fixtures'
$values = @{ DWMFRAMEINTERVAL = 33; AVC444ModePreferred = 0; AVCHardwareEncodePreferred = 1 }
$removed = [System.Collections.Generic.List[string]]::new()
function Get-ItemProperty($Path, $Name) { [pscustomobject]$values }
function Set-ItemProperty($Path, $Name, $Value, $Type) { $values[$Name] = $Value }
function Remove-ItemProperty($Path, $Name, $ErrorAction) { $values.Remove($Name) }
function Test-Path($LiteralPath) { $true }
function Remove-Item($LiteralPath, [switch]$Force) { $removed.Add([IO.Path]::GetFileName($LiteralPath)) }
function Write-State($state) {}
function Read-State { if ($script:blocked) { throw 'Read before check' }; @{} }
function Test-ChildSessions { $false }
function Say($text) {}
function Invoke-Elevated { $authorized }

# Only the function bodies above are loaded. None of the Win32 types from setup.ps1 exist here.
$script:lease = [pscustomobject]@{}
$script:lease | Add-Member -MemberType ScriptMethod -Name CheckIdle -Value {
    if ($script:blocked) { throw 'AP busy' }
}
function Set-Service { throw 'Service change attempted' }
$script:blocked = $true
foreach ($mode in @('Undo','EnableServiceOnly','DisableHelloOnly','ApplyQualityOnly','Install')) {
    $Undo = $mode -eq 'Undo'
    $EnableServiceOnly = $mode -eq 'EnableServiceOnly'
    $DisableHelloOnly = $mode -eq 'DisableHelloOnly'
    $ApplyQualityOnly = $mode -eq 'ApplyQualityOnly'
    try {
        Invoke-AdminPart
        throw "Maintenance did not block $mode"
    } catch {
        if ($_.Exception.Message -notlike '*AP busy*') { throw }
    }
}
if ($removed.Count -or $values.Count -ne 3 -or $values.AVCHardwareEncodePreferred -ne 1) {
    throw 'Blocked maintenance changed settings'
}
$script:blocked = $false
$state = @{}
foreach ($pair in @(@(30,33), @(60,15), @(90,11), @(120,8))) {
    Apply-RdpQualityPolicies $state $pair[0]
    if ($values.DWMFRAMEINTERVAL -ne $pair[1] -or $values.AVC444ModePreferred -ne 1 -or
        $values.AVCHardwareEncodePreferred -ne 0 -or $values.bEnumerateHWBeforeSW -ne 1 -or
        $values.fEnableWddmDriver -ne 1) {
        throw 'Wrong display policy'
    }
}
$state.rdpPolicyBefore = $state.rdpPolicyBefore | ConvertTo-Json | ConvertFrom-Json
Restore-RdpQualityPolicies $state
if ($values.DWMFRAMEINTERVAL -ne 33 -or $values.AVC444ModePreferred -ne 0 -or $values.AVCHardwareEncodePreferred -ne 0 -or $values.Count -ne 3) {
    throw 'Restore lost the original settings or enabled hardware encoding'
}
$authorized = $false
if ((Uninstall) -or $removed.Count) { throw 'Failed restore discarded a backup' }
$authorized = $true
if (-not (Uninstall)) { throw 'Restore failed' }
if (($removed -join ',') -ne 'CloneDesktop.exe,quality.txt,display.txt,display-status.txt,setup-state.json') {
    throw 'Viewer settings were not cleared before removing the backup'
}
Apply-RdpQualityPolicies @{} 60
if ($values.DWMFRAMEINTERVAL -ne 15 -or $values.AVC444ModePreferred -ne 1 -or
        $values.AVCHardwareEncodePreferred -ne 0 -or $values.bEnumerateHWBeforeSW -ne 1 -or
        $values.fEnableWddmDriver -ne 1) {
    throw 'Reactivation failed'
}
Write-Output 'Offline policy and restore checks passed'
