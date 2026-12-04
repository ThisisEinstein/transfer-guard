"""多模態 LLM Adapter：支援 AWS Bedrock Converse API 與本機模擬模式。

安全與合規原則：
- 嚴格以 RateLimiter 限制 Bedrock 請求頻率（預設間隔 >= 1.15 秒，符合 <= 1 RPS 規定）。
- 絕不在日誌或錯誤訊息中輸出原始圖片 bytes/base64 或任何 AWS 憑證。
- Bedrock model ID 由環境變數 BEDROCK_MODEL_ID 指定，不寫死不存在的模型。
"""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from typing import Any

try:
    import boto3  # type: ignore
except ImportError:  # pragma: no cover
    boto3 = None

from backend.storage import OPEN_GREETING, TALK_TEMPLATES

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)
_DATA_URL_RE = re.compile(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", re.DOTALL)

# 與 prototype/index.html 的 SHOTS.*.mock 對齊，確保離線模擬結果完全一致
MOCK_SHOTS: dict[str, dict[str, Any]] = {
    "loan": {
        "readable": True,
        "hits": [
            {"id": "F2", "quote": "在忙嗎，有件事想拜託你", "img": 0},
            {"id": "G4", "quote": "［語音通話］無回應", "img": 0},
            {"id": "F1", "quote": "周轉 3 萬應急", "img": 0},
            {"id": "F4", "quote": "後天一定還你", "img": 0},
            {"id": "G4", "quote": "我現在不方便講電話", "img": 0},
            {"id": "F5", "quote": "是我朋友的戶頭", "img": 0},
        ],
        "legit_signals": [],
        "urls": [],
        "accounts": ["700-****-3388"],
        "amount_match": "對話中的帳號與本次收款帳號相同，惟對方表示該帳戶屬第三人",
        "summary": "對話呈現熟人臨時借款、不便通話，並要求轉入第三人帳戶，與帳號遭盜用之借錢詐騙手法相符。建議先以原有電話向本人查證。",
    },
    "invest": {
        "readable": True,
        "hits": [
            {"id": "I1", "quote": "保證獲利 30%", "img": 0},
            {"id": "I2", "quote": "林老師帶單的標的", "img": 0},
            {"id": "G1", "quote": "不要跟家人講", "img": 0},
            {"id": "I3", "quote": "先下載老師的交易 APP", "img": 0},
            {"id": "G3", "quote": "名額只剩 3 位", "img": 0},
        ],
        "legit_signals": [],
        "urls": ["https://vipstock-tw.example/app"],
        "accounts": ["013-****-0937"],
        "amount_match": "對話中的帳號與本次收款帳號相同",
        "summary": "對話出現保證獲利、老師帶單、要求保密及限時名額等特徵，與假投資手法相符。建議暫緩轉帳，並先撥打 165 反詐騙專線查證。",
    },
    "police": {
        "readable": True,
        "hits": [
            {"id": "P2", "quote": "您的帳戶涉及一起洗錢案件", "img": 0},
            {"id": "P3", "quote": "本案偵查不公開", "img": 0},
            {"id": "G1", "quote": "請勿告知任何人，包括銀行行員與家人", "img": 0},
            {"id": "P3", "quote": "法院監管帳戶", "img": 0},
            {"id": "G2", "quote": "銀行問起就說是要付房子頭期款", "img": 0},
        ],
        "legit_signals": [],
        "urls": [],
        "accounts": ["812-****-4410"],
        "amount_match": "對話中的帳號與本次收款帳號相同",
        "summary": "一般而言，檢警機關不會透過 LINE 辦案，亦不會要求將款項轉入監管帳戶。本對話與假檢警詐騙手法相符，建議立即停止轉帳，並撥打 165 反詐騙專線查證。",
    },
    "rent": {
        "readable": True,
        "hits": [],
        "legit_signals": [
            "金額與帳號均沿用先前往來紀錄",
            "內容為一般租屋事務，無催促或保密要求",
        ],
        "urls": [],
        "accounts": [],
        "amount_match": "對話金額 32,000 與本次轉帳一致",
        "summary": "對話內容為一般房租提醒，未發現常見詐騙話術。",
    },
}


class RateLimiter:
    """執行緒安全之節流器，確保 Bedrock 請求維持 <= 1 RPS。"""

    def __init__(self, min_interval_sec: float = 1.15):
        self.min_interval_sec = max(1.0, float(min_interval_sec))
        self._lock = threading.Lock()
        self._last_ts = 0.0

    def acquire(self) -> float:
        """等待至滿足最小間隔並回傳實際休眠秒數。"""
        with self._lock:
            now = time.monotonic()
            wait_sec = self.min_interval_sec - (now - self._last_ts)
            slept = 0.0
            if wait_sec > 0 and self._last_ts > 0:
                time.sleep(wait_sec)
                slept = wait_sec
            self._last_ts = time.monotonic()
            return slept


_GLOBAL_LIMITER: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    global _GLOBAL_LIMITER
    interval = float(os.environ.get("BEDROCK_MIN_INTERVAL_SEC", "1.15") or "1.15")
    if _GLOBAL_LIMITER is None or _GLOBAL_LIMITER.min_interval_sec != max(1.0, interval):
        _GLOBAL_LIMITER = RateLimiter(interval)
    return _GLOBAL_LIMITER


def _strip_trailing_commas(text: str) -> str:
    return re.sub(r",\s*([}\]])", r"\1", text)


def _repair_unescaped_quotes(text: str) -> str:
    """修復 JSON 字串值內部未跳脫的半形雙引號。"""
    out: list[str] = []
    in_str = False
    escaped = False
    n = len(text)
    for i, ch in enumerate(text):
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_str:
            out.append(ch)
            escaped = True
            continue
        if ch == '"':
            if not in_str:
                in_str = True
                out.append(ch)
                continue
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            next_ch = text[j] if j < n else ""
            is_closing = False
            if next_ch in {"", ":", "}", "]"}:
                is_closing = True
            elif next_ch == ",":
                k = j + 1
                while k < n and text[k] in " \t\r\n":
                    k += 1
                after_comma = text[k] if k < n else ""
                is_closing = after_comma in {'"', "{", "[", "-", "t", "f", "n"} or after_comma.isdigit()
            if is_closing:
                in_str = False
                out.append(ch)
            else:
                out.append('\\"')
            continue
        out.append(ch)
    return "".join(out)


def extract_json_object(text: str) -> dict[str, Any]:
    """從模型輸出字串容錯擷取 JSON 物件（支援 markdown fence、尾隨雜訊與未跳脫引號）。"""
    raw = str(text or "").strip()
    fence = _CODE_FENCE_RE.search(raw)
    if fence:
        raw = fence.group(1).strip()
    start = raw.find("{")
    if start < 0:
        raise ValueError("模型回應中找不到有效的 JSON 物件")
    candidate = raw[start:]
    decoder = json.JSONDecoder(strict=False)
    for attempt in (
        candidate,
        _strip_trailing_commas(candidate),
        _strip_trailing_commas(_repair_unescaped_quotes(_strip_trailing_commas(candidate))),
    ):
        try:
            parsed, _ = decoder.raw_decode(attempt)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    end = candidate.rfind("}")
    if end > 0:
        sliced = candidate[: end + 1]
        for attempt in (sliced, _strip_trailing_commas(_repair_unescaped_quotes(_strip_trailing_commas(sliced)))):
            try:
                parsed = json.loads(attempt, strict=False)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    raise ValueError("模型回應中找不到有效的 JSON 物件")


def _detect_image_format(raw_bytes: bytes, declared_fmt: str = "") -> str:
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if raw_bytes.startswith(b"GIF87a") or raw_bytes.startswith(b"GIF89a"):
        return "gif"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "webp"
    fmt = declared_fmt.lower().replace("jpg", "jpeg")
    if fmt in {"jpeg", "png", "gif", "webp"}:
        return fmt
    return "jpeg"


def parse_image_payload(item: str | bytes) -> tuple[bytes, str]:
    """解析 data URL、base64 字串或 bytes，回傳 (raw_bytes, format)。"""
    if isinstance(item, (bytes, bytearray)):
        raw = bytes(item)
        return raw, _detect_image_format(raw)
    text = str(item or "").strip()
    declared = ""
    match = _DATA_URL_RE.match(text)
    if match:
        declared = match.group(1)
        b64_part = match.group(2)
    else:
        b64_part = text
    raw = base64.b64decode(b64_part, validate=False)
    if not raw:
        raise ValueError("圖片資料為空")
    return raw, _detect_image_format(raw, declared)


def _normalize_ai_result(data: dict[str, Any]) -> dict[str, Any]:
    """統一 AI 回傳 JSON 結構，缺漏欄位補上安全預設值。"""
    hits = []
    for h in data.get("hits") or []:
        if not isinstance(h, dict) or not h.get("id"):
            continue
        item: dict[str, Any] = {
            "id": str(h["id"]).strip(),
            "quote": str(h.get("quote", ""))[:40],
            "img": int(h.get("img", 0)) if isinstance(h.get("img"), (int, float)) else 0,
        }
        if h.get("evidence") in {"文字", "畫面元素"}:
            item["evidence"] = h["evidence"]
        bbox = h.get("bbox")
        if isinstance(bbox, list) and len(bbox) == 4:
            item["bbox"] = bbox
        box = h.get("box")
        if isinstance(box, list) and len(box) == 4:
            item["box"] = box
        hits.append(item)
    transcript = []
    for t in data.get("transcript") or []:
        if isinstance(t, dict) and t.get("text"):
            transcript.append({
                "img": int(t.get("img", 0)) if isinstance(t.get("img"), (int, float)) else 0,
                "speaker": str(t.get("speaker", "")),
                "text": str(t.get("text", ""))[:200],
            })
    return {
        "readable": bool(data.get("readable", True)),
        "channel": str(data.get("channel") or ""),
        "transcript": transcript,
        "hits": hits,
        "legit_signals": [str(x) for x in (data.get("legit_signals") or []) if x],
        "urls": [str(x) for x in (data.get("urls") or []) if x],
        "accounts": [str(x) for x in (data.get("accounts") or []) if x],
        "amount_match": str(data.get("amount_match") or ""),
        "summary": str(data.get("summary") or ""),
    }


class BedrockLLMClient:
    """使用 AWS Bedrock Converse API 呼叫多模態模型。"""

    mode = "bedrock"

    def __init__(
        self,
        model_id: str | None = None,
        region_name: str | None = None,
        limiter: RateLimiter | None = None,
        client: Any = None,
    ):
        if boto3 is None and client is None:
            raise RuntimeError("尚未安裝 boto3，無法連線 AWS Bedrock")
        self.model_id = (model_id or os.environ.get("BEDROCK_MODEL_ID", "")).strip()
        if not self.model_id:
            raise RuntimeError("尚未設定 BEDROCK_MODEL_ID，請先執行 scripts/check_bedrock.py 確認可用模型")
        self.region_name = (region_name or os.environ.get("AWS_REGION", "us-east-1")).strip() or "us-east-1"
        self.limiter = limiter or get_rate_limiter()
        self._client = client or boto3.client("bedrock-runtime", region_name=self.region_name)
        # v0.2：預設用 tool use 取得結構化輸出；模型或帳號不支援時自動降級（不影響服務）
        self.use_tool = os.environ.get("BEDROCK_USE_TOOL", "true").strip().lower() not in {"0", "false", "no"}
        self.use_cache = os.environ.get("BEDROCK_PROMPT_CACHE", "true").strip().lower() not in {"0", "false", "no"}
        self.last_path = ""  # 最近一次實際走的路徑：tool+cache / tool / text（寫進 trace 方便除錯）

    @staticmethod
    def _error_code(exc: Exception) -> str:
        resp = getattr(exc, "response", None) or {}
        return str((resp.get("Error") or {}).get("Code") or type(exc).__name__)

    def _converse_tool(
        self,
        content_blocks: list[dict[str, Any]],
        system_text: str,
        tool_spec: dict[str, Any],
        max_tokens: int = 3000,
    ) -> dict[str, Any]:
        """以 toolChoice 強制模型呼叫指定工具，回傳工具輸入（已是 dict，不需解析 JSON 文字）。"""
        tool_name = tool_spec["toolSpec"]["name"]
        last_err: Exception | None = None
        for attempt in range(2):
            system_blocks: list[dict[str, Any]] = [{"text": system_text}]
            if self.use_cache:
                system_blocks.append({"cachePoint": {"type": "default"}})
            self.limiter.acquire()
            try:
                response = self._client.converse(
                    modelId=self.model_id,
                    system=system_blocks,
                    messages=[{"role": "user", "content": content_blocks}],
                    toolConfig={"tools": [tool_spec], "toolChoice": {"tool": {"name": tool_name}}},
                    inferenceConfig={"maxTokens": max_tokens},
                )
            except Exception as exc:  # noqa: BLE001
                code = self._error_code(exc)
                if code == "ValidationException" and self.use_cache:
                    # 模型不支援 prompt cache：關掉快取再試一次
                    self.use_cache = False
                    last_err = exc
                    continue
                raise
            blocks = response.get("output", {}).get("message", {}).get("content", [])
            for blk in blocks:
                if isinstance(blk, dict) and "toolUse" in blk:
                    data = blk["toolUse"].get("input")
                    if isinstance(data, dict):
                        self.last_path = "tool+cache" if self.use_cache else "tool"
                        return data
            # 沒有呼叫工具：嘗試從文字中撈 JSON
            text_parts = [blk["text"] for blk in blocks if isinstance(blk, dict) and "text" in blk]
            try:
                self.last_path = "tool(text)"
                return extract_json_object("\n".join(text_parts))
            except (ValueError, json.JSONDecodeError) as exc:
                last_err = exc
        assert last_err is not None
        raise last_err

    def _converse_json(self, content_blocks: list[dict[str, Any]], max_tokens: int = 1200) -> dict[str, Any]:
        last_err: Exception | None = None
        for attempt in range(2):
            blocks = content_blocks
            if attempt == 1:
                blocks = list(content_blocks) + [
                    {"text": "注意：上一次回應不是合法 JSON。請只輸出單一合法 JSON 物件，字串值內禁止出現未跳脫的半形雙引號 \"。"}
                ]
            self.limiter.acquire()
            response = self._client.converse(
                modelId=self.model_id,
                messages=[{"role": "user", "content": blocks}],
                inferenceConfig={"maxTokens": max_tokens},
            )
            msg_content = response.get("output", {}).get("message", {}).get("content", [])
            text_parts = [blk["text"] for blk in msg_content if isinstance(blk, dict) and "text" in blk]
            try:
                return extract_json_object("\n".join(text_parts))
            except (ValueError, json.JSONDecodeError) as exc:
                last_err = exc
        assert last_err is not None
        raise last_err

    def analyze_screenshots(
        self,
        prompt: str,
        images: list[str | bytes],
        demo_keys: list[str] | None = None,
        system: str | None = None,
        tool: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """讀圖萃取證據。

        給了 system 與 tool 時走 v0.2 路徑（system prompt + tool use，prompt 為交易資訊）；
        否則走舊的單一文字 prompt + JSON 解析路徑。tool 路徑失敗會自動降級，服務不中斷。
        """
        del demo_keys  # Bedrock 永遠實際讀圖推論
        if not images:
            raise ValueError("至少需要提供 1 張截圖")
        blocks: list[dict[str, Any]] = []
        for item in images[:3]:
            raw_bytes, fmt = parse_image_payload(item)
            blocks.append({"image": {"format": fmt, "source": {"bytes": raw_bytes}}})
        if system and tool and self.use_tool:
            try:
                parsed = self._converse_tool(blocks + [{"text": prompt}], system, tool)
                return _normalize_ai_result(parsed)
            except Exception as exc:  # noqa: BLE001
                # tool use 不可用：記下原因後降級為文字 JSON（system 內容併入 prompt）
                self.use_tool = False
                self.last_path = f"text(fallback:{self._error_code(exc)})"
        full_prompt = f"{system}\n\n{prompt}" if system else prompt
        if system:
            full_prompt += (
                "\n只輸出一個 JSON 物件，不要其他文字，欄位：readable, channel, transcript[{img,speaker,text}], "
                "hits[{id,quote,evidence,img,bbox}], legit_signals[], urls[], accounts[], amount_match, summary。"
                "字串值內禁止使用半形雙引號（改用全形「」）。"
            )
        parsed = self._converse_json(blocks + [{"text": full_prompt}], max_tokens=3000)
        if not self.last_path.startswith("text"):
            self.last_path = "text"
        return _normalize_ai_result(parsed)

    def generate_talk_script(self, case_info: dict[str, Any]) -> dict[str, Any]:
        ev = case_info.get("ev") or {}
        flags_desc = "；".join(
            f"「{f.get('q', '')}」({f.get('r', '')})" for f in (ev.get("flags") or [])
        )
        prompt = (
            "你是銀行的防詐關懷專員訓練教練。根據下面這筆被系統攔下的轉帳，"
            "寫一段行員打電話給客戶時的關懷話術：語氣溫和、關心而非質問，不要指控客戶，"
            "問題要能讓客戶自己察覺不對勁。\n"
            f"案件：轉帳 NT${case_info.get('amt', 0)} 給「{case_info.get('payee', '')}」，"
            f"疑似類型 {case_info.get('type', '其他')}，風險 {case_info.get('score', 0)} 分。\n"
            f"命中樣態：{'、'.join(ev.get('pats') or [])}\n"
            f"判斷依據：{'；'.join(ev.get('reasons') or [])}\n"
            f"對話中的可疑語句：{flags_desc}\n"
            f"快問快答：{'；'.join(ev.get('qwhy') or [])}\n"
            '只輸出 JSON：{"open":"開場白，50字內","qs":["提問1","提問2","提問3"],"close":"收尾建議，50字內"}，繁體中文。'
        )
        parsed = self._converse_json([{"text": prompt}], max_tokens=600)
        qs = [str(x) for x in (parsed.get("qs") or [])[:4] if x]
        return {
            "open": str(parsed.get("open") or OPEN_GREETING),
            "qs": qs or TALK_TEMPLATES["其他"][0],
            "close": str(parsed.get("close") or TALK_TEMPLATES["其他"][1]),
        }


class MockLLMClient:
    """本機模擬 AI 客戶端，無需 AWS 憑證即可完整測試前後端流程。"""

    mode = "mock"
    model_id = "mock-simulator"
    last_path = "mock"

    def analyze_screenshots(
        self,
        prompt: str,
        images: list[str | bytes],
        demo_keys: list[str] | None = None,
        system: str | None = None,
        tool: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del prompt, system, tool
        if demo_keys:
            first_key = demo_keys[0]
            if first_key in MOCK_SHOTS:
                return _normalize_ai_result(MOCK_SHOTS[first_key])
        if not images:
            raise ValueError("未提供截圖")
        raise RuntimeError("目前後端為模擬模式（未設定 Bedrock），僅支援內建示範截圖或改用快問快答。")

    def generate_talk_script(self, case_info: dict[str, Any]) -> dict[str, Any]:
        scam_type = str(case_info.get("type") or "其他")
        qs, close = TALK_TEMPLATES.get(scam_type, TALK_TEMPLATES["其他"])
        return {"open": OPEN_GREETING, "qs": list(qs), "close": close}


def get_llm_client() -> BedrockLLMClient | MockLLMClient:
    """依 LLM_PROVIDER（auto / bedrock / mock）取得對應的 LLM 客戶端。"""
    provider = os.environ.get("LLM_PROVIDER", "auto").strip().lower()
    model_id = os.environ.get("BEDROCK_MODEL_ID", "").strip()
    if provider == "mock":
        return MockLLMClient()
    if provider == "bedrock":
        return BedrockLLMClient(model_id=model_id)
    if boto3 is not None and model_id:
        return BedrockLLMClient(model_id=model_id)
    return MockLLMClient()
