"""FastAPI backend serving Alex Automations Studio, AI video pipeline, and YouTube upload."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import uvicorn
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config_store import (
    BASE_DIR,
    CLIENT_SECRET_PATH,
    OUTPUTS_DIR,
    WEEKLY_UPLOAD_SCHEDULE_IST,
    append_scheduler_log,
    ensure_dirs,
    load_config,
    load_history,
    load_scheduler_logs,
    sanitize_config,
    save_config,
    update_history_item,
)
from pipeline import NICHES, VOICES, GenerationRequest, run_generation_pipeline
from youtube_uploader import (
    complete_web_auth,
    create_web_auth_url,
    disconnect_youtube,
    get_channel_status,
    upload_video,
)

IST = ZoneInfo("Asia/Kolkata")
ensure_dirs()

SCHEDULER = BackgroundScheduler(timezone=IST)
SCHEDULER_LOCK = threading.Lock()
JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


def _ist_now_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def _execute_scheduled_run(trigger_label: str, job_id: str | None = None) -> dict[str, Any]:
    """Run the automated daily generation + YouTube upload pipeline and log outcome."""
    started_at = _ist_now_str()
    cfg = load_config()
    if job_id is None and not cfg.get("scheduler_enabled", True):
        return {"status": "skipped", "reason": "scheduler_paused"}

    def _progress(pct: int, msg: str) -> None:
        if job_id:
            with JOBS_LOCK:
                if job_id in JOBS:
                    JOBS[job_id]["progress"] = pct
                    JOBS[job_id]["message"] = msg

    try:
        video_type = cfg.get("default_format") or "short"
        privacy = cfg.get("youtube_privacy") or "private"
        niche_id = str(cfg.get("default_niche") or "moral_fables")
        req = GenerationRequest(
            prompt="",
            video_type=video_type,
            short_seconds=int(cfg.get("default_short_seconds", 35)),
            num_parts=1,
            niche_id=niche_id,
            random_niche=(not niche_id),
            voice=cfg.get("voice", "en-US-AndrewNeural"),
        )
        records = run_generation_pipeline(req, progress_cb=_progress)
        yt_status = get_channel_status()
        uploaded_urls: list[str] = []
        yt_notes: list[str] = []
        for rec in records:
            if cfg.get("auto_upload_youtube", True):
                if yt_status.get("connected"):
                    try:
                        _progress(95, "Uploading to YouTube...")
                        up = upload_video(
                            video_path=Path(rec["file_path"]),
                            title=rec["title"],
                            description=rec["description"],
                            tags=rec.get("tags") or [],
                            privacy_status=privacy,
                            is_short=(rec["video_type"] == "short"),
                        )
                        update_history_item(
                            rec["id"],
                            {
                                "youtube_status": "uploaded",
                                "youtube_video_id": up["video_id"],
                                "youtube_url": up["url"],
                                "youtube_privacy": up["privacy_status"],
                            },
                        )
                        rec["youtube_status"] = "uploaded"
                        rec["youtube_url"] = up["url"]
                        uploaded_urls.append(up["url"])
                    except Exception as exc:  # noqa: BLE001
                        err = f"upload_error: {exc}"
                        update_history_item(rec["id"], {"youtube_status": err})
                        rec["youtube_status"] = err
                        yt_notes.append(err)
                else:
                    update_history_item(rec["id"], {"youtube_status": "pending_youtube_auth"})
                    rec["youtube_status"] = "pending_youtube_auth"
                    yt_notes.append("pending_youtube_auth")

        summary = {
            "time_ist": started_at,
            "trigger": trigger_label,
            "status": "ok",
            "title": records[0]["title"] if records else "",
            "youtube_url": uploaded_urls[0] if uploaded_urls else "",
            "note": "; ".join(yt_notes) if yt_notes else "Completed",
        }
        append_scheduler_log(summary)
        if job_id:
            with JOBS_LOCK:
                JOBS[job_id]["status"] = "done"
                JOBS[job_id]["progress"] = 100
                JOBS[job_id]["message"] = f"Automation run complete: {summary['title']}"
                JOBS[job_id]["results"] = records
        return summary
    except Exception as exc:  # noqa: BLE001
        err_entry = {
            "time_ist": started_at,
            "trigger": trigger_label,
            "status": "error",
            "title": "",
            "youtube_url": "",
            "note": str(exc),
        }
        append_scheduler_log(err_entry)
        if job_id:
            with JOBS_LOCK:
                JOBS[job_id]["status"] = "error"
                JOBS[job_id]["message"] = str(exc)
        return err_entry


def _init_scheduler() -> None:
    with SCHEDULER_LOCK:
        if SCHEDULER.running:
            return
        for day, spec in WEEKLY_UPLOAD_SCHEDULE_IST.items():
            SCHEDULER.add_job(
                _execute_scheduled_run,
                CronTrigger(day_of_week=day, hour=spec["hour"], minute=spec["minute"], timezone=IST),
                args=[f"{day.upper()} ({spec['window']})"],
                id=f"yt_daily_{day}",
                replace_existing=True,
                misfire_grace_time=3600,
            )
        SCHEDULER.start()
        if not load_config().get("scheduler_enabled", True):
            SCHEDULER.pause()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _init_scheduler()
    try:
        yield
    finally:
        with SCHEDULER_LOCK:
            if SCHEDULER.running:
                SCHEDULER.shutdown(wait=False)


app = FastAPI(title="Alex Automations Studio API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/outputs", StaticFiles(directory=str(OUTPUTS_DIR)), name="outputs")


class ConfigPayload(BaseModel):
    gemini_api_key: str | None = None
    voice: str | None = None
    default_format: str | None = None
    default_short_seconds: int | None = None
    default_niche: str | None = None
    youtube_privacy: str | None = None
    auto_upload_youtube: bool | None = None
    scheduler_enabled: bool | None = None


class SchedulerTogglePayload(BaseModel):
    enabled: bool


class GeneratePayload(BaseModel):
    prompt: str = ""
    video_type: str = "short"
    short_seconds: int = 30
    num_parts: int = 1
    niche_id: str = ""
    random_niche: bool = False
    gemini_api_key: str = ""
    voice: str = ""
    auto_upload: bool = False
    privacy: str = ""


class UploadPayload(BaseModel):
    privacy: str | None = None


def _get_scheduler_state() -> dict[str, Any]:
    cfg = load_config()
    enabled = bool(cfg.get("scheduler_enabled", True))
    jobs_out: list[dict[str, Any]] = []
    next_runs: list[str] = []
    for day, spec in WEEKLY_UPLOAD_SCHEDULE_IST.items():
        job = SCHEDULER.get_job(f"yt_daily_{day}") if SCHEDULER.running else None
        nxt = job.next_run_time.astimezone(IST).strftime("%Y-%m-%d %H:%M IST") if (job and job.next_run_time) else None
        if nxt:
            next_runs.append(nxt)
        jobs_out.append(
            {
                "day": day.upper(),
                "time_ist": f"{spec['hour']:02d}:{spec['minute']:02d} IST",
                "window": spec["window"],
                "priority": spec["priority"],
                "next_run": nxt,
            }
        )
    next_runs.sort()
    return {
        "enabled": enabled,
        "running": bool(SCHEDULER.running),
        "timezone": "Asia/Kolkata",
        "ist_now": _ist_now_str(),
        "next_run": next_runs[0] if (enabled and next_runs) else None,
        "schedule": jobs_out,
        "logs": load_scheduler_logs()[:15],
    }


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_path = BASE_DIR / "index.html"
    return HTMLResponse(html_path.read_text(encoding="utf-8"))


@app.get("/api/ping")
def ping() -> dict[str, Any]:
    """Lightweight keep-alive endpoint for 24/7 uptime monitors."""
    cfg = load_config()
    return {
        "ok": True,
        "ist_now": _ist_now_str(),
        "scheduler_enabled": bool(cfg.get("scheduler_enabled", True)),
        "scheduler_running": bool(SCHEDULER.running),
    }


@app.get("/api/scheduler")
def scheduler_status() -> dict[str, Any]:
    return _get_scheduler_state()


@app.post("/api/scheduler/toggle")
def scheduler_toggle(payload: SchedulerTogglePayload) -> dict[str, Any]:
    save_config({"scheduler_enabled": payload.enabled})
    with SCHEDULER_LOCK:
        if SCHEDULER.running:
            if payload.enabled:
                SCHEDULER.resume()
            else:
                SCHEDULER.pause()
    return _get_scheduler_state()


@app.post("/api/scheduler/run-now")
def scheduler_run_now(background_tasks: BackgroundTasks) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:10]
    with JOBS_LOCK:
        JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "progress": 5,
            "message": "Running 24/7 scheduled pipeline manually...",
            "results": [],
        }
    background_tasks.add_task(_execute_scheduled_run, "Manual Cloud Trigger", job_id)
    return {"job_id": job_id}


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "niches": [{"id": n["id"], "name": n["name"]} for n in NICHES],
        "voices": VOICES,
        "config": sanitize_config(load_config()),
        "youtube": get_channel_status(),
        "scheduler": _get_scheduler_state(),
    }


@app.get("/api/config")
def get_config_endpoint() -> dict[str, Any]:
    return sanitize_config(load_config())


@app.post("/api/config")
def update_config_endpoint(payload: ConfigPayload) -> dict[str, Any]:
    return save_config(payload.model_dump())


@app.get("/api/outputs")
def list_outputs() -> list[dict[str, Any]]:
    return load_history()


def _run_job(job_id: str, payload: GeneratePayload) -> None:
    def _progress(pct: int, msg: str) -> None:
        with JOBS_LOCK:
            if job_id in JOBS:
                JOBS[job_id]["progress"] = pct
                JOBS[job_id]["message"] = msg

    try:
        cfg = load_config()
        req = GenerationRequest(
            prompt=payload.prompt,
            video_type=payload.video_type,
            short_seconds=payload.short_seconds,
            num_parts=payload.num_parts,
            niche_id=payload.niche_id,
            random_niche=payload.random_niche,
            gemini_api_key=payload.gemini_api_key,
            voice=payload.voice or cfg.get("voice", "en-US-AndrewNeural"),
        )
        records = run_generation_pipeline(req, progress_cb=_progress)

        if payload.auto_upload:
            yt = get_channel_status()
            privacy = payload.privacy or cfg.get("youtube_privacy", "private")
            for idx, rec in enumerate(records):
                if yt.get("connected"):
                    _progress(95, f"Uploading {idx + 1}/{len(records)} to YouTube...")
                    try:
                        up = upload_video(
                            video_path=Path(rec["file_path"]),
                            title=rec["title"],
                            description=rec["description"],
                            tags=rec.get("tags") or [],
                            privacy_status=privacy,
                            is_short=(rec["video_type"] == "short"),
                        )
                        rec["youtube_status"] = "uploaded"
                        rec["youtube_video_id"] = up["video_id"]
                        rec["youtube_url"] = up["url"]
                        update_history_item(
                            rec["id"],
                            {
                                "youtube_status": "uploaded",
                                "youtube_video_id": up["video_id"],
                                "youtube_url": up["url"],
                            },
                        )
                    except Exception as exc:  # noqa: BLE001
                        rec["youtube_status"] = f"upload_error: {exc}"
                        update_history_item(rec["id"], {"youtube_status": rec["youtube_status"]})
                else:
                    rec["youtube_status"] = "pending_youtube_auth"

        with JOBS_LOCK:
            JOBS[job_id]["status"] = "done"
            JOBS[job_id]["progress"] = 100
            JOBS[job_id]["message"] = f"Generated {len(records)} video(s)."
            JOBS[job_id]["results"] = records
    except Exception as exc:  # noqa: BLE001
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "error"
            JOBS[job_id]["message"] = str(exc)


@app.post("/api/generate")
def start_generation(payload: GeneratePayload, background_tasks: BackgroundTasks) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:10]
    with JOBS_LOCK:
        JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "progress": 5,
            "message": "Queued...",
            "results": [],
        }
    background_tasks.add_task(_run_job, job_id, payload)
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return dict(job)


@app.get("/api/jobs/{job_id}/stream")
async def stream_job(job_id: str) -> StreamingResponse:
    """Real-time Server-Sent Events stream for live generation/upload progress."""
    with JOBS_LOCK:
        if job_id not in JOBS:
            raise HTTPException(status_code=404, detail="Job not found")

    async def _event_gen():
        last_payload = ""
        while True:
            with JOBS_LOCK:
                job = dict(JOBS.get(job_id) or {})
            if not job:
                break
            payload = json.dumps(job, ensure_ascii=False)
            if payload != last_payload:
                yield f"data: {payload}\n\n"
                last_payload = payload
            if job.get("status") in {"done", "error"}:
                break
            await asyncio.sleep(0.35)

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/youtube/status")
def youtube_status() -> dict[str, Any]:
    return get_channel_status()


@app.post("/api/youtube/upload-secret")
async def upload_client_secret(file: UploadFile = File(...)) -> dict[str, Any]:
    raw = await file.read()
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if not any(k in parsed for k in ("installed", "web")):
            raise ValueError("JSON must be a Google OAuth Client ID file ('installed' or 'web').")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Invalid client_secret.json: {exc}") from exc

    ensure_dirs()
    CLIENT_SECRET_PATH.write_bytes(raw)
    return get_channel_status()


def _oauth_redirect_uri(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}/api/youtube/oauth2callback"


@app.get("/api/youtube/auth-url")
def youtube_auth_url(request: Request) -> dict[str, str]:
    redirect_uri = _oauth_redirect_uri(request)
    try:
        url, _ = create_web_auth_url(redirect_uri)
        return {"auth_url": url, "redirect_uri": redirect_uri}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/youtube/oauth2callback")
def youtube_oauth_callback(request: Request, code: str = "", error: str = "") -> RedirectResponse:
    if error or not code:
        return RedirectResponse(url=f"/?yt_error={error or 'missing_code'}")
    redirect_uri = _oauth_redirect_uri(request)
    try:
        complete_web_auth(redirect_uri, code)
        return RedirectResponse(url="/?yt_connected=1")
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(url=f"/?yt_error={str(exc)}")


@app.post("/api/youtube/disconnect")
def youtube_disconnect() -> dict[str, Any]:
    disconnect_youtube()
    return get_channel_status()


@app.post("/api/upload/{video_id}")
def upload_existing(video_id: str, payload: UploadPayload | None = None) -> dict[str, Any]:
    items = load_history()
    target = next((x for x in items if x.get("id") == video_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Video not found in history")

    cfg = load_config()
    privacy = (payload.privacy if payload else None) or cfg.get("youtube_privacy", "private")
    try:
        up = upload_video(
            video_path=Path(target["file_path"]),
            title=target["title"],
            description=target["description"],
            tags=target.get("tags") or [],
            privacy_status=privacy,
            is_short=(target["video_type"] == "short"),
        )
        updated = update_history_item(
            video_id,
            {
                "youtube_status": "uploaded",
                "youtube_video_id": up["video_id"],
                "youtube_url": up["url"],
                "youtube_privacy": up["privacy_status"],
            },
        )
        return {"ok": True, "upload": up, "record": updated}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


if __name__ == "__main__":
    uvicorn.run(
        "server:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips="*",
        reload=False,
    )
