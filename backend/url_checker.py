"""165 涉詐網址載入與比對工具。

載入順序（皆保留內建示範網域以確保既有展示情境正常運作）：
1. 私有 S3 Bucket CSV（設定 SCAM_URLS_S3_BUCKET 與 SCAM_URLS_S3_KEY 時）
2. 本機手動下載之官方 CSV（設定 SCAM_URLS_CSV_PATH，預設 data/165_scam_urls.csv）
3. 內建示範網域清單（DEMO_URLS）
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

try:
    import boto3  # type: ignore
except ImportError:  # pragma: no cover
    boto3 = None

DEMO_URLS = [
    "vipstock-tw.example",
    "tw-court-safe.example",
    "secure-cashflow.example",
    "gov-refund-tw.example",
]

_DOMAIN_RE = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", re.IGNORECASE)
_IGNORED_EXT_RE = re.compile(r"\.(?:csv|html?|php|aspx?)$", re.IGNORECASE)
_DEFAULT_CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "165_scam_urls.csv"
_CHECKER_CACHE: dict[tuple[Any, ...], "URLChecker"] = {}


def extract_host(url: str) -> str:
    """從 URL 或文字抽取正規化後的主機名稱（小寫、去除協定與 www.）。"""
    cleaned = str(url or "").strip().lower()
    cleaned = re.sub(r"^[a-z]+://", "", cleaned)
    cleaned = re.sub(r"^www\.", "", cleaned)
    host = re.split(r"[/?#:\s]", cleaned, maxsplit=1)[0]
    return host.rstrip(".")


def parse_domains_from_csv(text: str) -> set[str]:
    """從 165 官方 CSV 或純文字清單解析有效網域集合。"""
    domains: set[str] = set()
    lines = text.splitlines()
    if len(lines) > 1 and ("," in lines[0] or "網址" in lines[0] or "domain" in lines[0].lower() or "url" in lines[0].lower()):
        lines = lines[1:]
    for line in lines:
        for match in _DOMAIN_RE.findall(line):
            host = extract_host(match)
            if "." in host and not _IGNORED_EXT_RE.search(host):
                domains.add(host)
    return domains


class URLChecker:
    """涉詐網址比對器，支援子網域向上匹配。"""

    def __init__(self, domains: set[str] | None = None, source: str = "內建示範清單（虛構網域）"):
        self.domains: set[str] = set(DEMO_URLS)
        if domains:
            self.domains.update(domains)
        self.source = source

    @classmethod
    def from_env(cls) -> "URLChecker":
        """依環境變數與本機檔案載入 165 涉詐網址清單，並於程序記憶體快取結果。"""
        bucket = os.environ.get("SCAM_URLS_S3_BUCKET", "").strip()
        key = os.environ.get("SCAM_URLS_S3_KEY", "").strip()
        region = os.environ.get("AWS_REGION", "us-east-1").strip() or "us-east-1"

        if bucket and key and boto3 is not None:
            s3_cache_key: tuple[Any, ...] = ("s3", bucket, key, region)
            if s3_cache_key in _CHECKER_CACHE:
                return _CHECKER_CACHE[s3_cache_key]
            try:
                s3 = boto3.client("s3", region_name=region)
                resp = s3.get_object(Bucket=bucket, Key=key)
                raw = resp["Body"].read().decode("utf-8-sig", errors="replace")
                parsed = parse_domains_from_csv(raw)
                if parsed:
                    checker = cls(parsed, source=f"S3 私有清單（s3://{bucket}/{key}，共 {len(parsed)} 筆）")
                    _CHECKER_CACHE[s3_cache_key] = checker
                    return checker
            except Exception:
                pass

        csv_path_str = os.environ.get("SCAM_URLS_CSV_PATH", "").strip()
        csv_path = Path(csv_path_str) if csv_path_str else _DEFAULT_CSV_PATH
        if csv_path.is_file():
            try:
                stat = csv_path.stat()
                csv_cache_key: tuple[Any, ...] = ("csv", str(csv_path.resolve()), stat.st_mtime_ns, stat.st_size)
                if csv_cache_key in _CHECKER_CACHE:
                    return _CHECKER_CACHE[csv_cache_key]
                raw = csv_path.read_text(encoding="utf-8-sig", errors="replace")
                parsed = parse_domains_from_csv(raw)
                if parsed:
                    checker = cls(parsed, source=f"165 CSV（{csv_path.name}，共 {len(parsed)} 筆）")
                    _CHECKER_CACHE[csv_cache_key] = checker
                    return checker
            except Exception:
                pass

        demo_cache_key: tuple[Any, ...] = ("demo",)
        if demo_cache_key not in _CHECKER_CACHE:
            _CHECKER_CACHE[demo_cache_key] = cls(set(DEMO_URLS), source="內建示範清單（虛構網域）")
        return _CHECKER_CACHE[demo_cache_key]

    def is_hit(self, url: str) -> bool:
        """檢查單一網址是否命中涉詐清單（含父網域匹配）。"""
        host = extract_host(url)
        if not host:
            return False
        parts = host.split(".")
        for i in range(len(parts) - 1):
            candidate = ".".join(parts[i:])
            if candidate in self.domains:
                return True
        return False

    def check_urls(self, urls: list[str]) -> list[str]:
        """回傳有命中涉詐清單的原始網址清單。"""
        hits: list[str] = []
        for u in urls or []:
            if u and self.is_hit(u):
                hits.append(u)
        return hits
