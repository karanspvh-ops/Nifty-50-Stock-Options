# Recovery notes: old laptop to temporary PC (6 Dec 2026)

The old laptop died after 26 Nov 2026. Its hard drive is mounted on this PC as **D:**, so every old `C:\Users\karan\...` path is now `D:\Users\karan\...`.

## Where things stand

| Item | State |
|---|---|
| Code | `D:\Users\karan\OneDrive\Desktop\Project\Algo Strategies\Nifty 50 Stock Options`, branch `session/zerodha-migration`, in sync with GitHub. Last commit is `32893de` "Feed watchdog; cloud sync keeps every row". No uncommitted code changes. |
| Databases | `D:\SPVH-Trading-Data\trading.db` (784 trades, none open, last write 1 Dec 12:39) and `nifty_options.db` (last write 30 Nov 15:46). Both strategies are in paper mode. |
| Cloudflare | Team site https://spvh-desk.spventures-inv.workers.dev and the D1 collector are unchanged. 1 Dec's NIFTY minutes are probably still waiting in D1; the backend pulls them on its next start. 2–5 Dec were not collected, because Cloudflare needs the daily Zerodha session from the backend. |
| Chat | Session `b1e67ccd-5274-4227-887b-6a501834a439` (1 Jun–26 Nov) is restored into this PC's Claude, with paths mapped to D:. A readable, redacted copy is in the parent folder: `Algo Strategies\Nifty Options - recovered chat.md`. |

**Where the chat ended (26 Nov):**
- The feed watchdog and the cloud-sync fix (no dropped rows) were added, committed and pushed. The backend was restarted with them at 06:37.
- Zerodha's live feed opens at about 07:30 IST; before that it refuses with 403.
- Nothing was half-finished.

## Setup done on this PC (6 Dec)

1. **Data folder.** `config.json` (gitignored) now has `"data_dir": "D:\\SPVH-Trading-Data"`. The code's default is `C:\SPVH-Trading-Data`, which doesn't exist here. Without this setting the backend would create empty databases, and cloud sync would pull Cloudflare's stored rows into them and delete them from Cloudflare. If the drive letter ever changes, update this value first. With the drive missing, the backend fails at start instead of creating empty databases.
2. **Python.** A project `.venv` (Python 3.13, gitignored) with the core packages pinned to the old laptop's versions (`installed_packages.txt`): fastapi 0.136.3, SQLAlchemy 2.0.50, pandas 3.0.3, kiteconnect 5.2.0, websockets 16.0, uvicorn 0.48.0. `backend.main` loads with all 90 routes and resolves its databases to D:.
3. **Launcher.** `scripts\start-platform.bat` now finds the project folder from its own location and uses `.venv` when it exists. It still works on the old laptop's layout. The pm2 service scripts (`install-service.bat`, `start-morning.bat`, `morning-restart.bat`, `ecosystem.config.js`) still point at the old laptop and aren't set up here.
4. **Frontend.** The existing `node_modules` work here: the test build succeeded. `tsc` reports three old type errors (SystemCheckPanel.tsx and ReportsView.tsx). They don't affect `npm run dev`, and the code is unchanged from the old laptop.
5. **Git.** This folder is marked safe for git on this PC, and its commits use the old identity (karanspvh-ops).

**Still yours to do:**
- Log in to Zerodha from the dashboard: `kite_token.json` is from 1 Dec and has expired.
- For live orders, the static IP registered in the Kite developer console must match this PC's internet connection. Paper mode doesn't need it.

## Starting

Double-click `scripts\start-platform.bat`. It opens the backend window (port 8000, don't close it) and the frontend (port 3000).

## Resuming the old chat

```
cd "D:\Users\karan\OneDrive\Desktop\Project\Algo Strategies\Nifty 50 Stock Options"
claude --resume b1e67ccd-5274-4227-887b-6a501834a439
```
Send this as the first message: "We are on a temporary PC now. Read RECOVERY_NOTES.md before doing anything."

Your standing rules are copied into this PC's Claude memory:
- ask before changes;
- commit and push after each change;
- save files in this folder;
- don't run the servers yourself;
- the cross-thread rule.
