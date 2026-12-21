"""Tests fuer das neue Box-Design (Teil 1 Clips, Teil 2 Ranking).

Geometrie, Ueberschrift, Rahmen und Ranking-Formatpruefung laufen ohne Medien.
Die Kette to_split -> karte -> Intro -> Ranking wird zusaetzlich mit echten, selbst
erzeugten ffmpeg-Testvideos (testsrc2, 16:9, mit Ton) geprueft. Kein Netzwerk, keine
echten Gemini-/YouTube-Aufrufe.

Vorschaubilder: Ist VORSCHAU_ORDNER gesetzt, landen die PNGs dort; sonst im Temp-Ordner.
Aufruf: PATH=/tmp:$PATH python3 -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import karte  # noqa: E402
import layout  # noqa: E402
import ranking  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
try:  # pytest-Marker fuer langsame Tests; mit unittest bleibt alles normal lauffaehig
    import pytest
    slow = pytest.mark.slow
except ImportError:  # pragma: no cover
    slow = lambda f: f
try:
    from PIL import Image
except ImportError:  # pragma: no cover - Pillow fehlt
    Image = None


def probe_masse(pfad):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "json", pfad],
        check=True, capture_output=True, text=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    return int(s["width"]), int(s["height"])


def probe_dauer(pfad):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "json", pfad],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def hat_audio(pfad):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
         "-of", "csv=p=0", pfad],
        capture_output=True, text=True,
    )
    return bool(out.stdout.strip())


class GeometrieTests(unittest.TestCase):
    def test_box_und_freie_bereiche(self):
        self.assertEqual(layout.BG_FARBE, "#0D0D0D")
        self.assertEqual((layout.W, layout.H), (1080, 1920))
        self.assertEqual((layout.BOX_X, layout.BOX_Y), (40, 380))
        self.assertEqual((layout.BOX_W, layout.BOX_H, layout.BOX_RADIUS), (1000, 1200, 44))
        self.assertEqual((layout.BOX_FACE_H, layout.BOX_GAME_H), (560, 640))
        self.assertGreaterEqual(layout.BOX_X, 0)
        self.assertGreaterEqual(layout.BOX_Y, 0)
        self.assertLessEqual(layout.BOX_X + layout.BOX_W, layout.W)
        self.assertLessEqual(layout.BOX_Y + layout.BOX_H, layout.H)
        self.assertEqual(layout.BOX_Y + layout.BOX_H, 1580)
        self.assertEqual(layout.FREI_UNTEN, 340)
        self.assertEqual(layout.H - 1580, 340)

    def test_ranking_box_endet_bei_1564_und_bleibt_frei(self):
        self.assertEqual(ranking.RANKING_HINTERGRUND, "#0D0D0D")
        self.assertEqual((ranking.RANKING_BOX_X, ranking.RANKING_BOX_Y), (180, 700))
        self.assertEqual((ranking.RANKING_BOX_W, ranking.RANKING_BOX_H), (720, 864))
        self.assertEqual(ranking.RANKING_BOX_W / layout.BOX_W, 0.72)
        self.assertEqual(ranking.RANKING_BOX_H / layout.BOX_H, 0.72)
        self.assertEqual(ranking.RANKING_BOX_ENDE_Y, 1564)
        self.assertEqual(ranking.RANKING_BOX_Y + ranking.RANKING_BOX_H, 1564)
        self.assertLessEqual(ranking.RANKING_BOX_X + ranking.RANKING_BOX_W, layout.W)
        self.assertLessEqual(ranking.RANKING_BOX_ENDE_Y, layout.H)
        self.assertEqual(ranking.RANKING_BOX_RADIUS, 32)
        # Letzte Listenzeile bleibt oberhalb der Clip-Box.
        letzte_y = ranking.RANKING_LISTE_Y + 4 * ranking.RANKING_ZEILEN_ABSTAND
        self.assertLess(letzte_y + ranking.RANKING_ZAHL_PX, ranking.RANKING_BOX_Y)


class UeberschriftTests(unittest.TestCase):
    def test_kurzer_text_bleibt_gross_und_gemischt(self):
        groesse, zeilen = layout.kopfzeile_layout("Das wird heute laut")
        self.assertEqual(groesse, 76)
        self.assertEqual(zeilen, ["Das wird heute laut"])
        self.assertNotEqual(zeilen[0], zeilen[0].upper())

    @slow
    def test_lange_texte_hoechstens_zwei_zeilen_und_960_breit(self):
        texte = [
            "Ein langer Hook Titel der in zwei Zeilen umbrechen soll",
            "Das ist ein sehr langer Hook Satz der auf keinen Fall in eine einzige Zeile passt "
            "und trotzdem vollstaendig bleiben soll",
            "A" * 200,
            "Superkalifragilistischexpialigetisch riesiger Titel hier",
            "Wort " * 40,
        ]
        for text in texte:
            with self.subTest(text=text[:30]):
                groesse, zeilen = layout.kopfzeile_layout(text)
                self.assertGreaterEqual(groesse, 52)
                self.assertLessEqual(groesse, 76)
                self.assertGreaterEqual(len(zeilen), 1)
                self.assertLessEqual(len(zeilen), 2)
                for zeile in zeilen:
                    self.assertLessEqual(layout.text_breite(zeile, groesse), 960)
                    self.assertTrue(zeile)

    @slow
    def test_zu_langer_text_wird_nur_als_notloesung_gekuerzt(self):
        lang = "Ein sehr langer Text " * 12
        groesse, zeilen = layout.kopfzeile_layout(lang)
        self.assertEqual(groesse, 52)
        self.assertTrue(any("…" in z for z in zeilen))
        self.assertLessEqual(len(zeilen), 2)
        for zeile in zeilen:
            self.assertLessEqual(layout.text_breite(zeile, groesse), 960)

    def test_leerer_text_keine_ueberschrift(self):
        self.assertEqual(layout.kopfzeile_layout("   "), (76, []))
        self.assertEqual(layout.kopfzeile_ass(""), "")

    def test_ass_oben_links_mit_montserrat(self):
        ass = layout.kopfzeile_ass("Das wird laut")
        self.assertIn("PlayResX: 1080", ass)
        self.assertIn("PlayResY: 1920", ass)
        self.assertIn("Montserrat ExtraBold", ass)
        self.assertIn("\\an7\\pos(52,170)", ass)
        self.assertIn("}Das wird laut", ass)
        self.assertNotIn("DAS WIRD LAUT", ass)


@unittest.skipUnless(Image is not None, "Pillow fehlt")
class RahmenTests(unittest.TestCase):
    def test_rahmen_ecken_bg_mitte_transparent(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfad = os.path.join(tmp, "rahmen.png")
            karte.rahmen_png(pfad)
            bild = Image.open(pfad)
            self.assertEqual(bild.size, (1080, 1920))
            self.assertEqual(bild.mode, "RGBA")
            bg = (13, 13, 13, 255)
            self.assertEqual(bild.getpixel((0, 0)), bg)
            # Ecke der Box liegt ausserhalb des abgerundeten Fensters -> BG_FARBE.
            self.assertEqual(bild.getpixel((layout.BOX_X + 1, layout.BOX_Y + 1)), bg)
            # Mitte des Fensters ist transparent.
            self.assertEqual(bild.getpixel((540, 980))[3], 0)
            self.assertEqual(bild.getpixel((layout.BOX_X + 50, layout.BOX_Y + 50))[3], 0)
            # Untere 340 px bleiben deckend frei.
            self.assertEqual(bild.getpixel((540, 1700)), bg)
            self.assertEqual(bild.getpixel((540, layout.BOX_Y + layout.BOX_H + 2)), bg)

    def test_ranking_rahmen_720x864_bei_180_700(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfad = os.path.join(tmp, "ranking_rahmen.png")
            karte.rahmen_png(pfad, ranking.RANKING_BOX_X, ranking.RANKING_BOX_Y,
                             ranking.RANKING_BOX_W, ranking.RANKING_BOX_H,
                             ranking.RANKING_BOX_RADIUS, ranking.RANKING_HINTERGRUND)
            bild = Image.open(pfad)
            bg = (13, 13, 13, 255)
            self.assertEqual(bild.getpixel((0, 0)), bg)
            self.assertEqual(bild.getpixel((181, 701)), bg)
            self.assertEqual(bild.getpixel((540, 1100))[3], 0)
            self.assertEqual(bild.getpixel((540, 1566)), bg)
            self.assertEqual(bild.getpixel((540, 1800)), bg)


@slow
@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe fehlen")
class RankingFormatTests(unittest.TestCase):
    def _video(self, pfad, breite, hoehe):
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
             "-i", f"color=c=black:s={breite}x{hoehe}:r=30:d=0.4",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", pfad],
            check=True,
        )

    def test_video_pruefen_lehnt_1080x1920_ab_und_nimmt_1000x1200_an(self):
        with tempfile.TemporaryDirectory() as tmp:
            alt = os.path.join(tmp, "alt.mp4")
            neu = os.path.join(tmp, "neu.mp4")
            self._video(alt, 1080, 1920)
            self._video(neu, layout.BOX_W, layout.BOX_H)
            clip_alt = {"clip_id": "1/a", "haupt_artefakt": "a", "run_id": "1", "clip": "a"}
            clip_neu = {"clip_id": "1/b", "haupt_artefakt": "b", "run_id": "1", "clip": "b"}
            with mock.patch.object(ranking, "hole_video", return_value=alt):
                ausgabe = io.StringIO()
                with contextlib.redirect_stdout(ausgabe):
                    self.assertFalse(ranking.video_pruefen(clip_alt, tmp))
                self.assertIn("1080x1920", ausgabe.getvalue())
                self.assertIn("altes Format", ausgabe.getvalue())
                self.assertNotIn("_video_pfad", clip_alt)
            with mock.patch.object(ranking, "hole_video", return_value=neu):
                self.assertTrue(ranking.video_pruefen(clip_neu, tmp))
            self.assertEqual(clip_neu["_video_pfad"], neu)
            self.assertEqual(ranking.video_masse(neu), (1000, 1200))

    def test_waehle_top5_pausiert_bei_alten_hauptteilen(self):
        clips = []
        for i in range(5):
            clips.append({
                "clip_id": f"{i}/clip{i}", "run_id": str(i), "clip": f"clip{i}",
                "streamer": f"s{i}", "anzeigename": f"S{i}", "peak_start": 4.0,
                "laenge": 12.0, "score": 50 + i, "views": 100 + i, "chat_factor": 1.0,
            })
        self.assertEqual(ranking.waehle_top5(clips, video_pruefen=lambda c: False), [])
        gewaehlt = ranking.waehle_top5(clips, video_pruefen=lambda c: True)
        self.assertEqual(len(gewaehlt), 5)


@slow
@unittest.skipUnless(FFMPEG and FFPROBE and Image is not None,
                     "ffmpeg/ffprobe/Pillow fehlen")
class DesignBoxFfmpegTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.vorschau_dir = os.environ.get("VORSCHAU_ORDNER")
        if self.vorschau_dir:
            os.makedirs(self.vorschau_dir, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _vorschau(self, name):
        ziel = os.path.join(self.vorschau_dir or self.dir, name)
        os.makedirs(os.path.dirname(ziel) or ".", exist_ok=True)
        return ziel

    def _frame(self, video, zeit, name):
        png = self._vorschau(name)
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-ss", f"{zeit:.3f}", "-i", video,
             "-frames:v", "1", png],
            check=True,
        )
        return png

    def _quelle(self, pfad, dauer=12):
        subprocess.run(
            [FFMPEG, "-y", "-v", "error",
             "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30:duration={dauer}",
             "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={dauer}",
             "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "96k", "-shortest", pfad],
            check=True,
        )
        return pfad

    def _fake_whisper(self, dauer):
        lib = os.path.join(self.dir, "lib")
        os.makedirs(lib, exist_ok=True)
        woerter = []
        t = 0.2
        i = 0
        while t + 0.35 < dauer:
            woerter.append(("Wort", round(t, 2), round(t + 0.35, 2)))
            t += 0.42
            i += 1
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

    def _hell_zaehlen(self, bild, box, schwelle=210):
        x0, y0, x1, y1 = box
        treffer = 0
        for y in range(y0, y1):
            for x in range(x0, x1):
                r, g, b = bild.getpixel((x, y))[:3]
                if r >= schwelle and g >= schwelle and b >= schwelle:
                    treffer += 1
        return treffer

    def _grau_zaehlen(self, bild, box, ziel=(43, 43, 43), toleranz=4):
        x0, y0, x1, y1 = box
        treffer = 0
        for y in range(y0, y1):
            for x in range(x0, x1):
                r, g, b = bild.getpixel((x, y))[:3]
                if (abs(r - ziel[0]) <= toleranz and abs(g - ziel[1]) <= toleranz
                        and abs(b - ziel[2]) <= toleranz):
                    treffer += 1
        return treffer

    def test_komplette_kette_mit_echten_ffmpeg_videos(self):
        src = self._quelle(os.path.join(self.dir, "quelle_16x9.mp4"), dauer=12)
        face = os.path.join(self.dir, "facecam.json")
        with open(face, "w", encoding="utf-8") as f:
            json.dump({"found": True, "box": [0.68, 0.05, 0.98, 0.38],
                       "face": [0.78, 0.12, 0.92, 0.30]}, f)
        face_ohne = os.path.join(self.dir, "facecam_ohne.json")
        with open(face_ohne, "w", encoding="utf-8") as f:
            json.dump({"found": False, "reason": "Test ohne Facecam"}, f)

        # ---------- (a) Clip mit Facecam, Untertiteln und Ueberschrift ----------
        box_face = os.path.join(self.dir, "box_face.mp4")
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "to_split.py"), src, box_face, face],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(probe_masse(box_face), (1000, 1200))
        self.assertAlmostEqual(probe_dauer(box_face), 12.0, delta=0.4)
        self.assertTrue(hat_audio(box_face))

        # ASS-Untertitel in Box-Koordinaten (1000x1200, SUB_Y 1000, Breite 880).
        woerter_json = os.path.join(self.dir, "woerter.json")
        with open(woerter_json, "w", encoding="utf-8") as f:
            json.dump({"duration": 12.0, "words": [
                {"word": "Krasse", "start": 3.6, "end": 4.0},
                {"word": "Aktion", "start": 4.05, "end": 4.5},
                {"word": "im", "start": 4.55, "end": 4.8},
                {"word": "Stream", "start": 4.85, "end": 5.3},
            ]}, f)
        ass = os.path.join(self.dir, "box.ass")
        subprocess.run([sys.executable, os.path.join(SCRIPTS, "subtitles.py"),
                        woerter_json, ass], check=True, capture_output=True, text=True)
        with open(ass, encoding="utf-8") as f:
            ass_text = f.read()
        self.assertIn("PlayResX: 1000", ass_text)
        self.assertIn("PlayResY: 1200", ass_text)
        self.assertIn("\\pos(500,1000)", ass_text)
        self.assertIn("&HFF6BB2&", ass_text)  # #B26BFF in BGR
        self.assertNotIn("PlayResY: 1920", ass_text)

        box_face_sub = os.path.join(self.dir, "box_face_sub.mp4")
        layout_json = os.path.join(self.dir, "layout.json")
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "to_split.py"), src, box_face_sub,
             face, ass, layout_json], check=True, capture_output=True, text=True,
        )
        with open(layout_json, encoding="utf-8") as f:
            lj = json.load(f)
        self.assertEqual((lj["box_w"], lj["box_h"]), (1000, 1200))
        self.assertEqual((lj["facecam_h"], lj["gameplay_h"]), (560, 640))

        clip_face = os.path.join(self.dir, "clip_face.mp4")
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "karte.py"), box_face_sub, clip_face,
             "Das wird heute richtig laut"], check=True, capture_output=True, text=True,
        )
        self.assertEqual(probe_masse(clip_face), (1080, 1920))
        self.assertTrue(hat_audio(clip_face))

        # ---------- (b) Clip ohne Facecam (to_vertical-Fallback) ----------
        box_ohne = os.path.join(self.dir, "box_ohne.mp4")
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "to_split.py"), src, box_ohne, face_ohne],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(probe_masse(box_ohne), (1000, 1200))
        clip_ohne = os.path.join(self.dir, "clip_ohne.mp4")
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "karte.py"), box_ohne, clip_ohne,
             "Ohne Facecam"], check=True, capture_output=True, text=True,
        )
        self.assertEqual(probe_masse(clip_ohne), (1080, 1920))
        png_ohne = self._frame(clip_ohne, 3.0, "clip_ohne_facecam.png")
        bild = Image.open(png_ohne).convert("RGB")
        self.assertEqual(bild.size, (1080, 1920))
        self.assertGreater(self._hell_zaehlen(bild, (40, 150, 1040, 370)), 100)
        for x, y in ((0, 0), (540, 1700), (10, 1000)):
            r, g, b = bild.getpixel((x, y))
            self.assertLessEqual(abs(r - 13) + abs(g - 13) + abs(b - 13), 12)

        # ---------- (c) Intro klassisch und Loop-Intro ----------
        intro_klassisch = os.path.join(self.dir, "intro_klassisch.mp4")
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "intro.py"), src, face, "4.00",
             "Das wird laut", intro_klassisch], check=True, capture_output=True, text=True,
        )
        self.assertEqual(probe_masse(intro_klassisch), (1080, 1920))
        self.assertAlmostEqual(probe_dauer(intro_klassisch), 2.5, delta=0.35)
        self.assertTrue(os.path.exists(os.path.splitext(intro_klassisch)[0] + "_whoosh.wav"))
        png_intro = self._frame(intro_klassisch, 1.0, "intro_frame.png")
        bild_intro = Image.open(png_intro).convert("RGB")
        self.assertGreater(self._hell_zaehlen(bild_intro, (40, 150, 1040, 370)), 100)

        intro_loop = os.path.join(self.dir, "intro_loop.mp4")
        subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "intro.py"), src, face, "8.00",
             "Das wird laut", intro_loop, "12.00"], check=True, capture_output=True, text=True,
        )
        self.assertEqual(probe_masse(intro_loop), (1080, 1920))
        self.assertAlmostEqual(probe_dauer(intro_loop), 4.0, delta=0.4)
        self.assertTrue(os.path.exists(os.path.splitext(intro_loop)[0] + "_whoosh.wav"))

        # ---------- finalize.py klassisch mit Facecam: Canvas + Box-Artefakt ----------
        lib = self._fake_whisper(12.0)
        dst = os.path.join(self.dir, "clips", "end_final.mp4")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        env = dict(os.environ)
        env["PYTHONPATH"] = lib + os.pathsep + env.get("PYTHONPATH", "")
        env.update({
            "FINAL_WHISPER_LANG": "de", "FINAL_PAUSEN": "0", "FINAL_INTRO": "1",
            "FINAL_HOOK_TEXT": "Das wird heute richtig laut",
            "FINAL_INTRO_PEAK": "5.0", "FINAL_PEAK_START": "5.0",
            "FINAL_CLIP_ID": "500/1_demo", "LOOP_ANTEIL": "0",
        })
        r = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "finalize.py"), src, face, dst],
            capture_output=True, text=True, env=env, cwd=self.dir, timeout=240,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(probe_masse(dst), (1080, 1920))
        with open(os.path.splitext(dst)[0] + "_info.json", encoding="utf-8") as f:
            info = json.load(f)
        self.assertEqual(info["intro_modus"], "klassisch")
        self.assertTrue(info["intro_gebaut"])
        self.assertTrue(info["untertitel"])
        haupt_ranking = os.path.join(os.path.dirname(dst), "end_haupt.mp4")
        self.assertTrue(os.path.exists(haupt_ranking))
        self.assertEqual(probe_masse(haupt_ranking), (1000, 1200))
        self.assertAlmostEqual(probe_dauer(haupt_ranking), 12.0, delta=0.5)
        self.assertTrue(hat_audio(haupt_ranking))
        with open(os.path.splitext(dst)[0] + ".ass", encoding="utf-8") as f:
            self.assertIn("PlayResX: 1000", f.read())

        # Normalclip mitten im Hauptteil: Ueberschrift oben, Untertitel in der Box.
        png_haupt = self._frame(dst, 2.5 + 4.2, "normalclip_hauptteil_mit_untertitel.png")
        bild_haupt = Image.open(png_haupt).convert("RGB")
        self.assertEqual(bild_haupt.size, (1080, 1920))
        self.assertGreater(self._hell_zaehlen(bild_haupt, (40, 150, 1040, 370)), 100)
        # Unterer freier Bereich bleibt einfarbig dunkel.
        for x, y in ((0, 0), (540, 1750), (20, 1600)):
            r_, g_, b_ = bild_haupt.getpixel((x, y))
            self.assertLessEqual(abs(r_ - 13) + abs(g_ - 13) + abs(b_ - 13), 12)

        # ---------- (d) Ranking aus 5 Testclips ----------
        quellen = []
        for i in range(1, 6):
            ziel = os.path.join(self.dir, f"ranking_clip_{i}.mp4")
            shutil.copyfile(box_face, ziel)
            quellen.append(ziel)
        ranking_clips = []
        for i, quelle in enumerate(quellen, 1):
            ranking_clips.append({
                "platz": i, "clip_id": f"test/clip{i}", "run_id": "test", "clip": f"clip{i}",
                "streamer": f"streamer{i}", "anzeigename": f"Streamer {i}",
                "kurztitel": f"Platz {i}: Testtitel", "haupt_datei": quelle,
                "schnitt_von": 0.0, "schnitt_dauer": 8.0,
            })
        ranking_ausgabe = os.path.join(self.dir, "ranking_out", "ranking_test.mp4")
        medien = ranking.baue_video(ranking_clips, ranking_ausgabe,
                                    arbeitsordner=os.path.join(self.dir, "ranking_arbeit"),
                                    vorschau=False)
        self.assertEqual(probe_masse(ranking_ausgabe), (1080, 1920))
        self.assertTrue(hat_audio(ranking_ausgabe))
        self.assertLessEqual(probe_dauer(ranking_ausgabe),
                             ranking.RANKING_GESAMT_MAX_S + 0.5)
        self.assertAlmostEqual(probe_dauer(ranking_ausgabe), 40.0, delta=1.0)
        self.assertEqual(medien["startzeiten"][2], 0.0)
        self.assertLess(medien["startzeiten"][2], medien["startzeiten"][4])
        self.assertLess(medien["startzeiten"][4], medien["startzeiten"][5])
        self.assertLess(medien["startzeiten"][5], medien["startzeiten"][3])
        self.assertLess(medien["startzeiten"][3], medien["startzeiten"][1])

        # Zu Beginn: nur Platz 2 hat seinen Kurztitel, die anderen 4 zeigen Platzhalter.
        png_anfang = self._frame(ranking_ausgabe, 0.6, "ranking_anfang_nur_platz_2.png")
        bild_anfang = Image.open(png_anfang).convert("RGB")
        self.assertEqual(bild_anfang.size, (1080, 1920))
        liste = (140, 286, 1040, 672)
        grau_anfang = self._grau_zaehlen(bild_anfang, liste)
        self.assertGreater(grau_anfang, 10000)
        # Platz 2 (Zeile 2) ist weiss beschriftet, Platz 1 (Zeile 1) hat noch einen Balken.
        self.assertGreater(self._hell_zaehlen(bild_anfang, (146, 360, 1040, 432)), 50)
        r_, g_, b_ = bild_anfang.getpixel((200, 320))
        self.assertLessEqual(abs(r_ - 43) + abs(g_ - 43) + abs(b_ - 43), 12)

        # Am Ende: alle 5 Kurztitel sind da, keine Platzhalter-Balken mehr.
        png_ende = self._frame(ranking_ausgabe, probe_dauer(ranking_ausgabe) - 1.0,
                               "ranking_ende_alle_gefuellt.png")
        bild_ende = Image.open(png_ende).convert("RGB")
        grau_ende = self._grau_zaehlen(bild_ende, liste)
        self.assertLess(grau_ende, grau_anfang // 5)
        for platz in range(1, 6):
            y = ranking.RANKING_LISTE_Y + (platz - 1) * ranking.RANKING_ZEILEN_ABSTAND
            self.assertGreater(
                self._hell_zaehlen(bild_ende, (146, y - 2, 1040, y + 74)), 50,
                f"Kurztitel fuer Platz {platz} fehlt",
            )
        # Clip-Box dunkel gerahmt, unter y=1564 bleibt alles frei.
        for x, y in ((5, 5), (540, 1700), (540, 1600), (184, 704)):
            r_, g_, b_ = bild_ende.getpixel((x, y))
            self.assertLessEqual(abs(r_ - 13) + abs(g_ - 13) + abs(b_ - 13), 12)
        mitte = bild_ende.getpixel((540, 1100))
        self.assertGreater(sum(abs(c - 13) for c in mitte), 30)


if __name__ == "__main__":
    unittest.main()
