"""Entscheidung und Bausteine fuer das Loop-Intro.

Loop-Intro: Das Intro zeigt den Hoehepunkt (von peak_start bis Clipende, weisser Kasten mit Hook-
Text, keine Untertitel). Danach folgt der Hauptteil von Clipanfang bis genau peak_start, mit
Untertiteln. Beim Wiederholen springt das Video nahtlos in den Hoehepunkt.

Voraussetzungen fuer den Modus "loop":
  - peak_start vorhanden
  - Clipende minus peak_start zwischen 2,0 und 5,0 s (damit nichts vom Nachlauf verloren geht)
  - Hauptteil (Clipanfang bis peak_start) mindestens 5 s lang

Die Aufteilung loop/klassisch waehlt eine stabile Zufallsentscheidung pro Clip (Hash der Clip-ID)
mit LOOP_ANTEIL (Standard 0,5). Faellt der Loop-Aufbau aus, nimmt finalize.py das klassische Intro
(bzw. kein Intro) wie bisher.
"""
import hashlib
import json
import os
import subprocess

LOOP_ANTEIL_STANDARD = 0.5
LOOP_MIN = 2.0          # so lang muss der Nachlauf mindestens sein
LOOP_MAX = 5.0          # so lang darf der Nachlauf hoechstens sein
MIN_HAUPT = 5.0         # so lang muss der Hauptteil (Clipanfang bis peak_start) mindestens sein
SNAP_MAX = 0.5          # peak_start wird hoechstens so weit auf eine Sprechpause gezogen
PAUSE_MIN = 0.12        # ab dieser Luecke zwischen zwei Woertern gilt es als Sprechpause


def anteil_wert():
    """LOOP_ANTEIL aus der Umgebung (Standard 0,5), auf 0..1 begrenzt."""
    roh = os.environ.get("LOOP_ANTEIL", "")
    try:
        anteil = float(roh) if str(roh).strip() else LOOP_ANTEIL_STANDARD
    except (TypeError, ValueError):
        anteil = LOOP_ANTEIL_STANDARD
    return min(1.0, max(0.0, anteil))


def zufallswert(clip_id):
    """Stabiler Wert in [0, 1) aus dem SHA-256 des Clip-Identifiers."""
    digest = hashlib.sha256(str(clip_id or "").encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2 ** 64


def gewuenscht(clip_id, anteil=None):
    """True, wenn dieser Clip laut Hash ein Loop-Intro bekommen soll."""
    if anteil is None:
        anteil = anteil_wert()
    try:
        anteil = float(anteil)
    except (TypeError, ValueError):
        anteil = LOOP_ANTEIL_STANDARD
    if anteil <= 0:
        return False
    if anteil >= 1:
        return True
    return zufallswert(clip_id) < anteil


def loop_moeglich(peak, dur):
    """True, wenn peak_start vorhanden ist und die Laengen fuer den Loop-Modus passen."""
    try:
        p, d = float(peak), float(dur)
    except (TypeError, ValueError):
        return False
    if p < MIN_HAUPT:
        return False
    rest = d - p
    return LOOP_MIN - 1e-6 <= rest <= LOOP_MAX + 1e-6


def _ist_satzende(text):
    t = str(text or "").strip()
    while t and t[-1] in "\"'”’)]":
        t = t[:-1]
    return bool(t) and t[-1] in ".!?…"


def snap_peak(peak, woerter, dur, max_shift=SNAP_MAX):
    """Zieht peak_start auf ein Satzende oder eine Sprechpause, hoechstens max_shift Sekunden.

    Kandidaten sind Wortenden vor einer Sprechpause (Luecke >= PAUSE_MIN), Wortenden mit
    Satzzeichen und Wortanfaenge nach einer Sprechpause. Gibt es keinen Kandidaten in Reichweite,
    bleibt peak unveraendert. Ohne gueltiges peak: None.
    """
    try:
        p, d = float(peak), float(dur)
    except (TypeError, ValueError):
        return None
    liste = [w for w in (woerter or []) if isinstance(w, dict)]
    kandidaten = []      # Satzenden und Sprechpausen (Wortende vor Pause, Wortanfang nach Pause)
    wortgrenzen = []     # alle Wortanfaenge und -enden als Rueckfall, damit nichts mitten im Wort endet
    for i, w in enumerate(liste):
        try:
            start, ende = float(w["start"]), float(w["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0.0 < start < d:
            wortgrenzen.append(start)
        if 0.0 < ende < d:
            wortgrenzen.append(ende)
        naechstes = liste[i + 1] if i + 1 < len(liste) else None
        pause_danach = naechstes is None
        if naechstes is not None:
            try:
                pause_danach = float(naechstes["start"]) - ende >= PAUSE_MIN
            except (KeyError, TypeError, ValueError):
                pause_danach = False
        if 0.0 < ende < d and (pause_danach or _ist_satzende(w.get("word") or w.get("text"))):
            kandidaten.append(ende)
        if 0.0 < start < d and i > 0:
            try:
                if start - float(liste[i - 1]["end"]) >= PAUSE_MIN:
                    kandidaten.append(start)
            except (KeyError, TypeError, ValueError):
                pass
    for auswahl in (kandidaten, wortgrenzen):
        nah = [k for k in auswahl if abs(k - p) <= float(max_shift) + 1e-9]
        if nah:
            return round(min(nah, key=lambda k: abs(k - p)), 2)
    return round(p, 2)


def probe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def fps_von(path):
    """Bildrate des Videos (avg_frame_rate, sonst r_frame_rate, sonst 30)."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=avg_frame_rate,r_frame_rate", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    for stream in json.loads(out).get("streams", []):
        for key in ("avg_frame_rate", "r_frame_rate"):
            wert = str(stream.get(key) or "")
            if "/" in wert:
                try:
                    zaehler, nenner = (float(x) for x in wert.split("/", 1))
                except ValueError:
                    continue
                if zaehler > 0 and nenner > 0:
                    return zaehler / nenner
    return 30.0


def hat_audio(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
         "-of", "csv=p=0", path],
        capture_output=True, text=True,
    )
    return bool(out.stdout.strip())


def teile_an_frame(src, schnitt, haupt_dst, intro_dst):
    """Teilt src bildgenau an der Frame-Grenze nahe schnitt in zwei Dateien.

    haupt_dst bekommt die Frames 0..k-1, intro_dst die Frames k..N-1. Beide Teile benutzen dieselbe
    Zeitmarke t = k / fps (fuer Bild und Ton), damit das Ende des Hauptteils und der Anfang des
    Intros exakt zusammenpassen. Gibt die tatsaechliche Schnittzeit t zurueck.
    """
    fps = fps_von(src)
    dur = probe_duration(src)
    k = int(round(float(schnitt) * fps))
    if k < 1 or k >= int(round(dur * fps)):
        raise ValueError(f"Frame-Grenze {k} liegt ausserhalb des Videos ({dur:.2f} s, {fps:.3f} fps)")
    t = k / fps
    audio = hat_audio(src)

    def bau(ziel, video_filter, audio_filter):
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", video_filter,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
        if audio:
            cmd += ["-af", audio_filter, "-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
        else:
            cmd += ["-an"]
        cmd += ["-movflags", "+faststart", ziel]
        subprocess.run(cmd, check=True)

    bau(haupt_dst, f"trim=end_frame={k},setpts=PTS-STARTPTS",
        f"atrim=end={t:.6f},asetpts=PTS-STARTPTS")
    bau(intro_dst, f"trim=start_frame={k},setpts=PTS-STARTPTS",
        f"atrim=start={t:.6f},asetpts=PTS-STARTPTS")
    return round(t, 4)
