"""YouTube Data API v3 OAuth2 connection and video/Shorts uploader."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow, InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from config_store import CLIENT_SECRET_PATH, YOUTUBE_TOKEN_PATH, ensure_dirs

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def load_credentials() -> Credentials | None:
    """Load saved YouTube OAuth credentials and refresh if expired."""
    if not YOUTUBE_TOKEN_PATH.exists():
        return None
    try:
        creds = Credentials.from_authorized_user_file(str(YOUTUBE_TOKEN_PATH), SCOPES)
    except Exception:  # noqa: BLE001
        return None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            save_credentials(creds)
        except Exception:  # noqa: BLE001
            return None
    return creds if (creds and creds.valid) else None


def save_credentials(creds: Credentials) -> None:
    """Persist authorized OAuth credentials locally."""
    ensure_dirs()
    YOUTUBE_TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")


def disconnect_youtube() -> None:
    """Remove saved YouTube OAuth token."""
    if YOUTUBE_TOKEN_PATH.exists():
        YOUTUBE_TOKEN_PATH.unlink()


def get_channel_status() -> dict[str, Any]:
    """Return YouTube connection status and channel summary."""
    has_secret = CLIENT_SECRET_PATH.exists()
    creds = load_credentials()
    if not creds:
        return {
            "has_client_secret": has_secret,
            "connected": False,
            "channel_title": None,
            "channel_id": None,
            "subscribers": None,
            "error": None if has_secret else "Upload Google OAuth client_secret.json first.",
        }

    try:
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        resp = yt.channels().list(part="snippet,statistics", mine=True).execute()
        items = resp.get("items") or []
        if not items:
            return {
                "has_client_secret": has_secret,
                "connected": True,
                "channel_title": "Connected Account (No YouTube channel found)",
                "channel_id": None,
                "subscribers": "0",
                "error": "No YouTube channel exists on this Google account yet.",
            }
        ch = items[0]
        return {
            "has_client_secret": has_secret,
            "connected": True,
            "channel_title": ch["snippet"]["title"],
            "channel_id": ch["id"],
            "subscribers": ch.get("statistics", {}).get("subscriberCount", "0"),
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "has_client_secret": has_secret,
            "connected": False,
            "channel_title": None,
            "channel_id": None,
            "subscribers": None,
            "error": str(exc),
        }


def create_web_auth_url(redirect_uri: str) -> tuple[str, str]:
    """Generate Google OAuth2 authorization URL and state for web redirect flow."""
    if not CLIENT_SECRET_PATH.exists():
        raise FileNotFoundError("data/client_secret.json not found.")
    flow = Flow.from_client_secrets_file(
        str(CLIENT_SECRET_PATH),
        scopes=SCOPES,
        redirect_uri=redirect_uri,
    )
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    return auth_url, state


def complete_web_auth(redirect_uri: str, code: str) -> dict[str, Any]:
    """Exchange OAuth callback code for tokens and return updated channel status."""
    if not CLIENT_SECRET_PATH.exists():
        raise FileNotFoundError("data/client_secret.json not found.")
    flow = Flow.from_client_secrets_file(
        str(CLIENT_SECRET_PATH),
        scopes=SCOPES,
        redirect_uri=redirect_uri,
    )
    flow.fetch_token(code=code)
    save_credentials(flow.credentials)
    return get_channel_status()


def run_local_cli_auth() -> dict[str, Any]:
    """Run local browser OAuth flow via InstalledAppFlow (great for Desktop client secrets)."""
    if not CLIENT_SECRET_PATH.exists():
        raise FileNotFoundError(
            f"Missing {CLIENT_SECRET_PATH}. Download OAuth Client ID JSON from Google Cloud Console."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_PATH), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    save_credentials(creds)
    return get_channel_status()


def upload_video(
    video_path: Path | str,
    title: str,
    description: str,
    tags: list[str] | None = None,
    privacy_status: str = "private",
    is_short: bool = True,
    category_id: str = "22",
) -> dict[str, Any]:
    """Upload a rendered MP4 to the connected YouTube channel."""
    creds = load_credentials()
    if not creds:
        raise RuntimeError("YouTube channel is not connected. Complete OAuth setup first.")

    file_path = Path(video_path)
    if not file_path.exists():
        raise FileNotFoundError(f"Video file not found: {file_path}")

    desc = description.strip()
    if is_short and "#shorts" not in desc.lower():
        desc = f"{desc}\n\n#Shorts"

    privacy = privacy_status if privacy_status in {"private", "unlisted", "public"} else "private"
    body = {
        "snippet": {
            "title": title[:95],
            "description": desc[:4900],
            "tags": (tags or [])[:15],
            "categoryId": category_id,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    media = MediaFileUpload(str(file_path), mimetype="video/mp4", chunksize=4 * 1024 * 1024, resumable=True)
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        _, response = request.next_chunk()

    video_id = response["id"]
    watch_url = (
        f"https://www.youtube.com/shorts/{video_id}"
        if is_short
        else f"https://www.youtube.com/watch?v={video_id}"
    )
    return {
        "video_id": video_id,
        "url": watch_url,
        "privacy_status": privacy,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="YouTube OAuth & status helper")
    parser.add_argument("--auth", action="store_true", help="Run interactive OAuth login")
    parser.add_argument("--status", action="store_true", help="Print connection status")
    args = parser.parse_args()
    if args.auth:
        print(json.dumps(run_local_cli_auth(), indent=2))
    else:
        print(json.dumps(get_channel_status(), indent=2))
