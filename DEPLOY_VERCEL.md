# Deploying PrintFlow Express on Vercel (Online SaaS Mode)

This project is structured to deploy directly to **Vercel** via `api/index.py` and `vercel.json`.

## 1. Deploy to Vercel
Option A — **GitHub (Recommended for sharing)**
1. Push this folder to a GitHub repository. (`.vercelignore` and `.gitignore` keep local databases, uploads, and Windows ZIPs out of the deploy.)
2. Go to [vercel.com/new](https://vercel.com/new) and import your repository.
3. Click **Deploy** — Vercel automatically detects `vercel.json`, `api/index.py`, and `requirements.txt`.

Option B — **Vercel CLI**
```bash
npm i -g vercel
vercel --prod
```

## 2. Connect Free Neon PostgreSQL (Recommended — Permanent Shared Data)
Without a cloud database, Vercel's `/tmp` SQLite resets across serverless instances (causing `"Admin not found"` when clicking **Visit Panel**).

1. Open your project in the **Vercel Dashboard → Storage → Create Database → Neon (Free)**.
2. Click **Connect to Project** — Vercel automatically adds `DATABASE_URL` (and `POSTGRES_URL`) to your environment variables.
3. Also add these Environment Variables under **Settings → Environment Variables**:

| Variable | Value | Purpose |
|---|---|---|
| `PRINTFLOW_SECRET` | Random 32+ char string | Keeps login sessions valid across instances |
| `PRINTFLOW_DEBUG` | `0` | Disables Flask debug mode in production |
| `PRINTFLOW_TIMEZONE` | `Asia/Kolkata` | Shop schedule & health clock timezone |
| `PRINTFLOW_MAX_UPLOAD_MB` | `20` | Max upload size per document |

4. Redeploy with `npx vercel --prod`.
5. Confirm Neon is active by visiting `https://<your-app>.vercel.app/health` — it will show `"db_backend": "neon_postgres"`.

## 3. First Login & Onboarding Admins
1. Open `https://<your-app>.vercel.app/admin/login`.
2. On first visit, create your **Super Admin** username and password.
3. Inside **Super Admin → Admins**, create any shop admin (Name, Username, Password, Mobile, Email, Address) and choose which panels they can access (Queue, QR, Branding, Online Hours, Pricing, Coupons, Printer, History, Analytics).
4. Share `https://<your-app>.vercel.app/admin/login` with each onboarded admin — they sign in with that exact username and password and land straight in their isolated `/admin` workspace.

## 4. Connecting Physical Printers (Online Mode)
Vercel runs in the cloud, so physical printers on each shop's Windows PC connect over HTTPS using `print_agent.py`:
```powershell
python print_agent.py --server https://<your-app>.vercel.app --name "Counter-1"
```

## Important Note About Storage Persistence on Vercel
Vercel serverless functions have a **read-only filesystem** outside `/tmp`, and `/tmp` is **temporary** (it resets when an instance restarts or scales).
- `config.py` automatically switches writable storage (`printflow.db`, `uploads/`, `logs/`) to `/tmp/printflow_data` when `VERCEL=1`, so the app runs cleanly online out of the box for demos and testing.
- For **permanent production data** across restarts (admins, queues, logs, branding logos), use the included `docker-compose.yml` (PostgreSQL 16 + Caddy HTTPS) on a VPS/Render/Railway, or connect a managed PostgreSQL database.
