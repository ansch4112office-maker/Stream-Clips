"""Schneller Smoke-Test der Kernlogik: Kandidaten -> Pruefung -> Ranking -> Metadaten.

Alles mit gemocktem Gemini, gemocktem YouTube und Attrappen fuer ffmpeg/ffprobe: keine echten
Videos, keine Netzwerkaufrufe, Laufzeit wenige Sekunden. Aufruf:
  python -m pytest tests/test_smoke.py -q
"""
import io
import json
import os
import stat
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import abschluss  # noqa: E402
import daily_publish  # noqa: E402
import ranking  # noqa: E402
import stand  # noqa: E402

PICK = os.path.join(SCRIPTS, "pick_clips.py")
REVIEW = os.path.join(SCRIPTS, "review_clips.py")


def _fake_tools(wurzel):
    """ffmpeg/ffprobe-Attrappen: schreiben nur eine Platzhalterdatei, Dauer 200 s."""
    bin_dir = os.path.join(wurzel, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    ffprobe = f"""#!{sys.executable}
import json, sys
a = " ".join(sys.argv[1:])
if "format=duration" in a:
    print(json.dumps({{"format": {{"duration": "200.0"}}}}))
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


def _review_antwort():
    return {
        "keep": True, "score": 9, "kind": "action", "spiel": "Fortnite", "event": "",
        "situations_tag": "Action", "title": "demo: Test", "hook_text": "Wer gewinnt hier?",
        "hook_art": "Frage", "peak_start": 55.0, "start": 45.0, "end": 70.0,
        "start_langweilig": False, "braucht_ueberlaenge": False, "schnitte": [],
        "hook": 8, "verstaendlich": 8, "pointe": 8, "emotion": 8, "reason": "Smoke",
    }


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_cwd = os.getcwd()
        self.addCleanup(os.chdir, self.old_cwd)
        os.chdir(self.tmp.name)
        self.bin_dir = _fake_tools(self.tmp.name)

    def test_kandidaten_pruefung_ranking_metadaten(self):
        # ---------- Testdaten (klein, ohne Videos) ----------
        views = [1000, 5000, 3000, 8000, 2000]
        top_clips = []
        for i, v in enumerate(views):
            start = 100 + i * 100
            top_clips.append({"start": start, "end": start + 25, "clips": 2 + i,
                              "creators": 2, "views": v, "clip_points": 2.0 + i * 0.3})
        latest = {
            "duration_sec": 1200, "offset_sec": 0, "language": "de",
            "transcript": [{"start": 100, "end": 110, "text": "Das ist der Moment"}],
            "words": [], "loud_moments": [], "top_clip_moments": top_clips,
        }
        with open("latest.json", "w", encoding="utf-8") as f:
            json.dump(latest, f)
        with open("chat_status.json", "w", encoding="utf-8") as f:
            json.dump({"chat": "ok", "viewer_clips": "ok"}, f)
        with open("raw.mp4", "wb") as f:
            f.write(b"video")

        # Gemocktes Gemini: erkennt anhand des Prompts erste Runde vs. Videopruefung.
        fake_gemini = types.ModuleType("gemini")
        fake_gemini.calls = []

        def ask(parts, schema, **kwargs):
            text = parts[0].get("text", "") if parts else ""
            fake_gemini.calls.append(text)
            if "sehr strenger Editor" in text:
                return _review_antwort()
            return {"clips": []}

        fake_gemini.ask = ask
        fake_gemini.video_part = lambda pfad: {"video": pfad}
        alt_gemini = sys.modules.get("gemini")
        sys.modules["gemini"] = fake_gemini
        self.addCleanup(lambda: sys.modules.__setitem__("gemini", alt_gemini)
                        if alt_gemini is not None else sys.modules.pop("gemini", None))

        alter_argv = sys.argv
        self.addCleanup(setattr, sys, "argv", alter_argv)
        base_env = dict(os.environ)
        base_env.update({
            "PATH": self.bin_dir + os.pathsep + base_env.get("PATH", ""),
            "CLIP_STREAMER": "", "STREAMER": "", "TWITCH_CLIENT_ID": "",
            "TWITCH_CLIENT_SECRET": "", "VOD_ID": "", "VOD_URL": "",
            "GEMINI_API_KEY": "test-key", "MAX_CLIPS": "5", "MIN_FINAL": "4.0",
        })
        for key in ("CHAT_WEIGHT", "LAUT_WEIGHT", "CHAT_MIN_RATIO"):
            base_env.pop(key, None)

        # ---------- 1. Kandidaten (pick_clips.py) ----------
        import runpy
        with mock.patch.dict(os.environ, base_env, clear=False), \
                redirect_stdout(io.StringIO()):
            sys.argv = [PICK, "latest.json", "clips.json", "chat_status.json"]
            runpy.run_path(PICK, run_name="modul_im_test")
        with open("clips.json", encoding="utf-8") as f:
            clip_daten = json.load(f)
        kandidaten = clip_daten["clips"]
        self.assertEqual(len(kandidaten), 5)
        for k in kandidaten:
            self.assertEqual(k["data_quality"]["chat"], "ok")
            self.assertEqual(k["data_quality"]["viewer_clips"], "ok")
            self.assertEqual(k["data_quality"]["vision"], "missing")

        # ---------- 2. Pruefung (review_clips.py) je Kandidat ----------
        reviews = []
        for i, k in enumerate(kandidaten):
            review_json = f"review_{i}.json"
            out_mp4 = f"trimmed_{i}.mp4"
            env = dict(base_env)
            env.update({
                "SEG_START_SEC": str(k["seg_start_sec"]),
                "CLIP_START_SEC": str(k["start_sec"]),
                "CLIP_END_SEC": str(k["end_sec"]),
                "CLIP_TITLE": k["title"], "CLIP_KIND": k["kind"], "SCHNITT": "0",
                "CLIP_DATA_QUALITY": json.dumps(k["data_quality"]),
            })
            with mock.patch.dict(os.environ, env, clear=False), \
                    redirect_stdout(io.StringIO()):
                sys.argv = [REVIEW, "raw.mp4", "latest.json", review_json, out_mp4]
                runpy.run_path(REVIEW, run_name="__main__")
            with open(review_json, encoding="utf-8") as f:
                r = json.load(f)
            self.assertTrue(r["keep"])
            self.assertEqual(r["pruefstatus"], "BESTANDEN")
            self.assertEqual(r["hook_art"], "Frage")
            self.assertEqual(r["data_quality"]["vision"], "ok")
            self.assertTrue(os.path.exists(out_mp4))
            reviews.append(r)

        # ---------- 3. Metadaten: Upload-Datei und uploads.jsonl-Zeile ----------
        k0, r0 = kandidaten[0], reviews[0]
        clip_name = k0["name"]
        stand.write_json(os.path.join("clips", "500", f"{clip_name}.json"), {
            **r0, "signale": k0["signale"],
            "data_quality": {**k0["data_quality"], **r0["data_quality"]},
        })
        for suffix in (".mp4", "_src.mp4"):
            with open(os.path.join("clips", "500", f"{clip_name}{suffix}"), "wb") as f:
                f.write(b"video")
        stand.write_json("gruppe.json", [{
            "run_id": 500, "clip": clip_name, "streamer": "demo", "vod_id": "111",
            "vod_url": "https://www.twitch.tv/videos/111", "publish_at": "", "intro": False,
        }])

        def fake_finalize(cmd, *args, **kwargs):
            final = cmd[-1]
            with open(final, "wb") as f:
                f.write(b"final")
            info_pfad = os.path.splitext(final)[0] + "_info.json"
            with open(info_pfad, "w", encoding="utf-8") as f:
                json.dump({
                    "untertitel": True, "intro_gebaut": False, "intro_modus": "kein",
                    "intro_fehler": "", "transkript_anfang": "Das ist der Moment",
                    "layout": "alt",
                }, f)
            return types.SimpleNamespace(returncode=0)

        upload_mock = mock.Mock(return_value=("hochgeladen", "YT_SMOKE", ""))
        tiktok_mock = mock.Mock(return_value={
            "tiktok_status": "uebersprungen", "tiktok_id": None,
            "grund": "", "stoppt": "", "datei_geaendert": False,
        })
        env_gruppe = dict(base_env)
        env_gruppe.update({
            "TESTLAUF": "", "GITHUB_RUN_ID": "999", "GRUPPE_NR": "1",
            "GITHUB_STEP_SUMMARY": "", "TIKTOK_AKTIV": "false",
        })
        with mock.patch.dict(os.environ, env_gruppe, clear=False), \
                mock.patch.object(stand, "git_pull", return_value=True), \
                mock.patch.object(stand, "upload_limit_grund", return_value=""), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                mock.patch.object(daily_publish, "quota_rest", return_value=(0, {})), \
                mock.patch.object(daily_publish, "youtube_upload", upload_mock), \
                mock.patch.object(daily_publish, "tiktok_nach_youtube", tiktok_mock), \
                mock.patch.object(daily_publish.subprocess, "run", side_effect=fake_finalize), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(daily_publish.gruppe("gruppe.json"), 0)
        upload = stand.read_json(os.path.join("data", "uploads", "500_" + clip_name + ".json"), {})
        self.assertEqual(upload["status"], "fertig")
        self.assertEqual(upload["video_id"], "YT_SMOKE")
        self.assertEqual(upload["clip_id"], f"500/{clip_name}")
        self.assertEqual(upload["pruefstatus"], "BESTANDEN")
        self.assertEqual(upload["hook_art"], "Frage")
        self.assertEqual(upload["hook_text"], "Wer gewinnt hier?")
        self.assertEqual(upload["layout"], "alt")
        self.assertEqual(upload["data_quality"], {
            "transcript": "ok", "audio": "ok", "chat": "ok",
            "viewer_clips": "ok", "vision": "ok",
        })
        self.assertEqual(upload["signale"]["views"], k0["signale"]["views"])
        dazu, _ = abschluss.merge_uploads_jsonl(abschluss.sammle_zeilen([]))
        self.assertEqual(dazu, 1)
        zeile = {z["video_id"]: z for z in stand.jsonl_rows()}["YT_SMOKE"]
        self.assertEqual(zeile["pruefstatus"], "BESTANDEN")
        self.assertEqual(zeile["clip_id"], f"500/{clip_name}")

        # ---------- 4. Ranking (ranking.py) aus den 5 Kandidaten ----------
        jetzt = datetime.now(timezone.utc)
        uploads = []
        for i, (k, r) in enumerate(zip(kandidaten, reviews)):
            uploads.append({
                "status": stand.STATUS_FERTIG, "video_id": f"SMOKE{i}",
                "run_id": str(1000 + i), "clip": f"clip{i}", "streamer": f"s{i}",
                "anzeigename": f"S{i}", "vod_url": "", "vod_id": "",
                "uploaded_at": stand.iso_utc(jetzt - timedelta(hours=2 + i)),
                "peak_start": r["peak_start"], "laenge": r["laenge"],
                "hook_text": r["hook_text"], "title": r["title"], "titel_roh": r["title"],
                "spiel": r["spiel"], "event": "", "score": r["score"],
                "signale": k["signale"], "data_quality": r["data_quality"],
                "haupt_artefakt": f"haupt-{i}", "render_run_id": "999",
            })
        cands = ranking.lade_kandidaten(jetzt, uploads=uploads, verwendet=set())
        self.assertEqual(len(cands), 5)
        self.assertEqual(ranking.quellen_warnung(cands), "")
        top = ranking.waehle_top5(cands, video_pruefen=lambda c: True)
        self.assertEqual(len(top), 5)
        self.assertEqual([c["platz"] for c in top], [1, 2, 3, 4, 5])
        bester = max(range(5), key=lambda i: uploads[i]["signale"]["views"])
        self.assertEqual(top[0]["video_id"], f"SMOKE{bester}")  # meiste Twitch-Clip-Views
        self.assertEqual(top[0]["data_quality"]["vision"], "ok")
        self.assertEqual(top[0]["score"], r0["score"])
        # Gemini- und YouTube-Aufrufe waren gefaked, nicht echt.
        self.assertGreaterEqual(len(fake_gemini.calls), 6)  # 1x pick + 5x review
        self.assertEqual(upload_mock.call_count, 1)


if __name__ == "__main__":
    unittest.main()
