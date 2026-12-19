from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from src.llm_client import LLMClient
from src.models import RankedTopic, RawItem, ReportItem

logger = logging.getLogger(__name__)

WRITER_SYSTEM_PROMPT = """你是一名顶级中文 AI 科技媒体主编，负责把筛选出的 Top N 话题写成高质量「AI 早报」。

写作规范：
1. **headline（一句话快讯标题）**：
   - 中文撰写，保留专有名词/模型名/人名（如 OpenAI、Gemini、Claude、DeepSeek、MCP）。
   - 控制在 22~38 个汉字之间，信息密度高，格式参考：「主语 + 动作：核心亮点/关键数据」。
   - 例如：「Anthropic 发布验证型语言 Rattle：改码到出二进制仅 100ms」。
2. **short_title（公众号章节短标题）**：
   - 控制在 6~14 个字以内，确保手机端单行显示不折行，不含冒号。
   - 例如：「Anthropic 开源 Rattle 语言」「OpenAI 发布 GPT-Live-1.2」。
3. **summary（详情摘要）**：
   - 3~4 句客观、克制、信息量足的中文解读，说明背景、核心变化和意义。
3. **key_points（核心要点）**：
   - 2~3 条简短要点，每条 15~35 字，突出具体数字、技术规格或影响。
4. **严格防幻觉**：
   - 只写素材中明确出现的数据、版本号、人名和结论；素材没提到的不要脑补。

必须严格输出合法 JSON：
{
  "items": [
    {
      "rank": 1,
      "headline": "...",
      "short_title": "...",
      "category": "大模型|开源|产品|研究|安全|具身智能|算力|行业",
      "summary": "...",
      "key_points": ["要点1", "要点2"]
    }
  ]
}
"""


class ReportWriter:
    """抓取 Top N 原文片段并用 LLM 撰写结构化早报。"""

    def __init__(
        self,
        llm: LLMClient | None = None,
        enable_jina_reader: bool = True,
    ) -> None:
        self.llm = llm
        self.enable_jina_reader = enable_jina_reader

    def write(
        self,
        topics: list[RankedTopic],
        all_items: list[RawItem],
        use_llm: bool = True,
    ) -> list[ReportItem]:
        if not topics:
            return []

        by_id = {item.id: item for item in all_items if item.id is not None}

        if not (use_llm and self.llm and self.llm.enabled):
            return self._write_fallback(topics, by_id)

        enriched_topics: list[dict[str, Any]] = []
        for topic in topics:
            matched = [by_id[i] for i in topic.item_ids if i in by_id]
            excerpt = self._fetch_article_excerpt(topic.primary_url) if self.enable_jina_reader else ""
            enriched_topics.append(
                {
                    "rank": topic.rank,
                    "draft_headline": topic.headline,
                    "category": topic.category,
                    "sources": topic.sources,
                    "primary_url": topic.primary_url,
                    "materials": [
                        {
                            "source": m.source,
                            "title": m.title,
                            "summary": m.summary[:400],
                            "score": int(m.score),
                        }
                        for m in matched
                    ],
                    "article_excerpt": excerpt,
                }
            )

        try:
            user_prompt = (
                "请根据以下 Top N 话题素材，生成最终早报内容：\n\n"
                f"{json.dumps(enriched_topics, ensure_ascii=False)}"
            )
            data = self.llm.chat_json(WRITER_SYSTEM_PROMPT, user_prompt, temperature=0.25)
            raw_items = data.get("items", []) if isinstance(data, dict) else data
            by_rank = {int(x.get("rank", 0)): x for x in raw_items if isinstance(x, dict)}

            report_items: list[ReportItem] = []
            for topic in topics:
                matched = [by_id[i] for i in topic.item_ids if i in by_id]
                related_urls = list(
                    dict.fromkeys([topic.primary_url] + [m.url for m in matched if m.url])
                )
                generated = by_rank.get(topic.rank, {})
                headline = str(generated.get("headline") or topic.headline).strip()
                short_title = str(generated.get("short_title") or "").strip()
                category = str(generated.get("category") or topic.category).strip()
                summary = str(generated.get("summary") or (matched[0].summary if matched else "")).strip()
                key_points = [
                    str(p).strip()
                    for p in (generated.get("key_points") or [])
                    if str(p).strip()
                ]
                report_items.append(
                    ReportItem(
                        rank=topic.rank,
                        headline=headline,
                        short_title=short_title,
                        category=category,
                        summary=summary or headline,
                        key_points=key_points,
                        sources=topic.sources,
                        primary_url=topic.primary_url,
                        related_urls=related_urls,
                    )
                )
            return report_items
        except Exception as exc:
            logger.warning("LLM writer failed, falling back to basic report items: %s", exc)
            return self._write_fallback(topics, by_id)

    def _fetch_article_excerpt(self, url: str, max_chars: int = 2000) -> str:
        """使用 Jina Reader 免费接口提取原文纯文本，失败时静默返回空串。"""
        if not url or "reddit.com" in url or "news.ycombinator.com" in url:
            return ""
        reader_url = f"https://r.jina.ai/{url}"
        try:
            with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                resp = client.get(reader_url, headers={"Accept": "text/plain"})
                if resp.status_code == 200:
                    text = resp.text.strip()
                    return text[:max_chars]
        except Exception as exc:
            logger.debug("Jina Reader skipped for %s: %s", url, exc)
        return ""

    @staticmethod
    def _write_fallback(
        topics: list[RankedTopic],
        by_id: dict[int, RawItem],
    ) -> list[ReportItem]:
        items: list[ReportItem] = []
        for topic in topics:
            matched = [by_id[i] for i in topic.item_ids if i in by_id]
            summary = matched[0].summary if matched and matched[0].summary else topic.reason
            related_urls = list(
                dict.fromkeys([topic.primary_url] + [m.url for m in matched if m.url])
            )
            items.append(
                ReportItem(
                    rank=topic.rank,
                    headline=topic.headline,
                    category=topic.category,
                    summary=summary,
                    key_points=[],
                    sources=topic.sources,
                    primary_url=topic.primary_url,
                    related_urls=related_urls,
                )
            )
        return items
