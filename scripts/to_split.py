"""Wandelt ein 16:9-Video in 9:16 um: oben die Facecam (immer 672 px hoch, Ausschnitt aufs Gesicht
zentriert), unten das Gameplay (leicht gezoomt, ohne Facecam im Bild). Optional werden Untertitel
eingebrannt (Schrift aus assets/fonts, per fontsdir geladen).

Aufruf: python scripts/to_split.py eingabe.mp4 ausgabe.mp4 facecam.json [untertitel.ass] [layout.json]

Ohne erkannte Facecam wird das alte Layout (to_vertical.py) benutzt, ebenfalls mit Untertiteln.
layout.json (optional) beschreibt danach das tatsaechliche Layout, damit intro.py den weissen Kasten
genau auf die Kante zwischen Facecam und Gameplay legen kann.
"""
import json
import os
import subprocess
import sys

src, dst, face_json = sys.argv[1], sys.argv[2], sys.argv[3]
ass = sys.argv[4] if len(sys.argv) > 4 and os.path.exists(sys.argv[4]) else None
layout_json = sys.argv[5] if len(sys.argv) > 5 else None
HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.normpath(os.path.join(HERE, "..", "assets", "fonts"))

W, H = 1080, 1920
FACE_H = 672                # Facecam-Bereich: immer diese Hoehe
MIN_ZOOM, MAX_ZOOM = 1.1, 2.2  # Gameplay mindestens leicht gezoomt
MARGIN = 0.02               # Sicherheitsabstand zur Facecam (Anteil der Bildbreite/-hoehe)


def even(n):
    return int(n) // 2 * 2


def schreibe_layout(daten):
    if not layout_json:
        return
    with open(layout_json, "w", encoding="utf-8") as f:
        json.dump(daten, f, ensure_ascii=False)


def fallback(reason):
    print("Altes Layout wegen:", reason)
    # Das dritte Argument ist der Untertitel (leer, wenn keiner da ist), das vierte layout.json.
    cmd = [sys.executable, os.path.join(HERE, "to_vertical.py"), src, dst, ass or ""]
    if layout_json:
        cmd.append(layout_json)
    subprocess.run(cmd, check=True)
    sys.exit(0)


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    return int(s["width"]), int(s["height"])


def overlaps(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def game_crop(sw, sh, face, aspect):
    """Sucht einen Ausschnitt (x, y, w, h) mit passendem Seitenverhaeltnis, der die Facecam
    nicht beruehrt und moeglichst mittig liegt. Zoomt bei Bedarf weiter hinein."""
    # groesster Ausschnitt mit dem Seitenverhaeltnis, der ins Bild passt
    if sw / sh >= aspect:
        base_h, base_w = sh, sh * aspect
    else:
        base_w, base_h = sw, sw / aspect

    blocked = (
        face[0] - MARGIN * sw, face[1] - MARGIN * sh,
        face[2] + MARGIN * sw, face[3] + MARGIN * sh,
    )
    zoom = MIN_ZOOM
    while zoom <= MAX_ZOOM + 1e-9:
        cw, ch = base_w / zoom, base_h / zoom
        best = None
        for i in range(13):
            for j in range(7):
                x = (sw - cw) * i / 12
                y = (sh - ch) * j / 6
                if overlaps((x, y, x + cw, y + ch), blocked):
                    continue
                dist = abs(x + cw / 2 - sw / 2) / sw + abs(y + ch / 2 - sh / 2) / sh
                if best is None or dist < best[0]:
                    best = (dist, x, y)
        if best:
            return even(best[1]), even(best[2]), even(cw), even(ch)
        zoom += 0.05
    return None


def facecam_crop(sw, sh, box, face):
    """Ausschnitt fuer den Facecam-Bereich: Seitenverhaeltnis 1080:672, auf das Gesicht zentriert.

    Der Ausschnitt ist so gross wie das Kamerafenster (nicht kleiner), damit die Kamera den Platz
    fuellt und nichts Wichtiges abgeschnitten wird.
    """
    aspect = W / FACE_H
    fw, fh = (box[2] - box[0]) * sw, (box[3] - box[1]) * sh
    ch = max(fh, fw / aspect)
    cw = ch * aspect
    if cw > sw:
        cw, ch = sw, sw / aspect
    if ch > sh:
        ch, cw = sh, sh * aspect
    # Mitte: Gesicht, sonst das Kamerafenster
    cx = ((face[0] + face[2]) / 2 if face else (box[0] + box[2]) / 2) * sw
    cy = ((face[1] + face[3]) / 2 if face else (box[1] + box[3]) / 2) * sh
    x0 = min(max(0.0, cx - cw / 2), max(0.0, sw - cw))
    y0 = min(max(0.0, cy - ch / 2), max(0.0, sh - ch))
    return even(x0), even(y0), even(cw), even(ch)


try:
    with open(face_json, encoding="utf-8") as f:
        face = json.load(f)
except (OSError, ValueError):
    face = None
if not isinstance(face, dict):
    fallback("facecam.json fehlt oder ist kaputt")

if not face.get("found"):
    fallback("keine Facecam erkannt (" + str(face.get("reason", "ohne Angabe")) + ")")

sw, sh = probe(src)
box = face.get("box")
if not isinstance(box, (list, tuple)) or len(box) != 4:
    fallback("Facecam-Box fehlt oder ist kaputt")
fx0, fy0 = even(box[0] * sw), even(box[1] * sh)
fx1, fy1 = even(box[2] * sw), even(box[3] * sh)
if fx1 - fx0 < 64 or fy1 - fy0 < 64:
    fallback("Facecam-Ausschnitt zu klein")

fcx, fcy, fcw, fch = facecam_crop(sw, sh, box, face.get("face"))
print(f"Quelle {sw}x{sh}; Facecam {fcw}x{fch} bei {fcx},{fcy} -> {W}x{FACE_H}")

bottom_h = H - FACE_H
crop = game_crop(sw, sh, (fx0, fy0, fx1, fy1), W / bottom_h)
if crop is None:
    fallback("kein Gameplay-Ausschnitt ohne Facecam gefunden")
cx, cy, cw, ch = crop
print(f"Gameplay {cw}x{ch} bei {cx},{cy}; oben {FACE_H}px, unten {bottom_h}px")

sub_filter = f",ass={ass}:fontsdir={FONTS}" if ass else ""
filter_complex = (
    "[0:v]split=2[a][b];"
    f"[a]crop={fcw}:{fch}:{fcx}:{fcy},scale={W}:{FACE_H}:flags=lanczos,"
    f"unsharp=5:5:0.5:5:5:0.0,setsar=1[top];"  # leicht nachschaerfen
    f"[b]crop={cw}:{ch}:{cx}:{cy},scale={W}:{bottom_h}:flags=lanczos,setsar=1[bot];"
    f"[top][bot]vstack=inputs=2{sub_filter},format=yuv420p[v]"
)

schreibe_layout({"layout": "split", "seam": FACE_H, "facecam_h": FACE_H,
                 "video_top": FACE_H, "video_h": bottom_h})

subprocess.run(
    [
        "ffmpeg", "-y", "-v", "error", "-i", src,
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart",
        dst,
    ],
    check=True,
)
print("fertig:", dst)
