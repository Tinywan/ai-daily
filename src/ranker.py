from __future__ import annotations

import json
import logging
import re

from src.llm_client import LLMClient
from src.models import RankedTopic, RawItem

logger = logging.getLogger(__name__)

RANK_SYSTEM_PROMPT = """你是一名资深 AI 行业主编，负责从过去 24 小时采集的全网 AI 资讯候选中，去重聚类并评选出最有价值的 Top N 头条事件。

评选规则：
1. **事件聚类**：多条报道讲的是同一件事时，必须合并为同一个话题，把相关条目 id 都放进 item_ids。
2. **跨天去重**：如果候选事件与「近两天已报道过的标题」属于同一旧闻且没有重大新进展，必须跳过。
3. **过滤低质内容**：跳过招聘、纯广告软文、无实质内容的入门教程、情绪宣泄贴。
4. **热度与价值排序**：优先模型发布、重磅开源、核心人事变动、安全/政策大事、重磅研究论文、高关注度产品与工程突破；官方信源与多信源交叉报道加权。
5. **严格忠于素材**：只能从给定候选中选择，不得编造不存在的 id 或链接。

必须严格输出合法 JSON，格式如下：
{
  "topics": [
    {
      "rank": 1,
      "headline": "精炼中文事件标题（暂拟，35字以内）",
      "category": "大模型|开源|产品|研究|安全|具身智能|算力|行业",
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
            "opensource": "开源项目",
            "community": "社区热议",
            "media": "行业资讯",
            "media_zh": "行业资讯",
        }
        return mapping.get(cat, "AI")
