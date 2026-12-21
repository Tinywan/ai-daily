"""本机幂等运行 AI 早报生成、钉钉推送与 GitHub Pages 更新脚本。

配合 Windows 计划任务（TinywanAIDailyGenerate，默认每天 07:45）执行，
避免依赖 GitHub Actions 免费版 schedule 定时任务丢调度。

使用方式：
  python scripts/run_daily_local.py
  python scripts/run_daily_local.py --dry-run
  python scripts/run_daily_local.py --force
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.publisher import send_dingtalk_markdown

CN_TZ = timezone(timedelta(hours=8))
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

logger = logging.getLogger("daily_local")


def notify_failure(reason: str, *, dry_run: bool = False) -> None:
    if dry_run:
        return
    now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    text = (
        f"### 🚨 AI 早报本机任务失败\n\n"
        f"- **时间**：{now_str}\n"
        f"- **原因**：{reason}\n"
        f"- **日志**：`logs/daily_local.log`"
    )
    send_dingtalk_markdown("🚨 AI 早报本机任务失败", text)


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path = ROOT_DIR,
    timeout: int = 120,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )


def get_python_exe() -> str:
    venv_python = ROOT_DIR / ".venv" / "Scripts" / "python.exe"
    if venv_python.exists():
        return str(venv_python)
    return sys.executable


def report_date_from_local() -> str:
    local_path = ROOT_DIR / "docs" / "latest.json"
    if not local_path.exists():
        return ""
    try:
        data = json.loads(local_path.read_text(encoding="utf-8"))
        return str(data.get("date_str", "")).strip()
    except Exception as exc:
        logger.warning("读取本地 docs/latest.json 失败: %s", exc)
        return ""


def report_date_from_remote(site_base: str) -> str:
    if not site_base:
        return ""
    url = f"{site_base}/latest.json"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "TinywanAIDailyBot-LocalRunner/1.0"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return str(data.get("date_str", "")).strip()
    except Exception as exc:
        logger.warning("检查远端 %s 失败: %s", url, exc)
        return ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="本机幂等生成并发布 AI 早报")
    parser.add_argument("--force", action="store_true", help="忽略今日已存在检查，强制重新生成与推送")
    parser.add_argument("--dry-run", action="store_true", help="仅生成本地日报与网页，不推送群消息且不 git push")
    return parser.parse_args()


def main() -> int:
    load_dotenv(ROOT_DIR / ".env")
    log_dir = ROOT_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(log_dir / "daily_local.log", encoding="utf-8"),
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )

    args = parse_args()
    today_cn = datetime.now(CN_TZ).strftime("%Y-%m-%d")
    site_base = os.getenv("SITE_BASE_URL", "https://ai.tinywan.com").strip().rstrip("/")
    logger.info("开始执行本机每日任务 (date=%s, force=%s, dry_run=%s)", today_cn, args.force, args.dry_run)

    # Step A: 拉取远端最新提交（失败仅告警，继续尝试生成）
    try:
        pull_res = run_cmd(["git", "pull", "--rebase", "--autostash", "origin", "main"], timeout=60)
        if pull_res.returncode != 0:
            logger.warning("git pull 失败 (code=%d): %s", pull_res.returncode, (pull_res.stdout or "").strip())
        else:
            logger.info("git pull 完成: %s", (pull_res.stdout or "").strip())
    except Exception as exc:
        logger.warning("git pull 异常，继续执行: %s", exc)

    # Step B: 幂等检查（防止与云端或其他手动执行重复推钉钉）
    if not args.force:
        local_date = report_date_from_local()
        if local_date == today_cn:
            logger.info("今日早报 (%s) 已存在，跳过重复生成与钉钉推送", today_cn)
            return 0
        remote_date = report_date_from_remote(site_base)
        if remote_date == today_cn:
            logger.info("今日早报 (%s) 已存在，跳过重复生成与钉钉推送", today_cn)
            return 0

    # Step C: 执行早报生成流水线
    cmd = [get_python_exe(), "-m", "src.main"]
    if args.dry_run:
        cmd.append("--dry-run")
    logger.info("执行命令: %s", " ".join(cmd))
    try:
        gen_res = run_cmd(cmd, timeout=300)
    except Exception as exc:
        logger.error("执行 src.main 异常: %s", exc)
        notify_failure(f"执行 src.main 异常: {exc}", dry_run=args.dry_run)
        return 1

    if gen_res.stdout:
        for line in gen_res.stdout.splitlines():
            logger.info("[src.main] %s", line)
    if gen_res.returncode != 0:
        logger.error("src.main 执行失败 (exit=%d)", gen_res.returncode)
        notify_failure(f"src.main 执行失败 (exit={gen_res.returncode})", dry_run=args.dry_run)
        return gen_res.returncode

    # Step D: 校验今日 latest.json
    generated_date = report_date_from_local()
    if generated_date != today_cn:
        logger.error("生成后 docs/latest.json 日期异常: expected=%s got=%s", today_cn, generated_date)
        notify_failure(f"生成后 latest.json 日期异常 (expected={today_cn}, got={generated_date})", dry_run=args.dry_run)
        return 1

    if args.dry_run:
        logger.info("[DRY-RUN] 早报 (%s) 生成完成，跳过 git commit/push。", today_cn)
        return 0

    # Step E: 提交并推送 docs/ 与 data/news.db
    add_res = run_cmd(["git", "add", "docs/", "data/news.db"], timeout=60)
    if add_res.returncode != 0:
        err = (add_res.stdout or "").strip()
        logger.error("git add 失败: %s", err)
        notify_failure(f"git add 失败: {err[:200]}")
        return 1

    diff_res = run_cmd(["git", "diff", "--cached", "--quiet"], timeout=30)
    if diff_res.returncode == 0:
        logger.info("无新增变更需要提交。")
        return 0

    commit_msg = f"chore(daily): update AI daily report {today_cn}"
    commit_res = run_cmd(["git", "commit", "-m", commit_msg], timeout=60)
    if commit_res.returncode != 0:
        err = (commit_res.stdout or "").strip()
        logger.error("git commit 失败: %s", err)
        notify_failure(f"git commit 失败: {err[:200]}")
        return 1
    logger.info("git commit 成功: %s", commit_msg)

    last_err = ""
    for attempt in (1, 2):
        push_res = run_cmd(["git", "push", "origin", "main"], timeout=90)
        if push_res.returncode == 0:
            logger.info("git push origin main 成功。")
            return 0
        last_err = (push_res.stdout or "").strip()
        logger.warning("git push 第 %d 次失败: %s", attempt, last_err)
        if attempt == 1:
            time.sleep(5)

    logger.error("git push origin main 连续失败。")
    notify_failure(f"git push origin main 连续失败: {last_err[:200]}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
