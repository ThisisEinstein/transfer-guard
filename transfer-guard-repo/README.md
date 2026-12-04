# 轉帳守門員

網銀／行動銀行轉帳流程中的「安心檢查」原型：結合交易風險、收款帳戶風險與對話截圖分析，依風險分三級處置。
2026 臺大 × 華南 金融科技黑客松，賽道二 AI for Trust & Safety（隊伍 109）。

> 本專案只使用模擬資料，畫面為示範用原型，並非任何銀行的正式系統。

## 結構

| 路徑 | 說明 |
|---|---|
| `prototype/index.html` | 單檔手機版原型（HTML + CSS + JS，無外部依賴，字型除外） |
| `backend/` | Lambda 處理程式、LLM adapter、儲存層、涉詐網址比對、本機開發伺服器 |
| `scoring/scoring.py` | 評分引擎（只用標準函式庫） |
| `rules/fraud_rules.json` | 評分規則的單一事實來源 |
| `docs/` | 文字語氣準則與修改對照 |
| `AGENTS.md` | 給 AI 開發助手的專案說明與硬性限制 |

## 本機執行

```bash
python -m backend.local_server --port 8000
# 開啟 http://127.0.0.1:8000/
```

憑證一律放環境變數或 `.env`（已列入 `.gitignore`），不要 commit。

## 近期變更

- 介面改為網銀風格：亮紅／深紅／灰／白、方正卡片、字級層次、簡略線條插圖，無漸層。
- 新增 Motion Design System：頁面轉場、分析進度與結果的依序呈現、儀表指針與數字 Count-up、`prefers-reduced-motion` 支援。僅改變動態，不改變外觀。

- 全站文字改為銀行業語氣（準則與前後對照見 `docs/banking-language-guideline.md`）。評分邏輯、權重與門檻未更動。

## 尚未納入

`tests/`（驗收情境）與 `docs/fraud-rules.md`（規則研究依據）不在這份檔案內，請由原專案補回。
