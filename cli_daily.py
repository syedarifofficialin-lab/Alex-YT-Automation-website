"""Headless daily CLI runner for scheduled random-niche generation and YouTube upload."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from config_store import load_config, update_history_item
from pipeline import GenerationRequest, run_generation_pipeline
from youtube_uploader import get_channel_status, upload_video


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily AI Shorts/Video generator + YouTube uploader")
    parser.add_argument("--type", choices=["short", "long"], default=None, help="Override video type")
    parser.add_argument("--prompt", default="", help="Optional custom prompt (empty = random niche)")
    parser.add_argument("--niche", default="", help="Optional niche id (defaults to configured fixed niche)")
    parser.add_argument("--random", action="store_true", help="Pick a random niche instead of the fixed niche")
    parser.add_argument("--no-upload", action="store_true", help="Skip YouTube upload even if connected")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], default=None)
    args = parser.parse_args()

    cfg = load_config()
    video_type = args.type or cfg.get("default_format") or "short"
    privacy = args.privacy or cfg.get("youtube_privacy") or "private"

    niche_id = args.niche or ("" if args.random else str(cfg.get("default_niche") or "moral_fables"))
    req = GenerationRequest(
        prompt=args.prompt,
        video_type=video_type,
        short_seconds=int(cfg.get("default_short_seconds", 30)),
        num_parts=1,
        niche_id=niche_id,
        random_niche=bool(args.random),
        voice=cfg.get("voice", "en-US-AndrewNeural"),
    )

    records = run_generation_pipeline(req, progress_cb=lambda p, m: print(f"[{p}%] {m}", flush=True))
    yt_status = get_channel_status()

    summary: list[dict[str, object]] = []
    for rec in records:
        upload_info: dict[str, object] = {"status": "skipped"}
        if not args.no_upload and cfg.get("auto_upload_youtube", True):
            if yt_status.get("connected"):
                try:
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
                    upload_info = {"status": "uploaded", **up}
                except Exception as exc:  # noqa: BLE001
                    update_history_item(rec["id"], {"youtube_status": f"upload_error: {exc}"})
                    upload_info = {"status": "error", "error": str(exc)}
            else:
                update_history_item(rec["id"], {"youtube_status": "pending_youtube_auth"})
                upload_info = {
                    "status": "pending_youtube_auth",
                    "detail": yt_status.get("error") or "Connect your YouTube channel in Studio UI or via youtube_uploader.py --auth",
                }

        summary.append(
            {
                "id": rec["id"],
                "niche": rec["niche"],
                "title": rec["title"],
                "script_source": rec["script_source"],
                "duration_seconds": rec["duration_seconds"],
                "file_path": rec["file_path"],
                "youtube": upload_info,
            }
        )

    print("\n=== DAILY AUTOMATION SUMMARY ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
