# 版本活动（喵喵剧场 · 巡回演出）

版本活动槽位当前承载「喵喵剧场」的「巡回演出」挑战：庭院活动栏入口 → 活动主界面 →
「巡回演出」→ 战斗准备界面 →「挑战」循环。版本活动结束后不会复刻，因此素材和代码按
“版本活动通用”命名，后续换活动时直接替换素材即可。

## 流程

```
run()
 ├─ switch_soul()                              # 勾选时先回式神录切换御魂
 └─ run_version_activity()
     ├─ goto page_main → find_version_entry()   # 庭院右侧栏目最多切八轮找入口
     ├─ goto page_version_battle                 # 经活动主界面「巡回演出」进战斗准备界面
     └─ while True:
         ├─ update_status()        # count >= challenge_limit → LimitCountOut
         │                         # 已运行 >= limit_time    → LimitTimeOut
         ├─ goto page_version_battle
         ├─ enter_version_battle()
         │   ├─ 读剩余票数
         │   ├─ 票数 == 0 → LimitCountOut
         │   └─ 点挑战并等待进入战斗
         ├─ random_sleep（按配置）
         └─ run_general_battle(battle_conf, exit_matcher=I_VERSION_BATTLE)
```

### 剩余票数

- 战斗准备界面顶部区域 `(904,25,95,29)`（见 `ocr.json`），文本为纯数字票数。
- 连续两次读不到（区域消失）视为 `0`。
- 读到非空文本但解析不出数字时直接抛 `GameStuckError`，不做猜测。
- `challenge_limit` 仍作为额外上限：票数 == 0 或达到配置次数，两者先到先停。
- 默认 `challenge_limit = 1`；需要多打时在配置里调高。

### 御魂切换

复用 `tasks/Component/SwitchSoul`，在开跑前执行一次：

- `switch_soul_config.enable` + `switch_group_team`（`组号,队伍号`）
- `switch_soul_config.enable_switch_by_name` + `group_name` / `team_name`

两项都不勾选则完全跳过。

### 战斗配置

只在第一场启用 `preset_enable`，并强制 `lock_team_enable=False`、
`continuous_battle=False`、`max_continuous=0`。

## 文件

| 文件 | 说明 |
|---|---|
| `script_task.py` | 流程实现（状态机写法） |
| `page.py` | 活动主界面/战斗准备界面、庭院入口查找、进入失败的处置 hook |
| `config.py` | 挑战次数 / 最长运行时间 / 随机休息 / 结束后整理御魂 / 御魂切换 / 战斗设置 |
| `assets.py` | 由 `dev_tools/assets_extract.py` 从 `as/version_activity/*.json` 生成 |
| `as/version_activity/` | 版本活动通用识别素材 + `image.json` / `ocr.json` |

## 注意

- 战斗结束后可能弹出的活动「获得奖励」「放置收益提升」等全屏弹窗会自动关闭：通用识别
  底部「点击空白处关闭」OCR 提示并点击该区域；「商店」弹窗点击右上角 `X`（如有确认离开
  弹窗一并确认）；支持连续弹出。
- 当前不处理挑战前的确认弹窗；如果游戏出现确认框，会等待进入战斗超时并报错。
- 本期剩余次数由「剩x/30次」变为纯数字票数，解析时不再校验 `/30` 上限；若票数
  展示格式变化需同步调整解析正则。
- 版本活动结束不再复刻，后续换活动时建议直接替换 `as/version_activity/` 下的素材，
  保持通用资源名不变。
