import importlib.util
import struct
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts import send_wechat_docker as swd

HAS_PIL = importlib.util.find_spec("PIL") is not None


class TestWeChatDockerHelpers(unittest.TestCase):
    def test_match_chat_title_with_emoji_and_count(self) -> None:
        self.assertTrue(swd.match_chat_title("webman技术交流#1 (487)", "🚀 webman技术交流#1"))
        self.assertTrue(swd.match_chat_title("webman技术交流#1", "🚀 webman技术交流#1"))
        self.assertTrue(swd.match_chat_title("webman技术交流#1（487）", "🚀 webman技术交流#1"))

    def test_match_chat_title_rejects_wrong_group_number(self) -> None:
        self.assertFalse(swd.match_chat_title("webman技术交流#5 (320)", "🚀 webman技术交流#1"))
        self.assertFalse(swd.match_chat_title("webman技术交流#10 (50)", "🚀 webman技术交流#1"))
        self.assertFalse(swd.match_chat_title("webman技术交流#1 群公告", "🚀 webman技术交流#1"))

    def test_match_chat_title_brackets_and_filehelper(self) -> None:
        self.assertTrue(swd.match_chat_title("IM 程序员专业摸鱼群2 (215)", "[IM]程序员专业摸鱼群2"))
        self.assertTrue(swd.match_chat_title("[IM]程序员专业摸鱼群2", "[IM]程序员专业摸鱼群2"))
        self.assertTrue(swd.match_chat_title("文件传输助手", "文件传输助手"))
        self.assertFalse(swd.match_chat_title("", "文件传输助手"))
        self.assertFalse(swd.match_chat_title("订阅号消息", "文件传输助手"))

    def test_strip_search_query(self) -> None:
        self.assertEqual(swd.strip_search_query("🚀 webman技术交流#1"), "webman技术交流#1")
        self.assertEqual(swd.strip_search_query("[IM]程序员专业摸鱼群2"), "[IM]程序员专业摸鱼群2")

    def test_is_login_screen(self) -> None:
        logged_out, _ = swd.is_login_screen(280, 380, "")
        self.assertTrue(logged_out)
        logged_out, _ = swd.is_login_screen(1000, 700, "请使用微信扫一扫登录")
        self.assertTrue(logged_out)
        logged_out, _ = swd.is_login_screen(1000, 700, "webman技术交流#1")
        self.assertFalse(logged_out)

    @unittest.skipUnless(HAS_PIL, "Pillow not installed")
    def test_parse_xwd_to_image_bgrx(self) -> None:
        width, height, bpl = 2, 2, 8
        header_size = 100
        # XWD v7 ZPixmap, little-endian (byte_order=0), 32bpp, 0 colors
        hdr = [0] * 25
        hdr[0] = header_size
        hdr[1] = 7
        hdr[2] = 2
        hdr[3] = 24
        hdr[4] = width
        hdr[5] = height
        hdr[7] = 0
        hdr[11] = 32
        hdr[12] = bpl
        hdr[19] = 0
        # BGRX pixels: red, green / blue, white
        pixels = bytes([
            0, 0, 255, 0,
            0, 255, 0, 0,
            255, 0, 0, 0,
            255, 255, 255, 0,
        ])
        raw = struct.pack(">25I", *hdr) + pixels
        img = swd.parse_xwd_to_image(raw)
        self.assertEqual(img.size, (2, 2))
        self.assertEqual(img.getpixel((0, 0)), (255, 0, 0))
        self.assertEqual(img.getpixel((1, 0)), (0, 255, 0))
        self.assertEqual(img.getpixel((0, 1)), (0, 0, 255))
        self.assertEqual(img.getpixel((1, 1)), (255, 255, 255))


@unittest.skipUnless(HAS_PIL and sys.platform == "win32", "Requires Pillow and Windows")
class TestWeChatWinHelpers(unittest.TestCase):
    def test_find_green_send_button(self) -> None:
        from PIL import Image, ImageDraw

        from scripts import send_wechat_win as swin

        img = Image.new("RGB", (200, 200), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle((174, 180, 198, 192), fill=(230, 230, 230))
        self.assertIsNone(swin.find_green_send_button(img))

        draw.rectangle((174, 180, 198, 192), fill=(7, 193, 96))
        btn = swin.find_green_send_button(img)
        self.assertIsNotNone(btn)
        cx, cy = btn
        self.assertTrue(174 <= cx <= 198)
        self.assertTrue(180 <= cy <= 192)


if __name__ == "__main__":
    unittest.main()
