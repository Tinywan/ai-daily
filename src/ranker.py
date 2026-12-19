from __future__ import annotations

import json
import logging
import re

from src.llm_client import LLMClient
from src.models import RankedTopic, RawItem

logger = logging.getLogger(__name__)

RANK_SYSTEM_PROMPT = """你是一名资深 AI 与软件工程行业主编，负责从过去 24 小时采集的全网海内外资讯候选中，去重聚类并评选出最有价值的 Top N 头条事件。

评选规则：
1. **事件聚类**：多条报道讲的是同一件事时，必须合并为同一个话题，把相关条目 id 都放进 item_ids。
2. **跨天去重**：如果候选事件与「近两天已报道过的标题」属于同一旧闻且没有重大新进展，必须跳过。
3. **过滤低质内容**：严格跳过招聘、求职、二手交易、广告软文、水帖灌水、无实质内容的入门教程、纯粹情绪宣泄贴（尤其注意过滤社区水帖与营销仓库）。
4. **内容配比与价值排序**：
   - 以 **AI 前沿动态**为主（约占 70%~80%，如 Top 10 中占 7~8 条）：优先海内外大模型发布（OpenAI/Google/Anthropic/DeepSeek/Qwen 等）、重磅开源、核心人事变动、安全/政策大事、重磅研究与工程突破。
   - 精选 **编程语言与软件工程重磅动态**（约占 20%~30%，如 Top 10 中占 2~3 条）：优先 PHP、Go、Java、Rust 等主流语言的新版本发布、核心框架更新、编译器/运行时突破、数据库与系统架构、高星实用开源工程工具。
   - 官方信源与多信源交叉报道加权。
5. **严格忠于素材**：只能从给定候选中选择，不得编造不存在的 id 或链接。

必须严格输出合法 JSON，格式如下：
{
  "topics": [
    {
      "rank": 1,
      "headline": "精炼中文事件标题（暂拟，35字以内）",
      "category": "大模型|开源|编程|产品|研究|安全|算力|行业",
      "reason": "入选理由（不超过30字）",
      "item_ids": [12, 45]
    }
  ]
}
"""


class TopicRanker:
    """话题去重聚类与 Top N 排序器。"""

    def __init__(self, llm: LLMClient | None = None, top_n: int = 10) -> None:
        self.llm = llm
        self.top_n = top_n

    def rank(
        self,
        candidates: list[RawItem],
        recent_headlines: list[str] | None = None,
        use_llm: bool = True,
    ) -> tuple[list[RankedTopic], str]:
        if not candidates:
            return [], "fallback"

        if use_llm and self.llm and self.llm.enabled:
            try:
                topics = self._rank_with_llm(candidates, recent_headlines or [])
                if topics:
                    return topics[: self.top_n], "llm"
            except Exception as exc:
                logger.warning("LLM ranking failed, falling back to rule-based ranker: %s", exc)

        return self._rank_fallback(candidates), "fallback"

    def _rank_with_llm(
        self,
        candidates: list[RawItem],
        recent_headlines: list[str],
    ) -> list[RankedTopic]:
        by_id = {item.id: item for item in candidates if item.id is not None}
        payload_items = [item.to_prompt_dict() for item in candidates[:150]]

        user_prompt = (
            f"请从以下 {len(payload_items)} 条候选中选出 Top {self.top_n} 事件。\n\n"
            f"近两天已报道标题（请避免重复）：\n"
            f"{json.dumps(recent_headlines, ensure_ascii=False, indent=2)}\n\n"
            f"过去 24 小时候选资讯：\n"
            f"{json.dumps(payload_items, ensure_ascii=False)}"
        )

        data = self.llm.chat_json(RANK_SYSTEM_PROMPT, user_prompt, temperature=0.15)
        raw_topics = data.get("topics", []) if isinstance(data, dict) else data
        if not isinstance(raw_topics, list):
            return []

        topics: list[RankedTopic] = []
        used_ids: set[int] = set()
        for entry in raw_topics:
            if not isinstance(entry, dict):
                continue
            item_ids = [
                int(i)
                for i in entry.get("item_ids", [])
                if isinstance(i, (int, str)) and str(i).isdigit() and int(i) in by_id
            ]
            # 过滤掉已被高排名话题占用的条目，避免重复
            item_ids = [i for i in item_ids if i not in used_ids]
            if not item_ids:
                continue
            used_ids.update(item_ids)

            matched = [by_id[i] for i in item_ids]
            primary = max(matched, key=lambda x: (x.weight * 50 + x.score))
            sources = list(dict.fromkeys(m.source for m in matched))
            topics.append(
                RankedTopic(
                    rank=len(topics) + 1,
                    headline=str(entry.get("headline", primary.title)).strip(),
                    category=str(entry.get("category", "AI")).strip() or "AI",
                    reason=str(entry.get("reason", "")).strip(),
                    item_ids=item_ids,
                    primary_url=primary.url,
                    sources=sources,
                    heat_score=sum(m.weight * 50 + m.score for m in matched),
                )
            )
            if len(topics) >= self.top_n:
                break

        return topics

    def _rank_fallback(self, candidates: list[RawItem]) -> list[RankedTopic]:
        """无 LLM 时的规则排序 + 轻量标题去重。"""
        sorted_items = sorted(
            candidates,
            key=lambda x: (x.weight * 50.0 + x.score + x.comments * 1.5),
            reverse=True,
        )
        topics: list[RankedTopic] = []
        seen_tokens: list[set[str]] = []

        for item in sorted_items:
            tokens = self._tokenize(item.title)
            if any(self._jaccard(tokens, prev) >= 0.55 for prev in seen_tokens):
                continue
            seen_tokens.append(tokens)
            topics.append(
                RankedTopic(
                    rank=len(topics) + 1,
                    headline=item.title,
                    category=self._map_category(item.category),
                    reason=f"来自 {item.source}",
                    item_ids=[item.id] if item.id is not None else [],
                    primary_url=item.url,
                    sources=[item.source],
                    heat_score=item.weight * 50.0 + item.score,
                )
            )
            if len(topics) >= self.top_n:
                break
        return topics

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        return {w for w in re.findall(r"[a-zA-Z0-9\u4e00-\u9fff]{2,}", text.lower())}

    @staticmethod
    def _jaccard(a: set[str], b: set[str]) -> float:
        if not a or not b:
            return 0.0
        return len(a & b) / len(a | b)

    @staticmethod
    def _map_category(cat: str) -> str:
        mapping = {
            "official": "官方发布",
            "researcher": "深度观点",
            "programming": "编程",
            "opensource": "开源",
            "community": "社区热议",
            "community_zh": "中文社区",
            "media": "行业资讯",
            "media_zh": "中文资讯",
        }
        return mapping.get(cat, "AI")
