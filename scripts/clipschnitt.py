"""Schnitte innerhalb eines Clips: Leerlauf herausnehmen (Regeln, ffmpeg, Zeitumrechnung).

Gemini nennt in der zweiten Runde (review_clips.py) Stellen, die echter Leerlauf sind. Die Regeln
hier gelten unabhaengig davon:
  - jeder Schnitt mindestens 2,0 s lang
  - hoechstens 2 Schnitte pro Clip
  - kein Schnitt von peak_start - 1,5 s bis peak_start + 3 s
  - kein Schnitt in den letzten 3 s des Clips
  - Schnittgrenzen auf Wortgrenzen bzw. Sprechpausen (Wortzeitstempel, falls vorhanden)
  - Restlaenge nach den Schnitten mindestens 12 s, sonst werden die Schnitte verworfen

Alle Zeiten sind Sekunden relativ zum Clip (0 = Clipanfang). Der Umschalter SCHNITT ist standardmaessig
an ("0", "false", "nein", "no" oder "aus" schaltet ihn ab).

Die Schnitte laufen VOR dem Transkribieren und Rendern der Untertitel (review_clips.py im Clip-Job,
finalize.py transkribiert danach das bereits geschnittene Video). Alle Zeitwerte danach werden mit
zeit_neu() bzw. zeiten_neu() auf die neue Zeitachse umgerechnet.
"""
import json
import math
import os
import subprocess

MIN_SCHNITT = 2.0       # jeder Schnitt muss so lang sein
MAX_SCHNITTE = 2        # hoechstens so viele Schnitte je Clip
PEAK_VOR = 1.5          # Schutz vor dem Hoehepunkt (Sekunden)
PEAK_NACH = 3.0         # Schutz nach dem Hoehepunkt (Sekunden)
ENDE_SCHUTZ = 3.0       # die letzten Sekunden des Clips bleiben ungeschnitten
MIN_REST = 12.0         # so lang muss der Clip nach den Schnitten bleiben
FADE = 0.06             # Audio-Blende an jeder Schnittstelle (Sekunden)


def schnitt_an():
    """True, wenn der Umschalter SCHNITT an ist (Standard: an)."""
    wert = os.environ.get("SCHNITT")
    if wert is None or not wert.strip():
        return True
    return wert.strip().lower() not in ("0", "false", "nein", "no", "aus")


def _grenzen(schnitt):
    """(von, bis) aus einem dict {"von","bis",...} oder einem Paar (von, bis)."""
    if isinstance(schnitt, dict):
        return float(schnitt["von"]), float(schnitt["bis"])
    return float(schnitt[0]), float(schnitt[1])


def zeit_neu(t, schnitte):
    """Rechnet eine Zeit nach dem Herausschneiden um. Zeiten in einem Schnitt landen an seinem Anfang."""
    versatz = 0.0
    for schnitt in schnitte or []:
        try:
            start, ende = _grenzen(schnitt)
        except (KeyError, TypeError, ValueError):
            continue
        if t <= start:
            break
        if t < ende:
            return start - versatz
        versatz += ende - start
    return t - versatz


def zeiten_neu(woerter, schnitte):
    """Wortzeitstempel auf die neue Zeitachse umrechnen (entfaellt, was ganz in einem Schnitt lag)."""
    neu = []
    for w in woerter or []:
        if not isinstance(w, dict):
            continue
        try:
            start = round(zeit_neu(float(w["start"]), schnitte), 2)
            ende = round(zeit_neu(float(w["end"]), schnitte), 2)
        except (KeyError, TypeError, ValueError):
            continue
        if ende - start < 0.02:
            continue
        kopie = dict(w)
        kopie["start"], kopie["end"] = start, ende
        neu.append(kopie)
    return neu


def _wortgrenzen(woerter):
    """Alle Wortanfaenge und Wortenden (Schnittgrenzen bzw. Sprechpausen) sortiert."""
    grenzen = set()
    for w in woerter or []:
        if not isinstance(w, dict):
            continue
        for feld in ("start", "end"):
            try:
                x = float(w[feld])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(x):
                grenzen.add(round(x, 3))
    return sorted(grenzen)


def _einrasten(t, grenzen):
    return min(grenzen, key=lambda g: abs(g - t))


def planen(schnitte_roh, laenge, peak=None, woerter=None):
    """Prueft Gemini-Schnitte und gibt die gueltigen Schnitte als Liste {von,bis,grund} zurueck.

    schnitte_roh: Liste von {von,bis,grund} in Sekunden relativ zum Clip (so wie Gemini sie nennt).
    laenge: Laenge des Clips vor dem Schneiden. peak: peak_start relativ zum Clip (oder None).
    woerter: Wortzeitstempel relativ zum Clip (falls vorhanden), fuer das Einrasten der Grenzen.
    """
    try:
        laenge = float(laenge)
    except (TypeError, ValueError):
        return []
    if not math.isfinite(laenge) or laenge <= MIN_REST:
        return []
    grenzen = _wortgrenzen(woerter)

    roh = []
    for eintrag in schnitte_roh or []:
        if not isinstance(eintrag, dict):
            continue
        try:
            von, bis = float(eintrag.get("von")), float(eintrag.get("bis"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(von) and math.isfinite(bis)):
            continue
        von, bis = min(von, bis), max(von, bis)
        von, bis = min(max(von, 0.0), laenge), min(max(bis, 0.0), laenge)
        if grenzen:
            von = min(max(_einrasten(von, grenzen), 0.0), laenge)
            bis = min(max(_einrasten(bis, grenzen), 0.0), laenge)
        if bis - von < MIN_SCHNITT - 1e-6:
            continue
        grund = " ".join(str(eintrag.get("grund") or "").split())[:120]
        roh.append({"von": von, "bis": bis, "grund": grund})

    if not roh:
        return []
    roh.sort(key=lambda x: (x["von"], x["bis"]))

    # Ueberlappende oder aneinander liegende Stellen zu einem Schnitt zusammenfassen.
    zusammen = []
    for c in roh:
        if zusammen and c["von"] <= zusammen[-1]["bis"] + 1e-6:
            zusammen[-1]["bis"] = max(zusammen[-1]["bis"], c["bis"])
            if c["grund"] and c["grund"] not in zusammen[-1]["grund"]:
                zusammen[-1]["grund"] = (
                    (zusammen[-1]["grund"] + "; " + c["grund"]).strip("; ")
                )[:120]
        else:
            zusammen.append(dict(c))

    peak_wert = None
    if peak is not None:
        try:
            peak_wert = float(peak)
        except (TypeError, ValueError):
            peak_wert = None
    gueltig = []
    for c in zusammen:
        if c["bis"] - c["von"] < MIN_SCHNITT - 1e-6:
            continue
        if c["bis"] > laenge - ENDE_SCHUTZ + 1e-6:  # letzte 3 s bleiben ungeschnitten
            continue
        if peak_wert is not None and c["von"] < peak_wert + PEAK_NACH and c["bis"] > peak_wert - PEAK_VOR:
            continue  # Schutzbereich um den Hoehepunkt
        gueltig.append(c)
    gueltig = gueltig[:MAX_SCHNITTE]
    if not gueltig:
        return []
    rest = laenge - sum(c["bis"] - c["von"] for c in gueltig)
    if rest < MIN_REST - 1e-6:
        return []
    return [{"von": round(c["von"], 2), "bis": round(c["bis"], 2), "grund": c["grund"]}
            for c in gueltig]


def probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def hat_audio(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
         "-of", "csv=p=0", path],
        capture_output=True, text=True,
    )
    return bool(out.stdout.strip())


def anwenden(src, dst, schnitte, laenge=None):
    """Schneidet die Stellen heraus, setzt die Segmente zusammen und blendet den Ton kurz.

    An jeder Schnittstelle bekommt der Ton eine kurze Blende (FADE = 0,06 s), damit es nicht knackt.
    Gibt die tatsaechlich verwendeten (von, bis)-Paare zurueck.
    """
    cuts = sorted((_grenzen(s) for s in schnitte or []), key=lambda x: x[0])
    if not cuts:
        raise ValueError("keine Schnitte")
    dur = float(laenge) if laenge is not None else probe_duration(src)
    teile, pos = [], 0.0
    for a, b in cuts:
        a, b = max(0.0, min(a, dur)), max(0.0, min(b, dur))
        if a - pos > 0.02:
            teile.append((pos, a))
        pos = max(pos, b)
    if dur - pos > 0.02:
        teile.append((pos, dur))
    if len(teile) < 2:
        raise ValueError("nach den Schnitten bleibt zu wenig")

    audio = hat_audio(src)
    filter_teile = []
    for i, (a, b) in enumerate(teile):
        seg = max(0.0, b - a)
        filter_teile.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
        if audio:
            ton = f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS"
            blende = min(FADE, seg / 2)
            if blende > 0.005:
                if i > 0:
                    ton += f",afade=t=in:st=0:d={blende:.3f}"
                if i < len(teile) - 1:
                    ton += f",afade=t=out:st={max(0.0, seg - blende):.3f}:d={blende:.3f}"
            filter_teile.append(ton + f"[a{i}]")
    if audio:
        paare = "".join(f"[v{i}][a{i}]" for i in range(len(teile)))
        filter_teile.append(f"{paare}concat=n={len(teile)}:v=1:a=1[v][a]")
    else:
        paare = "".join(f"[v{i}]" for i in range(len(teile)))
        filter_teile.append(f"{paare}concat=n={len(teile)}:v=1:a=0[v]")

    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src,
           "-filter_complex", ";".join(filter_teile), "-map", "[v]"]
    if audio:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-movflags", "+faststart", dst]
    subprocess.run(cmd, check=True)
    return cuts
