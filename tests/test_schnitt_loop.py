"""Tests fuer Leerlauf-Schnitte im Clip und das Loop-Intro.

Regeln und Zeitumrechnung mit erfundenen Daten; Schnitt, bildgenaues Teilen, review_clips.py und
finalize.py zusaetzlich mit kurzen ffmpeg-Testvideos (testsrc) bzw. Attrappen.
Kein Netzwerk, keine echten Gemini-/YouTube-Aufrufe.
Aufruf: PATH=/tmp:$PATH python3 -m unittest discover -s tests
"""
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import clipschnitt  # noqa: E402
import loopintro  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
try:  # pytest-Marker fuer langsame Tests; mit unittest bleibt alles normal lauffaehig
    import pytest
    slow = pytest.mark.slow
except ImportError:  # pragma: no cover
    slow = lambda f: f


def probe_dauer(pfad):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", pfad],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def probe_bilder(pfad):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
         "-show_entries", "stream=nb_read_frames", "-of", "json", pfad],
        check=True, capture_output=True, text=True,
    ).stdout
    return int(json.loads(out)["streams"][0]["nb_read_frames"])


def probe_masse(pfad):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", pfad],
        check=True, capture_output=True, text=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    return int(s["width"]), int(s["height"])


class SchnittRegelnTests(unittest.TestCase):
    def test_zeit_neu_und_zeiten_neu(self):
        schnitte = [{"von": 3.0, "bis": 5.0}, {"von": 10.0, "bis": 12.0}]
        self.assertEqual(clipschnitt.zeit_neu(1.0, schnitte), 1.0)
        self.assertEqual(clipschnitt.zeit_neu(4.0, schnitte), 3.0)
        self.assertEqual(clipschnitt.zeit_neu(6.0, schnitte), 4.0)
        self.assertEqual(clipschnitt.zeit_neu(11.0, schnitte), 8.0)
        self.assertEqual(clipschnitt.zeit_neu(13.0, schnitte), 9.0)
        woerter = [
            {"word": "vor", "start": 1.0, "end": 2.0},
            {"word": "weg", "start": 3.5, "end": 4.5},
            {"word": "mitte", "start": 5.5, "end": 6.5},
            {"word": "danach", "start": 12.5, "end": 13.5},
        ]
        neu = clipschnitt.zeiten_neu(woerter, schnitte)
        self.assertEqual([w["word"] for w in neu], ["vor", "mitte", "danach"])
        self.assertEqual((neu[1]["start"], neu[1]["end"]), (3.5, 4.5))
        self.assertEqual((neu[2]["start"], neu[2]["end"]), (8.5, 9.5))

    def test_schnitt_umschalter_standard_an(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SCHNITT", None)
            self.assertTrue(clipschnitt.schnitt_an())
        for wert in ("0", "false", "FALSE", "nein", "no", "aus"):
            with mock.patch.dict(os.environ, {"SCHNITT": wert}):
                self.assertFalse(clipschnitt.schnitt_an(), wert)
        with mock.patch.dict(os.environ, {"SCHNITT": "1"}):
            self.assertTrue(clipschnitt.schnitt_an())

    def test_mindestlaenge_max_zwei_peakschutz_und_letzte_drei_sekunden(self):
        # 40 s, peak bei 20: Schutzbereich 18.5 bis 23.0, letzte 3 s = ab 37
        regeln = clipschnitt.planen([
            {"von": 1.0, "bis": 2.5, "grund": "zu kurz"},        # 1,5 s -> weg
            {"von": 4.0, "bis": 6.5, "grund": "Warten"},         # gueltig
            {"von": 18.0, "bis": 21.0, "grund": "am Peak"},      # Schutz -> weg
            {"von": 26.0, "bis": 28.5, "grund": "Stille"},       # gueltig
            {"von": 30.0, "bis": 32.5, "grund": "dritter"},      # max 2 -> weg
            {"von": 37.2, "bis": 39.8, "grund": "Ende"},         # letzte 3 s -> weg
        ], laenge=40.0, peak=20.0)
        self.assertEqual([(c["von"], c["bis"], c["grund"]) for c in regeln],
                         [(4.0, 6.5, "Warten"), (26.0, 28.5, "Stille")])

    def test_restlaenge_mindestens_8(self):
        # 11 s Rest nach einem Schnitt von 3,5 s = 7,5 -> verwerfen
        self.assertEqual(clipschnitt.planen([{"von": 1.0, "bis": 4.5, "grund": "x"}],
                                           laenge=11.0, peak=None), [])
        # 8,0 s Rest ist erlaubt
        bleibt = clipschnitt.planen([{"von": 1.0, "bis": 4.0, "grund": "x"}],
                                    laenge=11.0, peak=None)
        self.assertEqual(len(bleibt), 1)

    def test_grenzen_rasten_auf_wortgrenzen_ein(self):
        woerter = [
            {"word": "a", "start": 1.0, "end": 2.0},
            {"word": "b", "start": 2.5, "end": 3.5},
            {"word": "c", "start": 6.0, "end": 7.0},
            {"word": "d", "start": 9.0, "end": 10.0},
        ]
        # von 1,8 -> 2,0; bis 6,2 -> 6,0 (Wortgrenze statt mitten im Wort)
        regeln = clipschnitt.planen([{"von": 1.8, "bis": 6.2, "grund": "Fuellplaudern"}],
                                    laenge=20.0, peak=None, woerter=woerter)
        self.assertEqual(len(regeln), 1)
        self.assertEqual((regeln[0]["von"], regeln[0]["bis"]), (2.0, 6.0))
        # Nach dem Einrasten zu kurz (3,5 bis 4,0 -> 2,5 bis 3,5 = 1 s) -> verworfen
        self.assertEqual(clipschnitt.planen([{"von": 3.5, "bis": 4.0, "grund": "x"}],
                                            laenge=20.0, peak=None, woerter=woerter), [])

    def test_ueberlappende_schnitte_werden_zusammengefasst(self):
        regeln = clipschnitt.planen([
            {"von": 2.0, "bis": 4.0, "grund": "Warten"},
            {"von": 3.0, "bis": 5.0, "grund": "Stille"},
        ], laenge=30.0, peak=None)
        self.assertEqual(len(regeln), 1)
        self.assertEqual((regeln[0]["von"], regeln[0]["bis"]), (2.0, 5.0))


class LoopIntroTests(unittest.TestCase):
    def test_gewuenscht_stabil_und_anteil(self):
        self.assertEqual(loopintro.gewuenscht("500/clip", anteil=0.5),
                         loopintro.gewuenscht("500/clip", anteil=0.5))
        for clip_id in ("a", "b", "500/1_demo", "999/7_clip"):
            self.assertFalse(loopintro.gewuenscht(clip_id, anteil=0.0))
            self.assertTrue(loopintro.gewuenscht(clip_id, anteil=1.0))
        treffer = sum(1 for i in range(400) if loopintro.gewuenscht(f"500/{i}", anteil=0.5))
        self.assertGreater(treffer, 140)
        self.assertLess(treffer, 260)
        with mock.patch.dict(os.environ, {"LOOP_ANTEIL": "0.25"}):
            self.assertEqual(loopintro.anteil_wert(), 0.25)
        with mock.patch.dict(os.environ, {"LOOP_ANTEIL": "quatsch"}):
            self.assertEqual(loopintro.anteil_wert(), 0.5)
        with mock.patch.dict(os.environ, {"LOOP_ANTEIL": "7"}):
            self.assertEqual(loopintro.anteil_wert(), 1.0)

    def test_loop_moeglich(self):
        self.assertTrue(loopintro.loop_moeglich(10.0, 14.0))    # 4 s Nachlauf
        self.assertTrue(loopintro.loop_moeglich(10.0, 12.0))    # genau 2 s
        self.assertTrue(loopintro.loop_moeglich(10.0, 15.0))    # genau 5 s
        self.assertFalse(loopintro.loop_moeglich(10.0, 11.9))   # 1,9 s zu kurz
        self.assertFalse(loopintro.loop_moeglich(10.0, 15.1))   # 5,1 s zu lang
        self.assertTrue(loopintro.loop_moeglich(5.0, 8.0))      # Hauptteil genau 5 s
        self.assertFalse(loopintro.loop_moeglich(4.9, 8.0))     # Hauptteil unter 5 s
        self.assertTrue(loopintro.loop_moeglich(7.9, 11.0))
        self.assertTrue(loopintro.loop_moeglich(6.0, 11.0))     # peak 6 s, Laenge 11 s, Nachlauf 5 s
        self.assertFalse(loopintro.loop_moeglich(None, 14.0))

    def test_snap_peak_auf_satzende_oder_pause_max_halbe_sekunde(self):
        woerter = [
            {"word": "Hallo", "start": 8.0, "end": 8.4},
            {"word": "Ende.", "start": 8.6, "end": 9.0},
            {"word": "Weiter", "start": 9.5, "end": 10.0},
        ]
        # 9,2 -> naechstes Satzende 9,0 (0,2 s Versatz)
        self.assertEqual(loopintro.snap_peak(9.2, woerter, 13.0), 9.0)
        # 9,4 -> Wortanfang nach der Pause 9,5 ist naeher (0,1 s) als das Satzende 9,0
        self.assertEqual(loopintro.snap_peak(9.4, woerter, 13.0), 9.5)
        # 9,45 -> weiterhin hoechstens 0,5 s Versatz
        self.assertEqual(loopintro.snap_peak(9.45, woerter, 13.0), 9.5)
        # 9,6 -> 9,0 ist 0,6 weg; Wortanfang nach Pause 9,5 ist 0,1 weg -> 9,5
        self.assertEqual(loopintro.snap_peak(9.6, woerter, 13.0), 9.5)
        # 5,0 -> kein Kandidat in 0,5 s -> unveraendert
        self.assertEqual(loopintro.snap_peak(5.0, woerter, 13.0), 5.0)
        self.assertIsNone(loopintro.snap_peak(None, woerter, 13.0))

    def test_snap_peak_zieht_nicht_mitten_in_ein_wort(self):
        woerter = [{"word": "Wort", "start": 9.0, "end": 10.0},
                   {"word": "naechstes", "start": 10.05, "end": 10.8}]
        # 9,6 liegt mitten im Wort; naechste Pause ist das Wortende 10,0 (0,4 s)
        self.assertEqual(loopintro.snap_peak(9.6, woerter, 14.0), 10.0)


@slow
@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe nicht im PATH")
class FfmpegTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _video(self, name="src.mp4", dauer=10, rate=25):
        pfad = os.path.join(self.dir, name)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate={rate}:duration={dauer}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={dauer}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest", pfad,
        ], check=True)
        return pfad

    def test_schnitt_anwenden_mit_testsrc(self):
        src = self._video(dauer=10)
        dst = os.path.join(self.dir, "geschnitten.mp4")
        clipschnitt.anwenden(src, dst, [{"von": 3.0, "bis": 5.0}], laenge=10.0)
        self.assertAlmostEqual(probe_dauer(dst), 8.0, delta=0.25)
        self.assertTrue(clipschnitt.hat_audio(dst))
        # Ton an der Schnittstelle ist nicht still (keine Luecke, kein Absturz)
        r = subprocess.run(
            ["ffmpeg", "-v", "info", "-ss", "2.8", "-t", "0.4", "-i", dst, "-vn",
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True,
        )
        self.assertIn("mean_volume", r.stderr)
        mittel = float(r.stderr.split("mean_volume:")[1].split("dB")[0])
        self.assertGreater(mittel, -45.0)

    def test_teile_an_frame_ist_bildgenau(self):
        src = self._video(dauer=10, rate=25)
        haupt, intro = os.path.join(self.dir, "haupt.mp4"), os.path.join(self.dir, "intro.mp4")
        t = loopintro.teile_an_frame(src, 4.03, haupt, intro)
        self.assertEqual(t, 4.04)  # 4,03 * 25 = 100,75 -> Frame 101 -> 101/25
        self.assertAlmostEqual(probe_dauer(haupt), 4.04, delta=0.12)
        self.assertAlmostEqual(probe_dauer(intro), 5.96, delta=0.12)
        # Beide Teile zusammen ergeben wieder alle 250 Bilder (0..100 und 101..249)
        self.assertEqual(probe_bilder(haupt) + probe_bilder(intro), 250)


def _fake_whisper_lib(wurzel, woerter):
    lib = os.path.join(wurzel, "lib")
    os.makedirs(lib, exist_ok=True)
    inhalt = f'''
class _W:
    def __init__(self, word, start, end):
        self.word, self.start, self.end = word, start, end
class _S:
    def __init__(self, words):
        self.words = words
class _Info:
    language = "de"
WOERTER = {woerter!r}
class WhisperModel:
    def __init__(self, *a, **k):
        pass
    def transcribe(self, *a, **k):
        return [_S([_W(w, s, e) for w, s, e in WOERTER])], _Info()
'''
    with open(os.path.join(lib, "faster_whisper.py"), "w", encoding="utf-8") as f:
        f.write(inhalt)
    return lib


@slow
@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe nicht im PATH")
class FinalizeLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_finalize_loop_mit_testsrc(self):
        src = os.path.join(self.dir, "quelle.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=12",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest", src,
        ], check=True)
        woerter = [("Wort", round(i * 0.5, 2), round(i * 0.5 + 0.4, 2)) for i in range(16)]
        woerter.append(("Ende.", 8.0, 8.4))
        woerter += [("Wort", round(8.9 + i * 0.5, 2), round(9.3 + i * 0.5, 2))
                    for i in range(6) if 9.3 + i * 0.5 <= 11.9]
        lib = _fake_whisper_lib(self.dir, woerter)
        face = os.path.join(self.dir, "facecam.json")
        with open(face, "w", encoding="utf-8") as f:
            json.dump({"found": False, "reason": "Test"}, f)
        dst = os.path.join(self.dir, "end.mp4")
        env = dict(os.environ)
        env.update({
            "PYTHONPATH": lib + os.pathsep + env.get("PYTHONPATH", ""),
            "FINAL_WHISPER_LANG": "de", "FINAL_PAUSEN": "0",
            "FINAL_INTRO": "1", "FINAL_HOOK_TEXT": "Das wird laut",
            "FINAL_INTRO_PEAK": "8.6", "FINAL_PEAK_START": "8.6",
            "FINAL_CLIP_ID": "500/1_demo", "LOOP_ANTEIL": "1",
        })
        r = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "finalize.py"), src, face, dst],
            capture_output=True, text=True, env=env, cwd=self.dir, timeout=240,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.splitext(dst)[0] + "_info.json", encoding="utf-8") as f:
            info = json.load(f)
        self.assertEqual(info["intro_modus"], "loop")
        self.assertTrue(info["intro_gebaut"])
        self.assertEqual(info["intro_fehler"], "")
        self.assertEqual(info["peak_start"], 8.4)  # von 8,6 auf Satzende 8,4 gezogen
        self.assertAlmostEqual(probe_dauer(dst), 12.0, delta=0.6)
        self.assertEqual(probe_masse(dst), (1080, 1920))
        # Das Ranking-Artefakt ist das volle Box-Video (1000x1200, volle Cliplaenge).
        haupt_ranking = os.path.join(self.dir, "end_haupt.mp4")
        self.assertTrue(os.path.exists(haupt_ranking), r.stdout)
        self.assertEqual(probe_masse(haupt_ranking), (1000, 1200))
        self.assertAlmostEqual(probe_dauer(haupt_ranking), 12.0, delta=0.5)
        # Loop: genauso viele Bilder wie die Quelle (Intro + Hauptteil teilen die Frames exakt).
        self.assertEqual(probe_bilder(dst), probe_bilder(src))
        # Am Ende des Hauptteils kein Fade-out: der Ton ist in den letzten 0,4 s noch da.
        rr = subprocess.run(
            ["ffmpeg", "-v", "info", "-ss", "11.4", "-t", "0.4", "-i", dst, "-vn",
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True,
        )
        mittel = float(rr.stderr.split("mean_volume:")[1].split("dB")[0])
        self.assertGreater(mittel, -45.0)

    def test_loop_fehler_faellt_auf_klassisch_zurueck_mit_attrappen(self):
        bin_dir = os.path.join(self.dir, "bin")
        os.makedirs(bin_dir)
        ffprobe = f"""#!{sys.executable}
import json, sys
a = " ".join(sys.argv[1:])
if "width,height" in a:
    print(json.dumps({{"streams": [{{"width": 1920, "height": 1080}}]}}))
elif "avg_frame_rate" in a:
    print(json.dumps({{"streams": [{{"avg_frame_rate": "30/1", "r_frame_rate": "30/1"}}]}}))
elif "format=duration" in a:
    print(json.dumps({{"format": {{"duration": "30.0"}}}}))
elif "select_streams a" in a:
    print("0")
else:
    print("{{}}")
"""
        ffmpeg = f"""#!{sys.executable}
import sys
if "trim=end_frame=" in " ".join(sys.argv[1:]):
    sys.exit(1)  # Loop-Teilen scheitert absichtlich
with open(sys.argv[-1], "wb") as f:
    f.write(b"fake-media")
"""
        for name, text in (("ffprobe", ffprobe), ("ffmpeg", ffmpeg)):
            pfad = os.path.join(bin_dir, name)
            with open(pfad, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(pfad, os.stat(pfad).st_mode | stat.S_IEXEC)
        woerter = [("Hallo", round(i * 0.4, 2), round(i * 0.4 + 0.3, 2))
                   for i, _ in enumerate(["a"] * 28)]
        lib = _fake_whisper_lib(self.dir, woerter)
        src = os.path.join(self.dir, "quelle.mp4")
        face = os.path.join(self.dir, "facecam.json")
        dst = os.path.join(self.dir, "end.mp4")
        with open(src, "wb") as f:
            f.write(b"video")
        with open(face, "w", encoding="utf-8") as f:
            f.write('{"found": false}')

        def lauf(peak):
            for p in (dst, os.path.splitext(dst)[0] + "_info.json"):
                if os.path.exists(p):
                    os.remove(p)
            env = dict(os.environ)
            env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
            env["PYTHONPATH"] = lib + os.pathsep + env.get("PYTHONPATH", "")
            env.update({
                "FINAL_WHISPER_LANG": "de", "FINAL_PAUSEN": "0", "FINAL_INTRO": "1",
                "FINAL_HOOK_TEXT": "Hook", "FINAL_INTRO_PEAK": str(peak),
                "FINAL_PEAK_START": str(peak), "FINAL_CLIP_ID": "500/1_demo",
                "LOOP_ANTEIL": "1",
            })
            r = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "finalize.py"), src, face, dst],
                capture_output=True, text=True, env=env, cwd=self.dir, timeout=120,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            with open(os.path.splitext(dst)[0] + "_info.json", encoding="utf-8") as f:
                return json.load(f), r.stdout

        info, ausgabe = lauf(27.0)  # Loop gewaehlt, Teilen scheitert -> klassisches Intro
        self.assertIn("Loop-Intro fehlgeschlagen", ausgabe)
        self.assertTrue(info["intro_gebaut"])
        self.assertEqual(info["intro_modus"], "klassisch")
        self.assertEqual(info["intro_fehler"], "")

        info2, ausgabe2 = lauf(29.0)  # Rest 1 s < 2 s: Loop-Voraussetzung fehlt
        self.assertIn("Loop-Intro nicht moeglich", ausgabe2)
        self.assertTrue(info2["intro_gebaut"])
        self.assertEqual(info2["intro_modus"], "klassisch")


@slow
@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe nicht im PATH")
class ReviewSchnittTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _lauf(self, schnitt_an, antwort_aenderung=None, transcript=None,
              clip_start="2", clip_end="18", dauer=20):
        raw = os.path.join(self.dir, f"raw_{dauer}.mp4")
        if not os.path.exists(raw):
            subprocess.run([
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=25:duration={dauer}",
                "-f", "lavfi", "-i", f"sine=frequency=440:duration={dauer}",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "96k", "-shortest",
                raw,
            ], check=True)
        latest = os.path.join(self.dir, "latest.json")
        with open(latest, "w", encoding="utf-8") as f:
            json.dump({
                "language": "de",
                "transcript": transcript if transcript is not None else [
                    {"start": 2.0, "end": 5.0, "text": "Hallo zusammen"},
                    {"start": 9.0, "end": 12.0, "text": "Und dann passiert es"},
                    {"start": 12.0, "end": 17.0, "text": "Alle lachen"},
                ],
                "words": [],
            }, f)
        antwort = {
            "keep": True, "score": 9, "kind": "action", "spiel": "", "event": "",
            "situations_tag": "Action", "title": "demo: Test", "hook_text": "Hook",
            "peak_start": 10.0, "start": 2.0, "end": 18.0, "start_langweilig": False,
            "braucht_ueberlaenge": False,
            "schnitte": [{"von": 3.0, "bis": 5.5, "grund": "Warten"}],
            "hook": 8, "verstaendlich": 8, "pointe": 8, "emotion": 8, "reason": "Test",
        }
        if antwort_aenderung:
            antwort.update(antwort_aenderung)
        lib = os.path.join(self.dir, "lib")
        os.makedirs(lib, exist_ok=True)
        with open(os.path.join(lib, "gemini.py"), "w", encoding="utf-8") as f:
            f.write(f"""
ANTWORT = {antwort!r}
def ask(parts, schema, **kw):
    return ANTWORT
def video_part(pfad):
    return {{"video": pfad}}
""")
        env = dict(os.environ)
        env["PYTHONPATH"] = lib + os.pathsep + env.get("PYTHONPATH", "")
        env.update({
            "SEG_START_SEC": "0", "CLIP_START_SEC": clip_start, "CLIP_END_SEC": clip_end,
            "CLIP_TITLE": "demo: Test", "CLIP_KIND": "action", "SCHNITT": "1" if schnitt_an else "0",
            "TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": "", "VOD_ID": "", "VOD_URL": "",
        })
        review = os.path.join(self.dir, "review.json")
        out_mp4 = os.path.join(self.dir, "trimmed.mp4")
        # review_clips.py ueber runpy starten, damit das gefaelschte gemini-Modul in lib
        # Vorrang vor scripts/gemini.py hat (kein echter Gemini-Aufruf).
        skript = os.path.join(SCRIPTS, "review_clips.py")
        starter = (
            "import runpy, sys\n"
            f"sys.path.insert(0, {SCRIPTS!r})\n"
            f"sys.path.insert(0, {lib!r})\n"
            f"sys.argv = [{skript!r}] + sys.argv[1:]\n"
            f"runpy.run_path({skript!r}, run_name='__main__')\n"
        )
        r = subprocess.run(
            [sys.executable, "-c", starter, raw, latest, review, out_mp4],
            capture_output=True, text=True, env=env, cwd=self.dir, timeout=180,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(review, encoding="utf-8") as f:
            return json.load(f), out_mp4

    def test_review_schneidet_und_rechnet_zeiten_um(self):
        daten, mp4 = self._lauf(True)
        self.assertEqual(daten["schnitte"], [{"von": 1.0, "bis": 3.5, "grund": "Warten"}])
        self.assertEqual(daten["laenge_vor_schnitt"], 16.0)
        self.assertEqual(daten["laenge_nach_schnitt"], 13.5)
        self.assertEqual(daten["laenge"], 13.5)
        # peak_start 10 s im Video - Clipstart 2 s = 8 s; Schnitt 1..3,5 s liegt davor -> 5,5 s
        self.assertEqual(daten["peak_start"], 5.5)
        self.assertEqual(daten["intro_start"], 5.5)
        self.assertEqual(daten["intro_start_abs"], 7.5)
        self.assertAlmostEqual(probe_dauer(mp4), 13.5, delta=0.3)

    def test_schnitt_abgeschaltet_bleibt_ungeschnitten(self):
        daten, mp4 = self._lauf(False)
        self.assertEqual(daten["schnitte"], [])
        self.assertEqual(daten["laenge_vor_schnitt"], 16.0)
        self.assertEqual(daten["laenge_nach_schnitt"], 16.0)
        self.assertEqual(daten["peak_start"], 8.0)
        self.assertAlmostEqual(probe_dauer(mp4), 16.0, delta=0.3)

    def test_vorlauf_kuerzen_hoechstens_acht_moeglichst_nah_an_sechs(self):
        # Segmentanfang 14,2 liegt zwischen peak-8 (12) und peak-4 (16), nah an peak-6 (14).
        daten, _ = self._lauf(
            False,
            antwort_aenderung={"peak_start": 20.0, "start": 0.0, "end": 34.0, "schnitte": []},
            transcript=[
                {"start": 0.0, "end": 4.0, "text": "Anfang"},
                {"start": 5.0, "end": 8.0, "text": "Fuell"},
                {"start": 14.2, "end": 17.0, "text": "Aufbau"},
                {"start": 20.0, "end": 24.0, "text": "Pointe"},
                {"start": 28.0, "end": 31.0, "text": "Danach"},
            ],
            clip_start="0", clip_end="34", dauer=40,
        )
        vorlauf = 20.0 - daten["start_rel"]
        self.assertLessEqual(vorlauf, 8.0)
        self.assertAlmostEqual(vorlauf, 6.0, delta=0.5)
        self.assertEqual(daten["start_rel"], 14.2)
        self.assertEqual(daten["end_rel"], 28.0)  # peak + MAX_NACHLAUF, kein Satzende 25..28
        # Ohne passenden Segmentanfang: genau peak - MAX_VORLAUF (8 s).
        daten, _ = self._lauf(
            False,
            antwort_aenderung={"peak_start": 20.0, "start": 0.0, "end": 34.0, "schnitte": []},
            transcript=[
                {"start": 0.0, "end": 4.0, "text": "Anfang"},
                {"start": 8.0, "end": 12.0, "text": "Fuell"},
                {"start": 20.0, "end": 24.0, "text": "Pointe"},
                {"start": 28.0, "end": 31.0, "text": "Danach"},
            ],
            clip_start="0", clip_end="34", dauer=40,
        )
        self.assertEqual(daten["start_rel"], 12.0)
        self.assertLessEqual(20.0 - daten["start_rel"], 8.0)

    def test_nachlauf_kuerzen_hoechstens_acht_und_mindestens_min_laenge(self):
        daten, _ = self._lauf(
            False,
            antwort_aenderung={"peak_start": 10.0, "start": 0.0, "end": 26.0, "schnitte": []},
            transcript=[
                {"start": 0.0, "end": 3.0, "text": "Anfang"},
                {"start": 4.0, "end": 9.0, "text": "Aufbau"},
                {"start": 10.0, "end": 12.0, "text": "Pointe"},
                {"start": 13.0, "end": 15.0, "text": "Satz eins"},
                {"start": 15.5, "end": 17.0, "text": "Satz zwei"},
                {"start": 20.0, "end": 24.0, "text": "Danach"},
            ],
            clip_start="0", clip_end="26", dauer=32,
        )
        self.assertLessEqual(daten["end_rel"], 18.0)  # peak 10 + MAX_NACHLAUF 8
        self.assertEqual(daten["end_rel"], 17.0)  # letztes Satzende zwischen 15 und 18
        self.assertGreaterEqual(daten["laenge"], 10.0)  # MIN_LEN
        # Wuerde das Kuerzen den Clip unter MIN_LEN druecken, bleibt das Ende stehen.
        daten, _ = self._lauf(
            False,
            antwort_aenderung={"peak_start": 12.0, "start": 11.0, "end": 21.0, "schnitte": []},
            transcript=[
                {"start": 0.0, "end": 3.0, "text": "Anfang"},
                {"start": 11.0, "end": 14.0, "text": "Aufbau"},
                {"start": 14.5, "end": 16.0, "text": "Pointe"},
                {"start": 20.0, "end": 21.0, "text": "Ende"},
            ],
            clip_start="11", clip_end="21", dauer=22,
        )
        self.assertEqual(daten["end_rel"], 21.0)
        self.assertGreaterEqual(daten["laenge"], 10.0)


if __name__ == "__main__":
    unittest.main()
