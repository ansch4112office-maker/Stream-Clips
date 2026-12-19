"""Wandelt ein 16:9-Video in ein 1000x1200-Box-Video um (Original mittig, unscharfer Hintergrund).

Aufruf: python scripts/to_vertical.py eingabe.mp4 ausgabe.mp4 [untertitel.ass] [layout.json]
Mit einer .ass-Datei werden die Untertitel in Box-Koordinaten eingebrannt (Schrift aus
assets/fonts, per fontsdir geladen). layout.json beschreibt danach die Boxmasse (hier: kein
Facecam-Bereich).
"""
import json
import os
import subprocess
import sys

import layout

src, dst = sys.argv[1], sys.argv[2]
ass = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] and os.path.exists(sys.argv[3]) else None
layout_json = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] else None
FONTS = layout.FONTS_DIR
BOX_W, BOX_H = layout.BOX_W, layout.BOX_H

if layout_json:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", src],
        check=True, capture_output=True, text=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    sw, sh = int(s["width"]), int(s["height"])
    fg_h = int(BOX_W * sh / sw) // 2 * 2
    with open(layout_json, "w", encoding="utf-8") as f:
        json.dump({"layout": "alt", "box_w": BOX_W, "box_h": BOX_H,
                   "facecam_h": 0, "gameplay_h": BOX_H,
                   "video_top": (BOX_H - fg_h) // 2, "video_h": fg_h}, f,
                  ensure_ascii=False)

filter_complex = (
    f"[0:v]scale={BOX_W}:{BOX_H}:force_original_aspect_ratio=increase,"
    f"crop={BOX_W}:{BOX_H},boxblur=30:5[bg];"
    f"[0:v]scale={BOX_W}:-2[fg];"
    "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"
)
if ass:
    filter_complex += f",ass={ass}:fontsdir={FONTS}"
filter_complex += ",format=yuv420p"

subprocess.run(
    [
        "ffmpeg", "-y", "-i", src,
        "-filter_complex", filter_complex,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k",
        dst,
    ],
    check=True,
)
print("fertig:", dst)
