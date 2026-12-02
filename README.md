<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="antigravity-convo-renamer hero showing Before and After Antigravity IDE sidebar titles formatted as MMDD | compact theme">
</p>

<p align="center">
  <b>English</b> &nbsp;|&nbsp; <a href="./README.zh-CN.md">简体中文</a>
</p>

# antigravity-convo-renamer

Keep your Antigravity IDE conversation sidebar readable. This utility automatically formats chat titles into date-prefixed, compact summaries (`MMDD｜<theme>`) within **10 Chinese characters (20 display units) or 15 ASCII characters**, and runs silently every 15 minutes via Windows Task Scheduler.

---

## Why This Exists

Antigravity generates multi-word English titles (`Project Architecture Review And Enhancement`, `Stripe Integration Progress Check`, `Delete Google Search Photos`) that clip behind timestamps in the narrow left sidebar.

| Raw IDE Title | Sidebar Before | Formatted After |
| :--- | :--- | :--- |
| `Stripe Integration Progress Check` | `Stripe Integration Progress Che...` | `1121｜Stripe支付进度` |
| `Video Translation And Transcription Tools` | `Video Translation And Transcript...` | `1116｜视频翻译转录工具` |
| `Delete Google Search Photos` | `Delete Google Search Photos ...` | `1119｜删Google搜索照片` |
| `Project Architecture Review And Enhancement` | `Project Architecture Review And ...` | `1122｜项目架构审查完善` |
| `Unknown Library Migration Guide` | `Unknown Library Migration Guid...` | `1122｜Unknown Library` |

Instead of truncating mid-word, the compaction engine:
- Preserves clean full translations first using phrase-longest-match semantics.
- Rejects half-translated Chinglish fragments and falls back cleanly to word-boundary-compacted English (`<= 15` chars).
- Respects optional per-workspace rules (`rules.json`) for coursework, sprints, or client prefixes without modifying source code.

---

## How It Works

<p align="center">
  <img src="./assets/readme/workflow.svg" width="100%" alt="Four-stage rename pipeline: Hub and PID discovery, safe protobuf scan, semantic sidebar compaction, and loopback RPC write">
</p>

1. **Non-Blocking `Stop` Hook + 15-Min Polling**: Includes `plugin/hooks.json` so Antigravity Desktop triggers `renamer.py hook` at the end of every turn (~60ms detached background dispatch) while Windows Task Scheduler acts as a 15-minute safety net.
2. **Read-Only SQLite + Protobuf Merge**: Queries `conversation_summaries.db` (`?mode=ro`) to skip subagents (`nesting_depth > 0`) and archived chats, while merging `agyhub_summaries_proto.pb` for creation timestamps.
3. **Manual-Title Lock & Conflict Prevention**: Tracks per-thread baselines in `plugin_data/antigravity-convo-renamer/threads/<id>.json`. Manual sidebar edits automatically lock the thread (`--lock` / `--unlock` also supported); same-project duplicates are disambiguated (`-2`); confirmation-only turns (`ok`, `thanks`, `继续`) are skipped via SHA-256 turn snapshots.
4. **Antigravity 2.34+ Daemon Discovery & Optional `agy` LLM Fallback**: Discovers live `language_server` endpoints from `daemon/hub_*.json` with PID/loopback checks and `ProxyHandler({})` proxy bypass. When `agy` CLI is installed (`llm_mode: "auto"`), optionally invokes `agy -p --model gemini-4-hydrogen-low` for unfamiliar English titles; otherwise uses zero-quota deterministic compaction.

---

## Quick Start (Windows)

### 1. Clone and install dependencies

```powershell
git clone https://github.com/Tyleraltight/antigravity-convo-renamer.git
cd antigravity-convo-renamer
pip install -r requirements.txt
```

### 2. Preview with dry-run (recommended first)

No titles are modified when `--dry-run` is passed:

```powershell
.\scripts\run_cli.bat --dry-run
```

Example output:

```text
[DRY-RUN] 'Stripe Integration Progress Check' -> '1121｜Stripe支付进度' (ID: b706d4d6)
[DRY-RUN] 'Project Architecture Review And Enhancement' -> '1122｜项目架构审查完善' (ID: d32c0582)
AutoRename finished (dry_run=True). Renamed: 2, Skipped: 351, OK: True
```

### 3. Run once live or install the 15-minute scheduler

Run once immediately:

```powershell
.\scripts\run_cli.bat
```

Or register the background Windows Task Scheduler job (runs every 15 minutes silently):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_task.ps1
```

To remove the scheduled task later:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\uninstall_task.ps1
```

---

## Custom Workspace Rules & Dictionary (`rules.json`)

Copy `rules.example.json` to `rules.json` (gitignored) to customize timezone, width limits, domain terms, or project-specific naming patterns:

```json
{
  "timezone": "Asia/Shanghai",
  "max_cjk_units": 20,
  "max_eng_chars": 15,
  "tech_allowlist": ["STRIPE", "SUPABASE", "NEXTJS"],
  "custom_translations": {
    "stripe integration progress check": "Stripe支付进度"
  },
  "workspace_rules": [
    {
      "path_contains": "/my-coursework",
      "skip_if_matches": "^(CourseA|Capstone)-[-_A-Za-z0-9]+$",
      "rules": [
        {
          "match_any": ["coursea"],
          "regex_extract": {
            "pattern": "week\\s*(\\d+)",
            "template": "CourseA-W{1}",
            "fallback": "CourseA-Lab"
          }
        }
      ]
    }
  ]
}
```

Pass a custom path anytime with:

```powershell
python renamer.py --config .\my-rules.json --dry-run
```

---

## Logs & Verification

- Rotating logs are written to `~\.gemini\antigravity\logs\auto_rename.log` (`1 MB` x 3 backups).
- Run the unit test suite (`13` tests covering protobuf bounds, SQLite subagent/archived filtering, manual-lock/confirmation skip, project conflict disambiguation, Stop Hook dispatch, stale PID/loopback filtering, proxy bypass, sidebar compaction, custom JSON rules, and Windows mutex re-entrancy):

```powershell
python -m unittest discover -s tests -v
```

---

## Requirements & Compatibility

- Windows 10 / 11 with Antigravity IDE running locally (`2.34+` or legacy `< 2.34`)
- Python `3.11+` (`psutil>=5.9.0`, `tzdata>=2024.1`)

## License

[MIT](./LICENSE)
