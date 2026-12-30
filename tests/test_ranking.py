"""Tests fuer das taegliche Ranking-Short "Top 5 Streamer Clips".

Regeln, Design, Texte und Ablauf mit erfundenen Daten; Video/Whoosh/Loudnorm und Vorschaubilder
zusaetzlich mit kurzen ffmpeg-Testvideos (testsrc2/sine). Kein Netzwerk, keine echten
Gemini-/YouTube-Aufrufe.
Aufruf: PATH=/tmp:$PATH python3 -m unittest discover -s tests
"""
import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import daily_publish  # noqa: E402
import ranking  # noqa: E402
import stand  # noqa: E402
import views  # noqa: E402
from datetime import datetime as _dt  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
try:  # pytest-Marker fuer langsame Tests; mit unittest bleibt alles normal lauffaehig
    import pytest
    slow = pytest.mark.slow
except ImportError:  # pragma: no cover
    slow = lambda f: f


def _fake_finalize_tools(tmp):
    """Fake ffmpeg/ffprobe und kein Whisper, damit finalize.py schnell echt laeuft."""
    bin_dir = os.path.join(tmp, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    ffprobe = f'''#!{sys.executable}
import json, sys
a = " ".join(sys.argv[1:])
if "width,height" in a:
    print(json.dumps({{"streams": [{{"width": 1920, "height": 1080}}]}}))
elif "format=duration" in a:
    print(json.dumps({{"format": {{"duration": "30.0"}}}}))
elif "select_streams a" in a:
    print("0")
else:
    print("{{}}")
'''
    ffmpeg = f'''#!{sys.executable}
import sys
with open(sys.argv[-1], "wb") as f:
    f.write(b"fake-media")
'''
    for name, text in (("ffprobe", ffprobe), ("ffmpeg", ffmpeg)):
        pfad = os.path.join(bin_dir, name)
        with open(pfad, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(pfad, os.stat(pfad).st_mode | stat.S_IEXEC)
    lib_dir = os.path.join(tmp, "lib")
    os.makedirs(lib_dir, exist_ok=True)
    with open(os.path.join(lib_dir, "faster_whisper.py"), "w", encoding="utf-8") as f:
        f.write("raise ImportError('Whisper im Test absichtlich nicht verfuegbar')\n")
    return bin_dir, lib_dir


def cand(i, streamer="anna", views=100, chat=1.0, score=50, peak=6.0, laenge=12.0, **extra):
    name = streamer.capitalize()
    d = {
        "clip_id": f"{1000 + i}/clip{i}", "run_id": str(1000 + i), "clip": f"clip{i}",
        "streamer": streamer, "anzeigename": name, "video_id": f"vid{i}",
        "vod_url": "https://www.twitch.tv/videos/123456", "vod_id": "123456",
        "start_abs": 3725, "peak_start": peak, "laenge": laenge,
        "hook_text": f"Hook {i} vom Clip", "title": f"Titel {i}",
        "titel_roh": f"Titel {i}", "spiel": "Minecraft", "event": "",
        "score": score, "views": views, "chat_factor": chat,
        "signale": {"views": views, "chat_factor": chat},
        "haupt_artefakt": f"haupt-clips-{1000 + i}-1-1", "render_run_id": str(1000 + i),
        "uploaded_at": stand.iso_utc(datetime.now(timezone.utc) - timedelta(hours=2)),
    }
    d.update(extra)
    return d


class RegelTests(unittest.TestCase):
    def test_rang_mix_gewichte(self):
        self.assertEqual(ranking.RANKING_VIEW_GEWICHT, 0.40)
        self.assertEqual(ranking.RANKING_CHAT_GEWICHT, 0.30)
        self.assertEqual(ranking.RANKING_SCORE_GEWICHT, 0.30)
        cs = [cand(1, "a", views=100, chat=1, score=10),
              cand(2, "b", views=200, chat=1, score=10),
              cand(3, "c", views=100, chat=3, score=10)]
        gewertet = ranking.rang_mix(cs)
        punkte = {c["clip_id"]: c["punkte"] for c in gewertet}
        self.assertGreater(punkte[cs[1]["clip_id"]], punkte[cs[2]["clip_id"]])
        self.assertGreater(punkte[cs[2]["clip_id"]], punkte[cs[0]["clip_id"]])
        # B bekommt den vollen Views-Anteil (0,40), C den vollen Chat-Anteil (0,30);
        # score ist bei allen gleich (Rang 1/3 * 0,30).
        self.assertAlmostEqual(punkte[cs[1]["clip_id"]], 0.625, places=5)
        self.assertAlmostEqual(punkte[cs[2]["clip_id"]], 0.55, places=5)

    def test_hoechstens_zwei_pro_streamer_und_weniger_als_fuenf(self):
        cs = [cand(i, streamer) for i, streamer in enumerate(
            ["anna", "anna", "anna", "anna", "bob", "bob", "bob", "carl"])]
        top = ranking.waehle_top5(cs)
        self.assertEqual(len(top), 5)
        self.assertLessEqual(sum(1 for c in top if c["streamer"] == "anna"), 2)
        self.assertLessEqual(sum(1 for c in top if c["streamer"] == "bob"), 2)
        self.assertLessEqual(sum(1 for c in top if c["streamer"] == "carl"), 2)
        self.assertEqual(len(ranking.waehle_top5(cs[:4])), 0)

    def test_fenster_acht_bis_elf_sekunden(self):
        self.assertEqual(ranking.clip_fenster(6.0, 12.0), (2.5, 8.5))
        start, dauer = ranking.clip_fenster(1.0, 30.0)
        self.assertEqual((start, dauer), (0.0, 8.0))
        start, dauer = ranking.clip_fenster(29.5, 30.0)
        self.assertEqual(dauer, 8.0)
        self.assertAlmostEqual(start + dauer, 30.0)
        self.assertEqual(ranking.clip_fenster(10.0, 5.0), None)
        for peak in (0, 1, 4, 8, 20, 55):
            for laenge in (8, 12, 20, 60):
                f = ranking.clip_fenster(peak, laenge)
                if peak <= laenge:
                    self.assertIsNotNone(f)
                    self.assertGreaterEqual(f[1], 8.0 - 1e-6)
                    self.assertLessEqual(f[1], 11.0 + 1e-6)

    def test_kandidatenfilter_laesst_alte_ohne_peak_aus(self):
        jetzt = datetime.now(timezone.utc)
        ok = cand(1, "anna", uploaded_at=stand.iso_utc(jetzt - timedelta(days=1)))
        alt = cand(2, "bob", uploaded_at=stand.iso_utc(jetzt - timedelta(days=5)))
        ohne_peak = cand(3, "carl", peak_start=None)
        ohne_artefakt = cand(4, "dora", haupt_artefakt=None)
        verwendet = cand(5, "emil")
        nicht_fertig = cand(6, "fritz", status="laeuft")
        alle = [ok, alt, ohne_peak, ohne_artefakt, verwendet, nicht_fertig]
        for d in alle:
            d["status"] = d.get("status", stand.STATUS_FERTIG)
        liste = ranking.lade_kandidaten(jetzt, uploads=alle, verwendet={verwendet["clip_id"]})
        self.assertEqual([c["clip_id"] for c in liste], [ok["clip_id"]])
        self.assertEqual(liste[0]["views"], ok["views"])
        self.assertEqual(liste[0]["anzeigename"], "Anna")

    def test_normale_slots_ohne_20_uhr(self):
        with mock.patch.object(daily_publish, "SLOT_STUNDEN", "14,16,18"), \
                mock.patch.object(daily_publish, "SLOT_KAPAZITAET", "3,3,3"):
            self.assertEqual(daily_publish.slot_stunden(), [14, 16, 18])
            self.assertEqual(daily_publish.slot_kapazitaeten(), {14: 3, 16: 3, 18: 3})
        with mock.patch.object(daily_publish, "SLOT_STUNDEN", ""):
            self.assertEqual(daily_publish.slot_stunden(), [14, 16, 18])


class DesignTests(unittest.TestCase):
    def setUp(self):
        self.clips = [cand(i, s, spiel="Minecraft") for i, s in enumerate(
            ["anna", "bob", "carla", "dora", "emil"], 1)]
        for i, (c, s) in enumerate(zip(self.clips, ["anna", "bob", "carla", "dora", "emil"])):
            c["streamer"] = s
            c["anzeigename"] = s.capitalize()
            c["platz"] = i + 1
            c["kurztitel"] = f"Kurz {i + 1}"

    def test_titel_hashtags_beschreibung(self):
        clips = [cand(i, s) for i, s in enumerate(["anna", "bob", "carla", "dora", "emil"], 1)]
        for i, c in enumerate(clips, 1):
            c["platz"] = i
            c["anzeigename"] = ["Ännä", "Böb", "Cédric", "Dora", "Emil"][i - 1]
            c["kurztitel"] = f"Kurz {i}"
        titel = ranking.ranking_titel_text(clips)
        self.assertEqual(titel, "Top 5 Twitch Clips der Woche: Ännä, Böb, Cédric")
        self.assertLessEqual(len(titel), 100)
        lang = [dict(c, anzeigename="Ein sehr langer Anzeigename " + str(i)) for i, c in enumerate(clips, 1)]
        self.assertLessEqual(len(ranking.ranking_titel_text(lang)), 100)

        clips[0]["spiel"] = clips[1]["spiel"] = "Minecraft"
        clips[2]["spiel"], clips[3]["spiel"], clips[4]["spiel"] = "SpielA", "SpielB", "SpielC"
        tags = ranking.ranking_hashtags(clips)
        self.assertIn("#Ännä", tags)
        self.assertIn("#Minecraft", tags)
        self.assertNotIn("#SpielA", tags)
        voll = ranking.ranking_titel_voll(titel, tags)
        self.assertLessEqual(len(voll), 100)
        self.assertEqual(voll, titel)
        self.assertNotIn("#", voll)

        beschr = ranking.ranking_beschreibung(clips, tags)
        zeilen = beschr.split("\n\n")[0].splitlines()
        self.assertEqual(len(zeilen), 5)
        self.assertTrue(zeilen[0].startswith("1. Ännä: Kurz 1"))
        self.assertIn("Ganzer Stream", zeilen[0])
        self.assertIn("https://www.twitch.tv/videos/123456?t=", zeilen[0])
        self.assertTrue(beschr.endswith(" ".join(tags)))
        self.assertEqual(ranking.ranking_api_tags(tags)[-2:], ["Twitch", "Clip"])

    def test_kurztitel_ein_gemini_aufruf_und_fallback(self):
        clips = []
        for i in range(5):
            c = cand(i + 1, "anna")
            c["anzeigename"] = "Anna"
            c["hook_text"] = f"Krass {i} Clutch"
            clips.append(c)
        aufrufe = []

        def ask(prompt):
            aufrufe.append(prompt)
            return {"titel": ["Anna krass", "Viel zu langer Titel mit fuenf Woertern",
                              "Kurz zwei", "Kurz drei", "Kurz vier"]}
        titel = ranking.kurztitel_bestimmen(clips, ask_fn=ask)
        self.assertEqual(len(aufrufe), 1)
        self.assertEqual(titel[0], "Anna krass")
        self.assertEqual(titel[1], "Viel zu langer Titel")
        for t in titel:
            self.assertLessEqual(len(t.split()), 4)
        self.assertEqual(ranking.kurztitel_lokal(clips[0]), "Anna: Krass 0 Clutch")
        mit_env = dict(os.environ)
        mit_env.pop("GEMINI_API_KEY", None)
        with mock.patch.dict(os.environ, mit_env, clear=True):
            titel_lokal = ranking.kurztitel_bestimmen(clips, ask_fn=None)
        self.assertEqual(titel_lokal[0], "Anna: Krass 0 Clutch")
        for t in titel_lokal:
            self.assertLessEqual(len(t.split()), 4)

    def test_ass_design_positionen_farben_fade(self):
        orders = list(ranking.RANKING_REIHENFOLGE)
        self.assertEqual(orders, [2, 4, 5, 3, 1])
        start = {2: 0.0, 4: 10.0, 5: 20.0, 3: 30.0, 1: 40.0}
        ass = ranking.ranking_ass(self.clips, 50.0, start)
        ohne_tags = re.sub(r"\{[^}]*\}", "", ass)
        self.assertIn("Top 5", ohne_tags)
        self.assertNotIn("Top 5 Streamer Clips", ohne_tags)
        self.assertIn("Montserrat ExtraBold", ass)
        self.assertIn("\\an7\\pos(56,150)", ass)
        self.assertIn(f"\\fs{ranking.RANKING_TITEL_PX}", ass)
        self.assertEqual(ranking.RANKING_TITEL_PX, 96)
        self.assertEqual(ranking.RANKING_TITEL_TEXT, "Top 5")
        self.assertIn("\\fad(150,0)", ass)
        # Keine alte Aufteilung mehr: Titel weiss, keine Silber/Bronze-Farben.
        self.assertNotIn("&HC0C0C0&", ass)
        self.assertNotIn("&H327FCD&", ass)
        self.assertNotIn("\\an8\\pos(540,54)", ass)
        dialoge = [z for z in ass.splitlines() if z.startswith("Dialogue:")]
        titel = [z for z in dialoge if z.endswith("}Top 5")]
        self.assertEqual(len(titel), 1)
        self.assertIn("\\c&HFFFFFF&", titel[0])
        self.assertNotIn("\\c&H00C7FF&", titel[0])
        # Nummern "1." bis "5." in 60 px: Platz 1 gold, 2-5 grau.
        for platz, farbe in ((1, "&H00C7FF&"), (2, "&H9A9A9A&"), (3, "&H9A9A9A&"),
                             (4, "&H9A9A9A&"), (5, "&H9A9A9A&")):
            zahl = [z for z in dialoge if f"\\fs{ranking.RANKING_ZAHL_PX}" in z
                    and z.endswith(f"}}{platz}.")]
            self.assertEqual(len(zahl), 1, platz)
            self.assertTrue(zahl[0].startswith("Dialogue: 0,0:00:00.00,0:00:50.00"))
            self.assertIn(f"\\c{farbe}", zahl[0])
            self.assertIn(f"\\pos(56,{290 + (platz - 1) * 78})", zahl[0])
        # Platzhalter: 28 px hoch, Radius 8, Breiten je Platz, bis der Clip startet.
        self.assertEqual(ranking.RANKING_PLATZHALTER_H, 28)
        self.assertEqual(ranking.RANKING_PLATZHALTER_RADIUS, 8)
        self.assertEqual(ranking.RANKING_PLATZHALTER_BREITEN,
                         {1: 380, 2: 320, 3: 330, 4: 250, 5: 300})
        self.assertIn("\\c&H2B2B2B&\\p1", ass)
        platzhalter = [z for z in dialoge if "\\p1" in z]
        self.assertEqual(len(platzhalter), 4)  # Platz 2 startet bei 0 s, also kein Balken
        erwartet = {1: (380, "0:00:40.00"), 3: (330, "0:00:30.00"),
                    4: (250, "0:00:10.00"), 5: (300, "0:00:20.00")}
        for platz, (breite, ende) in erwartet.items():
            zeile = [z for z in platzhalter if f"l {breite - ranking.RANKING_PLATZHALTER_RADIUS:.1f} 0" in z]
            self.assertEqual(len(zeile), 1, platz)
            self.assertTrue(zeile[0].startswith(f"Dialogue: 0,0:00:00.00,{ende}"), zeile[0])
            self.assertIn("\\pos(146,", zeile[0])
        # Kurztitel startet beim Clipstart, 0,15 s Einblenden, bleibt bis zum Ende.
        for platz, startzeit in start.items():
            kurz = [z for z in dialoge if z.endswith(f"}}Kurz {platz}")]
            self.assertEqual(len(kurz), 1, platz)
            self.assertIn(f",{ranking._ts(startzeit)},", kurz[0])
            self.assertIn(",0:00:50.00,", kurz[0])
            self.assertIn("\\pos(146,", kurz[0])
            self.assertIn("\\fad(150,0)", kurz[0])
        # Liste endet oberhalb der Clip-Box; Box endet bei y=1564, darunter bleibt alles frei.
        letzte_y = ranking.RANKING_LISTE_Y + 4 * ranking.RANKING_ZEILEN_ABSTAND
        self.assertLess(letzte_y + ranking.RANKING_ZAHL_PX, ranking.RANKING_BOX_Y)
        self.assertEqual((ranking.RANKING_BOX_X, ranking.RANKING_BOX_Y), (180, 700))
        self.assertEqual((ranking.RANKING_BOX_W, ranking.RANKING_BOX_H), (720, 864))
        self.assertEqual(ranking.RANKING_BOX_RADIUS, 32)
        self.assertEqual(ranking.RANKING_BOX_ENDE_Y, 1564)
        self.assertEqual(ranking.RANKING_HINTERGRUND, "#0D0D0D")
        groesse, text_ass = ranking.kurztitel_layout("Ein sehr langer Kurztitel mit vielen Wörtern")
        self.assertLessEqual(groesse, ranking.RANKING_KURZTITEL_PX)
        self.assertGreaterEqual(groesse, 28)
        self.assertLessEqual(ranking._text_breite(text_ass.replace("\\N", " "), groesse), 894)

    def test_slot_2003_uhr_berlin(self):
        jetzt = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)  # 11:00 Berlin
        slot = stand.parse_iso(ranking.ranking_slot(jetzt)).astimezone(stand.BERLIN)
        self.assertEqual((slot.date().isoformat(), slot.hour, slot.minute), ("2026-12-19", 20, 3))
        spaet = datetime(2026, 12, 19, 19, 55, tzinfo=timezone.utc)  # 20:55 Berlin
        slot2 = stand.parse_iso(ranking.ranking_slot(spaet)).astimezone(stand.BERLIN)
        self.assertEqual((slot2.date().isoformat(), slot2.hour, slot2.minute), ("2026-12-20", 20, 3))


class TimingTests(unittest.TestCase):
    def test_frist_ist_20_minuten_vor_2003_uhr(self):
        jetzt = datetime(2026, 12, 19, 17, 17, tzinfo=timezone.utc)
        frist = ranking.slot_frist(jetzt).astimezone(stand.BERLIN)
        self.assertEqual((frist.date().isoformat(), frist.hour, frist.minute), ("2026-12-19", 19, 43))

    def test_wartet_auf_veroeffentlichen_bis_fertig(self):
        start = datetime(2026, 12, 19, 17, 17, tzinfo=timezone.utc)
        jetzt = {"wert": start}
        zustaende = iter([{"status": "in_progress"}, {"status": "completed"}])
        geschlafen = []

        def schlaf(sekunden):
            geschlafen.append(sekunden)
            jetzt["wert"] += timedelta(seconds=sekunden)

        ok = ranking.warte_auf_veroeffentlichen(
            start + timedelta(minutes=30),
            active_fn=lambda: [{"databaseId": 7, "displayTitle": "Lauf 7"}],
            state_fn=lambda rid: next(zustaende),
            sleep_fn=schlaf,
            now_fn=lambda: jetzt["wert"],
            poll_s=15,
        )
        self.assertTrue(ok)
        self.assertEqual(geschlafen, [15])

    def test_wartet_nicht_endlos_bei_frist(self):
        start = datetime(2026, 12, 19, 17, 17, tzinfo=timezone.utc)
        jetzt = {"wert": start}
        geschlafen = []

        def schlaf(sekunden):
            geschlafen.append(sekunden)
            jetzt["wert"] += timedelta(seconds=sekunden)

        ok = ranking.warte_auf_veroeffentlichen(
            start + timedelta(minutes=1),
            active_fn=lambda: [{"databaseId": 7}],
            state_fn=lambda rid: {"status": "in_progress"},
            sleep_fn=schlaf,
            now_fn=lambda: jetzt["wert"],
            poll_s=30,
        )
        self.assertFalse(ok)
        self.assertGreaterEqual(jetzt["wert"], start + timedelta(minutes=1))
        self.assertEqual(sum(geschlafen), 60)

    def test_ohne_aktive_laeufe_sofort_weiter(self):
        self.assertTrue(ranking.warte_auf_veroeffentlichen(
            datetime.now(timezone.utc) + timedelta(minutes=5),
            active_fn=lambda: [],
            state_fn=lambda rid: {"status": "completed"},
        ))


class HauptteilDateinameTests(unittest.TestCase):
    def test_finalize_name_wird_von_workflow_und_hole_video_gefunden(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir, lib_dir = _fake_finalize_tools(tmp)
            clip_dir = os.path.join(tmp, "clips", "123")
            os.makedirs(clip_dir, exist_ok=True)
            src = os.path.join(tmp, "quelle.mp4")
            face = os.path.join(tmp, "facecam.json")
            dst = os.path.join(clip_dir, "abc_final.mp4")
            with open(src, "wb") as f:
                f.write(b"video")
            with open(face, "w", encoding="utf-8") as f:
                f.write('{"found": false, "reason": "Test"}')
            env = dict(os.environ)
            env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
            env["PYTHONPATH"] = lib_dir + os.pathsep + env.get("PYTHONPATH", "")
            env.update({"FINAL_INTRO": "0", "FINAL_PAUSEN": "0", "FINAL_WHISPER_LANG": "de"})
            r = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "finalize.py"), src, face, dst],
                capture_output=True, text=True, env=env, cwd=tmp, timeout=120,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            haupt = os.path.join(clip_dir, "abc_haupt.mp4")
            self.assertTrue(os.path.exists(haupt), r.stdout + r.stderr)
            self.assertFalse(os.path.exists(os.path.join(clip_dir, "abc_final_haupt.mp4")))

            # Export wie in veroeffentlichen.yml: <run_id>_<dateiname>_haupt.mp4.
            with open(os.path.join(ROOT, ".github", "workflows", "veroeffentlichen.yml"),
                      encoding="utf-8") as f:
                workflow = f.read()
            self.assertIn('haupt_export/${rid}_$(basename "$f")', workflow)
            export_dir = os.path.join(tmp, "haupt_export")
            os.makedirs(export_dir, exist_ok=True)
            treffer = glob.glob(os.path.join(tmp, "clips", "*", "*_haupt.mp4"))
            self.assertEqual(len(treffer), 1, treffer)
            for f in treffer:
                rid = os.path.basename(os.path.dirname(f))
                shutil.copyfile(f, os.path.join(export_dir, f"{rid}_{os.path.basename(f)}"))
            exportiert = os.path.join(export_dir, "123_abc_haupt.mp4")
            self.assertTrue(os.path.exists(exportiert))

            def fake_gh(args, timeout=180):
                ziel = args[args.index("-D") + 1]
                os.makedirs(ziel, exist_ok=True)
                shutil.copyfile(exportiert, os.path.join(ziel, os.path.basename(exportiert)))
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")

            clip = cand(1, "anna", run_id="123", clip="abc",
                        haupt_artefakt="haupt-clips-777-1-1", render_run_id="777")
            with mock.patch.object(ranking.stand, "gh", fake_gh):
                pfad = ranking.hole_video(clip, os.path.join(tmp, "download"))
            self.assertIsNotNone(pfad)
            self.assertEqual(os.path.basename(pfad), "123_abc_haupt.mp4")
            self.assertTrue(os.path.exists(pfad))


@slow
@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe fehlen")
class VideoTests(unittest.TestCase):
    def test_ranking_video_mit_ffmpeg_und_vorschaubildern(self):
        with tempfile.TemporaryDirectory() as tmp:
            basis = os.path.join(tmp, "basis.mp4")
            subprocess.run([
                FFMPEG, "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc2=size=1000x1200:rate=30:duration=12",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", basis,
            ], check=True)
            clips = []
            for i in range(5):
                pfad = os.path.join(tmp, f"haupt_{i}.mp4")
                shutil.copyfile(basis, pfad)
                c = cand(i + 1, f"s{i}")
                c["platz"] = i + 1
                c["kurztitel"] = f"Kurz {i + 1}"
                c["haupt_datei"] = pfad
                c["schnitt_von"], c["schnitt_dauer"] = ranking.clip_fenster(c["peak_start"], c["laenge"])
                clips.append(c)
            ausgabe = os.path.join(tmp, "ranking.mp4")
            medien = ranking.baue_video(clips, ausgabe, arbeitsordner=os.path.join(tmp, "arbeit"),
                                        vorschau=True)
            self.assertTrue(os.path.exists(ausgabe))
            self.assertLessEqual(medien["dauer"], ranking.RANKING_GESAMT_MAX_S)
            self.assertGreaterEqual(medien["dauer"], 5 * ranking.RANKING_MIN_S - 0.5)
            for platz in (1, 2, 3, 4, 5):
                self.assertGreaterEqual(medien["startzeiten"][platz], 0.0)
            # Reihenfolge: Platz 2 zuerst, Platz 1 zuletzt
            self.assertEqual(medien["startzeiten"][2], 0.0)
            self.assertLess(medien["startzeiten"][2], medien["startzeiten"][4])
            self.assertLess(medien["startzeiten"][4], medien["startzeiten"][5])
            self.assertLess(medien["startzeiten"][5], medien["startzeiten"][3])
            self.assertLess(medien["startzeiten"][3], medien["startzeiten"][1])
            for p in medien["segmente"].values():
                self.assertGreaterEqual(ranking.probe_duration(p), 8.0 - 0.2)
                self.assertLessEqual(ranking.probe_duration(p), 11.0 + 0.2)
            self.assertEqual(len(medien["vorschau"]), 2)
            for png in medien["vorschau"]:
                self.assertTrue(os.path.exists(png))
                with open(png, "rb") as f:
                    self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")
            info = json.loads(subprocess.run(
                [FFPROBE, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height", "-of", "json", ausgabe],
                check=True, capture_output=True, text=True).stdout)
            self.assertEqual((info["streams"][0]["width"], info["streams"][0]["height"]), (1080, 1920))
            audio = json.loads(subprocess.run(
                [FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                 "-of", "json", ausgabe],
                check=True, capture_output=True, text=True).stdout)
            self.assertTrue(audio.get("streams"))
            with open(medien["ass"], encoding="utf-8") as f:
                ass = f.read()
            self.assertIn("Top 5", ass)
            self.assertIn("\\fad(150,0)", ass)
            # Lautheit grob pruefen (loudnorm Ziel -14 LUFS)
            r = subprocess.run(
                [FFMPEG, "-hide_banner", "-nostats", "-i", ausgabe, "-af",
                 "loudnorm=print_format=json", "-f", "null", "-"],
                capture_output=True, text=True)
            text = r.stderr
            start = text.rfind("{")
            werte = json.loads(text[start:text.rfind("}") + 1])
            self.assertGreater(float(werte["input_i"]), -18.0)
            self.assertLess(float(werte["input_i"]), -10.0)

    def test_hole_video_laedt_artefakt(self):
        clip = cand(1, "anna", clip="abc", run_id="555",
                    haupt_artefakt="haupt-clips-777-1-2", render_run_id="777")
        gesehen = {}

        class R:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_gh(args, timeout=180):
            gesehen["args"] = list(args)
            ziel = args[args.index("-D") + 1]
            with open(os.path.join(ziel, "555_abc_haupt.mp4"), "wb") as f:
                f.write(b"video")
            return R()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ranking.stand, "gh", fake_gh):
            pfad = ranking.hole_video(clip, tmp)
            self.assertIsNotNone(pfad)
            self.assertTrue(pfad.endswith("555_abc_haupt.mp4"))
            self.assertEqual(gesehen["args"][:2], ["run", "download"])
            self.assertIn("777", gesehen["args"])
            self.assertIn("haupt-clips-777-1-2", gesehen["args"])

        class Fehler:
            returncode = 1
            stdout = ""
            stderr = "not found"
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ranking.stand, "gh", lambda *a, **k: Fehler()):
            self.assertIsNone(ranking.hole_video(clip, tmp))


class AblaufTests(unittest.TestCase):
    def test_weniger_als_fuenf_kein_fehler(self):
        with mock.patch.object(ranking.stand, "testlauf", lambda: True), \
                mock.patch.object(ranking.stand, "ranking_rows", lambda: []), \
                mock.patch.object(ranking.stand, "ranking_files", lambda: []), \
                mock.patch.object(ranking.stand, "read_json", lambda *a, **k: None), \
                mock.patch.object(ranking.stand, "summary") as summ, \
                mock.patch.object(ranking, "lade_kandidaten", lambda *a, **k: [cand(i) for i in range(4)]), \
                mock.patch.object(ranking, "hole_video", lambda *a, **k: None), \
                mock.patch.object(ranking, "baue_video") as bauen, \
                mock.patch.object(ranking.daily_publish, "youtube_upload") as upload:
            rc = ranking.main()
        self.assertEqual(rc, 0)
        self.assertIn("kein Ranking", summ.call_args[0][0])
        self.assertFalse(bauen.called)
        self.assertFalse(upload.called)

    def test_main_bricht_ab_wenn_veroeffentlichen_nicht_fertig_ist(self):
        with mock.patch.object(ranking.stand, "testlauf", lambda: False), \
                mock.patch.object(ranking.stand, "ranking_rows", lambda: []), \
                mock.patch.object(ranking.stand, "read_json", lambda *a, **k: None), \
                mock.patch.object(ranking.stand, "git_pull", lambda: True), \
                mock.patch.object(ranking.stand, "upload_limit_grund", lambda *a: ""), \
                mock.patch.object(ranking, "slot_frist", lambda jetzt: jetzt + timedelta(hours=1)), \
                mock.patch.object(ranking, "warte_auf_veroeffentlichen", lambda *a, **k: False), \
                mock.patch.object(ranking.stand, "summary") as summ, \
                mock.patch.object(ranking, "lade_kandidaten") as laden, \
                mock.patch.object(ranking.daily_publish, "youtube_upload") as upload:
            rc = ranking.main()
        self.assertEqual(rc, 0)
        self.assertIn("Hauptteil-Artefakte", summ.call_args[0][0])
        self.assertFalse(laden.called)
        self.assertFalse(upload.called)

    def test_main_upload_schreibt_ranking_jsonl_und_zustand(self):
        with tempfile.TemporaryDirectory() as tmp:
            alt = os.getcwd()
            os.chdir(tmp)
            os.makedirs("data/ranking", exist_ok=True)
            os.makedirs("ranking_out", exist_ok=True)
            try:
                cands = [cand(i, f"s{i}") for i in range(5)]

                def fake_baue(clips, ausgabe, **kw):
                    os.makedirs(os.path.dirname(ausgabe), exist_ok=True)
                    with open(ausgabe, "wb") as f:
                        f.write(b"video")
                    return {"dauer": 50.0, "startzeiten": {}, "vorschau": [], "ass": ""}

                class R:
                    def __init__(self, returncode=0):
                        self.returncode = returncode
                        self.stdout = self.stderr = ""

                def fake_gh(args, timeout=180):
                    if args[:2] == ["run", "download"]:
                        ziel = args[args.index("-D") + 1]
                        run_clip = f"{cands[0]['run_id']}_{cands[0]['clip']}"
                        with open(os.path.join(ziel, f"{run_clip}_haupt.mp4"), "wb") as f:
                            f.write(b"x")
                        return R(0)
                    return R(1)

                env = dict(os.environ)
                env.pop("GEMINI_API_KEY", None)
                upload = mock.Mock(return_value=("hochgeladen", "YT123", ""))
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(ranking.stand, "testlauf", lambda: False), \
                        mock.patch.object(ranking.stand, "git_pull", lambda: True), \
                        mock.patch.object(ranking.stand, "upload_limit_grund", lambda *a: None), \
                        mock.patch.object(ranking, "slot_frist", lambda jetzt: jetzt + timedelta(hours=1)), \
                        mock.patch.object(ranking, "warte_auf_veroeffentlichen", lambda *a, **k: True), \
                        mock.patch.object(ranking.daily_publish, "quota_rest", lambda *a: (0, {})), \
                        mock.patch.object(ranking, "lade_kandidaten", lambda *a, **k: cands), \
                        mock.patch.object(ranking, "hole_video", lambda *a, **k: "/tmp/x_haupt.mp4"), \
                        mock.patch.object(ranking, "video_pruefen",
                                          lambda c, zielordner=None:
                                          c.update(_video_pfad="/tmp/x_haupt.mp4") or True), \
                        mock.patch.object(ranking, "baue_video", fake_baue), \
                        mock.patch.object(ranking.stand, "commit_push", lambda *a, **k: True), \
                        mock.patch.object(ranking.stand, "summary") as summary_mock, \
                        mock.patch.object(ranking.daily_publish, "youtube_upload", upload):
                    rc = ranking.main()
                self.assertEqual(rc, 0)
                self.assertTrue(upload.called)
                kw = upload.call_args.kwargs
                self.assertIn("titel_voll", kw)
                self.assertIn("beschreibung_text", kw)
                self.assertIn("tags_liste", kw)
                self.assertEqual(upload.call_args.kwargs.get("publish_at") is not None, True)
                slot = stand.parse_iso(upload.call_args.kwargs["publish_at"]).astimezone(stand.BERLIN)
                self.assertEqual(slot.hour, 20)
                with open("data/ranking.jsonl", encoding="utf-8") as f:
                    zeilen = [json.loads(z) for z in f if z.strip()]
                self.assertEqual(len(zeilen), 1)
                z = zeilen[0]
                self.assertEqual(z["video_id"], "YT123")
                self.assertEqual(z["kind"], "ranking")
                self.assertEqual(z["variante"], "ranking-top5")
                self.assertEqual(len(z["clips"]), 5)
                self.assertEqual(sorted(c["platz"] for c in z["clips"]), [1, 2, 3, 4, 5])
                self.assertEqual(len({c["clip_id"] for c in z["clips"]}), 5)
                self.assertEqual(len(z["clip_ids"]), 5)
                datum = z["datum"]
                with open(f"data/ranking/{datum}.json", encoding="utf-8") as f:
                    zustand = json.load(f)
                self.assertEqual(zustand["status"], "fertig")
                self.assertEqual(zustand["video_id"], "YT123")
                self.assertEqual(zustand["kind"], "ranking")
                self.assertEqual(zustand["variante"], "ranking-top5")
                self.assertNotIn("tiktok_status", zustand)
                summ_text = summary_mock.call_args[0][0]
                self.assertIn("- TikTok: uebersprungen (ZERNIO_API_KEY fehlt)", summ_text)
            finally:
                os.chdir(alt)

    def test_views_trennt_ranking_von_normalen_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            alt = os.getcwd()
            os.chdir(tmp)
            os.makedirs("data/uploads", exist_ok=True)
            try:
                alt_zeit = stand.iso_utc(datetime.now(timezone.utc) - timedelta(days=4))
                with open("data/uploads.jsonl", "w", encoding="utf-8") as f:
                    for vid, titel in (("NORMAL1", "Normaler Clip"), ("NORMAL2", "Zweiter Clip")):
                        f.write(json.dumps({"video_id": vid, "streamer": "anna", "kind": "clip",
                                            "variante": "v4-klassisch-schnitt", "intro_gebaut": True,
                                            "intro_modus": "klassisch", "laenge": 20,
                                            "score": 60, "signale": {"views": 100},
                                            "publish_at": ""}) + "\n")
                with open("data/ranking.jsonl", "w", encoding="utf-8") as f:
                    f.write(json.dumps({"datum": "2026-12-19", "video_id": "RANK1", "kind": "ranking",
                                        "variante": "ranking-top5", "publish_at": "",
                                        "titel": "Top 5 Twitch Clips der Woche: Anna, Bob, Carla",
                                        "clips": [{"platz": i, "clip_id": f"c{i}"} for i in range(1, 6)]}) + "\n")
                infos = {
                    "NORMAL1": {"video_id": "NORMAL1", "kanal": "K", "titel": "Normaler Clip",
                                "veroeffentlicht": alt_zeit, "views": 100, "likes": 5,
                                "kommentare": 1},
                    "NORMAL2": {"video_id": "NORMAL2", "kanal": "K", "titel": "Zweiter Clip",
                                "veroeffentlicht": alt_zeit, "views": 80, "likes": 3,
                                "kommentare": 0},
                    "RANK1": {"video_id": "RANK1", "kanal": "K",
                              "titel": "Top 5 Twitch Clips der Woche: Anna, Bob, Carla",
                              "veroeffentlicht": alt_zeit, "views": 250, "likes": 20,
                              "kommentare": 4},
                }
                with mock.patch.dict(os.environ, {"YT_API_KEY": "x"}, clear=False), \
                        mock.patch.object(views, "video_infos", lambda ids: {i: infos[i] for i in ids}), \
                        mock.patch.object(views, "kanal_videos", lambda k: []), \
                        mock.patch.object(views.stand, "commit_push", lambda *a, **k: True):
                    rc = views.main()
                self.assertEqual(rc, 0)
                with open("data/viewsberichte_de.md", encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("2 Videos ausgewertet", text)
                self.assertIn("## Ranking", text)
                self.assertIn("1 Ranking-Videos ausgewertet", text)
                self.assertIn("https://youtu.be/RANK1", text)
                self.assertIn("https://youtu.be/NORMAL1", text)
                ranking_teil = text.split("## Ranking", 1)[1]
                self.assertIn("RANK1", ranking_teil)
                self.assertNotIn("NORMAL1", ranking_teil)
                self.assertNotIn("RANK1", text.split("## Ranking", 1)[0])
            finally:
                os.chdir(alt)

    def test_views_zaehlt_kanal_videos_ohne_zuordnung_getrennt(self):
        with tempfile.TemporaryDirectory() as tmp:
            alt = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("data/uploads", exist_ok=True)
                alt_zeit = stand.iso_utc(datetime.now(timezone.utc) - timedelta(days=4))
                with open("data/uploads.jsonl", "w", encoding="utf-8") as f:
                    f.write(json.dumps({"video_id": "NORMAL1", "streamer": "anna", "kind": "clip",
                                        "variante": "v4-klassisch-schnitt", "intro_gebaut": True,
                                        "intro_modus": "klassisch", "laenge": 20,
                                        "score": 60, "signale": {"views": 100},
                                        "publish_at": ""}) + "\n")
                infos = {
                    "NORMAL1": {"video_id": "NORMAL1", "kanal": "K", "titel": "Normaler Clip",
                                "veroeffentlicht": alt_zeit, "views": 100, "likes": 5,
                                "kommentare": 1},
                    "FREMD1": {"video_id": "FREMD1", "kanal": "K", "titel": "Fremdes Kanalvideo",
                               "veroeffentlicht": alt_zeit, "views": 9999, "likes": 500,
                               "kommentare": 50},
                }
                with mock.patch.dict(os.environ, {"YT_API_KEY": "x"}, clear=False), \
                        mock.patch.object(views, "video_infos", lambda ids: {i: infos[i] for i in ids}), \
                        mock.patch.object(views, "kanal_videos", lambda k: ["FREMD1"]), \
                        mock.patch.object(views.stand, "commit_push", lambda *a, **k: True):
                    rc = views.main()
                self.assertEqual(rc, 0)
                with open("data/viewsberichte_de.md", encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("1 Videos ausgewertet", text)
                self.assertIn("1 Kanal-Videos ohne Eintrag", text)
                self.assertNotIn("FREMD1", text)
                self.assertNotIn("9999 Views", text)
                self.assertIn("Median: 100 Views", text)
            finally:
                os.chdir(alt)

    def test_tiktok_nach_youtube_nutzt_gleichen_slot_und_kanal(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfad = os.path.join(tmp, "2026-12-22_astreamer.json")
            datei = os.path.join(tmp, "ranking.mp4")
            with open(datei, "wb") as f:
                f.write(b"video")
            zustand = {"datum": "2026-12-22", "kanal": "astreamer", "status": "fertig",
                       "video_id": "YT1", "publish_at": "2026-12-22T19:00:00Z"}
            stand.write_json(pfad, zustand)
            pushes = []

            def fake_push(pfade, msg, *a, **k):
                pushes.append((list(pfade), msg))
                if "vormerken" in msg:
                    self.assertEqual(stand.read_json(pfad, {}).get("tiktok_status"), "laeuft")
                return True

            tt = mock.Mock(return_value=("hochgeladen", "TT-1", ""))
            with mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "k", "TIKTOK_MAX_PRO_TAG": "0"}, clear=False), \
                    mock.patch.object(ranking.stand, "testlauf", lambda: False), \
                    mock.patch.object(ranking.stand, "commit_push", fake_push), \
                    mock.patch.object(ranking.daily_publish, "tiktok_upload", tt):
                tr = ranking.tiktok_nach_youtube(pfad, zustand, datei, "Top 5 Clips",
                                                 "2026-12-22T19:00:00Z", "astreamer",
                                                 datum="2026-12-22")
            self.assertEqual(tr["tiktok_status"], "fertig")
            self.assertEqual(tr["tiktok_id"], "TT-1")
            self.assertTrue(tr["datei_geaendert"])
            self.assertEqual(tt.call_args.kwargs.get("kanal"), "astreamer")
            self.assertEqual(tt.call_args.args[3], "2026-12-22T19:00:00Z")
            self.assertEqual(pushes[0], ([pfad], "Ranking TikTok vormerken: 2026-12-22"))
            d = stand.read_json(pfad, {})
            self.assertEqual(d["status"], "fertig")
            self.assertEqual(d["video_id"], "YT1")
            self.assertEqual(d["tiktok_status"], "fertig")
            self.assertEqual(d["tiktok_post_id"], "TT-1")

    def test_tiktok_laeuft_wird_nicht_erneut_gepostet(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfad = os.path.join(tmp, "2026-12-22.json")
            datei = os.path.join(tmp, "ranking.mp4")
            with open(datei, "wb") as f:
                f.write(b"video")
            stand.write_json(pfad, {"datum": "2026-12-22", "status": "fertig", "video_id": "YT1",
                                    "tiktok_status": "laeuft"})
            tt = mock.Mock()
            push = mock.Mock(return_value=True)
            with mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "k"}, clear=False), \
                    mock.patch.object(ranking.stand, "testlauf", lambda: False), \
                    mock.patch.object(ranking.stand, "commit_push", push), \
                    mock.patch.object(ranking.daily_publish, "tiktok_upload", tt):
                tr = ranking.tiktok_nach_youtube(pfad, {}, datei, "Top 5 Clips",
                                                 "2026-12-22T19:00:00Z", "haupt")
            self.assertEqual(tr["tiktok_status"], "laeuft")
            self.assertFalse(tr["datei_geaendert"])
            self.assertFalse(tt.called)
            self.assertFalse(push.called)

    def test_tiktok_fehler_aendert_youtube_status_nicht(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfad = os.path.join(tmp, "2026-12-22.json")
            datei = os.path.join(tmp, "ranking.mp4")
            with open(datei, "wb") as f:
                f.write(b"video")
            stand.write_json(pfad, {"datum": "2026-12-22", "status": "fertig",
                                    "video_id": "YT1"})
            tt = mock.Mock(return_value=("auth", None, "ZERNIO_API_KEY fehlt"))
            with mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "k", "TIKTOK_MAX_PRO_TAG": "0"}, clear=False), \
                    mock.patch.object(ranking.stand, "testlauf", lambda: False), \
                    mock.patch.object(ranking.stand, "commit_push", lambda *a, **k: True), \
                    mock.patch.object(ranking.daily_publish, "tiktok_upload", tt):
                tr = ranking.tiktok_nach_youtube(pfad, {}, datei, "Top 5 Clips",
                                                 "2026-12-22T19:00:00Z", "haupt")
            self.assertEqual(tr["tiktok_status"], "auth")
            self.assertTrue(tr["datei_geaendert"])
            d = stand.read_json(pfad, {})
            self.assertEqual(d["status"], "fertig")
            self.assertEqual(d["video_id"], "YT1")
            self.assertEqual(d["tiktok_status"], "auth")

    def test_tiktok_ohne_key_wird_uebersprungen(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfad = os.path.join(tmp, "2026-12-22.json")
            datei = os.path.join(tmp, "ranking.mp4")
            with open(datei, "wb") as f:
                f.write(b"video")
            stand.write_json(pfad, {"datum": "2026-12-22", "status": "fertig", "video_id": "YT1"})
            tt = mock.Mock()
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(ranking.stand, "testlauf", lambda: False), \
                    mock.patch.object(ranking.daily_publish, "tiktok_upload", tt):
                tr = ranking.tiktok_nach_youtube(pfad, {}, datei, "Top 5 Clips",
                                                 "2026-12-22T19:00:00Z", "haupt")
            self.assertEqual(tr["tiktok_status"], "uebersprungen")
            self.assertFalse(tt.called)
            self.assertNotIn("tiktok_status", stand.read_json(pfad, {}))

    def test_tiktok_ist_fuer_die_besten_clips_reserviert(self):
        with tempfile.TemporaryDirectory() as tmp:
            pfad = os.path.join(tmp, "2026-12-22.json")
            datei = os.path.join(tmp, "ranking.mp4")
            with open(datei, "wb") as f:
                f.write(b"video")
            stand.write_json(pfad, {"datum": "2026-12-22", "status": "fertig", "video_id": "YT1"})
            tt = mock.Mock()
            with mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "k"}, clear=True), \
                    mock.patch.object(ranking.stand, "testlauf", lambda: False), \
                    mock.patch.object(ranking.daily_publish, "tiktok_upload", tt):
                tr = ranking.tiktok_nach_youtube(pfad, {}, datei, "Top 5 Clips",
                                                 "2026-12-22T19:00:00Z", "haupt")
            self.assertEqual(tr["tiktok_status"], "uebersprungen")
            self.assertFalse(tt.called)
            self.assertIn("reserviert", tr["grund"])
            self.assertNotIn("tiktok_status", stand.read_json(pfad, {}))

    def test_youtube_upload_nutzt_fertige_ranking_texte(self):
        erfasst = {}

        class Creds:
            def __init__(self, *a, **k):
                pass

        class Media:
            def __init__(self, *a, **k):
                pass

        class Req:
            def next_chunk(self):
                return None, {"id": "YT999"}

        class Videos:
            def insert(self, **kw):
                erfasst["body"] = kw["body"]
                return Req()

        class YT:
            def videos(self):
                return Videos()

        google = types.ModuleType("google")
        oauth2 = types.ModuleType("google.oauth2")
        creds_mod = types.ModuleType("google.oauth2.credentials")
        creds_mod.Credentials = Creds
        gc = types.ModuleType("googleapiclient")
        disc = types.ModuleType("googleapiclient.discovery")
        disc.build = lambda *a, **k: YT()
        http = types.ModuleType("googleapiclient.http")
        http.MediaFileUpload = Media
        module = {"google": google, "google.oauth2": oauth2,
                  "google.oauth2.credentials": creds_mod, "googleapiclient": gc,
                  "googleapiclient.discovery": disc, "googleapiclient.http": http}
        env = {"YT_CLIENT_ID": "a", "YT_CLIENT_SECRET": "b", "YT_REFRESH_TOKEN": "c"}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(sys.modules, module), \
                mock.patch.dict(os.environ, env, clear=False):
            datei = os.path.join(tmp, "v.mp4")
            open(datei, "wb").close()
            status, vid, grund = daily_publish.youtube_upload(
                datei, "Fallback", "anna", publish_at="",
                titel_voll="Top 5 Twitch Clips der Woche: Anna, Bob, Carla",
                beschreibung_text="1. Anna: Kurz – Ganzer Stream: https://twitch.tv/videos/1?t=1h",
                tags_liste=["#Anna", "Twitch", "Clip"],
            )
        self.assertEqual((status, vid, grund), ("hochgeladen", "YT999", ""))
        snip = erfasst["body"]["snippet"]
        self.assertEqual(snip["title"], "Top 5 Twitch Clips der Woche: Anna, Bob, Carla")
        self.assertEqual(snip["description"],
                         "1. Anna: Kurz – Ganzer Stream: https://twitch.tv/videos/1?t=1h")
        self.assertEqual(snip["tags"], ["#Anna", "Twitch", "Clip"])


if __name__ == "__main__":
    unittest.main()
