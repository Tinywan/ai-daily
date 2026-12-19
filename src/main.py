from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

from src.fetcher import MultiSourceFetcher
from src.llm_client import LLMClient
from src.models import DailyReport
from src.publisher import MultiChannelPublisher, format_brief_text, render_static_site
from src.ranker import TopicRanker
from src.store import NewsStore
from src.writer import ReportWriter

ROOT_DIR = Path(__file__).resolve().parent.parent
CN_TZ = timezone(timedelta(hours=8))
WEEKDAYS_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    if not verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Tinywan AI Daily Bot - 全网 AI 资讯早报自动化流水线")
    parser.add_argument("--dry-run", action="store_true", help="仅生成本地日报与网页，不推送到外部群机器人")
    parser.add_argument("--no-llm", action="store_true", help="跳过大模型调用，使用规则排序（用于零成本调试）")
    parser.add_argument("--skip-fetch", action="store_true", help="跳过网络抓取，直接使用 SQLite 已有数据生成")
    parser.add_argument("--top-n", type=int, default=None, help="选出的头条条数（默认读取 TOP_N 或 10）")
    parser.add_argument("--lookback-hours", type=int, default=None, help="回溯小时数（默认读取 LOOKBACK_HOURS 或 24）")
    parser.add_argument("--verbose", action="store_true", help="输出调试日志")
    return parser.parse_args()


def run() -> int:
    load_dotenv(ROOT_DIR / ".env")
    args = parse_args()
    setup_logging(args.verbose)
    logger = logging.getLogger("main")

    now_cn = datetime.now(CN_TZ)
    date_str = now_cn.strftime("%Y-%m-%d")
    weekday_cn = WEEKDAYS_CN[now_cn.weekday()]

    report_title = os.getenv("REPORT_TITLE", "AI 早报").strip()
    top_n = args.top_n or int(os.getenv("TOP_N", "10"))
    lookback_hours = args.lookback_hours or int(os.getenv("LOOKBACK_HOURS", "24"))
    site_base_url = os.getenv("SITE_BASE_URL", "").strip().rstrip("/")
    enable_jina = os.getenv("ENABLE_JINA_READER", "true").strip().lower() in ("1", "true", "yes")

    store = NewsStore(ROOT_DIR / "data" / "news.db")
    total_fetched = 0

    if not args.skip_fetch:
        fetcher = MultiSourceFetcher(
            config_path=ROOT_DIR / "config" / "sources.yaml",
            lookback_hours=lookback_hours,
        )
        fetched_items = fetcher.fetch_all()
        total_fetched = len(fetched_items)
        inserted = store.upsert_items(fetched_items)
        logger.info("Stored %d new items (total fetched: %d)", inserted, total_fetched)

    candidates = store.get_recent_items(lookback_hours=lookback_hours, limit=180)
    if not candidates:
        logger.warning("No candidate items found in the last %d hours. Exiting.", lookback_hours)
        return 1

    recent_headlines = store.get_recent_report_headlines(days=2, exclude_date=date_str)

    llm = LLMClient(
        api_base=os.getenv("LLM_API_BASE", "https://api.deepseek.com/v1"),
        api_key=os.getenv("LLM_API_KEY", ""),
        model=os.getenv("LLM_MODEL", "deepseek-chat"),
    )
    use_llm = (not args.no_llm) and llm.enabled
    if not use_llm:
        logger.info("Running in fallback mode (no LLM call).")

    ranker = TopicRanker(llm=llm, top_n=top_n)
    topics, mode = ranker.rank(candidates, recent_headlines=recent_headlines, use_llm=use_llm)

    writer = ReportWriter(llm=llm, enable_jina_reader=enable_jina)
    report_items = writer.write(topics, candidates, use_llm=(use_llm and mode == "llm"))

    site_url = f"{site_base_url}/{date_str}.html" if site_base_url else ""
    report = DailyReport(
        date_str=date_str,
        weekday_cn=weekday_cn,
        title=report_title,
        items=report_items,
        total_fetched=total_fetched,
        total_candidates=len(candidates),
        site_url=site_url,
        generated_at=now_cn.strftime("%Y-%m-%d %H:%M (UTC+8)"),
        mode=mode,
    )

    store.save_report(report)
    store.prune_old_items(keep_days=14)

    archives = store.list_reports(limit=60)
    render_static_site(
        report=report,
        archives=archives,
        templates_dir=ROOT_DIR / "templates",
        output_dir=ROOT_DIR / "docs",
    )

    brief_text = format_brief_text(report)
    print("\n" + "=" * 60)
    print(brief_text)
    print("=" * 60 + "\n")

    if not args.dry_run:
        publisher = MultiChannelPublisher()
        channels = publisher.push_all(report, brief_text)
        logger.info("Push completed. Channels: %s", channels or "none")
    else:
        logger.info("Dry-run mode enabled; skipped external push.")

    return 0


if __name__ == "__main__":
    sys.exit(run())
