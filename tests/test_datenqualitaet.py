"""Tests fuer Datenqualitaet pro Kandidat und Ranking mit fehlenden Quellen (Punkt 2).

Ohne Netzwerk, ohne echte Gemini-Aufrufe und ohne Videos. Aufruf:
  python3 -m pytest tests/test_datenqualitaet.py -q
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

import ranking  # noqa: E402

PICK = os.path.join(SCRIPTS, "pick_clips.py")
FETCH_CHAT = os.path.join(SCRIPTS, "fetch_chat.py")
REVIEW = os.path.join(SCRIPTS, "review_clips.py")


def kand(i, views=100, chat=1.0, score=5.0, dq=None):
    d = {"clip_id": f"c{i}", "streamer": f"s{i}", "anzeigename": f"S{i}",
         "views": views, "chat_factor": chat, "score": score}
    if dq is not None:
        d["data_quality"] = dq
    return d


def voll_ok():
    return {"transcript": "ok", "audio": "ok", "chat": "ok",
            "viewer_clips": "ok", "vision": "ok"}


class RankingDatenqualitaetTests(unittest.TestCase):
    def test_alle_daten_gewichte_unveraendert(self):
        cs = [kand(1, views=100, chat=1, score=10, dq=voll_ok()),
              kand(2, views=200, chat=1, score=10, dq=voll_ok()),
              kand(3, views=100, chat=3, score=10, dq=voll_ok())]
        punkte = {c["clip_id"]: c["punkte"] for c in ranking.rang_mix(cs)}
        self.assertAlmostEqual(punkte["c2"], 0.625, places=5)
        self.assertAlmostEqual(punkte["c3"], 0.55, places=5)
        self.assertEqual(ranking.quellen_warnung(cs), "")

    def test_ohne_chat_werden_uebrige_gewichte_neu_normiert(self):
        dq = dict(voll_ok(), chat="missing")
        cs = [kand(1, views=100, chat=0, score=1, dq=dq),
              kand(2, views=200, chat=0, score=2, dq=dq),
              kand(3, views=300, chat=0, score=3, dq=dq)]
        punkte = {c["clip_id"]: c["punkte"] for c in ranking.rang_mix(cs)}
        # views 0.40 und score 0.30, Summe 0.70 -> (0.4*views_norm + 0.3*score_norm) / 0.7
        self.assertAlmostEqual(punkte["c1"], 0.0, places=6)
        self.assertAlmostEqual(punkte["c2"], 0.5, places=6)
        self.assertAlmostEqual(punkte["c3"], 1.0, places=6)
        self.assertGreater(punkte["c3"], punkte["c2"])

    def test_ohne_zuschauer_clips_werden_uebrige_gewichte_neu_normiert(self):
        dq = dict(voll_ok(), viewer_clips="disabled")
        cs = [kand(1, views=0, chat=1, score=1, dq=dq),
              kand(2, views=0, chat=2, score=2, dq=dq),
              kand(3, views=0, chat=3, score=3, dq=dq)]
        punkte = {c["clip_id"]: c["punkte"] for c in ranking.rang_mix(cs)}
        # chat 0.30 und score 0.30, Summe 0.60 -> je 0.5 * Rangnorm
        self.assertAlmostEqual(punkte["c1"], 0.0, places=6)
        self.assertAlmostEqual(punkte["c2"], 0.5, places=6)
        self.assertAlmostEqual(punkte["c3"], 1.0, places=6)

    def test_fehlende_quelle_wird_nicht_als_null_gewertet(self):
        # A hat Viewer-Clips-Views 1000, B hat keine Viewer-Clips-Daten (data_quality missing).
        # Ohne data_quality wuerde B mit views=0 auf dem letzten Rang landen. Mit data_quality
        # wird das Views-Signal fuer B herausgenommen; B gewinnt ueber Score und Chat.
        a = kand(1, views=1000, chat=1, score=5, dq=voll_ok())
        b = kand(2, views=0, chat=5, score=9,
                 dq=dict(voll_ok(), viewer_clips="missing"))
        punkte = {c["clip_id"]: c["punkte"] for c in ranking.rang_mix([a, b])}
        self.assertAlmostEqual(punkte["c1"], 0.0, places=6)
        self.assertAlmostEqual(punkte["c2"], 1.0, places=6)
        self.assertGreater(punkte["c2"], punkte["c1"])

    def test_alle_quellen_fehlen_ergibt_null_ohne_absturz(self):
        dq = {q: "missing" for q in ("transcript", "audio", "chat", "viewer_clips", "vision")}
        cs = [kand(1, dq=dq), kand(2, dq=dq)]
        self.assertEqual([c["punkte"] for c in ranking.rang_mix(cs)], [0.0, 0.0])

    def test_alte_zeilen_ohne_data_quality_wie_bisher(self):
        cs = [kand(1, views=100, chat=1, score=10),
              kand(2, views=200, chat=1, score=10),
              kand(3, views=100, chat=3, score=10)]
        punkte = {c["clip_id"]: c["punkte"] for c in ranking.rang_mix(cs)}
        self.assertAlmostEqual(punkte["c2"], 0.625, places=5)
        self.assertAlmostEqual(punkte["c3"], 0.55, places=5)
        self.assertEqual(ranking.quellen_warnung(cs), "")

    def test_warnung_nennt_fehlende_quelle_und_anzahl(self):
        cs = [kand(1, dq=voll_ok()),
              kand(2, dq=dict(voll_ok(), chat="error")),
              kand(3, dq=dict(voll_ok(), chat="error", viewer_clips="disabled"))]
        text = ranking.quellen_warnung(cs)
        self.assertIn("fehlenden Datenquellen", text)
        self.assertIn("Chat fehlt bei 2 von 3 Kandidaten", text)
        self.assertIn("Zuschauer-Clips fehlt bei 1 von 3 Kandidaten", text)
        self.assertIn("neu normiert", text)
        self.assertEqual(ranking.fehlende_quellen(cs)["chat"]["anzahl"], 2)


class PickClipsDatenqualitaetTests(unittest.TestCase):
    def test_data_quality_aus_statusdatei_und_warnung(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(tmp.name)
        latest = {
            "duration_sec": 600, "offset_sec": 0, "language": "de",
            "transcript": [{"start": 10, "end": 14, "text": "Hallo"}],
            "words": [], "loud_moments": [],
            "top_clip_moments": [{"start": 100, "end": 130, "clips": 2,
                                  "creators": 2, "views": 500, "clip_points": 2.5}],
        }
        with open("latest.json", "w", encoding="utf-8") as f:
            json.dump(latest, f)
        with open("chat_status.json", "w", encoding="utf-8") as f:
            json.dump({"chat": "error", "viewer_clips": "disabled"}, f)
        fake = types.ModuleType("gemini")
        fake.ask = lambda parts, schema, **kw: {"clips": []}
        alt = sys.modules.get("gemini")
        sys.modules["gemini"] = fake
        alter_argv = sys.argv
        ausgabe = io.StringIO()
        try:
            with mock.patch.dict(os.environ, {"MAX_CLIPS": "5", "MIN_FINAL": "4.0"},
                                 clear=False), redirect_stdout(ausgabe):
                sys.argv = [PICK, "latest.json", "clips.json", "chat_status.json"]
                import runpy
                runpy.run_path(PICK, run_name="modul_im_test")
        finally:
            sys.argv = alter_argv
            if alt is None:
                sys.modules.pop("gemini", None)
            else:
                sys.modules["gemini"] = alt
        with open("clips.json", encoding="utf-8") as f:
            out = json.load(f)
        self.assertEqual(len(out["clips"]), 1)
        dq = out["clips"][0]["data_quality"]
        self.assertEqual(dq, {"transcript": "ok", "audio": "ok", "chat": "error",
                              "viewer_clips": "disabled", "vision": "missing"})
        self.assertIn("WARNUNG: Datenqualitaet unvollstaendig", ausgabe.getvalue())
        self.assertIn("chat=error", ausgabe.getvalue())
        self.assertEqual(out["clips"][0]["data_quality"], dq)

    def test_ohne_statusdatei_fallback_auf_latest_json(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(tmp.name)
        latest = {
            "duration_sec": 600, "offset_sec": 0, "language": "de",
            "transcript": [{"start": 10, "end": 14, "text": "Hallo"}],
            "words": [], "loud_moments": [],
            "chat_info": {"messages": 50}, "chat_moments": [],
            "top_clip_moments": [],
        }
        with open("latest.json", "w", encoding="utf-8") as f:
            json.dump(latest, f)
        fake = types.ModuleType("gemini")
        fake.ask = lambda parts, schema, **kw: {"clips": []}
        alt = sys.modules.get("gemini")
        sys.modules["gemini"] = fake
        alter_argv = sys.argv
        try:
            with mock.patch.dict(os.environ, {}, clear=False), \
                    redirect_stdout(io.StringIO()):
                for key in ("CHAT_STATUS_FILE",):
                    os.environ.pop(key, None)
                sys.argv = [PICK, "latest.json", "clips.json", "nicht_da.json"]
                import runpy
                mod = runpy.run_path(PICK, run_name="modul_im_test")
        finally:
            sys.argv = alter_argv
            if alt is None:
                sys.modules.pop("gemini", None)
            else:
                sys.modules["gemini"] = alt
        dq = mod["DATA_QUALITY"]
        self.assertEqual(dq["chat"], "ok")
        self.assertEqual(dq["viewer_clips"], "ok")


class FetchChatStatusTests(unittest.TestCase):
    def test_statusdatei_bei_fehler_und_fehlenden_zugangsdaten(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(tmp.name)
        alter_argv = sys.argv
        ausgabe = io.StringIO()
        env = dict(os.environ)
        env.update({"TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": "", "STREAMER": ""})
        try:
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch("shutil.which", return_value=None), \
                    mock.patch("subprocess.run", side_effect=RuntimeError("kein Download im Test")), \
                    redirect_stdout(ausgabe):
                import runpy
                sys.argv = [FETCH_CHAT, "https://www.twitch.tv/videos/123", "00:00:00", "inf",
                            "chat.json", "twitch_clips.json", "chat_status.json"]
                with self.assertRaises(SystemExit) as cm:
                    runpy.run_path(FETCH_CHAT, run_name="__main__")
                self.assertEqual(cm.exception.code, 0)
        finally:
            sys.argv = alter_argv
        with open("chat_status.json", encoding="utf-8") as f:
            status = json.load(f)
        self.assertEqual(status, {"chat": "error", "viewer_clips": "disabled"})
        self.assertIn("WARNUNG: Chat nicht geladen", ausgabe.getvalue())
        self.assertIn("WARNUNG: Datenqualitaet unvollstaendig", ausgabe.getvalue())


def _fake_tools(wurzel):
    bin_dir = os.path.join(wurzel, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    ffprobe = f"""#!{sys.executable}
import json, sys
a = " ".join(sys.argv[1:])
if "format=duration" in a:
    print(json.dumps({{"format": {{"duration": "30.0"}}}}))
else:
    print("{{}}")
"""
    ffmpeg = f"""#!{sys.executable}
import sys
a = sys.argv[1:]
if "s16le" in a or not a or a[-1] == "-":
    sys.exit(0)
with open(a[-1], "wb") as f:
    f.write(b"fake-media")
"""
    for name, text in (("ffprobe", ffprobe), ("ffmpeg", ffmpeg)):
        pfad = os.path.join(bin_dir, name)
        with open(pfad, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(pfad, os.stat(pfad).st_mode | stat.S_IEXEC)
    return bin_dir


class ReviewDataQualityTests(unittest.TestCase):
    def test_review_ergaenzt_vision_status(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = os.getcwd()
        self.addCleanup(os.chdir, old)
        os.chdir(tmp.name)
        bin_dir = _fake_tools(tmp.name)
        with open("raw.mp4", "wb") as f:
            f.write(b"video")
        with open("latest.json", "w", encoding="utf-8") as f:
            json.dump({"language": "de", "transcript": [{"start": 2, "end": 5, "text": "Hi"}],
                       "words": []}, f)
        antwort = {
            "keep": True, "score": 9, "kind": "action", "spiel": "", "event": "",
            "situations_tag": "", "title": "demo: Test", "hook_text": "Hook",
            "peak_start": 10.0, "start": 2.0, "end": 18.0, "start_langweilig": False,
            "braucht_ueberlaenge": False, "schnitte": [],
            "hook": 8, "verstaendlich": 8, "pointe": 8, "emotion": 8, "reason": "Test",
        }
        fake = types.ModuleType("gemini")
        fake.ask = lambda parts, schema, **kw: antwort
        fake.video_part = lambda p: {"video": p}
        alt = sys.modules.get("gemini")
        sys.modules["gemini"] = fake
        env = dict(os.environ)
        env.update({
            "PATH": bin_dir + os.pathsep + env.get("PATH", ""),
            "SEG_START_SEC": "0", "CLIP_START_SEC": "2", "CLIP_END_SEC": "18",
            "CLIP_TITLE": "demo: Test", "CLIP_KIND": "action", "SCHNITT": "0",
            "CLIP_STREAMER": "", "TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": "",
            "VOD_ID": "", "VOD_URL": "", "GEMINI_API_KEY": "test-key",
            "CLIP_DATA_QUALITY": json.dumps({"transcript": "ok", "audio": "ok",
                                              "chat": "missing", "viewer_clips": "ok",
                                              "vision": "missing"}),
        })
        alter_argv = sys.argv
        try:
            with mock.patch.dict(os.environ, env, clear=False), \
                    redirect_stdout(io.StringIO()):
                sys.argv = [REVIEW, "raw.mp4", "latest.json", "review.json", "trimmed.mp4"]
                import runpy
                runpy.run_path(REVIEW, run_name="__main__")
        finally:
            sys.argv = alter_argv
            if alt is None:
                sys.modules.pop("gemini", None)
            else:
                sys.modules["gemini"] = alt
        with open("review.json", encoding="utf-8") as f:
            daten = json.load(f)
        self.assertEqual(daten["data_quality"], {
            "transcript": "ok", "audio": "ok", "chat": "missing",
            "viewer_clips": "ok", "vision": "ok",
        })
        self.assertEqual(daten["pruefstatus"], "BESTANDEN")


if __name__ == "__main__":
    unittest.main()
