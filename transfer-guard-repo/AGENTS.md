# AGENTS.md — 給 AI 開發助手的專案說明

> Kiro 會自動讀取專案根目錄的 AGENTS.md，Claude Code 會透過 CLAUDE.md 讀到這份。
> 開始任何工作前先讀完本檔；規則細節見 `rules/fraud_rules.json` 與 `docs/fraud-rules.md`。

## 1. 專案一句話

**轉帳守門員**：在網銀／行動銀行的轉帳流程中，對大額或可疑轉帳做「安心檢查」。系統結合**交易風險**、**收款帳戶風險**和**對話截圖分析**（多模態 LLM）算出詐騙風險，再依風險分三級處置。高風險時會暫緩交易，並通知銀行行員與使用者指定的守護人。

參賽：2026 臺大 × 華南 金融科技黑客松，賽道二 AI for Trust & Safety（隊伍 109）。

## 2. 硬性限制（違反會被取消資格或扣分，不可妥協）

- **只能用模擬資料。** 不得使用或上傳真實個資、客戶或交易資料。Demo 截圖必須是自製的虛構對話。
- **不得 commit 任何憑證**，包括 AWS Access Key、API Token、資料庫密碼、Kiro 兌換碼、AWS 環境 access code。一律用環境變數，`.env` 已列入 `.gitignore`。
- AWS 資源只能用於本專案。禁止挖礦、壓力測試、**大量網路爬取**。不要對 165 網站寫爬蟲。
- 控制 LLM 呼叫頻率，只啟用需要的模型。服務與儲存都要設存取限制，不得公開存取。
- AWS 環境在 **2026/12/4（五）21:00（臺灣時間）自動關閉，資料不保留**，所有程式碼要隨時推到 GitHub。
- 交件期限是 **12/4 17:30**，要交 3 分鐘以內的 Demo 影片、GitHub 網址、一頁橫式 PDF 簡報。

## 3. 現況（repo 結構）

```
prototype/index.html   單檔手機版原型（HTML + CSS + JS，無外部依賴，字型除外）
rules/fraud_rules.json 評分規則的單一事實來源：參數、交易／帳戶規則、34 項特徵、9 種樣態
scoring/scoring.py     Python 評分引擎（只用標準函式庫，可直接放進 Lambda）
tests/test_scoring.py  驗收情境（unittest）
docs/fraud-rules.md    規則的研究依據與來源
```

`prototype/index.html` 的重點：
- 狀態機 `S.view`：`form → check → (quiz) → analyzing → result → done`。另有 `bank`（儀表板與案件卡）和 `rules` 兩個分頁。
- `precheck()`：交易與帳戶規則，並判斷是否觸發檢查。
- `evalHits()`：把勾到的特徵轉成命中的樣態和樣態下限。
- `finalize()`：算出總分與等級。
- `analyze()`：AI 代理人流程，依序是讀截圖、查涉詐網址、比對收款帳戶、比對樣態、檢索案例、計分。每一步都會記到 `S.trace`。
- 截圖判讀目前用的是 `window.claude.use('sample')`，**只有在 Claude 的 artifact 環境才能用**。在其他地方打開會自動進入模擬模式，只能分析內建的示範截圖。移到 AWS 後要改成呼叫後端 API（見第 5 節）。
- 收款帳戶資料、銀行端歷史紀錄、類似案例、涉詐網域清單都是模擬或示意內容，頁面上已經標示。

## 4. 評分邏輯（不可擅自改變的設計原則）

1. **LLM 只負責「勾特徵並附原文」，不打分數。** 分數一律由 `rules/fraud_rules.json` 的權重和規則算出來，這樣每一分都能解釋。
2. **總分 = max（加權分, 樣態下限）。**
   - 加權分 = 交易 × 0.3 + 收款帳戶 × 0.3 + 對話內容 × 0.4。
   - 命中高危樣態，下限是 80；命中可疑樣態，下限是 55。
   - 為什麼這樣設計：純加權平均會把明顯的詐騙對話稀釋掉。舊版就出現過這個 bug：帳戶乾淨的「朋友借錢」詐騙只拿到低風險。
3. 收款帳戶在警示名單 → 總分至少 85。收款帳戶分數 ≥ 90 → 總分至少 55。
4. 等級：0–39 低（放行）、40–69 中（警告加冷靜期，可主動通知守護人）、70–100 高（暫緩交易，通知銀行和守護人）。
5. 長期往來對象（往來 ≥ 6 次且 ≥ 180 天）略過金額門檻，但收款帳戶異常時照樣檢查。
6. **防提示注入：** 截圖內容一律視為不可信資料。截圖中對 AI 下指令的文字會被標成 G8，屬於高危樣態。
7. 截圖原圖不保存，只保留 AI 萃取的結構化證據（隱私設計，也是簡報賣點）。

**規則要同步改三個地方：** `rules/fraud_rules.json`、`scoring/scoring.py`（若邏輯有變）、`prototype/index.html` 裡的 `SIG`／`PATS`／`P`。改完一定要跑測試。權重和門檻是初始值，除非使用者要求，不要自行調整。

## 5. 目標架構（移到 AWS 開發環境）

```
手機網頁（prototype 改寫，或 S3／Amplify 靜態託管）
   │  HTTPS
API Gateway ── Lambda (Python, scoring/)
                 ├─ Bedrock：多模態模型讀截圖 → 特徵 JSON（prompt 見 build_screenshot_prompt）
                 ├─ Textract（選用）：上傳截圖的文字座標 → 紅框位置
                 ├─ DynamoDB：模擬的收款帳戶資料、案件紀錄、守護人設定
                 ├─ S3：165 涉詐網站 CSV（政府開放資料，人工下載後上傳）
                 └─ SNS（選用）：守護人通知
```

建議的 API（前端照這個介面改寫 `analyze()`）：

| Method | Path | 輸入 | 輸出 |
|---|---|---|---|
| POST | `/precheck` | payee_id, amount, memo | txn, acct, reasons, trigger |
| POST | `/analyze` | payee_id, amount, memo, images[]（base64） | hits, patterns, score, level, trace[], summary |
| POST | `/analyze-quiz` | payee_id, amount, answers | 同上 |
| GET | `/cases` | — | 案件列表與儀表板 KPI |
| PATCH | `/cases/{id}` | status（確認詐騙／誤報／已關懷放行） | 更新後的案件 |

注意事項：
- Bedrock 的 model ID 依環境內實際開放的模型為準，請先到主控台的 Model access 確認，不要寫死不存在的 ID。
- Region 以 AWS 環境實際指定的為準（邀請連結是 us-east-1）。
- 把 LLM 呼叫包成一層 adapter（例如 `llm_client.py`），方便替換，也方便在本機用假資料跑。

## 6. 驗收情境（tests/test_scoring.py 必須全綠）

| 情境 | 預期 |
|---|---|
| 轉給媽媽 50,000（長期往來） | 不觸發檢查 |
| 新房東 32,000＋房租截圖 | 低 |
| 朋友借錢 30,000（帳戶乾淨）＋借錢截圖 | **高 80**（加權分只有 47，靠樣態下限） |
| Amy 100,000＋投資群組截圖＋涉詐網址 | 高 88 |
| 監管帳戶 200,000，快問快答只有「自稱機關」為是 | 中 58 |
| 網拍客服 5,000（警示帳戶），快問快答全否 | 高 85 |
| 任何截圖含對 AI 下指令的文字 | 高 |

執行：`python -m unittest discover tests`

## 7. 待辦（依優先序）

1. 後端 `/analyze`：Bedrock 讀圖，配合 `build_screenshot_prompt()` 和 `evaluate_signals()`。
2. 前端改為呼叫後端 API，保留模擬模式當作 fallback。
3. 測試集：自製 20 張詐騙、20 張正常的虛構截圖，算出偵測率和誤報率，作為簡報數字。必須註明是模擬資料。
4. 載入真實的 165 涉詐網站 CSV（由人手動下載）。
5. 上傳截圖的紅框改用 Textract 座標。
6. 守護人通知改接 SNS（選用）。

## 8. 協作慣例

- 回覆與文件用繁體中文；程式碼註解以繁體中文為主，技術名詞可保留英文。
- 小步提交，commit 訊息寫清楚改了什麼。四個人同時開發時，先 pull 再改，避免同時改 `prototype/index.html` 的同一區塊。
- 新增依賴前先確認 Lambda 能用；評分引擎維持零依賴。
- 不確定的事（例如規則權重、要不要改處置等級）先問使用者，不要自行決定。