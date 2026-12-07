"""AI prompt, script, TTS voiceover, visual frame, and MP4 rendering pipeline."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import imageio_ffmpeg
import requests
from moviepy import AudioFileClip
from PIL import Image, ImageDraw, ImageFont

from config_store import OUTPUTS_DIR, TMP_DIR, ensure_dirs, load_config, load_history, save_history_item

NICHES: list[dict[str, Any]] = [
    {
        "id": "moral_fables",
        "name": "Moral Fables & Bedtime Fairy Tales",
        "palette": ("#100c29", "#2a1b54", "#ffd166"),
        "prompts": [
            "The Greedy Puppy and His Reflection: Barnaby the golden puppy trots with a giant bone, sees his reflection in a stream, barks for the bigger bone, and learns when we get too greedy we lose what we already have",
            "The Golden Lantern of Whispering Woods: a gentle bedtime fairy tale about a small firefly who learns that sharing light makes the whole forest brighter",
            "The Little Fox and the Glass Bridge: a calming moral fable about patience and keeping promises even when nobody is watching",
            "The Clockmaker's Quiet Gift: a cozy bedtime story about an old clockmaker who traded riches for moments of kindness",
            "The Silver Acorn: a peaceful woodland fairy tale about a squirrel who learns gratitude before winter arrives",
            "The Starry River Boat: a soothing bedtime moral story about two siblings who discover why listening is stronger than shouting",
            "The Boy Who Caught a Cloud: a magical bedtime fable about humility, wonder, and returning what you borrow from nature",
        ],
    },
    {
        "id": "space_cosmos",
        "name": "Space & Cosmos",
        "palette": ("#090d24", "#1b1464", "#00d4ff"),
        "prompts": [
            "3 mind-blowing facts about black holes and time dilation that sound like sci-fi",
            "What would actually happen in the first 60 seconds if Earth lost gravity",
            "The strangest planet ever discovered where it rains molten glass sideways",
        ],
    },
    {
        "id": "psychology_mind",
        "name": "Psychology & Human Mind",
        "palette": ("#150a24", "#3b1254", "#ff6ec7"),
        "prompts": [
            "3 subtle psychology tricks that immediately make people trust and listen to you",
            "Why your brain remembers embarrassing moments at 2 AM and how to stop it",
            "The spotlight effect: why nobody is judging you as much as you think",
        ],
    },
    {
        "id": "stoic_motivation",
        "name": "Daily Stoic & Discipline",
        "palette": ("#121212", "#2b2118", "#f5a623"),
        "prompts": [
            "A 30-second Stoic mindset shift to stay calm when everything goes wrong",
            "Why small invisible habits beat bursts of motivation every single year",
            "Marcus Aurelius's morning rule that changes how you handle difficult people",
        ],
    },
    {
        "id": "ai_future_tech",
        "name": "AI & Future Tech",
        "palette": ("#06141f", "#0a3654", "#2ee59d"),
        "prompts": [
            "How AI agents are quietly automating entire workflows while you sleep",
            "3 futuristic technologies already working in labs right now",
            "Why chips are hitting atomic limits and what comes after silicon",
        ],
    },
    {
        "id": "hidden_history",
        "name": "Hidden History Mysteries",
        "palette": ("#1a0f0a", "#4a2511", "#ffd166"),
        "prompts": [
            "The ancient Roman concrete recipe scientists only recently decoded",
            "A forgotten historical coincidence so strange it feels scripted",
            "The library mystery that vanished centuries ago and what survived",
        ],
    },
    {
        "id": "moral_parable",
        "name": "Moral Stories & Parables",
        "palette": ("#0d1b1e", "#1b4332", "#74c69d"),
        "prompts": [
            "A short story about a carpenter's final house that teaches an unforgettable lesson",
            "The two wolves parable told in 4 punchy modern scenes",
            "Why the wisest merchant gave away his most valuable compass",
        ],
    },
]

VOICES = [
    "en-US-AndrewNeural",
    "en-US-AriaNeural",
    "en-US-GuyNeural",
    "en-GB-RyanNeural",
    "en-IN-PrabhatNeural",
]


@dataclass
class GenerationRequest:
    prompt: str = ""
    video_type: str = "short"  # "short" or "long"
    short_seconds: int = 30
    num_parts: int = 1  # 0 = auto
    niche_id: str = ""
    random_niche: bool = False
    gemini_api_key: str = ""
    voice: str = "en-US-AndrewNeural"


def pick_random_niche(exclude_recent: int = 3) -> dict[str, Any]:
    """Select a random niche, avoiding recently used ones when possible."""
    recent = [
        item.get("niche_id")
        for item in load_history()[:exclude_recent]
        if item.get("niche_id")
    ]
    candidates = [n for n in NICHES if n["id"] not in recent] or NICHES
    return random.choice(candidates)


def _find_niche(niche_id: str) -> dict[str, Any]:
    for n in NICHES:
        if n["id"] == niche_id:
            return n
    return NICHES[0]


def _extract_json_block(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if brace:
            cleaned = brace.group(0)
    return json.loads(cleaned)


def _call_gemini_script(
    prompt: str,
    niche_name: str,
    video_type: str,
    short_seconds: int,
    num_parts: int,
    api_key: str,
) -> dict[str, Any]:
    """Call Gemini REST API to generate structured video script & scene breakdown."""
    is_short = video_type == "short"
    target_parts = num_parts if (is_short and num_parts > 0) else 1
    scene_count = 4 if is_short else 6
    duration_desc = f"{short_seconds} seconds per short" if is_short else "60-90 seconds total"

    story_style = "bedtime fairy tale / moral fable" if ("fable" in niche_name.lower() or "moral" in niche_name.lower()) else "video plan"
    instruction = f"""You are a master storyteller and YouTube scriptwriter for the '{niche_name}' niche.
Create a captivating, warm, ready-to-narrate {story_style} for this prompt:
\"\"\"{prompt}\"\"\"

Format: {"YouTube Shorts (vertical 9:16)" if is_short else "YouTube Long Video (horizontal 16:9)"}
Number of parts: {target_parts}
Target length: {duration_desc}
Scenes per part: {scene_count}

Return ONLY valid JSON matching this exact schema (no markdown commentary):
{{
  "niche": "{niche_name}",
  "parts": [
    {{
      "title": "Catchy YouTube title under 75 chars",
      "description": "2-sentence YouTube description with relevant hashtags",
      "tags": ["tag1", "tag2", "tag3", "tag4", "tag5"],
      "scenes": [
        {{
          "headline": "Short 3-6 word on-screen hook",
          "narration": "Crisp spoken voiceover sentence(s), natural speech, 12-24 words."
        }}
      ]
    }}
  ]
}}"""

    last_err: Exception | None = None
    for model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        try:
            resp = requests.post(
                url,
                json={
                    "contents": [{"parts": [{"text": instruction}]}],
                    "generationConfig": {"temperature": 0.8},
                },
                timeout=35,
            )
            resp.raise_for_status()
            data = resp.json()
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = _extract_json_block(raw_text)
            if isinstance(parsed.get("parts"), list) and parsed["parts"]:
                return parsed
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(f"Gemini script generation failed: {last_err}")


def _fallback_script(
    prompt: str,
    niche: dict[str, Any],
    video_type: str,
    short_seconds: int,
    num_parts: int,
) -> dict[str, Any]:
    """Generate a structured multi-scene script locally when no Gemini key is set."""
    is_short = video_type == "short"
    clean_prompt = " ".join(prompt.strip().split())
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_prompt) if s.strip()]
    if len(sentences) <= 1:
        words = clean_prompt.split()
        if len(words) > 20:
            step = max(12, math.ceil(len(words) / (num_parts or 2)))
            sentences = [" ".join(words[i : i + step]) for i in range(0, len(words), step)]
        else:
            sentences = [clean_prompt]

    target_parts = num_parts if (is_short and num_parts > 0) else (min(len(sentences), 3) if is_short and len(sentences) > 2 else 1)
    chunk_size = max(1, math.ceil(len(sentences) / target_parts))
    parts_out: list[dict[str, Any]] = []

    for p_idx in range(target_parts):
        chunk = " ".join(sentences[p_idx * chunk_size : (p_idx + 1) * chunk_size]) or clean_prompt
        short_hook = chunk.split(":")[0][:55].rstrip(".,!? ")
        part_suffix = f" (Part {p_idx + 1})" if target_parts > 1 else ""
        title = f"{short_hook}{part_suffix}"[:75]
        if niche["id"] in ("moral_fables", "moral_parable"):
            scenes = [
                {
                    "headline": "Once Upon a Starry Night",
                    "narration": f"Close your eyes and listen closely to the tale of {short_hook.lower()}.",
                },
                {
                    "headline": "The Journey Begins",
                    "narration": chunk if len(chunk.split()) <= 28 else " ".join(chunk.split()[:26]) + ".",
                },
                {
                    "headline": "The Gentle Turning Point",
                    "narration": "When the hardest moment arrived, a quiet act of kindness changed everything under the moonlight.",
                },
                {
                    "headline": "Tonight's Moral",
                    "narration": "True magic lives in patience, honesty, and a gentle heart. Goodnight, and follow for tomorrow's bedtime fable.",
                },
            ]
        else:
            scenes = [
                {
                    "headline": f"{niche['name']} Hook",
                    "narration": f"Stop scrolling for a second. Here is something wild about {short_hook.lower()}.",
                },
                {
                    "headline": "The Core Idea",
                    "narration": chunk if len(chunk.split()) <= 28 else " ".join(chunk.split()[:26]) + ".",
                },
                {
                    "headline": "Why It Matters",
                    "narration": f"Once you understand this pattern in {niche['name'].lower()}, you start seeing it everywhere in daily life.",
                },
                {
                    "headline": "Your Takeaway",
                    "narration": "Save this video for later and subscribe for tomorrow's new episode.",
                },
            ]
        if not is_short:
            scenes.insert(
                2,
                {
                    "headline": "Deeper Breakdown",
                    "narration": "Most people overlook the hidden detail behind how this works, which is exactly why it makes such a difference.",
                },
            )
        parts_out.append(
            {
                "title": title,
                "description": f"{clean_prompt}\n\nGenerated with Alex Automations | Niche: {niche['name']}"
                + (" #Shorts" if is_short else ""),
                "tags": [
                    niche["name"].split("&")[0].strip().lower(),
                    "ai shorts" if is_short else "ai video",
                    "facts",
                    "story",
                    "alex automations",
                ],
                "scenes": scenes,
            }
        )

    return {"niche": niche["name"], "parts": parts_out, "source": "local_template"}


def _run_async(coro: Any) -> Any:
    """Execute an async coroutine safely whether or not an event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _synthesize_tts(text: str, voice: str, mp3_path: Path) -> Path:
    """Synthesize spoken narration: edge-tts (6s timeout) -> Windows SAPI -> silent WAV."""
    import edge_tts

    async def _do() -> None:
        comm = edge_tts.Communicate(text, voice)
        await asyncio.wait_for(comm.save(str(mp3_path)), timeout=6.0)

    try:
        _run_async(_do())
        if mp3_path.exists() and mp3_path.stat().st_size > 500:
            return mp3_path
    except Exception:  # noqa: BLE001
        if mp3_path.exists():
            try:
                mp3_path.unlink()
            except OSError:
                pass

    # Local Windows System.Speech spoken voiceover fallback (fast, 100% offline)
    wav_path = mp3_path.with_suffix(".wav")
    try:
        text_b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$t = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($env:ALEX_TTS_B64)); "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 1; "
            "$s.SetOutputToWaveFile($env:ALEX_TTS_OUT); "
            "$s.Speak($t); "
            "$s.Dispose()"
        )
        env = dict(os.environ, ALEX_TTS_B64=text_b64, ALEX_TTS_OUT=str(wav_path))
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            env=env,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        if wav_path.exists() and wav_path.stat().st_size > 1000:
            return wav_path
    except Exception:  # noqa: BLE001
        pass

    # Final safety fallback: silent WAV matching reading duration
    words = max(1, len(text.split()))
    seconds = max(2.5, min(9.0, words / 2.4))
    sample_rate = 22050
    n_frames = int(seconds * sample_rate)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 0) * n_frames)
    return wav_path


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: Any, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _hex_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _render_scene_frame(
    out_path: Path,
    width: int,
    height: int,
    niche_name: str,
    palette: tuple[str, str, str],
    headline: str,
    narration: str,
    scene_index: int,
    total_scenes: int,
    part_title: str,
) -> Path:
    """Render a high-contrast branded scene image using Pillow."""
    c1 = _hex_rgb(palette[0])
    c2 = _hex_rgb(palette[1])
    accent = _hex_rgb(palette[2])

    img = Image.new("RGB", (width, height), c1)
    draw = ImageDraw.Draw(img, "RGBA")

    # Vertical gradient
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(c1[0] * (1 - t) + c2[0] * t)
        g = int(c1[1] * (1 - t) + c2[1] * t)
        b = int(c1[2] * (1 - t) + c2[2] * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b, 255))

    # Decorative translucent glow shapes
    draw.ellipse(
        (-int(width * 0.25), -int(height * 0.12), int(width * 0.85), int(height * 0.45)),
        fill=(accent[0], accent[1], accent[2], 32),
    )
    draw.ellipse(
        (int(width * 0.25), int(height * 0.55), int(width * 1.2), int(height * 1.15)),
        fill=(accent[0], accent[1], accent[2], 26),
    )

    is_vertical = height > width
    pad = int(width * 0.08)
    badge_font = _load_font(26 if is_vertical else 22, bold=True)
    head_font = _load_font(52 if is_vertical else 48, bold=True)
    body_font = _load_font(36 if is_vertical else 32, bold=False)
    foot_font = _load_font(22 if is_vertical else 20, bold=False)

    # Top niche pill + scene counter
    pill_y = int(height * 0.08)
    pill_text = f"⚡ {niche_name.upper()}  •  {scene_index + 1}/{total_scenes}"
    tb = draw.textbbox((0, 0), pill_text, font=badge_font)
    pw = (tb[2] - tb[0]) + 44
    ph = (tb[3] - tb[1]) + 24
    draw.rounded_rectangle(
        (pad, pill_y, pad + pw, pill_y + ph),
        radius=ph // 2,
        fill=(255, 255, 255, 26),
        outline=(accent[0], accent[1], accent[2], 180),
        width=2,
    )
    draw.text((pad + 22, pill_y + 10), pill_text, font=badge_font, fill=(255, 255, 255, 240))

    # Center card
    card_top = int(height * (0.24 if is_vertical else 0.23))
    card_bottom = int(height * (0.78 if is_vertical else 0.80))
    draw.rounded_rectangle(
        (pad, card_top, width - pad, card_bottom),
        radius=28,
        fill=(10, 12, 24, 175),
        outline=(accent[0], accent[1], accent[2], 140),
        width=2,
    )

    inner_w = width - 2 * pad - 64
    y_cursor = card_top + 42

    # Headline
    for line in _wrap_text(draw, headline, head_font, inner_w):
        draw.text((pad + 32, y_cursor), line, font=head_font, fill=(accent[0], accent[1], accent[2], 255))
        y_cursor += 64 if is_vertical else 58

    # Accent divider
    y_cursor += 12
    draw.rounded_rectangle((pad + 32, y_cursor, pad + 160, y_cursor + 6), radius=3, fill=(accent[0], accent[1], accent[2], 230))
    y_cursor += 34

    # Narration caption
    for line in _wrap_text(draw, narration, body_font, inner_w):
        if y_cursor > card_bottom - 55:
            break
        draw.text((pad + 32, y_cursor), line, font=body_font, fill=(244, 246, 255, 255))
        y_cursor += 50 if is_vertical else 44

    # Progress bar & footer
    bar_y = int(height * 0.87)
    bar_w = width - 2 * pad
    draw.rounded_rectangle((pad, bar_y, pad + bar_w, bar_y + 10), radius=5, fill=(255, 255, 255, 40))
    prog = int(bar_w * ((scene_index + 1) / max(1, total_scenes)))
    draw.rounded_rectangle((pad, bar_y, pad + prog, bar_y + 10), radius=5, fill=(accent[0], accent[1], accent[2], 240))

    draw.text(
        (pad, bar_y + 24),
        f"{part_title[:48]}  •  Alex Automations",
        font=foot_font,
        fill=(210, 215, 240, 200),
    )

    img.save(out_path, format="PNG")
    return out_path


def _audio_duration(audio_path: Path) -> float:
    if audio_path.suffix.lower() == ".wav":
        with wave.open(str(audio_path), "rb") as wf:
            return wf.getnframes() / max(1, wf.getframerate())
    clip = AudioFileClip(str(audio_path))
    try:
        return float(clip.duration or 3.0)
    finally:
        clip.close()


def _assemble_mp4(
    scenes: list[dict[str, Any]],
    out_mp4: Path,
    width: int,
    height: int,
    niche: dict[str, Any],
    part_title: str,
    voice: str,
    job_dir: Path,
) -> float:
    """Synthesize voiceovers, render scene frames, and export an H.264/AAC MP4 via FFmpeg."""
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    scene_mp4s: list[Path] = []
    total_scenes = len(scenes)
    total_duration = 0.0

    for idx, scene in enumerate(scenes):
        narration = str(scene.get("narration") or "").strip()
        headline = str(scene.get("headline") or f"Scene {idx + 1}").strip()
        if not narration:
            continue

        audio_path = _synthesize_tts(narration, voice, job_dir / f"scene_{idx}.mp3")
        dur = max(2.2, _audio_duration(audio_path) + 0.35)
        total_duration += dur

        frame_path = _render_scene_frame(
            out_path=job_dir / f"scene_{idx}.png",
            width=width,
            height=height,
            niche_name=niche["name"],
            palette=tuple(niche["palette"]),
            headline=headline,
            narration=narration,
            scene_index=idx,
            total_scenes=total_scenes,
            part_title=part_title,
        )

        seg_mp4 = job_dir / f"scene_{idx}.mp4"
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loop",
                "1",
                "-i",
                str(frame_path),
                "-i",
                str(audio_path),
                "-t",
                f"{dur:.2f}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "stillimage",
                "-r",
                "24",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-b:a",
                "128k",
                str(seg_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
        scene_mp4s.append(seg_mp4)

    if not scene_mp4s:
        raise RuntimeError("No valid scenes to render.")

    concat_list = job_dir / "concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{p.as_posix()}'" for p in scene_mp4s),
        encoding="utf-8",
    )
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
    )
    return round(total_duration, 2)


def run_generation_pipeline(
    req: GenerationRequest,
    progress_cb: Callable[[int, str], None] | None = None,
) -> list[dict[str, Any]]:
    """Run the full AI prompt -> script -> TTS -> MP4 generation pipeline."""
    ensure_dirs()
    cfg = load_config()
    api_key = (req.gemini_api_key or cfg.get("gemini_api_key") or "").strip()
    voice = req.voice or cfg.get("voice") or "en-US-AndrewNeural"

    if req.random_niche:
        niche = pick_random_niche()
        prompt = req.prompt.strip() or random.choice(niche["prompts"])
    else:
        target_niche_id = req.niche_id or str(cfg.get("default_niche") or "")
        niche = _find_niche(target_niche_id) if target_niche_id else pick_random_niche()
        if req.prompt.strip():
            prompt = req.prompt.strip()
        else:
            recent_prompts = {item.get("prompt") for item in load_history()[:4]}
            choices = [p for p in niche["prompts"] if p not in recent_prompts] or niche["prompts"]
            prompt = random.choice(choices)

    if progress_cb:
        progress_cb(10, f"Planning script for niche: {niche['name']}...")

    script_source = "gemini"
    if api_key:
        try:
            plan = _call_gemini_script(
                prompt=prompt,
                niche_name=niche["name"],
                video_type=req.video_type,
                short_seconds=req.short_seconds,
                num_parts=req.num_parts,
                api_key=api_key,
            )
        except Exception as exc:  # noqa: BLE001
            script_source = f"local_fallback ({exc})"
            plan = _fallback_script(prompt, niche, req.video_type, req.short_seconds, req.num_parts)
    else:
        script_source = "local_template"
        plan = _fallback_script(prompt, niche, req.video_type, req.short_seconds, req.num_parts)

    parts = plan.get("parts") or []
    is_short = req.video_type == "short"
    width, height = (720, 1280) if is_short else (1280, 720)
    results: list[dict[str, Any]] = []

    for idx, part in enumerate(parts):
        pct = 25 + int(65 * (idx / max(1, len(parts))))
        if progress_cb:
            progress_cb(pct, f"Rendering {idx + 1}/{len(parts)}: {part.get('title', 'Video')}...")

        if niche["id"] == "moral_fables" and is_short:
            from animated_renderer import render_animated_fable_short

            record = render_animated_fable_short(
                title=part.get("title") or f"{niche['name']} Short",
                description=part.get("description") or prompt,
                prompt=prompt,
                scenes=part.get("scenes") or [],
                voice=voice,
                niche_id=niche["id"],
                niche_name=niche["name"],
            )
            record["script_source"] = f"{script_source}+animated_2d"
            (OUTPUTS_DIR / f"{record['id']}.json").write_text(
                json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            save_history_item(record)
            results.append(record)
            continue

        video_id = f"{'short' if is_short else 'long'}-{int(time.time())}-{uuid.uuid4().hex[:6]}"
        job_dir = TMP_DIR / video_id
        job_dir.mkdir(parents=True, exist_ok=True)
        out_mp4 = OUTPUTS_DIR / f"{video_id}.mp4"
        out_meta = OUTPUTS_DIR / f"{video_id}.json"

        try:
            duration_sec = _assemble_mp4(
                scenes=part.get("scenes") or [],
                out_mp4=out_mp4,
                width=width,
                height=height,
                niche=niche,
                part_title=part.get("title") or "Alex Automations",
                voice=voice,
                job_dir=job_dir,
            )
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

        record: dict[str, Any] = {
            "id": video_id,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "video_type": req.video_type,
            "niche_id": niche["id"],
            "niche": niche["name"],
            "prompt": prompt,
            "title": part.get("title") or f"{niche['name']} Video",
            "description": part.get("description") or prompt,
            "tags": part.get("tags") or [niche["name"], "Shorts" if is_short else "Video"],
            "scenes": part.get("scenes") or [],
            "script_source": script_source,
            "voice": voice,
            "duration_seconds": duration_sec,
            "resolution": f"{width}x{height}",
            "file_name": out_mp4.name,
            "file_path": str(out_mp4),
            "video_url": f"/outputs/{out_mp4.name}",
            "youtube_status": "not_uploaded",
            "youtube_video_id": None,
            "youtube_url": None,
        }
        out_meta.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        save_history_item(record)
        results.append(record)

    if progress_cb:
        progress_cb(100, "Done!")
    return results
