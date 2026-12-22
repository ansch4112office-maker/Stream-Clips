"""Tests fuer mehrere Kanaele (kanaele.json): YouTube- und TikTok-Zuordnung pro Streamer.

Alles mit erfundenen Daten und gefaelschten Antworten: kein echter Upload, kein Netzwerk.
Aufruf: python3 -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
