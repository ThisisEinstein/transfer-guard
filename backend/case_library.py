"""165 真實案例庫：依詐騙樣態與命中特徵檢索「類似案例」。

資料：data/165_cases.json（由團隊從 165 打詐儀錶板「各縣市每日案例」人工挑選，
內容為自行改寫的手法要點，並附發布日期、縣市與來源，不含個資）。
每則另附故事版敘述 story（人名、年齡為化名），loss_src 標示金額出自 165 原文或為示意。
檢索方式：同樣態優先，再依特徵重疊度（Jaccard）排序。零依賴、可解釋。
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

CASES_PATH = Path(__file__).resolve().parent.parent / "data" / "165_cases.json"


@lru_cache(maxsize=1)
def load_cases(path: str = str(CASES_PATH)) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return list(data.get("cases") or [])


def roc_to_ad(date: str) -> str:
    """把 165 的民國日期 115-12-02 轉成 2026/12/02；格式不符就原樣回傳。"""
    parts = str(date).split("-")
    if len(parts) == 3 and all(x.isdigit() for x in parts):
        return f"{int(parts[0]) + 1911}/{parts[1]}/{parts[2]}"
    return str(date)


def find_similar(scam_type: str, hit_ids: list[str], k: int = 2) -> list[dict[str, Any]]:
    """回傳最相近的 k 則真實案例（已整理成前端可直接顯示的欄位）。"""
    hits = set(hit_ids)
    scored = []
    for c in load_cases():
        sig = set(c.get("signals") or [])
        union = hits | sig
        jac = len(hits & sig) / len(union) if union else 0.0
        same = 1 if c.get("pattern") == scam_type else 0
        if not same and jac == 0:
            continue
        scored.append((same, jac, c))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    out = []
    for same, jac, c in scored[:k]:
        out.append({
            "id": c["id"],
            "title": c["title"],
            "desc": c["summary"],
            "type165": c.get("type165", ""),
            "date": c.get("date", ""),
            "date_ad": roc_to_ad(c.get("date", "")),
            "story": c.get("story", ""),
            "victim": c.get("victim", ""),
            "loss": c.get("loss", ""),
            "loss_src": c.get("loss_src", ""),
            "city": c.get("city", ""),
            "source": c.get("source", "165打詐儀錶板 各縣市每日案例"),
            "overlap": sorted(hits & set(c.get("signals") or [])),
            "same_pattern": bool(same),
        })
    return out
