# 魂之盘赛季数据维护

当前内置第 4 赛季的 5 个棋盘。任务只使用安装包中的数据，不会在运行时访问外部数据库。

## 换季时的核对顺序

1. 从 [YES-BD2](https://github.com/nobell001/YES-BD2) 核对新版数据和对应的上游提交。首批数据来自 `3f0d312`，棋子资料由上游根据 [BD2DB](https://browndust2-db.souseha.com/cn/soul-wager) 整理。对比 `src/tasks/soul_wager/data/items.json` 中的编号、价格、形状、升级费用、技能效果。新效果应同步验证 `tools/soul_wager_effects.py` 和战斗模拟器 `fight.py`。
2. 在 `season.json` 中更新赛季编号、截止日期、开局魂币和初始棋子。按大厅顺序填写简体棋盘名，保留繁体客户端实际用词作为识别别名。核对每盘关数、敌人属性和每关的 7×7 布阵。左上角坐标是 `[0, 0]`，多格敌人用同一字符标出全部占位。
3. 核对 `shop` 中的商品、简繁别名、筹码单价、限购次数和排列顺序。检查商店分页高亮、数量窗口、货币图标、兑换完成提示及余额变化。换季后若货币或确认方式发生变化，先停用兑换并更新相关识别与测试。
4. 对比 `worths.json` 中各盘的棋子评分和 `season.json` 中的核心阵容。只验证现有评分时，运行 `python tools/soul_wager_worths.py --check 32`。省略 `--check` 会重新估算并写入评分文件。模拟使用随机商品，模拟胜率不能代表实机结果。
5. 运行下方回归，随后用当前版本游戏验证大厅、初始布阵、战斗、停止后续玩和商店。确认核对失败时不会点击重置、放弃或购买。

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
.venv/Scripts/python.exe -B -m unittest discover -s tests -p 'test_soul_wager_*.py' -v
```

## 进度与权限

第一个工具账号使用 `configs/`，其余账号使用 `configs/accounts/<id>/`。每个账号独立保存 `SoulWagerTask.json`、对局存档、通关进度和最近的战斗记录。切换账号时不能沿用上一账号的重置和兑换授权。赛季编号变化后，旧的对局存档和通关进度不再生效。

运行前会核对棋盘编号、名称、关数和挑战按钮。发现已有对局时，还要核对本地存档、关卡、魂币和棋子。无法确认的对局应保留给玩家处理。
