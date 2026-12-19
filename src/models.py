from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class RawItem:
    """单条原始采集资讯。"""

    source: str
    category: str
    title: str
    url: str
    summary: str = ""
    score: float = 0.0
    comments: int = 0
    weight: float = 1.0
    published_at: datetime | None = None
    url_hash: str = ""
    id: int | None = None

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "category": self.category,
            "weight": self.weight,
            "score": int(self.score),
            "comments": self.comments,
            "title": self.title,
            "summary": self.summary[:280],
            "url": self.url,
            "published_at": self.published_at.isoformat() if self.published_at else "",
        }


@dataclass
class RankedTopic:
    """经去重聚类后选出的 Top N 话题。"""

    rank: int
    headline: str
    category: str
    reason: str
    item_ids: list[int] = field(default_factory=list)
    primary_url: str = ""
    sources: list[str] = field(default_factory=list)
    heat_score: float = 0.0


@dataclass
class ReportItem:
    """最终写入早报与网页详情页的单条资讯。"""

    rank: int
    headline: str
    category: str
    summary: str
    short_title: str = ""
    key_points: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    primary_url: str = ""
    related_urls: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "headline": self.headline,
            "short_title": self.short_title,
            "category": self.category,
            "summary": self.summary,
            "key_points": self.key_points,
            "sources": self.sources,
            "primary_url": self.primary_url,
            "related_urls": self.related_urls,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReportItem":
        return cls(
            rank=int(data.get("rank", 0)),
            headline=str(data.get("headline", "")).strip(),
            short_title=str(data.get("short_title", "")).strip(),
            category=str(data.get("category", "AI")).strip(),
            summary=str(data.get("summary", "")).strip(),
            key_points=[str(p).strip() for p in data.get("key_points", []) if str(p).strip()],
            sources=[str(s).strip() for s in data.get("sources", []) if str(s).strip()],
            primary_url=str(data.get("primary_url", "")).strip(),
            related_urls=[str(u).strip() for u in data.get("related_urls", []) if str(u).strip()],
        )


@dataclass
class DailyReport:
    """完整每日早报结构。"""

    date_str: str          # YYYY-MM-DD (北京时间)
    weekday_cn: str        # 周一..周日
    title: str             # 例如: AI 早报
    items: list[ReportItem]
    total_fetched: int = 0
    total_candidates: int = 0
    site_url: str = ""
    generated_at: str = ""
    mode: str = "llm"      # llm | fallback

    def to_dict(self) -> dict[str, Any]:
        return {
            "date_str": self.date_str,
            "weekday_cn": self.weekday_cn,
            "title": self.title,
            "items": [item.to_dict() for item in self.items],
            "total_fetched": self.total_fetched,
            "total_candidates": self.total_candidates,
            "site_url": self.site_url,
            "generated_at": self.generated_at,
            "mode": self.mode,
        }
