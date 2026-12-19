# 🌻 Tinywan AI Daily Bot

全自动 AI 资讯早报机器人：**多源采集 → SQLite 去重 → 大模型聚类评 Top 10 & 精写摘要 → 生成静态详情页（GitHub Pages）→ 自动推送钉钉 / 飞书 / 企微 / Telegram**。

## 功能特性

- **多源采集（零封号风险）**：内置 OpenAI / DeepMind / Hugging Face / TechCrunch / The Verge / Simon Willison / 机器之心等 RSS + Hacker News API + Reddit + GitHub Trending，可在 `config/sources.yaml` 自由增删。
- **跨天防重**：基于 SQLite (`data/news.db`) 对规范化 URL 去重，并将近 2 天已发头条传给大模型，避免重复报道旧闻。
- **任意 OpenAI 兼容大模型**：默认支持 DeepSeek、阿里云百炼、OpenAI、OpenRouter、硅基流动、Gemini OpenAI-compat 等；未配置 API Key 时可自动降级为规则排序模式。
- **完整日报静态站**：自动渲染 `docs/YYYY-MM-DD.html`、`docs/index.html` 与 `docs/latest.json`，开启 GitHub Pages 即可免费托管。
- **多渠道群机器人**：按环境变量自动启用钉钉（支持加签）、飞书（支持签名）、企业微信、Telegram。

---

## 本地快速运行

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 复制环境变量模板并填入你的 LLM API Key 和推送 Webhook
cp .env.example .env

# 3. 零成本试跑（不调 LLM、不发群消息，仅测试抓取与静态网页生成）
python -m src.main --dry-run --no-llm

# 4. 完整试跑（调用 LLM 生成中文早报和网页，但不推送外部群）
python -m src.main --dry-run

# 5. 正式运行（生成网页并推送到已配置的群机器人）
python -m src.main
```

运行完成后，直接打开 `docs/index.html` 即可预览完整网页版日报。

---

## GitHub Actions 全自动部署（免费）

### 1. 配置 Repository Secrets
在 GitHub 仓库页面进入 **Settings → Secrets and variables → Actions → Secrets**，按需添加：

| Secret 名称 | 说明 | 示例 |
| :--- | :--- | :--- |
| `LLM_API_BASE` | OpenAI 兼容接口地址 | `https://api.deepseek.com/v1` |
| `LLM_API_KEY` | 模型 API Key | `sk-xxxx` |
| `LLM_MODEL` | 模型名称 | `deepseek-chat` |
| `DINGTALK_WEBHOOK` | 钉钉机器人 Webhook（可选） | `https://oapi.dingtalk.com/robot/send?access_token=...` |
| `DINGTALK_SECRET` | 钉钉机器人加签密钥（可选） | `SECxxxx` |
| `FEISHU_WEBHOOK` | 飞书机器人 Webhook（可选） | `https://open.feishu.cn/open-apis/bot/v2/hook/...` |
| `WECOM_WEBHOOK` | 企业微信机器人 Webhook（可选） | `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...` |
| `TELEGRAM_BOT_TOKEN` | Telegram Bot Token（可选） | `123456:ABC...` |
| `TELEGRAM_CHAT_ID` | Telegram Chat ID（可选） | `-1001234567890` |

### 2. 开启 GitHub Pages（托管完整日报详情页）
进入仓库 **Settings → Pages**：
- **Source**: `Deploy from a branch`
- **Branch**: `main` / `/docs`
- 保存后即可通过 `https://ai.tinywan.com/` 访问。

### 3. 手动触发或等待定时执行
- 定时任务默认每天 **北京时间 07:30** 自动运行（`.github/workflows/daily.yml`）。
- 也可以在 **Actions → Daily AI News Report → Run workflow** 手动触发测试（支持勾选 `dry_run=true`）。

---

## Windows 本机定时发微信群（`wechat-selkies`）

云端 07:30 更新完成后，可在 Windows 宿主机注册定时任务，每天 **08:00** 自动拉取 `latest.json` 并通过 `wechat-selkies` 容器无感推送到固定微信群（群名配置于 `.env` 的 `WECHAT_DOCKER_TARGETS`）：

```powershell
# 注册/更新定时任务（默认任务名 TinywanAIDailyWeChat，默认 08:00）
powershell -ExecutionPolicy Bypass -File .\scripts\install_wechat_task.ps1

# 自定义执行时间或任务名
powershell -ExecutionPolicy Bypass -File .\scripts\install_wechat_task.ps1 -At '08:30' -TaskName 'TinywanAIDailyWeChat'

# 卸载定时任务
powershell -ExecutionPolicy Bypass -File .\scripts\install_wechat_task.ps1 -Uninstall
```

---

## 项目结构

```text
├── config/sources.yaml          # 信源清单与权重配置
├── src/
│   ├── models.py                # 数据结构定义
│   ├── store.py                 # SQLite 去重存储与历史归档
│   ├── fetcher.py               # 多源采集器（RSS / HN / Reddit / GitHub）
│   ├── llm_client.py            # 通用 OpenAI 兼容客户端
│   ├── ranker.py                # LLM 事件聚类与 Top N 排序
│   ├── writer.py                # 原文抓取 + 中文早报撰稿
│   ├── publisher.py             # 静态页渲染 + 多渠道推送
│   └── main.py                  # 主入口
├── templates/                   # HTML 模板（详情页 & 历史归档页）
├── docs/                        # 自动生成的静态站点（GitHub Pages）
├── data/news.db                 # SQLite 去重与归档库
└── .github/workflows/daily.yml  # 每日定时工作流
```
