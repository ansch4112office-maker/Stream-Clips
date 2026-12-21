"""Baut die Endfassung eines Gewinner-Clips im Box-Design: Pausen kuerzen, Untertitel, Layout,
Ueberschrift, Intro, Lautheit.

Aufruf: python scripts/finalize.py quelle.mp4 facecam.json ausgabe.mp4

quelle.mp4 ist der geschnittene 16:9-Clip OHNE Layout und Untertitel (trimmed.mp4 aus dem Clip-Job).
Ablauf:
  1. Clip mit dem besten Modell transkribieren (Wortzeiten) -> Pausen kuerzen
  2. Untertitel (.ass) aus den neuen Wortzeiten in Box-Koordinaten (1000x1200)
  3. Hauptteil: Box-Video mit Facecam (560 px) / Gameplay (640 px), Untertitel eingebrannt.
     karte.py setzt das Box-Video auf den 1080x1920-Canvas (BG_FARBE, abgerundete Ecken) und
     brennt die Ueberschrift (FINAL_HOOK_TEXT, sonst FINAL_TITLE) oben ein.
  4. Intro: klassisch 2,5 s ab dem Hoehepunkt, gleiches Box-Layout, ohne Untertitel, mit
     Ueberschrift oben und Whoosh an der Naht; oder als Loop-Intro (Modus "loop"): Intro-Stueck =
     Clip von peak_start bis Clipende, danach Hauptteil von Clipanfang bis genau peak_start. Beim
     Wiederholen springt das Video nahtlos in den Hoehepunkt. Loop nur, wenn peak_start vorhanden
     ist, Clipende minus peak_start zwischen 2 und 5 s liegt und der Hauptteil mindestens 5 s lang
     ist; sonst (oder wenn der Loop-Aufbau scheitert) klassisches Intro bzw. kein Intro.
     peak_start wird dafuer hoechstens 0,5 s auf eine Sprechpause oder ein Satzende gezogen.
  5. Whoosh an der Naht Intro -> Hauptteil, beide Teile zusammenfuegen, Ton auf -14 LUFS normalisieren.
     Am Ende des Hauptteils gibt es kein Fade-out und keine Lautstaerkeabsenkung.

Der Clip kommt bereits geschnitten an (clipschnitt.py in review_clips.py); transkribiert und mit
Untertiteln gerendert wird also das geschnittene Video.

Faellt etwas aus, wird trotzdem eine 1080x1920-Fassung im neuen Design gebaut und im Log gemeldet:
ohne Untertitel geht das Intro weiter, ohne Intro der Rest, ohne karte.py gibt es ein einfaches
Canvas-Layout (dunkler Hintergrund, Box an derselben Stelle).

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
  FINAL_HOOK_TEXT      Ueberschrift auf dem Canvas (aus NAME.json "hook_text").
  FINAL_TITLE          Titel des Clips; wird genommen, wenn kein Hook-Text da ist.
  FINAL_INTRO_PEAK     Start des Hoehepunkts im Clip in Sekunden (aus NAME.json "intro_start").
  FINAL_PEAK_START     peak_start im Clip (aus NAME.json "peak_start"), Grundlage fuer das Loop-Intro.
  FINAL_CLIP_ID        stabile Clip-Kennung (z. B. "<run_id>/<clip>") fuer die Loop-Zufallsentscheidung.
  LOOP_ANTEIL          Anteil der Clips mit Loop-Intro, Standard 0.5 (Hash der Clip-ID).
  FINAL_INTRO          "0" oder "false" baut die Endfassung ohne Intro (Intro-Test).
  FINAL_STREAMER       Streamername, geht als Hotword an Whisper.
  FINAL_SPIEL          Spiel, geht als Hotword an Whisper (aus NAME.json "spiel").
  FINAL_PAUSEN         "0" oder "false" schaltet das Pausenkuerzen ab (Standard: an).
  WHISPER_THREADS      Rechenkerne, Standard: alle

Schreibt zusaetzlich den vollen Hauptteil <clip>_haupt.mp4 als BOX-VIDEO (1000x1200, Untertitel
eingebrannt, ohne Intro, ohne Ueberschrift, ohne Hintergrund, ohne "_final" im Namen, ohne
Whoosh, volle Cliplaenge) fuer das taegliche Ranking. Schlaegt das fehl, bleibt die Endfassung
trotzdem bestehen (das Ranking laesst den Clip dann aus).

Schreibt neben die Endfassung <name>_info.json mit "untertitel", "intro_gebaut" (nur true, wenn
intro.py Erfolg meldete und das Intro wirklich im Video steckt), "intro_modus" ("loop",
"klassisch" oder "kein", immer passend zu dem, was wirklich im Video steckt), "intro_fehler"
(Kurztext oder leer), "peak_start"/"intro_start" (tatsaechlich benutzte Sekunden im Hauptteil)
und "transkript_anfang" (erste 10 Sekunden gesprochener Text nach dem Intro, hoechstens 300 Zeichen).

Endet mit Fehlercode nur, wenn gar kein Video entsteht. daily_publish.py nimmt dann den Clip ohne
Endfassung.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import karte as karte_modul
import layout
import loopintro

src, face_json, dst = sys.argv[1:4]
HERE = os.path.dirname(os.path.abspath(__file__))

MODEL = os.environ.get("FINAL_WHISPER_MODEL", "large-v3-turbo")
LANG = os.environ.get("FINAL_WHISPER_LANG", "de") or None
THREADS = int(os.environ.get("WHISPER_THREADS") or (os.cpu_count() or 2))
HOOK = (os.environ.get("FINAL_HOOK_TEXT") or "").strip()
TITEL = (os.environ.get("FINAL_TITLE") or "").strip()
PEAK = (os.environ.get("FINAL_INTRO_PEAK") or "").strip()
PEAK_START = (os.environ.get("FINAL_PEAK_START") or "").strip()
CLIP_ID = (os.environ.get("FINAL_CLIP_ID") or "").strip()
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

W, H = layout.W, layout.H
SR = 48000
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"
INTRO_LEN = 2.5  # Laenge des klassischen Intros in Sekunden

# Pausen: laenger als PAUSE_MAX wird auf PAUSE_ZIEL gekuerzt, nur wenn es dort leise ist.
PAUSE_MAX = 0.7
PAUSE_ZIEL = 0.25
PAUSE_SCHWELLE_MITTEL = -30.0  # dB, mittlere Lautstaerke in der Pause
PAUSE_SCHWELLE_MAX = -20.0     # dB, lautester Moment in der Pause
PEAK_SCHUTZ = 3.0              # die letzten 3 s vor dem Hoehepunkt bleiben ungeschnitten

tmp = tempfile.mkdtemp()
base = os.path.splitext(dst)[0]
words_json, ass = base + "_words.json", base + ".ass"


def hauptteil_pfad(dst_pfad):
    """Pfad des vollen Hauptteils fuer das Ranking: <clip>_haupt.mp4 ohne "_final"."""
    basis = os.path.splitext(dst_pfad)[0]
    if basis.endswith("_final"):
        basis = basis[:-len("_final")]
    return basis + "_haupt.mp4"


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
    """Kuerzt die leisen Pausen. Gibt (Datei, Wortzeiten, Hoehepunkt, Laenge, Anzahl, Schnitte)."""
    if not PAUSEN_AN or not words or not hat_audio(datei):
        return datei, words, peak, dur, 0, []
    plaene = schnittplaene(datei, words, peak, dur)
    if not plaene:
        melde("Keine Pause zum Kuerzen.")
        return datei, words, peak, dur, 0, []
    ziel = os.path.join(tmp, "ohne_pausen.mp4")
    try:
        schnitte = schneide(datei, ziel, plaene, dur)
    except (Exception, subprocess.SubprocessError) as e:  # noqa: BLE001
        melde(f"Pausen kuerzen fehlgeschlagen, Clip bleibt wie er ist: {str(e)[:200]}")
        return datei, words, peak, dur, 0, []
    if not schnitte:
        return datei, words, peak, dur, 0, []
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
    return ziel, neue, neuer_peak, neu_dur, len(schnitte), schnitte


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
peak_start_quelle = None
if PEAK_START:
    try:
        peak_start_quelle = float(PEAK_START)
    except ValueError:
        peak_start_quelle = None

src, words, peak, dur, n_schnitte, pause_schnitte = pausen_kuerzen(src, words, peak, dur)
# peak_start auf dieselbe (um die gekuerzten Pausen bereinigte) Zeitachse bringen.
if peak_start_quelle is not None:
    peak_start_quelle = zeit_neu(peak_start_quelle, pause_schnitte)
else:
    peak_start_quelle = peak


# ---------- 3. Untertitel und Hauptteil mit Layout ----------
def layout_wert(pfad):
    """Tatsaechliches Layout aus layout.json ("split" mit Facecam, "alt" ohne) oder ""."""
    try:
        with open(pfad, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return ""
    return str(d.get("layout") or "").strip() if isinstance(d, dict) else ""


def untertitel_bauen(woerter, laenge):
    """Schreibt die .ass aus den Wortzeiten; gibt den Pfad zurueck oder None."""
    if not woerter:
        return None
    with open(words_json, "w", encoding="utf-8") as f:
        json.dump({"duration": round(float(laenge), 2), "words": woerter}, f, ensure_ascii=False)
    r = subprocess.run([sys.executable, os.path.join(HERE, "subtitles.py"), words_json, ass])
    if r.returncode != 0 or not os.path.exists(ass):
        melde("Untertitel fehlgeschlagen, Hauptteil ohne Untertitel.")
        return None
    return ass


def box_bauen(quelle, ziel, mit_untertiteln, layout_json, ass_pfad):
    """Baut das 1000x1200-Box-Video (mit Untertiteln, sonst ohne, sonst einfaches Box-Layout).

    Gibt True zurueck, wenn die Untertitel im Box-Video stecken.
    """
    for versuch in dict.fromkeys((bool(mit_untertiteln and ass_pfad), False)):
        try:
            subprocess.run(
                [sys.executable, os.path.join(HERE, "to_split.py"), quelle, ziel, face_json,
                 ass_pfad if versuch else "", layout_json], check=True,
            )
            if not os.path.exists(ziel):
                raise RuntimeError("to_split.py hat kein Box-Video geschrieben")
            if not versuch and mit_untertiteln and ass_pfad:
                melde("Layout ohne Untertitel gebaut (die Untertitel liessen sich nicht einbrennen).")
            return versuch
        except (Exception, SystemExit) as e:
            melde(f"Layout {'mit' if versuch else 'ohne'} Untertitel fehlgeschlagen: "
                  f"{str(e)[:200]}")
    # letzter Ausweg: wenigstens das einfache Box-Layout ohne Facecam-Bereich
    melde("Layout fehlgeschlagen, baue das einfache Box-Layout.")
    try:
        subprocess.run([sys.executable, os.path.join(HERE, "to_vertical.py"), quelle, ziel, "",
                        layout_json], check=True)
        if os.path.exists(ziel):
            return False
        raise RuntimeError("to_vertical.py hat kein Box-Video geschrieben")
    except (Exception, SystemExit) as e:
        melde(f"Einfaches Box-Layout fehlgeschlagen, baue nur die Box: {str(e)[:200]}")
    farbe = layout.hex_ffmpeg(layout.BG_FARBE)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", quelle,
         "-vf", (f"scale={layout.BOX_W}:{layout.BOX_H}:force_original_aspect_ratio=decrease,"
                 f"pad={layout.BOX_W}:{layout.BOX_H}:(ow-iw)/2:(oh-ih)/2:color={farbe},setsar=1"),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", ziel],
        check=True,
    )
    return False


def _karte_mit_ffmpeg(box_pfad, ziel, rahmen_pfad=None):
    """Einfaches Canvas-Layout ohne Ueberschrift: pad auf BG_FARBE, optional mit Rahmen."""
    farbe = layout.hex_ffmpeg(layout.BG_FARBE)
    teile = ["-i", box_pfad]
    if rahmen_pfad:
        teile += ["-i", rahmen_pfad]
        video_filter = (
            f"[0:v]scale={layout.BOX_W}:{layout.BOX_H},setsar=1,"
            f"pad={layout.W}:{layout.H}:{layout.BOX_X}:{layout.BOX_Y}:color={farbe}[bg];"
            "[bg][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
        )
    else:
        video_filter = (
            f"[0:v]scale={layout.BOX_W}:{layout.BOX_H},setsar=1,"
            f"pad={layout.W}:{layout.H}:{layout.BOX_X}:{layout.BOX_Y}:color={farbe},"
            "format=yuv420p[v]"
        )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error"] + teile +
        ["-filter_complex", video_filter, "-map", "[v]", "-map", "0:a?",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
         "-c:a", "copy", "-movflags", "+faststart", ziel],
        check=True,
    )


def karte_bauen(box_pfad, ziel, text):
    """Setzt das Box-Video per karte.py auf den Canvas; Fallbacks bleiben im neuen Design."""
    versuche = [text]
    if str(text or "").strip():
        versuche.append("")
    for titel in versuche:
        try:
            if os.path.exists(ziel):
                os.remove(ziel)
            subprocess.run(
                [sys.executable, os.path.join(HERE, "karte.py"), box_pfad, ziel, str(titel or "")],
                check=True,
            )
            if not os.path.exists(ziel):
                raise RuntimeError("karte.py hat keine Datei geschrieben")
            if titel != text:
                melde("Karte ohne Ueberschrift gebaut (Ueberschrift liess sich nicht einbrennen).")
            return True
        except (Exception, SystemExit) as e:
            melde(f"Karte mit Ueberschrift fehlgeschlagen: {str(e)[:200]}")
    tmp = tempfile.mkdtemp(prefix="karte_ersatz_")
    try:
        rahmen = os.path.join(tmp, "rahmen.png")
        try:
            karte_modul.rahmen_png(rahmen)
        except (Exception, SystemExit) as e:  # noqa: BLE001
            melde(f"Rahmen fehlgeschlagen, Canvas ohne Rahmen: {str(e)[:200]}")
            rahmen = None
        for mit_rahmen in ((True, False) if rahmen else (False,)):
            try:
                if os.path.exists(ziel):
                    os.remove(ziel)
                _karte_mit_ffmpeg(box_pfad, ziel, rahmen if mit_rahmen else None)
                if os.path.exists(ziel):
                    melde("Karte fehlgeschlagen, einfaches Canvas-Layout ohne Ueberschrift gebaut.")
                    return False
            except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
                melde(f"Einfaches Canvas-Layout fehlgeschlagen: {str(e)[:200]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    raise RuntimeError("karte.py und Canvas-Fallback fehlgeschlagen")


def baue_haupt(quelle, woerter, laenge):
    ass_pfad = untertitel_bauen(woerter, laenge)
    ok = box_bauen(quelle, haupt_box, True, haupt_layout, ass_pfad)
    karte_bauen(haupt_box, haupt, text)
    return ok


def baue_intro_klassisch(quelle, peak_wert):
    """Baut das klassische Intro (2,5 s ab peak_wert). Gibt (ok, fehlertext) zurueck."""
    for pfad in (intro, whoosh):
        if os.path.exists(pfad):
            os.remove(pfad)
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, "intro.py"), quelle, face_json,
         f"{peak_wert or 0.0:.2f}", text, intro]
    )
    if r.returncode != 0 or not os.path.exists(intro):
        if os.path.exists(intro):
            os.remove(intro)
        return False, f"intro.py fehlgeschlagen (Rueckgabewert {r.returncode})"
    return True, ""


haupt = os.path.join(tmp, "haupt.mp4")
haupt_box = os.path.join(tmp, "haupt_box.mp4")
haupt_layout = os.path.join(tmp, "haupt_layout.json")
intro = os.path.join(tmp, "intro.mp4")
whoosh = os.path.join(tmp, "intro_whoosh.wav")
text = HOOK or TITEL
haupt_subtitel = False
intro_gebaut = False  # erst true, wenn das Intro wirklich in dst steckt
intro_fehler = ""
intro_modus = "kein"
loop_peak = None
peak_original = peak

# ---------- 4. Intro-Modus waehlen und bauen ----------
if not INTRO_AN:
    intro_fehler = "Intro abgeschaltet"
    melde("Intro abgeschaltet (Intro-Test): die Endfassung kommt ohne Intro.")
elif not text:
    intro_fehler = "kein Hook-Text und kein Titel"
    melde("Kein Hook-Text und kein Titel, kein Intro.")
else:
    if peak is None:
        melde("Kein Hoehepunkt in review.json, Intro ab Clippanfang.")
        peak = 0.0
    intro_modus = "klassisch"
    if CLIP_ID and loopintro.gewuenscht(CLIP_ID):
        basis_peak = peak_start_quelle if peak_start_quelle is not None else peak
        if loopintro.loop_moeglich(basis_peak, dur):
            gezogen = loopintro.snap_peak(basis_peak, words, dur)
            if gezogen is not None and loopintro.loop_moeglich(gezogen, dur):
                loop_peak = gezogen
                intro_modus = "loop"
            else:
                melde("Loop-Intro: peak_start laesst sich nicht passend auf eine Sprechpause ziehen, "
                      "klassisches Intro.")
        else:
            melde(f"Loop-Intro nicht moeglich (peak_start {basis_peak or 0:.1f} s, "
                  f"Rest {dur - (basis_peak or 0):.1f} s), klassisches Intro.")

loop_ok = False
if intro_modus == "loop":
    try:
        main_src = os.path.join(tmp, "loop_haupt.mp4")
        intro_src = os.path.join(tmp, "loop_intro.mp4")
        # Bildgenau an derselben Frame-Grenze teilen: Hauptteil 0..k-1, Intro k..N-1.
        loop_peak = loopintro.teile_an_frame(src, loop_peak, main_src, intro_src)
        if not loopintro.loop_moeglich(loop_peak, dur):
            raise RuntimeError("Frame-Grenze ausserhalb der Loop-Bedingungen")
        haupt_subtitel = baue_haupt(
            main_src, [w for w in words if float(w.get("start") or 0.0) < loop_peak], loop_peak
        )
        if os.path.exists(intro):
            os.remove(intro)
        intro_laenge = probe_duration(intro_src)
        r = subprocess.run(
            [sys.executable, os.path.join(HERE, "intro.py"), intro_src, face_json,
             "0.00", text, intro, f"{intro_laenge:.3f}"]
        )
        if r.returncode != 0 or not os.path.exists(intro):
            raise RuntimeError(f"intro.py fehlgeschlagen (Rueckgabewert {r.returncode})")
        loop_ok = True
    except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
        melde(f"Loop-Intro fehlgeschlagen, es geht mit dem klassischen Intro weiter: {str(e)[:200]}")
        loop_peak = None
        intro_modus = "klassisch"
        for pfad in (intro, whoosh):
            if os.path.exists(pfad):
                os.remove(pfad)

if not loop_ok:
    # Klassischer Weg (unveraendert) oder ohne Intro wie bisher.
    haupt_subtitel = baue_haupt(src, words, dur)
    if INTRO_AN and text:
        ok, fehler = baue_intro_klassisch(src, peak)
        if ok:
            intro_modus = "klassisch"
        else:
            intro_fehler = fehler
            intro_modus = "kein"
            melde(f"Intro fehlgeschlagen ({fehler}), es geht ohne Intro weiter.")

# Tatsaechlich benutzte Zeitmarken fuer _info.json und die Upload-Zeile.
if intro_modus == "loop":
    peak_actual = intro_start_actual = loop_peak
elif intro_modus == "klassisch":
    intro_start_actual = round(min(max(0.0, peak or 0.0), max(0.0, dur - INTRO_LEN)), 2)
    peak_actual = peak_start_quelle if peak_start_quelle is not None else intro_start_actual
else:
    peak_actual = peak_start_quelle
    intro_start_actual = peak_start_quelle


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
    intro_modus = "kein"
    if not intro_fehler:
        intro_fehler = f"Zusammenfuegen fehlgeschlagen: {str(e)[:150]}"
    melde(f"Zusammenfuegen fehlgeschlagen, nehme den Hauptteil ohne Intro: {str(e)[:200]}")
    try:
        normalisiere(haupt, dst)
    except (Exception, SystemExit, subprocess.SubprocessError) as e2:
        melde(f"Normalisieren fehlgeschlagen, kopiere den Hauptteil: {str(e2)[:200]}")
        shutil.copyfile(haupt, dst)

if not intro_gebaut:
    intro_modus = "kein"

if not os.path.exists(dst):
    raise SystemExit("Endfassung konnte nicht gebaut werden")

# Vollen Hauptteil als BOX-VIDEO (1000x1200, Untertitel, ohne Intro, ohne Ueberschrift, ohne
# Hintergrund) fuer das Ranking sichern. Beim Loop-Intro ist haupt_box nur der Teil bis
# peak_start; dafuer wird der volle Clip noch einmal mit Untertiteln als Box gerendert. Fehler
# hier duerfen die Endfassung nicht kaputt machen.
haupt_ranking = hauptteil_pfad(dst)
try:
    if loop_ok:
        voll = os.path.join(tmp, "haupt_voll_box.mp4")
        ass_voll = untertitel_bauen(words, dur)
        box_bauen(src, voll, True, os.path.join(tmp, "haupt_voll_layout.json"), ass_voll)
        shutil.copyfile(voll, haupt_ranking)
    else:
        shutil.copyfile(haupt_box, haupt_ranking)
    melde(f"Hauptteil fuer das Ranking: {haupt_ranking}")
except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
    melde(f"Hauptteil fuer das Ranking fehlgeschlagen: {str(e)[:200]}")
    if os.path.exists(haupt_ranking):
        os.remove(haupt_ranking)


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
        "intro_modus": intro_modus,
        "intro_fehler": (intro_fehler or "")[:200],
        "peak_start": None if peak_actual is None else round(float(peak_actual), 2),
        "intro_start": None if intro_start_actual is None else round(float(intro_start_actual), 2),
        "transkript_anfang": transkript_anfang_10s(words),
        "layout": layout_wert(haupt_layout),
    }, f, ensure_ascii=False)
print("fertig:", dst)
