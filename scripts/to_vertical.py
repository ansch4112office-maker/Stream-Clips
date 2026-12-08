"""Wandelt ein 16:9-Video in 9:16 um (Original mittig, unscharfer Hintergrund).

Aufruf: python scripts/to_vertical.py eingabe.mp4 ausgabe.mp4 [untertitel.ass] [layout.json]
Mit einer .ass-Datei werden die Untertitel eingebrannt (Schrift aus assets/fonts, per fontsdir
geladen). layout.json beschreibt danach das Layout fuer intro.py (hier: kein Facecam-Bereich).
"""
import json
import os
import subprocess
import sys

src, dst = sys.argv[1], sys.argv[2]
ass = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] and os.path.exists(sys.argv[3]) else None
layout_json = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] else None
HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.normpath(os.path.join(HERE, "..", "assets", "fonts"))

if layout_json:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", src],
        check=True, capture_output=True, text=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    sw, sh = int(s["width"]), int(s["height"])
    fg_h = int(1080 * sh / sw) // 2 * 2
    with open(layout_json, "w", encoding="utf-8") as f:
        json.dump({"layout": "alt", "seam": None, "video_top": (1920 - fg_h) // 2,
                   "video_h": fg_h}, f, ensure_ascii=False)

filter_complex = (
    "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
    "crop=1080:1920,boxblur=30:5[bg];"
    "[0:v]scale=1080:-2[fg];"
    "[bg][fg]overlay=(W-w)/2:(H-h)/2"
)
if ass:
    filter_complex += f",ass={ass}:fontsdir={FONTS}"

subprocess.run(
    [
        "ffmpeg", "-y", "-i", src,
        "-filter_complex", filter_complex,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "160k",
        dst,
    ],
    check=True,
)
print("fertig:", dst)
