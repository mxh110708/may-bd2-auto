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
    # A stable release summarizes changes since the last stable release.
    if ($ReleaseTag -notmatch '-' -and $Tag -match '-beta\.') { return $false }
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
    if ($ReleaseTag -match '-beta\.\d+$') {
        "### 公开测试版"
        ""
        "本版已通过离线回归，仍需实机验证。正式版用户可继续使用稳定版。"
        ""
        "请下载下方 Windows 便携包，解压到独立目录。先备份配置，请勿覆盖正式版或同时运行两个版本。测试版跟踪 beta 分支，回到正式版时请启动原目录中的程序。"
        ""
        if ($ReleaseTag -eq "v0.6.20-beta.5") {
            "### 本次更新"
            ""
            "- 分身从硬件编码切换到软件编码并持续至少 60 秒后，连续两次确认任务空闲才自动重连。重连后有 10 分钟冷却时间。"
            "- 分身任务等待登录时，若登录奖励弹窗遮挡主页，工具会尝试关闭弹窗。修复游戏已打开但自动登录未启动导致的长时间等待。"
            "- 公会联合战期间，镜中之战、跑商和跑图会按「重复战斗」文字在识别框内的位置点击，减少误入亲密度页的情况。"
            ""
            "自动重连会短暂中断画面。任务空闲时仍可能有人手动操作，工具无法区分。请重点观察长时间挂机后的分身画面和任务衔接。"
            ""
        }
        if ($ReleaseTag -eq "v0.6.20-beta.4") {
            "### 本次更新"
            ""
            "- 调整 Windows 截图的取帧和资源释放顺序，降低游戏窗口重建或尺寸变化时的闪退风险。主窗口位置和尺寸改在界面线程保存。"
            "- 桌面分身从最小化恢复时自动重绘。遇到残影可右键分身托盘图标选择「刷新画面」。新增编码器变化日志，保留硬件加速设置。"
            "- 修复人气投票页被识别成加载画面的问题。未检测到任务红点时跳过领取。剧情奖励弹窗未关闭时尝试其他按键。"
            "- 偷窃前等待按钮位置稳定。前往确认弹窗未关闭时有限重试，修正第 18 章返回城镇失败时的提示。"
            "- 圣石洞穴难度未解锁时跳过并提示。跑图技能次数显示不再超过上限，连续多张地图确认次数用尽后停止重复尝试。"
            "- 减少跑商静止画面中的重复文字识别，共用导航日志显示当前任务名称。"
            ""
            "请重点验证分身长时间最小化后的显示、窗口切换时的截图稳定性和一键日常。重绘无法保证修复所有花屏。"
            ""
        }
        if ($ReleaseTag -eq "v0.6.20-beta.3") {
            "### 本次更新"
            ""
            "- 加载期间每 0.5 至 2 秒复查一次。连续两帧确认加载圈消失后继续，60 秒内无法确认则停止并报告。运行结束后汇总等待次数和耗时。"
            "- 更新商店角色游戏卡 13 至 17 的识别模板，修复跑商找不到夏日骑士等卡带的问题。"
            "- 修正每月 17 日水果冰沙的出售地点为剧情游戏卡 5「沙漠之花」，保留原有勾选设置。"
            "- 修复出售米时可能将水果冰沙旁的星号误认成米的问题。"
            ""
            "请重点验证网络恢复后能否继续、手动停止能否及时生效，以及跑商选卡和出售结果。"
            ""
        } elseif ($ReleaseTag -eq "v0.6.20-beta.2") {
            "### 本次修复"
            ""
            "- 跑商、跑图手动停止后，取消额外的回主页和关闭界面操作。"
            "- 跑商购买后，连续确认已回到场景即可开始料理，减少因商人姓名被遮挡而反复导航。"
            "- 长流程任务遇到持续加载圈时暂停操作，每隔 30 秒复查一次。两次复查后仍在加载会中断任务并记录原因。"
            ""
            "请重点验证购买后转入料理、加载期间手动停止，以及网络恢复后能否继续。"
            ""
        }
        "### 重点验证"
        ""
        "- 一键日常、每日结算、公会签到、定时启动和多账号切换。"
        "- 推剧情战败暂停后继续、同排卡带推进、跑图遇怪恢复和跑商配置升级。"
        "- 桌面分身、总览队列、日志及问题摘要。遇到异常请保留问题摘要和复现步骤。"
    } elseif ($ReleaseTag -eq "v0.6.26") {
        "### 更新后请先核对定时任务"
        ""
        "- 旧账号缺少设置时，领取免费钻石和格鲁Talk 均默认关闭。已保存的时段清单会保留。若看到复核提示，请逐项确认对应账号是否需要这两个任务。"
        "- 免费钻石只确认与所选礼包匹配且明确标为免费的按钮。格鲁Talk 会核对相遇次数和费用。信息不完整或出现价格时不再确认。"
        "- 钓鱼会在购买或卖鱼前复核设置。无法读取分身配置时停止，未知鱼竿选项按不买处理。"
        ""
        "### 登录与任务记录"
        ""
        "- 等待登录时暂停定时切号。停止任务、关闭自动登录、账号变化或恢复入队失败后，不再继续原任务。登录期间持续取不到画面时会尝试重建采集，超时后取消等待。"
        "- 魂之盘按账号核对恢复请求。切换棋盘时同步撤销重置授权，避免多个进程覆盖彼此的设置。"
        "- 镜中之战仅在确认赛季结算后按已完成跳过。未开战且未扣除免费鸡尾酒时保留未完成状态。修复相邻任务的报告内容可能混用的问题。"
        "- 跑商不再将贴边截断的金币余额作为出售凭据。跳过剧情时，截图异常、卡屏和超时不再被当作已退出。"
        ""
        "### 桌面分身与界面"
        ""
        "- 移除 v0.6.25 的分身窗口流畅模式。保留独立的分辨率、帧率和窗口缩放设置，沿用软件编码、编码变化日志和手动重连。请在任务结束后关闭旧分身窗口，再打开新版。"
        "- 修复窗口尺寸漂移后可能回落到 1080p 的问题。自动静音跟踪新接入的输出设备，保留手动静音，设置页可主动恢复游戏声音。"
        "- 分身新日志隐藏邮箱。仅在确认工具成功更改过 Windows Hello 限制时自动还原，旧版记录保留供手动核对。"
        "- 修订简体提示，补充自动钓鱼、格鲁Talk、魂之盘及相关设置的英文翻译。"
    } elseif ($ReleaseTag -eq "v0.6.25") {
        "### 新增专项玩法「魂之盘」"
        ""
        "- 支持第 4 赛季的 5 个棋盘，可在本机或桌面分身运行。默认依次挑战未通关棋盘，也可指定一盘。自动使用局内魂币选购棋子、布阵和升级，每盘默认最多 10 局。棋子随机出现，达到上限后停止。"
        "- 按工具账号保存对局和通关进度。若无法确认进行中的对局与存档匹配，会停止并保留该对局。重置已通关棋盘默认关闭，只对手动指定的棋盘生效，切换目标需重新开启。"
        "- 自动兑换道具按账号默认关闭，清单默认留空。开启后按清单顺序使用阿勒亚筹码兑换勾选的道具。提交前核对商品、数量和筹码总价，无法确认兑换结果时停止，避免重复购买。"
        ""
        "### 自动钓鱼与镜中之战"
        ""
        "- 修复雪景码头标题不清导致重复前往的问题。关闭体力提示后会等待钓鱼结果，减少已钓到的鱼被计为脱钩的情况。"
        "- 镜中之战加载进度仍在推进时会延长等待。登台后遇到黑色加载页会暂停移动，避免误判离场。"
        ""
        "### 登录、跑图与桌面分身"
        ""
        "- 单独启动任务时若停在标题画面，自动登录完成后会继续执行。修复重启工具后误报游戏在当天早上 8 点前登录的问题。"
        "- 普通游戏窗口与支持的分辨率相差一两个像素时，任务会临时对齐画面，减少传送阵漏识别，结束后恢复原尺寸。遇到疑似受主线进度限制的出口时，会提示具体卡带和地图。"
        "- 新增「分身窗口流畅模式」，默认关闭。窗口显示卡顿时可尝试开启，下次连接生效。保留现有编码策略和手动重连。"
    } elseif ($ReleaseTag -eq "v0.6.24") {
        "### 每周跑图与卡带切换"
        ""
        "- 修复「吸收」放在其他技能组或移动到其他位置后找不到的问题。探查倒计时遮住图标时，会重新核对技能位置，避免继续点击旧位置。"
        "- 改进亮色地面上灰色技能图标的识别。点击快速切换后，连续两次确认仍在箱庭才会提前尝试快捷键，页面正在切换时继续等待。"
        "- 修复游戏卡珍藏集标题末字被遮挡时，镜中之战等任务可能反复返回主页的问题。"
        ""
        "### 自动钓鱼"
        ""
        "- 修复饵团库存数字重复识别导致未按设置补货的问题。银币不足时按余额调整补货量，需要为鱼竿升级保留银币时暂缓补货。"
        "- 修复将商店货架误认成购买框、买到鱼竿后未装备的问题。提交前复核商品、数量和银币总价。自动补货和升级鱼竿仍默认关闭。"
        ""
        "### 格鲁Talk 与画面恢复"
        ""
        "- 改进「获得心契之约」「获得好感度特效」解锁页识别。遇到提示文字不清时，会检查返回箭头，避免反复尝试跳过剧情。"
        "- 游戏画面采集中断后尝试恢复。返回主页时若持续黑屏，先等待画面恢复，再尝试重建一次采集。持续无法恢复时停止并提示检查游戏窗口。"
    } elseif ($ReleaseTag -eq "v0.6.23") {
        "### 自动钓鱼"
        ""
        "- 新增「自动补图鉴」。根据缺少的鱼种和昼夜切换已解锁的钓场，补齐后提前收竿。不会购买钓场许可证。"
        "- 保留按拉竿次数结束的默认设置。还可选择按时长、背包满就停或持续钓鱼。选择「背包满就停」时，开始前和满包时均不自动卖鱼。"
        "- 运行中修改钓场或结束条件，下一轮生效。改进亮色背景下的上钩识别、船边抛竿、小窗口卖鱼和返回主页。"
        ""
        "### 可选日常「格鲁Talk」"
        ""
        "- 按账号默认关闭。开启后自动回复消息、领取礼物，在格鲁菲餐厅结识角色并领取常客笔记奖励。"
        "- 会使用已有的免费次数和已补充的相遇次数，不会购买次数。确认前再次核对可用次数、费用和按钮位置，识别不清时取消。"
        ""
        "### 跑图、偷窃与运行稳定性"
        ""
        "- 跑图和偷窃在卡带加载超时后尝试返回主页并重试。跑图遇到首次开启的剧情时跳过并提示需要通关的卡带。偷窃途中遇怪时尝试逃跑，换章优先使用卡带内的快速切换。"
        "- 改进镜中之战后台开战后的公告处理，以及浅色背景和 2K、4K 画面中的网络加载圈识别。游戏加载期间短暂没有画面时，等待恢复后继续。"
        "- 修复切换耳机或扬声器后游戏声音可能无法恢复的问题，减少登录完成后的空闲占用。"
    } elseif ($ReleaseTag -eq "v0.6.22") {
        "### 自动钓鱼"
        ""
        "- 在「专项玩法」中选择已解锁的钓场和拉竿次数，支持本机和桌面分身运行。可以从主页、码头或钓场开始。"
        "- 默认在背包满时出售未上锁的一般鱼。出售稀有鱼或传说鱼、用银币补充饵团或升级鱼竿均需自行开启。请先锁定要保留的鱼。"
        ""
        "### 免费钻石"
        ""
        "- 新增可选日常「免费钻石」，默认关闭。启用后，在领取邮件前检查付费商店中的免费钻石礼包，奖励发至商品邮箱。"
        "- 点击前复核礼包名称、免费按钮和位置。确认按钮带价格、识别不清或礼包位置变化时停止领取。"
        ""
        "### 任务与桌面分身"
        ""
        "- 跑商优先查找当前出售列表，列表空白时尝试切换卡带后返回。跑图遇怪后重新寻路，探查格被其他采集技能占用时改查其他技能组。"
        "- 镜中之战识别赛季结算提示。战斗未开始且确认鸡尾酒未消耗时跳过。改进每日结算渔笼识别。"
        "- 使用本版工具关闭「仅允许 Windows Hello 登录」后，还原分身时会尝试恢复原值。已手动改回的设置保持不变。继续使用 RDP 软件编码，编码切换只记录日志。"
    } elseif ($ReleaseTag -eq "v0.6.21") {
        "### 桌面分身"
        ""
        "- 分身画质策略改用 RDP H.264 软件编码，保留 GPU 渲染、AVC444 偏好、分辨率和目标帧率设置。软件编码可能增加 CPU 占用。"
        "- 编码器切换仅写入 viewer.log，不再触发自动重连。托盘仍可手动刷新画面或重新连接，连接断开后的重试保留。"
        "- 已配置分身的用户若看到「待应用」，请在常规设置中点击「应用到系统」，然后重开分身。更新程序本身不会改写系统策略。该策略影响本机远程桌面连接。"
        ""
        "### 奖励截图"
        ""
        "- 每日结算和邮件领取不再额外保存奖励截图，取消为截图等待特效和拖动奖励列表的操作。保留奖励确认、付费拦截和任务记录。"
        "- 截图文件夹继续用于问题诊断、战斗和抽抽乐结果。已有图片仍按原有清理周期处理。"
    } elseif ($ReleaseTag -eq "v0.6.20") {
        "### 更新内容"
        ""
        "- 将经过五轮公开测试的任务重构并入正式版，改进截图稳定性、停止响应、异常诊断和长流程的网络加载保护。加载结束后自动继续，持续 60 秒仍未恢复时停止并报告。"
        "- 桌面分身支持托盘刷新。硬件编码回退持续 60 秒后，连续两次确认任务空闲才自动重连，冷却时间为 10 分钟。重连会短暂中断画面，手动操作时也可能触发。"
        "- 修复登录奖励遮挡、重复战斗误点、投票页误判加载及跑商卡带定位问题。修正每月 17 日水果冰沙出售地点。"
        "- 更新塔洛斯第十一赛季 9 关攻略，忽略上一赛季残留关卡。更新斐杰「禁忌圣诞」及谈心数据。"
        "- 改进剧情引导、跑图确认、镜中之战消耗识别和无限抽抽乐弹窗定位。快速狩猎难度未解锁时跳过并说明原因。"
        ""
        "### 更新说明"
        ""
        "建议先备份配置。测试版用户可在「系统 → 版本与更新 → 更新通道」选择正式版，再重新检查更新。"
    } elseif ($ReleaseTag -eq "v0.6.19") {
        "### 更新通道"
        ""
        "在「系统 → 版本与更新 → 更新通道」中选择正式版或测试版。默认继续使用正式版，本次不包含测试中的任务重构。"
        ""
        "切换后请重新检查更新。若已开启启动时自动更新，下次启动时会检查所选通道。测试前请备份配置，切回正式版可能会安装较早版本。"
    } elseif ($previousTag) {
        "### 更新内容 $previousTag -> $ReleaseTag"
        ""
        if ($entries.Count -gt 0) { $entries -join "`n" } else { "- 小修正" }
    } else {
        "第一个公开版本。"
    }
    ""
    "### 下载包说明"
    ""
    "- **Windows 便携版**：[may-bd2-auto-portable-win64.zip](https://github.com/mxh110708/may-bd2-auto/releases/download/$ReleaseTag/may-bd2-auto-portable-win64.zip)（解压后双击 MayBD2Auto.exe 运行）。"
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
