"""Tests fuer Anzeigenamen, Titel, Hashtags, Beschreibung und Speichern pro Upload.

Alles mit erfundenen Daten, ohne Netzwerk, Gemini, YouTube oder ffmpeg (Attrappen im PATH).
Aufruf: python3 -m unittest discover -s tests
"""
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import anzeigenamen  # noqa: E402
import daily_publish  # noqa: E402
import sprachen  # noqa: E402
import stand  # noqa: E402
import titel  # noqa: E402
import views  # noqa: E402


class CwdMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self._alt_token = anzeigenamen._token
        anzeigenamen._token = None

    def tearDown(self):
        anzeigenamen._token = self._alt_token
        os.chdir(self.old_cwd)
        self.tmp.cleanup()


class AnzeigenamenTests(CwdMixin, unittest.TestCase):
    def test_datei_override_und_fallback_login(self):
        stand.write_json("data/anzeigenamen.json", {
            "montanablack88": "Montana Black",
            "letshugotv": {"name": "Hugo", "hashtag": "HugoTV"},
        })
        with mock.patch.dict(os.environ, {"TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": ""},
                             clear=False):
            self.assertEqual(anzeigenamen.anzeigename("montanablack88"), "Montana Black")
            self.assertEqual(anzeigenamen.anzeigename("MONTANABLACK88"), "Montana Black")
            self.assertEqual(anzeigenamen.anzeigename("letshugotv"), "Hugo")
            self.assertEqual(anzeigenamen.hashtag_name("letshugotv"), "HugoTV")
            self.assertEqual(anzeigenamen.hashtag_name("montanablack88"), "Montana Black")
            self.assertEqual(anzeigenamen.anzeigename("unbekannt"), "unbekannt")

    def test_twitch_display_name_wird_genutzt(self):
        antworten = {
            "https://id.twitch.tv/oauth2/token": {"access_token": "tok"},
        }

        class FakeResponse(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else req
            if url in antworten:
                return FakeResponse(json.dumps(antworten[url]).encode())
            if "helix/users" in url and "login=trymacs" in url:
                return FakeResponse(json.dumps({"data": [{"display_name": "Trymacs"}]}).encode())
            if "helix/videos" in url and "id=12345" in url:
                return FakeResponse(json.dumps({"data": [{
                    "title": "CraftAttack 14 Tag 2", "game_name": "Minecraft"}]}).encode())
            raise RuntimeError("unerwartete URL")

        with mock.patch.dict(os.environ, {"TWITCH_CLIENT_ID": "cid",
                                          "TWITCH_CLIENT_SECRET": "secret"}, clear=False), \
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(anzeigenamen.anzeigename("trymacs"), "Trymacs")
            info = anzeigenamen.vod_info("12345")
        self.assertEqual(info, {"titel": "CraftAttack 14 Tag 2", "kategorie": "Minecraft"})
        self.assertEqual(anzeigenamen.vod_id_aus_url("https://www.twitch.tv/videos/98765"),
                         "98765")

    def test_fehler_bei_twitch_faellt_auf_login_zurueck(self):
        with mock.patch.dict(os.environ, {"TWITCH_CLIENT_ID": "cid",
                                          "TWITCH_CLIENT_SECRET": "secret"}, clear=False), \
                mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertEqual(anzeigenamen.anzeigename("papaplatte"), "papaplatte")
            self.assertEqual(anzeigenamen.vod_info("1"), {})

    def test_streamer_aus_streamers_txt_gilt_als_deutsch(self):
        self.assertTrue(sprachen.ist_deutscher_streamer("letshugotv"))
        self.assertFalse(sprachen.ist_deutscher_streamer("niemand_xyz"))


class TitelRegelnTests(unittest.TestCase):
    def test_hashtag_ohne_leerzeichen(self):
        self.assertEqual(titel.hashtag("Montana Black"), "#MontanaBlack")
        self.assertEqual(titel.hashtag("GTA V"), "#GTAV")
        self.assertEqual(titel.hashtag("  "), "")

    def test_situations_tags_feste_liste(self):
        self.assertEqual(titel.SITUATIONS_TAGS,
                         ("Crashout", "FunnyMoment", "Fail", "Clutch", "Reaktion", "Action"))
        self.assertEqual(titel.situations_tag("crashout"), "Crashout")
        self.assertEqual(titel.situations_tag("#Clutch"), "Clutch")
        self.assertEqual(titel.situations_tag("irgendwas"), "")

    def test_titel_aufbau_umlaute_und_hashtags(self):
        text, voll, tags = titel.titel_mit_tags(
            "letshugotv: Hört den Schock seines Lebens bei CraftAttack 14 #viral",
            anzeigename="Hugo", login="letshugotv", spiel_oder_event="CraftAttack 14",
            situation_tag="Crashout",
        )
        self.assertEqual(text, "Hugo: Hört den Schock seines Lebens bei CraftAttack 14")
        self.assertEqual(voll, text + " #Hugo #CraftAttack14 #Crashout")
        self.assertEqual(tags, ["#Hugo", "#CraftAttack14", "#Crashout"])
        self.assertNotIn("#viral", voll)
        self.assertNotIn("letshugotv", voll)

    def test_login_am_anfang_wird_durch_anzeigename_ersetzt(self):
        text, _voll, _tags = titel.titel_mit_tags(
            "montanablack88: Rastet komplett aus", anzeigename="Montana Black",
            login="montanablack88", spiel_oder_event="", situation_tag="",
        )
        self.assertEqual(text, "Montana Black: Rastet komplett aus")

    def test_text_max_60_gesamt_max_100_max_3_tags(self):
        roh = "Trymacs: " + " ".join(["sehr langes wort"] * 20)
        text, voll, tags = titel.titel_mit_tags(
            roh, anzeigename="Trymacs", spiel_oder_event="Minecraft",
            situation_tag="Action",
        )
        self.assertLessEqual(len(text), 60)
        self.assertLessEqual(len(voll), 100)
        self.assertLessEqual(len(tags), 3)
        self.assertEqual(voll, text + " #Trymacs #Minecraft #Action")

    def test_generisches_faellt_weg_und_max_3(self):
        self.assertEqual(titel.tags_fuer("Hugo", "Minecraft", "Fail"),
                         ["#Hugo", "#Minecraft", "#Fail"])
        self.assertEqual(titel.tags_fuer("Hugo", "#viral", "Fail"), ["#Hugo", "#Fail"])
        self.assertEqual(titel.tags_fuer("Hugo", "", ""), ["#Hugo"])

    def test_suchsatz_und_api_tags(self):
        self.assertEqual(titel.suchsatz("Montana Black", "Rastet komplett aus", "Minecraft"),
                         "Montana Black Rastet komplett aus in Minecraft – Twitch Clip")
        self.assertEqual(titel.suchsatz("Hugo", "Lacht sich kaputt", ""),
                         "Hugo Lacht sich kaputt – Twitch Clip")
        self.assertEqual(titel.api_tags("Montana Black", "CraftAttack 14", "Crashout"),
                         ["MontanaBlack", "CraftAttack14", "Crashout", "Twitch", "Clip"])

    def test_umlaut_anweisung_ist_deutlich(self):
        self.assertIn("ä, ö, ü, ß", titel.UMLAUTE_HINWEIS)
        self.assertIn("nie ae, oe, ue oder ss", titel.UMLAUTE_HINWEIS)


class PublishTitelTests(CwdMixin, unittest.TestCase):
    def test_youtube_titel_und_beschreibung(self):
        anzeigename = "Montana Black"
        roh = "montanablack88: Rastet komplett aus bei CraftAttack 14 #viral"
        text, voll, tags = titel.titel_mit_tags(
            roh, anzeigename=anzeigename, login="montanablack88",
            spiel_oder_event="CraftAttack 14", situation_tag="Crashout",
        )
        self.assertEqual(daily_publish.youtube_titel(roh, anzeigename, "CraftAttack 14", "Crashout"),
                         voll)
        situation = titel.situation_aus_titel(text, anzeigename, "montanablack88")
        beschr = daily_publish.beschreibung(
            "Hook", anzeigename, situation, "CraftAttack 14",
            "https://www.twitch.tv/videos/111", 3661, tags=tags, login="montanablack88",
        )
        zeilen = beschr.split("\n\n")
        self.assertEqual(zeilen[0],
                         "Montana Black Rastet komplett aus bei CraftAttack 14 – Twitch Clip")
        self.assertIn("Ganzer Stream: https://www.twitch.tv/videos/111?t=1h1m1s", zeilen[1])
        self.assertIn("Kanal: twitch.tv/montanablack88", zeilen[1])
        self.assertEqual(zeilen[2], "#MontanaBlack #CraftAttack14 #Crashout")
        self.assertNotIn("#shorts", beschr)
        self.assertNotIn("#viral", beschr)


def _fake_tools(tmp, mit_whisper=True):
    bin_dir = os.path.join(tmp, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    ffprobe = f"""#!{sys.executable}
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
"""
    ffmpeg = f"""#!{sys.executable}
import sys
with open(sys.argv[-1], "wb") as f:
    f.write(b"fake-media")
"""
    for name, text in (("ffprobe", ffprobe), ("ffmpeg", ffmpeg)):
        pfad = os.path.join(bin_dir, name)
        with open(pfad, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(pfad, os.stat(pfad).st_mode | stat.S_IEXEC)
    lib_dir = os.path.join(tmp, "lib")
    os.makedirs(lib_dir, exist_ok=True)
    whisper = "raise ImportError('Whisper im Test absichtlich nicht verfuegbar')\n"
    if mit_whisper:
        whisper = '''
class _W:
    def __init__(self, word, start, end):
        self.word, self.start, self.end = word, start, end
class _S:
    def __init__(self, words):
        self.words = words
class _Info:
    language = "de"
class WhisperModel:
    def __init__(self, *a, **k):
        pass
    def transcribe(self, *a, **k):
        woerter = [_W(w, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate(
            ["Hallo", "zusammen", "heute", "geht", "es", "rund", "im", "Stream", "und", "wir",
             "lachen", "viel", "ueber", "den", "Clip", "und", "es", "wird", "laut", "hier",
             "noch", "mehr", "text", "fuer", "die", "dreissig", "sekunden", "grenze"])]
        return [_S(woerter)], _Info()
'''
    with open(os.path.join(lib_dir, "faster_whisper.py"), "w", encoding="utf-8") as f:
        f.write(whisper)
    return bin_dir, lib_dir


def _fake_env(bin_dir, lib_dir, extra=None):
    env = dict(os.environ)
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    env["PYTHONPATH"] = lib_dir + os.pathsep + env.get("PYTHONPATH", "")
    env.update(extra or {})
    return env


class FinalizeInfoNeuTests(unittest.TestCase):
    def test_transkript_anfang_max_300_zeichen_nach_intro(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir, lib_dir = _fake_tools(tmp, mit_whisper=True)
            env = _fake_env(bin_dir, lib_dir, {
                "FINAL_INTRO": "0", "FINAL_WHISPER_LANG": "de", "FINAL_PAUSEN": "0",
            })
            src = os.path.join(tmp, "quelle.mp4")
            face = os.path.join(tmp, "facecam.json")
            dst = os.path.join(tmp, "clips", "end.mp4")
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(src, "wb") as f:
                f.write(b"video")
            with open(face, "w", encoding="utf-8") as f:
                f.write('{"found": false, "reason": "Test"}')
            r = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS, "finalize.py"), src, face, dst],
                capture_output=True, text=True, env=env, cwd=tmp, timeout=120,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            info_pfad = os.path.splitext(dst)[0] + "_info.json"
            with open(info_pfad, encoding="utf-8") as f:
                info = json.load(f)
            self.assertFalse(info["intro_gebaut"])
            self.assertEqual(info["intro_fehler"], "Intro abgeschaltet")
            anfang = info["transkript_anfang"]
            self.assertTrue(anfang.startswith("Hallo zusammen"))
            self.assertLessEqual(len(anfang), 300)
            self.assertNotIn("grenze", anfang)  # Wort jenseits von 10 s fehlt


class UploadFelderTests(CwdMixin, unittest.TestCase):
    def _vorbereiten(self, mit_intro, info, laenge=25.0):
        os.makedirs(os.path.join("clips", "500"), exist_ok=True)
        stand.write_json(os.path.join("data", "anzeigenamen.json"), {
            "montanablack88": "Montana Black"})
        stand.write_json(os.path.join("clips", "500", "1_demo.json"), {
            "geprueft": True, "title": "montanablack88: Rastet komplett aus #viral",
            "titel_roh": "montanablack88: Rastet komplett aus #viral",
            "kind": "reaktion", "spiel": "Minecraft", "event": "CraftAttack 14",
            "situations_tag": "crashout", "hook_text": "Er rastet komplett aus",
            "score": 9.0, "laenge": laenge, "start_abs": 100, "end_abs": 125,
            "peak_start": 8.5, "intro_start": 8.5,
        })
        for name in ("1_demo.mp4", "1_demo_src.mp4"):
            with open(os.path.join("clips", "500", name), "wb") as f:
                f.write(b"video")
        stand.write_json("gruppe.json", [{
            "run_id": 500, "clip": "1_demo", "streamer": "montanablack88", "vod_id": "111",
            "vod_url": "https://www.twitch.tv/videos/111", "publish_at": "",
            "intro": mit_intro,
        }])

        def fake_run(cmd, *args, **kwargs):
            final = cmd[-1]
            with open(final, "wb") as f:
                f.write(b"final")
            info_pfad = os.path.splitext(final)[0] + "_info.json"
            with open(info_pfad, "w", encoding="utf-8") as f:
                json.dump(info, f)
            return types.SimpleNamespace(returncode=0)

        yt = mock.Mock(return_value=("hochgeladen", "YTID123", ""))
        tt = mock.Mock(return_value={"tiktok_status": "uebersprungen", "tiktok_id": None,
                                     "grund": "", "stoppt": "", "datei_geaendert": False})
        return fake_run, yt, tt

    def _lauf(self, fake_run, yt, tt):
        with mock.patch.dict(os.environ, {
                "TESTLAUF": "", "GITHUB_RUN_ID": "999", "GRUPPE_NR": "1",
                "GITHUB_STEP_SUMMARY": "", "TIKTOK_AKTIV": "false",
                "TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": ""}, clear=False), \
                mock.patch.object(stand, "git_pull", return_value=True), \
                mock.patch.object(stand, "upload_limit_grund", return_value=""), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                mock.patch.object(daily_publish, "quota_rest", return_value=(0, {})), \
                mock.patch.object(daily_publish, "youtube_upload", yt), \
                mock.patch.object(daily_publish, "tiktok_nach_youtube", tt), \
                mock.patch.object(daily_publish.subprocess, "run", side_effect=fake_run), \
                redirect_stdout(io.StringIO()):
            return daily_publish.gruppe("gruppe.json")

    def test_intro_gebaut_wird_aus_info_gelesen_und_alle_felder_gespeichert(self):
        fake_run, yt, tt = self._vorbereiten(True, {
            "untertitel": True, "intro_gebaut": True, "intro_fehler": "",
            "transkript_anfang": "Er rastet komplett aus und dann passiert etwas Verruecktes",
        })
        self.assertEqual(self._lauf(fake_run, yt, tt), 0)
        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        self.assertTrue(upload["intro_angefordert"])
        self.assertTrue(upload["intro_gebaut"])
        self.assertEqual(upload["intro_fehler"], "")
        self.assertEqual(upload["intro_modus"], "klassisch")
        self.assertEqual(upload["variante"], "v4-klassisch-ohne-schnitt")
        self.assertEqual(upload["peak_start"], 8.5)
        self.assertEqual(upload["intro_start"], 8.5)
        self.assertEqual(upload["vorlauf_s"], 8.5)
        self.assertEqual(upload["nachlauf_s"], 16.5)
        self.assertEqual(upload["hook_text"], "Er rastet komplett aus")
        self.assertEqual(upload["titel_roh"], "montanablack88: Rastet komplett aus #viral")
        self.assertEqual(upload["anzeigename"], "Montana Black")
        self.assertEqual(upload["spiel"], "Minecraft")
        self.assertEqual(upload["event"], "CraftAttack 14")
        self.assertEqual(upload["kind"], "reaktion")
        self.assertEqual(upload["situations_tag"], "Crashout")
        self.assertIn("Verruecktes", upload["transkript_anfang"])
        self.assertEqual(upload["title"],
                         "Montana Black: Rastet komplett aus #MontanaBlack #Minecraft #Crashout")
        # youtube_upload bekommt rohen Titel und Regeln
        _args, kwargs = yt.call_args
        self.assertEqual(_args[1], "montanablack88: Rastet komplett aus #viral")
        self.assertEqual(kwargs["anzeigename"], "Montana Black")
        self.assertEqual(kwargs["spiel_event"], "Minecraft")
        self.assertEqual(kwargs["situations_tag"], "Crashout")
        # Ergebniszeile hat dieselben Felder wie uploads.jsonl
        erg = stand.read_json(os.path.join("data", "gruppen", "999_1_1.json"), {})
        self.assertEqual(set(erg["clips"][0]["zeile"].keys()), set(stand.ROW_FIELDS))

    def test_intro_angefordert_aber_gescheitert_ist_v3_ohne_intro(self):
        fake_run, yt, tt = self._vorbereiten(True, {
            "untertitel": True, "intro_gebaut": False,
            "intro_fehler": "intro.py fehlgeschlagen (Rueckgabewert 1)",
            "transkript_anfang": "Text",
        })
        self.assertEqual(self._lauf(fake_run, yt, tt), 0)
        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        self.assertTrue(upload["intro_angefordert"])
        self.assertFalse(upload["intro_gebaut"])
        self.assertIn("fehlgeschlagen", upload["intro_fehler"])
        self.assertEqual(upload["intro_modus"], "kein")
        self.assertEqual(upload["variante"], "v4-ohne-intro-ohne-schnitt")
        # vorlauf ohne Intro: vom Clipanfang bis peak_start
        self.assertEqual(upload["vorlauf_s"], 8.5)

    def test_ohne_intro_kein_v3_intro(self):
        fake_run, yt, tt = self._vorbereiten(False, {
            "untertitel": True, "intro_gebaut": False, "intro_fehler": "Intro abgeschaltet",
            "transkript_anfang": "Text",
        })
        self.assertEqual(self._lauf(fake_run, yt, tt), 0)
        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        self.assertFalse(upload["intro_angefordert"])
        self.assertFalse(upload["intro_gebaut"])
        self.assertEqual(upload["intro_fehler"], "")
        self.assertEqual(upload["intro_modus"], "kein")
        self.assertEqual(upload["variante"], "v4-ohne-intro-ohne-schnitt")

    def test_loop_modus_schnitte_und_variante(self):
        fake_run, yt, tt = self._vorbereiten(True, {
            "untertitel": True, "intro_gebaut": True, "intro_modus": "loop",
            "intro_fehler": "", "peak_start": 9.2, "intro_start": 9.2,
            "transkript_anfang": "Text",
        })
        # review.json (= NAME.json) traegt die Schnitte und Laengen aus review_clips.py.
        meta_pfad = os.path.join("clips", "500", "1_demo.json")
        meta = stand.read_json(meta_pfad, {})
        meta.update({"schnitte": [{"von": 1.0, "bis": 3.5, "grund": "Warten"}],
                     "laenge_vor_schnitt": 25.0, "laenge_nach_schnitt": 22.5,
                     "laenge": 22.5})
        stand.write_json(meta_pfad, meta)
        self.assertEqual(self._lauf(fake_run, yt, tt), 0)
        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        self.assertEqual(upload["variante"], "v4-loop-schnitt")
        self.assertEqual(upload["intro_modus"], "loop")
        self.assertEqual(upload["peak_start"], 9.2)
        self.assertEqual(upload["intro_start"], 9.2)
        self.assertEqual(upload["schnitte"], [{"von": 1.0, "bis": 3.5, "grund": "Warten"}])
        self.assertEqual(upload["laenge_vor_schnitt"], 25.0)
        self.assertEqual(upload["laenge_nach_schnitt"], 22.5)
        self.assertEqual(upload["nachlauf_s"], 13.3)
        self.assertEqual(set(upload["schnitte"][0].keys()), {"von", "bis", "grund"})


class ViewsIntroTests(CwdMixin, unittest.TestCase):
    def test_gruppen_nach_intro_gebaut_und_laenge_getrennt(self):
        self.assertEqual(views.intro_gruppe(True), "mit Intro")
        self.assertEqual(views.intro_gruppe(False), "ohne Intro")
        self.assertEqual(views.intro_gruppe(None), "unbekannt (alt)")

        def video(i, intro, laenge):
            return {
                "video_id": f"v{i}", "kanal": "K", "titel": f"T{i}",
                "veroeffentlicht": "2026-12-01T10:00:00Z", "views": 100 + i * 50,
                "likes": 1, "kommentare": 0, "streamer": "demo", "kind": "witz",
                "laenge": laenge, "score": 8, "einzelnoten": {}, "signale": {},
                "variante": "v3-intro" if intro else "v3-ohne-intro", "intro_gebaut": intro,
            }
        videos = [video(i, i % 2 == 0, 20 if i < 10 else 30) for i in range(20)]
        text = views.bericht(videos, 0)
        self.assertIn("## Intro", text)
        self.assertIn("| mit Intro |", text)
        self.assertIn("| ohne Intro |", text)
        self.assertIn("## Laenge", text)
        self.assertIn("| bis 20 s |", text)
        self.assertIn("| 21-35 s |", text)
        # Intro-Modus wird getrennt ausgewertet (loop / klassisch / kein / unbekannt (alt)).
        self.assertEqual(views.intro_modus_gruppe("loop"), "loop")
        self.assertEqual(views.intro_modus_gruppe("klassisch"), "klassisch")
        self.assertEqual(views.intro_modus_gruppe("kein"), "kein")
        self.assertEqual(views.intro_modus_gruppe(None), "unbekannt (alt)")
        modi = ["loop" if i % 3 == 0 else "klassisch" if i % 3 == 1 else "kein"
                for i in range(20)]
        videos2 = []
        for i, v in enumerate(videos):
            v2 = dict(v)
            v2["intro_modus"] = modi[i]
            videos2.append(v2)
        text2 = views.bericht(videos2, 0)
        self.assertIn("## Intro-Modus", text2)
        self.assertIn("| loop |", text2)
        self.assertIn("| klassisch |", text2)
        self.assertIn("| kein |", text2)


if __name__ == "__main__":
    unittest.main()
