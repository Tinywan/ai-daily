from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.models import DailyReport, RawItem
from src.publisher import format_brief_text, render_static_site
from src.ranker import TopicRanker
from src.store import NewsStore, normalize_url
from src.writer import ReportWriter


class TestDailyPipeline(unittest.TestCase):
    def test_normalize_url_strips_tracking_params(self) -> None:
        a = normalize_url("https://Example.com/post/1/?utm_source=x&id=42&ref=hn#top")
        b = normalize_url("https://example.com/post/1?id=42")
        self.assertEqual(a, b)

    def test_store_rank_write_and_render_end_to_end(self) -> None:
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = NewsStore(tmp_path / "test.db")
            now = datetime.now(timezone.utc)

            items = [
                RawItem(
                    source="OpenAI Blog",
                    category="official",
                    title="OpenAI launches GPT-Live-1.2 with realtime video",
                    url="https://openai.com/blog/gpt-live-1-2?utm_source=rss",
                    summary="Realtime multimodal update.",
                    score=200,
                    weight=2.0,
                    published_at=now,
                ),
                RawItem(
                    source="Hacker News",
                    category="community",
                    title="OpenAI launches GPT-Live-1.2 with realtime video",
                    url="https://openai.com/blog/gpt-live-1-2",
                    summary="Duplicate URL with higher score.",
                    score=500,
                    weight=1.6,
                    published_at=now,
                ),
                RawItem(
                    source="GitHub Trending",
                    category="opensource",
                    title="tinywan/ai-agent-kit: lightweight local agent framework",
                    url="https://github.com/tinywan/ai-agent-kit",
                    summary="Open source agent framework with 800 stars.",
                    score=800,
                    weight=1.5,
                    published_at=now,
                ),
            ]

            inserted = store.upsert_items(items)
            self.assertEqual(inserted, 2)

            candidates = store.get_recent_items(lookback_hours=24, limit=20)
            self.assertEqual(len(candidates), 2)

            ranker = TopicRanker(llm=None, top_n=5)
            topics, mode = ranker.rank(candidates, use_llm=False)
            self.assertEqual(mode, "fallback")
            self.assertEqual(len(topics), 2)

            writer = ReportWriter(llm=None, enable_jina_reader=False)
            report_items = writer.write(topics, candidates, use_llm=False)
            self.assertEqual(len(report_items), 2)

            report = DailyReport(
                date_str="2026-12-19",
                weekday_cn="周六",
                title="AI 早报",
                items=report_items,
                total_fetched=3,
                total_candidates=2,
                site_url="https://tinywan.github.io/tinywan-ai-daily-bot/2026-12-19.html",
                generated_at="2026-12-19 09:30 (UTC+8)",
                mode=mode,
            )
            store.save_report(report)
            archives = store.list_reports(limit=10)
            self.assertEqual(len(archives), 1)

            brief = format_brief_text(report)
            self.assertIn("🌻 AI 早报 | 12月19日 周六", brief)
            self.assertIn("完整日报：https://tinywan.github.io/tinywan-ai-daily-bot/2026-12-19.html", brief)

            daily_html = render_static_site(
                report=report,
                archives=archives,
                templates_dir=root / "templates",
                output_dir=tmp_path / "docs",
            )
            self.assertTrue(daily_html.exists())
            self.assertTrue((tmp_path / "docs" / "index.html").exists())
            self.assertTrue((tmp_path / "docs" / "latest.json").exists())


if __name__ == "__main__":
    unittest.main()
