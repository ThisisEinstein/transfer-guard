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
    "jay": Payee("阿傑提供之帳號（新增）", "700-****-3388", past_transfers=0, relation_days=0, account_age_days=420, sources_24h=3),
    "amy": Payee("林老師助理 Amy", "013-****-0937", past_transfers=0, relation_days=0, account_age_days=9, sources_24h=17, pass_through=True),
    "pros": Payee("地檢署「監管帳戶」", "812-****-4410", past_transfers=0, relation_days=0, account_age_days=21, sources_24h=11, pass_through=True),
    "buyer": Payee("網拍客服 小陳", "808-****-7781", past_transfers=0, relation_days=0, account_age_days=64, sources_24h=6, pass_through=True, on_watchlist=True),
    "new": Payee("新收款人（手動輸入）", "", past_transfers=0, relation_days=0, account_age_days=1900, sources_24h=2),
}

CASE_EXAMPLES: dict[str, list[list[str]]] = {
    "假投資": [
        ["「老師帶單」投資群組", "遭拉入投資群組，對方以內線消息、保證獲利誘導入金，初期允許小額出金以取信，其後以保證金、稅金名義要求加碼匯款。"],
        ["假平台無法出金", "平台顯示獲利數倍，申請出金時卻被要求先繳納「解凍金」或「所得稅」，致匯款金額持續增加。"],
    ],
    "假檢警": [
        ["假冒地檢署「監管帳戶」", "對方自稱檢警，告知帳戶涉及洗錢，並以偵查不公開為由要求保密，指示將存款轉入「監管帳戶」或交出金融卡。"],
        ["假冒醫院或戶政轉接", "對方自稱醫院或戶政人員，告知證件遭冒用，轉接冒充警察者進行視訊筆錄，再要求匯款「核對資金」。"],
    ],
    "假網拍": [
        ["假買家要求「簽署金流」", "於二手平台出售物品時，假買家稱無法下單並傳送偽造之賣貨便連結，再由假客服、假銀行專員要求轉帳「認證」。"],
        ["假贈物真詐財", "社群貼文宣稱免費贈送物品、僅需支付運費，隨後以「需實名認證」為由，並以情緒施壓迫使配合。"],
    ],
    "解除分期": [
        ["假客服解除分期", "冒充電商客服稱訂單誤設為分期，轉接假銀行人員，要求操作 ATM 或網銀進行「解除」。"],
    ],
    "假冒親友借錢": [
        ["LINE 帳號被盜借錢", "親友的 LINE 帳號遭盜用，對方以「在忙嗎」開場，再以急用為由借款，並表示不便通話。"],
        ["「我換號碼了」", "對方自稱子女或親戚更換號碼並要求重新加入 LINE，其後以資金周轉為由借款。"],
    ],
    "假交友": [
        ["交友軟體投資詐騙", "網友於培養感情後推薦投資或購物平台，並要求匯款儲值。"],
    ],
    "色情應召": [
        ["會員認證補款", "以快速約會廣告吸引，要求先繳納會員費、保證金，再以「操作錯誤」為由要求持續補款。"],
    ],
    "假求職": [
        ["打工要交提款卡", "以家庭代工、打字工為名，要求寄出提款卡及密碼，帳戶隨即遭作為人頭帳戶使用。"],
    ],
}

OPEN_GREETING = "您好，這裡是示範銀行關懷專員。為保障您的存款安全，系統偵測到您有一筆轉帳交易需要確認，耽誤您約兩分鐘，敬請協助。"

TALK_TEMPLATES: dict[str, tuple[list[str], str]] = {
    "假投資": (
        [
            "這筆款項是否為投資用途？是朋友介紹，或是網路上認識的老師、群組？",
            "對方是否保證獲利，或表示名額有限須儘速匯款？",
            "過去是否曾順利出金？出金時是否被要求先行繳費？",
        ],
        "正規投資不會保證獲利，也不會要求匯入個人帳戶。建議您先暫停這筆交易，我們可協助您撥打 165 反詐騙專線查證。",
    ),
    "假檢警": (
        [
            "請問近期是否接獲自稱檢察官、警察、醫院或戶政事務所的來電？",
            "對方是否表示您的帳戶涉案，並要求保密、不得告知銀行？",
            "是否被要求將款項轉入「監管帳戶」，或交出提款卡？",
        ],
        "檢警機關不會以電話或 LINE 要求轉帳，亦無「監管帳戶」之作法。如您仍有疑慮，我們可陪同您撥打 165 反詐騙專線，或至派出所確認。",
    ),
    "假網拍": (
        [
            "這筆款項是購買或出售商品？交易平台為何？",
            "對方是否表示須「實名認證」或「簽署金流」，並轉由客服或銀行專員處理？",
            "是否被要求無卡提款或掃描 QR Code？",
        ],
        "一般而言，賣貨便等平台不會要求實名認證或金流簽署，平台客服亦不會要求加入 LINE。建議您回到平台官方客服確認。",
    ),
    "假冒親友借錢": (
        [
            "這位親友是以何種方式與您聯絡？是否已致電本人確認？",
            "對方是否表示不便通話，或更換了新號碼？",
            "款項是匯入其本人帳戶，或第三人帳戶？",
        ],
        "建議您先撥打對方原本的電話號碼，確認為本人後，再決定是否轉帳。",
    ),
    "假交友": (
        [
            "請問對方是在網路上認識的嗎？是否曾見過面？",
            "對方是否向您推薦投資，或請您代為付款？",
        ],
        "網路上認識、未曾見面即要求匯款，屬高風險情形，建議您先暫停轉帳。",
    ),
    "解除分期": (
        [
            "是否有人告知您的訂單被設定為分期付款，須進行解除？",
            "對方是否要求您操作網銀、ATM，或購買遊戲點數？",
        ],
        "ATM 及網銀並無「解除分期」之功能，此為常見詐騙手法。",
    ),
    "色情應召": (
        [
            "請問這筆款項是支付予何種服務或平台？",
            "對方是否表示須先繳納會員費、保證金，之後才能提領或退款？",
        ],
        "以不斷補款作為退款條件，屬常見詐騙手法。建議您停止匯款，我們可協助您報案。",
    ),
    "假求職": (
        [
            "請問這筆款項與工作是否有關？",
            "對方是否要求您提供帳戶、提款卡，或先繳納保證金？",
        ],
        "正當的工作不會要求先繳款或交出提款卡；交出的帳戶可能遭用於洗錢。",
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
            "請問可否說明這筆轉帳的用途？",
            "是否有人以電話或訊息指示您如何轉帳？",
            "對方是否要求您不得告知他人？",
        ],
        "如有任何不確定之處，建議先暫停這筆轉帳，待確認後再行處理。",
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
