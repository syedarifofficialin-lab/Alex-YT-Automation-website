Alex Automations — 24/7 Cloud AI Shorts, Video & YouTube Studio

1. Run Locally:
   pip install -r requirements.txt
   python server.py
   Open: http://127.0.0.1:8000
   (The 24/7 IST weekly scheduler starts automatically inside server.py.)

2. Deploy Online 24/7 (so it runs even when your PC/internet is off):
   - Option A (Render / Railway / Koyeb via Dockerfile or render.yaml):
     1) Push this repo to GitHub.
     2) Create a new Web Service from the repo (Docker runtime / render.yaml).
     3) Add env vars: GEMINI_API_KEY, YOUTUBE_CLIENT_SECRET_JSON, YOUTUBE_TOKEN_JSON.
     4) Add your live URL (<https://your-app>/api/youtube/oauth2callback) to Google Cloud OAuth Authorized Redirect URIs.
   - Option B (Keep free cloud instances awake 24/7):
     - Set GitHub repo variable STUDIO_URL = https://your-app-url (uses .github/workflows/keep-alive.yml), OR
     - Add https://your-app-url/api/ping to UptimeRobot / Cron-job.org every 5-10 minutes.

3. Optional Gemini API key:
   - Paste in Studio UI ("AI Engine Settings" -> Save Key), or set GEMINI_API_KEY env var.

4. Connect YouTube Channel (YouTube Data API v3):
   - Upload client_secret.json in Studio UI (or set YOUTUBE_CLIENT_SECRET_JSON env var) and click "Connect YouTube Channel".

5. Standalone CLI / Scheduler (optional):
   python cli_daily.py
   python scheduler_runner.py
