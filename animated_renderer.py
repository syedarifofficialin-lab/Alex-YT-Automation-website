"""Frame-by-frame animated 9:16 cartoon fable & particle FX video renderer (30fps)."""

from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from config_store import OUTPUTS_DIR, TMP_DIR, ensure_dirs
from pipeline import _audio_duration, _load_font, _synthesize_tts, _wrap_text
from render_storyboard import _synth_music_and_sfx


def _draw_puppy(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float,
    t: float,
    has_bone: bool = True,
    mouth_open: bool = False,
    drooping_ears: bool = False,
    wide_eyes: bool = False,
    facing: int = 1,
) -> None:
    """Draw animated chubby golden puppy with red bandana, wagging tail, blinking eyes."""
    s = scale
    bob = math.sin(t * 7.0) * 6.0 * s if not drooping_ears else math.sin(t * 2.0) * 2.0 * s
    cy += bob

    fur = (242, 190, 88, 255)
    fur_dark = (212, 152, 54, 255)
    belly = (255, 228, 165, 255)
    bandana = (224, 48, 56, 255)
    nose_c = (45, 30, 26, 255)

    # Wagging tail
    wag = math.sin(t * 12.0) * 0.45 if not drooping_ears else -0.25
    tx0, ty0 = cx - 58 * s * facing, cy + 12 * s
    tx1 = tx0 - math.cos(wag + 0.6) * 52 * s * facing
    ty1 = ty0 - math.sin(wag + 0.8) * 52 * s
    draw.line([(tx0, ty0), (tx1, ty1)], fill=fur_dark, width=max(4, int(18 * s)))
    draw.ellipse((tx1 - 10 * s, ty1 - 10 * s, tx1 + 10 * s, ty1 + 10 * s), fill=fur)

    # Chubby body
    draw.ellipse((cx - 68 * s, cy - 18 * s, cx + 68 * s, cy + 78 * s), fill=fur, outline=fur_dark, width=3)
    draw.ellipse((cx - 38 * s, cy + 6 * s, cx + 38 * s, cy + 72 * s), fill=belly)

    # Animated walking paws
    step_a = math.sin(t * 8.0) * 10 * s if not drooping_ears else 0
    step_b = -step_a
    draw.ellipse((cx - 46 * s, cy + 62 * s + step_a, cx - 14 * s, cy + 92 * s + step_a), fill=fur_dark)
    draw.ellipse((cx + 14 * s, cy + 62 * s + step_b, cx + 46 * s, cy + 92 * s + step_b), fill=fur_dark)

    # Tiny red bandana
    draw.polygon(
        [
            (cx - 44 * s, cy - 22 * s),
            (cx + 44 * s, cy - 22 * s),
            (cx + 4 * s * facing, cy + 16 * s),
        ],
        fill=bandana,
    )

    # Head
    hx, hy = cx + 8 * s * facing, cy - 68 * s
    draw.ellipse((hx - 58 * s, hy - 52 * s, hx + 58 * s, hy + 48 * s), fill=fur, outline=fur_dark, width=3)

    # Floppy ears
    ear_drop = 18 * s if drooping_ears else math.sin(t * 7.0) * 5 * s
    draw.ellipse((hx - 70 * s, hy - 22 * s + ear_drop, hx - 36 * s, hy + 40 * s + ear_drop), fill=fur_dark)
    draw.ellipse((hx + 36 * s, hy - 22 * s + ear_drop, hx + 70 * s, hy + 40 * s + ear_drop), fill=fur_dark)

    # Snout & nose
    draw.ellipse((hx - 24 * s, hy - 4 * s, hx + 24 * s, hy + 30 * s), fill=belly)
    draw.ellipse((hx - 10 * s, hy - 6 * s, hx + 10 * s, hy + 8 * s), fill=nose_c)

    # Expressive eyes (blink periodically unless wide_eyes)
    blink = (not wide_eyes) and ((t % 3.4) > 3.22)
    eye_r = (14 if wide_eyes else 11) * s
    for ex in (hx - 22 * s, hx + 22 * s):
        ey = hy - 20 * s
        if blink:
            draw.line([(ex - eye_r, ey), (ex + eye_r, ey)], fill=nose_c, width=max(2, int(4 * s)))
        else:
            draw.ellipse((ex - eye_r, ey - eye_r, ex + eye_r, ey + eye_r), fill=(255, 255, 255, 255))
            ir = eye_r * (0.62 if wide_eyes else 0.72)
            draw.ellipse((ex - ir, ey - ir, ex + ir, ey + ir), fill=(64, 38, 22, 255))
            draw.ellipse((ex - ir * 0.45, ey - ir * 0.55, ex - ir * 0.05, ey - ir * 0.15), fill=(255, 255, 255, 255))

    # Mouth & bone
    if mouth_open:
        draw.ellipse((hx - 14 * s, hy + 14 * s, hx + 14 * s, hy + 34 * s), fill=(185, 55, 65, 255))
    elif has_bone:
        bx, by = hx + 22 * s * facing, hy + 18 * s
        draw.rounded_rectangle((bx - 36 * s, by - 8 * s, bx + 36 * s, by + 8 * s), radius=int(6 * s), fill=(250, 246, 232, 255))
        for k in (-34 * s, 34 * s):
            draw.ellipse((bx + k - 11 * s, by - 14 * s, bx + k + 11 * s, by + 2 * s), fill=(250, 246, 232, 255))
            draw.ellipse((bx + k - 11 * s, by - 2 * s, bx + k + 11 * s, by + 14 * s), fill=(250, 246, 232, 255))


def _render_animated_fable_scene(
    scene_idx: int,
    total_scenes: int,
    headline: str,
    narration: str,
    duration: float,
    out_mp4: Path,
    width: int = 720,
    height: int = 1280,
    fps: int = 24,
) -> Path:
    """Pipe frame-by-frame animated cartoon scenes directly to FFmpeg stdin."""
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    n_frames = max(24, int(round(duration * fps)))
    is_twilight = scene_idx >= total_scenes - 1
    is_bridge = scene_idx >= 1

    # Pre-seed stars & fireflies deterministically
    rng = random.Random(100 + scene_idx)
    stars = [(rng.randint(20, width - 20), rng.randint(40, int(height * 0.45)), rng.uniform(0, 6.28)) for _ in range(36)]
    fireflies = [(rng.uniform(40, width - 40), rng.uniform(height * 0.35, height * 0.78), rng.uniform(0.5, 2.0), rng.uniform(0, 6.28)) for _ in range(16)]

    head_font = _load_font(42, bold=True)
    body_font = _load_font(30, bold=False)
    badge_font = _load_font(22, bold=True)

    # Pre-build static sky gradient once per scene for speed
    sky = Image.new("RGB", (width, height))
    sdraw = ImageDraw.Draw(sky)
    top_c = (14, 16, 48) if is_twilight else (255, 188, 102)
    bot_c = (48, 34, 92) if is_twilight else (255, 236, 179)
    for y in range(height):
        u = y / max(1, height - 1)
        r = int(top_c[0] * (1 - u) + bot_c[0] * u)
        g = int(top_c[1] * (1 - u) + bot_c[1] * u)
        b = int(top_c[2] * (1 - u) + bot_c[2] * u)
        sdraw.line([(0, y), (width, y)], fill=(r, g, b))

    proc = subprocess.Popen(
        [
            ffmpeg,
            "-y",
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(out_mp4),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    assert proc.stdin is not None
    try:
        for f_idx in range(n_frames):
            t = f_idx / fps
            prog = f_idx / max(1, n_frames - 1)
            frame = sky.copy()
            draw = ImageDraw.Draw(frame, "RGBA")

            # Twinkling stars in twilight or golden sun glow
            if is_twilight:
                for sx, sy, ph in stars:
                    alpha = int(120 + 130 * (0.5 + 0.5 * math.sin(t * 3.5 + ph)))
                    draw.ellipse((sx - 2, sy - 2, sx + 2, sy + 2), fill=(255, 248, 200, alpha))
                draw.ellipse((width - 170, 90, width - 70, 190), fill=(255, 240, 170, 230))
            else:
                draw.ellipse((width - 210, 70, width - 50, 230), fill=(255, 224, 110, 190))

            # Distant rolling green hills
            draw.ellipse((-120, int(height * 0.44), width + 120, int(height * 0.72)), fill=(56, 128, 78, 255) if not is_twilight else (26, 60, 56, 255))

            # Sparkling blue stream + animated water ripples
            water_top = int(height * 0.56)
            draw.rectangle((0, water_top, width, height), fill=(44, 138, 210, 255) if not is_twilight else (24, 68, 124, 255))
            for wy in range(water_top + 25, height - 180, 38):
                shift = math.sin(t * 2.5 + wy * 0.05) * 28
                draw.rounded_rectangle((110 + shift, wy, 290 + shift, wy + 7), radius=4, fill=(170, 230, 255, 110))
                draw.rounded_rectangle((420 - shift, wy + 16, 610 - shift, wy + 23), radius=4, fill=(170, 230, 255, 95))

            # Wooden bridge or cobblestone path
            if is_bridge:
                by = int(height * 0.53)
                draw.rectangle((0, by, width, by + 48), fill=(138, 86, 46, 255))
                draw.rectangle((0, by - 46, width, by - 36), fill=(116, 68, 34, 255))
                for px in range(40, width, 110):
                    draw.rectangle((px, by - 48, px + 14, by + 48), fill=(98, 56, 28, 255))
            else:
                py = int(height * 0.58)
                draw.rectangle((0, py, width, py + 110), fill=(176, 152, 122, 255))

            # Animated character action based on scene phase
            if scene_idx == 0:
                px = width * (0.2 + 0.6 * prog)
                py = height * 0.52
                _draw_puppy(draw, px, py, 1.35, t, has_bone=True)
            elif scene_idx == 1:
                px = width * (0.25 + 0.30 * prog)
                py = height * 0.45
                _draw_puppy(draw, px, py, 1.35, t, has_bone=True)
            elif scene_idx == 2:
                # Reflection in water + wide-eyed puppy above
                _draw_puppy(draw, width * 0.50, height * 0.72, 1.05, t + 0.4, has_bone=True, wide_eyes=True)
                draw.rectangle((0, int(height * 0.60), width, height), fill=(44, 138, 210, 105))
                _draw_puppy(draw, width * 0.50, height * 0.44, 1.55, t, has_bone=True, wide_eyes=True)
            elif scene_idx == 3 and total_scenes >= 4:
                # Bark + falling bone + cartoon splash
                _draw_puppy(draw, width * 0.50, height * 0.43, 1.45, t, has_bone=False, mouth_open=(prog < 0.45), wide_eyes=True)
                if prog < 0.65:
                    bone_y = height * (0.48 + 0.34 * (prog / 0.65))
                    bx = width * 0.53
                    draw.rounded_rectangle((bx - 28, bone_y - 7, bx + 28, bone_y + 7), radius=5, fill=(255, 250, 236, 255))
                else:
                    sp = (prog - 0.65) / 0.35
                    for ang in (-0.9, -0.45, 0.0, 0.45, 0.9):
                        dx = math.sin(ang) * 95 * sp
                        dy = -math.cos(ang) * 90 * sp + 50 * sp * sp
                        draw.ellipse((width * 0.53 + dx - 10, height * 0.72 + dy - 10, width * 0.53 + dx + 10, height * 0.72 + dy + 10), fill=(215, 245, 255, 220))
            else:
                # Bedtime ending: drooping ears sitting thoughtfully on bridge
                _draw_puppy(draw, width * 0.50, height * 0.46, 1.4, t, has_bone=False, drooping_ears=True)

            # Floating glowing fireflies / sparkles
            for fx, fy, spd, ph in fireflies:
                x_pos = fx + math.sin(t * spd + ph) * 18
                y_pos = fy + math.cos(t * spd * 0.8 + ph) * 12
                glow = int(120 + 130 * (0.5 + 0.5 * math.sin(t * 4.0 + ph)))
                draw.ellipse((x_pos - 5, y_pos - 5, x_pos + 5, y_pos + 5), fill=(255, 236, 130, glow))

            # Clean translucent bottom bedtime caption pill
            card_top = int(height * 0.79)
            draw.rounded_rectangle((36, card_top, width - 36, height - 48), radius=24, fill=(14, 14, 34, 200), outline=(255, 209, 102, 170), width=2)
            draw.text((60, card_top + 18), f"🌙 {headline}", font=badge_font, fill=(255, 209, 102, 255))
            cy_txt = card_top + 54
            for line in _wrap_text(draw, narration, body_font, width - 120)[:3]:
                draw.text((60, cy_txt), line, font=body_font, fill=(246, 248, 255, 255))
                cy_txt += 38

            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        ret = proc.wait(timeout=120)
        if ret != 0:
            raise RuntimeError(f"FFmpeg animated scene encode failed with code {ret}")
    return out_mp4


def render_animated_fable_short(
    title: str,
    description: str,
    prompt: str,
    scenes: list[dict[str, Any]],
    voice: str = "en-US-AndrewNeural",
    niche_id: str = "moral_fables",
    niche_name: str = "Moral Fables & Bedtime Fairy Tales",
) -> dict[str, Any]:
    """Render a 30fps animated cartoon fable MP4 with voiceover and lullaby SFX."""
    ensure_dirs()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    video_id = f"short-{int(time.time())}-{uuid.uuid4().hex[:6]}"
    job_dir = TMP_DIR / video_id
    job_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = OUTPUTS_DIR / f"{video_id}.mp4"
    out_meta = OUTPUTS_DIR / f"{video_id}.json"

    try:
        scene_mp4s: list[Path] = []
        voice_wavs: list[tuple[float, Path]] = []
        actual_durations: list[float] = []
        cursor_sec = 0.0
        total_scenes = len(scenes)

        for idx, sc in enumerate(scenes):
            narration = str(sc.get("narration") or "").strip()
            headline = str(sc.get("headline") or f"Scene {idx + 1}").strip()
            if not narration:
                continue

            tts_path = _synthesize_tts(narration, voice, job_dir / f"tts_{idx}.mp3")
            tts_dur = _audio_duration(tts_path)
            seg_dur = max(float(sc.get("duration") or 5.5), tts_dur + 0.45)
            actual_durations.append(seg_dur)
            voice_wavs.append((cursor_sec + 0.15, tts_path))
            cursor_sec += seg_dur

            seg_mp4 = _render_animated_fable_scene(
                scene_idx=idx,
                total_scenes=total_scenes,
                headline=headline,
                narration=narration,
                duration=seg_dur,
                out_mp4=job_dir / f"anim_{idx}.mp4",
            )
            scene_mp4s.append(seg_mp4)

        if not scene_mp4s:
            raise RuntimeError("No scenes to render.")

        concat_txt = job_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in scene_mp4s), encoding="utf-8")
        silent_video = job_dir / "video_only.mp4"
        subprocess.run(
            [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(silent_video)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90,
        )

        # Pad scene durations list to at least 4 entries for _synth_music_and_sfx
        padded_durs = actual_durations if len(actual_durations) >= 4 else (actual_durations + [2.0] * (4 - len(actual_durations)))
        music_wav = _synth_music_and_sfx(padded_durs, job_dir / "music.wav")

        inputs = ["-i", str(silent_video), "-i", str(music_wav)]
        filter_parts = ["[1:a]volume=0.32[bg]"]
        mix_labels = ["[bg]"]
        for i, (offset_sec, vpath) in enumerate(voice_wavs):
            inputs.extend(["-i", str(vpath)])
            delay_ms = int(offset_sec * 1000)
            in_idx = i + 2
            filter_parts.append(f"[{in_idx}:a]adelay={delay_ms}|{delay_ms},volume=1.35[v{i}]")
            mix_labels.append(f"[v{i}]")
        filter_parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[aout]")

        subprocess.run(
            [
                ffmpeg,
                "-y",
                *inputs,
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                "0:v",
                "-map",
                "[aout]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                "-shortest",
                str(out_mp4),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )

        record: dict[str, Any] = {
            "id": video_id,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "video_type": "short",
            "niche_id": niche_id,
            "niche": niche_name,
            "prompt": prompt,
            "title": title,
            "description": description,
            "tags": ["Moral Fables", "Bedtime Fairy Tales", "Animated Shorts", "Shorts"],
            "scenes": scenes,
            "script_source": "animated_2d_fable_engine",
            "voice": voice,
            "duration_seconds": round(sum(actual_durations), 2),
            "resolution": "720x1280",
            "file_name": out_mp4.name,
            "file_path": str(out_mp4),
            "video_url": f"/outputs/{out_mp4.name}",
            "youtube_status": "not_uploaded",
            "youtube_video_id": None,
            "youtube_url": None,
        }
        out_meta.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        return record
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)
