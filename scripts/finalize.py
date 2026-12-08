"""Baut die Endfassung eines Gewinner-Clips: Intro (2 s vom Hoehepunkt mit Hook-Kasten), dann der
Clip mit Untertiteln und Layout, dazwischen ein kurzer Whoosh.

Aufruf: python scripts/finalize.py quelle.mp4 facecam.json ausgabe.mp4

quelle.mp4 ist der geschnittene 16:9-Clip OHNE Layout und Untertitel (trimmed.mp4 aus dem Clip-Job).
Ablauf:
  1. Clip mit dem besten Modell transkribieren (Wortzeiten) -> Untertitel (.ass)
  2. Hauptteil: Layout oben Facecam (672 px) / unten Gameplay, Untertitel eingebrannt
  3. Intro: 2 s ab dem Hoehepunkt, gleiches Layout, ohne Untertitel, mit weissem Hook-Kasten
  4. Whoosh an der Naht, beide Teile zusammenfuegen

Faellt etwas aus, wird trotzdem eine Fassung gebaut und im Log gemeldet: ohne Untertitel geht das
Intro weiter, ohne Intro der Rest, ganz ohne alles bleibt der geschnittene Clip.

Einstellungen ueber Umgebungsvariablen (alle optional):
  FINAL_WHISPER_MODEL  Standard "large-v3-turbo". Faellt auf "large-v3" und "small" zurueck,
                       falls das Modell nicht geladen werden kann.
  FINAL_WHISPER_LANG   Sprache des Clips. Fehlt die Variable, gilt "de"; ist sie leer, erkennt
                       Whisper die Sprache selbst. daily_publish.py setzt sie pro Clip aus
                       NAME.json ("sprache"), leer bei fehlend/leer/"unbekannt".
  FINAL_HOOK_TEXT      Hook-Satz fuer den Kasten im Intro (aus NAME.json "hook_text").
  FINAL_TITLE          Titel des Clips; wird genommen, wenn kein Hook-Text da ist.
  FINAL_INTRO_PEAK     Start des Hoehepunkts im Clip in Sekunden (aus NAME.json "intro_start").
  WHISPER_THREADS      Rechenkerne, Standard: alle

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
W, H = 1080, 1920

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


# ---------- 1. Untertitel ----------
def untertitel():
    from faster_whisper import WhisperModel  # noqa: E402 - nur hier noetig

    dur = probe_duration(src)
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

    segments, info = model.transcribe(
        src,
        language=LANG,
        vad_filter=True,
        word_timestamps=True,
        condition_on_previous_text=False,
        beam_size=5,
    )
    words = []
    for s in segments:
        for w in s.words or []:
            text = w.word.strip()
            if text:
                words.append({"word": text, "start": round(w.start, 2), "end": round(w.end, 2)})
    print(f"Transkript: {len(words)} Woerter, Sprache {info.language}")

    with open(words_json, "w", encoding="utf-8") as f:
        json.dump({"duration": round(dur, 2), "words": words}, f, ensure_ascii=False)

    subprocess.run([sys.executable, os.path.join(HERE, "subtitles.py"), words_json, ass], check=True)


try:
    untertitel()
except (Exception, SystemExit) as e:
    melde(f"Untertitel fehlgeschlagen, Hauptteil ohne Untertitel: {str(e)[:200]}")
    ass = None


# ---------- 2. Hauptteil mit Layout ----------
def layout(dst_mp4, mit_untertiteln, layout_json):
    import_list = [sys.executable, os.path.join(HERE, "to_split.py"), src, dst_mp4, face_json,
                   ass if mit_untertiteln else "", layout_json]
    subprocess.run(import_list, check=True)


haupt = os.path.join(tmp, "haupt.mp4")
haupt_layout = os.path.join(tmp, "haupt_layout.json")
for mit_untertiteln in (bool(ass), False):
    try:
        layout(haupt, mit_untertiteln, haupt_layout)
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

# ---------- 3. Intro ----------
intro = os.path.join(tmp, "intro.mp4")
whoosh = os.path.join(tmp, "intro_whoosh.wav")
text = HOOK or TITEL
if not text:
    melde("Kein Hook-Text und kein Titel, kein Intro.")
elif not PEAK:
    melde("Kein Hoehepunkt in review.json, Intro ab Clippanfang.")
    PEAK = "0"

if text:
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, "intro.py"), src, face_json, PEAK, text, intro]
    )
    if r.returncode != 0 or not os.path.exists(intro):
        melde(f"Intro fehlgeschlagen (Rueckgabewert {r.returncode}), es geht ohne Intro weiter.")


# ---------- 4. Zusammenfuegen ----------
def zusammenfuegen():
    if not os.path.exists(intro):
        shutil.copyfile(haupt, dst)
        melde("Endfassung ohne Intro (und ohne Whoosh).")
        return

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

    subprocess.run(
        ["ffmpeg", "-y", "-v", "error"] + teile +
        ["-filter_complex", filter_complex, "-map", "[v]", "-map", ton,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst],
        check=True,
    )
    melde(f"Endfassung mit Intro ({intro_dur:.2f} s)"
          + (" und Whoosh." if whoosh_idx is not None else " (ohne Whoosh)."))


try:
    zusammenfuegen()
except (Exception, SystemExit) as e:
    melde(f"Zusammenfuegen fehlgeschlagen, nehme den Hauptteil ohne Intro: {str(e)[:200]}")
    shutil.copyfile(haupt, dst)

if not os.path.exists(dst):
    raise SystemExit("Endfassung konnte nicht gebaut werden")
print("fertig:", dst)
