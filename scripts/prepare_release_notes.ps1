param(
    [string]$StartTag = "",
    [string]$EndTag = "",
    [string]$Changelog = "",
    [Parameter(Mandatory = $true)]
    [string]$ReleaseTag,
    [string]$OutputPath = "release-notes.md"
)

$ErrorActionPreference = "Stop"

# YES-BD2 releases are tags that scripts/sync_public.py puts on the synced
# snapshot commits; each commit title is the name of one merged change.
$releaseCommit = git rev-list -n 1 $ReleaseTag 2>$null
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($releaseCommit)) {
    throw "Could not resolve release tag $ReleaseTag."
}
$releaseCommit = "$releaseCommit".Trim()

function Test-PublishedRelease([string]$Tag) {
    # A tag whose build failed has no release page; players never got it.
    if (-not $env:GH_TOKEN -or -not (Get-Command gh -ErrorAction SilentlyContinue)) {
        return $true
    }
    gh release view $Tag 2>$null | Out-Null
    return $LASTEXITCODE -eq 0
}

$previousTag = $StartTag.Trim()
if ($previousTag -and -not (Test-PublishedRelease $previousTag)) {
    $previousTag = ""
}
if ([string]::IsNullOrWhiteSpace($previousTag)) {
    $candidate = "$releaseCommit^"
    while ($true) {
        $tag = git describe --tags --abbrev=0 $candidate 2>$null
        if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($tag)) {
            $previousTag = ""
            break
        }
        $tag = "$tag".Trim()
        if (Test-PublishedRelease $tag) {
            $previousTag = $tag
            break
        }
        $candidate = "$tag^"
    }
}
$global:LASTEXITCODE = 0

# sync_public.py titles a sync that changes nothing in the tool with this
# line; older syncs joined several player notes of one release with 「；」.
$maintenanceTitle = "开发和测试调整，不影响工具使用"
$entries = [System.Collections.Generic.List[string]]::new()
if ($previousTag) {
    foreach ($subject in @(git log --format=%s "$previousTag..$releaseCommit")) {
        foreach ($part in ("$subject" -split "；")) {
            $line = $part.Trim()
            if ($line -and $line -ne $maintenanceTitle -and -not $entries.Contains("- $line")) {
                $entries.Add("- $line")
            }
        }
    }
}
if ($entries.Count -eq 0) {
    foreach ($line in ($Changelog -split "`r?`n")) {
        $line = ($line -replace '^\s*[-*]\s+', '').Trim()
        if ($line) {
            $entries.Add("- $line")
        }
    }
}

$releaseNotes = @(
    "## May BD2 Auto $ReleaseTag"
    ""
    if ($previousTag) {
        "### 更新内容 $previousTag -> $ReleaseTag"
        ""
        if ($entries.Count -gt 0) { $entries -join "`n" } else { "- 小修正" }
    } else {
        "第一个公开版本。"
    }
    ""
    "### 下载包说明"
    ""
    "- **完整版**：[may-bd2-auto-full-win64.zip](https://github.com/mxh110708/may-bd2-auto/releases/download/$ReleaseTag/may-bd2-auto-full-win64.zip)（内置 `.NET 8` 扩展插件，开箱可用魂之盘等功能；解压至纯英文路径后双击 `MayBD2Auto.exe` 运行）。"
    "- **轻量版**：[may-bd2-auto-portable-win64.zip](https://github.com/mxh110708/may-bd2-auto/releases/download/$ReleaseTag/may-bd2-auto-portable-win64.zip)（纯 Python 主程序，不含插件；需要扩展功能时可在「扩展插件」页在线下载安装）。"
    "- **扩展插件包**：[may-bd2-auto-sidecar-win64.zip](https://github.com/mxh110708/may-bd2-auto/releases/download/$ReleaseTag/may-bd2-auto-sidecar-win64.zip)（供轻量版在「扩展插件」页在线自动拉取或本地压缩包导入，无需手动解压）。"
    "- 页面底部的 Source code 压缩包仅包含源码，不含运行环境。"
) -join "`n"

$workspace = (Resolve-Path -LiteralPath ".").Path
$absoluteOutput = [System.IO.Path]::GetFullPath((Join-Path $workspace $OutputPath))
$relativeOutput = [System.IO.Path]::GetRelativePath($workspace, $absoluteOutput)
if ([System.IO.Path]::IsPathRooted($relativeOutput) -or
    $relativeOutput -eq ".." -or
    $relativeOutput.StartsWith("..\") -or
    $relativeOutput.StartsWith("../")) {
    throw "Refusing to write release notes outside the workspace: $absoluteOutput"
}
Set-Content -LiteralPath $absoluteOutput -Value $releaseNotes -Encoding utf8
Get-Content -LiteralPath $absoluteOutput
