from __future__ import annotations

import calendar
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import feedparser
import httpx
import yaml

from src.models import RawItem

logger = logging.getLogger(__name__)

USER_AGENT = "TinywanAIDailyBot/1.0 (+https://github.com/Tinywan/tinywan-ai-daily-bot)"
TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")


def clean_html(text: str, max_len: int = 500) -> str:
    if not text:
        return ""
    stripped = TAG_RE.sub(" ", text)
    unescaped = html.unescape(stripped)
    normalized = WHITESPACE_RE.sub(" ", unescaped).strip()
    return normalized[:max_len]


def parse_feed_time(entry: Any) -> datetime:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        ts = entry.get(key)
        if ts:
            try:
                return datetime.fromtimestamp(calendar.timegm(ts), tz=timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
    return datetime.now(timezone.utc)


class MultiSourceFetcher:
    """多源采集器：支持 RSS、Hacker News、Reddit、GitHub Trending。"""

    def __init__(self, config_path: str | Path, lookback_hours: int = 24, timeout: float = 15.0) -> None:
        self.config_path = Path(config_path)
        self.lookback_hours = lookback_hours
        self.timeout = timeout
        self.config = self._load_config()

    def _load_config(self) -> dict[str, Any]:
        with self.config_path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def fetch_all(self) -> list[RawItem]:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=self.lookback_hours)
        items: list[RawItem] = []

        with httpx.Client(
            timeout=self.timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            items.extend(self._fetch_rss_feeds(client, cutoff))
            items.extend(self._fetch_hacker_news(client, cutoff))
            items.extend(self._fetch_reddit(client, cutoff))
            items.extend(self._fetch_github_trending(client))

        logger.info("Total fetched items across all sources: %d", len(items))
        return items

    def _fetch_rss_feeds(self, client: httpx.Client, cutoff: datetime) -> list[RawItem]:
        results: list[RawItem] = []
        feeds = self.config.get("rss_feeds", []) or []
        for feed_cfg in feeds:
            name = feed_cfg.get("name", "RSS")
            url = feed_cfg.get("url", "")
            category = feed_cfg.get("category", "media")
            weight = float(feed_cfg.get("weight", 1.0))
            if not url:
                continue
            try:
                resp = client.get(url)
                resp.raise_for_status()
                parsed = feedparser.parse(resp.content)
                count = 0
                for entry in parsed.entries[:30]:
                    pub_dt = parse_feed_time(entry)
                    if pub_dt < cutoff:
                        continue
                    title = clean_html(entry.get("title", ""), max_len=240)
                    link = (entry.get("link") or "").strip()
                    summary = clean_html(
                        entry.get("summary") or entry.get("description") or "",
                        max_len=500,
                    )
                    if not title or not link:
                        continue
                    results.append(
                        RawItem(
                            source=name,
                            category=category,
                            title=title,
                            url=link,
                            summary=summary,
                            score=0.0,
                            weight=weight,
                            published_at=pub_dt,
                        )
                    )
                    count += 1
                logger.info("RSS [%s]: fetched %d recent items", name, count)
            except Exception as exc:
                logger.warning("RSS [%s] failed: %s", name, exc)
        return results

    def _fetch_hacker_news(self, client: httpx.Client, cutoff: datetime) -> list[RawItem]:
        cfg = self.config.get("hacker_news") or {}
        if not cfg.get("enabled", False):
            return []

        min_points = int(cfg.get("min_points", 80))
        max_items = int(cfg.get("max_items", 40))
        weight = float(cfg.get("weight", 1.5))
        keywords = [str(k).lower() for k in (cfg.get("keywords") or [])]

        ts_cutoff = int(cutoff.timestamp())
        url = (
            "https://hn.algolia.com/api/v1/search_by_date"
            f"?tags=story&numericFilters=created_at_i>{ts_cutoff},points>={min_points}"
            f"&hitsPerPage={max_items}"
        )
        results: list[RawItem] = []
        try:
            resp = client.get(url)
            resp.raise_for_status()
            hits = resp.json().get("hits", [])
            for hit in hits:
                title = (hit.get("title") or "").strip()
                link = (hit.get("url") or "").strip() or (
                    f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
                )
                if not title:
                    continue
                lower_title = title.lower()
                if keywords and not any(self._match_keyword(lower_title, kw) for kw in keywords):
                    continue
                pub_dt = datetime.fromtimestamp(int(hit.get("created_at_i", 0)), tz=timezone.utc)
                points = float(hit.get("points") or 0)
                comments = int(hit.get("num_comments") or 0)
                results.append(
                    RawItem(
                        source="Hacker News",
                        category="community",
                        title=title,
                        url=link,
                        summary=f"Hacker News 热门讨论：{int(points)} points，{comments} comments。",
                        score=points,
                        comments=comments,
                        weight=weight,
                        published_at=pub_dt,
                    )
                )
            logger.info("Hacker News: fetched %d AI items", len(results))
        except Exception as exc:
            logger.warning("Hacker News fetch failed: %s", exc)
        return results

    @staticmethod
    def _match_keyword(text: str, kw: str) -> bool:
        if len(kw) <= 3:
            return re.search(rf"\b{re.escape(kw)}\b", text) is not None
        return kw in text

    def _fetch_reddit(self, client: httpx.Client, cutoff: datetime) -> list[RawItem]:
        cfg = self.config.get("reddit") or {}
        if not cfg.get("enabled", False):
            return []

        min_score = int(cfg.get("min_score", 120))
        limit = int(cfg.get("limit_per_sub", 15))
        weight = float(cfg.get("weight", 1.3))
        subreddits = cfg.get("subreddits") or []

        results: list[RawItem] = []
        for sub in subreddits:
            url = f"https://www.reddit.com/r/{sub}/top.json?t=day&limit={limit}"
            try:
                resp = client.get(url)
                resp.raise_for_status()
                children = resp.json().get("data", {}).get("children", [])
                count = 0
                for child in children:
                    post = child.get("data", {})
                    if post.get("stickied"):
                        continue
                    score = float(post.get("score") or 0)
                    if score < min_score:
                        continue
                    created_utc = float(post.get("created_utc") or 0)
                    pub_dt = datetime.fromtimestamp(created_utc, tz=timezone.utc)
                    if pub_dt < cutoff:
                        continue
                    title = clean_html(post.get("title", ""), max_len=240)
                    permalink = post.get("permalink", "")
                    ext_url = (post.get("url") or "").strip()
                    link = ext_url if ext_url and "reddit.com" not in ext_url else f"https://www.reddit.com{permalink}"
                    selftext = clean_html(post.get("selftext", ""), max_len=400)
                    comments = int(post.get("num_comments") or 0)
                    results.append(
                        RawItem(
                            source=f"Reddit r/{sub}",
                            category="community",
                            title=title,
                            url=link,
                            summary=selftext or f"Reddit r/{sub} 热帖：{int(score)} upvotes，{comments} comments。",
                            score=score,
                            comments=comments,
                            weight=weight,
                            published_at=pub_dt,
                        )
                    )
                    count += 1
                logger.info("Reddit [r/%s]: fetched %d items", sub, count)
            except Exception as exc:
                logger.warning("Reddit [r/%s] failed: %s", sub, exc)
        return results

    def _fetch_github_trending(self, client: httpx.Client) -> list[RawItem]:
        cfg = self.config.get("github_trending") or {}
        if not cfg.get("enabled", False):
            return []

        min_stars = int(cfg.get("min_stars", 150))
        max_items = int(cfg.get("max_items", 15))
        weight = float(cfg.get("weight", 1.5))
        queries = cfg.get("queries") or ["llm OR agent OR ai"]

        since_date = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
        results: list[RawItem] = []

        for q in queries:
            url = (
                "https://api.github.com/search/repositories"
                f"?q=({q})+created:>{since_date}+stars:>={min_stars}"
                f"&sort=stars&order=desc&per_page={max_items}"
            )
            try:
                resp = client.get(url, headers={"Accept": "application/vnd.github+json"})
                resp.raise_for_status()
                repos = resp.json().get("items", [])
                for repo in repos:
                    full_name = repo.get("full_name", "")
                    desc = clean_html(repo.get("description") or "", max_len=350)
                    stars = int(repo.get("stargazers_count") or 0)
                    html_url = repo.get("html_url", "")
                    created_at = repo.get("created_at")
                    pub_dt = (
                        datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                        if created_at
                        else datetime.now(timezone.utc)
                    )
                    results.append(
                        RawItem(
                            source="GitHub Trending",
                            category="opensource",
                            title=f"{full_name}: {desc}" if desc else full_name,
                            url=html_url,
                            summary=f"开源项目 {full_name}（近 7 天获 {stars} Stars）：{desc}",
                            score=float(stars),
                            weight=weight,
                            published_at=pub_dt,
                        )
                    )
                logger.info("GitHub Trending: fetched %d repos", len(repos))
            except Exception as exc:
                logger.warning("GitHub Trending fetch failed: %s", exc)
        return results
