from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.parse
from pathlib import Path

import httpx
from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.models import DailyReport

logger = logging.getLogger(__name__)


def format_brief_text(report: DailyReport) -> str:
    """生成群聊精简版早报文本。"""
    _, month, day = report.date_str.split("-")
    date_display = f"{int(month)}月{int(day)}日 {report.weekday_cn}"
    lines = [
        f"🌻 {report.title} | {date_display}",
        "",
        f"过去 24 小时全网 AI 资讯热度 Top {len(report.items)}：",
        "",
    ]
    for item in report.items:
        lines.append(f"{item.rank}. {item.headline}")

    if report.site_url:
        lines.extend(["", f"完整日报：{report.site_url}"])

    return "\n".join(lines)


def split_wechat_heading(headline: str, short_title: str = "") -> tuple[str, str]:
    """将长快讯标题拆分为「公众号短标题（单行）」与「副标亮点」。"""
    text = (headline or "").strip()
    if short_title and short_title.strip():
        sub = text
        for sep in ("：", ":"):
            if sep in text:
                sub = text.split(sep, 1)[1].strip()
                break
        if sub == short_title.strip():
            sub = ""
        return short_title.strip(), sub

    for sep in ("：", ": "):
        if sep in text:
            head, tail = text.split(sep, 1)
            head, tail = head.strip(), tail.strip()
            if 4 <= len(head) <= 32:
                return head, tail

    for sep in ("，", "；"):
        if sep in text:
            head, tail = text.split(sep, 1)
            head, tail = head.strip(), tail.strip()
            if 4 <= len(head) <= 28:
                return head, tail

    return text, ""


def format_wechat_markdown(report: DailyReport) -> str:
    """生成符合 tinywan-wechat-format 约定的完整公众号 Markdown 文稿。"""
    _, month, day = report.date_str.split("-")
    date_display = f"{int(month)}月{int(day)}日 {report.weekday_cn}"
    lines = [
        f"# {report.title} | {date_display}",
        "",
        f"> 过去 24 小时全网 AI 资讯热度 Top {len(report.items)}（扫描 {report.total_candidates} 条候选，经去重聚类与原文核验精选）。",
        f"> —— {report.title} · {report.date_str}",
        "",
        "### 今日速览",
        "",
    ]
    for item in report.items:
        lines.append(f"{item.rank}. **{item.headline}**")
    lines.extend(["", "---", ""])

    for item in report.items:
        num = f"{item.rank:02d}"
        short_head, subtitle = split_wechat_heading(item.headline, item.short_title)
        lines.append(f"## {num} {short_head}")
        lines.append("")
        if subtitle:
            lines.append(f"=={subtitle}==")
            lines.append("")
        if item.sources:
            lines.append(f"**分类**：{item.category} ｜ **信源**：{' / '.join(item.sources)}")
            lines.append("")
        if item.summary:
            lines.append(item.summary)
            lines.append("")
        if item.key_points:
            for pt in item.key_points:
                lines.append(f"- {pt}")
            lines.append("")

    lines.extend(
        [
            "---",
            "",
            "> [!TIP]",
            "> 今日这 10 条动态中，哪一条对你冲击最大？欢迎在评论区聊聊你的看法。",
            "",
        ]
    )
    if report.site_url:
        lines.append(f"完整在线版（含全部原文外链）：`{report.site_url}`")
    return "\n".join(lines).strip() + "\n"


def render_static_site(
    report: DailyReport,
    archives: list[dict],
    templates_dir: str | Path,
    output_dir: str | Path,
) -> Path:
    """渲染静态日报详情页 (docs/YYYY-MM-DD.html)、首页 (docs/index.html) 和 latest.json。"""
    tpl_path = Path(templates_dir)
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    font_css_path = tpl_path / "_fonts.css"
    font_css = font_css_path.read_text(encoding="utf-8") if font_css_path.exists() else ""

    qr_path = tpl_path / "wechat_qrcode.jpg"
    wechat_qr_data_uri = ""
    if qr_path.exists():
        qr_b64 = base64.b64encode(qr_path.read_bytes()).decode("ascii")
        wechat_qr_data_uri = f"data:image/jpeg;base64,{qr_b64}"

    env = Environment(
        loader=FileSystemLoader(str(tpl_path)),
        autoescape=select_autoescape(["html", "xml"]),
    )

    brief_text = format_brief_text(report)
    wechat_md = format_wechat_markdown(report)
    report_json = json.dumps(report.to_dict(), ensure_ascii=False).replace("</", "<\\/")
    archives_json = json.dumps(archives, ensure_ascii=False).replace("</", "<\\/")
    brief_text_json = json.dumps(brief_text, ensure_ascii=False).replace("</", "<\\/")
    wechat_md_json = json.dumps(wechat_md, ensure_ascii=False).replace("</", "<\\/")

    report_tpl = env.get_template("report.html")
    rendered_html = report_tpl.render(
        report=report,
        archives=archives,
        font_css=font_css,
        wechat_qr_data_uri=wechat_qr_data_uri,
        report_json=report_json,
        archives_json=archives_json,
        brief_text_json=brief_text_json,
        wechat_md_json=wechat_md_json,
    )

    daily_file = out_path / f"{report.date_str}.html"
    daily_file.write_text(rendered_html, encoding="utf-8")
    # 首页直接展示最新一期完整日报（侧栏与标签页内置历史归档视图）
    (out_path / "index.html").write_text(rendered_html, encoding="utf-8")

    # 同步导出符合 tinywan-wechat-format 约定的 Markdown 文稿
    (out_path / f"{report.date_str}.md").write_text(wechat_md, encoding="utf-8")
    (out_path / "latest.md").write_text(wechat_md, encoding="utf-8")

    (out_path / "latest.json").write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info("Rendered static site to %s", daily_file)
    return daily_file


def send_dingtalk_markdown(title: str, text: str, timeout: float = 15.0) -> bool:
    """发送钉钉自定义机器人 Markdown 消息，返回是否成功（绝不记录 webhook 或 secret）。"""
    webhook = os.getenv("DINGTALK_WEBHOOK", "").strip()
    if not webhook:
        logger.info("DINGTALK_WEBHOOK not configured; skipped DingTalk markdown message.")
        return False

    secret = os.getenv("DINGTALK_SECRET", "").strip()
    url = webhook
    if secret:
        timestamp = str(round(time.time() * 1000))
        string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
        hmac_code = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        sep = "&" if "?" in webhook else "?"
        url = f"{webhook}{sep}timestamp={timestamp}&sign={sign}"

    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": title,
            "text": text,
        },
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            body = {}
            try:
                body = resp.json()
            except ValueError:
                body = {}
        errcode = body.get("errcode", body.get("code", 0))
        if errcode not in (0, None, "0"):
            errmsg = body.get("errmsg") or body.get("msg") or str(body)
            logger.error("DingTalk rejected message (code=%s): %s", errcode, errmsg)
            return False
        logger.info("Sent DingTalk markdown message [%s] successfully.", title)
        return True
    except Exception as exc:
        # 避免异常文本携带带签名的完整 URL
        logger.error("Failed to send DingTalk markdown message [%s]: %s", title, type(exc).__name__)
        return False


class MultiChannelPublisher:
    """多渠道推送器：按环境变量自动启用钉钉、飞书、企业微信、Telegram。"""

    def __init__(self, timeout: float = 15.0) -> None:
        self.timeout = timeout

    def push_all(self, report: DailyReport, brief_text: str) -> list[str]:
        sent_channels: list[str] = []

        if os.getenv("DINGTALK_WEBHOOK"):
            self._push_dingtalk(report, brief_text)
            sent_channels.append("dingtalk")

        if os.getenv("FEISHU_WEBHOOK"):
            self._push_feishu(brief_text)
            sent_channels.append("feishu")

        if os.getenv("WECOM_WEBHOOK"):
            self._push_wecom(brief_text)
            sent_channels.append("wecom")

        if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
            self._push_telegram(brief_text)
            sent_channels.append("telegram")

        if not sent_channels:
            logger.info("No push webhook configured; skipped external push.")
        return sent_channels

    def _push_dingtalk(self, report: DailyReport, brief_text: str) -> None:
        send_dingtalk_markdown(
            title=f"{report.title} | {report.date_str}",
            text=brief_text.replace("\n", "  \n"),
            timeout=self.timeout,
        )

    def _push_feishu(self, brief_text: str) -> None:
        webhook = os.getenv("FEISHU_WEBHOOK", "").strip()
        secret = os.getenv("FEISHU_SECRET", "").strip()
        payload: dict = {
            "msg_type": "text",
            "content": {"text": brief_text},
        }
        if secret:
            timestamp = str(int(time.time()))
            string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
            hmac_code = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
            payload["timestamp"] = timestamp
            payload["sign"] = base64.b64encode(hmac_code).decode("utf-8")
        self._post_json("feishu", webhook, payload)

    def _push_wecom(self, brief_text: str) -> None:
        webhook = os.getenv("WECOM_WEBHOOK", "").strip()
        payload = {
            "msgtype": "text",
            "text": {"content": brief_text},
        }
        self._post_json("wecom", webhook, payload)

    def _push_telegram(self, brief_text: str) -> None:
        token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": brief_text,
            "disable_web_page_preview": True,
        }
        self._post_json("telegram", url, payload)

    def _post_json(self, channel: str, url: str, payload: dict) -> None:
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload)
                resp.raise_for_status()
                body = {}
                try:
                    body = resp.json()
                except ValueError:
                    body = {}
            errcode = body.get("errcode", body.get("code", 0))
            if errcode not in (0, None, "0"):
                errmsg = body.get("errmsg") or body.get("msg") or str(body)
                logger.error("Push to [%s] rejected by platform (code=%s): %s", channel, errcode, errmsg)
                return
            logger.info("Pushed daily report to [%s] successfully.", channel)
        except Exception as exc:
            logger.error("Failed to push to [%s]: %s", channel, exc)
