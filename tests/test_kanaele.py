"""Tests fuer mehrere Kanaele (kanaele.json): YouTube- und TikTok-Zuordnung pro Streamer.

Alles mit erfundenen Daten und gefaelschten Antworten: kein echter Upload, kein Netzwerk.
Aufruf: python3 -m unittest discover -s tests
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import daily_publish  # noqa: E402
import kanaele  # noqa: E402
import longform  # noqa: E402
import ranking  # noqa: E402
import stand  # noqa: E402
import tiktok  # noqa: E402
import views  # noqa: E402

KONFIG = {
    "standard": "haupt",
    "kanaele": {
        "haupt": {
            "name": "Deutsche Streamer",
            "youtube": {
                "client_id": "YT_CLIENT_ID",
                "client_secret": "YT_CLIENT_SECRET",
                "refresh_token": "YT_REFRESH_TOKEN",
            },
            "tiktok_account_id": "ZERNIO_TIKTOK_ACCOUNT_ID",
        },
        "astreamer": {
            "name": "A-Streamer",
            "youtube": {
                "client_id": "YT2_CLIENT_ID",
                "client_secret": "YT2_CLIENT_SECRET",
                "refresh_token": "YT2_REFRESH_TOKEN",
            },
            "tiktok_account_id": "ZERNIO_TIKTOK_ACCOUNT_ID_2",
        },
    },
    "streamer": {"trymacs": "astreamer", "Papaplatte": "haupt"},
}


class KanalConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_pfad = os.path.join(self.tmp.name, "kanaele.json")
        with open(self.config_pfad, "w", encoding="utf-8") as f:
            json.dump(KONFIG, f)
        self.env = mock.patch.dict(os.environ, {"KANAELE_DATEI": self.config_pfad}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_zuordnung_und_fallback(self):
        self.assertEqual(kanaele.standard(), "haupt")
        self.assertEqual(kanaele.kanaele(), ["haupt", "astreamer"])
        self.assertEqual(kanaele.kanal_fuer("trymacs"), "astreamer")
        self.assertEqual(kanaele.kanal_fuer("TRYmacs"), "astreamer")
        self.assertEqual(kanaele.kanal_fuer("papaplatte"), "haupt")
        self.assertEqual(kanaele.kanal_fuer("unbekannt"), "haupt")
        self.assertEqual(kanaele.kanal_fuer(""), "haupt")
        self.assertEqual(kanaele.name("astreamer"), "A-Streamer")

    def test_eintrag_ohne_kanal_ist_standard(self):
        self.assertEqual(kanaele.kanal_fuer_eintrag({}), "haupt")
        self.assertEqual(kanaele.kanal_fuer_eintrag({"kanal": "astreamer"}), "astreamer")
        self.assertEqual(kanaele.kanal_fuer_eintrag({"kanal": "gibtsnicht"}), "haupt")

    def test_youtube_env_pro_kanal(self):
        self.assertEqual(kanaele.youtube_env("haupt"), {
            "client_id": "YT_CLIENT_ID", "client_secret": "YT_CLIENT_SECRET",
            "refresh_token": "YT_REFRESH_TOKEN",
        })
        self.assertEqual(kanaele.youtube_env("astreamer"), {
            "client_id": "YT2_CLIENT_ID", "client_secret": "YT2_CLIENT_SECRET",
            "refresh_token": "YT2_REFRESH_TOKEN",
        })

    def test_tiktok_env_pro_kanal(self):
        self.assertEqual(kanaele.tiktok_env_name("haupt"), "ZERNIO_TIKTOK_ACCOUNT_ID")
        self.assertEqual(kanaele.tiktok_env_name("astreamer"), "ZERNIO_TIKTOK_ACCOUNT_ID_2")
        with mock.patch.dict(os.environ, {"ZERNIO_TIKTOK_ACCOUNT_ID_2": "acc-a2"}, clear=False):
            self.assertEqual(kanaele.tiktok_account_id("astreamer"), "acc-a2")

    def test_ohne_datei_nur_hauptkanal(self):
        fehlt = os.path.join(self.tmp.name, "fehlt.json")
        with mock.patch.dict(os.environ, {"KANAELE_DATEI": fehlt}, clear=False):
            self.assertEqual(kanaele.kanaele(), ["haupt"])
            self.assertEqual(kanaele.kanal_fuer("trymacs"), "haupt")
            self.assertEqual(kanaele.youtube_env("haupt")["client_id"], "YT_CLIENT_ID")

    def test_zweiter_kanal_hat_keinen_rueckfall_auf_haupt(self):
        # Nicht konfigurierte YouTube-Werte beim zweiten Kanal bleiben leer: kein Upload auf YT_*.
        cfg = json.loads(json.dumps(KONFIG))
        del cfg["kanaele"]["astreamer"]["youtube"]
        with open(self.config_pfad, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        env = {k: v for k, v in os.environ.items()
               if k not in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(kanaele.youtube_env("astreamer"),
                             {"client_id": "", "client_secret": "", "refresh_token": ""})
            self.assertEqual(len(kanaele.youtube_fehlt("astreamer")), 3)

    def test_youtube_upload_meldet_fehlende_yt2_daten(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("YT2_")}
        env.update({"YT_CLIENT_ID": "a", "YT_CLIENT_SECRET": "b", "YT_REFRESH_TOKEN": "c"})
        with mock.patch.dict(os.environ, env, clear=True):
            status, video_id, grund = daily_publish.youtube_upload(
                "clip.mp4", "Titel", "trymacs", kanal="astreamer"
            )
        self.assertEqual(status, "auth")
        self.assertIsNone(video_id)
        self.assertIn("YT2_CLIENT_ID", grund)


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = json.dumps(body).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TikTokAccountTests(unittest.TestCase):
    ZWEI = {"accounts": [{"accountId": "a1", "platform": "tiktok"},
                         {"accountId": "a2", "platform": "tiktok"}]}
    POST = {"post": {"_id": "post-1", "status": "published",
                     "platforms": [{"platform": "tiktok", "status": "published"}]}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, old)
        self.env = mock.patch.dict(os.environ, {"ZERNIO_API_KEY": "key-123456789"}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in ("TIKTOK_AKTIV", "TIKTOK_PRIVACY", "ZERNIO_TIKTOK_ACCOUNT_ID",
                     "ZERNIO_TIKTOK_ACCOUNT_ID_2"):
            os.environ.pop(name, None)
        with open("clip_final.mp4", "wb") as f:
            f.write(b"fake")

    def _fake(self, accounts):
        calls = []

        def urlopen(req, timeout=None):
            url = req.full_url
            calls.append((req.get_method(), url, req.data))
            if url.startswith("https://zernio.com/api/v1/accounts"):
                return FakeResponse(200, accounts)
            if url.endswith("/v1/media/presign"):
                return FakeResponse(200, {"uploadUrl": "https://upload.example/x",
                                          "publicUrl": "https://media.example/x.mp4"})
            if url.startswith("https://upload.example/"):
                return FakeResponse(200, {})
            if url.endswith("/v1/posts"):
                return FakeResponse(201, self.POST)
            raise AssertionError("unerwartete URL " + url)
        return urlopen, calls

    def test_account_id_des_kanals_wird_benutzt(self):
        urlopen, calls = self._fake(self.ZWEI)
        with mock.patch("urllib.request.urlopen", side_effect=urlopen):
            status, post_id, grund = tiktok.upload(
                "clip_final.mp4", "Titel", "trymacs", account_id="a2",
                account_env="ZERNIO_TIKTOK_ACCOUNT_ID_2",
            )
        self.assertEqual((status, post_id, grund), ("hochgeladen", "post-1", ""))
        post = json.loads(calls[-1][2].decode("utf-8"))
        self.assertEqual(post["platforms"][0]["accountId"], "a2")

    def test_unbekannte_account_id_bricht_ab(self):
        urlopen, calls = self._fake(self.ZWEI)
        with mock.patch("urllib.request.urlopen", side_effect=urlopen):
            status, post_id, grund = tiktok.upload(
                "clip_final.mp4", "Titel", "trymacs", account_id="weg",
                account_env="ZERNIO_TIKTOK_ACCOUNT_ID_2",
            )
        self.assertEqual(status, "auth")
        self.assertIsNone(post_id)
        self.assertIn("ZERNIO_TIKTOK_ACCOUNT_ID_2", grund)
        self.assertEqual(len(calls), 1)


class KanalDatenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, old)
        os.makedirs("data/uploads", exist_ok=True)
        with open("kanaele.json", "w", encoding="utf-8") as f:
            json.dump(KONFIG, f)
        self.env = mock.patch.dict(os.environ, {"KANAELE_DATEI": ""}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def _upload(self, name, **werte):
        d = {"status": stand.STATUS_FERTIG, "video_id": "vid-" + name, "streamer": "demo",
             "uploaded_at": stand.iso_now(), "kanal": "haupt"}
        d.update(werte)
        stand.write_json(os.path.join("data", "uploads", name + ".json"), d)

    def test_quota_rest_pro_kanal(self):
        self._upload("a", kanal="haupt")
        self._upload("b", kanal="astreamer")
        self._upload("c", kanal="astreamer")
        gesamt, _ = daily_publish.quota_rest()
        haupt, pro_h = daily_publish.quota_rest(kanal="haupt")
        astreamer, pro_a = daily_publish.quota_rest(kanal="astreamer")
        self.assertEqual((gesamt, haupt, astreamer), (3, 1, 2))
        self.assertEqual(sum(pro_a.values()), 2)
        self.assertEqual(sum(pro_h.values()), 1)

    def test_belegte_slots_und_limit_pro_kanal(self):
        jetzt = datetime(2026, 12, 22, 10, tzinfo=timezone.utc)
        spaeter = stand.iso_utc(jetzt + timedelta(hours=4))
        self._upload("a", kanal="haupt", publish_at=spaeter)
        self._upload("b", kanal="astreamer", publish_at=spaeter)
        self.assertTrue(daily_publish.belegte_slots(jetzt, "haupt"))
        self.assertTrue(daily_publish.belegte_slots(jetzt, "astreamer"))
        self.assertEqual(len(daily_publish.belegte_slots(jetzt)), 1)  # gleicher Slot, getrennt gezaehlt

        stand.upload_limit_setzen("test", "astreamer")
        # Eine gemeinsame Upload-Grenze: ein Limit auf einem Kanal sperrt beide Kanaele.
        self.assertTrue(os.path.exists("data/upload_limit.json"))
        self.assertIn("Upload-Limit", stand.upload_limit_grund(jetzt, "haupt"))
        self.assertIn("Upload-Limit", stand.upload_limit_grund(jetzt, "astreamer"))
        self.assertIn("Upload-Limit", stand.upload_limit_grund(jetzt))

    def test_gleiche_tagesgrenze_fuer_alle_kanaele(self):
        montag = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
        dienstag = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        for kanal in ("haupt", "astreamer"):
            self.assertEqual(daily_publish.normale_clips_max(dienstag, kanal), 9)
            self.assertEqual(daily_publish.normale_clips_max(montag, kanal), 8)
        # Montags ist 14:00 auf beiden Kanaelen fuer das Longform reserviert.
        with mock.patch.object(daily_publish, "SLOT_STUNDEN", "14"), \
                mock.patch.object(daily_publish, "SLOT_KAPAZITAET", "2"), \
                mock.patch.object(daily_publish, "SLOT_VERSATZ_MIN", "1"), \
                mock.patch.object(daily_publish, "belegte_slots", return_value={}):
            for kanal in ("haupt", "astreamer"):
                zeiten = daily_publish.slot_zeiten(2, jetzt=montag, kanal=kanal)
                berlin = [stand.parse_iso(x).astimezone(stand.BERLIN).strftime("%H:%M")
                          for x in zeiten]
                self.assertEqual(berlin, ["14:01", "14:02"])

    def test_limit_pro_kanal_und_slots_pro_kanal(self):
        cands = [
            {"id": 0, "streamer": "a", "kanal": "haupt", "run_id": "1", "clip": "c0",
             "vod_id": "", "vod_url": ""},
            {"id": 1, "streamer": "b", "kanal": "astreamer", "run_id": "1", "clip": "c1",
             "vod_id": "", "vod_url": ""},
            {"id": 2, "streamer": "c", "kanal": "haupt", "run_id": "1", "clip": "c2",
             "vod_id": "", "vod_url": ""},
        ]
        chosen = daily_publish.limit([0, 1, 2], cands, {"haupt": 1, "astreamer": 1}, {})
        self.assertEqual(chosen, [0, 1])

        kanal_aufrufe = []

        def fake_slot_zeiten(anzahl, jetzt=None, kanal=None):
            kanal_aufrufe.append((anzahl, kanal))
            return [f"2026-12-22T13:00:00Z"] * anzahl

        with mock.patch.object(daily_publish, "slot_zeiten", side_effect=fake_slot_zeiten):
            zeiten = daily_publish.zeiten_fuer_auswahl([0, 1], cands)
        self.assertEqual(sorted(kanal_aufrufe), [(1, "astreamer"), (1, "haupt")])
        self.assertEqual(zeiten[0], "2026-12-22T13:00:00Z")
        self.assertEqual(zeiten[1], "2026-12-22T13:00:00Z")

    def _kandidat(self, video_id, kanal, jetzt):
        return {
            "status": stand.STATUS_FERTIG, "video_id": video_id, "uploaded_at": stand.iso_utc(
                jetzt - timedelta(hours=24)),
            "kanal": kanal, "run_id": "500", "clip": "1_clip", "streamer": "demo",
            "peak_start": 5, "laenge": 20, "laenge_nach_schnitt": 20,
            "haupt_artefakt": "haupt-clips-1-1-1", "render_run_id": "1",
        }

    def test_ranking_und_longform_pro_kanal(self):
        jetzt = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
        uploads = [self._kandidat("v-haupt", "haupt", jetzt),
                   self._kandidat("v-a", "astreamer", jetzt)]
        # Jeder Kanal hat sein eigenes Ranking/Longform nur aus seinen eigenen Clips.
        for kanal, erwartet in (("haupt", ["v-haupt"]), ("astreamer", ["v-a"])):
            rank = ranking.lade_kandidaten(jetzt, uploads=uploads, verwendet=set(), kanal=kanal)
            self.assertEqual([c["video_id"] for c in rank], erwartet)
            lang = longform.lade_kandidaten(jetzt, uploads=uploads, longform_zeilen=[],
                                            kanal=kanal)
            self.assertEqual([c["video_id"] for c in lang], erwartet)
        self.assertEqual([c["video_id"] for c in ranking.lade_kandidaten(
            jetzt, uploads=uploads, verwendet=set())], ["v-haupt"])
        self.assertEqual([c["video_id"] for c in longform.lade_kandidaten(
            jetzt, uploads=uploads, longform_zeilen=[])], ["v-haupt"])


class ViewsBerichteKanalTests(unittest.TestCase):
    """Zwei taegliche Views-Berichte: DE (Hauptkanal) und NA (A-Streamer)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.old_cwd)
        os.makedirs("data", exist_ok=True)
        config_pfad = os.path.join(self.tmp.name, "kanaele.json")
        with open(config_pfad, "w", encoding="utf-8") as f:
            json.dump(KONFIG, f)
        self.summary_pfad = os.path.join(self.tmp.name, "summary.md")
        env = mock.patch.dict(os.environ, {
            "KANAELE_DATEI": config_pfad, "YT_API_KEY": "x", "GITHUB_ACTIONS": "true",
            "GITHUB_STEP_SUMMARY": self.summary_pfad,
        }, clear=False)
        env.start()
        self.addCleanup(env.stop)

    def test_getrennte_berichte_fuer_hauptkanal_und_astreamer(self):
        alt = stand.iso_utc(datetime.now(timezone.utc) - timedelta(days=4))
        uploads = [
            # Alte Zeile ohne "kanal" und neuer Hauptkanal-Eintrag -> DE.
            {"video_id": "DE1", "streamer": "papaplatte", "kind": "clip",
             "variante": "v4-klassisch-ohne-schnitt", "laenge": 20, "publish_at": ""},
            {"video_id": "DE2", "streamer": "papaplatte", "kind": "clip", "kanal": "haupt",
             "variante": "v4-klassisch-ohne-schnitt", "laenge": 20, "publish_at": ""},
            # Alte Zeile eines NA-Streamers ohne "kanal": lief auf dem Hauptkanal -> DE.
            {"video_id": "DEALT", "streamer": "clix", "kind": "clip",
             "variante": "v3-intro", "laenge": 20, "publish_at": ""},
            # A-Streamer-Kanal -> NA.
            {"video_id": "NA1", "streamer": "trymacs", "kind": "clip", "kanal": "astreamer",
             "variante": "v4-klassisch-ohne-schnitt", "laenge": 20, "publish_at": ""},
            {"video_id": "NA2", "streamer": "trymacs", "kind": "clip", "kanal": "astreamer",
             "variante": "v4-klassisch-ohne-schnitt", "laenge": 20, "publish_at": ""},
            # Longform je Kanal.
            {"video_id": "LDE", "streamer": "Longform", "kind": "longform",
             "variante": "longform", "title": "Longform DE", "laenge": 490, "publish_at": ""},
            {"video_id": "LNA", "streamer": "Longform", "kind": "longform",
             "kanal": "astreamer", "variante": "longform", "title": "Longform NA",
             "laenge": 490, "publish_at": ""},
        ]
        with open("data/uploads.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(z) + "\n" for z in uploads)
        with open("data/ranking.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps({"datum": "2026-12-19", "video_id": "RDE", "kind": "ranking",
                                "variante": "ranking-top5", "titel": "Top 5 DE",
                                "clips": []}) + "\n")
            f.write(json.dumps({"datum": "2026-12-19", "video_id": "RNA", "kind": "ranking",
                                "kanal": "astreamer", "variante": "ranking-top5",
                                "titel": "Top 5 NA", "clips": []}) + "\n")
        with open("data/longform.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps({"woche": "2026-W50", "clip_id": "1/c", "video_id": "CLIP1",
                                "longform_video_id": "LDE"}) + "\n")
            f.write(json.dumps({"woche": "2026-W50", "clip_id": "2/c", "video_id": "CLIP2",
                                "kanal": "astreamer", "longform_video_id": "LNA"}) + "\n")

        def info(vid, kanal, views):
            return {"video_id": vid, "kanal": kanal, "titel": f"Titel {vid}",
                    "veroeffentlicht": alt, "views": views, "likes": 1, "kommentare": 0}

        infos = {
            "DE1": info("DE1", "YT_DE", 100), "DE2": info("DE2", "YT_DE", 200),
            "DEALT": info("DEALT", "YT_DE", 50), "LDE": info("LDE", "YT_DE", 500),
            "RDE": info("RDE", "YT_DE", 300),
            "NA1": info("NA1", "YT_NA", 50), "NA2": info("NA2", "YT_NA", 70),
            "LNA": info("LNA", "YT_NA", 500), "RNA": info("RNA", "YT_NA", 400),
            # Kanal-Videos ohne Eintrag in uploads/ranking/longform.
            "FREMD_DE": info("FREMD_DE", "YT_DE", 999), "FREMD_NA": info("FREMD_NA", "YT_NA", 999),
        }

        def fake_video_infos(ids):
            return {i: infos[i] for i in ids}

        def fake_kanal_videos(kid):
            return ["FREMD_DE"] if kid == "YT_DE" else ["FREMD_NA"]

        pushes = []

        def fake_push(pfade, msg, *a, **k):
            pushes.append((list(pfade), msg))
            return True

        with mock.patch.object(views, "video_infos", side_effect=fake_video_infos), \
                mock.patch.object(views, "kanal_videos", side_effect=fake_kanal_videos), \
                mock.patch.object(stand, "commit_push", side_effect=fake_push), \
                redirect_stdout(io.StringIO()):
            rc = views.main()
        self.assertEqual(rc, 0)
        with open("data/viewsberichte_de.md", encoding="utf-8") as f:
            de = f.read()
        with open("data/viewsberichte_na.md", encoding="utf-8") as f:
            na = f.read()
        self.assertFalse(os.path.exists("data/views_bericht.md"))
        self.assertIn("# Views-Auswertung DE (Deutsche Streamer) vom", de)
        self.assertIn("# Views-Auswertung NA (A-Streamer) vom", na)

        # Normale Clips: alter Eintrag ohne "kanal" zaehlt zum Hauptkanal (DE).
        de_clips, de_rest = de.split("## Ranking", 1)
        self.assertIn("3 Videos ausgewertet", de)
        for vid in ("DE2", "DEALT"):
            self.assertIn(f"https://youtu.be/{vid}", de_clips)
        self.assertNotIn("NA1", de_clips)
        na_clips, na_rest = na.split("## Ranking", 1)
        self.assertIn("2 Videos ausgewertet", na)
        for vid in ("NA1", "NA2"):
            self.assertIn(f"https://youtu.be/{vid}", na_clips)
        self.assertNotIn("DE1", na_clips)

        # Ranking: je Kanal nur das eigene.
        de_rank, de_lang = de_rest.split("## Longform", 1)
        na_rank, na_lang = na_rest.split("## Longform", 1)
        self.assertIn("1 Ranking-Videos ausgewertet", de)
        self.assertIn("https://youtu.be/RDE", de_rank)
        self.assertNotIn("RNA", de_rank)
        self.assertIn("1 Ranking-Videos ausgewertet", na)
        self.assertIn("https://youtu.be/RNA", na_rank)
        self.assertNotIn("RDE", na_rank)

        # Longform: je Kanal nur das eigene.
        self.assertIn("1 Longform-Videos ausgewertet", de)
        self.assertIn("https://youtu.be/LDE", de_lang)
        self.assertNotIn("LNA", de_lang)
        self.assertIn("1 Longform-Videos ausgewertet", na)
        self.assertIn("https://youtu.be/LNA", na_lang)
        self.assertNotIn("LDE", na_lang)

        # Kanal-Videos ohne Zuordnung: im Bericht ihres Kanals gezaehlt, nicht ausgewertet.
        self.assertIn("1 Kanal-Videos ohne Eintrag", de)
        self.assertIn("1 Kanal-Videos ohne Eintrag", na)
        self.assertNotIn("FREMD_DE", de)
        self.assertNotIn("FREMD_NA", na)

        # Beide Berichte stehen in der Workflow-Zusammenfassung und werden committet.
        with open(self.summary_pfad, encoding="utf-8") as f:
            summary = f.read()
        self.assertIn("# Views-Auswertung DE (Deutsche Streamer) vom", summary)
        self.assertIn("# Views-Auswertung NA (A-Streamer) vom", summary)
        self.assertEqual(len(pushes), 1)
        self.assertIn("data/views.jsonl", pushes[0][0])
        self.assertIn("data/viewsberichte_de.md", pushes[0][0])
        self.assertIn("data/viewsberichte_na.md", pushes[0][0])

    def test_gesamtbericht_ueber_alle_kanaele(self):
        alt = stand.iso_utc(datetime.now(timezone.utc) - timedelta(days=4))
        uploads = [
            {"video_id": "H1", "streamer": "papaplatte", "kind": "clip", "kanal": "haupt",
             "variante": "v4-klassisch-ohne-schnitt", "laenge": 20, "publish_at": ""},
            {"video_id": "A1", "streamer": "trymacs", "kind": "clip", "kanal": "astreamer",
             "variante": "v4-klassisch-ohne-schnitt", "laenge": 20, "publish_at": ""},
            {"video_id": "LH", "streamer": "Longform", "kind": "longform",
             "variante": "longform", "title": "Longform Haupt", "laenge": 490, "publish_at": ""},
            {"video_id": "LA", "streamer": "Longform", "kind": "longform",
             "kanal": "astreamer", "variante": "longform", "title": "Longform NA",
             "laenge": 490, "publish_at": ""},
        ]
        with open("data/uploads.jsonl", "w", encoding="utf-8") as f:
            f.writelines(json.dumps(z) + "\n" for z in uploads)
        with open("data/ranking.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps({"datum": "2026-12-19", "video_id": "RH", "kind": "ranking",
                                "variante": "ranking-top5", "titel": "Top 5 Haupt",
                                "clips": []}) + "\n")
            f.write(json.dumps({"datum": "2026-12-19", "video_id": "RA", "kind": "ranking",
                                "kanal": "astreamer", "variante": "ranking-top5",
                                "titel": "Top 5 NA", "clips": []}) + "\n")
        with open("data/longform.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps({"woche": "2026-W50", "clip_id": "1/c", "video_id": "C1",
                                "longform_video_id": "LH"}) + "\n")
            f.write(json.dumps({"woche": "2026-W50", "clip_id": "2/c", "video_id": "C2",
                                "kanal": "astreamer", "longform_video_id": "LA"}) + "\n")

        def info(vid, kanal, views):
            return {"video_id": vid, "kanal": kanal, "titel": f"Titel {vid}",
                    "veroeffentlicht": alt, "views": views, "likes": 1, "kommentare": 0}

        infos = {
            "H1": info("H1", "YT_DE", 100), "A1": info("A1", "YT_NA", 200),
            "RH": info("RH", "YT_DE", 300), "RA": info("RA", "YT_NA", 400),
            "LH": info("LH", "YT_DE", 500), "LA": info("LA", "YT_NA", 600),
        }

        def fake_tiktok(kanal):
            if kanal == "haupt":
                return {"posts": [{"post_id": "tt-h", "titel": "TT Haupt",
                                   "veroeffentlicht": alt,
                                   "url": "https://www.tiktok.com/@de/video/1", "views": 11,
                                   "likes": 1, "kommentare": 0, "shares": 0}],
                        "nicht_tool": 0}
            return {"posts": [{"post_id": "tt-a", "titel": "TT NA",
                               "veroeffentlicht": alt,
                               "url": "https://www.tiktok.com/@na/video/2", "views": 22,
                               "likes": 2, "kommentare": 0, "shares": 0}],
                    "nicht_tool": 0}

        pushes = []

        def fake_push(pfade, msg, *a, **k):
            pushes.append((list(pfade), msg))
            return True

        with mock.patch.object(views, "video_infos",
                               side_effect=lambda ids: {i: infos[i] for i in ids}), \
                mock.patch.object(views, "kanal_videos", lambda k: []), \
                mock.patch.object(views, "tiktok_posts", side_effect=fake_tiktok), \
                mock.patch.object(stand, "commit_push", side_effect=fake_push), \
                redirect_stdout(io.StringIO()):
            rc = views.main()
        self.assertEqual(rc, 0)
        with open("data/viewsberichte_alle.md", encoding="utf-8") as f:
            alle = f.read()
        clips, rest = alle.split("## Ranking", 1)
        rank, rest = rest.split("## Longform", 1)
        lang, tiktok = rest.split("## TikTok", 1)
        self.assertIn("# Views-Auswertung ALLE (alle Kanaele) vom", alle)
        # Clips beider Kanaele zusammen.
        self.assertIn("2 Videos ausgewertet", clips)
        self.assertIn("https://youtu.be/H1", clips)
        self.assertIn("https://youtu.be/A1", clips)
        # Ranking und Longform beider Kanaele mit Kanal-Spalte.
        self.assertIn("2 Ranking-Videos ausgewertet", rank)
        for vid in ("RH", "RA"):
            self.assertIn(f"https://youtu.be/{vid}", rank)
        self.assertIn("| Datum | Kanal | Video |", rank)
        self.assertIn("| Deutsche Streamer |", rank)
        self.assertIn("| A-Streamer |", rank)
        self.assertIn("2 Longform-Videos ausgewertet", lang)
        for vid in ("LH", "LA"):
            self.assertIn(f"https://youtu.be/{vid}", lang)
        # TikTok beider Konten samt Kanalname.
        self.assertIn("TT Haupt", tiktok)
        self.assertIn("TT NA", tiktok)
        self.assertIn("(Deutsche Streamer)", tiktok)
        self.assertIn("(A-Streamer)", tiktok)
        self.assertIn("gesamt 33 Views", tiktok)
        # Kanalberichte bleiben getrennt.
        with open("data/viewsberichte_de.md", encoding="utf-8") as f:
            de = f.read()
        with open("data/viewsberichte_na.md", encoding="utf-8") as f:
            na = f.read()
        self.assertIn("TT Haupt", de)
        self.assertNotIn("TT NA", de)
        self.assertIn("TT NA", na)
        self.assertNotIn("TT Haupt", na)
        with open(self.summary_pfad, encoding="utf-8") as f:
            summary = f.read()
        self.assertIn("# Views-Auswertung ALLE (alle Kanaele) vom", summary)
        self.assertEqual(len(pushes), 1)
        self.assertIn("data/viewsberichte_alle.md", pushes[0][0])

    def test_gesamtbericht_zeigt_kanal_tabelle(self):
        alt = stand.iso_utc(datetime.now(timezone.utc) - timedelta(days=4))
        videos = [
            {"video_id": f"H{i}", "kanal_name": "Deutsche Streamer", "titel": f"H{i}",
             "veroeffentlicht": alt, "views": 100 + i, "likes": 0, "kommentare": 0,
             "streamer": "a", "kind": "clip", "laenge": 20, "variante": "v4"}
            for i in range(5)
        ] + [
            {"video_id": f"A{i}", "kanal_name": "A-Streamer", "titel": f"A{i}",
             "veroeffentlicht": alt, "views": 200 + i, "likes": 0, "kommentare": 0,
             "streamer": "b", "kind": "clip", "laenge": 20, "variante": "v4"}
            for i in range(5)
        ]
        text = views.bericht(videos, 0, kanal="alle", kuerzel="ALLE",
                             kanal_name="alle Kanaele", kanal_gruppe=True)
        self.assertIn("## Kanal", text)
        self.assertIn("| Deutsche Streamer | 5 |", text)
        self.assertIn("| A-Streamer | 5 |", text)
        # Ohne kanal_gruppe bleibt die Kanal-Tabelle weg.
        self.assertNotIn("## Kanal", views.bericht(videos, 0))


if __name__ == "__main__":
    unittest.main()
