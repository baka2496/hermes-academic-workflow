# Hermes Academic Workflow

🌐 **English** | [繁體中文](README.zh-TW.md)

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![Hermes Agent](https://img.shields.io/badge/Hermes_Agent-0.23.0-6366F1)
![MCP](https://img.shields.io/badge/MCP-TronClass_%2B_SIS-10B981)
![Telegram Bot](https://img.shields.io/badge/Telegram-Daily_Digests_%26_Alerts-26A5E4?logo=telegram&logoColor=white)

> **Unite TronClass coursework, Gmail course emails, Fu Jen Catholic University's Student Information System (SIS), and ad-hoc reminders into one local academic command center — with verified background prep and Telegram alerts.**

![Hermes Academic Workflow System Architecture](docs/overview.png)

## What Problem Does This Solve?

University coursework is scattered across LMS announcements (TronClass), professor emails (Gmail), campus portals, and chat notes, making deadlines easy to miss. This workflow splits responsibilities across two **Hermes Agent** profiles:

| Capability | How It Works |
| --- | --- |
| **Multi-Source Sync** | Syncs TronClass announcements/assignments and filtered Gmail threads every 30 minutes into a shared local SQLite queue (`academic.db`). |
| **Background Prep + Independent Verification** | Polls every 5 minutes, dispatches preparation cards on the `command-center` Kanban board to fetch handouts and draft study notes, and delivers only independently verified outputs. |
| **Telegram Q&A & Deadline Alerts** | Sends a daily digest, an **evening preview of tomorrow's exams, rooms and classes**, and reminders the day before and within **6 hours** of a deadline. Messages carry Done / Dismiss / Remind-later buttons. Supports instant Telegram queries for transcripts, enrollment certificates, course searches, and leave drafts via `FJU-SIS-MCP`. |
| **Clear Human-in-the-Loop Boundary** | Session tokens stay in Windows Credential Manager (never plaintext passwords). **Studying, attendance, exams, final assignment submissions, and formal leave confirmations always remain human-operated.** |

This repository contains only the coordinator, source collectors, Hermes plugins, academic skills, and tests. Credentials, coursework records, emails, Kanban cards, notification receipts, and databases remain strictly local.

## End-to-End Workflow

```mermaid
flowchart TD
    User["Owner (Telegram)"]

    subgraph Instant["Instant Chat (Seconds)"]
        Cmd["Academic Commander (commander)\nuser-academic-workflow plugin"]
        TC["FJU-TronClass-MCP\nDownload handouts, save assignment drafts"]
        SIS["FJU-SIS-MCP\nTranscripts, enrollment PDFs, courses, leave drafts"]
        Cred["Windows Credential Manager\nTokens only, never passwords"]
    end

    subgraph Auto["Background Schedule (Polls Every 5 Min)"]
        Coord["Academic Coordinator\nacademic-coordinator.py"]
        Sources["TronClass + Gmail\nSyncs sources every 30 min"]
        DB[("Shared Local Todo DB\nacademic.db")]
        Board["Hermes Kanban\ncommand-center"]
        Worker["Background Worker\nhermes-agent"]
        Verify["Independent Verification & Daily Digest"]
    end

    User <-->|"Ask todos, fetch files, send photos"| Cmd
    Cmd -->|"Query status / courses"| DB
    Cmd -->|"Fetch attachments / save drafts"| TC
    Cmd -->|"Transcripts / enrollment / courses / leave drafts"| SIS
    TC --- Cred
    SIS --- Cred

    Sources --> Coord
    Coord <--> DB
    Coord -->|"Dispatch prep cards"| Board
    Board --> Worker
    Worker -->|"Submit artifact manifest"| Verify
    Verify -->|"Daily digest, deadline alerts, verified notes"| User

    TC -.->|"Owner clicks Submit on TronClass"| Final["Human Final Review & Submission"]
    SIS -.->|"Owner confirms leave on SIS portal"| Final
```

## Setup on Windows

This release targets **Hermes Agent 0.23.0** (Windows Desktop) and is validated on **Python 3.14**. Prepare two Hermes profiles (`commander` and `hermes-agent`), a `command-center` Kanban board, and model credentials for both profiles. Prep cards dispatch to `hermes-agent` (defaulting to `openai-codex` / `gpt-6-luna`). Configure inside an isolated Hermes data directory and point `HERMES_HOME` to it.

1. Create the profiles and run `hermes kanban boards create command-center`, then install repository files into your Hermes home directory:

   ```powershell
   py -3 install.py --hermes-home C:/path/to/hermes-home --dry-run   # preview first
   py -3 install.py --hermes-home C:/path/to/hermes-home
   ```

   Identical files are skipped; locally modified files are reported under `conflicts` and never overwritten without `--force` (which backs up originals to `<filename>.bak-<timestamp>`). On first install, `config.json` is generated with `hermes_root`, `runtime`, and `state_root` pre-populated, and missing `config.yaml` entries are listed:

   | Repository Path | Target Path in `HERMES_HOME` |
   | --- | --- |
   | `hermes/shared/academic-workflow/` | `shared/academic-workflow/` |
   | `hermes/shared/skills/academic-workflow/` | `shared/skills/academic-workflow/` |
   | `hermes/profiles/commander/scripts/academic-coordinator.py` | `profiles/commander/scripts/academic-coordinator.py` |
   | `hermes/profiles/commander/plugins/user-academic-workflow/` | `profiles/commander/plugins/user-academic-workflow/` and `profiles/hermes-agent/plugins/user-academic-workflow/` |

2. Copy `shared/academic-workflow/config.example.json` to `config.json` in the same folder and fill in local absolute paths:
   - `hermes_payload`: Desktop `agent-payload` directory containing `hermes-agent` and `venv`.
   - `runtime`: Installed `shared/academic-workflow` path.
   - Install `pydantic`, `openai`, `jiter`, and `psutil` into `runtime_python`.
   - Keep `state_root` outside any Git checkout.

3. Merge the snippet below into both profiles' `config.yaml` (updating `external_dirs` to your local path) and set `cron.script_timeout_seconds: 1500` on `commander`. Restart or reload the gateway, then query academic todos via `commander` to verify `academic_workflow` is loaded:

   ```yaml
   plugins:
     enabled:
       - user-academic-workflow
   skills:
     external_dirs:
       - C:/path/to/hermes-home/shared/skills
   ```

### Connecting Campus Portals & Gmail

- **`tronclass_repo`**: Points to an authenticated checkout of [FJU-TronClass-MCP](https://github.com/RX5950XT/FJU-TronClass-MCP). The coordinator reads via `.venv/Scripts/python.exe` and passes `.venv/Scripts/fjumcp.exe` into prep cards.
- **`sis_repo` (optional)**: Points to an authenticated checkout of [FJU-SIS-MCP](https://github.com/baka2496/FJU-SIS-MCP). Enables downloading official digital transcripts (`action="transcript"`) and enrollment certificates (`action="enrollment"`), checking registration/course catalogs/general education/leave stats (`action="sis"`), and creating leave drafts (`action="leave_draft"` — drafts only, never auto-submitted). Tokens stay in Windows Credential Manager.
- **`mailbox` & `mail_python`**: Points to a local authorized Gmail connector implementing `gmail`, `folder`, `imap_result`, `search`, `gmail_fetch`, `describe_gmail`, and `gmail_message` used by [collect_mail.py](hermes/shared/academic-workflow/collect_mail.py). Filters candidates by sender, subject, and course name before fetching bodies. If the school mailbox forwards to your Gmail `+school` alias, everything it forwards is read, whoever sent it.
- **Telegram Delivery**: Disabled by default. Configure the bot token and private `home_channel` under `commander`, verify delivery with `academic.py telegram-test`, then set `delivery_enabled` to `true`.

### Health Check (`doctor`)

```powershell
& $config.runtime_python "$env:HERMES_HOME/shared/academic-workflow/academic.py" doctor
```

Checks config paths, TronClass environment, Kanban board, plugins & `config.yaml`, runtime packages, latest cron status, source errors, and Telegram connectivity, providing remediation steps for every failure. Exits `0` when all required checks pass (use `--no-probe` to skip live Telegram API calls).

### Creating the Paused Cron Schedule

```powershell
$env:HERMES_HOME = 'C:/path/to/hermes-home'
$config = Get-Content -Raw "$env:HERMES_HOME/shared/academic-workflow/config.json" | ConvertFrom-Json
hermes -p commander cron list --all
hermes -p commander cron create '*/5 * * * *' --name '學業工作流' `
	--script academic-coordinator.py --no-agent --deliver local --failure-deliver local `
	--interpreter $config.runtime_python --workdir $config.runtime `
	--timezone Asia/Taipei --catch-up off --paused
```

Alternatively, run `install.py --create-cron` after configuring `runtime_python`. When ready, enable with `hermes -p commander cron resume <job-id>`. The job checks Kanban cards every 5 minutes and refreshes external sources every 30 minutes by default.

### Automated Handling & Alert Rules

| Scenario | Behavior |
| --- | --- |
| **Daily Digest** | Sent after `daily_hour`, listing the next `digest_items` (default 5) with time remaining and verified study summaries. |
| **Late-Verified Materials** | Sent as follow-ups before `followup_until_hour` (default 22:00), capped at `max_followups_per_day`. |
| **Text or Picture** | The daily digest, the evening preview and the "what's coming up" answer are phone-friendly text: a bold name, then time and place, with a blank line between items. Set `digest_image` (pushed messages) or `brief_image` (answers) to `true` for the dark card picture instead; both are built from the same data. |
| **No Date Given** | Notices that ask for something without a date are rated once a day: what affects a grade or was asked of the whole class is listed by name under 沒寫期限 (the former marked 重要), optional things are only counted, and what is over is left out. The model only rates and quotes; the code works out the day, hides an item only when two answers agree, and never hides one that offers a make-up test. Dated exams and homework are always listed. The names appear in the "what's coming up" answer; the daily digest keeps to dated items and only counts the rest. |
| **Due Tomorrow / Within 6h** | The daily digest is the day-before reminder; afterwards only new or moved deadlines trigger another one, plus one within 6 hours. Dates read from an announcement (marked "to be checked") count too, and an exam with a date but no time counts for the whole day. Nothing rings before `wake_hour` (default 07:00) unless the deadline is around that hour and was never announced. |
| **Repeated Exam Notices** | Merged into one line (including the Gmail copy) with the room printed in the notice; if none is printed, the message says so and shows the usual classroom. |
| **Evening Preview** | After `evening_hour` (default 21:00): tomorrow's exams, classes, deadlines or day off. Classes nobody announced for exam week are marked unconfirmed; an empty day sends nothing. Set `evening_brief: false` to turn it off. |
| **Message Buttons** | Done, Dismiss and Remind later change local records only, never TronClass, and can be undone. Without button support in Hermes, messages are sent without them. |
| **Night** | A successful automatic restart is not announced; failed restarts, scheduler crashes and lost Hermes features wait for daytime. |
| **Definite Telegram Failure** | Releases the daily digest slot and retries at 30m, 1h, 2h, 4h, and 6h backoff. Uncertain response drops are not resent to prevent duplicates. |
| **Source / Verification / Auth Stalls** | Sends an actionable daytime health alert after `health_alert_after_minutes` (default 120m) and a recovery notice once resolved. |
| **Repeated Cron Failures** | Alerts via Telegram after `scheduler_alert_after_failures` consecutive failures (throttled to once per 12h) plus a recovery notice. |
| **Parser / Verifier Retry Exhaustion** | Parks automatically for 24 hours before retrying — no manual reset required. |
| **Disable Auto Study Prep** | Set `preparation_enabled: false` to stop opening prep cards while keeping source syncing, digests, and deadline alerts active. |
| **Model Quota Exhaustion** | Falls back in order across `verification_model`, `commander` primary model, and `fallback_model`. Prep cards use `hermes-agent`'s model order unless pinned via `preparation_model`. |

## Running Tests

Run from the repository root (synthetic fixtures live in `tests/fixtures/` and `tests/native-fixtures/`):

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install psutil
$env:PYTHONPATH = (Resolve-Path .\hermes\shared\academic-workflow).Path
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

For native Kanban integration tests, set `ACADEMIC_HERMES_PAYLOAD` to your desktop `agent-payload` directory and run the same command with `runtime_python`. All tests run against isolated SQLite databases and synthetic fixtures — no real campus, Gmail, or Telegram credentials are touched.
