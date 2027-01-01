# BillGuard frontend

React 18 + Vite + TypeScript + Tailwind. Talks to the FastAPI backend only; the browser holds a short-lived **owner session token** (in memory + sessionStorage) and never an API key.

```powershell
cd frontend
npm install
npm run dev          # http://localhost:5173, proxies /api -> http://127.0.0.1:8000
npm run typecheck
npm test             # vitest (formatters, UI, mocked-API integration, demo-mode lock)
npm run build        # production bundle in dist/
```

Sign in as the owner (`OWNER_PASSWORD` from the backend env; email = `APPROVAL_OWNER_EMAIL`).

Pages: Overview, Pre-Bill Validation (+ review), Collections (+ customer account), Customer Replies, Approvals, Invoice Management, Customers, Audit Logs, Reports, Settings.

**Demo mode** ("Use demo data" on the login page) serves invented fixtures from `src/demo/` with an amber banner; approve/reject/send/sweep are disabled. It is separate from live mode, which only shows backend data.

`public/reports/evaluation_report.json` is a copy of `reports/evaluation_report.json` (regenerate with `python -m scripts.evaluate_all`).
