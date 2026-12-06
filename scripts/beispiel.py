"""Analysiert eine selbst ausgesuchte VOD-Stelle und merkt sie als Vorbild.

Aufruf: python scripts/beispiel.py raw.mp4
Umgebung: VOD_URL, STREAMER, START, END, WARUM (optional), VIEWS (optional),
          VORLAUF_SEC (so viele Sekunden liegen in raw.mp4 vor START)
"""
import json
import os
import subprocess
import sys
import tempfile

import stand
from beispiele import DATEI, laden
from gemini import ask, video_part


def sekunden(t):
    s = 0.0
    for teil in str(t).strip().split(":"):
        s = s * 60 + float(teil)
    return s


def vorschau(src):
    dst = os.path.join(tempfile.mkdtemp(), "preview.mp4")
    for hoehe, crf in ((360, 32), (240, 36), (180, 40)):
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", f"scale=-2:{hoehe}", "-r", "12",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
             "-c:a", "aac", "-b:a", "48k", "-ac", "1", dst],
            check=True,
        )
        if os.path.getsize(dst) <= 14 * 1024 * 1024:
            break
    return dst


def main():
    raw = sys.argv[1]
    start, end = sekunden(os.environ["START"]), sekunden(os.environ["END"])
    vorlauf = float(os.environ.get("VORLAUF_SEC", "0"))
    warum = os.environ.get("WARUM", "").strip()[:500]
    views = os.environ.get("VIEWS", "").strip()
    laenge = round(end - start)

    prompt = f"""Du analysierst eine Stelle aus einem Twitch-VOD, die der Betreiber eines Shorts-Kanals selbst
als besonders witzig oder gut ausgesucht hat. Im Video ist die Stelle von Sekunde {vorlauf:.0f} bis
{vorlauf + laenge:.0f}; davor und danach ist etwas Kontext.
{"Seine Begruendung: " + warum if warum else ""}

Finde heraus, WARUM die Stelle funktioniert, und beschreibe es so allgemein, dass man damit in anderen
VODs aehnliche Momente erkennt. Antworte auf Deutsch, jedes Feld ein bis zwei kurze Saetze.
- muster: Art des Humors oder der Spannung und der Ablauf (Ausgangslage, Wendung, Reaktion)
- einstieg: womit die Stelle in den ersten Sekunden neugierig macht
- ende: wie und wann sie aufhoert
- kind: genau eines von action, reaktion, witz, story, gespraech
"""
    felder = ["muster", "einstieg", "ende", "kind"]
    schema = {"type": "OBJECT", "properties": {k: {"type": "STRING"} for k in felder}, "required": felder}
    ans = ask([{"text": prompt}, video_part(vorschau(raw))], schema, temperature=0.2)

    eintrag = {
        "datum": stand.berlin_today(),
        "streamer": os.environ.get("STREAMER", "").strip().lower(),
        "vod_url": os.environ["VOD_URL"],
        "start": start, "end": end, "laenge": laenge,
        "warum": warum,
        "views": int(views) if views.isdigit() else None,
        **{k: " ".join(str(ans.get(k, "")).split()) for k in felder},
    }
    # dieselbe Stelle noch einmal eingegeben: alten Eintrag ersetzen
    alle = [d for d in laden()
            if (d.get("vod_url"), d.get("start"), d.get("end")) != (eintrag["vod_url"], start, end)]
    os.makedirs("data", exist_ok=True)
    with open(DATEI, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(d, ensure_ascii=False) + "\n" for d in alle + [eintrag])

    text = (f"## Beispiel gespeichert ({len(alle) + 1} insgesamt)\n\n"
            + "\n".join(f"- **{k}**: {eintrag[k]}" for k in felder))
    print(text)
    stand.summary(text)
    if os.environ.get("GITHUB_ACTIONS") and not stand.commit_push([DATEI], "Beispiel-Clip gemerkt"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
