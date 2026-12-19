"""Baut das Intro fuer die Endfassung: 2,5 Sekunden vom Hoehepunkt, ohne Untertitel, mit einem
weissen Kasten (gerundete Ecken, schwarze Schrift, hoechstens zwei Zeilen) und einem kurzen
Whoosh an der Naht zum eigentlichen Clip.

Aufruf: python scripts/intro.py quelle.mp4 facecam.json peak_sek "HOOK TEXT" intro.mp4 [bis_sek]

quelle.mp4 ist der geschnittene 16:9-Clip (trimmed.mp4), peak_sek der Start des Hoehepunkts
relativ zu diesem Clip (aus review.json "intro_start"). Ohne bis_sek dauert das Intro INTRO_LEN
(2,5 s) ab peak_sek (klassisches Intro). Mit bis_sek laeuft das Intro von peak_sek bis bis_sek
(Loop-Intro: der Hoehepunkt bis zum Clipende, Laenge 2 bis 5 s). Geschrieben werden intro.mp4
(9:16, ohne Untertitel) und intro_whoosh.wav neben intro.mp4. Das Zusammenfuegen mit dem
Hauptteil macht finalize.py.

Der Kasten sitzt mittig auf der Kante zwischen Facecam und Gameplay (Facecam-Bereich ist immer
672 px hoch). Ohne Facecam sitzt er oberhalb des Videos im unscharfen Hintergrund. Die Lage
ergibt sich aus layout.json, das to_split.py beim Rendern schreibt; so passt der Kasten auch dann,
wenn to_split.py auf das alte Layout ausweicht.

Einstellungen ueber Umgebungsvariablen (alle optional):
  INTRO_LEN         Laenge des Intros in Sekunden, Standard 2.5
  INTRO_FONT_SIZE   Schriftgroesse im Kasten, Standard 66 (wird kleiner, wenn zwei Zeilen nicht passen)
  INTRO_BOX_BREITE  hoechste Breite des Textes im Kasten, Standard 900
  INTRO_WHOOSH      Laenge des Whoosh in Sekunden, Standard 0.3 (0 = kein Whoosh)

Schlaegt etwas fehl, endet das Skript mit Fehlercode; finalize.py macht dann ohne Intro weiter.
"""
import json
import os
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = os.path.join(HERE, "..", "assets", "fonts", "Montserrat-ExtraBold.ttf")

W, H = 1080, 1920
FACE_H = 672            # Hoehe des Facecam-Bereichs in to_split.py
INTRO_LEN = float(os.environ.get("INTRO_LEN", "2.5"))
MIN_LAENGE = 1.0        # kuerzer lohnt kein Intro
FONT_SIZE = int(os.environ.get("INTRO_FONT_SIZE", "66"))
TEXT_BREITE = int(os.environ.get("INTRO_BOX_BREITE", "900"))
RAND = 26               # Innenabstand im Kasten
RADIUS = 26             # Eckenradius
WHOOSH_LEN = float(os.environ.get("INTRO_WHOOSH", "0.3"))


def probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def umbrechen(text, font, max_breite, max_zeilen=2):
    """Bricht den Text an Wortgrenzen so um, dass hoechstens max_zeilen Zeilen entstehen."""
    woerter = text.split()
    zeilen, cur = [], ""
    for wort in woerter:
        versuch = f"{cur} {wort}".strip()
        if cur and font.getlength(versuch) > max_breite:
            zeilen.append(cur)
            cur = wort
        else:
            cur = versuch
    if cur:
        zeilen.append(cur)
    if len(zeilen) > max_zeilen:
        # gleichmaessig auf zwei Zeilen verteilen, damit nichts abgeschnitten wird
        beste = None
        for k in range(1, len(woerter)):
            links, rechts = " ".join(woerter[:k]), " ".join(woerter[k:])
            laenge = max(font.getlength(links), font.getlength(rechts))
            if beste is None or laenge < beste[0]:
                beste = (laenge, [links, rechts])
        zeilen = beste[1] if beste else zeilen[:max_zeilen]
    return zeilen


def kasten_png(text, path):
    """Schreibt den weissen Kasten als PNG mit transparentem Rand. Gibt (breite, hoehe) zurueck."""
    text = " ".join(str(text or "").split()).upper()
    if not text:
        raise SystemExit("kein Text fuer den Kasten")
    zeilen, font, groesse = [], None, FONT_SIZE
    while groesse >= 28:
        font = ImageFont.truetype(FONT, groesse)
        zeilen = umbrechen(text, font, TEXT_BREITE - 2 * RAND)
        if len(zeilen) <= 2 and max(font.getlength(z) for z in zeilen) <= TEXT_BREITE - 2 * RAND:
            break
        groesse -= 4
    if not zeilen:
        raise SystemExit("Text nicht unterzubringen")

    # Zeilenhoehen aus den tatsaechlichen Buchstaben (Oberlaenge bis Unterlaenge)
    masse = [font.getbbox(z) for z in zeilen]
    hoehen = [b[3] - b[1] for b in masse]
    abstand = int(groesse * 0.16)
    text_w = int(max(round(font.getlength(z)) for z in zeilen))
    text_h = sum(hoehen) + abstand * (len(zeilen) - 1)
    breite, hoehe = text_w + 2 * RAND, text_h + 2 * RAND

    img = Image.new("RGBA", (breite, hoehe), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, breite - 1, hoehe - 1], radius=RADIUS, fill=(255, 255, 255, 255))
    y = RAND
    for z, b, h in zip(zeilen, masse, hoehen):
        x = (breite - round(font.getlength(z))) / 2
        d.text((x, y - b[1]), z, font=font, fill=(0, 0, 0, 255))
        y += h + abstand
    img.save(path)
    print(f"Kasten: {breite}x{hoehe} px, Schrift {groesse}, Zeilen {zeilen}")
    return breite, hoehe


def whoosh(path, laenge):
    """Erzeugt einen kurzen Whoosh mit ffmpeg (gefiltertes Rauschen mit weichem Ein- und Ausblenden)."""
    laenge = max(0.1, laenge)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", f"anoisesrc=d={laenge:.2f}:color=pink:amplitude=0.6:seed=7",
         "-af", (
             "highpass=f=350,lowpass=f=5000,"
             f"afade=t=in:st=0:d={laenge * 0.45:.2f},"
             f"afade=t=out:st={laenge * 0.45:.2f}:d={laenge * 0.55:.2f},"
             "volume=1.4"
         ),
         "-ar", "48000", "-ac", "2", path],
        check=True,
    )


def ausschnitt(src, start, laenge, dst):
    """Schneidet laenge Sekunden ab start heraus (neu kodiert, damit es bildgenau ist)."""
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", src, "-t", f"{laenge:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", dst],
        check=True,
    )


def kasten_lage(layout):
    """y-Mitte des Kastens im 1080x1920-Bild.

    Mit Facecam: auf der Kante zwischen Facecam und Gameplay. Ohne Facecam: oberhalb des Videos,
    das im alten Layout mittig sitzt.
    """
    if layout.get("layout") == "split":
        return int(layout.get("seam") or FACE_H)
    video_h = round(W * 9 / 16)  # 16:9-Video in voller Breite
    return (H - video_h) // 4


def baue(src, face_json, peak, text, dst, bis=None):
    quelle_dur = probe_duration(src)
    if bis is not None:
        # Loop-Intro: von peak bis bis (der Hoehepunkt bis zum Clipende), nichts abschneiden
        start = min(max(0.0, float(peak or 0.0)), quelle_dur)
        laenge = min(max(0.0, float(bis) - start), quelle_dur - start)
    else:
        laenge = min(INTRO_LEN, quelle_dur)
        start = min(max(0.0, float(peak or 0.0)), max(0.0, quelle_dur - laenge))
    if laenge < MIN_LAENGE:
        raise SystemExit(f"Quelle zu kurz fuer ein Intro ({laenge:.1f} s)")
    tmp = tempfile.mkdtemp()
    stumm = os.path.join(tmp, "stumm.mp4")
    ausschnitt(src, start, laenge, stumm)

    # Layout wie im Hauptteil (ohne Untertitel); layout.json sagt, wo die Kante liegt.
    layout_json = os.path.join(tmp, "layout.json")
    layout_mp4 = os.path.join(tmp, "layout.mp4")
    subprocess.run(
        [sys.executable, os.path.join(HERE, "to_split.py"), stumm, layout_mp4, face_json, "",
         layout_json],
        check=True,
    )
    with open(layout_json, encoding="utf-8") as f:
        layout = json.load(f)

    png = os.path.join(tmp, "kasten.png")
    breite, hoehe = kasten_png(text, png)
    y = kasten_lage(layout) - hoehe // 2
    y = max(8, min(H - hoehe - 8, y))
    print(f"Kasten bei y={y} (Layout {layout.get('layout')}, Intro ab {start:.2f} s)")

    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", layout_mp4, "-i", png,
         "-filter_complex", f"[0:v][1:v]overlay=(W-w)/2:{y}:format=auto,format=yuv420p[v]",
         "-map", "[v]", "-map", "0:a?",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", dst],
        check=True,
    )

    whoosh_datei = os.path.splitext(dst)[0] + "_whoosh.wav"
    if WHOOSH_LEN > 0:
        whoosh(whoosh_datei, WHOOSH_LEN)
    print(f"Intro: {dst} ({laenge:.2f} s ab {start:.2f} s)")


def main():
    if len(sys.argv) < 6:
        print(__doc__)
        return 2
    src, face_json, peak, text, dst = sys.argv[1:6]
    bis = sys.argv[6] if len(sys.argv) > 6 and str(sys.argv[6]).strip() else None
    try:
        baue(src, face_json, peak, text, dst, bis)
    except (Exception, SystemExit) as e:
        print("Intro fehlgeschlagen:", str(e)[:300])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
