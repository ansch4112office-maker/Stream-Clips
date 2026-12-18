"""Baut die Endfassung eines Gewinner-Clips: Pausen kuerzen, Untertitel, Layout, Intro, Lautheit.

Aufruf: python scripts/finalize.py quelle.mp4 facecam.json ausgabe.mp4

quelle.mp4 ist der geschnittene 16:9-Clip OHNE Layout und Untertitel (trimmed.mp4 aus dem Clip-Job).
Ablauf:
  1. Clip mit dem besten Modell transkribieren (Wortzeiten) -> Pausen kuerzen
  2. Untertitel (.ass) aus den neuen Wortzeiten
  3. Hauptteil: Layout oben Facecam (672 px) / unten Gameplay, Untertitel eingebrannt
  4. Intro: 2 s ab dem Hoehepunkt, gleiches Layout, ohne Untertitel, mit weissem Hook-Kasten
  5. Whoosh an der Naht, beide Teile zusammenfuegen, Ton auf -14 LUFS normalisieren

Faellt etwas aus, wird trotzdem eine Fassung gebaut und im Log gemeldet: ohne Untertitel geht das
Intro weiter, ohne Intro der Rest, ganz ohne alles bleibt der geschnittene Clip.

Pausen (vor dem Rendern): Stellen ohne Woerter, die laenger als PAUSE_MAX (0,7 s) sind, werden auf
PAUSE_ZIEL (0,25 s) gekuerzt, aber nur wenn der Ton dort leise ist und die Stelle nicht in den
letzten PEAK_SCHUTZ (3 s) vor dem Hoehepunkt faellt. Wortzeiten und der Hoehepunkt werden danach
umgerechnet.

Der Ton der Endfassung ist immer loudnorm=I=-14:TP=-1.5:LRA=11 bei 48 kHz, auch im Weg ohne Intro.

Einstellungen ueber Umgebungsvariablen (alle optional):
  FINAL_WHISPER_MODEL  Standard "large-v3-turbo". Faellt auf "large-v3" und "small" zurueck,
                       falls das Modell nicht geladen werden kann.
  FINAL_WHISPER_LANG   Sprache des Clips. Fehlt die Variable, gilt "de"; ist sie leer, erkennt
                       Whisper die Sprache selbst. daily_publish.py setzt sie pro Clip aus
                       NAME.json ("sprache"), leer bei fehlend/leer/"unbekannt".
  FINAL_HOOK_TEXT      Hook-Satz fuer den Kasten im Intro (aus NAME.json "hook_text").
  FINAL_TITLE          Titel des Clips; wird genommen, wenn kein Hook-Text da ist.
  FINAL_INTRO_PEAK     Start des Hoehepunkts im Clip in Sekunden (aus NAME.json "intro_start").
  FINAL_INTRO          "0" oder "false" baut die Endfassung ohne Intro (Intro-Test).
  FINAL_STREAMER       Streamername, geht als Hotword an Whisper.
  FINAL_SPIEL          Spiel, geht als Hotword an Whisper (aus NAME.json "spiel").
  FINAL_PAUSEN         "0" oder "false" schaltet das Pausenkuerzen ab (Standard: an).
  WHISPER_THREADS      Rechenkerne, Standard: alle

Schreibt neben die Endfassung <name>_info.json mit "untertitel", "intro_gebaut" (nur true, wenn
intro.py Erfolg meldete und das Intro wirklich im Video steckt), "intro_fehler" (Kurztext oder
leer) und "transkript_anfang" (erste 10 Sekunden gesprochener Text nach dem Intro, hoechstens
300 Zeichen).

Endet mit Fehlercode nur, wenn gar kein Video entsteht. daily_publish.py nimmt dann den Clip ohne
Endfassung.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

src, face_json, dst = sys.argv[1:4]
HERE = os.path.dirname(os.path.abspath(__file__))

MODEL = os.environ.get("FINAL_WHISPER_MODEL", "large-v3-turbo")
LANG = os.environ.get("FINAL_WHISPER_LANG", "de") or None
THREADS = int(os.environ.get("WHISPER_THREADS") or (os.cpu_count() or 2))
HOOK = (os.environ.get("FINAL_HOOK_TEXT") or "").strip()
TITEL = (os.environ.get("FINAL_TITLE") or "").strip()
PEAK = (os.environ.get("FINAL_INTRO_PEAK") or "").strip()
STREAMER = (os.environ.get("FINAL_STREAMER") or "").strip()
SPIEL = (os.environ.get("FINAL_SPIEL") or "").strip()


def schalter(name, standard=True):
    """True/False aus einer Umgebungsvariable wie "0", "false" oder "nein"."""
    wert = os.environ.get(name)
    if wert is None or not wert.strip():
        return standard
    return wert.strip().lower() not in ("0", "false", "nein", "no", "aus")


INTRO_AN = schalter("FINAL_INTRO", True)
PAUSEN_AN = schalter("FINAL_PAUSEN", True)

W, H = 1080, 1920
SR = 48000
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"

# Pausen: laenger als PAUSE_MAX wird auf PAUSE_ZIEL gekuerzt, nur wenn es dort leise ist.
PAUSE_MAX = 0.7
PAUSE_ZIEL = 0.25
PAUSE_SCHWELLE_MITTEL = -30.0  # dB, mittlere Lautstaerke in der Pause
PAUSE_SCHWELLE_MAX = -20.0     # dB, lautester Moment in der Pause
PEAK_SCHUTZ = 3.0              # die letzten 3 s vor dem Hoehepunkt bleiben ungeschnitten

tmp = tempfile.mkdtemp()
base = os.path.splitext(dst)[0]
words_json, ass = base + "_words.json", base + ".ass"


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


def melde(text):
    print(text, flush=True)


# ---------- 1. Untertitel: Wortzeiten holen ----------
def transkribiere():
    from faster_whisper import WhisperModel  # noqa: E402 - nur hier noetig

    model = None
    for name in dict.fromkeys([MODEL, "large-v3", "small"]):
        try:
            model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=THREADS)
            print("Whisper-Modell:", name)
            break
        except Exception as e:  # noqa: BLE001
            print(f"Modell {name} nicht ladbar: {str(e)[:200]}")
    if model is None:
        raise RuntimeError("Kein Whisper-Modell ladbar")

    # Streamername und Spiel helfen Whisper bei Namen, die sonst falsch geraten werden.
    hotwords = " ".join(x for x in (STREAMER, SPIEL) if x)
    optionen = dict(
        language=LANG,
        vad_filter=True,
        word_timestamps=True,
        condition_on_previous_text=False,
        beam_size=5,
    )
    if hotwords:
        try:
            segments, info = model.transcribe(src, hotwords=hotwords, **optionen)
            print("Hotwords:", hotwords)
        except TypeError:
            # aeltere faster-whisper-Fassung ohne hotwords: ohne Hotwords weiter
            print("faster-whisper kennt keine hotwords, transkribiere ohne.")
            segments, info = model.transcribe(src, **optionen)
    else:
        segments, info = model.transcribe(src, **optionen)
    words = []
    for s in segments:
        for w in s.words or []:
            text = w.word.strip()
            if text:
                words.append({"word": text, "start": round(w.start, 2), "end": round(w.end, 2)})
    print(f"Transkript: {len(words)} Woerter, Sprache {info.language}")
    return words


# ---------- 2. Pausen schneiden ----------
def pausen(words):
    """(Start, Ende) aller Pausen zwischen zwei Woertern, die laenger als PAUSE_MAX sind."""
    out = []
    for a, b in zip(words, words[1:]):
        start, ende = float(a["end"]), float(b["start"])
        if ende - start > PAUSE_MAX:
            out.append((start, ende))
    return out


def ist_leise(datei, start, ende):
    """True, wenn der Ton in [start, ende] wirklich leise ist (mittlere und hoechste Lautstaerke).

    Gemessen wird mit volumedetect auf dem Ton des Clips. Fehlt der Ton oder scheitert die
    Messung, gilt die Stelle als nicht leise: dann wird nicht geschnitten.
    """
    laenge = ende - start
    if laenge <= 0.05:
        return False
    r = subprocess.run(
        ["ffmpeg", "-v", "info", "-ss", f"{start:.3f}", "-t", f"{laenge:.3f}", "-i", datei,
         "-vn", "-ac", "1", "-ar", "16000", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        return False
    mittel = spitze = None
    for zeile in (r.stderr or "").splitlines():
        if "mean_volume:" in zeile:
            try:
                mittel = float(zeile.split("mean_volume:")[1].split("dB")[0])
            except ValueError:
                mittel = None
        if "max_volume:" in zeile:
            try:
                spitze = float(zeile.split("max_volume:")[1].split("dB")[0])
            except ValueError:
                spitze = None
    if mittel is None or spitze is None:
        return False
    return mittel <= PAUSE_SCHWELLE_MITTEL and spitze <= PAUSE_SCHWELLE_MAX


def schnittplaene(datei, words, peak, dur):
    """Liste (schnitt_start, schnitt_ende): was aus dem Clip herausfaellt.

    Jede Pause wird auf PAUSE_ZIEL gekuerzt: der Rest der Pause bis zum naechsten Wort faellt weg.
    Nicht gekuerzt wird in den letzten PEAK_SCHUTZ Sekunden vor dem Hoehepunkt und dort, wo der
    Ton nicht leise ist.
    """
    plaene = []
    for start, ende in pausen(words):
        if ende > dur:
            ende = dur
        if ende - start <= PAUSE_ZIEL:
            continue
        if peak is not None and start < peak and ende > peak - PEAK_SCHUTZ:
            continue
        if not ist_leise(datei, start + 0.05, ende - 0.05):
            continue
        plaene.append((start + PAUSE_ZIEL, ende))
    return plaene


def schneide(datei, ziel, plaene, dur):
    """Schneidet die Pausen heraus (einmal neu kodiert). Gibt die wirksamen Schnitte zurueck."""
    schnitte = []
    for start, ende in sorted(plaene):
        start, ende = max(0.0, min(start, dur)), max(0.0, min(ende, dur))
        if ende - start < 0.02:
            continue
        if schnitte and start < schnitte[-1][1]:  # Ueberschneidung: zusammenfassen
            schnitte[-1] = (schnitte[-1][0], max(schnitte[-1][1], ende))
        else:
            schnitte.append((start, ende))
    if not schnitte:
        return []
    teile, pos = [], 0.0
    for start, ende in schnitte:
        if start - pos > 0.02:
            teile.append((pos, start))
        pos = ende
    if dur - pos > 0.02:
        teile.append((pos, dur))
    if len(teile) < 2:
        return []
    filter_teile = []
    for i, (start, ende) in enumerate(teile):
        filter_teile.append(f"[0:v]trim=start={start:.3f}:end={ende:.3f},setpts=PTS-STARTPTS[v{i}]")
        filter_teile.append(f"[0:a]atrim=start={start:.3f}:end={ende:.3f},asetpts=PTS-STARTPTS[a{i}]")
    paare = "".join(f"[v{i}][a{i}]" for i in range(len(teile)))
    filter_teile.append(f"{paare}concat=n={len(teile)}:v=1:a=1[v][a]")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", datei,
         "-filter_complex", ";".join(filter_teile),
         "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", "-ar", str(SR), "-movflags", "+faststart", ziel],
        check=True,
    )
    return schnitte


def zeit_neu(t, schnitte):
    """Rechnet eine Zeit nach dem Herausschneiden um. Zeiten in einem Schnitt landen an seinem Anfang."""
    versatz = 0.0
    for start, ende in schnitte:
        if t <= start:
            break
        if t < ende:
            return start - versatz
        versatz += ende - start
    return t - versatz


def pausen_kuerzen(datei, words, peak, dur):
    """Kuerzt die leisen Pausen. Gibt (Datei, Wortzeiten, Hoehepunkt, Laenge, Anzahl Schnitte)."""
    if not PAUSEN_AN or not words or not hat_audio(datei):
        return datei, words, peak, dur, 0
    plaene = schnittplaene(datei, words, peak, dur)
    if not plaene:
        melde("Keine Pause zum Kuerzen.")
        return datei, words, peak, dur, 0
    ziel = os.path.join(tmp, "ohne_pausen.mp4")
    try:
        schnitte = schneide(datei, ziel, plaene, dur)
    except (Exception, subprocess.SubprocessError) as e:  # noqa: BLE001
        melde(f"Pausen kuerzen fehlgeschlagen, Clip bleibt wie er ist: {str(e)[:200]}")
        return datei, words, peak, dur, 0
    if not schnitte:
        return datei, words, peak, dur, 0
    gespart = sum(ende - start for start, ende in schnitte)
    neue = []
    for w in words:
        start, ende = zeit_neu(float(w["start"]), schnitte), zeit_neu(float(w["end"]), schnitte)
        if ende - start < 0.02:
            continue
        neue.append({"word": w["word"], "start": round(start, 2), "end": round(ende, 2)})
    neuer_peak = zeit_neu(peak, schnitte) if peak is not None else None
    neu_dur = max(0.1, dur - gespart)
    melde(f"Pausen: {len(schnitte)} Stelle(n) gekuerzt, {gespart:.1f} s weniger "
          f"({dur:.1f} -> {neu_dur:.1f} s).")
    return ziel, neue, neuer_peak, neu_dur, len(schnitte)


words, dur = [], probe_duration(src)
try:
    words = transkribiere()
except (Exception, SystemExit) as e:
    melde(f"Untertitel fehlgeschlagen, Hauptteil ohne Untertitel: {str(e)[:200]}")

peak = None
if PEAK:
    try:
        peak = float(PEAK)
    except ValueError:
        peak = None

src, words, peak, dur, n_schnitte = pausen_kuerzen(src, words, peak, dur)

# Die neuen Wortzeiten sind die Grundlage fuer die Untertitel.
if words:
    with open(words_json, "w", encoding="utf-8") as f:
        json.dump({"duration": round(dur, 2), "words": words}, f, ensure_ascii=False)
    r = subprocess.run([sys.executable, os.path.join(HERE, "subtitles.py"), words_json, ass])
    if r.returncode != 0 or not os.path.exists(ass):
        melde("Untertitel fehlgeschlagen, Hauptteil ohne Untertitel.")
        ass = None
else:
    ass = None


# ---------- 3. Hauptteil mit Layout ----------
def layout(dst_mp4, mit_untertiteln, layout_json):
    import_list = [sys.executable, os.path.join(HERE, "to_split.py"), src, dst_mp4, face_json,
                   ass if mit_untertiteln else "", layout_json]
    subprocess.run(import_list, check=True)


haupt = os.path.join(tmp, "haupt.mp4")
haupt_layout = os.path.join(tmp, "haupt_layout.json")
haupt_subtitel = False
for mit_untertiteln in dict.fromkeys((bool(ass), False)):
    try:
        layout(haupt, mit_untertiteln, haupt_layout)
        haupt_subtitel = bool(mit_untertiteln)
        if not mit_untertiteln and ass:
            melde("Layout ohne Untertitel gebaut (die Untertitel liessen sich nicht einbrennen).")
        break
    except (Exception, SystemExit) as e:
        melde(f"Layout {'mit' if mit_untertiteln else 'ohne'} Untertitel fehlgeschlagen: "
              f"{str(e)[:200]}")
else:
    # letzter Ausweg: wenigstens das 9:16-Layout ohne Facecam-Bereich
    melde("Layout fehlgeschlagen, baue das einfache 9:16-Layout.")
    subprocess.run([sys.executable, os.path.join(HERE, "to_vertical.py"), src, haupt, "",
                    haupt_layout], check=True)

# ---------- 4. Intro ----------
intro = os.path.join(tmp, "intro.mp4")
whoosh = os.path.join(tmp, "intro_whoosh.wav")
text = HOOK or TITEL
intro_gebaut = False  # erst true, wenn das Intro wirklich in dst steckt
intro_fehler = ""
if not INTRO_AN:
    intro_fehler = "Intro abgeschaltet"
    melde("Intro abgeschaltet (Intro-Test): die Endfassung kommt ohne Intro.")
elif not text:
    intro_fehler = "kein Hook-Text und kein Titel"
    melde("Kein Hook-Text und kein Titel, kein Intro.")
elif peak is None:
    melde("Kein Hoehepunkt in review.json, Intro ab Clippanfang.")
    peak = 0.0

if INTRO_AN and text:
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, "intro.py"), src, face_json,
         f"{peak or 0.0:.2f}", text, intro]
    )
    if r.returncode != 0 or not os.path.exists(intro):
        intro_fehler = f"intro.py fehlgeschlagen (Rueckgabewert {r.returncode})"
        melde(f"Intro fehlgeschlagen (Rueckgabewert {r.returncode}), es geht ohne Intro weiter.")


# ---------- 5. Zusammenfuegen und Lautheit ----------
def normalisiere(datei, ziel):
    """Setzt den Ton auf loudnorm=I=-14:TP=-1.5:LRA=11 und 48 kHz. Ohne Ton wird nur kopiert."""
    if not hat_audio(datei):
        shutil.copyfile(datei, ziel)
        melde("Kein Ton vorhanden, Lautheit nicht messbar: Datei nur kopiert.")
        return
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", datei,
         "-map", "0:v:0", "-map", "0:a:0",
         "-c:v", "copy", "-af", LOUDNORM, "-ar", str(SR), "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", ziel],
        check=True,
    )
    melde("Lautheit: loudnorm=I=-14:TP=-1.5:LRA=11, 48 kHz.")


def zusammenfuegen():
    """Fuegt Intro und Hauptteil zusammen. Gibt True zurueck, wenn das Intro im Video steckt."""
    if not os.path.exists(intro):
        normalisiere(haupt, dst)
        melde("Endfassung ohne Intro (und ohne Whoosh).")
        return False

    intro_dur = probe_duration(intro)
    teile = ["-i", intro, "-i", haupt]
    idx = 2
    whoosh_idx = None
    if os.path.exists(whoosh) and hat_audio(haupt):
        teile += ["-i", whoosh]
        whoosh_idx = idx
        idx += 1

    a_intro = "0:a" if hat_audio(intro) else None
    a_haupt = "1:a" if hat_audio(haupt) else None
    if a_intro is None:
        teile += ["-f", "lavfi", "-t", f"{intro_dur:.2f}", "-i", "anullsrc=r=48000:cl=stereo"]
        a_intro, idx = f"{idx}:a", idx + 1
    if a_haupt is None:
        teile += ["-f", "lavfi", "-t", f"{probe_duration(haupt):.2f}", "-i",
                  "anullsrc=r=48000:cl=stereo"]
        a_haupt, idx = f"{idx}:a", idx + 1

    fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    filter_complex = (
        f"[0:v]scale={W}:{H},setsar=1,format=yuv420p[v0];"
        f"[1:v]scale={W}:{H},setsar=1,format=yuv420p[v1];"
        f"[{a_intro}]{fmt}[a0];[{a_haupt}]{fmt}[a1];"
        "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]"
    )
    ton = "[a]"
    if whoosh_idx is not None:
        # Whoosh beginnt kurz vor der Naht, damit sein Anschwellen auf dem Schnitt liegt
        delay = max(0, int((intro_dur - 0.15) * 1000))
        filter_complex += (
            f";[{whoosh_idx}:a]{fmt},adelay={delay}|{delay}[w];"
            "[a][w]amix=inputs=2:duration=first:normalize=0[aout]"
        )
        ton = "[aout]"
    # loudnorm muss IM Filtergraph haengen: -af laesst sich nicht mit -filter_complex mischen.
    filter_complex += f";{ton}{LOUDNORM},aresample={SR}[aton]"

    subprocess.run(
        ["ffmpeg", "-y", "-v", "error"] + teile +
        ["-filter_complex", filter_complex, "-map", "[v]", "-map", "[aton]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst],
        check=True,
    )
    melde(f"Endfassung mit Intro ({intro_dur:.2f} s)"
          + (" und Whoosh." if whoosh_idx is not None else " (ohne Whoosh).")
          + " Lautheit: loudnorm=I=-14:TP=-1.5:LRA=11, 48 kHz.")
    return True


try:
    intro_gebaut = zusammenfuegen()
except (Exception, SystemExit, subprocess.SubprocessError) as e:
    intro_gebaut = False
    if not intro_fehler:
        intro_fehler = f"Zusammenfuegen fehlgeschlagen: {str(e)[:150]}"
    melde(f"Zusammenfuegen fehlgeschlagen, nehme den Hauptteil ohne Intro: {str(e)[:200]}")
    try:
        normalisiere(haupt, dst)
    except (Exception, SystemExit, subprocess.SubprocessError) as e2:
        melde(f"Normalisieren fehlgeschlagen, kopiere den Hauptteil: {str(e2)[:200]}")
        shutil.copyfile(haupt, dst)

if not os.path.exists(dst):
    raise SystemExit("Endfassung konnte nicht gebaut werden")


def transkript_anfang_10s(woerter, sekunden=10.0, max_zeichen=300):
    """Erste 10 Sekunden gesprochener Text nach dem Intro (Hauptteil), hoechstens 300 Zeichen.

    Die Wortzeiten stammen aus dem Hauptteil (nach dem Intro), Sekunde 0 = Beginn des Hauptteils.
    """
    text = " ".join(str(w.get("word") or "").strip() for w in woerter or []
                    if float(w.get("start") or 0.0) < sekunden)
    text = " ".join(text.split())
    if len(text) > max_zeichen:
        schnitt = text.rfind(" ", 0, max_zeichen + 1)
        text = text[:schnitt] if schnitt > 0 else text[:max_zeichen]
    return text


with open(base + "_info.json", "w", encoding="utf-8") as f:
    json.dump({
        "untertitel": bool(haupt_subtitel),
        "intro_gebaut": bool(intro_gebaut),
        "intro_fehler": (intro_fehler or "")[:200],
        "transkript_anfang": transkript_anfang_10s(words),
    }, f, ensure_ascii=False)
print("fertig:", dst)
