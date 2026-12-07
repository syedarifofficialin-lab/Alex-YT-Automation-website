"""Custom 35s storyboard video renderer with Ken Burns motion, voiceover, and gentle music/SFX."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import time
import uuid
import wave
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageOps

from config_store import OUTPUTS_DIR, TMP_DIR, ensure_dirs, save_history_item
from pipeline import _audio_duration, _synthesize_tts


def _synth_music_and_sfx(scene_durations: list[float], out_wav: Path, sample_rate: int = 22050) -> Path:
    """Synthesize playful pizzicato -> comical boing/splash -> gentle bedtime music-box lullaby."""
    total_sec = sum(scene_durations)
    n_total = int(total_sec * sample_rate)
    t_all = np.arange(n_total, dtype=np.float32) / sample_rate
    mix = np.zeros(n_total, dtype=np.float32)

    # Note frequencies (C major / warm lullaby palette)
    pizz_notes = [523.25, 659.25, 783.99, 659.25, 587.33, 659.25, 880.00, 783.99]
    lullaby_notes = [523.25, 440.00, 392.00, 329.63, 349.23, 392.00, 261.63]

    s1_end = scene_durations[0] + scene_durations[1] + scene_durations[2]
    s4_start = s1_end
    s4_end = s4_start + scene_durations[3]

    # Playful pizzicato plucks during scenes 1-3
    step = 0.45
    idx = 0
    cur = 0.15
    while cur < s1_end - 0.3:
        freq = pizz_notes[idx % len(pizz_notes)]
        dur = 0.35
        i0 = int(cur * sample_rate)
        i1 = min(n_total, i0 + int(dur * sample_rate))
        lt = np.arange(i1 - i0, dtype=np.float32) / sample_rate
        env = np.exp(-lt * 11.0) * np.minimum(1.0, lt / 0.008)
        tone = 0.22 * env * (np.sin(2 * np.pi * freq * lt) + 0.35 * np.sin(4 * np.pi * freq * lt))
        mix[i0:i1] += tone
        cur += step
        idx += 1

    # Comical "boing" gasp near start of scene 3 (surprise) and scene 4 (splash!)
    boing_t = scene_durations[0] + scene_durations[1] + 0.8
    if boing_t + 0.45 < total_sec:
        i0 = int(boing_t * sample_rate)
        i1 = min(n_total, i0 + int(0.42 * sample_rate))
        lt = np.arange(i1 - i0, dtype=np.float32) / sample_rate
        freq_sweep = 260.0 + 340.0 * np.sin(np.pi * lt / 0.42)
        phase = 2 * np.pi * np.cumsum(freq_sweep) / sample_rate
        env = np.exp(-lt * 5.0) * np.minimum(1.0, lt / 0.01)
        mix[i0:i1] += 0.35 * env * np.sin(phase)

    # Big cartoon water splash in scene 4
    splash_t = s4_start + 2.6
    if splash_t + 1.2 < s4_end + 1.0:
        i0 = int(splash_t * sample_rate)
        i1 = min(n_total, i0 + int(1.15 * sample_rate))
        lt = np.arange(i1 - i0, dtype=np.float32) / sample_rate
        rng = np.random.default_rng(42)
        noise = rng.normal(0.0, 1.0, size=i1 - i0).astype(np.float32)
        # Smooth low-pass feel via moving average
        kernel = np.ones(9, dtype=np.float32) / 9.0
        noise = np.convolve(noise, kernel, mode="same")
        env = np.exp(-lt * 3.8) * np.minimum(1.0, lt / 0.03)
        thump = 0.4 * np.exp(-lt * 9.0) * np.sin(2 * np.pi * (140.0 * np.exp(-lt * 2.5)) * lt)
        mix[i0:i1] += 0.45 * env * noise + thump

    # Gentle music-box lullaby in scene 5 (bedtime ending)
    cur = s4_end + 0.1
    l_idx = 0
    while cur < total_sec - 0.3:
        freq = lullaby_notes[l_idx % len(lullaby_notes)]
        dur = 0.72
        i0 = int(cur * sample_rate)
        i1 = min(n_total, i0 + int(dur * sample_rate))
        lt = np.arange(i1 - i0, dtype=np.float32) / sample_rate
        env = np.exp(-lt * 4.5) * np.minimum(1.0, lt / 0.015)
        chime = 0.25 * env * (np.sin(2 * np.pi * freq * lt) + 0.25 * np.sin(6 * np.pi * freq * lt))
        mix[i0:i1] += chime
        cur += 0.65
        l_idx += 1

    # Soft fade in/out
    fade_in = np.minimum(1.0, t_all / 0.5)
    fade_out = np.minimum(1.0, np.maximum(0.0, (total_sec - t_all) / 1.0))
    mix = np.clip(mix * fade_in * fade_out * 0.55, -0.9, 0.9)

    pcm = (mix * 32767.0).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return out_wav


def _prepare_vertical_frame(src_path: Path, dst_path: Path, width: int = 1080, height: int = 1920) -> Path:
    """Fit/crop image cleanly to exact 9:16 1080x1920 RGB PNG."""
    with Image.open(src_path) as im:
        im_rgb = im.convert("RGB")
        fitted = ImageOps.fit(im_rgb, (width, height), method=Image.Resampling.LANCZOS)
        fitted.save(dst_path, format="PNG")
    return dst_path


def render_custom_short(
    title: str,
    description: str,
    prompt: str,
    scenes: list[dict[str, Any]],
    voice: str = "en-US-AndrewNeural",
    niche_id: str = "moral_fables",
    niche_name: str = "Moral Fables & Bedtime Fairy Tales",
) -> dict[str, Any]:
    """Render an animated 9:16 MP4 from custom scene images, narration, and music."""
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

        for idx, sc in enumerate(scenes):
            img_src = Path(sc["image_path"])
            frame_png = _prepare_vertical_frame(img_src, job_dir / f"frame_{idx}.png", 1080, 1920)
            narration = sc["narration"]
            target_sec = float(sc["duration"])

            tts_path = _synthesize_tts(narration, voice, job_dir / f"tts_{idx}.mp3")
            tts_dur = _audio_duration(tts_path)
            seg_dur = max(target_sec, tts_dur + 0.45)
            actual_durations.append(seg_dur)
            voice_wavs.append((cursor_sec + 0.15, tts_path))
            cursor_sec += seg_dur

            # Smooth Ken Burns motion per scene (zoom in, pan, zoom out)
            frames = max(30, int(round(seg_dur * 30)))
            motion = sc.get("motion", "zoom_in")
            if motion == "zoom_out":
                z_expr = f"max(1.0,1.12-0.12*on/{frames})"
                x_expr = "iw/2-(iw/zoom/2)"
                y_expr = "ih/2-(ih/zoom/2)"
            elif motion == "pan_right":
                z_expr = "1.10"
                x_expr = f"(iw-iw/zoom)*on/{frames}"
                y_expr = "ih/2-(ih/zoom/2)"
            elif motion == "push_in":
                z_expr = f"min(1.18,1.0+0.18*on/{frames})"
                x_expr = "iw/2-(iw/zoom/2)"
                y_expr = "ih/2-(ih/zoom/2)"
            else:
                z_expr = f"min(1.12,1.0+0.12*on/{frames})"
                x_expr = "iw/2-(iw/zoom/2)"
                y_expr = "ih/2-(ih/zoom/2)"

            seg_video = job_dir / f"seg_{idx}.mp4"
            vf = (
                f"scale=1080:1920,"
                f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s=1080x1920:fps=30,"
                f"fade=t=in:st=0:d=0.35,fade=t=out:st={max(0.4, seg_dur - 0.35):.2f}:d=0.35"
            )
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-loop",
                    "1",
                    "-i",
                    str(frame_png),
                    "-t",
                    f"{seg_dur:.2f}",
                    "-vf",
                    vf,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "fast",
                    "-pix_fmt",
                    "yuv420p",
                    "-r",
                    "30",
                    str(seg_video),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
            )
            scene_mp4s.append(seg_video)

        concat_txt = job_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in scene_mp4s), encoding="utf-8")
        silent_video = job_dir / "video_only.mp4"
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_txt),
                "-c",
                "copy",
                str(silent_video),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90,
        )

        # Synthesize gentle background music + SFX track
        music_wav = _synth_music_and_sfx(actual_durations, job_dir / "music.wav")

        # Build FFmpeg amix filter for music + timed voiceovers
        inputs = ["-i", str(silent_video), "-i", str(music_wav)]
        filter_parts = ["[1:a]volume=0.32[bg]"]
        mix_labels = ["[bg]"]
        for i, (offset_sec, vpath) in enumerate(voice_wavs):
            inputs.extend(["-i", str(vpath)])
            delay_ms = int(offset_sec * 1000)
            in_idx = i + 2
            filter_parts.append(f"[{in_idx}:a]adelay={delay_ms}|{delay_ms},volume=1.35[v{i}]")
            mix_labels.append(f"[v{i}]")

        n_mix = len(mix_labels)
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={n_mix}:duration=first:normalize=0[aout]"
        )
        filter_complex = ";".join(filter_parts)

        subprocess.run(
            [
                ffmpeg,
                "-y",
                *inputs,
                "-filter_complex",
                filter_complex,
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
            "tags": [
                "Moral Fables",
                "Bedtime Fairy Tales",
                "Kids Bedtime Story",
                "The Greedy Puppy",
                "Shorts",
            ],
            "scenes": [
                {"headline": sc.get("headline", f"Scene {i+1}"), "narration": sc["narration"]}
                for i, sc in enumerate(scenes)
            ],
            "script_source": "custom_prompt_storyboard",
            "voice": voice,
            "duration_seconds": round(sum(actual_durations), 2),
            "resolution": "1080x1920",
            "file_name": out_mp4.name,
            "file_path": str(out_mp4),
            "video_url": f"/outputs/{out_mp4.name}",
            "youtube_status": "not_uploaded",
            "youtube_video_id": None,
            "youtube_url": None,
        }
        out_meta.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        save_history_item(record)
        return record
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)
