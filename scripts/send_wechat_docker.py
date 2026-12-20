"""基于 wechat-selkies Docker 容器的微信固定群自动发送脚本。

特性：
  - 全程在 Docker 容器内部 X11 执行，绝不干扰宿主机鼠标、键盘与剪贴板。
  - 精确锁定容器内已弹出的独立群窗口（找不到直接报错中止，100% 不发错群）。
  - 支持多群发送、远端/本地最新早报拉取、当日防重复发送。

使用方式：
  # 1. 查看容器内当前已弹出的微信窗口列表
  python scripts/send_wechat_docker.py --list-windows

  # 2. 发送到指定固定群（多个用英文逗号分隔，或在 .env 配置 WECHAT_DOCKER_TARGETS）
  python scripts/send_wechat_docker.py --targets "🚀 webman技术交流#5" --force

  # 3. 仅演练不发送
  python scripts/send_wechat_docker.py --targets "🚀 webman技术交流#5" --dry-run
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

ROOT_DIR = Path(__file__).resolve().parent.parent
CN_TZ = timezone(timedelta(hours=8))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv

logger = logging.getLogger("wechat_docker")


def docker_exec(
    container: str,
    cmd: list[str],
    *,
    input_bytes: bytes | None = None,
    check: bool = True,
    discard_output: bool = False,
) -> subprocess.CompletedProcess:
    full_cmd = [
        "docker",
        "exec",
        "-i" if input_bytes is not None else "-u",
    ]
    if input_bytes is not None:
        full_cmd.extend(["-u", "abc"])
    else:
        full_cmd.append("abc")

    full_cmd.extend(
        [
            "-e",
            "DISPLAY=:1",
            "-e",
            "LANG=zh_CN.UTF-8",
            "-e",
            "LC_ALL=zh_CN.UTF-8",
            container,
            *cmd,
        ]
    )
    out_target = subprocess.DEVNULL if discard_output else subprocess.PIPE
    return subprocess.run(
        full_cmd,
        input=input_bytes,
        stdout=out_target,
        stderr=out_target,
        check=check,
    )


def list_container_windows(container: str) -> list[tuple[str, str]]:
    """列出容器内所有可见窗口的 (window_id, window_title)。"""
    res = docker_exec(container, ["xdotool", "search", "--onlyvisible", "--name", ".*"], check=False)
    if res.returncode != 0:
        return []

    wids = [line.strip() for line in res.stdout.decode("utf-8", errors="ignore").splitlines() if line.strip()]
    windows: list[tuple[str, str]] = []
    for wid in wids:
        name_res = docker_exec(container, ["xdotool", "getwindowname", wid], check=False)
        title = name_res.stdout.decode("utf-8", errors="ignore").strip()
        if title:
            windows.append((wid, title))
    return windows


def find_target_window(windows: list[tuple[str, str]], target_name: str) -> tuple[str, str] | None:
    """精确匹配目标群的独立聊天窗口（支持微信群标题带人数后缀）。"""
    wanted = target_name.strip()
    exact: list[tuple[str, str]] = []
    prefix: list[tuple[str, str]] = []
    for wid, title in windows:
        if title in ("Weixin", "微信", "WeChat", "stalonetray", "Openbox"):
            continue
        if title == wanted:
            exact.append((wid, title))
        elif title.startswith(wanted + " (") or title.startswith(wanted + "("):
            prefix.append((wid, title))

    if exact:
        return exact[0]
    if prefix:
        return prefix[0]
    return None


def _parse_window_size(container: str, wid: str) -> tuple[int, int] | None:
    """读取窗口宽高，失败时返回 None。"""
    res = docker_exec(container, ["xdotool", "getwindowgeometry", "--shell", wid], check=False)
    if res.returncode != 0:
        return None
    width = 0
    height = 0
    for line in res.stdout.decode("utf-8", errors="ignore").splitlines():
        if line.startswith("WIDTH="):
            try:
                width = int(line.split("=", 1)[1].strip())
            except ValueError:
                return None
        elif line.startswith("HEIGHT="):
            try:
                height = int(line.split("=", 1)[1].strip())
            except ValueError:
                return None
    if width > 100 and height > 100:
        return (width, height)
    return None


def send_to_container_window(container: str, wid: str, message: str) -> None:
    """将早报写入容器剪贴板并在目标群窗口内清空草稿后粘贴发送。"""
    first_line = message.splitlines()[0] if message else ""
    logger.info("准备粘贴发送消息首行: %s", first_line)

    # 显式按 UTF8_STRING 写入容器内 X11 CLIPBOARD，避免 xclip 子进程占用管道
    docker_exec(
        container,
        ["xclip", "-selection", "clipboard", "-t", "UTF8_STRING", "-in"],
        input_bytes=message.encode("utf-8"),
        check=True,
        discard_output=True,
    )
    time.sleep(0.2)

    # 回读校验，确保剪贴板未被旧内容或浏览器同步覆盖
    verify_res = docker_exec(
        container,
        ["xclip", "-selection", "clipboard", "-t", "UTF8_STRING", "-o"],
        check=True,
    )
    actual_text = verify_res.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    expected_text = message.replace("\r\n", "\n")
    if actual_text != expected_text:
        raise RuntimeError(
            f"容器剪贴板回读校验失败 (expected len={len(expected_text)}, actual len={len(actual_text)})，已中止粘贴"
        )

    # 激活目标独立群窗口
    docker_exec(container, ["xdotool", "windowactivate", "--sync", wid], check=True)
    time.sleep(0.35)

    # 点击底部输入框区域，确保键盘焦点落在输入框
    size = _parse_window_size(container, wid)
    if size is not None:
        width, height = size
        click_x = width // 2
        click_y = max(20, height - 60)
        docker_exec(
            container,
            ["xdotool", "mousemove", "--window", wid, str(click_x), str(click_y), "click", "1"],
            check=True,
        )
        time.sleep(0.2)

    # 清空输入框内可能残留的旧草稿
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+a"], check=True)
    time.sleep(0.15)
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "BackSpace"], check=True)
    time.sleep(0.15)

    # 粘贴并回车发送
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+v"], check=True)
    time.sleep(0.4)
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "Return"], check=True)
    time.sleep(0.5)


def load_latest_report(source: str, remote_url: str) -> dict:
    local_path = ROOT_DIR / "docs" / "latest.json"
    if source == "local":
        return json.loads(local_path.read_text(encoding="utf-8"))

    try:
        req = urllib.request.Request(
            remote_url,
            headers={"User-Agent": "TinywanAIDailyBot-DockerWeChat/1.0"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        logger.warning("拉取远端 %s 失败 (%s)，回退到本地 docs/latest.json", remote_url, exc)
        return json.loads(local_path.read_text(encoding="utf-8"))


def format_brief_from_json(data: dict) -> str:
    date_str = data.get("date_str", "")
    weekday_cn = data.get("weekday_cn", "")
    title = data.get("title", "AI 早报")
    items = data.get("items", [])
    site_url = data.get("site_url", "")

    parts = date_str.split("-")
    date_display = f"{int(parts[1])}月{int(parts[2])}日 {weekday_cn}" if len(parts) == 3 else date_str

    lines = [
        f"🌻 {title} | {date_display}",
        "",
        f"过去 24 小时全网 AI 资讯热度 Top {len(items)}：",
        "",
    ]
    for it in items:
        lines.append(f"{it.get('rank')}. {it.get('headline')}")

    if site_url:
        lines.extend(["", f"完整日报：{site_url}"])
    return "\n".join(lines)


def load_sent_state(state_path: Path) -> dict:
    if state_path.exists():
        try:
            return json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_sent_state(state_path: Path, state: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="wechat-selkies Docker 容器微信固定群发送脚本")
    parser.add_argument("--container", default="", help="Docker 容器名（默认读 WECHAT_DOCKER_CONTAINER 或 wechat-selkies）")
    parser.add_argument("--targets", default="", help="目标微信群名，多个用英文逗号分隔（默认读 WECHAT_DOCKER_TARGETS）")
    parser.add_argument("--source", choices=("remote", "local"), default="remote", help="早报数据来源")
    parser.add_argument("--list-windows", action="store_true", help="列出容器内当前可见的所有微信窗口")
    parser.add_argument("--dry-run", action="store_true", help="仅校验容器窗口与早报文本，不实际发送")
    parser.add_argument("--force", action="store_true", help="忽略今日已发送记录，强制重发")
    parser.add_argument("--allow-stale", action="store_true", help="允许发送非今日日期的早报")
    return parser.parse_args()


def main() -> int:
    load_dotenv(ROOT_DIR / ".env")
    log_dir = ROOT_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(log_dir / "wechat_docker.log", encoding="utf-8"),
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

    container = args.container.strip() or os.getenv("WECHAT_DOCKER_CONTAINER", "wechat-selkies").strip()
    windows = list_container_windows(container)

    if args.list_windows:
        if not windows:
            logger.warning("容器 [%s] 内未检测到可见窗口（请先确认容器已运行且微信已打开）。", container)
            return 1
        print(f"容器 [{container}] 当前可见窗口：")
        for wid, title in windows:
            print(f"  - wid={wid} | title={title}")
        return 0

    raw_targets = args.targets.strip() or os.getenv("WECHAT_DOCKER_TARGETS", "").strip()
    targets = [t.strip() for t in raw_targets.split(",") if t.strip()]
    if not targets:
        logger.error("未指定目标群名！请传 --targets \"群名\" 或在 .env 配置 WECHAT_DOCKER_TARGETS")
        return 1

    site_base = os.getenv("SITE_BASE_URL", "https://ai.tinywan.com").strip().rstrip("/")
    data = load_latest_report(args.source, f"{site_base}/latest.json")
    date_str = data.get("date_str", "")
    brief_text = format_brief_from_json(data)

    today_cn = datetime.now(CN_TZ).strftime("%Y-%m-%d")
    if date_str != today_cn and not (args.allow_stale or args.force or args.dry_run):
        logger.error(
            "远端早报日期 (%s) 不是今天 (%s)，跳过发送以避免重发旧报（强发请加 --allow-stale）",
            date_str,
            today_cn,
        )
        return 1

    resolved: list[tuple[str, str, str]] = []
    missing: list[str] = []
    for target in targets:
        hit = find_target_window(windows, target)
        if hit:
            wid, title = hit
            resolved.append((target, wid, title))
            logger.info("已锁定容器内独立群窗口 [%s]: wid=%s title=%s", target, wid, title)
        else:
            missing.append(target)

    if missing:
        if not resolved:
            logger.error(
                "容器 [%s] 内未找到以下独立群窗口: %s。请打开 http://localhost:4000 在微信中双击该群弹出独立窗口后再试。",
                container,
                ", ".join(missing),
            )
            return 1
        logger.warning(
            "容器 [%s] 内以下独立群窗口未打开，本次跳过: %s",
            container,
            ", ".join(missing),
        )

    if args.dry_run:
        logger.info("[DRY-RUN] 容器窗口校验全部通过，共 %d 个固定目标。", len(resolved))
        print("\n" + brief_text + "\n")
        return 0

    state_path = ROOT_DIR / "data" / "wechat_docker_sent.json"
    sent_state = load_sent_state(state_path)
    sent_today = set(sent_state.get(date_str, []))

    for idx, (target, wid, _title) in enumerate(resolved):
        if (not args.force) and target in sent_today:
            logger.info("跳过 [%s]（今日 %s 已发送，需重发请加 --force）", target, date_str)
            continue
        logger.info("正在容器内发送到 [%s] (%d/%d)...", target, idx + 1, len(resolved))
        send_to_container_window(container, wid, brief_text)
        sent_today.add(target)
        if idx < len(resolved) - 1:
            time.sleep(1.2)

    sent_state[date_str] = sorted(sent_today)
    save_sent_state(state_path, sent_state)
    logger.info("全部容器内固定群发送完成！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
