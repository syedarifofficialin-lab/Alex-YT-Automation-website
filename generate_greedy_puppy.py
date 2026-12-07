"""Generate 'The Greedy Puppy and His Reflection' 35s 9:16 Short from storyboard scenes."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from config_store import DATA_DIR
from render_storyboard import render_custom_short

ASSETS_DIR = DATA_DIR / "assets" / "greedy_puppy"

SOURCE_IMAGES = [
    r"C:\Users\Lenovo\.gemini\antigravity\brain\a9af313c-dc25-4511-9905-6c6e32565a29\barnaby_scene1_hook_1796545292549.jpg",
    r"C:\Users\Lenovo\.gemini\antigravity\brain\a9af313c-dc25-4511-9905-6c6e32565a29\barnaby_scene2_wooden_bridge_1796545290703.jpg",
    r"C:\Users\Lenovo\.gemini\antigravity\brain\a9af313c-dc25-4511-9905-6c6e32565a29\barnaby_scene3_climax_1796545294671.jpg",
    r"C:\Users\Lenovo\.gemini\antigravity\brain\a9af313c-dc25-4511-9905-6c6e32565a29\barnaby_scene4_twist_v3_1796545507835.jpg",
    r"C:\Users\Lenovo\.gemini\antigravity\brain\a9af313c-dc25-4511-9905-6c6e32565a29\barnaby_scene5_bedtime_ending_1796545312147.jpg",
]


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    local_images: list[Path] = []
    for idx, src in enumerate(SOURCE_IMAGES, start=1):
        dst = ASSETS_DIR / f"scene_{idx}.jpg"
        if Path(src).exists():
            shutil.copy2(src, dst)
        if not dst.exists():
            raise FileNotFoundError(f"Missing scene image: {dst}")
        local_images.append(dst)

    scenes = [
        {
            "headline": "The Hook",
            "duration": 7.0,
            "motion": "pan_right",
            "image_path": str(local_images[0]),
            "narration": "Once upon a sunny morning, little Barnaby trotted down the village path with a giant, juicy bone.",
        },
        {
            "headline": "The Setup",
            "duration": 8.0,
            "motion": "zoom_in",
            "image_path": str(local_images[1]),
            "narration": "Soon he walked onto a wooden bridge over a sparkling blue stream and peeked curiously into the calm water.",
        },
        {
            "headline": "The Climax",
            "duration": 8.0,
            "motion": "push_in",
            "image_path": str(local_images[2]),
            "narration": "Down below, Barnaby saw his reflection and widened his eyes, thinking another puppy held an even bigger bone!",
        },
        {
            "headline": "The Twist",
            "duration": 7.0,
            "motion": "zoom_in",
            "image_path": str(local_images[3]),
            "narration": "He barked, Woof! Splash! His giant bone tumbled into the stream and sank out of sight.",
        },
        {
            "headline": "The Bedtime Moral",
            "duration": 5.0,
            "motion": "zoom_out",
            "image_path": str(local_images[4]),
            "narration": "Under the starry bedtime sky, Barnaby learned: when we get too greedy, we can lose what we already have.",
        },
    ]

    rec = render_custom_short(
        title="The Greedy Puppy and His Reflection",
        description=(
            "A cozy kids' bedtime moral fable about Barnaby the puppy learning why greed can cost us "
            "what we already have.\n\n#Shorts #MoralFables #BedtimeStories #FairyTales"
        ),
        prompt="The Greedy Puppy and His Reflection — 35s bedtime fable Short starring Barnaby.",
        scenes=scenes,
    )
    print(json.dumps(rec, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
