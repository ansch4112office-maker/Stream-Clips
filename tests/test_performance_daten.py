"""Tests fuer Performance-Daten: uploads.jsonl-Felder und feste View-Zeitfenster (Punkt 4).

Ohne Netzwerk, ohne echte YouTube-/Gemini-Aufrufe und ohne Videos. ffmpeg/ffprobe sind Attrappen.
"""
import io
import json
import os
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
import stand  # noqa: E402
import views  # noqa: E402


class GruppePerformanceFelderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.getcwd()
        os.chdir(self.tmp.name)

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def test_upload_datei_und_uploads_jsonl_enthalten_performance_felder(self):
        os.makedirs(os.path.join("clips", "500"), exist_ok=True)
        signale = {
            "gemini_text_score": 9, "punkte": 8.5, "punkte_text": 4.0, "punkte_clip": 2.5,
            "punkte_chat": 1.4, "punkte_laut": 0.6, "abzug": 0.0, "clips": 3,
            "clip_creators": 2, "views": 1234, "chat_factor": 4.5, "loud_peak": 3.2,
            "loud_windows": 2, "start_geprueft": True, "end_geprueft": True,
            "kind_erste_runde": "aktion", "garantiert": False,
        }
        data_quality = {"transcript": "ok", "audio": "ok", "chat": "ok",
                        "viewer_clips": "ok", "vision": "ok"}
        stand.write_json(os.path.join("clips", "500", "1_demo.json"), {
            "geprueft": True, "pruefstatus": "BESTANDEN", "title": "demo: Test",
            "titel_roh": "demo: Test", "kind": "reaktion", "spiel": "Fortnite", "event": "",
            "situations_tag": "Action", "hook_text": "Wer gewinnt hier?",
            "hook_art": "Frage", "score": 9.0, "laenge": 25.0, "start_abs": 100,
            "end_abs": 125, "peak_start": 8.5, "intro_start": 8.5,
            "signale": signale, "data_quality": data_quality,
        })
        for name in ("1_demo.mp4", "1_demo_src.mp4"):
            with open(os.path.join("clips", "500", name), "wb") as f:
                f.write(b"video")
        stand.write_json("gruppe.json", [{
            "run_id": 500, "clip": "1_demo", "streamer": "demo", "vod_id": "111",
            "vod_url": "https://www.twitch.tv/videos/111", "publish_at": "", "intro": True,
        }])

        def fake_run(cmd, *args, **kwargs):
            final = cmd[-1]
            with open(final, "wb") as f:
                f.write(b"final")
            info_pfad = os.path.splitext(final)[0] + "_info.json"
            with open(info_pfad, "w", encoding="utf-8") as f:
                json.dump({
                    "untertitel": True, "intro_gebaut": True, "intro_modus": "klassisch",
                    "intro_fehler": "", "transkript_anfang": "Text", "peak_start": 8.5,
                    "intro_start": 8.5, "layout": "split",
                }, f)
            return types.SimpleNamespace(returncode=0)

        yt = mock.Mock(return_value=("hochgeladen", "YT123", ""))
        tt = mock.Mock(return_value={"tiktok_status": "uebersprungen", "tiktok_id": None,
                                     "grund": "", "stoppt": "", "datei_geaendert": False})
        env = {
            "TESTLAUF": "", "GITHUB_RUN_ID": "999", "GRUPPE_NR": "1",
            "GITHUB_STEP_SUMMARY": "", "TIKTOK_AKTIV": "false",
            "TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": "",
        }
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(stand, "git_pull", return_value=True), \
                mock.patch.object(stand, "upload_limit_grund", return_value=""), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                mock.patch.object(daily_publish, "quota_rest", return_value=(0, {})), \
                mock.patch.object(daily_publish, "youtube_upload", yt), \
                mock.patch.object(daily_publish, "tiktok_nach_youtube", tt), \
                mock.patch.object(daily_publish.subprocess, "run", side_effect=fake_run), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(daily_publish.gruppe("gruppe.json"), 0)

        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        self.assertEqual(upload["clip_id"], "500/1_demo")
        self.assertEqual(upload["video_id"], "YT123")
        self.assertIsNotNone(upload["uploaded_at"])
        self.assertEqual(upload["veroeffentlicht_at"], upload["uploaded_at"])
        self.assertEqual(upload["signale"], signale)
        self.assertEqual(upload["score"], 9.0)
        self.assertEqual(upload["hook_text"], "Wer gewinnt hier?")
        self.assertEqual(upload["hook_art"], "Frage")
        self.assertEqual(upload["laenge"], 25.0)
        self.assertEqual(upload["variante"], "v4-klassisch-ohne-schnitt")
        self.assertEqual(upload["intro_modus"], "klassisch")
        self.assertEqual(upload["layout"], "split")
        self.assertEqual(upload["data_quality"], data_quality)
        self.assertEqual(upload["pruefstatus"], "BESTANDEN")

        # Abschluss schreibt dieselben Felder nach data/uploads.jsonl; alte Zeilen bleiben erhalten.
        alt = {"video_id": "ALT1", "streamer": "demo", "title": "Alt", "score": 5,
               "signale": {"views": 10}}
        with open(stand.UPLOADS_JSONL, "w", encoding="utf-8") as f:
            f.write(json.dumps(alt) + "\n")
        dazu, entfernt = abschluss.merge_uploads_jsonl(abschluss.sammle_zeilen([]))
        self.assertEqual((dazu, entfernt), (1, 0))
        zeilen = {z["video_id"]: z for z in stand.jsonl_rows()}
        self.assertIn("ALT1", zeilen)
        self.assertNotIn("clip_id", zeilen["ALT1"])  # alte Zeile unveraendert
        row = zeilen["YT123"]
        for feld in ("clip_id", "video_id", "veroeffentlicht_at", "signale", "score", "hook_art",
                     "hook_text", "laenge", "variante", "intro_modus", "layout",
                     "data_quality", "pruefstatus"):
            self.assertIn(feld, row)
        self.assertEqual(row["clip_id"], "500/1_demo")
        self.assertEqual(row["hook_art"], "Frage")
        self.assertEqual(row["layout"], "split")
        self.assertEqual(row["pruefstatus"], "BESTANDEN")
        self.assertEqual(row["data_quality"], data_quality)
        self.assertEqual(row["signale"]["views"], 1234)
        self.assertEqual(row["signale"]["chat_factor"], 4.5)
        self.assertEqual(row["signale"]["loud_peak"], 3.2)
        self.assertEqual(row["signale"]["clips"], 3)
        self.assertEqual(row["signale"]["clip_creators"], 2)

    def test_alter_pruefstatus_ohne_feld_wird_abgeleitet(self):
        self.assertEqual(daily_publish.pruefstatus_aus_meta({"geprueft": True}), "BESTANDEN")
        self.assertEqual(daily_publish.pruefstatus_aus_meta({"geprueft": False}),
                         "NICHT_GEPRUEFT")
        self.assertEqual(daily_publish.pruefstatus_aus_meta({}), "NICHT_GEPRUEFT")
        self.assertEqual(daily_publish.pruefstatus_aus_meta({"pruefstatus": "ABGELEHNT"}),
                         "ABGELEHNT")


class ViewsFensterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.getcwd()
        os.chdir(self.tmp.name)
        os.makedirs("data", exist_ok=True)

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def test_feste_fenster_24h_72h_7d_mit_zeitstempel_und_verknuepfung(self):
        now = datetime.now(timezone.utc)
        iso = lambda h: stand.iso_utc(now - timedelta(hours=h))
        upload_rows = {
            "V24": {"video_id": "V24", "streamer": "demo", "publish_at": iso(25)},
            "V72": {"video_id": "V72", "streamer": "demo", "publish_at": iso(73)},
            "V168": {"video_id": "V168", "streamer": "demo", "publish_at": iso(170)},
            "V5": {"video_id": "V5", "streamer": "demo", "publish_at": iso(5)},
            "V400": {"video_id": "V400", "streamer": "demo", "publish_at": iso(400)},
            # Alte Zeile ohne neue Felder und ohne publish_at: publishedAt aus der API zaehlt.
            "OLD": {"video_id": "OLD", "streamer": "demo"},
        }
        with open(os.path.join("data", "uploads.jsonl"), "w", encoding="utf-8") as f:
            for row in upload_rows.values():
                f.write(json.dumps(row) + "\n")
        # Alte views.jsonl-Zeile ohne abgerufen_at bleibt erhalten; kaputte Fenster-Zeile wird toleriert.
        with open(os.path.join("data", "views.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"datum": "2000-01-01", "video_id": "OLD", "views": 1,
                                "likes": 0, "kommentare": 0}) + "\n")
        with open(os.path.join("data", "views_fenster.jsonl"), "w", encoding="utf-8") as f:
            f.write("{kaputte zeile\n")
            f.write(json.dumps({"video_id": "V72", "fenster": "72h", "alter_h": 72.1,
                                "abgerufen_at": iso(50), "datum": "2026-01-01",
                                "views": 42, "likes": 4, "kommentare": 1}) + "\n")

        infos = {}
        for i, vid in enumerate(upload_rows):
            veroeffentlicht = iso(30) if vid == "OLD" else iso(1)
            infos[vid] = {"video_id": vid, "kanal": "K", "titel": f"Titel {vid}",
                          "veroeffentlicht": veroeffentlicht, "views": 100 + i * 10,
                          "likes": 5 + i, "kommentare": i}

        def lauf():
            with mock.patch.dict(os.environ, {"YT_API_KEY": "x", "GITHUB_ACTIONS": "",
                                              "GITHUB_STEP_SUMMARY": ""}, clear=False), \
                    mock.patch.object(views, "video_infos",
                                      lambda ids: {i: infos[i] for i in ids}), \
                    mock.patch.object(views, "kanal_videos", lambda k: []), \
                    mock.patch.object(stand, "commit_push", lambda *a, **k: True), \
                    redirect_stdout(io.StringIO()):
                return views.main()

        self.assertEqual(lauf(), 0)
        fenster = views.jsonl_lesen(views.FENSTER_JSONL)
        nach = {(z["video_id"], z["fenster"]): z for z in fenster}
        self.assertEqual(set(nach), {("V24", "24h"), ("V72", "72h"), ("V168", "7d"),
                                     ("OLD", "24h")})
        # V72 bleibt die alte Zeile (nicht ueberschrieben).
        self.assertEqual(nach[("V72", "72h")]["views"], 42)
        for (vid, name), z in nach.items():
            if vid == "V72":
                continue
            self.assertIn("abgerufen_at", z)
            self.assertRegex(z["abgerufen_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            self.assertEqual(z["views"], infos[vid]["views"])
            self.assertEqual(z["likes"], infos[vid]["likes"])
            self.assertEqual(z["kommentare"], infos[vid]["kommentare"])
            self.assertEqual(z["datum"], stand.berlin_today())
            self.assertIn("alter_h", z)
        self.assertAlmostEqual(nach[("V24", "24h")]["alter_h"], 25.0, delta=0.1)
        self.assertAlmostEqual(nach[("V168", "7d")]["alter_h"], 170.0, delta=0.1)
        self.assertNotIn(("V5", "24h"), nach)
        self.assertNotIn(("V400", "24h"), nach)
        self.assertNotIn(("V400", "72h"), nach)
        self.assertNotIn(("V400", "7d"), nach)

        # Tageszeilen haben jetzt einen Zeitstempel; die alte Zeile bleibt erhalten.
        tages = views.jsonl_lesen(views.VIEWS_JSONL)
        alt = [z for z in tages if z.get("datum") == "2000-01-01"]
        self.assertEqual(len(alt), 1)
        self.assertNotIn("abgerufen_at", alt[0])
        neu = [z for z in tages if z.get("datum") == stand.berlin_today()]
        self.assertTrue(neu)
        for z in neu:
            self.assertIn("abgerufen_at", z)

        # Zweiter Lauf am selben Tag legt keine doppelten Fenster-Zeilen an.
        self.assertEqual(lauf(), 0)
        fenster2 = views.jsonl_lesen(views.FENSTER_JSONL)
        self.assertEqual(len(fenster2), len(fenster))
        self.assertEqual(len({(z["video_id"], z["fenster"]) for z in fenster2}), len(fenster2))


class ViewsAlterFilterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.getcwd()
        os.chdir(self.tmp.name)
        os.makedirs("data", exist_ok=True)

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def test_clips_45_tage_ranking_und_longform_60_tage(self):
        now = datetime.now(timezone.utc)
        iso = lambda tage: stand.iso_utc(now - timedelta(days=tage, hours=1))
        uploads = [{"video_id": f"NEU{i}", "streamer": "demo", "title": f"Titel NEU{i}",
                    "publish_at": iso(44), "kanal": "haupt"} for i in range(4)]
        uploads += [{"video_id": f"ALT{i}", "streamer": "demo", "title": f"Titel ALT{i}",
                     "publish_at": iso(46), "kanal": "haupt"} for i in range(4)]
        ranking = [
            {"video_id": "RNEU", "datum": "2026-12-01", "publish_at": iso(59), "kanal": "haupt"},
            {"video_id": "RALT", "datum": "2026-10-01", "publish_at": iso(61), "kanal": "haupt"},
        ]
        with open(os.path.join("data", "ranking.jsonl"), "w", encoding="utf-8") as f:
            for row in ranking:
                f.write(json.dumps(row) + "\n")
        # Longform-Videos stehen zusaetzlich in uploads.jsonl (dort steht auch publish_at).
        uploads += [
            {"video_id": "LNEU", "streamer": "demo", "title": "Titel LNEU", "kind": "longform",
             "variante": "longform", "publish_at": iso(59), "kanal": "haupt"},
            {"video_id": "LALT", "streamer": "demo", "title": "Titel LALT", "kind": "longform",
             "variante": "longform", "publish_at": iso(61), "kanal": "haupt"},
        ]
        with open(os.path.join("data", "uploads.jsonl"), "w", encoding="utf-8") as f:
            for row in uploads:
                f.write(json.dumps(row) + "\n")
        longform = [
            {"longform_video_id": "LNEU", "streamer": "demo", "publish_at": iso(59), "kanal": "haupt"},
            {"longform_video_id": "LALT", "streamer": "demo", "publish_at": iso(61), "kanal": "haupt"},
        ]
        with open(os.path.join("data", "longform.jsonl"), "w", encoding="utf-8") as f:
            for row in longform:
                f.write(json.dumps(row) + "\n")
        ids = [r["video_id"] for r in uploads] + [r["video_id"] for r in ranking]
        infos = {vid: {"video_id": vid, "kanal": "K", "titel": f"Titel {vid}",
                       "veroeffentlicht": iso(1), "views": 100, "likes": 1, "kommentare": 0}
                 for vid in ids}

        with mock.patch.dict(os.environ, {"YT_API_KEY": "x", "GITHUB_ACTIONS": "",
                                          "GITHUB_STEP_SUMMARY": ""}, clear=False), \
                mock.patch.object(views, "video_infos", lambda i: {x: infos[x] for x in i}), \
                mock.patch.object(views, "kanal_videos", lambda k: []), \
                mock.patch.object(views, "tiktok_posts", lambda kanal: {"posts": []}), \
                mock.patch.object(stand, "commit_push", lambda *a, **k: True), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(views.main(), 0)

        with open("data/viewsberichte_de.md", encoding="utf-8") as f:
            de = f.read()
        for vid in ("NEU0", "NEU1", "NEU2", "NEU3", "RNEU", "LNEU"):
            self.assertIn(f"Titel {vid}", de)
        for vid in ("ALT0", "ALT1", "ALT2", "ALT3", "RALT", "LALT"):
            self.assertNotIn(f"Titel {vid}", de)
        # Alte Videos bleiben in den Rohdaten (views.jsonl), nur nicht im Bericht.
        self.assertEqual(len(views.jsonl_lesen(views.VIEWS_JSONL)), len(ids))


class ViewsTikTokTests(unittest.TestCase):
    def test_tiktok_posts_und_bericht_mit_cursor_paging(self):
        seite1 = {
            "data": [{
                "platform": "tiktok", "platformPostId": "tt-1", "postId": "z-1",
                "platformPostUrl": "https://www.tiktok.com/@demo/video/tt-1",
                "publishedAt": "2026-12-20T17:00:00Z",
                "metrics": {"views": 500, "likes": 20, "comments": 3, "shares": 4},
                "post": {"content": "Bester Clip #Clip\nZeile 2"},
            }],
            "pagination": {"hasMore": True, "nextCursor": "c2"},
        }
        seite2 = {
            "data": [
                {
                    "platform": "tiktok", "platformPostId": "tt-2", "postId": "z-2",
                    "platformPostUrl": None,
                    "publishedAt": "2026-12-19T17:00:00Z",
                    "metrics": {"views": None, "likes": 1, "comments": 0, "shares": None},
                    "post": {"content": ""},
                },
                # Von Hand gepostetes Video: postId fehlt (nicht aus dem Tool), wird nur gezaehlt.
                {
                    "platform": "tiktok", "platformPostId": "tt-fremd", "postId": None,
                    "platformPostUrl": "https://www.tiktok.com/@demo/video/tt-fremd",
                    "publishedAt": "2026-12-18T17:00:00Z",
                    "metrics": {"views": 999, "likes": 50, "comments": 5, "shares": 5},
                    "post": {"content": "Fremdes Video"},
                },
            ],
            "pagination": {"hasMore": False, "nextCursor": None},
        }
        aufrufe = []

        def fake_api(key, method, pfad):
            aufrufe.append(pfad)
            return 200, json.dumps(seite1 if "cursor=" not in pfad else seite2), {}

        with mock.patch.object(views, "tiktok_tool_ids", return_value={"z-1", "z-2"}), \
                mock.patch.object(views.tiktok, "_account_id", lambda *a, **k: ("acc-1", "", "")), \
                mock.patch.object(views.tiktok, "_api", side_effect=fake_api):
            daten = views.tiktok_posts("haupt", key="geheim", jetzt=datetime(2026, 12, 25, tzinfo=timezone.utc))
        self.assertEqual(len(aufrufe), 2)
        self.assertIn("accountId=acc-1", aufrufe[0])
        self.assertIn("cursor=c2", aufrufe[1])
        posts = daten["posts"]
        self.assertEqual([p["post_id"] for p in posts], ["tt-1", "tt-2"])
        self.assertEqual(daten["nicht_tool"], 1)
        self.assertEqual(posts[0]["titel"], "Bester Clip #Clip Zeile 2")
        self.assertEqual(posts[0]["views"], 500)
        self.assertEqual(posts[1]["titel"], "(ohne Text)")
        self.assertEqual(posts[1]["views"], 0)
        self.assertEqual(posts[1]["shares"], 0)

        text = views.bericht([], 0, tiktok_daten=daten)
        self.assertIn("## TikTok", text)
        self.assertIn("[Bester Clip #Clip Zeile 2](https://www.tiktok.com/@demo/video/tt-1)", text)
        self.assertIn("500 Views, 20 Likes, 3 Kommentare, 4 Shares", text)
        self.assertNotIn("Fremdes Video", text)
        self.assertIn("1 TikTok-Videos nicht aus dem Tool sind nicht gezaehlt.", text)

    def test_tool_ids_aus_uploads_ranking_und_gruppen(self):
        tmp = tempfile.TemporaryDirectory()
        old = os.getcwd()
        try:
            os.chdir(tmp.name)
            for d in ("data/uploads", "data/ranking", "data/gruppen"):
                os.makedirs(d, exist_ok=True)
            with open("data/uploads/u1.json", "w", encoding="utf-8") as f:
                json.dump({"tiktok_status": "fertig", "tiktok_post_id": "z-u1"}, f)
            with open("data/ranking/2026-12-22.json", "w", encoding="utf-8") as f:
                json.dump({"tiktok_status": "fertig", "tiktok_post_id": "z-r1"}, f)
            with open("data/gruppen/g1.json", "w", encoding="utf-8") as f:
                json.dump({"clips": [
                    {"tiktok_status": "fertig", "tiktok_id": "z-g1"},
                    {"tiktok_status": "auth", "tiktok_id": None},
                ]}, f)
            with open("data/uploads/kaputt.json", "w", encoding="utf-8") as f:
                f.write("{kaputt")
            self.assertEqual(views.tiktok_tool_ids(), {"z-u1", "z-r1", "z-g1"})
        finally:
            os.chdir(old)
            tmp.cleanup()

    def test_nicht_standardkanal_ohne_eigene_account_id_faellt_nicht_auf_hauptkonto_zurueck(self):
        aufrufe = []

        def fake_api(key, method, pfad):
            aufrufe.append(pfad)
            if pfad.startswith("/v1/accounts"):
                return 200, json.dumps({"accounts": [
                    {"accountId": "acc-haupt", "platform": "tiktok"},
                    {"accountId": "acc-zwei", "platform": "tiktok"},
                ]}), {}
            return 200, json.dumps({"data": [],
                                    "pagination": {"hasMore": False, "nextCursor": None}}), {}

        env_namen = {"haupt": "ZERNIO_TIKTOK_ACCOUNT_ID", "astreamer": "ZERNIO_TIKTOK_ACCOUNT_ID_2"}
        werte = {"haupt": "acc-haupt", "astreamer": ""}
        with mock.patch.object(views.kanaele, "standard", lambda: "haupt"), \
                mock.patch.object(views.kanaele, "tiktok_env_name", lambda k: env_namen.get(k, "")), \
                mock.patch.object(views.kanaele, "tiktok_account_id", lambda k: werte.get(k, "")), \
                mock.patch.object(views.tiktok, "_api", side_effect=fake_api):
            daten = views.tiktok_posts("astreamer", key="geheim")
            text = views.bericht([], 0, tiktok_daten=daten)
            self.assertEqual(aufrufe, [])  # keine Accounts-Abfrage, kein Rueckfall
            self.assertIn("ZERNIO_TIKTOK_ACCOUNT_ID_2 fehlt", daten["fehler"])
            self.assertIn("Keine TikTok-Zahlen: ZERNIO_TIKTOK_ACCOUNT_ID_2 fehlt", text)

            # Der Hauptkanal mit eigener ID fragt weiterhin sein Konto ab.
            haupt = views.tiktok_posts("haupt", key="geheim")
        self.assertNotIn("fehler", haupt)
        self.assertTrue(any("accountId=acc-haupt" in pfad for pfad in aufrufe))

    def test_tiktok_fehler_und_fehlender_key_brechen_bericht_nicht_ab(self):
        self.assertIn("ZERNIO_API_KEY fehlt", views.tiktok_posts("haupt", key="")["fehler"])
        with mock.patch.object(views.tiktok, "_account_id", lambda *a, **k: ("acc-1", "", "")), \
                mock.patch.object(views.tiktok, "_api", return_value=(402, '{"error":"Analytics add-on required"}', {})):
            daten = views.tiktok_posts("haupt", key="geheim")
        self.assertIn("HTTP 402", daten["fehler"])
        text = views.bericht([], 0, tiktok_daten=daten)
        self.assertIn("Keine TikTok-Zahlen: Zernio antwortet mit HTTP 402", text)


if __name__ == "__main__":
    unittest.main()
