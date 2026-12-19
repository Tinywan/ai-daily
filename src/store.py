from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from src.models import DailyReport, RawItem

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "ref",
    "source",
    "fbclid",
    "gclid",
}


def normalize_url(url: str) -> str:
    """规范化 URL，去除常见追踪参数用于稳定去重。"""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    cleaned = parsed._replace(
        scheme=(parsed.scheme or "https").lower(),
        netloc=parsed.netloc.lower(),
        path=parsed.path.rstrip("/") or "/",
        query=urlencode(sorted(query_pairs)),
        fragment="",
    )
    return urlunparse(cleaned)


def compute_url_hash(url: str) -> str:
    normalized = normalize_url(url)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


class NewsStore:
    """SQLite 存储层：负责原始资讯去重入库与历史日报归档。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS raw_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url_hash TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    summary TEXT DEFAULT '',
                    score REAL DEFAULT 0,
                    comments INTEGER DEFAULT 0,
                    weight REAL DEFAULT 1.0,
                    published_at TEXT NOT NULL,
                    fetched_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_raw_items_published
                    ON raw_items (published_at DESC);

                CREATE TABLE IF NOT EXISTS daily_reports (
                    date_str TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def upsert_items(self, items: list[RawItem]) -> int:
        """批量写入采集结果，已存在则更新互动分（score/comments），返回新增条数。"""
        now_iso = datetime.now(timezone.utc).isoformat()
        inserted = 0
        with self._connect() as conn:
            for item in items:
                if not item.title or not item.url:
                    continue
                url_hash = item.url_hash or compute_url_hash(item.url)
                pub_iso = (
                    item.published_at.astimezone(timezone.utc).isoformat()
                    if item.published_at
                    else now_iso
                )
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO raw_items (
                        url_hash, source, category, title, url, summary,
                        score, comments, weight, published_at, fetched_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        url_hash,
                        item.source,
                        item.category,
                        item.title.strip(),
                        item.url.strip(),
                        item.summary.strip(),
                        float(item.score),
                        int(item.comments),
                        float(item.weight),
                        pub_iso,
                        now_iso,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
                else:
                    conn.execute(
                        """
                        UPDATE raw_items
                        SET score = MAX(score, ?),
                            comments = MAX(comments, ?),
                            fetched_at = ?
                        WHERE url_hash = ?
                        """,
                        (float(item.score), int(item.comments), now_iso, url_hash),
                    )
        return inserted

    def get_recent_items(self, lookback_hours: int = 24, limit: int = 180) -> list[RawItem]:
        """获取最近 N 小时内的候选资讯，按综合粗排分数排序。"""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=lookback_hours)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM raw_items
                WHERE published_at >= ?
                ORDER BY (weight * 50.0 + score + comments * 1.5) DESC, published_at DESC
                LIMIT ?
                """,
                (cutoff, limit),
            ).fetchall()

        results: list[RawItem] = []
        for row in rows:
            pub_dt = datetime.fromisoformat(row["published_at"])
            results.append(
                RawItem(
                    id=row["id"],
                    url_hash=row["url_hash"],
                    source=row["source"],
                    category=row["category"],
                    title=row["title"],
                    url=row["url"],
                    summary=row["summary"] or "",
                    score=float(row["score"] or 0),
                    comments=int(row["comments"] or 0),
                    weight=float(row["weight"] or 1.0),
                    published_at=pub_dt,
                )
            )
        return results

    def get_recent_report_headlines(self, days: int = 2, exclude_date: str = "") -> list[str]:
        """获取最近几天已经发过的日报标题，用于跨天防重复。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT date_str, report_json FROM daily_reports
                WHERE date_str != ?
                ORDER BY date_str DESC
                LIMIT ?
                """,
                (exclude_date, days),
            ).fetchall()

        headlines: list[str] = []
        for row in rows:
            try:
                data = json.loads(row["report_json"])
                for item in data.get("items", []):
                    title = str(item.get("headline", "")).strip()
                    if title:
                        headlines.append(f"[{row['date_str']}] {title}")
            except (json.JSONDecodeError, TypeError):
                continue
        return headlines

    def save_report(self, report: DailyReport) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_reports (date_str, title, report_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(date_str) DO UPDATE SET
                    title = excluded.title,
                    report_json = excluded.report_json,
                    created_at = excluded.created_at
                """,
                (
                    report.date_str,
                    report.title,
                    json.dumps(report.to_dict(), ensure_ascii=False),
                    now_iso,
                ),
            )

    def list_reports(self, limit: int = 30) -> list[dict]:
        """列出历史日报摘要，用于生成首页归档。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT date_str, title, report_json FROM daily_reports
                ORDER BY date_str DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        archives: list[dict] = []
        for row in rows:
            try:
                data = json.loads(row["report_json"])
                items = data.get("items", [])
                archives.append(
                    {
                        "date_str": row["date_str"],
                        "weekday_cn": data.get("weekday_cn", ""),
                        "title": row["title"],
                        "count": len(items),
                        "top_headline": items[0]["headline"] if items else "",
                    }
                )
            except (json.JSONDecodeError, TypeError, KeyError):
                continue
        return archives

    def prune_old_items(self, keep_days: int = 14) -> int:
        """定期清理过期原始条目，控制仓库中 SQLite 文件体积。"""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM raw_items WHERE fetched_at < ?", (cutoff,))
            return cur.rowcount
