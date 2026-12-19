"""Baut das Intro fuer die Endfassung: 2,5 Sekunden vom Hoehepunkt, ohne Untertitel, im neuen
Box-Layout. Die Ueberschrift steht die ganze Zeit oben auf dem Canvas (karte.py), an der Naht
zum eigentlichen Clip liegt ein kurzer Whoosh.

Aufruf: python scripts/intro.py quelle.mp4 facecam.json peak_sek "HOOK TEXT" intro.mp4 [bis_sek]

quelle.mp4 ist der geschnittene 16:9-Clip (trimmed.mp4), peak_sek der Start des Hoehepunkts
relativ zu diesem Clip (aus review.json "intro_start"). Ohne bis_sek dauert das Intro INTRO_LEN
(2,5 s) ab peak_sek (klassisches Intro). Mit bis_sek laeuft das Intro von peak_sek bis bis_sek
(Loop-Intro: der Hoehepunkt bis zum Clipende, Laenge 2 bis 5 s). Geschrieben werden intro.mp4
(1080x1920, ohne Untertitel) und intro_whoosh.wav neben intro.mp4. Das Zusammenfuegen mit dem
Hauptteil macht finalize.py.

Der Text-Parameter wird als Ueberschrift an karte.py durchgereicht. Ist er leer, bleibt die
Ueberschrift weg und die Box steht an derselben Stelle.

Einstellungen ueber Umgebungsvariablen (alle optional):
  INTRO_LEN         Laenge des Intros in Sekunden, Standard 2.5
  INTRO_WHOOSH      Laenge des Whoosh in Sekunden, Standard 0.3 (0 = kein Whoosh)

Schlaegt etwas fehl, endet das Skript mit Fehlercode; finalize.py macht dann ohne Intro weiter.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

INTRO_LEN = float(os.environ.get("INTRO_LEN", "2.5"))
MIN_LAENGE = 1.0        # kuerzer lohnt kein Intro
WHOOSH_LEN = float(os.environ.get("INTRO_WHOOSH", "0.3"))


def probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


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
    tmp = tempfile.mkdtemp(prefix="intro_")
    try:
        stumm = os.path.join(tmp, "stumm.mp4")
        ausschnitt(src, start, laenge, stumm)

        # Box-Layout ohne Untertitel bauen, danach auf den Canvas mit Ueberschrift setzen.
        box = os.path.join(tmp, "box.mp4")
        layout_json = os.path.join(tmp, "layout.json")
        subprocess.run(
            [sys.executable, os.path.join(HERE, "to_split.py"), stumm, box, face_json, "",
             layout_json],
            check=True,
        )
        if not os.path.exists(box):
            raise RuntimeError("to_split.py hat kein Box-Video geschrieben")
        subprocess.run(
            [sys.executable, os.path.join(HERE, "karte.py"), box, dst, str(text or "")],
            check=True,
        )
        if not os.path.exists(dst):
            raise RuntimeError("karte.py hat kein Intro geschrieben")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    whoosh_datei = os.path.splitext(dst)[0] + "_whoosh.wav"
    if WHOOSH_LEN > 0:
        whoosh(whoosh_datei, WHOOSH_LEN)
    print(f"Intro: {dst} ({laenge:.2f} s ab {start:.2f} s, Ueberschrift: {'ja' if str(text or '').strip() else 'nein'})")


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
