# Running everything on one Windows laptop

This guide makes a single Windows laptop the base that runs the database, the nightly pipeline, the API and the dashboard.

## What this laptop has (checked 2026-12-21)

| Item | Status |
|---|---|
| CPU / RAM | i5-10300H, 4 cores / 8 threads, 15.8 GB: enough |
| Disk | C: 97 GB free, D: 140 GB free: enough |
| Python | 3.12.10 in `.venv`; project installed with `[dev,ml]`; 126 unit tests pass |
| Node | 22.17: enough for the dashboard |
| Sleep on AC power | Never: good |
| WSL 2 | **Not installed** |
| Docker Desktop | **Not installed** |
| Database, `data/` folder | **Not on this machine** |

## 1. Move the project out of OneDrive (once)

The project is in `OneDrive\Desktop`. OneDrive locks and re-uploads files while the pipeline writes them: the snapshot store, the shadow parquet files and the 258 MB baseline archive. `.venv` gets synced too. Move the project to a plain folder and back up on purpose instead (step 6).

```powershell
git clone https://github.com/Yatharth-Aggarwal/quant-analyst.git D:\quant-analyst
```

Then copy `.env` across, create a new `.venv` there, and work from `D:\quant-analyst` from then on.

## 2. Install WSL 2 and Docker Desktop (admin, once)

```powershell
wsl --install
```

Restart, then:

```powershell
winget install -e --id Docker.DockerDesktop
```

In Docker Desktop **Settings → General**, turn on **Start Docker Desktop when you sign in**. To stop WSL from taking most of the RAM, create `%UserProfile%\.wslconfig` with:

```ini
[wsl2]
memory=6GB
processors=4
```

## 3. Bring the data across

The code is in git. The data is not. There are two ways to get it.

### A. From the original machine (preferred: it keeps the forward record since 26 Nov)

On the **original** machine, from the project folder:

```powershell
docker compose exec -T db pg_dump -U quant -Fc -f /tmp/quant.dump quant
```

```powershell
docker compose cp db:/tmp/quant.dump .\quant.dump
```

Then copy `quant.dump` and the whole `data\` folder to the new project folder. The folder holds the snapshots, `data\ml\`, `data\manual\`, `data\logs\` and `data\backups\`. Don't use PowerShell `>` for the dump: Windows PowerShell 5.1 re-encodes it and corrupts it.

On **this** machine:

```powershell
docker compose up -d db redis
```

```powershell
docker compose cp .\quant.dump db:/tmp/quant.dump
```

```powershell
docker compose exec -T db psql -U quant -d quant -c "SELECT timescaledb_pre_restore();"
```

```powershell
docker compose exec -T db pg_restore -U quant -d quant --no-owner /tmp/quant.dump
```

```powershell
docker compose exec -T db psql -U quant -d quant -c "SELECT timescaledb_post_restore();"
```

Then confirm that nothing was lost:

```powershell
.venv\Scripts\qa coverage
```

```powershell
.venv\Scripts\qa baseline verify
```

```powershell
.venv\Scripts\qa ml-shadow verify
```

### B. Rebuild from scratch (if the original machine is gone)

1. Follow the README quick start and the Phase 4 commands, in this order: `db-upgrade`, `sync-universe`, `backfill-bhavcopy --years 10` (~2 h), `rebuild-actions`, `ingest-fundamentals`, `score-history --start 2017-12-01`.
2. Repeat the manual downloads in `docs/guides/data-downloads.md`: the Nifty 50 and Nifty 500 TRI, and the NSE filing-date exports.
3. Extract `quant_baseline_v1.tar` at the project root if a copy exists anywhere, then run `qa baseline verify`. **Without that archive the frozen baseline cannot be verified**, and a rebuilt history will not be bit-identical to it.
4. The nightly forward record (v1, v2 and shadow from 2026-11-26) exists only in the original database. A rebuild starts it again from the first night here. Record that under Deviations in `docs/plans/multi-factor-v2.md` and `docs/plans/phase-5b-ml-shadow.md`.

## 4. Start the nightly run

On this laptop, Windows Task Scheduler runs the pipeline, using the tested `.venv` (add or refresh the task with this; no admin rights needed):

```powershell
powershell -ExecutionPolicy Bypass -File D:\Nightowlery\quant-analyst\scripts\install-nightly.ps1
```

| When (India time) | What |
|---|---|
| Every night 23:00 | prices, index levels and checks, then scoring of every session still missing, then the shadow |
| Again at 23:25, 23:50 and 00:15 | the same, only if an earlier run failed or prices were not out yet |
| Once a week, after the scoring | Nifty 500 list, company results and corporate actions |

- **Nothing to do:** if the last good run already covers the latest session, a run stops at once and does not start Docker.
- **Company announcements:** every start also runs `qa news`, at most one download per 40 minutes, so normally 23:00 and 23:50. It is separate from scoring: its errors go to `data\logs\nightly\news-YYYY-MM.log`, it is stopped after two minutes, and it never changes the result of the night. Without the database the feed waits as a `.pending.xml.gz` file for the next run. An alert appears only after three days without a saved feed.
- **Use 127.0.0.1, not localhost,** in `.env`: Docker publishes the database on 127.0.0.1 only, and on Windows a connection to `localhost` first tries IPv6 and can hang for minutes.
- **Asleep and plugged in:** the task wakes the laptop. This needs the Windows setting "Allow wake timers" on Enable for mains power, in every power plan: `powercfg /setacvalueindex <plan> SUB_SLEEP RTCWAKE 1` (set 1 Jan 2027; it was "Important only", so nothing ran on 31 Dec). The script holds the laptop awake while it works. It cannot wake a laptop that is shut down or on battery.
- **Laptop was off or asleep:** the missed run starts soon after it is on again. Docker Desktop is started if it is closed.
- **Alerts:** a failed run shows a Windows alert from "Quant Analyst" that stays until dismissed, and another one when it works again. A run also counts as failed when it finishes but a day is still without scores.
- **Files:** the result of the last run is in `data\logs\nightly\status.json`, the log is next to it.
- **By hand:** run `scripts\nightly.ps1`. `scripts\nightly.ps1 -TestAlert` shows a sample alert. `scripts\install-nightly.ps1 -Remove` switches it off.
- **On time or late:** a session scored before the next weekday's 09:15 market open is on time. Anything later is marked `scored_late`.

The catch-up only scores a session once that session's prices are loaded. It never goes back before a model's first run, and it looks back at most 14 days. Older gaps raise an alert and need `qa catch-up --days N` by hand.

The Celery containers (`docker compose --profile workers up -d --build`) do the same job on a Linux server. **Don't run both on one machine**: they would score the same sessions twice. The containers also install unpinned library versions and have no alert.

## 5. Keep the laptop able to run it

- Keep it plugged in. In **Control Panel → Power Options → Choose what closing the lid does**, set **When I close the lid → Plugged in** to **Do nothing**.
- Leave it signed in, or Docker Desktop doesn't start.
- Set Windows Update **active hours** to cover 23:00 to 01:00, so it doesn't restart during the nightly run.

## 6. Daily check and backups

Daily (one minute):

```powershell
.venv\Scripts\qa catch-up --dry-run
```

Every list under `missing` should be empty, or hold only the latest session before 23:00.

Backups: the task "Nightowlery weekly backup" (Sunday 23:35) runs `D:\Nightowlery\_office\backup\backup.ps1`. It dumps this database with `scripts\backup.ps1`, then copies the whole Nightowlery folder to `C:\Nightowlery-Backup`. A test restore of the 23 Dec 2026 dump matched the live database on all six tables compared.

## 7. Manual chores that stay manual

- **TRI benchmarks:** download the Nifty 50 and Nifty 500 TRI monthly. Without them, research portfolios fall back to the price index.
- **Filing dates:** after each results season (Feb, May, Aug, Nov), export the NSE filings and run `qa import-filing-dates`. Until then, new quarters use estimated dates.
