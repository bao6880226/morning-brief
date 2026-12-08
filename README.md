# 纯云端 · 邮件推送（晨间简报 + 周末出游）

电脑关机也能定时把内容发到你的邮箱，手机邮箱 App 会弹通知。共两条独立推送：

| 推送 | 时间（日本时间） | 脚本 / 工作流 | 内容 |
|---|---|---|---|
| 晨间简报 | 每天 07:50 | `brief.py` / `daily.yml` | 外汇速览、今日要闻、半导体、国际视角、赤峰、大阪关西 |
| 周末去哪儿 · 西日本 | 每周五 08:30 | `outings.py` / `weekly.yml` | 本周末活动、当季玩法、一日游、交通优惠、周末天气；每月首个周五附「本月特辑」 |

## 工作原理

GitHub Actions（云端定时器，免费）→ 运行 `brief.py` 抓取官媒 RSS → 排版成 HTML → 通过 SMTP 发邮件到你的邮箱。

数据源全部为官媒 / 主流信源：人民日报、新华社、央视新闻（Google News 按域名过滤）、中新网财经/社会/国际 RSS、参考消息、NHK、大阪关西本地新闻。另含大阪当日天气（Open-Meteo）。

**完全免费，不需要实名认证。**

## 一次性配置（约 10 分钟）

### 1. 准备一个邮箱 + 获取 SMTP 授权码

推荐用 **QQ 邮箱**或 **163 邮箱**（授权码好拿）。以 QQ 邮箱为例：

1. 打开 https://mail.qq.com ，登录
2. 右上角 **设置** → **账户** → 找到「POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV 服务」
3. 开启 **IMAP/SMTP 服务**，按提示短信验证
4. 拿到一个 **16 位授权码**（不是邮箱密码！）

> 163 邮箱类似：设置 → POP3/SMTP/IMAP → 开启 SMTP 服务 → 拿授权码。
> Gmail 需要用「应用专用密码」而不是账户密码。

### 2. 创建 GitHub 仓库

1. 打开 https://github.com/new ，登录（没有账号就注册一个，免费）
2. 仓库名随意，比如 `morning-brief`
3. 选择 **Public**（公开仓库，Actions 免费不限时长）
4. 勾选 **Add a README file**，然后 Create repository

### 3. 上传文件

把本目录下的四个文件上传到仓库：
- `brief.py`（晨报主脚本）
- `.github/workflows/daily.yml`（每日定时任务）
- `outings.py`（周末推荐脚本）
- `.github/workflows/weekly.yml`（每周定时任务）

GitHub 网页上传方法：点 `Add file` → `Upload files` 上传 `.py` 文件；`.yml` 用 `Add file` → `Create new file`，文件名填完整路径 `.github/workflows/xxx.yml`，把内容粘贴进去。

### 4. 配置邮箱密钥（关键，别漏）

仓库 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**，依次添加：

| Name | Value | 说明 |
|---|---|---|
| `MAIL_FROM` | `你的邮箱@qq.com` | 发件邮箱 |
| `MAIL_PASSWORD` | `你的16位授权码` | 第 1 步拿到的授权码 |
| `MAIL_TO` | `你的邮箱@qq.com` | 收件邮箱，可以和发件相同；也可填多个用逗号分隔（需改脚本） |
| `SMTP_HOST` | `smtp.qq.com` | QQ 邮箱填这个；163 填 `smtp.163.com`；Gmail 填 `smtp.gmail.com`。**此项可留空**，脚本会按邮箱域名自动推断 |
| `SMTP_PORT` | `465` | 一般不用填，默认 465；Outlook/Yahoo 用 587 |

> 最少只需填 `MAIL_FROM`、`MAIL_PASSWORD`、`MAIL_TO` 三项，SMTP_HOST/PORT 可以省略。

### 5. 测试

1. 仓库 → **Actions** 标签 → 左侧选「每日晨间简报」→ 右侧 **Run workflow** → 再点一次 **Run workflow**
2. 等约 30 秒，刷新看是否绿灯
3. 手机邮箱应该收到一封「晨间简报」邮件

看到邮件就全部搞定。以后每天日本时间 7:50 自动发送，电脑开关机都不影响。

周末推荐同理：Actions → 左侧「周末去哪儿 · 西日本」→ **Run workflow**，勾选「本次附带『本月特辑』」可以先看完整版。

## 定时延迟与"提前启动 + 等待"机制

**重要背景**：GitHub Actions 的 `schedule` 只是"希望在这个时间跑"，实际是排队执行。高峰期延迟几十分钟是常态，2026 年下半年起社区大量报告延迟 3～12 小时，甚至完全不触发。实测本项目曾出现计划 07:50、实际 16:53 才触发（晚 9 小时）。

**应对方式**：workflow 不再对准目标时刻，而是**提前启动**，由脚本 `wait_for_target()` 在云端等到目标时刻再发信，用"等"抵消排队延迟。

| | cron（UTC） | 实际启动（JST） | 脚本等到 | 最大等待 |
|---|---|---|---|---|
| 晨报 | `25 19 * * *` | 04:25 | 07:50 | 3.5 小时 |
| 周末推荐 | `10 20 * * 4` | 周五 05:10 | 周五 08:30 | 3.5 小时 |

- 延迟在 3.5 小时以内 → 依然准点发出
- 延迟超过 3.5 小时 → 启动后立即补发（日志显示 `[补发] 已过目标`）
- 这个等待逻辑**只在 GitHub Actions 环境生效**（检测 `GITHUB_ACTIONS`），本地跑 `python brief.py` 不会等待

想改推送时间：把 `wait_for_target(7, 50)` 的目标时刻改掉，同时把 cron 往前推 3 小时左右即可。cron 是 UTC，JST = UTC + 9。

> 如果要求绝对准点（延迟超过 3.5 小时也要准时），唯一可靠办法是用外部定时服务（如 cron-job.org）按点调用 GitHub 的 `workflow_dispatch` API——API 触发是即时执行的，不排队。

## 常见问题

- **没收到邮件**：先在 Actions 里手动跑一次，看日志里的 `[推送结果]` 或 `[推送失败]` 信息；确认授权码填对了、不是邮箱登录密码。
- **日志显示认证失败**：QQ/163 邮箱必须用授权码，不能用账户密码；确认 IMAP/SMTP 服务已开启。
- **GitHub 免费额度**：公开仓库的 Actions 完全免费，每天跑一次用不完。
- **想改内容**：编辑 `brief.py` / `outings.py` 里的 `FEEDS` 列表即可增删信源；季节主题在 `outings.py` 的 `season_topics()` 里按月份自动适配。
- **周末推送的活动日期对不上**：脚本会过滤掉标题中早于本周末的具体日期（过期活动），并优先检索带本周末日期的条目。
- **想换回微信推送**：PushPlus 等渠道需要实名认证，告诉我我可以帮你切回去。

## 本地预览

```bash
python brief.py
```

会生成 `brief_preview.html`，可直接用浏览器打开看排版效果。不设置邮箱环境变量时只生成预览、不发送。
