"""AWS Lambda 入口（相容 API Gateway HTTP API v2 與 REST API v1）。"""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from backend.service import (
    handle_analyze,
    handle_analyze_quiz,
    handle_create_case,
    handle_generate_talk,
    handle_get_cases,
    handle_health,
    handle_patch_case,
    handle_precheck,
)

PROTOTYPE_HTML = Path(__file__).resolve().parent.parent / "prototype" / "index.html"
HTML_PATHS = {"/", "/index.html", "/prototype", "/prototype/index.html"}

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type,Authorization,X-Requested-With",
    "Access-Control-Allow-Methods": "GET,POST,PATCH,OPTIONS",
    "Content-Type": "application/json; charset=utf-8",
}


def _response(status_code: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": dict(CORS_HEADERS),
        "body": json.dumps(body or {}, ensure_ascii=False),
    }


def _html_response() -> dict[str, Any]:
    if not PROTOTYPE_HTML.is_file():
        return _response(404, {"error": "找不到 prototype/index.html"})
    headers = dict(CORS_HEADERS)
    headers["Content-Type"] = "text/html; charset=utf-8"
    headers["Cache-Control"] = "no-cache"
    return {
        "statusCode": 200,
        "headers": headers,
        "body": PROTOTYPE_HTML.read_text(encoding="utf-8"),
    }


def _extract_method_and_path(event: dict[str, Any]) -> tuple[str, str]:
    req_ctx = event.get("requestContext") or {}
    http_info = req_ctx.get("http") or {}
    method = (http_info.get("method") or event.get("httpMethod") or "GET").upper()
    path = http_info.get("path") or event.get("rawPath") or event.get("path") or "/"
    stage = req_ctx.get("stage")
    if stage and stage != "$default" and path.startswith(f"/{stage}/"):
        path = path[len(stage) + 1 :]
    return method, path.rstrip("/") or "/"


def _parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    raw_body = event.get("body")
    if not raw_body:
        return {}
    if isinstance(raw_body, dict):
        return raw_body
    if event.get("isBase64Encoded"):
        raw_body = base64.b64decode(raw_body).decode("utf-8")
    parsed = json.loads(raw_body)
    if not isinstance(parsed, dict):
        raise ValueError("Request body 必須是 JSON 物件")
    return parsed


def lambda_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    """API Gateway 請求分派器。"""
    del context
    method, path = _extract_method_and_path(event or {})
    if method == "OPTIONS":
        return _response(204, {})

    try:
        if method == "GET" and path in HTML_PATHS:
            return _html_response()
        if method == "GET" and path == "/health":
            return _response(200, handle_health())
        if method == "POST" and path == "/precheck":
            return _response(200, handle_precheck(_parse_json_body(event)))
        if method == "POST" and path == "/analyze":
            return _response(200, handle_analyze(_parse_json_body(event)))
        if method == "POST" and path == "/analyze-quiz":
            return _response(200, handle_analyze_quiz(_parse_json_body(event)))
        if method == "POST" and path == "/talk":
            return _response(200, handle_generate_talk(_parse_json_body(event)))
        if method == "GET" and path == "/cases":
            return _response(200, handle_get_cases())
        if method == "POST" and path == "/cases":
            return _response(201, handle_create_case(_parse_json_body(event)))
        if method == "PATCH" and path.startswith("/cases/"):
            case_id = path.split("/cases/", 1)[1].strip("/")
            if not case_id:
                return _response(400, {"error": "缺少案件編號"})
            return _response(200, handle_patch_case(case_id, _parse_json_body(event)))
        return _response(404, {"error": f"找不到路由：{method} {path}"})
    except KeyError as exc:
        return _response(404, {"error": str(exc)})
    except ValueError as exc:
        return _response(400, {"error": str(exc)})
    except Exception as exc:
        # 只回傳例外類別名稱與簡短訊息，絕不回傳憑證或堆疊
        return _response(500, {"error": f"後端處理失敗（{type(exc).__name__}）：{str(exc)[:200]}"})
