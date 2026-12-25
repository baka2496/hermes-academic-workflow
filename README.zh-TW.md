# Hermes 學業總指揮官（Hermes Academic Workflow）

🌐 [English](README.md) | **繁體中文**

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![Hermes Agent](https://img.shields.io/badge/Hermes_Agent-0.23.0-6366F1)
![MCP](https://img.shields.io/badge/MCP-TronClass_%2B_SIS-10B981)
![Telegram Bot](https://img.shields.io/badge/Telegram-每日摘要與期限提醒-26A5E4?logo=telegram&logoColor=white)

> **把 TronClass 課程公告、Gmail 老師信件、輔大學生資訊平台與你交代的事項整合成單一課業中樞，自動整理待辦、準備學習材料並透過 Telegram 提醒期限。**

![Hermes 學業總指揮官系統運作總覽](docs/overview.zh-TW.png)

## 這個專案在解決什麼問題？

大學課業資訊散落在 TronClass、學校信箱、學生資訊系統與各種群組裡，一忙起來很容易漏掉作業截止日或沒帶講義。這套工作流由兩個 Hermes 角色分工協作：

| 核心能力 | 實際怎麼運作 |
| --- | --- |
| **多來源自動彙整** | 每 30 分鐘同步 TronClass 與 Gmail 相關郵件，寫入本機共用的 `academic.db` 待辦清單。 |
| **背景準備＋獨立驗證** | 每 5 分鐘巡檢待辦，透過 `command-center` 看板派工下載題目講義與整理草稿，通過獨立驗證後才交付。 |
| **Telegram 即時問答與提醒** | 每天固定推播近期事項摘要，前一晚告訴你**明天有沒有課、考什麼、在哪考**，並在截止前一天與 **6 小時內**各提醒一次；訊息下方可按「做完了」「不用管」「晚點提醒」。也能隨時私聊查成績單、在學證明、開課與建立請假草稿。 |
| **清楚的安全邊界** | 登入權杖存於 Windows 認證管理員（不存明文密碼）；**學習、出席、考試、正式繳交作業與送出假單一律由本人確認操作**。 |

儲存庫僅收錄協調器、來源讀取程式、Hermes 外掛、學業技能與測試；帳號憑證、課務資料、郵件、工作卡與資料庫全數由本機管理。

## 整體工作流

```mermaid
flowchart TD
    User["本人（Telegram）"]

    subgraph Instant["即時對話（數秒內回覆）"]
        Cmd["學業助理（commander）\nuser-academic-workflow 外掛"]
        TC["FJU-TronClass-MCP\n下載題目講義、存作業草稿"]
        SIS["FJU-SIS-MCP\n成績單、在學證明、註冊開課、請假草稿"]
        Cred["Windows 認證管理員\n只存登入權杖，不存密碼"]
    end

    subgraph Auto["背景排程（每 5 分鐘巡檢）"]
        Coord["學業協調器\nacademic-coordinator.py"]
        Sources["TronClass + Gmail\n每 30 分鐘同步來源"]
        DB[("本機共同待辦資料庫\nacademic.db")]
        Board["Hermes 看板\ncommand-center"]
        Worker["背景執行者\nhermes-agent"]
        Verify["獨立驗證與每日摘要"]
    end

    User <-->|"問待辦、要檔案、傳照片"| Cmd
    Cmd -->|"查近況／課程"| DB
    Cmd -->|"抓附件／存作業草稿"| TC
    Cmd -->|"抓成績單／在學證明／查開課／建請假草稿"| SIS
    TC --- Cred
    SIS --- Cred

    Sources --> Coord
    Coord <--> DB
    Coord -->|"派發準備卡"| Board
    Board --> Worker
    Worker -->|"提交產物 manifest"| Verify
    Verify -->|"每日摘要、期限提醒、驗證後材料"| User

    TC -.->|"本人於網頁按繳交作業"| Final["本人最終確認與提交"]
    SIS -.->|"本人於學生資訊平台確認送出假單"| Final
```

## 在 Windows 配置

本版對應 Hermes Agent 0.23.0 的 Windows 桌面版，驗證使用 Python 3.14。準備 `commander` 和 `hermes-agent` 兩個 profile、`command-center` 看板，以及兩個 profile 的模型授權。準備卡派給 `hermes-agent`，使用 `openai-codex` 的 `gpt-6-luna`。請在隔離的 Hermes 資料目錄配置，並把 `HERMES_HOME` 指向該目錄。

1. 在新環境建立上述 profile，並以 `hermes kanban boards create command-center` 建立看板。接著執行安裝程式，把儲存庫內的檔案放入 Hermes 資料目錄：

   ```powershell
   py -3 install.py --hermes-home C:/path/to/hermes-home --dry-run   # 先預覽
   py -3 install.py --hermes-home C:/path/to/hermes-home
   ```

   內容相同的檔案會略過。本機改過的檔案會列在 `conflicts`，不會被覆蓋；確認後加 `--force`，原檔會先備份成 `<檔名>.bak-<時間>`。第一次安裝會建立 `config.json` 並預先填好 `hermes_root`、`runtime` 和 `state_root`，之後不會覆寫。安裝程式也會列出兩個 profile 的 `config.yaml` 還缺哪些設定。各路徑的對應如下：

   | 儲存庫路徑 | Hermes 資料目錄內的路徑 |
   | --- | --- |
   | `hermes/shared/academic-workflow/` | `shared/academic-workflow/` |
   | `hermes/shared/skills/academic-workflow/` | `shared/skills/academic-workflow/` |
   | `hermes/profiles/commander/scripts/academic-coordinator.py` | `profiles/commander/scripts/academic-coordinator.py` |
   | `hermes/profiles/commander/plugins/user-academic-workflow/` | `profiles/commander/plugins/user-academic-workflow/` 和 `profiles/hermes-agent/plugins/user-academic-workflow/` |

2. 將 `shared/academic-workflow/config.example.json` 複製為同目錄的 `config.json`，再填入本機絕對路徑。 `hermes_payload` 指向包含 `hermes-agent` 和 `venv` 的桌面版 `agent-payload`。 `runtime` 指向安裝後的 `shared/academic-workflow`。在 `runtime_python` 對應的 Python 環境安裝 `pydantic`、`openai`、`jiter` 和 `psutil`。狀態目錄 `state_root` 放在 Git checkout 外。

3. 合併下列設定到兩個 profile 各自的 `config.yaml`。將 `external_dirs` 的範例換成本機路徑，並在 `commander` 設定 `cron.script_timeout_seconds: 1500`。啟動或重新載入 gateway 後，從學業助理（`commander`）查詢學業待辦以確認 `academic_workflow` 已載入。

   ```yaml
   plugins:
     enabled:
       - user-academic-workflow
   skills:
     external_dirs:
       - C:/path/to/hermes-home/shared/skills
   ```

### 接上學校與信箱

- `tronclass_repo` 指向已配置登入的 FJU-TronClass-MCP checkout。協調器用它的 `.venv/Scripts/python.exe` 讀取資料，並在準備卡提供 `.venv/Scripts/fjumcp.exe` 的路徑。 [FJU-TronClass-MCP](https://github.com/RX5950XT/FJU-TronClass-MCP)
- `sis_repo`（選填）指向已安裝並登入的 [FJU-SIS-MCP](https://github.com/baka2496/FJU-SIS-MCP) checkout。設定後可透過 `academic_workflow` 下載官方數位成績單（`action="transcript"`）與數位在學證明（`action="enrollment"`）、查詢註冊狀況／全校開課／通識課程／請假統計（`action="sis"`），以及建立請假草稿（`action="leave_draft"`，只存草稿不自動送出）；登入權杖存於 Windows 認證管理員，不保存明文密碼。
- `mailbox` 指向本機已授權的 Gmail 連接器，`mail_python` 指向可執行它的 Python。連接器需提供 [collect_mail.py](hermes/shared/academic-workflow/collect_mail.py) 使用的 `gmail`、`folder`、`imap_result`、`search`、`gmail_fetch`、`describe_gmail` 和 `gmail_message`。Gmail 先用寄件者、主旨和課程名稱篩選候選信，再讀候選信的內文。學校信箱若設定轉寄到 Gmail 的 `+school` 別名地址，轉進來的信不管寄件人是誰都會讀。
- Telegram 送達預設關閉。啟用前，在 `commander` 的本機 Hermes 設定 Bot 憑證和私人 `home_channel`，執行 `academic.py telegram-test` 確認收到測試訊息，再將 `delivery_enabled` 改為 `true`。

### 檢查設定

```powershell
& $config.runtime_python "$env:HERMES_HOME/shared/academic-workflow/academic.py" doctor
```

`doctor` 會逐項檢查 config 路徑、TronClass 環境、看板、外掛與 `config.yaml`、runtime 套件、最近一次排程、來源錯誤和 Telegram 連線，每個失敗項目都附修正方式。必要項目全部通過時結束碼為 0。加 `--no-probe` 可略過 Telegram API。

### 建立暫停中的排程

從 PowerShell 設定 `HERMES_HOME`。用 `cron list --all` 檢查既有排程，只有在清單尚無 `academic-coordinator.py` 時才建立。

```powershell
$env:HERMES_HOME = 'C:/path/to/hermes-home'
$config = Get-Content -Raw "$env:HERMES_HOME/shared/academic-workflow/config.json" | ConvertFrom-Json
hermes -p commander cron list --all
hermes -p commander cron create '*/5 * * * *' --name '學業工作流' `
	--script academic-coordinator.py --no-agent --deliver local --failure-deliver local `
	--interpreter $config.runtime_python --workdir $config.runtime `
	--timezone Asia/Taipei --catch-up off --paused
```

`install.py --create-cron` 會做同樣的檢查，並在沒有排程時建立暫停中的排程（需先在 `config.json` 填好 `runtime_python`）。

準備好後，用 `hermes -p commander cron resume <排程 ID>` 啟用。排程每五分鐘檢查工作卡，預設每三十分鐘讀取來源。既有安裝若也有獨立的 TronClass 公告或晨間郵件排程，請在本機管理其通知範圍，避免同一事項重複通知。此版本的 ICS 是本機待辦匯出。

### 自動處理與通知

| 情況 | 處理方式 |
| --- | --- |
| 每日摘要 | `daily_hour` 後送出，列出最近 `digest_items`（預設 5）項及剩餘時間，並附上驗證過的材料摘要。 |
| 摘要送出後才驗證完的材料 | 在 `followup_until_hour`（預設 22 點）前補送，每天最多 `max_followups_per_day` 次。 |
| 文字或圖片 | 每日摘要、前一晚的安排和「最近有什麼事」都用手機好讀的文字：名稱粗體，下面是時間和地點，項目之間空一行。想改回深色卡片圖片，把 `digest_image`（推播）或 `brief_image`（問答）設為 `true`；兩種版本用同一份資料。 |
| 沒寫期限的事 | 公告要你做事卻沒寫日期時，每天判斷一次輕重：影響成績或請全班做的，直接列在「沒寫期限」（影響成績的標「重要」）；有興趣才需要的只留數字；已經過了的不列。模型只負責判斷和抄原文，日期由程式算；要兩次判斷一致才會不列，還能補考、補測的一律照列。有日期的考試和作業不受影響，全部照列。名稱列在「最近有什麼事」的回答裡；每日摘要只列有日期的，其他算在「另有 N 項」。 |
| 明天到期／6 小時內 | 每日摘要就是前一天的提醒，之後只有新出現或改期的才再提醒；6 小時內再提醒一次。從公告讀出來、標「待核對」的日期一樣會提醒；只寫日期沒寫時間的考試算整天。`wake_hour`（預設 7 點）前不響，除非期限就在起床前後而且還沒提醒過。 |
| 同一場考試公告好幾次 | 合併成一行（含 Gmail 收到的同一則公告），附上原文寫的教室；沒寫就說沒寫，並列出平常上課的教室。 |
| 前一晚 | `evening_hour`（預設 21 點）後送出明天的考試、課表、截止事項或放假；考試週沒公告的課標「未確認」；明天沒事就不送。`evening_brief` 設 `false` 可關閉。 |
| 訊息按鈕 | 「做完了」「不用管」「晚點提醒」只改本機紀錄，不會動 TronClass，可以復原。Hermes 版本不支援按鈕時，訊息照常送出，只是沒有按鈕。 |
| 半夜 | 自動重啟成功不通知；重啟失敗、排程當掉或新版少了功能，等到白天時段才通知。 |
| Telegram 確定沒收到（被拒、DNS 或連線失敗） | 釋出當天的摘要時段，依 30 分鐘、1、2、4、6 小時重試。回應遺失這類可能已送達的情況不重送，避免重複。 |
| TronClass／Gmail 讀取失敗、解析或驗證服務停擺、準備卡因授權停住 | 持續超過 `health_alert_after_minutes`（預設 120 分鐘）後，在白天時段送一則狀態通知並附修正方式；恢復後再通知一次。 |
| 排程本身連續失敗 `scheduler_alert_after_failures` 次 | 直接送 Telegram 警示，12 小時內不重複；恢復後通知。 |
| 解析或驗證服務重試達上限 | 停放 24 小時後自動再試，不用手動恢復。 |
| 不需要自動學習材料 | 把 `preparation_enabled` 設為 `false`：不再開準備卡、不再驗證，摘要與總覽也不提材料；讀取來源、每日摘要和期限提醒照常。已做好的材料保留。 |
| 某個模型額度用完 | 解析與驗證依序改用 `verification_model`（若有設定）、`commander` 的主模型與 `fallback_model`。準備卡預設使用 `hermes-agent` 自己的模型順序；`preparation_model` 只在需要固定模型時設定。 |

## 執行測試

在 checkout 根目錄執行。測試資料寫在 `tests/fixtures/` 和 `tests/native-fixtures/`。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install psutil
$env:PYTHONPATH = (Resolve-Path .\hermes\shared\academic-workflow).Path
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

如需執行原生 Kanban 測試，將 `ACADEMIC_HERMES_PAYLOAD` 設為桌面版 `agent-payload` 的路徑，再以配置好的 `runtime_python` 重跑相同測試。測試使用合成資料和隔離的 SQLite，不會登入課務、信箱或 Telegram。
