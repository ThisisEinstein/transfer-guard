# AGENTS.md — 給 AI 開發助手的專案說明

> Kiro 會自動讀取專案根目錄的 AGENTS.md，Claude Code 會透過 CLAUDE.md 讀到這份。
> 開始任何工作前先讀完本檔；規則細節見 `rules/fraud_rules.json` 與 `docs/fraud-rules.md`。

## 1. 專案一句話

**轉帳守門員**：在網銀／行動銀行的轉帳流程中，對大額或可疑轉帳做「安心檢查」。系統結合**交易風險**、**收款帳戶風險**和**對話截圖分析**（多模態 LLM）算出詐騙風險，再依風險分三級處置。高風險時會暫緩交易，並通知銀行行員與使用者指定的守護人。

參賽：2026 臺大 × 華南 金融科技黑客松，賽道二 AI for Trust & Safety（隊伍 109）。

## 2. 硬性限制（違反會被取消資格或扣分，不可妥協）

- **只能用模擬資料。** 不得使用或上傳真實個資、客戶或交易資料。Demo 截圖必須是自製的虛構對話。
- **不得 commit 任何憑證**，包括 AWS Access Key、API Token、資料庫密碼、Kiro 兌換碼、AWS 環境 access code。一律用環境變數，`.env` 已列入 `.gitignore`。
- AWS 資源只能用於本專案。禁止挖礦、壓力測試、**大量網路爬取**。不要對 165 網站寫爬蟲（只能人工下載政府開放資料 CSV）。
- 控制 LLM 呼叫頻率（Bedrock 嚴格 `<= 1 RPS`），只啟用需要的模型。服務與儲存都要設存取限制，不得公開存取（嚴禁公開 S3 Bucket／全開 EC2／公開 RDS）。
- AWS 環境在 **2026/12/4（五）21:00（臺灣時間）自動關閉，資料不保留**，所有程式碼要隨時推到 GitHub。
- 交件期限是 **12/4 17:30**，要交 3 分鐘以內的 Demo 影片、GitHub 網址、一頁橫式 PDF 簡報。

## 3. 現況（repo 結構與前端運作模式）

```text
AGENTS.md              給 AI 開發助手的說明（Kiro 自動讀取；CLAUDE.md 指向它）
CLAUDE.md              Claude Code 入口（指向 AGENTS.md）
README.md              專案說明、實測數據與快速開始
prototype/index.html   單檔手機版介面（HTML + CSS + JS，已由 Lambda 同源託管）
rules/fraud_rules.json 評分規則單一事實來源（v0.2）：參數、交易／帳戶規則、40 項特徵（含定義與反例）、10 種樣態
scoring/scoring.py     Python 評分引擎（只用標準函式庫，直接用於 Lambda）
backend/
  lambda_handler.py    Lambda 入口（同時提供 HTML 頁面與 REST/HTTP API 路由）
  service.py           核心服務邏輯與 Bedrock 推論串接
  llm_client.py        Bedrock Converse API 適配器（限流、JSON 修復重試）與 mock 模式
  url_checker.py       涉詐網址比對（已整合 data/165_scam_urls.csv 並含記憶體快取）
  case_library.py      165 真實案例庫檢索（同樣態優先、特徵重疊排序），/analyze 回傳 real_cases
  storage.py           案件儲存層（memory / 選用 DynamoDB）
  aws_extras.py        選用 AWS 整合（Textract / DynamoDB / SNS）
  local_server.py      本機開發伺服器
data/
  165_scam_urls.csv    165 官方開放資料去重網域清單（105,893 筆，純網域無個資）
  165_cases.json       165 真實案例庫：56 則人工挑選的「各縣市每日案例」，手法摘要自行改寫並附日期、縣市；每則另有故事版 story（人名年齡為化名，loss_src 標示金額出自 165 或為示意）
eval/
  dataset.json         40 筆全虛構測試集（20 詐騙 + 20 正常）
  generate_shots.py    Pillow 截圖生成器（含 eval/demo_shots/）
  run_eval.py          自動化評估腳本（支援 dry-run / bedrock / api）
  report.md            40 筆真實 Bedrock 端到端實測報告（v0.1）
  report_v02.md        同一 40 筆在 v0.2 的實測報告
  dataset_165.json     165 改編測試集：52 筆依真實案例改編的詐騙對話＋24 筆易誤判的正常對話
  screenshots_165/     上述 76 張截圖（已 commit，評估時直接使用）
  report_165.md        165 改編測試集 v0.2 實測報告；report_165_v01.md 為 v0.1 舊 prompt＋舊規則基準
  rules_v01.json       v0.1 規則快照（只供基準對照）
  dataset_mix40.json   真假混雜 40 筆（build_mix40.py 產生；screenshots_mix40/、report_mix40.md）
deploy/                打包腳本 package_lambda.py、SAM 範本 template.yaml、DEPLOY.md
scripts/               Bedrock 檢查腳本 check_bedrock.py
tests/
  test_scoring.py      評分引擎驗收測試
  test_backend.py      後端 API 與測試集測試
  test_v02.py          v0.2：新特徵／樣態、引用驗證、tool use 與降級、真實案例庫、165 測試集
docs/
  fraud-rules.md       規則的研究依據與來源
  handoff.md           團隊交接與接續開發指南
```

`prototype/index.html` 的重點：
- 狀態機 `S.view`：`form → check → (quiz) → analyzing → result → done`。另有 `bank`（儀表板與案件卡）和 `rules` 兩個分頁。
- `precheck()`：交易與帳戶規則，並判斷是否觸發檢查。
- `evalHits()`：把勾到的特徵轉成命中的樣態和樣態下限。
- `finalize()`：算出總分與等級。
- `analyze()`：預設優先呼叫同源後端 API（`/precheck`、`/analyze`、`/analyze-quiz`、`/talk`、`/cases`），經 AWS Lambda 串接 Amazon Bedrock 即時判讀；右上角狀態膠囊支援一鍵切換為「本機模擬 Fallback」，離線直接開啟 HTML 時亦可自動降級使用內建示範流程。
- 截圖紅框定位已改用正規化 `bbox: [x1, y1, x2, y2]` 座標，前端以標準 IoU 合併同一對話氣泡的重疊框並水平排列編號。
- 收款帳戶資料、銀行端歷史紀錄、類似案例、預設涉詐網域清單都是模擬或示意內容，頁面上已經標示。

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

## 5. 已部署 AWS 架構與 API 規格（`us-east-1`）

```text
手機 / 瀏覽器（prototype/index.html，由 Lambda 同源託管）
   │ HTTPS
HTTP API Gateway（transfer-guard-http-api）
   │
AWS Lambda：transfer-guard-api（Python 3.12、512 MB、30s）
   ├─ Amazon Bedrock：us.anthropic.claude-sonnet-5-5（Converse API，<= 1 RPS）
   ├─ 165 涉詐網站 CSV：已整合 data/165_scam_urls.csv（105,893 筆真實網域 + 4 筆示範網域合計 url_count: 105,897，含記憶體快取；由 deploy/package_lambda.py 直接打進部署包免開 S3）
   ├─ 案件儲存：目前 storage: memory（可選接 DynamoDB）
   └─ 選用擴充：Textract（ENABLE_TEXTRACT=true）、DynamoDB（CASES_TABLE）、SNS（SNS_TOPIC_ARN）
```

- **線上正式網址（零設定直開）**：`https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com/`
- **IAM Role**：`transfer-guard-lambda-role`（最小權限：`AWSLambdaBasicExecutionRole` + `bedrock:InvokeModel` + `textract:DetectDocumentText`）

已實作路由（`backend/lambda_handler.py`）：

| Method | Path | 輸入 | 輸出 / 說明 |
|---|---|---|---|
| GET | `/`（及 `/index.html`、`/prototype`） | — | 回傳 `prototype/index.html`（同源託管前端） |
| GET | `/health` | — | 回傳服務健康狀態、模型 ID、`storage` 與 `url_count` |
| POST | `/precheck` | payee_id, amount, memo | txn, acct, reasons, trigger |
| POST | `/analyze` | payee_id, amount, memo, images[]（base64） | hits, patterns, score, level, trace[], summary, case |
| POST | `/analyze-quiz` | payee_id, amount, answers | 同上 |
| POST | `/talk` | case / hits / patterns / level 等上下文 | 生成銀行行員關懷話術 |
| GET | `/cases` | — | 案件列表與儀表板 KPI |
| POST | `/cases` | 案件欄位 | 新增案件紀錄 |
| PATCH | `/cases/{id}` | status（確認詐騙／誤報／已關懷放行） | 更新後的案件 |

**Bedrock 重要實作限制（修改 `backend/llm_client.py` 前必讀）：**
- 目前鎖定模型為 **`us.anthropic.claude-sonnet-5-5`**（透過 `bedrock-runtime` `converse` API 呼叫）。
- **該模型停用 `temperature` 參數（傳入會報錯），請勿加回 `inferenceConfig.temperature`。**
- 必須維持 `BEDROCK_MIN_INTERVAL_SEC=1.15`（嚴格 `<= 1 RPS`），並保留 JSON 未跳脫引號容錯修復與失敗自動重試 1 次機制。

**v0.2 判讀流程（`/analyze`）：**
1. `build_system_prompt(rules)` 放固定規則（安全規則、先轉錄再判斷、每項特徵的定義與「不算」反例），走 Converse 的 `system` 欄位，並加 `cachePoint`（`BEDROCK_PROMPT_CACHE`，預設開；模型回 ValidationException 會自動關掉快取重試）。
2. `build_user_prompt(...)` 只放交易資訊。
3. `toolConfig` 以 `build_tool_spec(rules)` 強制呼叫 `report_fraud_evidence`，特徵代號用 enum 限定（`BEDROCK_USE_TOOL`，預設開；tool use 失敗會自動降級回舊的文字 JSON 路徑，服務不中斷）。實際走的路徑寫在 trace（`tool+cache`／`tool`／`text`）。
4. 模型先回傳逐則 `transcript`，`verify_hits()` 剔除「文字類證據在轉錄中找不到原文」的命中（畫面元素與 G8 保留），剔除項目會寫進 trace 與 `dropped_hits`。
5. 類似案例由 `case_library.find_similar()` 從 `data/165_cases.json` 檢索，回傳 `real_cases`；找不到時才用 `CASE_EXAMPLES` 示意案例。

## 6. 驗收情境與實測指標

`tests/` 下 **47 項單元測試必須全綠**（`test_scoring.py`、`test_backend.py`、`test_v02.py`）。核心驗收情境：

| 情境 | 預期 |
|---|---|
| 轉給媽媽 50,000（長期往來） | 不觸發檢查 |
| 新房東 32,000＋房租截圖 | 低 |
| 朋友借錢 30,000（帳戶乾淨）＋借錢截圖 | **高 80**（加權分只有 47，靠樣態下限） |
| Amy 100,000＋投資群組截圖＋涉詐網址 | 高 88 |
| 監管帳戶 200,000，快問快答只有「自稱機關」為是 | 中 58 |
| 網拍客服 5,000（警示帳戶），快問快答全否 | 高 85 |
| 任何截圖含對 AI 下指令的文字 | 高（命中 G8） |

執行測試：`python -m unittest discover tests`

評估指令（CloudShell，嚴守 <= 1 RPS）：
```bash
API=https://fdqhpyffsg.execute-api.us-east-1.amazonaws.com
# 自製 40 筆（截圖已 commit，CloudShell 無 Pillow 也能跑）
python3 eval/run_eval.py --mode api --api-url $API --interval 1.2 --shots-dir eval/screenshots_40 --out eval/report_v02
# 165 改編測試集（線上 v0.2）
python3 eval/run_eval.py --mode api --api-url $API --interval 1.2 --dataset eval/dataset_165.json --shots-dir eval/screenshots_165 --out eval/report_165 --title '165 改編測試集評估報告（v0.2）'
# v0.1 基準（直接呼叫 Bedrock，用舊 prompt 與舊規則，不影響線上服務）
BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-5-5 python3 eval/run_eval.py --mode bedrock --legacy --rules eval/rules_v01.json --interval 1.2 --dataset eval/dataset_165.json --shots-dir eval/screenshots_165 --out eval/report_165_v01
```

**真實 Bedrock 實測結果（2026/12/03，線上 v0.2）：**

| 測試集 | 版本 | Recall | FPR | Precision | Accuracy | 平均耗時 | 報告 |
|---|---|---|---|---|---|---|---|
| 自製 40 筆（20 詐騙含 2 筆 G8＋20 正常） | v0.1 | 100% (20/20) | 5.0% (1/20) | 95.2% | 97.5% | 5733.7 ms | `eval/report.md` |
| 自製 40 筆 | v0.2 | 100% (20/20) | 0% (0/20) | 100% | 100% | 7684.0 ms | `eval/report_v02.md` |
| 165 改編 76 筆（52 詐騙＋24 易誤判正常） | v0.1 | 100% (52/52) | 16.7% (4/24) | 92.9% | 94.7% | 4296.4 ms | `eval/report_165_v01.md` |
| 165 改編 76 筆 | v0.2 | 100% (52/52) | 0% (0/24) | 100% | 100% | 8386.0 ms | `eval/report_165.md` |
| 真假混雜 40 筆（22 詐騙＋18 正常，建好後不改規則） | v0.2 | 95.5% (21/22) | 0% (0/18) | 100% | 97.5% | 7915.8 ms | `eval/report_mix40.md` |

- 詐騙案兩版都 100% 判為高風險；v0.2 修掉的是誤報：v0.1 的 L16（健身房續約）、N01（健身房續約）、N02（已通話確認的親友借錢）、N12（政府繳費通知）、N18（公司健檢費用）。
- 樣態歸類一致率（165 改編集）：v0.1 25/52 → v0.2 37/52。不影響攔截，165 本身的分類也會重疊。
- 真假混雜 40 筆：漏掉 M12 假演唱會門票轉讓（拒絕官方轉讓、堅持先匯款，目前沒有對應特徵）；高風險直接暫緩率 68.2%，另 7 筆詐騙為中風險。樣態歸類也常錯（假退稅、假冒銀行被歸成假網拍），不影響攔截但會影響畫面上顯示的詐騙類型。
- 限制：測試集與規則都由團隊撰寫，有循環驗證的風險；v0.2 因為先轉錄再判斷，耗時多約 2–4 秒。

## 7. 進度與待辦

- [x] 後端 `/analyze` 與全套 API：Bedrock Converse API 讀圖（`us.anthropic.claude-sonnet-5-5`）、`build_screenshot_prompt()` 與 `evaluate_signals()`、`bbox` + IoU 紅框定位、JSON 容錯重試與 `<= 1 RPS` 限流。
- [x] 前端串接後端 API 並由 Lambda 同源託管，保留「本機模擬 Fallback」開關。
- [x] 40 張全虛構測試集真實 AWS Bedrock 端到端評估完成，數據記錄於 `eval/report.md`。
- [x] v0.2：165 真實案例庫（56 則）、165 改編測試集（76 筆）、6 項新特徵與假貸款樣態、tool use＋prompt 快取＋引用驗證；已部署上線（`/health` 顯示 `rules_version: 0.2.0`），兩套測試集 v0.1／v0.2 對照評估完成。
- [x] 已整合人工下載的真實 165 涉詐網站 CSV（`data/165_scam_urls.csv`，去重 105,893 筆真實網域＋4 筆示範網域合計 `url_count: 105,897`）並加入 `URLChecker.from_env()` 記憶體快取，已部署（`url_count: 105897`）。
- [ ] （選做）評估 DynamoDB 案件持久化、Textract 座標或 SNS 通知。
- [ ] （12/4 17:30 死線）完成一頁橫式 PDF 簡報與 3 分鐘內 Demo 影片。

## 8. 協作慣例

- 回覆與文件用繁體中文；程式碼註解以繁體中文為主，技術名詞可保留英文。
- 小步提交，commit 訊息寫清楚改了什麼。四個人同時開發時，先 pull 再改，避免同時改 `prototype/index.html` 的同一區塊。
- 新增依賴前先確認 Lambda 能用；評分引擎維持零依賴。
- 不確定的事（例如規則權重、要不要改處置等級）先問使用者，不要自行決定。
