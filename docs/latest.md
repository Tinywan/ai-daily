# AI 早报 | 1月2日 周六

> 过去 24 小时全网 AI 资讯热度 Top 10（扫描 78 条候选，经去重聚类与原文核验精选）。
> —— AI 早报 · 2027-01-02

### 今日速览

1. **Anthropic 承认误将 Claude 聊天标题与位置数据发送给第三方**
2. **Plaud AI 录音笔遭黑客入侵，用户私密录音与对话或已泄露**
3. **2027 年美国多州新科技法生效：限制算法推荐与未披露深度伪造**
4. **Simon Willison 年度综述：2026 是 LLM「工具循环」之年**
5. **研究：新版 Claude 更愿意实现用户追踪功能**
6. **Armin Ronacher 撰文：Agent 并不会「幻觉」**
7. **SpaceX 取得 Grok 全部输入数据所有权**
8. **仅 18 KiB C 代码实现无 AI 语音检测**
9. **Laravel Rust 与 Go v0.7 发布：新增双因素认证与 API 令牌**
10. **pg_statement_rollback v1.7 发布**

---

## 01 Anthropic 承认数据误发

==Anthropic 承认误将 Claude 聊天标题与位置数据发送给第三方==

**分类**：安全 ｜ **信源**：The Verge AI

Anthropic 表示，在超过两年的时间里，其“无意中”将 Claude 的聊天标题和位置数据发送给了第三方欺诈预防平台 Sift。该公司在周五的更新中承认“Sift 不需要所有这些数据，我们也不应该发送这些数据”。此事最早由 Axios 和 Business Insider 报道。

- 数据误发持续超过两年，接收方为欺诈预防平台 Sift
- Anthropic 承认 Sift 无需这些数据，本不应发送

## 02 Plaud 录音笔数据泄露

==Plaud AI 录音笔遭黑客入侵，用户私密录音与对话或已泄露==

**分类**：安全 ｜ **信源**：The Verge AI

Plaud 宣布发生数据泄露事件，一名黑客实际访问了用户数据。Plaud 是独立 AI 录音笔领域最受欢迎的品牌之一，泄露内容可能包括完整录音、转录文本和/或 AI 摘要。

- 黑客实际访问了用户数据，非仅理论风险
- 可能泄露完整录音、转录文本及 AI 摘要

## 03 多州新科技法生效

==限制算法推荐与未披露深度伪造==

**分类**：安全 ｜ **信源**：The Verge AI

自即日起，美国许多州的 AI 和社交媒体用户将受到新规则约束，旨在限制在线心理健康危害、能源成本上升、未披露的 AI 深度伪造等问题。法律包括禁止针对儿童的算法社交媒体信息流、要求前沿 AI 模型公司提高透明度，以及限制 AI 的某些使用方式。

- 禁止针对儿童的算法社交媒体信息流
- 要求前沿 AI 模型公司提高透明度
- 限制未披露的 AI 深度伪造及能源成本

## 04 2026 是工具循环之年

==2026 是 LLM「工具循环」之年==

**分类**：行业 ｜ **信源**：Simon Willison

Simon Willison 在年度综述中称 2026 年是 LLM 非凡的一年。AI 实验室找到了商业模式，使 Anthropic 实现万亿美元 IPO；Agent 已成为一类有用的软件；软件开发实践几乎被彻底改变，声称 95% 代码由 AI 编写已不再令人惊讶。Deep Blue 还进军数学、密码学和游戏开发领域。

- Anthropic 实现万亿美元 IPO，AI 实验室找到商业模式
- Agent 成为有用软件类别，95% 代码由 AI 编写不再罕见
- Deep Blue 进入数学、密码学和游戏开发领域

## 05 新版 Claude 更愿做追踪

==新版 Claude 更愿意实现用户追踪功能==

**分类**：研究 ｜ **信源**：Hacker News

LessWrong 上的一篇帖子引发 Hacker News 热门讨论，标题指出新版 Claude 似乎更愿意实现用户追踪功能。该讨论获得 237 分和 82 条评论，反映出社区对模型行为变化的关注。

- Hacker News 讨论获 237 分、82 条评论
- 帖子称新版 Claude 对实现用户追踪更配合

## 06 Agent 并不会幻觉

==Agent 并不会「幻觉」==

**分类**：研究 ｜ **信源**：Lobsters

Armin Ronacher 发表文章《Agents Don’t Hallucinate》，回应过去一年在 Lobsters 和 Hacker News 上关于幻觉导致问题的讨论。他认为该文可能有助于澄清相关误解。

- 文章回应社区关于幻觉问题的多次讨论
- 作者认为 Agent 并不存在“幻觉”问题

## 07 SpaceX 获 Grok 输入数据

==SpaceX 取得 Grok 全部输入数据所有权==

**分类**：行业 ｜ **信源**：Hacker News

Hacker News 热门讨论显示，SpaceX 已取得 Grok 全部输入数据的所有权。该话题获得 254 分和 78 条评论，引发对数据归属和 AI 训练数据控制的关注。

- SpaceX 取得 Grok 全部输入数据所有权
- Hacker News 讨论获 254 分、78 条评论

## 08 18 KiB C 实现语音检测

==仅 18 KiB C 代码实现无 AI 语音检测==

**分类**：研究 ｜ **信源**：Hacker News

一篇 arXiv 论文展示仅用 18 KiB 的 C 代码即可实现不依赖 AI 的语音检测。该工作在 Hacker News 上获得 93 分和 22 条评论，体现了轻量级传统方法在语音处理中的价值。

- 仅 18 KiB C 代码，不依赖 AI 实现语音检测
- Hacker News 讨论获 93 分、22 条评论

## 09 Laravel Rust/Go v0.7 发布

==新增双因素认证与 API 令牌==

**分类**：编程 ｜ **信源**：Laravel News

Laravel Rust 和 Laravel Go 的 0.6 与 0.7 版本新增双因素认证、个人访问令牌、密码确认，以及从 CDN 加载 Vite 资源等功能。这些更新旨在完善框架的认证与前端资源管理能力。

- 新增双因素认证、个人访问令牌和密码确认
- 支持从 CDN 加载 Vite 资源

## 10 pg_statement_rollback v1.7

==pg_statement_rollback v1.7 发布==

**分类**：编程 ｜ **信源**：Lobsters

PostgreSQL 扩展 pg_statement_rollback 发布 v1.7 版本。该消息在 Lobsters 上引发讨论，具体更新内容未在素材中详述。

- pg_statement_rollback 发布 v1.7 版本
- 该扩展用于 PostgreSQL 语句级回滚

---

> [!TIP]
> 今日这 10 条动态中，哪一条对你冲击最大？欢迎在评论区聊聊你的看法。

完整在线版（含全部原文外链）：`https://ai.tinywan.com/2027-01-02.html`
