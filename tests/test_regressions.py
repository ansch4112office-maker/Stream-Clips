"""Regressionstests fuer die Fehlerkorrekturen aus der Bug-Jagd.

Alles ohne Netzwerk, ffmpeg, Gemini oder Zugangsdaten: externe Werkzeuge werden durch
Attrappen im PATH oder durch Mocks ersetzt. Aufruf: python3 -m unittest discover -s tests
"""
import difflib
import importlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import abschluss  # noqa: E402
import daily_publish  # noqa: E402
import detect_facecam  # noqa: E402
import gemini  # noqa: E402
import stand  # noqa: E402
import views  # noqa: E402

PICK = os.path.join(SCRIPTS, "pick_clips.py")
CHAT_PEAKS = os.path.join(SCRIPTS, "chat_peaks.py")


class CwdMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp.name)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.tmp.cleanup()


def _pick_latest(**extra):
    d = {
        "duration_sec": 600, "offset_sec": 0, "transcript": [], "words": [],
        "loud_moments": [], "language": "de",
    }
    d.update(extra)
    return d


def _run_pick(latest, answer, env=None):
    """Fuehrt pick_clips.py mit gefaelschtem Gemini aus und gibt (Modul, Ergebnis) zurueck."""
    old_argv = sys.argv
    old_gemini = sys.modules.get("gemini")
    fake = types.ModuleType("gemini")
    fake.calls = []

    def ask(parts, schema, **kw):
        fake.calls.append((parts, schema, kw))
        return answer

    fake.ask = ask
    sys.modules["gemini"] = fake
    try:
        with mock.patch.dict(os.environ, env or {}, clear=False):
            for key in ("MAX_CLIPS", "MIN_FINAL", "CHAT_MIN_RATIO", "CHAT_WEIGHT", "LAUT_WEIGHT"):
                if not env or key not in env:
                    os.environ.pop(key, None)
            with open("latest.json", "w", encoding="utf-8") as f:
                json.dump(latest, f)
            sys.argv = ["pick_clips.py", "latest.json", "clips.json"]
            with redirect_stdout(io.StringIO()):
                mod = runpy_run(PICK)
            with open("clips.json", encoding="utf-8") as f:
                out = json.load(f)
        return mod, out
    finally:
        sys.argv = old_argv
        if old_gemini is None:
            sys.modules.pop("gemini", None)
        else:
            sys.modules["gemini"] = old_gemini


def runpy_run(path):
    import runpy

    return runpy.run_path(path, run_name="modul_im_test")


class PickClipsRegressionTests(CwdMixin, unittest.TestCase):
    def test_locate_ähnlichkeit_und_zeit_aus_demselben_treffer(self):
        quote_woerter = ["eins", "zwei", "drei", "vier", "fuenf",
                         "sechs", "sieben", "acht", "neun", "zehn"]
        quote = " ".join(quote_woerter)
        far = ["eins", "zwei", "drei", "vier", "fuenf",
               "sechs", "sieben", "acht", "neun", "zehn"]
        near = ["eins", "zwei", "drei", "vier", "fuenf",
                "sechs", "sieben", "acht", "neun", "zehm"]
        words = []
        t = 80.0
        for w in far:
            words.append({"word": w, "start": t, "end": t + 0.4})
            t += 0.5
        near_start = 99.0
        t = near_start
        for w in near:
            words.append({"word": w, "start": t, "end": t + 0.4})
            t += 0.5
        mod, _ = _run_pick(_pick_latest(words=words), {"clips": []})
        erwartet = difflib.SequenceMatcher(None, quote, " ".join(near)).ratio()
        self.assertGreaterEqual(erwartet, 0.98)  # sonst greift der Naehe-Vorzug nicht
        r, start, end = mod["locate"](quote, 100.0)
        self.assertEqual(start, near_start)  # der naehere Treffer gewinnt
        self.assertAlmostEqual(r, erwartet, places=6)  # Wert gehoert zum selben Treffer
        self.assertLess(r, 1.0)

    def test_nie_mehr_als_max_clips(self):
        top = [
            {"start": 100, "end": 130, "clips": 3, "creators": 3, "views": 5000, "clip_points": 3.5},
            {"start": 200, "end": 230, "clips": 4, "creators": 4, "views": 9000, "clip_points": 3.5},
        ]
        antwort = {"clips": [{
            "start": 400, "end": 430, "first_words": "", "last_words": "",
            "title": "Zusatzclip", "kind": "witz", "score": 10, "reason": "gut",
            "braucht_ueberlaenge": False,
        }]}
        mod, out = _run_pick(_pick_latest(top_clip_moments=top), antwort,
                             env={"MAX_CLIPS": "2", "MIN_FINAL": "4.0"})
        self.assertEqual(mod["MAX_CLIPS"], 2)
        self.assertLessEqual(len(out["clips"]), 2)
        self.assertEqual(len(out["clips"]), 2)

    def test_chat_punkte_nutzen_chat_min_ratio(self):
        moment = {
            "type": "chat", "start": 100.0, "end": 130.0, "event_start": 100.0,
            "event_end": 130.0, "chat_factor": 4.0, "clips": 0, "clip_creators": 0,
            "views": 0, "clip_points": 0.0, "factor": 4.0,
        }
        mod, _ = _run_pick(_pick_latest(chat_moments=[moment]), {"clips": []},
                           env={"CHAT_MIN_RATIO": "5"})
        _clip_p, chat_f, chat_p, _zb, _cb = mod["signal_values"](100, 130)
        self.assertEqual(chat_f, 4.0)
        self.assertEqual(chat_p, 0.0)  # unter der Schwelle von 5 gibt es keine Chat-Punkte
        # Ab der Schwelle gibt es Punkte nach der Formel mit CHAT_MIN_RATIO (nicht fest 3).
        moment2 = dict(moment, chat_factor=6.0)
        mod, _ = _run_pick(_pick_latest(chat_moments=[moment2]), {"clips": []},
                           env={"CHAT_MIN_RATIO": "5"})
        _clip_p, chat_f, chat_p, _zb, _cb = mod["signal_values"](100, 130)
        self.assertEqual(chat_f, 6.0)
        self.assertAlmostEqual(chat_p, (1.0 + (6.0 - 5.0) * 0.5) * 1.4, places=6)


class DailyPublishRegressionTests(CwdMixin, unittest.TestCase):
    def test_titel_bleibt_auch_bei_langen_hashtags_max_100(self):
        faelle = [("a" * 80, "b" * 60), ("a" * 300, ""), ("", "b" * 300), ("x" * 95, "y" * 20)]
        for streamer, spiel in faelle:
            with self.subTest(streamer=len(streamer), spiel=len(spiel)):
                titel = daily_publish.youtube_titel("Ein langer Titel " * 10, streamer, spiel)
                self.assertLessEqual(len(titel), 100)
                self.assertEqual(titel, titel.strip())

    def test_zeitmarke_stuerzt_bei_inf_und_nan_nicht_ab(self):
        self.assertEqual(daily_publish.zeitmarke("inf"), "")
        self.assertEqual(daily_publish.zeitmarke(float("inf")), "")
        self.assertEqual(daily_publish.zeitmarke("nan"), "")
        self.assertEqual(daily_publish.zeitmarke("abc"), "")
        self.assertEqual(daily_publish.zeitmarke(None), "")
        self.assertEqual(daily_publish.zeitmarke(-5), "")
        self.assertEqual(daily_publish.zeitmarke("3661.9"), "1h1m1s")

    def _kandidat(self, nummer, titel):
        run_dir = os.path.join("clips", "500")
        os.makedirs(run_dir, exist_ok=True)
        with open(os.path.join(run_dir, f"{nummer}_demo.mp4"), "wb") as f:
            f.write(b"video")
        stand.write_json(os.path.join(run_dir, f"{nummer}_demo.json"), {
            "geprueft": True, "title": titel, "kind": "witz", "score": 9.0,
            "laenge": 20, "start_abs": 100, "end_abs": 120,
        })

    def test_slot_ausgabe_greift_nicht_ins_leere(self):
        self._kandidat(1, "Eins")
        self._kandidat(2, "Zwei")
        stand.write_json("collect.json", {"laeufe": [{
            "run_id": 500, "streamer": "demo", "vod_id": "111",
            "vod_url": "https://www.twitch.tv/videos/111",
        }]})
        stand.write_json("data/pending/500.json", {
            "run_id": 500, "streamer": "demo", "vod_id": "111",
            "started_at": stand.iso_now(),
        })
        ausgabe = io.StringIO()
        with mock.patch.dict(os.environ, {"TESTLAUF": "", "GITHUB_STEP_SUMMARY": ""}, clear=False), \
                mock.patch.object(stand, "git_pull", return_value=True), \
                mock.patch.object(stand, "upload_limit_grund", return_value=""), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                mock.patch.object(daily_publish, "gemini_ranking", return_value=([0, 1], "Test")), \
                mock.patch.object(daily_publish, "slot_zeiten",
                                  return_value=["2026-12-18T13:00:00Z"]), \
                redirect_stdout(ausgabe):
            rc = daily_publish.auswahl()
        self.assertEqual(rc, 0)
        self.assertIn("Upload-Slots", ausgabe.getvalue())

    def test_finalize_info_ohne_untertitel_wird_gelesen(self):
        os.makedirs(os.path.join("clips", "500"), exist_ok=True)
        stand.write_json(os.path.join("clips", "500", "1_demo.json"), {
            "geprueft": True, "title": "Demo Titel", "spiel": "Fortnite",
            "hook_text": "Hook", "score": 9.0,
        })
        for name in ("1_demo.mp4", "1_demo_src.mp4"):
            with open(os.path.join("clips", "500", name), "wb") as f:
                f.write(b"video")
        stand.write_json("gruppe.json", [{
            "run_id": 500, "clip": "1_demo", "streamer": "demo", "vod_id": "111",
            "vod_url": "https://www.twitch.tv/videos/111", "publish_at": "", "intro": False,
        }])

        def fake_run(cmd, *args, **kwargs):
            final = cmd[-1]
            with open(final, "wb") as f:
                f.write(b"final")
            info = os.path.splitext(final)[0] + "_info.json"
            with open(info, "w", encoding="utf-8") as f:
                json.dump({"untertitel": False}, f)
            return types.SimpleNamespace(returncode=0)

        yt = mock.Mock(return_value=("hochgeladen", "YTID123", ""))
        tt = mock.Mock(return_value={"tiktok_status": "uebersprungen", "tiktok_id": None,
                                     "grund": "", "stoppt": "", "datei_geaendert": False})
        with mock.patch.dict(os.environ, {
                "TESTLAUF": "", "GITHUB_RUN_ID": "999", "GRUPPE_NR": "1",
                "GITHUB_STEP_SUMMARY": "", "TIKTOK_AKTIV": "false"}, clear=False), \
                mock.patch.object(stand, "git_pull", return_value=True), \
                mock.patch.object(stand, "upload_limit_grund", return_value=""), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                mock.patch.object(daily_publish, "quota_rest", return_value=(0, {})), \
                mock.patch.object(daily_publish, "youtube_upload", yt), \
                mock.patch.object(daily_publish, "tiktok_nach_youtube", tt), \
                mock.patch.object(daily_publish.subprocess, "run", side_effect=fake_run), \
                redirect_stdout(io.StringIO()):
            rc = daily_publish.gruppe("gruppe.json")
        self.assertEqual(rc, 0)
        erg = stand.read_json(os.path.join("data", "gruppen", "999_1_1.json"), {})
        clip = erg["clips"][0]
        self.assertEqual(clip["status"], "hochgeladen")
        self.assertFalse(clip["untertitel"])
        self.assertFalse(clip["zeile"]["untertitel"])


def _schreibe_fake_tools(wurzel):
    """Legt ausfuehrbare Attrappen fuer ffmpeg und ffprobe an (ohne echte Medien)."""
    bin_dir = os.path.join(wurzel, "bin")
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
    lib_dir = os.path.join(wurzel, "lib")
    os.makedirs(lib_dir, exist_ok=True)
    with open(os.path.join(lib_dir, "faster_whisper.py"), "w", encoding="utf-8") as f:
        f.write("raise ImportError('Whisper im Test absichtlich nicht verfuegbar')\n")
    return bin_dir, lib_dir


def _fake_env(bin_dir, lib_dir):
    env = dict(os.environ)
    env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
    env["PYTHONPATH"] = lib_dir + os.pathsep + env.get("PYTHONPATH", "")
    return env


class ToSplitRegressionTests(unittest.TestCase):
    def test_kaputte_facecam_json_faellt_aufs_alte_layout_zurueck(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir, lib_dir = _schreibe_fake_tools(tmp)
            env = _fake_env(bin_dir, lib_dir)
            with open(os.path.join(tmp, "src.mp4"), "wb") as f:
                f.write(b"video")
            for inhalt in ("[]", "{kaputt", '{"found": true}', '{"found": true, "box": [1, 2]}'):
                with self.subTest(inhalt=inhalt):
                    face = os.path.join(tmp, "facecam.json")
                    dst = os.path.join(tmp, "out.mp4")
                    layout = os.path.join(tmp, "layout.json")
                    for p in (dst, layout):
                        if os.path.exists(p):
                            os.remove(p)
                    with open(face, "w", encoding="utf-8") as f:
                        f.write(inhalt)
                    r = subprocess.run(
                        [sys.executable, os.path.join(SCRIPTS, "to_split.py"),
                         os.path.join(tmp, "src.mp4"), dst, face, "", layout],
                        capture_output=True, text=True, env=env, timeout=60,
                    )
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue(os.path.exists(dst))
                    self.assertIn("Altes Layout wegen:", r.stdout)
                    with open(layout, encoding="utf-8") as f:
                        self.assertEqual(json.load(f)["layout"], "alt")


class ChatPeaksRegressionTests(CwdMixin, unittest.TestCase):
    def _run_chat_peaks(self, chat_roh):
        try:
            import numpy  # noqa: F401
        except ImportError:
            sys.modules["numpy"] = types.ModuleType("numpy")
        old_argv = sys.argv
        try:
            latest = {"offset_sec": 0, "duration_sec": 100, "transcript": [],
                      "words": [], "loud_moments": []}
            with open("latest.json", "w", encoding="utf-8") as f:
                json.dump(latest, f)
            with open("chat.json", "w", encoding="utf-8") as f:
                f.write(chat_roh)
            sys.argv = ["chat_peaks.py", "latest.json", "chat.json"]
            with redirect_stdout(io.StringIO()):
                runpy_run(CHAT_PEAKS)
            with open("latest.json", encoding="utf-8") as f:
                return json.load(f)
        finally:
            sys.argv = old_argv
            sys.modules.pop("numpy", None)

    def test_kaputte_oder_unpassende_chat_json_stuerzt_nicht_ab(self):
        faelle = {
            "kaputtes_json": "{kaputt",
            "liste_statt_objekt": "[]",
            "comments_null": '{"comments": null}',
            "nicht_objekte_und_texte": json.dumps({"comments": [
                None, "text", 5, [],
                {"content_offset_seconds": 5, "message": "kaputt"},
                {"content_offset_seconds": 7, "message": {"body": ""}},
                {"content_offset_seconds": "x", "message": {"body": "LUL"}},
            ]}),
        }
        for name, roh in faelle.items():
            with self.subTest(fall=name):
                d = self._run_chat_peaks(roh)
                self.assertIn("chat_moments", d)
                self.assertEqual(d["chat_info"]["messages"], 0)


class ViewsRegressionTests(CwdMixin, unittest.TestCase):
    def test_kaputte_zeile_in_views_jsonl_wird_toleriert(self):
        os.makedirs("data", exist_ok=True)
        with open(os.path.join("data", "uploads.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"video_id": "vid1", "streamer": "demo", "publish_at": None}) + "\n")
        with open(os.path.join("data", "views.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"datum": "2000-01-01", "video_id": "old", "views": 10,
                                "likes": 1, "kommentare": 0}) + "\n")
            f.write("{kaputte zeile\n")
        infos = {"vid1": {"video_id": "vid1", "kanal": "K", "titel": "Titel",
                          "veroeffentlicht": "2020-01-01T00:00:00Z", "views": 100,
                          "likes": 5, "kommentare": 1}}
        with mock.patch.dict(os.environ, {"YT_API_KEY": "test-key", "GITHUB_ACTIONS": "",
                                          "GITHUB_STEP_SUMMARY": ""}, clear=False), \
                mock.patch.object(views, "video_infos", return_value=infos), \
                mock.patch.object(views, "kanal_videos", return_value=[]), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                redirect_stdout(io.StringIO()):
            rc = views.main()
        self.assertEqual(rc, 0)
        with open(os.path.join("data", "views.jsonl"), encoding="utf-8") as f:
            zeilen = [json.loads(z) for z in f if z.strip()]
        self.assertEqual({z["video_id"] for z in zeilen}, {"old", "vid1"})

    def test_leerer_min_alter_stunden_bricht_nicht_ab(self):
        try:
            with mock.patch.dict(os.environ, {"MIN_ALTER_STUNDEN": ""}):
                modul = importlib.reload(views)
                self.assertEqual(modul.MIN_ALTER, 72.0)
        finally:
            importlib.reload(views)


class FinalizeInfoRegressionTests(unittest.TestCase):
    def test_finalize_schreibt_untertitel_zustand_in_info_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir, lib_dir = _schreibe_fake_tools(tmp)
            env = _fake_env(bin_dir, lib_dir)
            env["FINAL_INTRO"] = "0"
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
            self.assertTrue(os.path.exists(dst))
            info_pfad = os.path.splitext(dst)[0] + "_info.json"
            self.assertTrue(os.path.exists(info_pfad), r.stdout)
            with open(info_pfad, encoding="utf-8") as f:
                info = json.load(f)
            self.assertEqual(info["untertitel"], False)
            self.assertFalse(info["intro_gebaut"])
            self.assertEqual(info["transkript_anfang"], "")
            self.assertIn("abgeschaltet", info["intro_fehler"])


class WeitereRegressionTests(unittest.TestCase):
    def test_versuch_nummer_vertraegt_kaputte_angaben(self):
        self.assertEqual(stand.versuch_nummer({"attempt": "kaputt"}), 1)
        self.assertEqual(stand.versuch_nummer({"attempt": None}), 1)
        self.assertEqual(stand.versuch_nummer({}), 1)
        self.assertEqual(stand.versuch_nummer({"attempt": "3"}), 3)
        self.assertEqual(stand.versuch_nummer({"attempt": 2}), 2)
        # Auch die echten Leser (gruppen_clips und abschluss) muessen kaputte Werte vertragen.
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs(os.path.join("data", "gruppen"), exist_ok=True)
                for name, attempt in (("a.json", "kaputt"), ("b.json", 2)):
                    with open(os.path.join("data", "gruppen", name), "w", encoding="utf-8") as f:
                        json.dump({"workflow_run": "1", "attempt": attempt,
                                   "gruppe": "1", "clips": []}, f)
                self.assertEqual(stand.gruppen_clips(), [])
                self.assertEqual(len(abschluss.gruppen_ergebnisse()), 2)
            finally:
                os.chdir(old)

    def test_detect_facecam_schwaerzt_key_vor_dem_kuerzen(self):
        key = "AIzaTESTKEY1234567890abcdef"
        fake = types.ModuleType("gemini")
        fake.image_part = lambda p: {}
        fehler = RuntimeError("x" * 190 + key)

        def ask(parts, schema, **kw):
            raise fehler

        fake.ask = ask
        alt = sys.modules.get("gemini")
        sys.modules["gemini"] = fake
        try:
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": key}, clear=False):
                box, grund, aufrufe = detect_facecam.gemini_rahmen(["fake.jpg"], None)
        finally:
            if alt is None:
                sys.modules.pop("gemini", None)
            else:
                sys.modules["gemini"] = alt
        self.assertIsNone(box)
        self.assertEqual(aufrufe, 1)
        self.assertNotIn(key, grund)
        self.assertNotIn(key[:12], grund)
        self.assertIn("***", grund)

    def test_gemini_wartet_nach_letztem_versuch_nicht_mehr(self):
        fehler = urllib.error.HTTPError("https://x", 429, "limit", {}, io.BytesIO(b'{"e":1}'))
        geschlafen = []
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False), \
                mock.patch.object(gemini.urllib.request, "urlopen", side_effect=fehler), \
                mock.patch.object(gemini.time, "sleep", side_effect=geschlafen.append):
            os.environ.pop("GEMINI_MODEL", None)
            with self.assertRaises(SystemExit):
                gemini.ask([{"text": "x"}], {"type": "OBJECT"}, attempts=4)
        self.assertEqual(geschlafen, [10, 20, 30] * len(gemini.FALLBACK_MODELS))

    def test_gemini_wartet_nach_letztem_netzwerkfehler_nicht_mehr(self):
        geschlafen = []
        fehler = urllib.error.URLError("offline")
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False), \
                mock.patch.object(gemini.urllib.request, "urlopen", side_effect=fehler), \
                mock.patch.object(gemini.time, "sleep", side_effect=geschlafen.append):
            os.environ.pop("GEMINI_MODEL", None)
            with self.assertRaises(SystemExit):
                gemini.ask([{"text": "x"}], {"type": "OBJECT"}, attempts=3)
        self.assertEqual(geschlafen, [5, 5] * len(gemini.FALLBACK_MODELS))


if __name__ == "__main__":
    unittest.main()
