# 在 Windows 上开启自主飞书通知（不依赖 Mac）

## 背景（执行者需要知道的事实）

- 这台 Windows 每天跑 `deploy\run-windows.ps1` → `python -m wechat_vault.incremental --source win`，同步一直正常（最近一次 2026-12-01 12:35，478 个会话，全部 done）。
- **卡片发不出去**：`notify.py` 只有两条路——开放平台 API（需要 `FEISHU_APP_ID` + `FEISHU_APP_SECRET` + `FEISHU_CHAT_ID`）或 `lark-cli`（Windows 上没有）。
  Infisical `/wechat-vault` 里只有 `FEISHU_APP_ID` 和 `FEISHU_CHAT_ID`，**缺 `FEISHU_APP_SECRET`**，于是 `notify` 静默返回 False。
- 飞书开放平台**没有读取 App Secret 的 API**，secret 只能由管理员在网页复制一次后写入 Infisical。**不要试图从代码或日志里找，找不到。**

## 前置条件（人工完成，必须先做）

乔彬在 Infisical 网页把 secret 加进去：

1. 打开 https://open.feishu.cn/app/cli_aaae964c7c389cd9/baseinfo →「凭证与基础信息」→ 复制 App Secret
2. 打开 https://secrets.a4.fit → 项目 `tools-secrets`(79c61872) → 环境 `dev` → 路径 `/wechat-vault` → 新增 `FEISHU_APP_SECRET`，值粘贴，保存

**执行者禁止：把 secret 打印到终端、写进日志、写进任何文件、贴进对话。** 只由 `run-windows.ps1` 在进程环境里注入。

## 执行步骤（Windows PowerShell）

```powershell
# 0. 进仓库
cd <wechat-vault 仓库目录>

# 1. 拉最新代码（含 11:30 的文档改动）
git pull --ff-only

# 2. 确认 secret 已经到位（只打印是否存在，不打印值）
$json = infisical export --projectId 79c61872-d992-44c7-a5ae-d3e70e004e7f --env dev --path /wechat-vault --format json | ConvertFrom-Json
$keys = $json | ForEach-Object { $_.key }
"FEISHU_APP_ID     : $(if ($keys -contains 'FEISHU_APP_ID') {'OK'} else {'MISSING'})"
"FEISHU_APP_SECRET : $(if ($keys -contains 'FEISHU_APP_SECRET') {'OK'} else {'MISSING'})"
"FEISHU_CHAT_ID    : $(if ($keys -contains 'FEISHU_CHAT_ID') {'OK'} else {'MISSING'})"

# 若 FEISHU_APP_SECRET 是 MISSING → 立刻停下，回去让乔彬加，不要继续。

# 3. 发一条测试卡片（真实链路：Infisical 注入 → notify.py → 飞书群）
powershell -ExecutionPolicy Bypass -File deploy\run-windows.ps1 -Extra --test-notify
# 期望日志尾部出现：test notification sent

# 4. 改定时：周一至周五 12:03 → 11:00（12 点之前）
powershell -ExecutionPolicy Bypass -File deploy\register-windows-task.ps1 -At 11:00
Get-ScheduledTaskInfo -TaskName wechat-vault-incremental | Select-Object LastRunTime, NextRunTime

# 5. 立刻跑一次完整增量（验证真实同步 + 真实卡片）
powershell -ExecutionPolicy Bypass -File deploy\run-windows.ps1
# 期望：日志 exit 0；飞书群出现「✅ 微信归档同步成功 · Windows 公司电脑」，字段里主机是这台机器名
```

## 验收标准（三项都要满足，缺一即失败）

| # | 检查 | 期望 |
|---|---|---|
| 1 | `--test-notify` | 日志出现 `test notification sent`，群里出现测试卡片 |
| 2 | `Get-ScheduledTaskInfo` | `NextRunTime` 是明天（或今天）**11:00** |
| 3 | 手动跑一次增量 | 日志 `exit 0`，群里出现「· Windows 公司电脑」成功卡片，不是「代发」 |

## 失败时怎么排查（按顺序）

1. `notify` 返回 False 且没有报错 → 九成是 `FEISHU_CHAT_ID` 为空，或 secret 拼错（多空格）
2. 报 `token` 相关错误 → App Secret 不对，重新复制
3. 报 `code: 230002` / bot not in chat → 机器人不在那个群
4. 报网络错误 → `run-windows.ps1` 会依次试 北京代理 → 127.0.0.1:18888 的反向隧道，两个都失败会打 `FAILED: no proxy reachable`

日志位置：`%LOCALAPPDATA%\wechat-vault\logs\incremental-yyyymmdd.log`

## 明确不要做的事

- **不要在 Mac 上做代发/中继**：方案已否决并回滚（revert 提交 `7a83e6d`）。
- 不要把 secret 写进 `.env`、脚本、任务参数或仓库。
- 不要改 `--source`（必须是 `win`），否则水位表里会串数据。