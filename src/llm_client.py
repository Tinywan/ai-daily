from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


class LLMClient:
    """轻量 OpenAI 兼容协议客户端（适配 DeepSeek / 百炼 / OpenAI / Gemini 等）。"""

    def __init__(
        self,
        api_base: str,
        api_key: str,
        model: str,
        timeout: float = 90.0,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.api_base and self.model)

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> Any:
        if not self.enabled:
            raise RuntimeError("LLM API is not configured (missing LLM_API_KEY).")

        url = f"{self.api_base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = data["choices"][0]["message"]["content"]
        return self._parse_json(content)

    @staticmethod
    def _parse_json(text: str) -> Any:
        raw = (text or "").strip()
        fence = JSON_FENCE_RE.search(raw)
        if fence:
            raw = fence.group(1).strip()

        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            # 尝试截取最外层的 {} 或 []
            start_obj = raw.find("{")
            start_arr = raw.find("[")
            starts = [idx for idx in (start_obj, start_arr) if idx != -1]
            if not starts:
                raise
            start = min(starts)
            end_char = "}" if raw[start] == "{" else "]"
            end = raw.rfind(end_char)
            if end <= start:
                raise
            return json.loads(raw[start : end + 1])
