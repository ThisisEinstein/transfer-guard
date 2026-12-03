"""模擬收款人資料、示意案例、關懷話術範本與案件儲存層。

所有收款人與歷史資料皆為虛構模擬內容（符合競賽資料規範）。
當設定 CASES_TABLE 且 boto3 可用時自動使用 DynamoDB，否則使用記憶體儲存。
"""
from __future__ import annotations

import os
import time
import uuid
from decimal import Decimal
from typing import Any

from scoring.scoring import Payee

try:
    import boto3  # type: ignore
except ImportError:  # pragma: no cover
    boto3 = None

DEFAULT_USER_AVG = 6500

# 與 prototype/index.html 的 PAYEES 完全對齊
DEFAULT_PAYEES: dict[str, Payee] = {
    "mom": Payee("媽媽", "822-****-1123", past_transfers=38, relation_days=1460, account_age_days=4800, sources_24h=1),
    "landlord": Payee("房東 張先生", "700-****-5562", past_transfers=3, relation_days=75, account_age_days=3200, sources_24h=2),
    "jay": Payee("阿傑給的帳號（新）", "700-****-3388", past_transfers=0, relation_days=0, account_age_days=420, sources_24h=3),
    "amy": Payee("林老師助理 Amy", "013-****-0937", past_transfers=0, relation_days=0, account_age_days=9, sources_24h=17, pass_through=True),
    "pros": Payee("地檢署「監管帳戶」", "812-****-4410", past_transfers=0, relation_days=0, account_age_days=21, sources_24h=11, pass_through=True),
    "buyer": Payee("網拍客服 小陳", "808-****-7781", past_transfers=0, relation_days=0, account_age_days=64, sources_24h=6, pass_through=True, on_watchlist=True),
    "new": Payee("新收款人（手動輸入）", "", past_transfers=0, relation_days=0, account_age_days=1900, sources_24h=2),
}

CASE_EXAMPLES: dict[str, list[list[str]]] = {
    "假投資": [
        ["「老師帶單」投資群組", "被拉進投資群組，助理以內線消息、保證獲利誘導入金，初期讓人小額出金取信，之後以保證金、稅金名義要求加碼。"],
        ["假平台無法出金", "平台顯示獲利數倍，申請出金時被要求先繳「解凍金」或「所得稅」，越匯越多。"],
    ],
    "假檢警": [
        ["假冒地檢署「監管帳戶」", "自稱檢警告知帳戶涉洗錢，以偵查不公開要求保密，指示把存款轉入「監管帳戶」或交出金融卡。"],
        ["假冒醫院或戶政轉接", "自稱醫院或戶政人員說證件遭冒用，轉接假警察做視訊筆錄，再要求匯款「核對資金」。"],
    ],
    "假網拍": [
        ["假買家要求「簽署金流」", "在二手平台賣東西，假買家稱無法下單，傳來假賣貨便連結，再由假客服、假銀行專員要求轉帳「認證」。"],
        ["假贈物真詐財", "社群貼文說免費送東西，只要付運費，接著跳出「需實名認證」，再用情緒勒索逼你照做。"],
    ],
    "解除分期": [
        ["假客服解除分期", "假冒電商客服稱訂單誤設為分期，轉接假銀行人員，要求操作 ATM 或網銀「解除」。"],
    ],
    "假冒親友借錢": [
        ["LINE 帳號被盜借錢", "親友的 LINE 被盜，對方用「在忙嗎」開場，再以急用為由借錢，並說不方便講電話。"],
        ["「我換號碼了」", "自稱子女或親戚換了新號碼、要重加 LINE，之後以周轉為由借錢。"],
    ],
    "假交友": [
        ["交友軟體投資詐騙", "網友培養感情後推薦投資或購物平台，要求匯款儲值。"],
    ],
    "色情應召": [
        ["會員認證補款", "以快速約會廣告吸引，要求先繳會員費、保證金，再以「操作錯誤」要求不斷補款。"],
    ],
    "假求職": [
        ["打工要交提款卡", "以家庭代工、打字工為名，要求寄出提款卡和密碼，帳戶隨即被拿去當人頭帳戶。"],
    ],
}

OPEN_GREETING = "您好，我是示範銀行的關懷專員。系統剛剛偵測到您有一筆轉帳需要跟您確認，這是為了保護您的存款，耽誤您兩分鐘。"

TALK_TEMPLATES: dict[str, tuple[list[str], str]] = {
    "假投資": (
        [
            "這筆錢是要投資什麼？是朋友介紹，還是網路上認識的老師或群組？",
            "對方有沒有保證獲利，或說名額有限要快點匯？",
            "之前有沒有成功出金？出金時是不是被要求先繳費？",
        ],
        "正規投資不會保證獲利，也不會要您匯到個人帳戶。建議先暫停，我可以陪您一起打 165 查證。",
    ),
    "假檢警": (
        [
            "最近有沒有接到自稱檢察官、警察、醫院或戶政事務所的電話？",
            "對方有沒有說您的帳戶涉案，要您保密、不能告訴銀行？",
            "有沒有要求您把錢轉到「監管帳戶」或交出提款卡？",
        ],
        "檢警不會用電話或 LINE 要求轉帳，也沒有監管帳戶。您擔心的話，我們可以陪您直接打 165 或到派出所確認。",
    ),
    "假網拍": (
        [
            "這筆錢是要買東西還是賣東西？在哪個平台？",
            "對方是不是說要「實名認證」或「簽署金流」，再轉給客服或銀行專員處理？",
            "有沒有被要求無卡提款或掃 QR Code？",
        ],
        "賣貨便等平台不需要實名認證或金流簽署，真的客服也不會加 LINE。建議回到平台官方客服確認。",
    ),
    "假冒親友借錢": (
        [
            "這位親友是怎麼跟您聯絡的？有沒有打電話跟本人確認過？",
            "對方是不是說不方便講電話，或換了新號碼？",
            "錢是要轉到他本人的帳戶，還是別人的帳戶？",
        ],
        "建議先打對方原本的電話號碼確認是本人，再決定要不要轉帳。",
    ),
    "假交友": (
        [
            "對方是網路上認識的嗎？有沒有見過面？",
            "對方是不是推薦您投資，或要您幫忙付費？",
        ],
        "網路上認識、沒見過面又要求匯款，詐騙的機率很高，建議先暫停。",
    ),
    "解除分期": (
        [
            "是不是有人說您的訂單被設定成分期，需要解除？",
            "對方是不是要您操作網銀、ATM，或買遊戲點數？",
        ],
        "ATM 和網銀都沒有「解除分期」的功能，這是詐騙常見手法。",
    ),
    "色情應召": (
        [
            "這筆款項是要付給什麼服務或平台？",
            "對方是不是說要先繳會員費、保證金，之後才能提領或退款？",
        ],
        "要求不斷補款才能退款是典型詐騙手法，建議停止匯款，我們可以協助您報案。",
    ),
    "假求職": (
        [
            "這筆錢和工作有關嗎？",
            "對方有沒有要您提供帳戶、提款卡，或先繳保證金？",
        ],
        "正當的工作不會要求先繳錢或交出提款卡，交出去的帳戶可能被拿來洗錢。",
    ),
    "假貸款": (
        [
            "這筆錢是要辦貸款的手續費或保證金嗎？",
            "對方有沒有要您寄出金融卡、提供密碼或傳證件照片？",
            "您是在銀行官方管道申請，還是網路廣告或 LINE 上的業者？",
        ],
        "正規貸款不會要求先寄卡、交密碼或先付手續費，卡片寄出去可能變成人頭帳戶。建議先暫停，向銀行官方查證。",
    ),
    "其他": (
        [
            "可以跟我說說這筆轉帳的用途嗎？",
            "是不是有人在電話或訊息中指示您怎麼轉帳？",
            "對方有沒有要您不要告訴別人？",
        ],
        "只要有任何不確定，我們建議先暫停這筆轉帳，確認清楚再處理。",
    ),
}


def resolve_payee(payload: dict[str, Any]) -> Payee:
    """從 payee_id 或自訂 payee 欄位建立 Payee 物件。"""
    payee_id = str(payload.get("payee_id") or "").strip()
    custom = payload.get("payee")
    if isinstance(custom, dict):
        return Payee(
            name=str(custom.get("name") or "自訂收款人"),
            account=str(custom.get("account") or ""),
            past_transfers=int(custom.get("past_transfers", 0)),
            relation_days=int(custom.get("relation_days", 0)),
            account_age_days=int(custom.get("account_age_days", 3650)),
            sources_24h=int(custom.get("sources_24h", 1)),
            pass_through=bool(custom.get("pass_through", False)),
            on_watchlist=bool(custom.get("on_watchlist", False)),
        )
    if payee_id in DEFAULT_PAYEES:
        return DEFAULT_PAYEES[payee_id]
    raise KeyError(f"找不到收款人代號：{payee_id}")


def compute_kpis(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """依案件清單計算儀表板 KPI。"""
    triggered = [c for c in cases if c.get("level") != "未觸發"]
    blocked = [c for c in triggered if c.get("status") in {"自行取消", "確認詐騙"}]
    confirmed = sum(1 for c in triggered if c.get("status") == "確認詐騙")
    false_pos = sum(1 for c in triggered if c.get("status") == "誤報")
    pending = sum(1 for c in triggered if c.get("status") == "待處理")
    precision = round(confirmed / (confirmed + false_pos) * 100) if (confirmed + false_pos) else 0
    return {
        "total_triggered": len(triggered),
        "blocked_count": len(blocked),
        "blocked_amount": sum(int(c.get("amt", 0)) for c in blocked),
        "confirmed_fraud": confirmed,
        "false_positive": false_pos,
        "pending": pending,
        "precision_pct": precision,
    }


def _to_dynamo(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_dynamo(v) for v in value]
    return value


def _from_dynamo(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: _from_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamo(v) for v in value]
    return value


class InMemoryCaseStore:
    """記憶體案件儲存（本機測試與未設定 DynamoDB 時使用）。"""

    backend_name = "memory"

    def __init__(self) -> None:
        self._cases: list[dict[str, Any]] = []

    def list_cases(self) -> list[dict[str, Any]]:
        return sorted(self._cases, key=lambda c: c.get("ts", 0), reverse=True)

    def save_case(self, case: dict[str, Any]) -> dict[str, Any]:
        item = dict(case)
        item.setdefault("id", f"c_{uuid.uuid4().hex[:10]}")
        item.setdefault("ts", int(time.time() * 1000))
        self._cases = [c for c in self._cases if c.get("id") != item["id"]]
        self._cases.append(item)
        return item

    def update_case_status(self, case_id: str, status: str) -> dict[str, Any] | None:
        for item in self._cases:
            if item.get("id") == case_id:
                item["status"] = status
                return dict(item)
        return None


class DynamoDBCaseStore:
    """DynamoDB 案件儲存（僅保存結構化證據，不保存截圖原圖）。"""

    backend_name = "dynamodb"

    def __init__(self, table_name: str, region_name: str = "us-east-1"):
        if boto3 is None:
            raise RuntimeError("尚未安裝 boto3，無法使用 DynamoDB")
        self._table = boto3.resource("dynamodb", region_name=region_name).Table(table_name)

    def list_cases(self) -> list[dict[str, Any]]:
        resp = self._table.scan(Limit=100)
        items = [_from_dynamo(x) for x in resp.get("Items", [])]
        return sorted(items, key=lambda c: c.get("ts", 0), reverse=True)

    def save_case(self, case: dict[str, Any]) -> dict[str, Any]:
        item = dict(case)
        item.setdefault("id", f"c_{uuid.uuid4().hex[:10]}")
        item.setdefault("ts", int(time.time() * 1000))
        self._table.put_item(Item=_to_dynamo(item))
        return item

    def update_case_status(self, case_id: str, status: str) -> dict[str, Any] | None:
        resp = self._table.update_item(
            Key={"id": case_id},
            UpdateExpression="SET #s = :status",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":status": status},
            ReturnValues="ALL_NEW",
        )
        attrs = resp.get("Attributes")
        return _from_dynamo(attrs) if attrs else None


_CASE_STORE: InMemoryCaseStore | DynamoDBCaseStore | None = None


def get_case_store() -> InMemoryCaseStore | DynamoDBCaseStore:
    global _CASE_STORE
    table = os.environ.get("CASES_TABLE", "").strip()
    region = os.environ.get("AWS_REGION", "us-east-1").strip() or "us-east-1"
    if table and boto3 is not None:
        if not isinstance(_CASE_STORE, DynamoDBCaseStore):
            _CASE_STORE = DynamoDBCaseStore(table, region_name=region)
        return _CASE_STORE
    if _CASE_STORE is None or isinstance(_CASE_STORE, DynamoDBCaseStore):
        _CASE_STORE = InMemoryCaseStore()
    return _CASE_STORE
