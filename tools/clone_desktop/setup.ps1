<#
.SYNOPSIS
  One-time setup (or undo) for 桌面分身: the Windows child session that the
  game and bd2-auto run in, so they never touch the real mouse.

.DESCRIPTION
  Run it from the repo folder. It asks for Administrator with a UAC prompt.

      powershell -NoProfile -ExecutionPolicy Bypass -File tools\clone_desktop\setup.ps1
      powershell -NoProfile -ExecutionPolicy Bypass -File tools\clone_desktop\setup.ps1 -Undo

  What it changes (-Undo puts each one back):
  - It builds CloneDesktop.exe into %LOCALAPPDATA%\bd2-auto\clone-desktop.
  - It sets HKCU\Software\Microsoft\Terminal Server Client
    RemoteDesktop_SuppressWhenMinimized = 2, so a minimised viewer keeps
    the clone desktop drawing.
  - As Administrator (one UAC prompt) it turns on Windows child sessions
    (WTSEnableChildSessions). Like BetterGI, it leaves inbound Remote Desktop and the
    firewall alone. It applies the GPU, AVC444 and frame interval preferences.
  - Only with -AllowRdp (a fallback, in case a PC refuses the child session
    while Remote Desktop is off): it also adds two Windows Firewall rules
    that block inbound Remote Desktop from other machines, sets
    fDenyTSConnections = 0 and starts the Remote Desktop service. It stops
    before changing anything when a Windows Firewall profile is off.

  -Undo requires an idle system and never signs out a child session.
  A previous hardware encoder preference is documented but never enabled.
  Windows Hello is restored only when hello-only-change.json confirms the
  tool disabled the restriction and the setting is still off.
  Every step is logged to setup.log in the same folder. The values found
  before the first setup are kept in setup-state.json for -Undo. No password
  is stored anywhere: Windows asks for it in its own sign-in box.

  The compile line and registry values come from ChildStream's
  scripts/setup.ps1 (MIT, see LICENSE-childstream.txt).
#>
param(
    [switch]$Undo,
    [switch]$NoPause,
    [switch]$AllowRdp,
    [ValidateSet(30, 60, 90, 120)]
    [int]$Fps = 60,
    [switch]$ApplyQualityOnly,
    [switch]$EnableServiceOnly,
    [switch]$DisableHelloOnly,
    # Internal: the Administrator half, started by this script itself.
    [switch]$AdminPart,
    [string]$DataDir
)

$ErrorActionPreference = 'Stop'
$guardSource = Join-Path $PSScriptRoot 'CloneGuard.cs'
Add-Type -TypeDefinition (Get-Content -LiteralPath $guardSource -Raw -Encoding UTF8)
$script:lease = $null
if (-not $DataDir) { $DataDir = Join-Path $env:LOCALAPPDATA 'bd2-auto\clone-desktop' }
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
$logFile = Join-Path $DataDir 'setup.log'
$stateFile = Join-Path $DataDir 'setup-state.json'
$exe = Join-Path $DataDir 'CloneDesktop.exe'
$tsKey = 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$winStationsKey = 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations'
$tsPolicyKey = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services'
$clientKey = 'HKCU:\Software\Microsoft\Terminal Server Client'
$helloKey = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device'
# 旧版只有原始值。新版还要记录系统操作是否已成功。
$helloBeforeFile = Join-Path $DataDir 'hello-only-before.txt'
$helloRecord = Join-Path $DataDir 'hello-only-change.json'

function Apply-RdpQualityPolicies([hashtable]$state, [int]$fps) {
    $script:lease.CheckIdle()
    $interval = switch ($fps) {
        30  { 33 }
        60  { 15 }
        90  { 11 }
        120 { 8 }
        default { throw "不支持的目标帧率 $fps" }
    }
    if (-not $state.ContainsKey('dwmFrameIntervalBefore')) {
        $prev = (Get-ItemProperty -Path $winStationsKey -Name DWMFRAMEINTERVAL -ErrorAction SilentlyContinue).DWMFRAMEINTERVAL
        $state['dwmFrameIntervalBefore'] = $prev
        Write-State $state
    }
    Set-ItemProperty -Path $winStationsKey -Name DWMFRAMEINTERVAL -Value $interval -Type DWord

    $policyNames = @('bEnumerateHWBeforeSW', 'AVCHardwareEncodePreferred', 'AVC444ModePreferred', 'fEnableWddmDriver')
    if (-not $state.ContainsKey('rdpPolicyBefore')) {
        $saved = @{}
        foreach ($name in $policyNames) {
            $saved[$name] = (Get-ItemProperty -Path $tsPolicyKey -Name $name -ErrorAction SilentlyContinue).$name
        }
        $state['rdpPolicyBefore'] = $saved
        Write-State $state
    }
    if (-not (Test-Path -LiteralPath $tsPolicyKey)) {
        New-Item -Path $tsPolicyKey -Force | Out-Null
    }
    Set-ItemProperty -Path $tsPolicyKey -Name bEnumerateHWBeforeSW -Value 1 -Type DWord
    Set-ItemProperty -Path $tsPolicyKey -Name AVCHardwareEncodePreferred -Value 0 -Type DWord
    Set-ItemProperty -Path $tsPolicyKey -Name fEnableWddmDriver -Value 1 -Type DWord
    Set-ItemProperty -Path $tsPolicyKey -Name AVC444ModePreferred -Value 1 -Type DWord
    Say "已应用桌面分身画质策略：$fps FPS（DWMFRAMEINTERVAL=$interval, GPU=1, H.264 软件编码, AVC444=1）"
}

function Restore-RdpQualityPolicies([hashtable]$state) {
    $script:lease.CheckIdle()
    if ($state.ContainsKey('dwmFrameIntervalBefore')) {
        $prev = $state['dwmFrameIntervalBefore']
        if ($null -eq $prev) {
            Remove-ItemProperty -Path $winStationsKey -Name DWMFRAMEINTERVAL -ErrorAction SilentlyContinue
        } else {
            Set-ItemProperty -Path $winStationsKey -Name DWMFRAMEINTERVAL -Value ([int]$prev) -Type DWord
        }
        Say '已还原 DWMFRAMEINTERVAL'
    }
    if ($state.ContainsKey('rdpPolicyBefore') -and $state['rdpPolicyBefore']) {
        $prevMap = $state['rdpPolicyBefore']
        foreach ($p in $prevMap.PSObject.Properties) {
            if ($p.Name -notin @('bEnumerateHWBeforeSW','AVCHardwareEncodePreferred','AVC444ModePreferred','fEnableWddmDriver')) {
                throw '画质备份中有未知设置，已停止还原。'
            }
            if ($p.Name -eq 'AVCHardwareEncodePreferred' -and $p.Value -ne $null -and [int]$p.Value -ne 0) {
                Say '原备份中启用了 RDP 硬件编码，保留关闭状态。'
                continue
            }
            if ($null -eq $p.Value) {
                Remove-ItemProperty -Path $tsPolicyKey -Name $p.Name -ErrorAction SilentlyContinue
            } else {
                if (-not (Test-Path -LiteralPath $tsPolicyKey)) {
                    New-Item -Path $tsPolicyKey -Force | Out-Null
                }
                Set-ItemProperty -Path $tsPolicyKey -Name $p.Name -Value ([int]$p.Value) -Type DWord
            }
        }
        Say '已还原远程桌面 GPU/AVC 策略设置'
    }
}

function Say([string]$text) {
    Write-Host $text
    $line = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $text
    Add-Content -LiteralPath $logFile -Value $line -Encoding UTF8
}

function Read-State {
    $state = @{}
    if (Test-Path -LiteralPath $stateFile) {
        $json = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($p in $json.PSObject.Properties) { $state[$p.Name] = $p.Value }
    }
    $state
}

function Write-State($state) {
    $state | ConvertTo-Json | Set-Content -LiteralPath $stateFile -Encoding UTF8
}

Add-Type -Namespace Bd2Auto -Name ChildSessions -MemberDefinition @'
[DllImport("wtsapi32.dll")]
public static extern bool WTSEnableChildSessions(bool enable);
[DllImport("wtsapi32.dll")]
public static extern bool WTSIsChildSessionsEnabled(out bool enabled);
'@

function Test-ChildSessions {
    $on = $false
    if (-not [Bd2Auto.ChildSessions]::WTSIsChildSessionsEnabled([ref]$on)) {
        throw '无法读取 Windows 子会话开关，已停止操作。'
    }
    $on
}

function Invoke-Native([scriptblock]$command) {
    # Windows PowerShell turns a native program's stderr into a terminating
    # error when ErrorActionPreference is Stop.
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $command 2>&1 | Out-String } finally { $ErrorActionPreference = $saved }
}

# Block rules, so turning Remote Desktop on lets no other machine in.
$blockRuleNames = 'bd2-auto-clone-desktop-block-rdp-tcp', 'bd2-auto-clone-desktop-block-rdp-udp'

function Add-RdpBlockRules {
    $port = (Get-ItemProperty -Path "$tsKey\WinStations\RDP-Tcp" -ErrorAction SilentlyContinue).PortNumber
    if (-not $port) { $port = 3389 }
    foreach ($protocol in 'TCP', 'UDP') {
        $name = 'bd2-auto-clone-desktop-block-rdp-' + $protocol.ToLower()
        Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
        New-NetFirewallRule -Name $name -DisplayName "May BD2 Auto 桌面分身：阻止其他电脑连接远程桌面 ($protocol $port)" `
            -Direction Inbound -Action Block -Protocol $protocol -LocalPort $port -Profile Any | Out-Null
    }
    Say "防火墙：已添加规则阻止其他电脑连接远程桌面（端口 $port，本机回环连接不受影响）"
}

function Restore-HelloOnly {
    if (Test-Path -LiteralPath $helloBeforeFile) {
        Say "旧版记录未注明是否成功关闭 Windows Hello 限制，已保留原值。请在系统登录选项中手动核对。"
    }
    if (-not (Test-Path -LiteralPath $helloRecord)) { return }
    try {
        $record = Get-Content -LiteralPath $helloRecord -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
    } catch {
        Say "无法读取 Windows Hello 变更记录，已保留原文件，请手动核对登录选项。"
        return
    }
    if ($record -isnot [pscustomobject] -or $record.state -isnot [string] -or
        $record.state -cne 'applied' -or ($record.before -isnot [int] -and $record.before -isnot [long]) -or
        $record.before -ne 2) {
        Say "未确认此前的 Windows Hello 更改已成功，保留记录并跳过还原。"
        return
    }
    $now = (Get-ItemProperty -Path $helloKey -Name DevicePasswordLessBuildVersion -ErrorAction Stop).DevicePasswordLessBuildVersion
    if ($null -eq $now) { throw '无法确认 Windows Hello 当前设置，已保留还原记录。' }
    if ($now -eq 0) {
        Set-ItemProperty -Path $helloKey -Name DevicePasswordLessBuildVersion -Value 2 -Type DWord -ErrorAction Stop
        $after = (Get-ItemProperty -Path $helloKey -Name DevicePasswordLessBuildVersion -ErrorAction Stop).DevicePasswordLessBuildVersion
        if ($after -ne 2) { throw '未能确认 Windows Hello 设置已还原，已保留原值。' }
        Say "「仅允许 Windows Hello 登录」已恢复原设置。"
    } else {
        Say "Windows Hello 设置已更改，保留当前系统设置。"
    }
    Remove-Item -LiteralPath $helloRecord -Force
}

function Invoke-AdminPart {
    $script:lease.CheckIdle()
    if ($EnableServiceOnly) {
        Set-Service -Name TermService -StartupType Manual -ErrorAction Stop
        return
    }
    if ($DisableHelloOnly) {
        $value = (Get-ItemProperty -LiteralPath $helloKey -Name DevicePasswordLessBuildVersion).DevicePasswordLessBuildVersion
        if ($value -ne 2) { throw 'Windows Hello 设置已变化，停止修改。' }
        Set-ItemProperty -LiteralPath $helloKey -Name DevicePasswordLessBuildVersion -Type DWord -Value 0
        return
    }
    $state = Read-State
    if ($Undo) {
        if (-not $state.ContainsKey('childSessionsBefore')) {
            throw '缺少子会话原始设置的备份，已停止还原。'
        }
        if ($state.ContainsKey('childSessionsBefore') -and $state['childSessionsBefore']) {
            Say '配置前桌面分身功能原本即处于开启状态，保持不变'
        } else {
            $script:lease.CheckIdle()
            if (-not [Bd2Auto.ChildSessions]::WTSEnableChildSessions($false)) { throw '未能关闭分身，已保留还原备份' }
            if (Test-ChildSessions) { throw '未能关闭分身，已保留还原备份' }
            Say '桌面分身功能已关闭'
        }
        if ($state.ContainsKey('denyBefore')) {
            $deny = 1
            if ($null -ne $state['denyBefore']) { $deny = [int]$state['denyBefore'] }
            $script:lease.CheckIdle()
            Set-ItemProperty -Path $tsKey -Name fDenyTSConnections -Value $deny -Type DWord
            Say "fDenyTSConnections 已恢复为 $deny（1 = 不允许远程桌面连接）"
        }
        foreach ($name in $blockRuleNames) {
            if (Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue) {
                Remove-NetFirewallRule -Name $name
                Say "已移除防火墙规则 $name"
            }
        }
        $script:lease.CheckIdle()
        Restore-HelloOnly
        Restore-RdpQualityPolicies $state
        return
    }

    if ($ApplyQualityOnly) {
        Apply-RdpQualityPolicies $state $Fps
        return
    }

    if ($AllowRdp) {
        $off = @(Get-NetFirewallProfile | Where-Object { "$($_.Enabled)" -ne 'True' } | ForEach-Object { $_.Name })
        if ($off.Count) {
            throw ('Windows 防火墙的 {0} 配置文件处于关闭状态，无法拦截外部连接，因此未开启远程桌面，未修改任何设置' -f ($off -join '、'))
        }
    }
    if (-not $state.ContainsKey('childSessionsBefore')) {
        $state['childSessionsBefore'] = Test-ChildSessions
        Write-State $state
    }
    $script:lease.CheckIdle()
    if (-not [Bd2Auto.ChildSessions]::WTSEnableChildSessions($true)) { throw '未能启用 Windows 子会话。' }
    if (-not (Test-ChildSessions)) { throw '无法开启桌面分身功能（WTSEnableChildSessions 失败）' }
    Say '桌面分身功能：已开启'
    Apply-RdpQualityPolicies $state $Fps
    if (-not $AllowRdp) { return }

    if (-not $state.ContainsKey('denyBefore')) {
        $state['denyBefore'] = (Get-ItemProperty -Path $tsKey -Name fDenyTSConnections -ErrorAction SilentlyContinue).fDenyTSConnections
        Write-State $state
    }
    $script:lease.CheckIdle()
    Add-RdpBlockRules
    Set-ItemProperty -Path $tsKey -Name fDenyTSConnections -Value 0 -Type DWord
    Say 'fDenyTSConnections = 0（允许远程桌面连接；桌面分身仅本机回环连接）'
    $service = Get-Service -Name TermService
    if ($service.Status -ne 'Running') {
        if ("$($service.StartType)" -eq 'Disabled') { throw '「远程桌面服务」(TermService) 已被禁用，桌面分身依赖此服务' }
        Start-Service -Name TermService
        Say '已启动「远程桌面服务」(TermService)'
    }
}

function Invoke-Elevated {
    if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
            [Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Invoke-AdminPart
        return $true
    }
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"",
        '-AdminPart', '-DataDir', "`"$DataDir`"", '-Fps', "$Fps")
    if ($Undo) { $argList += '-Undo' }
    if ($AllowRdp) { $argList += '-AllowRdp' }
    if ($EnableServiceOnly) { $argList += '-EnableServiceOnly' }
    if ($DisableHelloOnly) { $argList += '-DisableHelloOnly' }
    if ($ApplyQualityOnly) { $argList += '-ApplyQualityOnly' }
    $before = 0
    if (Test-Path -LiteralPath $logFile) { $before = @(Get-Content -LiteralPath $logFile -Encoding UTF8).Count }
    Write-Host '弹出「用户账户控制」提示时请点击「是」。'
    # 不把互斥体句柄交给提权进程。提权后重新申请，返回后再次核对。
    $script:lease.Dispose()
    $script:lease = $null
    try {
        $p = Start-Process -FilePath powershell.exe -ArgumentList $argList -Verb RunAs -Wait -PassThru -WindowStyle Hidden
    } catch {
        Say '未点击「是」，系统设置未做更改。'
        return $false
    }
    if ($p.ExitCode -ne 0) { return $false }
    $script:lease = [MayBD2.CloneGuard]::Maintenance()
    # Keep the restore backup if the elevated step failed.
    if (Test-Path -LiteralPath $logFile) {
        Get-Content -LiteralPath $logFile -Encoding UTF8 | Select-Object -Skip $before | ForEach-Object { Write-Host $_ }
    }
    return ($p.ExitCode -eq 0)
}

function Get-ViewerBuildStamp($source, $manifestFile, $iconFile) {
    # 与 clone_desktop.py 共用同一顺序，构建标记随程序保存在托管资源名中。
    $hashes = foreach ($path in @($source, $guardSource, $manifestFile, $iconFile)) {
        (Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction Stop).Hash.ToUpperInvariant()
    }
    'MayBD2Auto.' + ($hashes -join '.')
}

function Install {
    Say '=== 配置桌面分身 ==='
    $edition = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
    if ($edition -like 'Core*') { throw "当前系统为 Windows 家庭版（$edition），不支持桌面分身" }
    Say "Windows 版本：$edition"
    $serviceDll = (Get-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Services\TermService\Parameters' -ErrorAction SilentlyContinue).ServiceDll
    if ($serviceDll -and $serviceDll -notlike '*\termsrv.dll') {
        Say "注意：远程桌面服务已被替换为 $serviceDll（例如 RDP Wrapper），桌面分身可能无法打开"
    }
    # The clone is a Remote Desktop session of this PC to itself; without the
    # service the viewer only gets Windows' code 516 (B站 report 2026-10-14).
    $termService = Get-CimInstance -ClassName Win32_Service -Filter "Name='TermService'" -ErrorAction SilentlyContinue
    if (-not $termService) { throw '当前系统缺少「远程桌面服务」(TermService)，无法使用桌面分身（常见于精简版 Windows 或系统优化工具修改）' }
    if ($termService.StartMode -eq 'Disabled') {
        Say '注意：「远程桌面服务」已被禁用，分身将无法启动。可在程序中点击「桌面分身运行」并选择「帮我打开」。'
    }

    $csc = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    if (-not (Test-Path -LiteralPath $csc)) { $csc = Join-Path $env:SystemRoot 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
    $source = Join-Path $PSScriptRoot 'CloneDesktop.cs'
    $manifestFile = Join-Path $PSScriptRoot 'CloneDesktop.manifest'
    $repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $iconFile = Join-Path $repoRoot 'icons\icon.ico'
    $stamp = Get-ViewerBuildStamp $source $manifestFile $iconFile
    $cscArgs = @(
        '/nologo', '/codepage:65001', '/target:winexe', "/out:$exe",
        "/win32icon:$iconFile", "/win32manifest:$manifestFile", "/resource:$manifestFile,$stamp",
        '/r:System.Windows.Forms.dll',
        '/r:System.Drawing.dll',
        '/r:Microsoft.CSharp.dll',
        '/r:System.Core.dll',
        '/r:System.Management.dll',
        $source, $guardSource
    )
    $output = Invoke-Native { & $csc @cscArgs }
    if ($LASTEXITCODE -ne 0) {
        Say $output
        throw '编译 CloneDesktop.exe 失败'
    }
    Say "已生成 $exe"

    if (-not (Invoke-Elevated)) { return $false }
    if (-not (Test-ChildSessions)) { throw "桌面分身功能未能开启，详情请查看 $logFile" }

    $state = Read-State
    if (-not $state.ContainsKey('suppressBefore')) {
        $state['suppressBefore'] = (Get-ItemProperty -Path $clientKey -Name RemoteDesktop_SuppressWhenMinimized -ErrorAction SilentlyContinue).RemoteDesktop_SuppressWhenMinimized
        Write-State $state
    }
    $script:lease.CheckIdle()
    New-Item -Path $clientKey -Force | Out-Null
    Set-ItemProperty -Path $clientKey -Name RemoteDesktop_SuppressWhenMinimized -Value 2 -Type DWord
    Say 'RemoteDesktop_SuppressWhenMinimized = 2（分身窗口最小化后保持后台渲染）'

    $passwordless = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\PasswordLess\Device' -ErrorAction SilentlyContinue).DevicePasswordLessBuildVersion
    if ($passwordless -eq 2) {
        Say '注意：当前电脑设置为 Microsoft 账户仅允许 Windows Hello 登录。请先前往「设置 > 账户 > 登录选项 > 其他设置」，关闭「为了提高安全性，仅允许对此设备上的 Microsoft 账户使用 Windows Hello 登录」，桌面分身才能使用密码登录（人脸识别和 PIN 无需关闭）。'
    }
    Say "配置完成。桌面分身程序位置：$exe"
    Say "全部还原命令：powershell -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Undo"
    $true
}

function Uninstall {
    Say '=== 还原桌面分身 ==='
    if (-not (Invoke-Elevated)) { return $false }
    Say ('当前状态：桌面分身功能 {0}，fDenyTSConnections = {1}' -f $(if (Test-ChildSessions) { '已开启' } else { '已关闭' }), (Get-ItemProperty -Path $tsKey).fDenyTSConnections)

    $script:lease.CheckIdle()
    $state = Read-State
    $before = $null
    if ($state.rdpPolicyBefore.AVCHardwareEncodePreferred -eq 1) {
        $backup = Join-Path $DataDir 'hardware-encoding-before.json'
        if (-not (Test-Path -LiteralPath $backup)) {
            @{ AVCHardwareEncodePreferred = 1 } | ConvertTo-Json | Set-Content -LiteralPath $backup -Encoding utf8
        }
    }
    if ($state.ContainsKey('suppressBefore')) { $before = $state['suppressBefore'] }
    if ($null -eq $before) {
        Remove-ItemProperty -Path $clientKey -Name RemoteDesktop_SuppressWhenMinimized -ErrorAction SilentlyContinue
        Say '已删除 RemoteDesktop_SuppressWhenMinimized'
    } else {
        Set-ItemProperty -Path $clientKey -Name RemoteDesktop_SuppressWhenMinimized -Value ([int]$before) -Type DWord
        Say "RemoteDesktop_SuppressWhenMinimized 已恢复为 $before"
    }
    foreach ($name in 'CloneDesktop.exe', 'quality.txt', 'display.txt', 'display-status.txt', 'setup-state.json') {
        $path = Join-Path $DataDir $name
        if (Test-Path -LiteralPath $path) {
            Remove-Item -LiteralPath $path -Force
            Say "已删除 $path"
        }
    }
    Say "还原完成。日志文件保留在 $DataDir（setup.log、viewer.log）。"
    $true
}

$ok = $false
try {
    $script:lease = [MayBD2.CloneGuard]::Maintenance()
    if ($AdminPart) {
        Invoke-AdminPart
        exit 0
    }
    if ($ApplyQualityOnly -or $EnableServiceOnly -or $DisableHelloOnly) {
        $ok = Invoke-Elevated
        if ($ok) { exit 0 } else { exit 1 }
    }
    if (Get-Process -Name CloneDesktop -ErrorAction SilentlyContinue) {
        throw '桌面分身窗口仍在运行，请先关闭它（右键任务栏或托盘图标选择关闭）后再重试'
    }
    if ($Undo) { $ok = Uninstall } else { $ok = Install }
} catch {
    Say ('出错：' + $_.Exception.Message)
    if ($AdminPart) { exit 1 }
} finally {
    if ($null -ne $script:lease) { $script:lease.Dispose() }
}
if (-not $NoPause) { Read-Host '按 Enter 键关闭' | Out-Null }
if ($ok) { exit 0 } else { exit 1 }
