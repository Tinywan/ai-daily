"""基于 wechat-selkies Docker 容器的微信固定群全自动发送脚本。

特性：
  - 全程在 Docker 容器内部 X11 执行，绝不干扰宿主机鼠标、键盘与剪贴板。
  - 无需手动提前双击弹出独立群窗口：优先复用已弹出的独立窗口，否则直接操作微信主窗口 Ctrl+F 搜索。
  - 发送前强制截取顶部标题栏并执行本地 RapidOCR 强校验（严格等值匹配，杜绝发错群）。
  - 剪贴板写入显式指定 UTF8_STRING 并回读校验，发送前自动点击输入框并清空残留草稿。
  - 检测到微信掉线/扫码页或群名校验失败时，保存现场截图并发送钉钉告警（绝不乱发）。

使用方式：
  # 1. 查看容器内当前可见的微信窗口列表
  python scripts/send_wechat_docker.py --list-windows

  # 2. 仅检测容器内微信在线/登录状态
  python scripts/send_wechat_docker.py --check-only

  # 3. 发送到指定固定群（多个用英文逗号分隔，或在 .env 配置 WECHAT_DOCKER_TARGETS）
  python scripts/send_wechat_docker.py --targets "文件传输助手" --force

  # 4. 仅演练不发送
  python scripts/send_wechat_docker.py --targets "🚀 webman技术交流#1" --dry-run
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import struct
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

from src.publisher import send_dingtalk_markdown

logger = logging.getLogger("wechat_docker")

_OCR_ENGINE = None
_MEMBER_COUNT_RE = re.compile(r"[\(\（]\s*\d+\s*[\)\）]\s*$")
_NORMALIZE_KEEP_RE = re.compile(r"[^0-9a-zA-Z\u4e00-\u9fff#]+")
_MAIN_WINDOW_TITLES = ("微信", "WeChat", "Weixin")
_LOGIN_KEYWORDS = ("扫一扫", "二维码", "登录微信", "手机上确认")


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
    if width > 0 and height > 0:
        return (width, height)
    return None


def _get_display_size(container: str) -> tuple[int, int]:
    """读取容器 X11 屏幕分辨率，失败时返回保守默认值 (1280, 800)。"""
    res = docker_exec(container, ["xdotool", "getdisplaygeometry"], check=False)
    if res.returncode == 0:
        parts = res.stdout.decode("utf-8", errors="ignore").strip().split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return (int(parts[0]), int(parts[1]))
    return (1280, 800)


def find_target_window(windows: list[tuple[str, str]], target_name: str) -> tuple[str, str] | None:
    """精确匹配已弹出的独立群聊天窗口（支持微信群标题带人数后缀）。"""
    wanted = target_name.strip()
    exact: list[tuple[str, str]] = []
    prefix: list[tuple[str, str]] = []
    for wid, title in windows:
        if title in (*_MAIN_WINDOW_TITLES, "stalonetray", "Openbox"):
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


def find_main_wechat_window(container: str, windows: list[tuple[str, str]]) -> tuple[str, str, int, int] | None:
    """定位微信主窗口（多窗口时优先取面积最大的可见窗口）。"""
    candidates: list[tuple[int, str, str, int, int]] = []
    for wid, title in windows:
        if title not in _MAIN_WINDOW_TITLES:
            continue
        size = _parse_window_size(container, wid)
        if size is None:
            continue
        w, h = size
        candidates.append((w * h, wid, title, w, h))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, wid, title, w, h = candidates[0]
    return (wid, title, w, h)


def parse_xwd_to_image(raw: bytes):
    """解析标准 XWD v7 ZPixmap 二进制数据为 PIL RGB Image。"""
    from PIL import Image

    if len(raw) < 100:
        raise ValueError(f"XWD data too short: {len(raw)} bytes")

    hdr = struct.unpack(">25I", raw[:100])
    header_size = hdr[0]
    file_version = hdr[1]
    pixmap_format = hdr[2]
    width = hdr[4]
    height = hdr[5]
    byte_order = hdr[7]
    bits_per_pixel = hdr[11]
    bytes_per_line = hdr[12]
    ncolors = hdr[19]

    if file_version != 7:
        raise ValueError(f"Unsupported XWD version: {file_version}")
    if pixmap_format != 2:
        raise ValueError(f"Unsupported XWD pixmap format: {pixmap_format} (expected ZPixmap=2)")
    if bits_per_pixel not in (24, 32):
        raise ValueError(f"Unsupported XWD bits_per_pixel: {bits_per_pixel}")
    if width <= 0 or height <= 0 or bytes_per_line <= 0:
        raise ValueError(f"Invalid XWD dimensions: {width}x{height}, bpl={bytes_per_line}")

    offset = header_size + ncolors * 12
    expected_len = height * bytes_per_line
    pixel_bytes = raw[offset : offset + expected_len]
    if len(pixel_bytes) < expected_len:
        raise ValueError(f"Truncated XWD pixel data: got {len(pixel_bytes)}, expected {expected_len}")

    if bits_per_pixel == 32:
        raw_mode = "BGRX" if byte_order == 0 else "XRGB"
    else:
        raw_mode = "BGR" if byte_order == 0 else "RGB"

    return Image.frombuffer("RGB", (width, height), pixel_bytes, "raw", raw_mode, bytes_per_line, 1).copy()


def capture_window_image(container: str, wid: str):
    """通过容器内 xwd 抓取指定窗口截图并返回 PIL Image。"""
    res = docker_exec(container, ["xwd", "-id", wid, "-silent"], check=True)
    return parse_xwd_to_image(res.stdout)


def get_ocr_engine():
    """延迟初始化本地 RapidOCR v3 引擎单例。"""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr import RapidOCR

        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def ocr_image_items(img) -> list[tuple[str, tuple[int, int]]]:
    """对 PIL Image 执行本地 OCR，返回 [(文本, (中心x, 中心y)), ...]。"""
    import numpy as np

    engine = get_ocr_engine()
    out = engine(np.array(img))
    items: list[tuple[str, tuple[int, int]]] = []
    if hasattr(out, "boxes") and hasattr(out, "txts") and out.boxes is not None and out.txts:
        for box, txt in zip(out.boxes, out.txts):
            label = str(txt).strip()
            if not label:
                continue
            cx = int(sum(float(p[0]) for p in box) / len(box))
            cy = int(sum(float(p[1]) for p in box) / len(box))
            items.append((label, (cx, cy)))
    elif isinstance(out, tuple) and out[0]:
        for entry in out[0]:
            if len(entry) >= 2:
                box, label = entry[0], str(entry[1]).strip()
                if not label:
                    continue
                cx = int(sum(float(p[0]) for p in box) / len(box))
                cy = int(sum(float(p[1]) for p in box) / len(box))
                items.append((label, (cx, cy)))
    return items


def ocr_image_text(img) -> str:
    """对 PIL Image 执行本地 OCR，按行返回识别文本。"""
    import numpy as np

    engine = get_ocr_engine()
    out = engine(np.array(img))
    if hasattr(out, "txts"):
        lines = [str(t).strip() for t in (out.txts or []) if str(t).strip()]
    elif isinstance(out, tuple) and out[0]:
        lines = [str(item[1]).strip() for item in out[0] if len(item) >= 2 and str(item[1]).strip()]
    else:
        lines = []
    return "\n".join(lines)


def is_login_screen(width: int, height: int, ocr_text: str) -> tuple[bool, str]:
    """根据窗口尺寸与 OCR 文本判断微信是否停留在登录/扫码界面。"""
    if width < 500 or height < 450:
        return True, f"窗口尺寸过小 ({width}x{height})，疑似登录弹窗"
    text = ocr_text or ""
    for kw in _LOGIN_KEYWORDS:
        if kw in text:
            return True, f"检测到登录页关键词: {kw}"
    if "登录" in text and "切换账号" in text:
        return True, "检测到登录页关键词: 登录 + 切换账号"
    return False, ""


def normalize_chat_title(text: str) -> str:
    """移除群人数后缀与装饰符号，仅保留字母、数字、中文与 '#'（小写）。"""
    cleaned = _MEMBER_COUNT_RE.sub("", (text or "").strip())
    return _NORMALIZE_KEEP_RE.sub("", cleaned).lower()


def strip_search_query(target: str) -> str:
    """剥离首尾 emoji/符号，作为微信搜索框的纯文本备选查询词。"""
    text = (target or "").strip()
    return re.sub(r"^[^0-9a-zA-Z\u4e00-\u9fff\[【]+", "", text).strip()


def match_chat_title(ocr_text: str, target_name: str) -> bool:
    """严格等值校验 OCR 识别的聊天标题栏是否匹配目标群名。"""
    target_norm = normalize_chat_title(target_name)
    if not target_norm:
        return False

    raw_text = (ocr_text or "").strip()
    if not raw_text:
        return False

    for line in raw_text.splitlines():
        if normalize_chat_title(line) == target_norm:
            return True

    joined = " ".join(line.strip() for line in raw_text.splitlines() if line.strip())
    return normalize_chat_title(joined) == target_norm


def set_clipboard_verified(container: str, text: str) -> None:
    """显式按 UTF8_STRING 写入容器剪贴板并回读校验，防止串入旧内容。"""
    docker_exec(
        container,
        ["xclip", "-selection", "clipboard", "-t", "UTF8_STRING", "-in"],
        input_bytes=text.encode("utf-8"),
        check=True,
        discard_output=True,
    )
    time.sleep(0.15)

    verify_res = docker_exec(
        container,
        ["xclip", "-selection", "clipboard", "-t", "UTF8_STRING", "-o"],
        check=True,
    )
    actual_text = verify_res.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    expected_text = text.replace("\r\n", "\n")
    if actual_text != expected_text:
        raise RuntimeError(
            f"容器剪贴板回读校验失败 (expected len={len(expected_text)}, actual len={len(actual_text)})，已中止粘贴"
        )


def _clear_and_paste_send(container: str, wid: str, click_x: int, click_y: int, message: str) -> None:
    first_line = message.splitlines()[0] if message else ""
    logger.info("准备粘贴发送消息首行: %s", first_line)

    # 聚焦输入框并清空残留草稿
    docker_exec(
        container,
        ["xdotool", "mousemove", "--window", wid, str(click_x), str(click_y), "click", "1"],
        check=True,
    )
    time.sleep(0.2)
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+a"], check=True)
    time.sleep(0.15)
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "BackSpace"], check=True)
    time.sleep(0.15)

    # 写入并校验剪贴板后再粘贴发送
    set_clipboard_verified(container, message)
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+v"], check=True)
    time.sleep(0.4)
    docker_exec(container, ["xdotool", "key", "--clearmodifiers", "Return"], check=True)
    time.sleep(0.5)


def send_to_container_window(container: str, wid: str, message: str) -> None:
    """在已弹出的独立群窗口内清空草稿并校验剪贴板后粘贴发送。"""
    docker_exec(container, ["xdotool", "windowactivate", "--sync", wid], check=True)
    time.sleep(0.35)

    size = _parse_window_size(container, wid)
    if size is not None and size[0] > 100 and size[1] > 100:
        click_x = size[0] // 2
        click_y = max(20, size[1] - 60)
        _clear_and_paste_send(container, wid, click_x, click_y, message)
    else:
        first_line = message.splitlines()[0] if message else ""
        logger.info("准备粘贴发送消息首行: %s", first_line)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+a"], check=True)
        time.sleep(0.15)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "BackSpace"], check=True)
        time.sleep(0.15)
        set_clipboard_verified(container, message)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+v"], check=True)
        time.sleep(0.4)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "Return"], check=True)
        time.sleep(0.5)


def normalize_main_window(container: str, wid: str) -> tuple[int, int]:
    """将微信主窗口固定为标准尺寸与位置，便于稳定裁切标题栏与点击输入框。"""
    disp_w, disp_h = _get_display_size(container)
    target_w = min(1040, max(800, disp_w - 80))
    target_h = min(720, max(600, disp_h - 80))

    docker_exec(container, ["xdotool", "windowmove", wid, "40", "40"], check=False)
    docker_exec(container, ["xdotool", "windowsize", wid, str(target_w), str(target_h)], check=False)
    docker_exec(container, ["xdotool", "windowactivate", "--sync", wid], check=True)
    time.sleep(0.35)

    actual = _parse_window_size(container, wid)
    return actual if actual is not None else (target_w, target_h)


def send_via_main_window(
    container: str,
    wid: str,
    target: str,
    message: str,
    log_dir: Path,
) -> tuple[bool, str]:
    """通过微信主窗口 Ctrl+F 搜索 + 顶部标题栏 OCR 强校验后发送消息。"""
    queries = [target]
    stripped = strip_search_query(target)
    if stripped and stripped != target:
        queries.append(stripped)

    last_ocr = ""
    last_img = None
    last_header = None
    width, height = _parse_window_size(container, wid) or (1040, 720)

    for attempt_idx, query in enumerate(queries, start=1):
        logger.info("主窗口搜索 [%s] (第 %d/%d 次，查询词=%r)...", target, attempt_idx, len(queries), query)
        docker_exec(container, ["xdotool", "windowactivate", "--sync", wid], check=True)
        time.sleep(0.2)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "Escape"], check=True)
        time.sleep(0.15)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "Escape"], check=True)
        time.sleep(0.15)

        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+f"], check=True)
        time.sleep(0.3)
        set_clipboard_verified(container, query)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+a"], check=True)
        time.sleep(0.1)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "BackSpace"], check=True)
        time.sleep(0.1)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "ctrl+v"], check=True)
        time.sleep(0.9)
        docker_exec(container, ["xdotool", "key", "--clearmodifiers", "Return"], check=True)
        time.sleep(0.7)

        full_img = capture_window_image(container, wid)
        width, height = full_img.size
        crop_box = (int(width * 0.28), 0, int(width * 0.92), int(height * 0.12))
        header_img = full_img.crop(crop_box)
        header_text = ocr_image_text(header_img)
        last_ocr = header_text
        last_img = full_img
        last_header = header_img

        logger.info("标题栏 OCR 识别结果: %r", header_text.replace("\n", " | "))
        if match_chat_title(header_text, target):
            logger.info("标题栏 OCR 校验通过: [%s]", target)
            click_x = int(width * 0.65)
            click_y = max(40, height - 70)
            _clear_and_paste_send(container, wid, click_x, click_y, message)
            return True, header_text

    ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
    shot_path = log_dir / f"wechat_mismatch_{ts}.png"
    header_path = log_dir / f"wechat_mismatch_{ts}_header.png"
    if last_img is not None:
        last_img.save(shot_path)
    if last_header is not None:
        last_header.save(header_path)
    detail = f"OCR={last_ocr.replace(chr(10), ' | ')!r}, 截图={shot_path.name}"
    logger.error("标题栏 OCR 校验失败，已中止发送到 [%s]：%s", target, detail)
    return False, detail


def check_main_wechat_login(
    container: str,
    windows: list[tuple[str, str]],
    log_dir: Path,
) -> tuple[bool, str, str, Path | None]:
    """检查容器内微信主窗口在线状态。返回 (is_online, wid, detail, screenshot_path)。"""
    main_win = find_main_wechat_window(container, windows)
    if main_win is None:
        return False, "", f"容器 [{container}] 内未找到微信主窗口", None

    wid, title, width, height = main_win
    try:
        img = capture_window_image(container, wid)
        ocr_text = ocr_image_text(img)
    except Exception as exc:
        logger.warning("微信主窗口截图/OCR 异常 (%s)，仅依据窗口尺寸判断", exc)
        img = None
        ocr_text = ""

    logged_out, reason = is_login_screen(width, height, ocr_text)
    if logged_out:
        shot_path = None
        if img is not None:
            ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
            shot_path = log_dir / f"wechat_login_needed_{ts}.png"
            img.save(shot_path)
        detail = f"{reason} (window={title}, wid={wid})"
        if shot_path is not None:
            detail += f", 截图={shot_path}"
        return False, wid, detail, shot_path

    return True, wid, f"微信主窗口在线 (wid={wid}, size={width}x{height})", None


def notify_wechat_alert(title: str, lines: list[str], *, enabled: bool = True) -> None:
    if not enabled:
        return
    now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    body = "\n".join([f"### {title}", "", f"- **时间**：{now_str}", *lines])
    send_dingtalk_markdown(title, body)


def load_latest_report(source: str, remote_url: str) -> dict:
    local_path = ROOT_DIR / "docs" / "latest.json"
    if source == "local":
        return json.loads(local_path.read_text(encoding="utf-8"))

    try:
        req = urllib.request.Request(
            remote_url,
            headers={"User-Agent": "TinywanAIDailyBot-DockerWeChat/2.0"},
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
    parser = argparse.ArgumentParser(description="wechat-selkies Docker 容器微信固定群全自动发送脚本")
    parser.add_argument("--container", default="", help="Docker 容器名（默认读 WECHAT_DOCKER_CONTAINER 或 wechat-selkies）")
    parser.add_argument("--targets", default="", help="目标微信群名，多个用英文逗号分隔（默认读 WECHAT_DOCKER_TARGETS）")
    parser.add_argument("--source", choices=("remote", "local"), default="remote", help="早报数据来源")
    parser.add_argument("--list-windows", action="store_true", help="列出容器内当前可见的所有微信窗口")
    parser.add_argument("--check-only", action="store_true", help="仅检测容器内微信是否在线（掉线则返回非 0）")
    parser.add_argument("--dry-run", action="store_true", help="仅校验窗口与早报文本，不实际发送")
    parser.add_argument("--force", action="store_true", help="忽略今日已发送记录，强制重发")
    parser.add_argument("--allow-stale", action="store_true", help="允许发送非今日日期的早报")
    parser.add_argument("--no-alert", action="store_true", help="禁用失败/掉线钉钉告警")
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
    alerts_enabled = not args.no_alert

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

    if args.check_only:
        online, _wid, detail, _shot = check_main_wechat_login(container, windows, log_dir)
        if online:
            logger.info("[CHECK] %s", detail)
            return 0
        logger.error("[CHECK] 微信未在线: %s", detail)
        notify_wechat_alert(
            "🚨 容器微信需要重新登录",
            [
                f"- **容器**：`{container}`",
                f"- **原因**：{detail}",
                "- **处理**：打开 `http://localhost:4000` 扫码确认登录即可（无需再弹独立群窗口）。",
            ],
            enabled=alerts_enabled,
        )
        return 1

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
        msg = f"远端早报日期 ({date_str}) 不是今天 ({today_cn})，跳过发送以避免重发旧报"
        logger.error("%s（强发请加 --allow-stale）", msg)
        notify_wechat_alert(
            "🚨 微信早报跳过发送（日期非今日）",
            [f"- **原因**：{msg}"],
            enabled=alerts_enabled,
        )
        return 1

    state_path = ROOT_DIR / "data" / "wechat_docker_sent.json"
    sent_state = load_sent_state(state_path)
    sent_today = set(sent_state.get(date_str, []))

    pending_targets: list[str] = []
    for target in targets:
        if (not args.force) and (not args.dry_run) and target in sent_today:
            logger.info("跳过 [%s]（今日 %s 已发送，需重发请加 --force）", target, date_str)
            continue
        pending_targets.append(target)

    if not pending_targets:
        logger.info("所有目标今日 (%s) 均已发送，无需重复操作。", date_str)
        return 0

    popout_map: dict[str, tuple[str, str]] = {}
    need_main: list[str] = []
    for target in pending_targets:
        hit = find_target_window(windows, target)
        if hit:
            popout_map[target] = hit
            logger.info("命中已弹出独立群窗口 [%s]: wid=%s title=%s", target, hit[0], hit[1])
        else:
            need_main.append(target)

    main_wid = ""
    if need_main:
        online, main_wid, detail, _shot = check_main_wechat_login(container, windows, log_dir)
        if not online:
            logger.error("微信主窗口不可用或未登录: %s", detail)
            if not args.dry_run:
                notify_wechat_alert(
                    "🚨 容器微信掉线，今日群早报未发送",
                    [
                        f"- **待发群**：{', '.join(need_main)}",
                        f"- **原因**：{detail}",
                        "- **处理**：打开 `http://localhost:4000` 扫码登录（无需弹出独立群窗口）。",
                    ],
                    enabled=alerts_enabled,
                )
            return 1
        logger.info("已就绪，将通过微信主窗口搜索+OCR 校验发送到: %s", ", ".join(need_main))

    if args.dry_run:
        logger.info(
            "[DRY-RUN] 校验通过：独立窗口 %d 个，主窗口 OCR 模式 %d 个。",
            len(popout_map),
            len(need_main),
        )
        print("\n" + brief_text + "\n")
        return 0

    if main_wid and need_main:
        norm_w, norm_h = normalize_main_window(container, main_wid)
        logger.info("已固定微信主窗口尺寸: %dx%d (wid=%s)", norm_w, norm_h, main_wid)

    failures: list[str] = []
    for idx, target in enumerate(pending_targets):
        logger.info("正在容器内发送到 [%s] (%d/%d)...", target, idx + 1, len(pending_targets))
        try:
            if target in popout_map:
                send_to_container_window(container, popout_map[target][0], brief_text)
            else:
                ok, reason = send_via_main_window(container, main_wid, target, brief_text, log_dir)
                if not ok:
                    failures.append(f"`{target}`：{reason}")
                    continue
            sent_today.add(target)
            sent_state[date_str] = sorted(sent_today)
            save_sent_state(state_path, sent_state)
        except Exception as exc:
            logger.exception("发送到 [%s] 异常: %s", target, exc)
            failures.append(f"`{target}`：{type(exc).__name__}: {exc}")

        if idx < len(pending_targets) - 1:
            time.sleep(1.2)

    if failures:
        logger.error("部分或全部目标发送失败 (%d/%d)", len(failures), len(pending_targets))
        notify_wechat_alert(
            "🚨 容器微信群早报发送异常",
            [
                f"- **失败数量**：{len(failures)}/{len(pending_targets)}",
                *[f"- {item}" for item in failures],
                "- **日志**：`logs/wechat_docker.log`",
            ],
            enabled=alerts_enabled,
        )
        return 1

    logger.info("全部容器内固定群发送完成！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
