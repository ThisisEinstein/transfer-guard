"""轉帳守門員核心服務編排層。

負責串接 scoring.py 評分引擎、165 涉詐網址比對、Bedrock/Mock LLM 客戶端、
Textract 紅框定位、SNS 守護人通知與案件紀錄存取。
"""
from __future__ import annotations

import os
import re
import struct
from dataclasses import asdict
from typing import Any

from backend.aws_extras import locate_quotes_with_textract, notify_guardian_sns
from backend.llm_client import get_llm_client, parse_image_payload
from backend.storage import CASE_EXAMPLES, DEFAULT_USER_AVG, compute_kpis, get_case_store, resolve_payee
from backend.url_checker import URLChecker
from backend.case_library import find_similar
from scoring.scoring import (
    build_screenshot_prompt,
    build_system_prompt,
    build_tool_spec,
    build_user_prompt,
    evaluate_signals,
    final_score,
    load_rules,
    verify_hits,
)

_RULES = load_rules()
_SIGNALS_BY_ID = {s["id"]: s for s in _RULES["signals"]}
_QUIZ_BY_KEY = {q["key"]: q for q in _RULES["quiz"]}
_SYSTEM_PROMPT = build_system_prompt(_RULES)
_TOOL_SPEC = build_tool_spec(_RULES)
_QUIZ_REASONS = {
    "secret": "對方要求保密",
    "auth": "對方自稱公務機關或客服",
    "profit": "對方保證獲利或要求先行付款",
}


def _trace_step(title: str, note: str, status: str = "ok") -> dict[str, str]:
    return {"title": title, "note": note, "status": status}


def _get_image_dimensions(raw_bytes: bytes) -> tuple[int, int] | None:
    """純標準函式庫讀取 PNG / JPEG / GIF / WebP 圖片寬高，失敗回傳 None。"""
    if len(raw_bytes) >= 24 and raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", raw_bytes[16:24])
        return (w, h) if w > 0 and h > 0 else None
    if len(raw_bytes) >= 10 and raw_bytes[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", raw_bytes[6:10])
        return (w, h) if w > 0 and h > 0 else None
    if len(raw_bytes) >= 30 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        chunk = raw_bytes[12:16]
        if chunk == b"VP8X":
            w = 1 + int.from_bytes(raw_bytes[24:27], "little")
            h = 1 + int.from_bytes(raw_bytes[27:30], "little")
            return (w, h)
        if chunk == b"VP8 " and len(raw_bytes) >= 30:
            w = struct.unpack("<H", raw_bytes[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", raw_bytes[28:30])[0] & 0x3FFF
            return (w, h) if w > 0 and h > 0 else None
        if chunk == b"VP8L" and len(raw_bytes) >= 25:
            bits = struct.unpack("<I", raw_bytes[21:25])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return (w, h)
    if raw_bytes.startswith(b"\xff\xd8"):
        pos = 2
        n = len(raw_bytes)
        while pos + 4 <= n:
            if raw_bytes[pos] != 0xFF:
                pos += 1
                continue
            while pos < n and raw_bytes[pos] == 0xFF:
                pos += 1
            if pos >= n:
                break
            marker = raw_bytes[pos]
            pos += 1
            if marker in (0x00, 0x01, 0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
                continue
            if pos + 2 > n:
                break
            seg_len = struct.unpack(">H", raw_bytes[pos : pos + 2])[0]
            if seg_len < 2 or pos + seg_len > n:
                break
            if (0xC0 <= marker <= 0xCF) and marker not in (0xC4, 0xC8, 0xCC) and pos + 7 <= n:
                h, w = struct.unpack(">HH", raw_bytes[pos + 3 : pos + 7])
                return (w, h) if w > 0 and h > 0 else None
            pos += seg_len
    return None


def _scale_quad_to_unit(vals: tuple[float, float, float, float], dims: tuple[int, int] | None) -> tuple[float, float, float, float] | None:
    x1, y1, a, b = vals
    mx = max(x1, y1, a, b)
    if mx <= 1.0:
        return x1, y1, a, b
    if mx <= 100.0 and (max(x1, a) <= 100.5 and max(y1, b) <= 100.5):
        return x1 / 100.0, y1 / 100.0, a / 100.0, b / 100.0
    if dims and dims[0] > 0 and dims[1] > 0:
        img_w, img_h = dims
        return x1 / img_w, y1 / img_h, a / img_w, b / img_h
    return None


def _normalize_box(box: Any, dims: tuple[int, int] | None) -> list[float] | None:
    """將模型輸出的 box [x, y, w, h]（0-1 比例、0-100 百分比或像素座標）正規化為 [0, 1]。"""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        return None
    try:
        raw = tuple(float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if raw[2] <= 0 or raw[3] <= 0:
        return None
    scaled = _scale_quad_to_unit(raw, dims)  # type: ignore[arg-type]
    if scaled is None:
        return None
    x, y, w, h = scaled
    x = max(0.0, min(1.0, x))
    y = max(0.0, min(1.0, y))
    w = max(0.0, min(1.0 - x, w))
    h = max(0.0, min(1.0 - y, h))
    if w <= 0 or h <= 0:
        return None
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def _normalize_xyxy_to_xywh(bbox: Any, dims: tuple[int, int] | None) -> list[float] | None:
    """將模型輸出的 bbox [x1, y1, x2, y2] 轉為標準 [x, y, w, h]（0-1 比例）。"""
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        raw = tuple(float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    scaled = _scale_quad_to_unit(raw, dims)  # type: ignore[arg-type]
    if scaled is None:
        return None
    x1, y1, x2, y2 = scaled
    if x2 > x1 and y2 > y1:
        x1 = max(0.0, min(1.0, x1))
        y1 = max(0.0, min(1.0, y1))
        x2 = max(0.0, min(1.0, x2))
        y2 = max(0.0, min(1.0, y2))
        w, h = x2 - x1, y2 - y1
        if w > 0 and h > 0:
            return [round(x1, 4), round(y1, 4), round(w, 4), round(h, 4)]
    return _normalize_box(bbox, dims)


def _match_payee_account(payee_account: str, extracted_accounts: list[str]) -> str:
    if not extracted_accounts:
        return "截圖中未發現帳號"
    digits_match = re.search(r"(\d{3,4})$", payee_account or "")
    if not digits_match:
        return f"截圖中偵測到 {len(extracted_accounts)} 組帳號，本次收款帳號未提供末碼可供比對"
    tail = digits_match.group(1)
    for acc in extracted_accounts:
        only_digits = re.sub(r"\D", "", str(acc))
        if only_digits.endswith(tail):
            return "截圖中的帳號與本次收款帳號一致"
    return "截圖中的帳號與本次收款帳號不同"


def handle_health() -> dict[str, Any]:
    """回傳後端健康狀態、目前啟用的 LLM 模式與 165 清單來源（不含任何機密）。"""
    client = get_llm_client()
    checker = URLChecker.from_env()
    store = get_case_store()
    return {
        "ok": True,
        "mode": client.mode,
        "model_id": getattr(client, "model_id", ""),
        "url_source": checker.source,
        "url_count": len(checker.domains),
        "storage": store.backend_name,
        "textract_enabled": os.environ.get("ENABLE_TEXTRACT", "").strip().lower() in {"1", "true", "yes"},
        "sns_enabled": bool(os.environ.get("SNS_TOPIC_ARN", "").strip()),
        "rules_version": _RULES.get("version", "0.1.0"),
    }


def handle_precheck(payload: dict[str, Any]) -> dict[str, Any]:
    """執行交易與收款帳戶事前風險檢查。"""
    payee = resolve_payee(payload)
    amount = int(payload.get("amount", 0))
    if amount <= 0:
        raise ValueError("轉帳金額必須大於 0")
    avg_amount = int(payload.get("avg_amount", DEFAULT_USER_AVG))
    sent_24h = int(payload.get("sent_24h", 0))
    hour = int(payload.get("hour", 12))
    pre = precheck_result = __precheck(payee, amount, avg_amount, sent_24h, hour)
    data = asdict(precheck_result)
    data["trigger"] = pre.trigger
    data["payee_name"] = payee.name
    data["payee_account"] = payee.account
    return data


def __precheck(payee, amount: int, avg_amount: int, sent_24h: int, hour: int):
    from scoring.scoring import precheck

    return precheck(_RULES, payee, amount, avg_amount, sent_24h=sent_24h, hour=hour)


def handle_analyze(payload: dict[str, Any]) -> dict[str, Any]:
    """執行完整多模態截圖防詐分析流程（不保存截圖原圖）。"""
    payee = resolve_payee(payload)
    amount = int(payload.get("amount", 0))
    if amount <= 0:
        raise ValueError("轉帳金額必須大於 0")
    memo = str(payload.get("memo") or "")
    avg_amount = int(payload.get("avg_amount", DEFAULT_USER_AVG))
    sent_24h = int(payload.get("sent_24h", 0))
    hour = int(payload.get("hour", 12))
    images = list(payload.get("images") or [])
    demo_keys = list(payload.get("demo_keys") or [])
    notify_guardian = bool(payload.get("notify_guardian", True))

    pre = __precheck(payee, amount, avg_amount, sent_24h, hour)
    client = get_llm_client()
    checker = URLChecker.from_env()
    trace: list[dict[str, str]] = []

    n_images = max(1, len(images))
    user_prompt = build_user_prompt(payee.name, payee.account, amount, memo, n_images)
    ai = client.analyze_screenshots(
        user_prompt,
        images,
        demo_keys=demo_keys,
        system=_SYSTEM_PROMPT,
        tool=_TOOL_SPEC,
    )
    if not ai.get("readable", True):
        return {
            "readable": False,
            "error_code": "unreadable",
            "mode": client.mode,
            "message": "系統無法辨識截圖中的對話內容，請改上傳較清晰之截圖，或改以「快問快答」進行評估。",
        }

    raw_hits = [h for h in (ai.get("hits") or []) if h.get("id") in _SIGNALS_BY_ID]
    # 引用驗證：文字類證據必須真的出現在 AI 的轉錄中，擋掉幻覺造成的誤報
    raw_hits, dropped_hits = verify_hits(raw_hits, ai.get("transcript"))
    raw_hits = raw_hits[:12]
    ai["hits"] = raw_hits
    unique_hit_count = len({h["id"] for h in raw_hits})
    legit_signals = ai.get("legit_signals") or []
    path_note = getattr(client, "last_path", "") or client.mode
    trace.append(
        _trace_step(
            f"讀取對話截圖並轉錄 {len(ai.get('transcript') or [])} 則訊息，逐項檢查 {len(_SIGNALS_BY_ID) - 1} 個詐騙特徵",
            f"命中 {unique_hit_count} 個特徵、{len(legit_signals)} 個正常跡象（{client.mode}／{path_note}）",
        )
    )
    if dropped_hits:
        trace.append(
            _trace_step(
                "引用驗證（擋掉 AI 幻覺）",
                f"剔除 {len(dropped_hits)} 項在截圖中找不到原文的證據：" + "、".join(h["id"] for h in dropped_hits),
            )
        )

    # 比對 165 涉詐網址清單
    urls = [u for u in (ai.get("urls") or []) if u]
    matched_urls = checker.check_urls(urls)
    hits_with_tools = list(raw_hits)
    for u in matched_urls:
        hits_with_tools.append({"id": "U1", "quote": u, "tool": True, "img": 0})
    if not urls:
        url_note = "截圖中未發現網址"
    elif matched_urls:
        url_note = f"已比對 {len(urls)} 個網址，符合清單 {len(matched_urls)} 個：{'、'.join(matched_urls)}"
    else:
        url_note = f"已比對 {len(urls)} 個網址，符合清單 0 個"
    trace.append(_trace_step("比對 165 涉詐網址清單", url_note))

    # 比對收款帳戶
    acct_note = _match_payee_account(payee.account, ai.get("accounts") or [])
    trace.append(_trace_step("比對收款帳戶", f"{acct_note}；收款帳戶風險 {pre.acct} 分"))

    # 解析上傳圖片尺寸（供座標正規化與選用 Textract 使用，不保存圖片）
    raw_bytes_list: list[bytes] = []
    dims_list: list[tuple[int, int] | None] = []
    if images and not demo_keys:
        for item in images[:3]:
            try:
                raw_bytes, _ = parse_image_payload(item)
                raw_bytes_list.append(raw_bytes)
                dims_list.append(_get_image_dimensions(raw_bytes))
            except Exception:
                dims_list.append(None)

    # Textract 精準座標（僅在有設定 ENABLE_TEXTRACT=true 且非示範圖時嘗試）
    if raw_bytes_list and os.environ.get("ENABLE_TEXTRACT", "").strip().lower() in {"1", "true", "yes"}:
        hits_with_tools, used_textract = locate_quotes_with_textract(raw_bytes_list, hits_with_tools)
        if used_textract:
            trace.append(_trace_step("Amazon Textract 定位關鍵語句座標", "已取得截圖文字精準方框座標"))

    # 統一正規化所有紅框座標為 [0, 1] 的 [x, y, w, h] 比例（優先採用無歧義的 bbox [x1,y1,x2,y2]）
    for h in hits_with_tools:
        idx = int(h.get("img", 0)) if isinstance(h.get("img"), (int, float)) else 0
        dims = dims_list[idx] if 0 <= idx < len(dims_list) else (dims_list[0] if dims_list else None)
        if h.get("box_source") == "textract" and h.get("box") is not None:
            h["box"] = _normalize_box(h.get("box"), dims)
        elif h.get("bbox") is not None:
            h["box"] = _normalize_xyxy_to_xywh(h.get("bbox"), dims)
        elif h.get("box") is not None:
            h["box"] = _normalize_box(h.get("box"), dims)

    # 比對樣態規則與計算分數
    ev = evaluate_signals(_RULES, [h["id"] for h in hits_with_tools])
    pat_note = (
        "符合：" + "、".join(f"{p['name']}（{'高危' if p['level'] == 'high' else '可疑'}）" for p in ev.patterns)
        if ev.patterns
        else "未符合任何詐騙樣態"
    )
    trace.append(_trace_step("比對詐騙樣態規則", pat_note))

    real_cases = find_similar(ev.scam_type, [h["id"] for h in hits_with_tools]) if ev.patterns else []
    cases = CASE_EXAMPLES.get(ev.scam_type, [])
    if real_cases:
        case_note = f"從 165 真實案例庫找到 {len(real_cases)} 則相近案例：" + "、".join(c["id"] for c in real_cases)
    else:
        case_note = f"檢得 {len(cases)} 則「{ev.scam_type}」示意案例" if cases else "無對應之案例類型"
    trace.append(_trace_step("檢索類似案例", case_note))

    final = final_score(_RULES, pre, ev, legit_count=len(legit_signals))
    trace.append(_trace_step("計算風險分數", f"對話內容 {final.content} 分；樣態下限 {final.floor}"))

    flags = [
        {
            "id": h["id"],
            "quote": h.get("quote", ""),
            "reason": _SIGNALS_BY_ID[h["id"]]["label"],
            "tool": bool(h.get("tool", False)),
            "img": h.get("img", 0),
            "box": h.get("box"),
            "box_source": h.get("box_source", "llm"),
        }
        for h in hits_with_tools
        if h.get("id") in _SIGNALS_BY_ID
    ]

    guardian_info: dict[str, Any] = {"sent": False, "channel": "none"}
    if final.level == "高" and notify_guardian:
        guardian_info = notify_guardian_sns(
            {
                "payee": payee.name,
                "amount": amount,
                "level": final.level,
                "score": final.score,
                "scam_type": final.scam_type,
                "summary": ai.get("summary", ""),
            }
        )

    pre_dict = asdict(pre)
    pre_dict["trigger"] = pre.trigger

    return {
        "readable": True,
        "mode": client.mode,
        "pre": pre_dict,
        "ai": ai,
        "hits": hits_with_tools,
        "flags": flags,
        "patterns": ev.patterns,
        "score": final.score,
        "weighted": final.weighted,
        "floor": final.floor,
        "content": final.content,
        "level": final.level,
        "escalations": final.escalations,
        "scam_type": final.scam_type,
        "trace": trace,
        "summary": ai.get("summary", ""),
        "cases": cases,
        "real_cases": real_cases,
        "dropped_hits": dropped_hits,
        "guardian": guardian_info,
    }


def handle_analyze_quiz(payload: dict[str, Any]) -> dict[str, Any]:
    """處理快問快答（3 題）風控評估。"""
    payee = resolve_payee(payload)
    amount = int(payload.get("amount", 0))
    if amount <= 0:
        raise ValueError("轉帳金額必須大於 0")
    avg_amount = int(payload.get("avg_amount", DEFAULT_USER_AVG))
    sent_24h = int(payload.get("sent_24h", 0))
    hour = int(payload.get("hour", 12))
    answers = payload.get("answers") or {}

    pre = __precheck(payee, amount, avg_amount, sent_24h, hour)
    hit_ids: list[str] = []
    qwhy: list[str] = []
    extra = 0
    unsure_pts = int(_RULES.get("quiz_unsure_points", 12))
    for key, q_def in _QUIZ_BY_KEY.items():
        val = answers.get(key)
        if val == "y":
            hit_ids.append(q_def["yes_signal"])
            qwhy.append(_QUIZ_REASONS.get(key, key))
        elif val == "u":
            extra += unsure_pts
            qwhy.append(f"{_QUIZ_REASONS.get(key, key)}（不確定）")

    ev = evaluate_signals(_RULES, hit_ids, extra_points=extra)
    final = final_score(_RULES, pre, ev, legit_count=0)

    trace = [
        _trace_step("彙整快問快答", f"對話內容 {ev.content} 分"),
        _trace_step(
            "比對詐騙樣態規則",
            "符合：" + "、".join(p["name"] for p in ev.patterns) if ev.patterns else "未符合任何詐騙樣態",
        ),
        _trace_step("計算風險分數", f"風險分數 {final.score} 分（{final.level}風險）"),
    ]
    pre_dict = asdict(pre)
    pre_dict["trigger"] = pre.trigger

    return {
        "mode": "rules",
        "pre": pre_dict,
        "ai": None,
        "hits": [{"id": hid} for hid in hit_ids],
        "flags": [],
        "qwhy": qwhy,
        "patterns": ev.patterns,
        "score": final.score,
        "weighted": final.weighted,
        "floor": final.floor,
        "content": final.content,
        "level": final.level,
        "escalations": final.escalations,
        "scam_type": final.scam_type,
        "trace": trace,
        "summary": "",
        "cases": CASE_EXAMPLES.get(final.scam_type, []),
        "real_cases": find_similar(final.scam_type, list(hit_ids)) if final.level != "低" else [],
    }


def handle_generate_talk(payload: dict[str, Any]) -> dict[str, Any]:
    """依案件證據產生行員關懷話術。"""
    client = get_llm_client()
    talk = client.generate_talk_script(payload)
    return {"mode": client.mode, "talk": talk}


def handle_get_cases() -> dict[str, Any]:
    """取得案件清單與統計 KPI。"""
    store = get_case_store()
    cases = store.list_cases()
    return {"storage": store.backend_name, "cases": cases, "kpis": compute_kpis(cases)}


def handle_create_case(payload: dict[str, Any]) -> dict[str, Any]:
    """儲存一筆完成處置的案件（僅存結構化證據，不可含截圖原圖）。"""
    sanitized = dict(payload)
    sanitized.pop("images", None)
    store = get_case_store()
    saved = store.save_case(sanitized)
    return {"case": saved}


def handle_patch_case(case_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """更新案件標記狀態（確認詐騙／誤報／已關懷放行）。"""
    status = str(payload.get("status") or "").strip()
    if not status:
        raise ValueError("缺少 status 欄位")
    store = get_case_store()
    updated = store.update_case_status(case_id, status)
    if updated is None:
        raise KeyError(f"找不到案件：{case_id}")
    return {"case": updated}
