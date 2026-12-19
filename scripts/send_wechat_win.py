"""Windows 原生微信定时发群脚本（零额外依赖，基于 Win32 API 模拟粘贴发送）。

使用方式：
  # 1. 先测试发送到「文件传输助手」
  python scripts/send_wechat_win.py --targets "文件传输助手" --force

  # 2. 群发到多个微信群（英文逗号分隔，或在 .env 配置 WECHAT_WIN_TARGETS）
  python scripts/send_wechat_win.py --targets "AI交流群,技术研发群"

  # 3. 仅演练不发送
  python scripts/send_wechat_win.py --targets "文件传输助手" --dry-run
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import logging
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv

logger = logging.getLogger("wechat_win")

# Win32 constants
SW_RESTORE = 9
SW_SHOW = 5
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
KEYEVENTF_KEYUP = 0x0002

VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_A = 0x41
VK_F = 0x46
VK_V = 0x56

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 64-bit safe argtypes/restypes for clipboard & window APIs
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL


def set_clipboard_text(text: str) -> None:
    """将 Unicode 文本写入 Windows 剪贴板。"""
    encoded = text.encode("utf-16-le") + b"\x00\x00"
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("无法打开 Windows 剪贴板，可能正被其他程序占用。")

    try:
        user32.EmptyClipboard()
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not h_mem:
            raise RuntimeError("GlobalAlloc 失败")
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            raise RuntimeError("GlobalLock 失败")
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            raise RuntimeError("SetClipboardData 失败")
    finally:
        user32.CloseClipboard()


def press_key(vk: int, hold: float = 0.03) -> None:
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(hold)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def press_combo(modifier_vk: int, key_vk: int, hold: float = 0.04) -> None:
    user32.keybd_event(modifier_vk, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(key_vk, 0, 0, 0)
    time.sleep(hold)
    user32.keybd_event(key_vk, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.02)
    user32.keybd_event(modifier_vk, 0, KEYEVENTF_KEYUP, 0)


def find_wechat_hwnd() -> tuple[int, str, str] | None:
    """查找本地运行中的 Windows 微信主窗口（兼容微信 3.x 与 4.x）。"""
    matches: list[tuple[int, int, str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd: int, _lparam: int) -> bool:
        title_buf = ctypes.create_unicode_buffer(256)
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        title = title_buf.value.strip()
        cls = class_buf.value.strip()

        # 微信 3.x 主窗口类名
        if cls == "WeChatMainWndForPC":
            matches.append((1, hwnd, cls, title))
        # 微信 4.x (Qt) 主窗口：标题通常为「微信」或「WeChat」/「Weixin」
        elif title in ("微信", "WeChat", "Weixin") and cls.startswith(("Qt", "WeChat", "mmui")):
            matches.append((2, hwnd, cls, title))
        return True

    user32.EnumWindows(enum_cb, 0)
    if not matches:
        return None
    matches.sort(key=lambda x: x[0])
    _, hwnd, cls, title = matches[0]
    return hwnd, cls, title


def activate_window(hwnd: int) -> None:
    """唤醒并将微信窗口置顶获取输入焦点。"""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)

    # 借用前景线程输入队列绕过 Windows SetForegroundWindow 焦点保护
    fg_hwnd = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    cur_tid = kernel32.GetCurrentThreadId()
    if fg_tid and fg_tid != cur_tid:
        user32.AttachThreadInput(fg_tid, cur_tid, True)
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, False)
    time.sleep(0.4)


def load_latest_report(source: str, remote_url: str) -> dict:
    """加载最新一期早报 JSON（优先远端 latest.json，失败或指定 local 时读本地）。"""
    local_path = ROOT_DIR / "docs" / "latest.json"
    if source == "local":
        return json.loads(local_path.read_text(encoding="utf-8"))

    try:
        req = urllib.request.Request(
            remote_url,
            headers={"User-Agent": "TinywanAIDailyBot-WinWeChat/1.0"},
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


def find_chat_window(target_name: str) -> tuple[int, str, str] | None:
    """精确查找已弹出的微信独立聊天窗口（窗口标题精确等于目标群名，或为「目标群名 (人数)」）。"""
    matches: list[tuple[int, int, str, str]] = []
    wanted = target_name.strip()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        title_buf = ctypes.create_unicode_buffer(256)
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        title = title_buf.value.strip()
        cls = class_buf.value.strip()

        if not cls.startswith(("Qt", "WeChat", "ChatWnd", "mmui")):
            return True

        if title == wanted:
            matches.append((1, hwnd, cls, title))
        elif title.startswith(wanted + " (") or title.startswith(wanted + "("):
            matches.append((2, hwnd, cls, title))
        return True

    user32.EnumWindows(enum_cb, 0)
    if not matches:
        return None
    matches.sort(key=lambda x: x[0])
    _, hwnd, cls, title = matches[0]
    return hwnd, cls, title


def send_to_chat_window(hwnd: int, message: str) -> None:
    """直接向已锁定的独立聊天窗口粘贴并发送消息（不做搜索，100% 不串群）。"""
    activate_window(hwnd)
    set_clipboard_text(message)
    time.sleep(0.15)
    press_combo(VK_CONTROL, VK_V)
    time.sleep(0.35)
    press_key(VK_RETURN)
    time.sleep(0.4)


def send_to_target(hwnd: int, target_name: str, message: str) -> None:
    """在微信窗口中搜索目标群/联系人并发送消息。"""
    activate_window(hwnd)
    press_key(VK_ESCAPE)
    time.sleep(0.15)

    # Ctrl+F 聚焦微信顶部搜索框
    press_combo(VK_CONTROL, VK_F)
    time.sleep(0.35)
    press_combo(VK_CONTROL, VK_A)
    time.sleep(0.1)

    set_clipboard_text(target_name)
    time.sleep(0.1)
    press_combo(VK_CONTROL, VK_V)
    time.sleep(0.9)

    # 回车进入第一个搜索结果
    press_key(VK_RETURN)
    time.sleep(0.6)

    # 粘贴早报内容并发送
    set_clipboard_text(message)
    time.sleep(0.15)
    press_combo(VK_CONTROL, VK_V)
    time.sleep(0.4)
    press_key(VK_RETURN)
    time.sleep(0.5)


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
    parser = argparse.ArgumentParser(description="Windows 原生微信自动发早报脚本")
    parser.add_argument(
        "--targets",
        type=str,
        default="",
        help="目标微信群或联系人名称，多个用英文逗号分隔（默认读 .env 的 WECHAT_WIN_TARGETS）",
    )
    parser.add_argument(
        "--source",
        choices=("remote", "local"),
        default="remote",
        help="早报数据来源：remote（默认，从 SITE_BASE_URL/latest.json 拉取）或 local",
    )
    parser.add_argument(
        "--mode",
        choices=("window", "search"),
        default="window",
        help="发送模式：window（默认，精确匹配已弹出的独立群窗口，100%%防发错群）或 search",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅检查微信窗口与早报文本，不实际发送")
    parser.add_argument("--force", action="store_true", help="忽略今日已发送记录，强制重发")
    return parser.parse_args()


def main() -> int:
    load_dotenv(ROOT_DIR / ".env")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    args = parse_args()

    raw_targets = args.targets.strip() or os.getenv("WECHAT_WIN_TARGETS", "").strip()
    targets = [t.strip() for t in raw_targets.split(",") if t.strip()]
    if not targets:
        logger.error("未指定发送目标！请传 --targets \"文件传输助手\" 或在 .env 中设置 WECHAT_WIN_TARGETS")
        return 1

    site_base = os.getenv("SITE_BASE_URL", "https://github.tinywan.com/ai-daily").strip().rstrip("/")
    remote_url = f"{site_base}/latest.json"
    data = load_latest_report(args.source, remote_url)
    date_str = data.get("date_str", "")
    brief_text = format_brief_from_json(data)

    state_path = ROOT_DIR / "data" / "wechat_win_sent.json"
    sent_state = load_sent_state(state_path)
    sent_today = set(sent_state.get(date_str, []))

    if args.mode == "window":
        resolved: list[tuple[str, int, str, str]] = []
        missing: list[str] = []
        for target in targets:
            info = find_chat_window(target)
            if info:
                hwnd, cls, title = info
                resolved.append((target, hwnd, cls, title))
                logger.info("已精确锁定独立群窗口 [%s]: hwnd=%s class=%s title=%s", target, hwnd, cls, title)
            else:
                missing.append(target)

        if missing:
            logger.error(
                "未找到以下群的独立聊天窗口: %s。请先在 PC 微信中双击该群弹出独立窗口后再运行（可最小化到任务栏）。",
                ", ".join(missing),
            )
            return 1

        if args.dry_run:
            logger.info("[DRY-RUN] 独立窗口模式校验全部通过，共 %d 个固定目标。", len(resolved))
            print("\n" + brief_text + "\n")
            return 0

        for idx, (target, hwnd, _cls, _title) in enumerate(resolved):
            if (not args.force) and target in sent_today:
                logger.info("跳过 [%s]（今日 %s 已发送，需重发请加 --force）", target, date_str)
                continue
            logger.info("正在精准发送到固定窗口 [%s] (%d/%d)...", target, idx + 1, len(resolved))
            send_to_chat_window(hwnd, brief_text)
            sent_today.add(target)
            if idx < len(resolved) - 1:
                time.sleep(1.0)

        sent_state[date_str] = sorted(sent_today)
        save_sent_state(state_path, sent_state)
        logger.info("全部固定群发送完成！")
        return 0

    hwnd_info = find_wechat_hwnd()
    if not hwnd_info:
        logger.error("未检测到正在运行的 Windows 微信主窗口！请先登录打开 PC 微信。")
        return 1

    hwnd, cls, title = hwnd_info
    logger.info("已定位 Windows 微信窗口: hwnd=%s class=%s title=%s", hwnd, cls, title)

    if args.dry_run:
        logger.info("[DRY-RUN] 目标列表: %s", targets)
        print("\n" + brief_text + "\n")
        return 0

    for idx, target in enumerate(targets):
        if (not args.force) and target in sent_today:
            logger.info("跳过 [%s]（今日 %s 已发送，需重发请加 --force）", target, date_str)
            continue
        logger.info("正在发送到 [%s] (%d/%d)...", target, idx + 1, len(targets))
        send_to_target(hwnd, target, brief_text)
        sent_today.add(target)
        if idx < len(targets) - 1:
            time.sleep(1.5)

    sent_state[date_str] = sorted(sent_today)
    save_sent_state(state_path, sent_state)
    logger.info("全部发送完成！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
