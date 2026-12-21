"""Windows 原生微信全自动发早报脚本（DPI 感知 + 主窗口搜索 + RapidOCR 标题栏强校验 + 钉钉告警）。

特性：
  - 零 Docker 容器依赖，直接操作本地登录的 Windows PC 微信（兼容 3.x 与 4.x）。
  - 发送前自动检测 Windows 锁屏状态与微信登录状态（异常绝不乱按，立即发钉钉告警）。
  - 优先复用已弹出的独立群窗口；否则在主窗口 Ctrl+F 搜索并截取顶部标题栏做本地 RapidOCR 强校验。
  - 剪贴板写入后回读校验，发送前点击输入框并 Ctrl+A + BackSpace 清空残留草稿。
  - 群名不匹配时保存现场截图并中止发送，杜绝发错群。

使用方式：
  # 1. 检测本地微信是否在线且未锁屏
  python scripts/send_wechat_win.py --check-only

  # 2. 实测发送到「文件传输助手」
  python scripts/send_wechat_win.py --targets "文件传输助手" --force

  # 3. 群发到多个微信群（英文逗号分隔，默认读 .env 的 WECHAT_WIN_TARGETS，回退 WECHAT_DOCKER_TARGETS）
  python scripts/send_wechat_win.py --targets "🚀 webman技术交流#1,🚀 webman技术交流#5"

  # 4. 仅演练不发送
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CN_TZ = timezone(timedelta(hours=8))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv

from scripts.send_wechat_docker import (
    is_login_screen,
    match_chat_title,
    ocr_image_items,
    ocr_image_text,
    strip_search_query,
)
from src.publisher import send_dingtalk_markdown

logger = logging.getLogger("wechat_win")

# Win32 constants
SW_RESTORE = 9
SW_SHOW = 5
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
DESKTOP_SWITCHDESKTOP = 0x0100
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004

VK_BACK = 0x08
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_A = 0x41
VK_F = 0x46
VK_V = 0x56

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# 64-bit safe argtypes/restypes for clipboard, desktop, GDI & window APIs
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
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL
user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.CloseDesktop.argtypes = [wintypes.HANDLE]
user32.CloseDesktop.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowDC.argtypes = [wintypes.HWND]
user32.GetWindowDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.GetDIBits.argtypes = [
    wintypes.HDC,
    wintypes.HBITMAP,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.LPVOID,
    ctypes.c_void_p,
    wintypes.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
user32.mouse_event.restype = None

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUTUNION),
    ]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_SHOWWINDOW = 0x0040
PW_RENDERFULLCONTENT = 2
VK_MENU = 0x12


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def enable_dpi_awareness() -> None:
    """在任何坐标读取或截图前开启 Per-Monitor DPI 感知，确保物理像素一致。"""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


enable_dpi_awareness()


def is_workstation_locked() -> bool:
    """检测当前 Windows 是否处于锁屏状态。"""
    hdesk = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not hdesk:
        return True
    user32.CloseDesktop(hdesk)
    return False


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


def get_clipboard_text() -> str:
    """从 Windows 剪贴板读取 Unicode 文本（不释放剪贴板拥有的句柄）。"""
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("无法打开 Windows 剪贴板进行回读校验。")

    try:
        h_mem = user32.GetClipboardData(CF_UNICODETEXT)
        if not h_mem:
            return ""
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(h_mem)
    finally:
        user32.CloseClipboard()


def set_clipboard_verified(text: str) -> None:
    """写入剪贴板并回读校验，防止串入旧内容或被其他程序覆盖。"""
    set_clipboard_text(text)
    time.sleep(0.1)
    actual = get_clipboard_text().replace("\r\n", "\n")
    expected = text.replace("\r\n", "\n")
    if actual != expected:
        raise RuntimeError(
            f"Windows 剪贴板回读校验失败 (expected len={len(expected)}, actual len={len(actual)})，已中止粘贴"
        )


def press_key(vk: int, hold: float = 0.03) -> None:
    scan = user32.MapVirtualKeyW(vk, 0)
    down = _INPUT()
    down.type = INPUT_KEYBOARD
    down.union.ki = _KEYBDINPUT(vk, scan, 0, 0, 0)
    up = _INPUT()
    up.type = INPUT_KEYBOARD
    up.union.ki = _KEYBDINPUT(vk, scan, KEYEVENTF_KEYUP, 0, 0)
    user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(_INPUT))
    time.sleep(hold)
    user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(_INPUT))


def press_combo(modifier_vk: int, key_vk: int, hold: float = 0.04) -> None:
    mod_scan = user32.MapVirtualKeyW(modifier_vk, 0)
    key_scan = user32.MapVirtualKeyW(key_vk, 0)
    seq = (_INPUT * 4)()
    seq[0].type = INPUT_KEYBOARD
    seq[0].union.ki = _KEYBDINPUT(modifier_vk, mod_scan, 0, 0, 0)
    seq[1].type = INPUT_KEYBOARD
    seq[1].union.ki = _KEYBDINPUT(key_vk, key_scan, 0, 0, 0)
    seq[2].type = INPUT_KEYBOARD
    seq[2].union.ki = _KEYBDINPUT(key_vk, key_scan, KEYEVENTF_KEYUP, 0, 0)
    seq[3].type = INPUT_KEYBOARD
    seq[3].union.ki = _KEYBDINPUT(modifier_vk, mod_scan, KEYEVENTF_KEYUP, 0, 0)
    user32.SendInput(1, ctypes.byref(seq[0]), ctypes.sizeof(_INPUT))
    time.sleep(0.02)
    user32.SendInput(1, ctypes.byref(seq[1]), ctypes.sizeof(_INPUT))
    time.sleep(hold)
    user32.SendInput(1, ctypes.byref(seq[2]), ctypes.sizeof(_INPUT))
    time.sleep(0.02)
    user32.SendInput(1, ctypes.byref(seq[3]), ctypes.sizeof(_INPUT))


def click_screen(x: int, y: int) -> None:
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(2, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(2, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    ax = int((x - vx) * 65535 / (vw - 1))
    ay = int((y - vy) * 65535 / (vh - 1))
    base_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK

    move = _INPUT()
    move.type = INPUT_MOUSE
    move.union.mi = _MOUSEINPUT(ax, ay, 0, base_flags, 0, 0)
    down = _INPUT()
    down.type = INPUT_MOUSE
    down.union.mi = _MOUSEINPUT(ax, ay, 0, base_flags | MOUSEEVENTF_LEFTDOWN, 0, 0)
    up = _INPUT()
    up.type = INPUT_MOUSE
    up.union.mi = _MOUSEINPUT(ax, ay, 0, base_flags | MOUSEEVENTF_LEFTUP, 0, 0)

    user32.SendInput(1, ctypes.byref(move), ctypes.sizeof(_INPUT))
    time.sleep(0.05)
    user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(_INPUT))
    time.sleep(0.03)
    user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(_INPUT))


def get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise RuntimeError(f"GetWindowRect 失败 (hwnd={hwnd})")
    return rect.left, rect.top, rect.right, rect.bottom


def capture_rect(left: int, top: int, right: int, bottom: int):
    from PIL import ImageGrab

    return ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)


def capture_window_printwindow(hwnd: int):
    """使用 PrintWindow(PW_RENDERFULLCONTENT) 抓图（不受遮挡/半透明窗口影响），失败回退 ImageGrab。"""
    from PIL import Image

    left, top, right, bottom = get_window_rect(hwnd)
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        raise RuntimeError(f"窗口尺寸异常 ({width}x{height}, hwnd={hwnd})")

    hdc_win = user32.GetWindowDC(hwnd)
    if not hdc_win:
        return capture_rect(left, top, right, bottom)
    hdc_mem = None
    hbmp = None
    old_obj = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_win, width, height)
        if not hdc_mem or not hbmp:
            return capture_rect(left, top, right, bottom)
        old_obj = gdi32.SelectObject(hdc_mem, hbmp)
        ok = user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)
        if not ok:
            logger.debug("PrintWindow 返回 0 (hwnd=%s)，回退 ImageGrab", hwnd)
            return capture_rect(left, top, right, bottom)

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0

        buf = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(hdc_mem, hbmp, 0, height, buf, ctypes.byref(bmi), 0)
        if lines == 0:
            logger.debug("GetDIBits 返回 0 (hwnd=%s)，回退 ImageGrab", hwnd)
            return capture_rect(left, top, right, bottom)
        return Image.frombuffer("RGB", (width, height), buf.raw, "raw", "BGRX", 0, 1).copy()
    except Exception as exc:
        logger.debug("PrintWindow 异常 (%s)，回退 ImageGrab", exc)
        return capture_rect(left, top, right, bottom)
    finally:
        if old_obj and hdc_mem:
            gdi32.SelectObject(hdc_mem, old_obj)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_win)


def set_window_topmost(hwnd: int, topmost: bool) -> None:
    """临时将窗口设为置顶或取消置顶，确保短时发送过程不被其他窗口抢占遮挡。"""
    insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
    user32.SetWindowPos(
        hwnd,
        wintypes.HWND(insert_after),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW,
    )


def find_wechat_hwnd() -> tuple[int, str, str] | None:
    """查找本地运行中的 Windows 微信主窗口（兼容 3.x 与 4.x，优先可见且面积最大的窗口）。"""
    matches: list[tuple[int, int, int, str, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd: int, _lparam: int) -> bool:
        title_buf = ctypes.create_unicode_buffer(256)
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        title = title_buf.value.strip()
        cls = class_buf.value.strip()

        priority = 0
        if cls == "WeChatMainWndForPC":
            priority = 1
        elif title in ("微信", "WeChat", "Weixin") and cls.startswith(("Qt", "WeChat", "mmui")):
            priority = 2
        else:
            return True

        visible_score = 0 if user32.IsWindowVisible(hwnd) else 1
        try:
            left, top, right, bottom = get_window_rect(hwnd)
            area = max(0, right - left) * max(0, bottom - top)
        except Exception:
            area = 0
        matches.append((visible_score, priority, -area, hwnd, cls, title))
        return True

    user32.EnumWindows(enum_cb, 0)
    if not matches:
        return None
    matches.sort()
    _, _, _, hwnd, cls, title = matches[0]
    return hwnd, cls, title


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


def activate_window(hwnd: int, *, keep_topmost: bool = False) -> None:
    """唤醒并强制校验微信窗口已处于前台置顶状态，失败则抛错中止（绝不误操作其他窗口）。"""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)

    user32.SetWindowPos(hwnd, wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    if not keep_topmost:
        user32.SetWindowPos(hwnd, wintypes.HWND(HWND_NOTOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)

    for _ in range(3):
        if user32.GetForegroundWindow() == hwnd:
            break
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, True)
        try:
            press_key(VK_MENU, hold=0.01)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if fg_tid and fg_tid != cur_tid:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
        time.sleep(0.25)

    time.sleep(0.25)
    if user32.GetForegroundWindow() != hwnd:
        fg_hwnd = user32.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(fg_hwnd, buf, 256)
        raise RuntimeError(f"无法将微信窗口置顶到前台 (当前前台窗口={buf.value!r})，已安全中止")


def ensure_foreground(hwnd: int, *, keep_topmost: bool = False) -> None:
    """校验当前前台窗口是否为目标微信窗口，若丢失则重新置顶，失败抛错中止。"""
    if user32.GetForegroundWindow() != hwnd:
        activate_window(hwnd, keep_topmost=keep_topmost)


def find_green_send_button(img) -> tuple[int, int] | None:
    """检测微信右下角是否出现绿色「发送」按钮 (#07c160)，返回窗口相对中心坐标；灰色/未出现则返回 None。"""
    import numpy as np

    rgb = np.array(img.convert("RGB"))
    h, w, _ = rgb.shape
    x1 = int(w * 0.85)
    y1 = int(h * 0.85)
    roi = rgb[y1:h, x1:w].astype(np.int16)
    r, g, b = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
    mask = (g >= 140) & ((g - r) >= 40) & ((g - b) >= 35)
    ys, xs = np.nonzero(mask)
    if xs.size < 80:
        return None
    return x1 + int(xs.mean()), y1 + int(ys.mean())


def _clear_and_paste_send(
    hwnd: int,
    click_x: int,
    click_y: int,
    message: str,
    log_dir: Path,
    *,
    keep_topmost: bool = True,
) -> None:
    first_line = message.splitlines()[0] if message else ""
    logger.info("准备粘贴发送消息首行: %s", first_line)

    btn = None
    last_paste_img = None
    for attempt in range(2):
        target_y = click_y - (30 if attempt == 1 else 0)
        ensure_foreground(hwnd, keep_topmost=keep_topmost)
        click_screen(click_x, target_y)
        time.sleep(0.25)
        press_combo(VK_CONTROL, VK_A)
        time.sleep(0.15)
        press_key(VK_BACK)
        time.sleep(0.15)

        set_clipboard_verified(message)
        ensure_foreground(hwnd, keep_topmost=keep_topmost)
        press_combo(VK_CONTROL, VK_V)
        time.sleep(0.45)

        last_paste_img = capture_window_printwindow(hwnd)
        btn = find_green_send_button(last_paste_img)
        if btn is not None:
            logger.info("粘贴已确认（检测到绿色发送按钮 @ %s）", btn)
            break
        logger.warning("第 %d 次粘贴后未检测到绿色「发送」按钮，准备微调焦点重试", attempt + 1)

    if btn is None:
        ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
        shot_path = log_dir / f"wechat_win_paste_failed_{ts}.png"
        if last_paste_img is not None:
            last_paste_img.save(shot_path)
        raise RuntimeError(f"粘贴后未检测到绿色「发送」按钮，未发送且未记录状态 (截图={shot_path.name})")

    ensure_foreground(hwnd, keep_topmost=keep_topmost)
    press_key(VK_RETURN)
    time.sleep(0.6)

    after_return_img = capture_window_printwindow(hwnd)
    btn2 = find_green_send_button(after_return_img)
    if btn2 is not None:
        left, top, _, _ = get_window_rect(hwnd)
        logger.info("Return 后发送按钮仍为绿色，改为直接点击发送按钮 (%d, %d)", left + btn2[0], top + btn2[1])
        ensure_foreground(hwnd, keep_topmost=keep_topmost)
        click_screen(left + btn2[0], top + btn2[1])
        time.sleep(0.6)

        after_click_img = capture_window_printwindow(hwnd)
        btn3 = find_green_send_button(after_click_img)
        if btn3 is not None:
            ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
            shot_path = log_dir / f"wechat_win_send_failed_{ts}.png"
            after_click_img.save(shot_path)
            raise RuntimeError(f"点击发送按钮后消息仍滞留在输入框，未确认送达 (截图={shot_path.name})")

    logger.info("发送闭环校验通过（粘贴变绿 -> 发送变灰）")


def send_to_chat_window(hwnd: int, message: str, log_dir: Path) -> None:
    """在已弹出的独立群窗口内清空草稿并校验剪贴板后粘贴发送。"""
    set_window_topmost(hwnd, True)
    try:
        activate_window(hwnd, keep_topmost=True)
        left, top, right, bottom = get_window_rect(hwnd)
        click_x = (left + right) // 2
        click_y = max(top + 20, bottom - 60)
        _clear_and_paste_send(hwnd, click_x, click_y, message, log_dir, keep_topmost=True)
    finally:
        set_window_topmost(hwnd, False)


def check_main_wechat_login(hwnd: int, cls: str, title: str, log_dir: Path) -> tuple[bool, str]:
    """检测本地 Windows 微信主窗口是否处于已登录可用状态（PrintWindow 抓图 + 中部快速 OCR）。"""
    activate_window(hwnd)
    left, top, right, bottom = get_window_rect(hwnd)
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        return False, f"微信窗口尺寸异常 ({width}x{height}, hwnd={hwnd})"

    try:
        img = capture_window_printwindow(hwnd)
        if width < 500 or height < 450:
            ocr_text = ""
        else:
            center_box = (int(width * 0.30), int(height * 0.35), int(width * 0.70), int(height * 0.70))
            ocr_text = ocr_image_text(img.crop(center_box))
    except Exception as exc:
        logger.warning("微信主窗口截图/OCR 异常 (%s)，仅依据窗口尺寸判断", exc)
        img = None
        ocr_text = ""

    logged_out, reason = is_login_screen(width, height, ocr_text)
    if logged_out:
        shot_path = None
        if img is not None:
            ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
            shot_path = log_dir / f"wechat_win_login_needed_{ts}.png"
            img.save(shot_path)
        detail = f"{reason} (class={cls}, title={title}, hwnd={hwnd})"
        if shot_path is not None:
            detail += f", 截图={shot_path}"
        return False, detail

    return True, f"本地微信主窗口在线 (hwnd={hwnd}, class={cls}, size={width}x{height})"


_SEARCH_SECTION_HEADERS = {"联系人", "群聊", "最常使用", "聊天记录", "功能", "公众号", "搜一搜"}


def send_via_main_window(
    hwnd: int,
    target: str,
    message: str,
    log_dir: Path,
) -> tuple[bool, str]:
    """在本地 Windows 微信主窗口精准点击搜索框 + 搜索下拉框 OCR 精准点击 + 顶部标题栏 OCR 强校验。"""
    queries = [target]
    stripped = strip_search_query(target)
    if stripped and stripped != target:
        queries.append(stripped)

    last_ocr = ""
    last_full = None
    last_header = None
    last_search = None

    set_window_topmost(hwnd, True)
    try:
        # 快捷路径：若当前已打开目标会话，或左侧列表已可见目标项，则直接点击免搜索
        activate_window(hwnd, keep_topmost=True)
        left, top, right, bottom = get_window_rect(hwnd)
        width = right - left
        height = bottom - top

        cur_img = capture_window_printwindow(hwnd)
        cw, ch = cur_img.size
        cur_header_box = (int(cw * 0.28), int(ch * 0.04), int(cw * 0.78), int(ch * 0.11))
        cur_header_img = cur_img.crop(cur_header_box)
        cur_header_text = ocr_image_text(cur_header_img)
        if match_chat_title(cur_header_text, target):
            logger.info("当前已处于目标会话 [%s]，标题栏 OCR 校验通过: %r", target, cur_header_text.replace("\n", " | "))
            click_x = left + int(width * 0.60)
            click_y = top + int(height * 0.80)
            _clear_and_paste_send(hwnd, click_x, click_y, message, log_dir, keep_topmost=True)
            return True, cur_header_text

        list_x1, list_y1, list_x2, list_y2 = int(cw * 0.05), int(ch * 0.10), int(cw * 0.30), int(ch * 0.72)
        list_items = ocr_image_items(cur_img.crop((list_x1, list_y1, list_x2, list_y2)))
        for txt, (cx, cy) in list_items:
            if txt in _SEARCH_SECTION_HEADERS:
                continue
            if match_chat_title(txt, target):
                tx, ty = left + list_x1 + cx, top + list_y1 + cy
                logger.info("左侧会话列表直接命中 %r，点击坐标 (%d, %d)", txt, tx, ty)
                ensure_foreground(hwnd, keep_topmost=True)
                click_screen(tx, ty)
                time.sleep(0.6)
                after_img = capture_window_printwindow(hwnd)
                aw, ah = after_img.size
                after_hdr = after_img.crop((int(aw * 0.28), int(ah * 0.04), int(aw * 0.78), int(ah * 0.11)))
                after_txt = ocr_image_text(after_hdr)
                logger.info("直点后标题栏 OCR 识别结果: %r", after_txt.replace("\n", " | "))
                if match_chat_title(after_txt, target):
                    logger.info("标题栏 OCR 校验通过: [%s]", target)
                    click_x = left + int(width * 0.60)
                    click_y = top + int(height * 0.80)
                    _clear_and_paste_send(hwnd, click_x, click_y, message, log_dir, keep_topmost=True)
                    return True, after_txt
                break

        for attempt_idx, query in enumerate(queries, start=1):
            logger.info("主窗口搜索 [%s] (第 %d/%d 次，查询词=%r)...", target, attempt_idx, len(queries), query)
            activate_window(hwnd, keep_topmost=True)
            left, top, right, bottom = get_window_rect(hwnd)
            width = right - left
            height = bottom - top

            press_key(VK_ESCAPE)
            time.sleep(0.15)
            press_key(VK_ESCAPE)
            time.sleep(0.15)

            # 精准点击左上搜索框（微信 4.x 实测比例）
            search_x = left + int(width * 0.16)
            search_y = top + int(height * 0.07)
            ensure_foreground(hwnd, keep_topmost=True)
            click_screen(search_x, search_y)
            time.sleep(0.25)
            press_combo(VK_CONTROL, VK_A)
            time.sleep(0.1)
            press_key(VK_BACK)
            time.sleep(0.1)

            set_clipboard_verified(query)
            ensure_foreground(hwnd, keep_topmost=True)
            press_combo(VK_CONTROL, VK_V)
            time.sleep(1.0)

            # 抓取搜索下拉列表并用 OCR 精准定位目标群条目坐标
            search_img = capture_window_printwindow(hwnd)
            last_search = search_img
            s_w, s_h = search_img.size
            drop_x1, drop_y1, drop_x2, drop_y2 = (
                int(s_w * 0.05),
                int(s_h * 0.10),
                int(s_w * 0.30),
                int(s_h * 0.72),
            )
            drop_items = ocr_image_items(search_img.crop((drop_x1, drop_y1, drop_x2, drop_y2)))
            logger.info("搜索下拉 OCR 项: %r", [t for t, _ in drop_items])

            hit_pos = None
            for txt, (cx, cy) in drop_items:
                if txt in _SEARCH_SECTION_HEADERS:
                    continue
                if match_chat_title(txt, target):
                    hit_pos = (left + drop_x1 + cx, top + drop_y1 + cy, txt)
                    break

            ensure_foreground(hwnd, keep_topmost=True)
            if hit_pos is not None:
                logger.info("命中搜索下拉项 %r，点击坐标 (%d, %d)", hit_pos[2], hit_pos[0], hit_pos[1])
                click_screen(hit_pos[0], hit_pos[1])
            else:
                logger.info("搜索下拉 OCR 未直接命中，回退按 Return 进入首项")
                press_key(VK_RETURN)
            time.sleep(0.7)

            # 使用 PrintWindow 抓取完整窗口并裁切顶部标题栏（右界 0.78 避开气泡图标）做 OCR 强校验
            full_img = capture_window_printwindow(hwnd)
            img_w, img_h = full_img.size
            header_box = (int(img_w * 0.28), int(img_h * 0.04), int(img_w * 0.78), int(img_h * 0.11))
            header_img = full_img.crop(header_box)
            header_text = ocr_image_text(header_img)
            last_ocr = header_text
            last_header = header_img
            last_full = full_img

            logger.info("标题栏 OCR 识别结果: %r", header_text.replace("\n", " | "))
            if match_chat_title(header_text, target):
                logger.info("标题栏 OCR 校验通过: [%s]", target)
                click_x = left + int(width * 0.60)
                click_y = top + int(height * 0.80)
                _clear_and_paste_send(hwnd, click_x, click_y, message, log_dir, keep_topmost=True)
                return True, header_text
    finally:
        set_window_topmost(hwnd, False)

    ts = datetime.now(CN_TZ).strftime("%Y%m%d_%H%M%S")
    shot_path = log_dir / f"wechat_win_mismatch_{ts}.png"
    header_path = log_dir / f"wechat_win_mismatch_{ts}_header.png"
    search_path = log_dir / f"wechat_win_mismatch_{ts}_search.png"
    if last_full is not None:
        last_full.save(shot_path)
    if last_header is not None:
        last_header.save(header_path)
    if last_search is not None:
        last_search.save(search_path)
    detail = f"OCR={last_ocr.replace(chr(10), ' | ')!r}, 截图={shot_path.name}"
    logger.error("标题栏 OCR 校验失败，已中止发送到 [%s]：%s", target, detail)
    return False, detail


def notify_wechat_alert(title: str, lines: list[str], *, enabled: bool = True) -> None:
    if not enabled:
        return
    now_str = datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    body = "\n".join([f"### {title}", "", f"- **时间**：{now_str}", *lines])
    send_dingtalk_markdown(title, body)


def load_latest_report(source: str, remote_url: str) -> dict:
    """加载最新一期早报 JSON（优先远端 latest.json，失败或指定 local 时读本地）。"""
    local_path = ROOT_DIR / "docs" / "latest.json"
    if source == "local":
        return json.loads(local_path.read_text(encoding="utf-8"))

    try:
        req = urllib.request.Request(
            remote_url,
            headers={"User-Agent": "TinywanAIDailyBot-WinWeChat/2.0"},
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
    parser = argparse.ArgumentParser(description="Windows 原生微信全自动发早报脚本（含 OCR 强校验）")
    parser.add_argument(
        "--targets",
        type=str,
        default="",
        help="目标微信群或联系人名称，多个用英文逗号分隔（默认读 WECHAT_WIN_TARGETS 或 WECHAT_DOCKER_TARGETS）",
    )
    parser.add_argument(
        "--source",
        choices=("remote", "local"),
        default="remote",
        help="早报数据来源：remote（默认，从 SITE_BASE_URL/latest.json 拉取）或 local",
    )
    parser.add_argument("--check-only", action="store_true", help="仅检测锁屏与本地微信在线状态")
    parser.add_argument("--dry-run", action="store_true", help="仅检查微信窗口与早报文本，不实际发送")
    parser.add_argument("--force", action="store_true", help="忽略今日已发送记录，强制重发")
    parser.add_argument("--allow-stale", action="store_true", help="允许发送非今日日期的早报")
    parser.add_argument("--no-alert", action="store_true", help="禁用失败/锁屏/掉线钉钉告警")
    return parser.parse_args()


def main() -> int:
    load_dotenv(ROOT_DIR / ".env")
    log_dir = ROOT_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.FileHandler(log_dir / "wechat_win.log", encoding="utf-8"),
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

    if is_workstation_locked():
        msg = "Windows 当前处于锁屏状态，无法自动发送本地微信早报"
        logger.error(msg)
        if not args.dry_run:
            notify_wechat_alert(
                "🚨 本地微信早报未发送（系统锁屏）",
                [f"- **原因**：{msg}", "- **处理**：解锁桌面后手动重跑或等待下次调度。"],
                enabled=alerts_enabled,
            )
        return 1

    hwnd_info = find_wechat_hwnd()
    if args.check_only:
        if not hwnd_info:
            msg = "未检测到正在运行的 Windows 微信主窗口，请先打开并登录 PC 微信"
            logger.error("[CHECK] %s", msg)
            notify_wechat_alert("🚨 本地微信未运行", [f"- **原因**：{msg}"], enabled=alerts_enabled)
            return 1
        hwnd, cls, title = hwnd_info
        online, detail = check_main_wechat_login(hwnd, cls, title, log_dir)
        if online:
            logger.info("[CHECK] %s", detail)
            return 0
        logger.error("[CHECK] 本地微信未登录: %s", detail)
        notify_wechat_alert("🚨 本地微信需要重新登录", [f"- **原因**：{detail}"], enabled=alerts_enabled)
        return 1

    raw_targets = (
        args.targets.strip()
        or os.getenv("WECHAT_WIN_TARGETS", "").strip()
        or os.getenv("WECHAT_DOCKER_TARGETS", "").strip()
    )
    targets = [t.strip() for t in raw_targets.split(",") if t.strip()]
    if not targets:
        logger.error("未指定发送目标！请传 --targets \"文件传输助手\" 或在 .env 中设置 WECHAT_WIN_TARGETS")
        return 1

    site_base = os.getenv("SITE_BASE_URL", "https://ai.tinywan.com").strip().rstrip("/")
    data = load_latest_report(args.source, f"{site_base}/latest.json")
    date_str = data.get("date_str", "")
    brief_text = format_brief_from_json(data)

    today_cn = datetime.now(CN_TZ).strftime("%Y-%m-%d")
    if date_str != today_cn and not (args.allow_stale or args.force or args.dry_run):
        msg = f"远端早报日期 ({date_str}) 不是今天 ({today_cn})，跳过发送以避免重发旧报"
        logger.error("%s（强发请加 --allow-stale）", msg)
        notify_wechat_alert("🚨 微信早报跳过发送（日期非今日）", [f"- **原因**：{msg}"], enabled=alerts_enabled)
        return 1

    state_path = ROOT_DIR / "data" / "wechat_win_sent.json"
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

    popout_map: dict[str, tuple[int, str, str]] = {}
    need_main: list[str] = []
    for target in pending_targets:
        hit = find_chat_window(target)
        if hit:
            popout_map[target] = hit
            logger.info("命中已弹出独立群窗口 [%s]: hwnd=%s class=%s title=%s", target, hit[0], hit[1], hit[2])
        else:
            need_main.append(target)

    main_hwnd = 0
    if need_main:
        if not hwnd_info:
            msg = "未检测到正在运行的 Windows 微信主窗口，请先登录打开 PC 微信"
            logger.error(msg)
            if not args.dry_run:
                notify_wechat_alert(
                    "🚨 本地微信未运行，今日群早报未发送",
                    [f"- **待发群**：{', '.join(need_main)}", f"- **原因**：{msg}"],
                    enabled=alerts_enabled,
                )
            return 1
        main_hwnd, cls, title = hwnd_info
        online, detail = check_main_wechat_login(main_hwnd, cls, title, log_dir)
        if not online:
            logger.error("本地微信主窗口未登录: %s", detail)
            if not args.dry_run:
                notify_wechat_alert(
                    "🚨 本地微信未登录，今日群早报未发送",
                    [f"- **待发群**：{', '.join(need_main)}", f"- **原因**：{detail}"],
                    enabled=alerts_enabled,
                )
            return 1
        logger.info("已就绪，将通过本地微信主窗口搜索+OCR 校验发送到: %s", ", ".join(need_main))

    if args.dry_run:
        logger.info(
            "[DRY-RUN] 校验通过：独立窗口 %d 个，主窗口 OCR 模式 %d 个。",
            len(popout_map),
            len(need_main),
        )
        print("\n" + brief_text + "\n")
        return 0

    failures: list[str] = []
    for idx, target in enumerate(pending_targets):
        logger.info("正在发送到 [%s] (%d/%d)...", target, idx + 1, len(pending_targets))
        try:
            if target in popout_map:
                send_to_chat_window(popout_map[target][0], brief_text, log_dir)
            else:
                ok, reason = send_via_main_window(main_hwnd, target, brief_text, log_dir)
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
            "🚨 本地微信群早报发送异常",
            [
                f"- **失败数量**：{len(failures)}/{len(pending_targets)}",
                *[f"- {item}" for item in failures],
                "- **日志**：`logs/wechat_win.log`",
            ],
            enabled=alerts_enabled,
        )
        return 1

    logger.info("全部本地微信固定群发送完成！")
    return 0


if __name__ == "__main__":
    sys.exit(main())
