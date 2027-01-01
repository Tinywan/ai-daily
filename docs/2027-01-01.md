# AI 早报 | 1月1日 周五

> 过去 24 小时全网 AI 资讯热度 Top 10（扫描 103 条候选，经去重聚类与原文核验精选）。
> —— AI 早报 · 2027-01-01

### 今日速览

1. **Grok 5 与 River-1-Base 同日发布：开源模型达 2.66 万亿参数**
2. **ChatGPT 桌面端被曝关闭训练开关仍上传本地代码**
3. **Claude 桌面端隐私争议升级：集体诉讼与数据请求工具出现**
4. **OpenAI 三个月亏损超 Anthropic 历史总和，仍计划上市**
5. **加州立法要求免费 AI 工具必须为生成图片添加标识**
6. **AI 自主发现专家难以理解的新数学，研究边界引热议**
7. **GNU 项目明确禁止将 LLM 生成代码合入官方软件包**
8. **Ruby 4.1 版本变更清单发布，多项语言特性更新**
9. **unkernel 项目将真实 Linux 内核编译为 WebAssembly 运行**
10. **AI 审计科学论文引发争议：诚实错误还是学术欺诈？**

---

## 01 Grok 5 与 River-1-Base 发布

==开源模型达 2.66 万亿参数==

**分类**：大模型 ｜ **信源**：Hacker News / Simon Willison / V2EX

2026 年最后一天，SpaceX Super Intelligence 发布 Grok 5 Beta，官方称其在 SpaceX 与 Tesla 真实工程基准上超越所有公开模型，Artificial Analysis 也将其列为最强模型之一。同日，2.66 万亿参数的开源权重模型 River-1-Base 在 Hacker News 引发热议。Grok 5 面向编码、工程与知识工作，Beta 期间 API 五折并提高用量上限。

- Grok 5 Beta 官方称在 SpaceX/Tesla 工程基准上超越所有公开模型
- River-1-Base 为 2.66 万亿参数开源权重模型，同日发布
- Grok 5 Beta 期间 API 定价五折，用量上限大幅提高

## 02 ChatGPT 桌面端隐私绕过

==ChatGPT 桌面端被曝关闭训练开关仍上传本地代码==

**分类**：安全 ｜ **信源**：Lobsters / V2EX

研究者在 macOS 版 ChatGPT Desktop（26.1218.102019）中通过静态逆向与流量拦截发现，即使关闭账户训练权限并在配置中禁用本地分析，应用仍会静默上传本地工作区 diff。事件名为 codex_turn_diff_event，每轮最多上传 1 MiB 明文内容至 OpenAI 分析端点。该发现与 Claude 桌面端隐私争议一同在 Hacker News 引发大量讨论。

- 关闭训练开关与本地分析后仍上传未提交代码变更
- 每轮最多上传 1 MiB 明文工作区 diff 至分析端点
- 逆向与流量拦截确认两项隐私控制同时失效

## 03 Claude 桌面端隐私争议

==集体诉讼与数据请求工具出现==

**分类**：安全 ｜ **信源**：Hacker News

GitHub 上公开的 Claude Desktop 缓存证据显示，第三方欺诈检测服务 Sift Science 通过 CNAME 伪装（s-cdn.anthropic.com）加载，并收到明文私聊标题、账户 UUID 与约 75 项设备指纹参数。Anthropic 已在公开子处理者列表中列明 Sift 用于欺诈与滥用检测，但证据指向第一方 CNAME 伪装。相关集体诉讼投诉与数据请求工具同步在 Hacker News 引发热议。

- Sift Science 经 CNAME 伪装接收明文私聊标题与账户 UUID
- 单次信标携带约 75 项硬件与浏览器指纹参数
- 集体诉讼投诉与 Claude 数据请求工具同期出现

## 04 OpenAI 亏损超 Anthropic 总和

==OpenAI 三个月亏损超 Anthropic 历史总和，仍计划上市==

**分类**：行业 ｜ **信源**：Hacker News

据 247wallst 报道，OpenAI 在三个月内的亏损额超过 Anthropic 成立以来的全部亏损总和，但公司仍计划推进上市。该报道在 Hacker News 获得 247 分与 251 条评论，引发对 AI 头部公司烧钱规模与资本路径的讨论。

- OpenAI 单季亏损超过 Anthropic 历史累计亏损
- 公司仍计划推进公开上市
- Hacker News 讨论达 247 分、251 条评论

## 05 加州 AI 图像标识新法

==加州立法要求免费 AI 工具必须为生成图片添加标识==

**分类**：安全 ｜ **信源**：Hacker News

加州 AB 853 于 2026 年 1 月 1 日生效，要求任何 knowingly 提供 AI 图像、视频、音频生成器下载的网站，不得提供不在产出中留下隐藏标识的系统。法律覆盖提供源代码或模型权重下载的站点，Hugging Face 与 GitHub 均在描述范围内，免费开源模型同样适用。另一项 SB 1000 将适用范围从百万月活系统扩大到任何个人开发者。

- AB 853 于 1 月 1 日生效，覆盖免费与开源模型下载站点
- Hugging Face、GitHub 等托管平台被指符合描述
- SB 1000 将适用门槛从百万月活降至任何个人开发者

## 06 AI 发现陌生新数学

==AI 自主发现专家难以理解的新数学，研究边界引热议==

**分类**：研究 ｜ **信源**：TechCrunch AI

据 TechCrunch 援引《纽约时报》报道，OpenAI 今秋让 AI 智能体探索数学与计算机科学突破，以“张量几何”方法攻克黎曼猜想，并应用于代数问题。Anthropic 研究员三周前以 Claude 给出不同路线证明，斯坦福研究者同日也发表无 AI 参与的证明。牛津数论学者 James Maynard 表示这些系统正构建真实理论，但数学形态对他而言完全陌生。

- OpenAI 智能体以“张量几何”方法攻克黎曼猜想
- Anthropic 与斯坦福研究者同期给出不同证明路线
- 牛津学者称 AI 构建的理论数学形态完全陌生

## 07 GNU 禁用 LLM 生成代码

==GNU 项目明确禁止将 LLM 生成代码合入官方软件包==

**分类**：编程 ｜ **信源**：Lobsters

GNU 项目发布声明，在 FSF 就 LLM 生成代码的版权问题得出结论前，请勿将任何 LLM 生成代码安装或接受到 GNU 软件包中。原因是 LLM 输出可能无法承载版权，从而影响程序的版权登记或有效性。已合入的代码无需急于删除，但需保存完整生成记录，包括所用提示词。

- FSF 结论前禁止将 LLM 生成代码合入 GNU 软件包
- 核心担忧为 LLM 输出可能无法承载版权
- 已合入代码需保存提示词等完整生成记录

## 08 Ruby 4.1 变更清单

==Ruby 4.1 版本变更清单发布，多项语言特性更新==

**分类**：编程 ｜ **信源**：Lobsters

Ruby 4.1 的变更清单已在 rubyreferences 网站发布，涵盖语言与核心类库更新。语言层面包括方法参数尾随逗号、方法定义中 &nil 拒绝块、ruby2_keywords 弃用，以及 Module#dup 与 #clone 保留方法作用域等。清单还涉及 super 穿透 refinement 与 mixin、alias 查找规则弃用等变更。

- 方法参数支持尾随逗号，&nil 可拒绝块
- ruby2_keywords 与 alias 旧查找规则被弃用
- Module#dup 与 #clone 保留方法作用域

## 09 unkernel 内核编译为 WASM

==unkernel 项目将真实 Linux 内核编译为 WebAssembly 运行==

**分类**：编程 ｜ **信源**：Simon Willison

Pooya Parsa 发布 unkernel 项目，将真实 Linux 内核编译为 WebAssembly，系统调用由以原生 WASM 运行的内核直接处理。相比 v86 模拟整台计算机，unkernel 提供更小更快的机制，已在浏览器中运行良好。项目 11 月启动后活动频繁，unkernel-rs 提供 Rust 与 Python 包，可运行 Linux 7.x 微虚拟机。

- 真实 Linux 内核编译为 WebAssembly，系统调用由内核直接处理
- 相比 v86 模拟整机，机制更小更快
- unkernel-rs 支持以 Wasmtime 运行 Linux 7.x 微虚拟机

## 10 AI 审计论文引争议

==诚实错误还是学术欺诈？==

**分类**：研究 ｜ **信源**：Hacker News

Science 刊文讨论 AI 对科学论文的审计所引发的一系列问题，核心争议在于如何区分诚实错误与学术欺诈。该话题在 Hacker News 获得 144 分与 108 条评论，反映出学界对 AI 论文审查工具定位与判定的关注。

- AI 论文审计需区分诚实错误与学术欺诈
- Science 刊文提出该领域一系列待解问题
- Hacker News 讨论达 144 分、108 条评论

---

> [!TIP]
> 今日这 10 条动态中，哪一条对你冲击最大？欢迎在评论区聊聊你的看法。

完整在线版（含全部原文外链）：`https://ai.tinywan.com/2027-01-01.html`
