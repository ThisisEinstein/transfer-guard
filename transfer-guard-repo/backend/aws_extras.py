"""選用的 AWS 延伸服務整合：Amazon Textract 紅框定位與 Amazon SNS 守護人通知。

兩者皆採失敗安全設計：未啟用或呼叫失敗時靜默降級，不影響主防詐判斷流程。
"""
from __future__ import annotations

import os
from typing import Any

try:
    import boto3  # type: ignore
except ImportError:  # pragma: no cover
    boto3 = None


def _clean_text(s: str) -> str:
    return "".join(ch for ch in str(s or "").strip() if not ch.isspace())


def locate_quotes_with_textract(
    image_bytes_list: list[bytes],
    hits: list[dict[str, Any]],
    region_name: str | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """若啟用 ENABLE_TEXTRACT=true，以 Textract 精準定位引文座標 [x, y, w, h]。"""
    enabled = os.environ.get("ENABLE_TEXTRACT", "").strip().lower() in {"1", "true", "yes"}
    if not enabled or boto3 is None or not image_bytes_list or not hits:
        return hits, False

    region = (region_name or os.environ.get("AWS_REGION", "us-east-1")).strip() or "us-east-1"
    try:
        client = boto3.client("textract", region_name=region)
        lines_per_image: list[list[tuple[str, list[float]]]] = []
        for raw_bytes in image_bytes_list[:3]:
            resp = client.detect_document_text(Document={"Bytes": raw_bytes})
            lines: list[tuple[str, list[float]]] = []
            for blk in resp.get("Blocks", []):
                if blk.get("BlockType") == "LINE" and blk.get("Text"):
                    bb = blk.get("Geometry", {}).get("BoundingBox", {})
                    box = [
                        float(bb.get("Left", 0.0)),
                        float(bb.get("Top", 0.0)),
                        float(bb.get("Width", 0.0)),
                        float(bb.get("Height", 0.0)),
                    ]
                    lines.append((_clean_text(blk["Text"]), box))
            lines_per_image.append(lines)
    except Exception:
        return hits, False

    updated: list[dict[str, Any]] = []
    for hit in hits:
        item = dict(hit)
        quote_clean = _clean_text(item.get("quote", ""))
        if len(quote_clean) >= 2:
            img_idx = item.get("img", 0)
            search_order = [img_idx] + [i for i in range(len(lines_per_image)) if i != img_idx]
            matched = False
            for idx in search_order:
                if not (0 <= idx < len(lines_per_image)):
                    continue
                for line_text, box in lines_per_image[idx]:
                    probe = quote_clean[: min(8, len(quote_clean))]
                    if probe in line_text or (len(line_text) >= 4 and line_text in quote_clean):
                        item["img"] = idx
                        item["box"] = box
                        item["box_source"] = "textract"
                        matched = True
                        break
                if matched:
                    break
        updated.append(item)
    return updated, True


def notify_guardian_sns(case_summary: dict[str, Any], region_name: str | None = None) -> dict[str, Any]:
    """若設定 SNS_TOPIC_ARN，透過 Amazon SNS 發送純文字模擬守護人警示。"""
    topic_arn = os.environ.get("SNS_TOPIC_ARN", "").strip()
    if not topic_arn or boto3 is None:
        return {"sent": False, "channel": "simulated", "reason": "未設定 SNS_TOPIC_ARN，改以介面模擬通知"}

    region = (region_name or os.environ.get("AWS_REGION", "us-east-1")).strip() or "us-east-1"
    msg = (
        f"【示範銀行・轉帳守門員守護人通知（模擬）】\n"
        f"收款人：{case_summary.get('payee', '')}\n"
        f"金額：NT${int(case_summary.get('amount', 0)):,}\n"
        f"判定結果：{case_summary.get('level', '')}風險（{case_summary.get('score', 0)} 分｜{case_summary.get('scam_type', '')}）\n"
        f"摘要：{case_summary.get('summary', '交易已暫緩，建議儘速致電家人確認。')}"
    )
    try:
        sns = boto3.client("sns", region_name=region)
        resp = sns.publish(
            TopicArn=topic_arn,
            Subject="轉帳守門員高風險警示（模擬）",
            Message=msg,
        )
        return {"sent": True, "channel": "sns", "message_id": resp.get("MessageId", "")}
    except Exception as exc:
        return {"sent": False, "channel": "simulated", "reason": f"SNS 發送失敗，改為模擬通知（{type(exc).__name__}）"}
