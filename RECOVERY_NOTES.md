# Recovery notes: old laptop to temporary PC (6 Dec 2026)

The old laptop died after 26 Nov 2026. Everything now runs from this PC's own disk, so the old hard drive can be unplugged.

## Where things live

| Item | Location |
|---|---|
| Code | `C:\Users\krnng\OneDrive\Desktop\Algo\Nifty 50 Stock Options`, branch `session/zerodha-migration` |
| Databases | `C:\SPVH-Trading-Data`: `trading.db` (784 trades, none open, both strategies paper) and `nifty_options.db`, plus `actions.log`. Copied from the drive with SQLite's backup; row counts match for every table and the integrity check is ok. |
| Python | The project's `.venv` (Python 3.13). Core packages are pinned to the old laptop's versions: fastapi 0.136.3, SQLAlchemy 2.0.50, pandas 3.0.3, kiteconnect 5.2.0, websockets 16.0, uvicorn 0.48.0. |
| Readable chat | `C:\Users\krnng\OneDrive\Desktop\Algo\Nifty Options - recovered chat.md` (API keys blanked out) |

**Why the databases aren't in the Algo folder:** the Algo folder is inside OneDrive, which is syncing on this PC. OneDrive can lock or replace a SQLite file mid-write, which is why the databases were moved out of OneDrive in November. `config.json` (gitignored) sets `"data_dir": "C:\\SPVH-Trading-Data"`.

**Don't run anything from the old drive.** It still holds a stale copy of the project and databases (`D:\Users\karan\...` and `D:\SPVH-Trading-Data`, data up to 1 Dec). A backend started there would write to the drive's databases and pull Cloudflare's stored NIFTY rows away from the C: ones. Treat the drive as a backup only.

## State when the old chat ended (26 Nov)

- The feed watchdog and the cloud-sync fix (no dropped rows) were added and pushed. Nothing was half-finished.
- Zerodha's live feed opens at about 07:30 IST; before that it refuses with 403.
- Cloudflare's team site and D1 collector are unchanged. 1 Dec's NIFTY minutes are probably still waiting in D1; the backend pulls them on its next start. 2–5 Dec were not collected, because Cloudflare needs the daily Zerodha session from the backend.

## Starting

Double-click `scripts\start-platform.bat`. It finds the project folder and `.venv` by itself, then opens the backend (port 8000, don't close it) and the frontend (port 3000). Then log in to Zerodha from the dashboard: the saved login from 1 Dec has expired.

**Not set up on this PC:** the pm2 service scripts (`install-service.bat`, `start-morning.bat`, `morning-restart.bat`, `ecosystem.config.js`) still point at the old laptop.

**Known, harmless:** `tsc` reports three old type errors (SystemCheckPanel.tsx and ReportsView.tsx). They don't affect `npm run dev`.

**Live trading only:** the static IP registered in the Kite developer console must match this PC's internet connection.

## Moving to the new laptop

The folder `C:\Users\krnng\OneDrive\Desktop\Algo\One Time Setup` holds everything needed (instructions in its `READ ME FIRST.txt`):
1. **On this PC, right before you switch:** close the backend and frontend, then double-click `Update Bundle (run on old PC).bat` to repack the latest code and data.
2. **Copy** the whole folder to the new laptop.
3. **On the new laptop:** double-click `Setup.bat`.

The setup's source is in `setup\`: `Setup.ps1`, `Make-Bundle.ps1` and `setup_helper.py`. The bundle contains your API keys, so keep it private.

## Git

The commits made on this PC are local only. This PC's GitHub login (`krnngd`) has no access to `karanspvh-ops/Nifty-50-Stock-Options`. To push: run `gh auth login` as karanspvh-ops, then `git push origin session/zerodha-migration`.

## Resuming the old chat

```
cd "C:\Users\krnng\OneDrive\Desktop\Algo\Nifty 50 Stock Options"
claude --resume b1e67ccd-5274-4227-887b-6a501834a439
```
Send this as the first message: "We are on a temporary PC now. Read RECOVERY_NOTES.md before doing anything."

The restored chat's paths point at this C: folder. Your standing rules are in Claude's memory for this folder:
- ask before changes;
- commit and push after each change;
- save files in this folder;
- don't run the servers yourself;
- the cross-thread rule.
