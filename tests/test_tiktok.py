"""Tests fuer den TikTok-Upload ueber Zernio.

Alles mit erfundenen Daten und gefaelschten HTTP-Antworten: kein echter Zernio-Aufruf,
kein Workflow-Start, kein Git-Push.

Aufruf: python3 -m unittest discover -s tests
"""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import abschluss  # noqa: E402
import daily_publish  # noqa: E402
import stand  # noqa: E402
import tiktok  # noqa: E402

API_KEY = "zernio-secret-test-123456"
PRESIGN = {
    "uploadUrl": "https://upload.example/bucket/clip.mp4?sig=abc",
    "publicUrl": "https://media.zernio.com/temp/clip.mp4",
    "key": "temp/clip.mp4",
    "expiresIn": 3600,
}
POST_OK = {
    "message": "Post published successfully",
    "post": {
        "_id": "post-123",
        "status": "published",
        "platforms": [{"platform": "tiktok", "status": "published", "platformPostUrl": None}],
    },
}
ACCOUNTS = {
    "accounts": [
        {"accountId": "acc-tiktok-1", "platform": "tiktok", "username": "demo"},
        {"accountId": "acc-yt-1", "platform": "youtube", "username": "demo"},
    ]
}


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status = status
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        self._body = body.encode("utf-8") if isinstance(body, str) else (body or b"")
        self.headers = headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeZernio:
    """Gefaelschtes urlopen: antwortet auf Accounts, presign, PUT und posts."""

    def __init__(self, accounts=None, presign=None, put=None, post=None,
                 accounts_exc=None, presign_exc=None, put_exc=None, post_exc=None,
                 presign_queue=None, on_post=None):
        self.accounts = accounts if accounts is not None else (200, ACCOUNTS)
        self.presign = presign if presign is not None else (200, PRESIGN)
        self.put = put if put is not None else (200, "", {"ETag": '"abc"'})
        self.post = post if post is not None else (201, POST_OK)
        self.accounts_exc = accounts_exc
        self.presign_exc = presign_exc
        self.put_exc = put_exc
        self.post_exc = post_exc
        self.presign_queue = list(presign_queue or [])
        self.on_post = on_post
        self.calls = []

    @staticmethod
    def _answer(resp):
        status, body = resp[0], resp[1]
        headers = resp[2] if len(resp) > 2 else {}
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if status >= 400:
            raise urllib.error.HTTPError(
                "https://zernio.com/api/test", status, "error", headers,
                io.BytesIO(body.encode("utf-8")),
            )
        return FakeResponse(status, body, headers)

    def __call__(self, req, timeout=None):
        method = req.get_method()
        url = req.full_url
        headers = {k.lower(): v for k, v in req.header_items()}
        self.calls.append({"method": method, "url": url, "headers": headers,
                           "data": req.data, "timeout": timeout})
        if method == "GET" and url.startswith("https://zernio.com/api/v1/accounts"):
            if self.accounts_exc:
                raise self.accounts_exc
            return self._answer(self.accounts)
        if method == "POST" and url == "https://zernio.com/api/v1/media/presign":
            if self.presign_exc:
                raise self.presign_exc
            resp = self.presign_queue.pop(0) if self.presign_queue else self.presign
            return self._answer(resp)
        if method == "PUT" and url.startswith("https://upload.example/"):
            if self.put_exc:
                raise self.put_exc
            return self._answer(self.put)
        if method == "POST" and url == "https://zernio.com/api/v1/posts":
            if self.on_post:
                self.on_post(self)
            if self.post_exc:
                raise self.post_exc
            return self._answer(self.post)
        raise AssertionError("Unerwarteter HTTP-Aufruf: %s %s" % (method, url))

    def posts_calls(self):
        return [c for c in self.calls if c["url"] == "https://zernio.com/api/v1/posts"]

    def post_json(self):
        calls = self.posts_calls()
        return json.loads(calls[-1]["data"].decode("utf-8"))


class BaseTikTokTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"ZERNIO_API_KEY": API_KEY}, clear=False)
        self.env.start()
        for name in ("TIKTOK_AKTIV", "TIKTOK_PRIVACY", "ZERNIO_TIKTOK_ACCOUNT_ID",
                     "TIKTOK_MAX_PRO_TAG", "TIKTOK_ZEITEN", "SLOT_ZEITEN",
                     "TESTLAUF", "GITHUB_STEP_SUMMARY", "GITHUB_RUN_ID", "GRUPPE_NR"):
            os.environ.pop(name, None)
        with open("clip_final.mp4", "wb") as f:
            f.write(b"fake-mp4-data")

    def tearDown(self):
        self.env.stop()
        os.chdir(self.old_cwd)
        self.tmp.cleanup()


class UploadTests(BaseTikTokTest):
    def test_erfolg_sofort(self):
        fake = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload(
                "clip_final.mp4", "Mein Titel", streamer="papaplatte", spiel="Fortnite"
            )
        self.assertEqual((status, post_id, grund), ("hochgeladen", "post-123", ""))
        self.assertEqual([c["method"] for c in fake.calls], ["GET", "POST", "PUT", "POST"])
        for c in fake.calls:
            if c["url"].startswith("https://zernio.com/api/"):
                self.assertEqual(c["headers"].get("authorization"), "Bearer " + API_KEY)
            else:
                self.assertEqual(c["method"], "PUT")
                self.assertNotIn("authorization", c["headers"])
                self.assertEqual(c["headers"].get("content-type"), "video/mp4")
                self.assertEqual(c["data"], b"fake-mp4-data")
            self.assertIsNotNone(c["timeout"])
        presign = json.loads(fake.calls[1]["data"].decode("utf-8"))
        self.assertEqual(presign["filename"], "clip_final.mp4")
        self.assertEqual(presign["contentType"], "video/mp4")
        payload = fake.post_json()
        self.assertEqual(payload["content"],
                         "Mein Titel #papaplatte #Fortnite #Clip #Twitch")
        self.assertEqual(payload["mediaItems"],
                         [{"url": PRESIGN["publicUrl"], "type": "video"}])
        self.assertEqual(payload["platforms"],
                         [{"platform": "tiktok", "accountId": "acc-tiktok-1"}])
        self.assertEqual(payload["tiktokSettings"], {
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "allow_comment": True,
            "allow_duet": True,
            "allow_stitch": True,
            "content_preview_confirmed": True,
            "express_consent_given": True,
        })
        self.assertTrue(payload["publishNow"])
        self.assertNotIn("scheduledFor", payload)
        self.assertNotIn("timezone", payload)

    def test_erfolg_geplant_utc_und_privat(self):
        os.environ["TIKTOK_PRIVACY"] = "privat"
        fake = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, _ = tiktok.upload(
                "clip_final.mp4", "Titel", streamer="x", geplant="2026-12-18T13:00:00Z"
            )
        self.assertEqual(status, "hochgeladen")
        self.assertEqual(post_id, "post-123")
        payload = fake.post_json()
        self.assertEqual(payload["tiktokSettings"]["privacy_level"], "SELF_ONLY")
        self.assertEqual(payload["scheduledFor"], "2026-12-18T13:00:00Z")
        self.assertEqual(payload["timezone"], "UTC")
        self.assertNotIn("publishNow", payload)

    def test_abgelehnt(self):
        fake = FakeZernio(post=(422, {
            "error": "Invalid video", "type": "invalid_request_error",
            "code": "invalid_field_value",
        }))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "abgelehnt")
        self.assertIsNone(post_id)
        self.assertIn("HTTP 422", grund)
        self.assertEqual(len(fake.posts_calls()), 1)

    def test_quota_429(self):
        fake = FakeZernio(post=(429, {
            "error": "Rate limit exceeded. Please retry after 12 seconds.",
            "details": {"currentCount": 601, "limit": 600, "retryAfterSeconds": 12},
        }))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "quota")
        self.assertIsNone(post_id)
        self.assertIn("HTTP 429", grund)

    def test_quota_tageslimit_im_langen_fehlertext(self):
        # Der Hinweis auf das Tageslimit steht weit hinter Zeichen 300: der volle Text zaehlt.
        langer_text = ("x" * 500) + " You have created too many posts in the last 24 hours via the API"
        fake = FakeZernio(post=(400, {"error": langer_text}))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "quota")
        self.assertIsNone(post_id)
        self.assertLessEqual(len(grund), 300)

    def test_quota_daily_active_user_cap(self):
        fake = FakeZernio(post=(502, {
            "error": "Daily active user quota reached",
            "type": "platform_error", "code": "platform_api_error", "platform": "tiktok",
        }))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, _, _ = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "quota")

    def test_auth_401_und_403(self):
        for code in (401, 403):
            with self.subTest(code=code):
                fake = FakeZernio(post=(code, {"error": "invalid_credentials"}))
                with mock.patch("urllib.request.urlopen", side_effect=fake):
                    status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
                self.assertEqual(status, "auth")
                self.assertIsNone(post_id)
                self.assertIn(f"HTTP {code}", grund)

    def test_timeout_nach_post(self):
        fake = FakeZernio(post_exc=TimeoutError("timed out"))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "unklar")
        self.assertIsNone(post_id)
        self.assertIn("POST /v1/posts", grund)
        self.assertEqual(len(fake.posts_calls()), 1)  # POST wird nie wiederholt

    def test_presign_wird_vor_post_wiederholt(self):
        fake = FakeZernio(presign_queue=[(503, {"error": "temporarily_unavailable"}),
                                         (200, PRESIGN)])
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, _ = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "hochgeladen")
        self.assertEqual(post_id, "post-123")
        self.assertEqual(len([c for c in fake.calls if c["url"].endswith("/v1/media/presign")]), 2)
        self.assertEqual(len(fake.posts_calls()), 1)

    def test_mehrere_accounts_ohne_variable_bricht_ab(self):
        zwei = {"accounts": [{"accountId": "a1", "platform": "tiktok"},
                             {"accountId": "a2", "platform": "tiktok"}]}
        fake = FakeZernio(accounts=(200, zwei))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "auth")
        self.assertIsNone(post_id)
        self.assertIn("ZERNIO_TIKTOK_ACCOUNT_ID", grund)
        self.assertEqual(len(fake.calls), 1)  # nur die Accounts-Abfrage

    def test_mehrere_accounts_mit_variable(self):
        zwei = {"accounts": [{"accountId": "a1", "platform": "tiktok"},
                             {"accountId": "a2", "platform": "tiktok"}]}
        os.environ["ZERNIO_TIKTOK_ACCOUNT_ID"] = "a2"
        fake = FakeZernio(accounts=(200, zwei))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, _, _ = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "hochgeladen")
        self.assertEqual(fake.post_json()["platforms"][0]["accountId"], "a2")

    def test_kein_tiktok_account(self):
        fake = FakeZernio(accounts=(200, {"accounts": [{"accountId": "yt", "platform": "youtube"}]}))
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "auth")
        self.assertIsNone(post_id)
        self.assertIn("Kein TikTok-Account", grund)

    def test_fehlender_key(self):
        os.environ.pop("ZERNIO_API_KEY", None)
        fake = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "auth")
        self.assertIsNone(post_id)
        self.assertIn("ZERNIO_API_KEY", grund)
        self.assertEqual(fake.calls, [])


class CaptionTests(unittest.TestCase):
    def test_kurzer_titel_mit_hashtags(self):
        self.assertEqual(
            tiktok.tiktok_caption("Kurzer Titel", "streamer", "Spiel"),
            "Kurzer Titel #streamer #Spiel #Clip #Twitch",
        )
        self.assertEqual(
            tiktok.tiktok_caption("Titel #Alt #Nochwas", "", ""),
            "Titel #Clip #Twitch",
        )

    def test_caption_kuerzung_hashtags_bleiben_komplett(self):
        lang = " ".join(["wort"] * 1000)
        caption = tiktok.tiktok_caption(lang, "streamer", "Spiel")
        self.assertLessEqual(len(caption), 2200)
        self.assertTrue(caption.startswith("wort wort"))
        self.assertTrue(caption.endswith(" #streamer #Spiel #Clip #Twitch"))
        self.assertEqual(caption, caption.strip())
        self.assertNotIn("  ", caption)
        self.assertEqual(caption.count("#"), 4)
        self.assertNotIn("viral", caption.lower())

    def test_caption_ohne_leerzeichen_wird_hart_gekuerzt(self):
        caption = tiktok.tiktok_caption("a" * 5000, "", "")
        self.assertEqual(len(caption), 2200)
        self.assertTrue(caption.endswith(" #Clip #Twitch"))

    def test_privacy_werte(self):
        os.environ.pop("TIKTOK_PRIVACY", None)
        self.assertEqual(tiktok.privacy_level(), "PUBLIC_TO_EVERYONE")
        os.environ["TIKTOK_PRIVACY"] = "privat"
        self.assertEqual(tiktok.privacy_level(), "SELF_ONLY")
        os.environ["TIKTOK_PRIVACY"] = "public"
        self.assertEqual(tiktok.privacy_level(), "PUBLIC_TO_EVERYONE")
        os.environ["TIKTOK_PRIVACY"] = "MUTUAL_FOLLOW_FRIENDS"
        self.assertEqual(tiktok.privacy_level(), "MUTUAL_FOLLOW_FRIENDS")
        os.environ["TIKTOK_PRIVACY"] = "quatsch"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(tiktok.privacy_level(), "PUBLIC_TO_EVERYONE")

    def test_secret_wird_geschwaerzt(self):
        with mock.patch.dict(os.environ, {"ZERNIO_API_KEY": API_KEY}):
            self.assertNotIn(API_KEY, stand.kurz("Fehler mit " + API_KEY))
            self.assertIn("***", stand.kurz("Fehler mit " + API_KEY))


class NachYoutubeTests(BaseTikTokTest):
    def _upload_datei(self, **extra):
        pfad = os.path.join("data", "uploads", "123_clip.json")
        d = {
            "status": "fertig", "video_id": "yt-1", "youtube_id": "yt-1",
            "uploaded_at": "2026-12-18T00:00:00+00:00", "streamer": "demo",
            "title": "Titel", "publish_at": None, "run_id": 123, "clip": "clip",
            "datum": "2026-12-18", "untertitel": True,
        }
        d.update(extra)
        stand.write_json(pfad, d)
        return pfad

    def _lesen(self, pfad):
        return stand.read_json(pfad, {})

    def test_schreibt_laeuft_vor_post_und_fertig_danach(self):
        pfad = self._upload_datei()
        fake = FakeZernio()
        gesehen = {}

        def vor_post(_fake):
            gesehen["status"] = self._lesen(pfad).get("tiktok_status")

        fake.on_post = vor_post
        commit = mock.Mock(return_value=True)
        with mock.patch("urllib.request.urlopen", side_effect=fake), \
                mock.patch.object(stand, "commit_push", commit):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(gesehen.get("status"), "laeuft")
        self.assertEqual(out["tiktok_status"], "fertig")
        self.assertEqual(out["tiktok_id"], "post-123")
        self.assertTrue(out["datei_geaendert"])
        self.assertEqual(out["stoppt"], "")
        d = self._lesen(pfad)
        self.assertEqual(d["tiktok_status"], "fertig")
        self.assertEqual(d["tiktok_post_id"], "post-123")
        self.assertEqual(d["status"], "fertig")       # YouTube-Status bleibt
        self.assertEqual(d["video_id"], "yt-1")
        self.assertEqual(commit.call_count, 1)        # nur der laeuft-Push vor dem Post
        self.assertEqual(commit.call_args[0][0], [pfad])
        self.assertIn("TikTok vormerken", commit.call_args[0][1])

    def test_timeout_nach_post_laesst_laeuft_stehen(self):
        pfad = self._upload_datei()
        fake = FakeZernio(post_exc=TimeoutError("timed out"))
        commit = mock.Mock(return_value=True)
        with mock.patch("urllib.request.urlopen", side_effect=fake), \
                mock.patch.object(stand, "commit_push", commit):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "unklar")
        self.assertIsNone(out["tiktok_id"])
        self.assertFalse(out["datei_geaendert"])
        d = self._lesen(pfad)
        self.assertEqual(d["tiktok_status"], "laeuft")
        self.assertNotIn("tiktok_post_id", d)
        self.assertEqual(commit.call_count, 1)

        # Zweiter Aufruf: laeuft blockiert jeden weiteren Post, kein HTTP.
        fake2 = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake2) as opener, \
                mock.patch.object(stand, "commit_push", commit):
            out2 = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out2["tiktok_status"], "laeuft")
        self.assertEqual(opener.call_count, 0)
        self.assertEqual(fake2.calls, [])
        self.assertEqual(commit.call_count, 1)

    def test_schon_fertig_kein_zweiter_post(self):
        pfad = self._upload_datei(tiktok_status="fertig", tiktok_post_id="alt-post")
        commit = mock.Mock(side_effect=AssertionError("commit darf nicht laufen"))
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "commit_push", commit):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "fertig")
        self.assertEqual(out["tiktok_id"], "alt-post")
        self.assertFalse(out["datei_geaendert"])
        self.assertEqual(opener.call_count, 0)
        self.assertEqual(commit.call_count, 0)
        self.assertEqual(self._lesen(pfad)["tiktok_post_id"], "alt-post")

    def test_schon_laeuft_kein_zweiter_post(self):
        pfad = self._upload_datei(tiktok_status="laeuft")
        commit = mock.Mock(side_effect=AssertionError("commit darf nicht laufen"))
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "commit_push", commit):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "laeuft")
        self.assertIsNone(out["tiktok_id"])
        self.assertEqual(opener.call_count, 0)
        self.assertEqual(commit.call_count, 0)

    def test_aktiv_false_ueberspringt(self):
        pfad = self._upload_datei()
        os.environ["TIKTOK_AKTIV"] = "false"
        vorher = self._lesen(pfad)
        ausgabe = io.StringIO()
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "write_json",
                                  side_effect=AssertionError("kein Schreiben")), \
                mock.patch.object(stand, "commit_push",
                                  side_effect=AssertionError("kein Commit")), \
                redirect_stdout(ausgabe):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "uebersprungen")
        self.assertIsNone(out["tiktok_id"])
        self.assertEqual(opener.call_count, 0)
        self.assertEqual(self._lesen(pfad), vorher)
        self.assertIn("TIKTOK_AKTIV=false", ausgabe.getvalue())

    def test_fehlender_key_ueberspringt(self):
        pfad = self._upload_datei()
        os.environ.pop("ZERNIO_API_KEY", None)
        vorher = self._lesen(pfad)
        ausgabe = io.StringIO()
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "write_json",
                                  side_effect=AssertionError("kein Schreiben")), \
                mock.patch.object(stand, "commit_push",
                                  side_effect=AssertionError("kein Commit")), \
                redirect_stdout(ausgabe):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "uebersprungen")
        self.assertEqual(opener.call_count, 0)
        self.assertEqual(self._lesen(pfad), vorher)
        self.assertIn("ZERNIO_API_KEY fehlt", ausgabe.getvalue())

    def test_testlauf_nur_loggen(self):
        pfad = self._upload_datei()
        os.environ["TESTLAUF"] = "true"
        vorher = self._lesen(pfad)
        ausgabe = io.StringIO()
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "write_json",
                                  side_effect=AssertionError("kein Schreiben")), \
                mock.patch.object(stand, "commit_push",
                                  side_effect=AssertionError("kein Commit")), \
                redirect_stdout(ausgabe):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "uebersprungen")
        self.assertEqual(opener.call_count, 0)
        self.assertEqual(self._lesen(pfad), vorher)
        self.assertIn("würde zu TikTok hochladen", ausgabe.getvalue())

    def test_push_fehler_kein_post(self):
        pfad = self._upload_datei()
        commit = mock.Mock(return_value=False)
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "commit_push", commit):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "fehler")
        self.assertEqual(opener.call_count, 0)
        d = self._lesen(pfad)
        self.assertNotIn("tiktok_status", d)
        self.assertEqual(d["status"], "fertig")
        self.assertEqual(d["video_id"], "yt-1")

    def test_auth_und_quota_werden_gespeichert_und_stoppen(self):
        for code, erwartet in ((401, "auth"), (429, "quota")):
            with self.subTest(erwartet=erwartet):
                pfad = self._upload_datei()
                fake = FakeZernio(post=(code, {"error": "stop"}))
                commit = mock.Mock(return_value=True)
                with mock.patch("urllib.request.urlopen", side_effect=fake), \
                        mock.patch.object(stand, "commit_push", commit):
                    out = daily_publish.tiktok_nach_youtube(
                        pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
                    )
                self.assertEqual(out["tiktok_status"], erwartet)
                self.assertEqual(out["stoppt"], erwartet)
                self.assertTrue(out["datei_geaendert"])
                self.assertEqual(self._lesen(pfad)["tiktok_status"], erwartet)

                # Rest der Gruppe: gestoppt -> kein HTTP, kein Commit, uebersprungen.
                with mock.patch("urllib.request.urlopen",
                                side_effect=AssertionError("kein HTTP")) as opener, \
                        mock.patch.object(stand, "commit_push",
                                          side_effect=AssertionError("kein Commit")):
                    out2 = daily_publish.tiktok_nach_youtube(
                        pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite",
                        gestoppt=erwartet,
                    )
                self.assertEqual(out2["tiktok_status"], "uebersprungen")
                self.assertEqual(opener.call_count, 0)

    def test_abgelehnt_wird_gespeichert_ohne_gruppenstopp(self):
        pfad = self._upload_datei()
        fake = FakeZernio(post=(400, {"error": "bad content"}))
        commit = mock.Mock(return_value=True)
        with mock.patch("urllib.request.urlopen", side_effect=fake), \
                mock.patch.object(stand, "commit_push", commit):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "abgelehnt")
        self.assertEqual(out["stoppt"], "")
        self.assertTrue(out["datei_geaendert"])
        d = self._lesen(pfad)
        self.assertEqual(d["tiktok_status"], "abgelehnt")
        self.assertEqual(d["status"], "fertig")


class GruppeTests(BaseTikTokTest):
    def setUp(self):
        super().setUp()
        os.environ["GRUPPE_NR"] = "1"
        os.environ["GITHUB_RUN_ID"] = "999"
        os.makedirs(os.path.join("clips", "500"), exist_ok=True)
        stand.write_json(os.path.join("clips", "500", "1_demo.json"), {
            "geprueft": True, "title": "Demo Titel", "spiel": "Fortnite",
            "hook_text": "Hook", "score": 9.0,
        })
        with open(os.path.join("clips", "500", "1_demo.mp4"), "wb") as f:
            f.write(b"video")
        stand.write_json("gruppe.json", [{
            "run_id": 500, "clip": "1_demo", "streamer": "demo",
            "vod_id": "111", "vod_url": "https://www.twitch.tv/videos/111",
            "publish_at": "", "intro": False,
        }])
        self.patches = [
            mock.patch.object(stand, "git_pull", return_value=True),
            mock.patch.object(stand, "upload_limit_grund", return_value=""),
            mock.patch.object(stand, "commit_push", return_value=True),
            mock.patch.object(daily_publish, "quota_rest", return_value=(0, {})),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        super().tearDown()

    def _ergebnis(self):
        return stand.read_json(os.path.join("data", "gruppen", "999_1_1.json"), {})

    def test_youtube_fehler_tiktok_laeuft_nicht(self):
        for yt_status in ("abgelehnt", "quota", "auth", "unklar"):
            with self.subTest(yt_status=yt_status):
                # Zwischen den Durchlaeufen aufraeumen.
                stand.write_json("gruppe.json", [{
                    "run_id": 500, "clip": "1_demo", "streamer": "demo",
                    "vod_id": "111", "vod_url": "https://www.twitch.tv/videos/111",
                    "publish_at": "", "intro": False,
                }])
                for pfad in (os.path.join("data", "gruppen", "999_1_1.json"),
                             os.path.join("data", "uploads", "500_1_demo.json")):
                    if os.path.exists(pfad):
                        os.remove(pfad)
                tiktok_mock = mock.Mock(side_effect=AssertionError("TikTok darf nicht laufen"))
                with mock.patch.object(daily_publish, "youtube_upload",
                                       return_value=(yt_status, None, "fehler")), \
                        mock.patch.object(daily_publish, "tiktok_nach_youtube", tiktok_mock), \
                        redirect_stdout(io.StringIO()):
                    rc = daily_publish.gruppe("gruppe.json")
                self.assertEqual(rc, 0)
                self.assertEqual(tiktok_mock.call_count, 0)
                clips = self._ergebnis().get("clips", [])
                erwartet = "fehler" if yt_status in ("quota", "auth") else yt_status
                self.assertEqual(clips[0]["status"], erwartet)
                if erwartet == "fehler":
                    self.assertTrue(clips[0]["grund"].startswith(yt_status + ":"))

    def test_youtube_erfolg_tiktok_felder_im_ergebnis(self):
        tiktok_out = {"tiktok_status": "fertig", "tiktok_id": "tt-post-1",
                      "grund": "", "stoppt": "", "datei_geaendert": True}
        tiktok_mock = mock.Mock(return_value=tiktok_out)
        with mock.patch.object(daily_publish, "youtube_upload",
                               return_value=("hochgeladen", "YTID123", "")), \
                mock.patch.object(daily_publish, "tiktok_nach_youtube", tiktok_mock), \
                redirect_stdout(io.StringIO()):
            rc = daily_publish.gruppe("gruppe.json")
        self.assertEqual(rc, 0)
        self.assertEqual(tiktok_mock.call_count, 1)
        args, kwargs = tiktok_mock.call_args
        up_pfad = os.path.join("data", "uploads", "500_1_demo.json")
        self.assertEqual(args[0], up_pfad)
        self.assertEqual(args[1], os.path.join("clips", "500", "1_demo.mp4"))
        self.assertEqual(args[2], "demo: Demo Titel")
        self.assertEqual(args[3], "demo")
        self.assertEqual(args[4], "")
        self.assertEqual(kwargs.get("spiel"), "Fortnite")
        self.assertEqual(kwargs.get("lauf_test"), False)
        self.assertEqual(kwargs.get("gestoppt"), "")

        daten = self._ergebnis()
        clip = daten["clips"][0]
        self.assertEqual(clip["status"], "hochgeladen")
        self.assertEqual(clip["video_id"], "YTID123")
        self.assertEqual(clip["tiktok_status"], "fertig")
        self.assertEqual(clip["tiktok_id"], "tt-post-1")
        self.assertEqual(set(clip["zeile"].keys()), set(stand.ROW_FIELDS))

        upload = stand.read_json(up_pfad, {})
        self.assertEqual(upload["status"], "fertig")
        self.assertEqual(upload["video_id"], "YTID123")

        # Zweiter commit_push des Clips traegt up_pfad und ergebnis_pfad (TikTok-Ergebnis).
        aufrufe = stand.commit_push.call_args_list
        self.assertTrue(any("TikTok fertig" in c[0][1] for c in aufrufe))

    def test_tiktok_ausnahme_aendert_youtube_nicht(self):
        tiktok_mock = mock.Mock(side_effect=RuntimeError("TikTok kaputt"))
        with mock.patch.object(daily_publish, "youtube_upload",
                               return_value=("hochgeladen", "YTID123", "")), \
                mock.patch.object(daily_publish, "tiktok_nach_youtube", tiktok_mock), \
                redirect_stdout(io.StringIO()):
            rc = daily_publish.gruppe("gruppe.json")
        self.assertEqual(rc, 0)
        clip = self._ergebnis()["clips"][0]
        self.assertEqual(clip["status"], "hochgeladen")
        self.assertEqual(clip["video_id"], "YTID123")
        self.assertEqual(clip["tiktok_status"], "unklar")
        self.assertIsNone(clip["tiktok_id"])
        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        self.assertEqual(upload["status"], "fertig")
        self.assertEqual(upload["video_id"], "YTID123")


class AbschlussTests(BaseTikTokTest):
    def test_tiktok_zeile_in_zusammenfassung(self):
        zeilen = []
        for clip, tiktok_status, tiktok_id in (("a", "fertig", "p1"),
                                               ("b", "abgelehnt", None),
                                               ("c", "uebersprungen", None)):
            zeile = {name: None for name in stand.ROW_FIELDS}
            zeile.update({"uploaded_at": "2026-12-18T00:00:00+00:00",
                          "video_id": "yt-" + clip, "streamer": "s", "title": "T" + clip,
                          "untertitel": True})
            zeilen.append({
                "run_id": "1", "clip": clip, "streamer": "s", "titel": "T" + clip,
                "status": "hochgeladen", "untertitel": True, "video_id": "yt-" + clip,
                "tiktok_status": tiktok_status, "tiktok_id": tiktok_id, "zeile": zeile,
            })
        stand.write_json(os.path.join("data", "gruppen", "runx_1_1.json"), {
            "workflow_run": "runx", "attempt": 1, "gruppe": "1", "clips": zeilen,
        })
        os.environ["GITHUB_RUN_ID"] = "runx"
        gesammelt = []
        with mock.patch.object(stand, "summary", side_effect=gesammelt.append), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                redirect_stdout(io.StringIO()):
            rc = abschluss.main()
        self.assertEqual(rc, 0)
        text = "\n".join(gesammelt)
        self.assertIn("### TikTok (1 gepostet, 1 Fehler)", text)
        self.assertIn("- abgelehnt: s \"Tb\"", text)
        # uploads.jsonl bleibt im alten Format (ohne TikTok-Felder).
        with open(os.path.join("data", "uploads.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(set(row.keys()), set(stand.ROW_FIELDS))


class TageslimitTests(BaseTikTokTest):
    def _tiktok_fertig(self, name, kanal="haupt", **extra):
        pfad = os.path.join("data", "uploads", f"{name}.json")
        d = {"status": "fertig", "video_id": "yt-" + name, "streamer": "demo",
             "kanal": kanal, "tiktok_status": "fertig", "tiktok_post_id": "p-" + name,
             "published_at": None, "publish_at": None, "uploaded_at": stand.iso_now()}
        d.update(extra)
        stand.write_json(pfad, d)
        return pfad

    def _cands(self, kanal="haupt", anzahl=4):
        return [{"id": i, "run_id": 1, "clip": f"c{i}", "streamer": "s",
                 "vod_id": "1", "vod_url": "", "kanal": kanal} for i in range(anzahl)]

    def _flaggen(self, gruppen):
        return {c["clip"]: c["tiktok"] for g in gruppen for c in g["clips"]}

    def test_verteile_markiert_nur_die_besten_zwei_je_kanal(self):
        cands = self._cands("haupt") + self._cands("astreamer")
        for i, c in enumerate(cands):
            c["id"], c["clip"] = i, f"k{i}"
        ids = list(range(8))
        zeiten = {i: "2026-12-31T13:00:00Z" for i in ids}
        gruppen = daily_publish.verteile(ids, cands, zeiten)
        flags = self._flaggen(gruppen)
        self.assertEqual({k for k, v in flags.items() if v}, {"k0", "k1", "k4", "k5"})

    def test_schon_zwei_gepostet_dann_kein_weiterer_fuer_den_kanal(self):
        self._tiktok_fertig("a", publish_at="2026-12-31T13:00:00Z")
        self._tiktok_fertig("b", publish_at="2026-12-31T13:01:00Z")
        cands = self._cands("haupt", 3) + self._cands("astreamer", 2)
        for i, c in enumerate(cands):
            c["id"], c["clip"] = i, f"k{i}"
        ids = list(range(5))
        zeiten = {i: "2026-12-31T13:00:00Z" for i in ids}
        flags = self._flaggen(daily_publish.verteile(ids, cands, zeiten))
        self.assertEqual(flags, {"k0": False, "k1": False, "k2": False,
                                  "k3": True, "k4": True})

    def test_vorgemerkter_clip_belegt_platz(self):
        stand.write_json(os.path.join("data", "uploads", "x.json"), {
            "status": "fertig", "video_id": "yt-x", "kanal": "haupt",
            "tiktok_geplant": True, "publish_at": None, "uploaded_at": stand.iso_now(),
        })
        self.assertEqual(daily_publish.tiktok_belegt_am_tag("haupt", stand.berlin_today()), 1)
        self.assertEqual(daily_publish.tiktok_anzahl_am_tag("haupt", stand.berlin_today()), 0)

    def test_nach_youtube_tageslimit_erreicht(self):
        self._tiktok_fertig("a")
        self._tiktok_fertig("b")
        pfad = os.path.join("data", "uploads", "123_clip.json")
        stand.write_json(pfad, {"status": "fertig", "video_id": "yt-1", "streamer": "demo",
                                "title": "Titel", "publish_at": None, "run_id": 123,
                                "clip": "clip", "kanal": "haupt"})
        vorher = stand.read_json(pfad, {})
        ausgabe = io.StringIO()
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "commit_push",
                                  side_effect=AssertionError("kein Commit")), \
                redirect_stdout(ausgabe):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", kanal="haupt"
            )
        self.assertEqual(out["tiktok_status"], "uebersprungen")
        self.assertEqual(opener.call_count, 0)
        self.assertIn("Tageslimit", out["grund"])
        self.assertEqual(stand.read_json(pfad, {}), vorher)

    def test_nach_youtube_nicht_gewaehlt(self):
        pfad = os.path.join("data", "uploads", "123_clip.json")
        stand.write_json(pfad, {"status": "fertig", "video_id": "yt-1", "streamer": "demo",
                                "title": "Titel", "publish_at": None, "run_id": 123,
                                "clip": "clip", "kanal": "haupt"})
        vorher = stand.read_json(pfad, {})
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "commit_push",
                                  side_effect=AssertionError("kein Commit")):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", kanal="haupt",
                tiktok_gewaehlt=False,
            )
        self.assertEqual(out["tiktok_status"], "uebersprungen")
        self.assertEqual(opener.call_count, 0)
        self.assertIn("besten 2", out["grund"])
        self.assertEqual(stand.read_json(pfad, {}), vorher)

    def test_max_pro_tag(self):
        os.environ.pop("TIKTOK_MAX_PRO_TAG", None)
        self.assertEqual(tiktok.max_pro_tag(), 2)
        os.environ["TIKTOK_MAX_PRO_TAG"] = "3"
        self.assertEqual(tiktok.max_pro_tag(), 3)
        os.environ["TIKTOK_MAX_PRO_TAG"] = "0"
        self.assertEqual(tiktok.max_pro_tag(), 0)
        os.environ["TIKTOK_MAX_PRO_TAG"] = "quatsch"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(tiktok.max_pro_tag(), 2)


class SlotZeitenTests(BaseTikTokTest):
    def test_feste_uhrzeiten_der_reihe_nach(self):
        with mock.patch.object(daily_publish, "SLOT_ZEITEN",
                               "14:07,14:41,15:16,15:52,16:09,17:02,18:11,18:37,19:25"):
            jetzt = datetime(2026, 12, 31, 0, 0, tzinfo=timezone.utc)
            zeiten = daily_publish.slot_zeiten(9, jetzt=jetzt)
        self.assertEqual(zeiten, [
            "2026-12-31T13:07:00Z", "2026-12-31T13:41:00Z", "2026-12-31T14:16:00Z",
            "2026-12-31T14:52:00Z", "2026-12-31T15:09:00Z", "2026-12-31T16:02:00Z",
            "2026-12-31T17:11:00Z", "2026-12-31T17:37:00Z", "2026-12-31T18:25:00Z",
        ])

    def test_feste_uhrzeiten_ueberspringen_belegte(self):
        stand.write_json(os.path.join("data", "uploads", "alt.json"), {
            "status": "fertig", "video_id": "yt-alt", "kanal": "haupt",
            "publish_at": "2026-12-31T13:07:00Z",
        })
        with mock.patch.object(daily_publish, "SLOT_ZEITEN", "14:07,14:41,15:16"):
            jetzt = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
            zeiten = daily_publish.slot_zeiten(3, jetzt=jetzt)
        self.assertEqual(zeiten, [
            "2026-12-31T13:41:00Z", "2026-12-31T14:16:00Z", "2027-01-01T13:07:00Z",
        ])

    def test_feste_uhrzeiten_mit_zu_kurzem_vorlauf(self):
        with mock.patch.object(daily_publish, "SLOT_ZEITEN", "14:07,14:41"):
            # 13:00 UTC = 14:00 Berlin: 14:07 ist nur 7 Minuten voraus, faellt weg.
            jetzt = datetime(2026, 12, 31, 13, 0, tzinfo=timezone.utc)
            zeiten = daily_publish.slot_zeiten(2, jetzt=jetzt)
        self.assertEqual(zeiten, ["2026-12-31T13:41:00Z", "2027-01-01T13:07:00Z"])


class TiktokZeitenTests(BaseTikTokTest):
    def test_standard_zeiten(self):
        self.assertEqual(tiktok.tiktok_zeiten(), [(14, 7), (18, 37)])
        self.assertEqual(tiktok.tiktok_zeit_fuer("2026-12-31", 0), "2026-12-31T13:07:00Z")
        self.assertEqual(tiktok.tiktok_zeit_fuer("2026-12-31", 1), "2026-12-31T17:37:00Z")
        self.assertEqual(tiktok.tiktok_zeit_fuer("2026-12-31", 2), "")
        self.assertEqual(tiktok.tiktok_zeit_fuer("", 0), "")

    def test_eigene_zeiten_sommerzeit_und_fallback(self):
        os.environ["TIKTOK_ZEITEN"] = "10:00,18:37"
        self.assertEqual(tiktok.tiktok_zeit_fuer("2026-07-01", 0), "2026-07-01T08:00:00Z")
        os.environ["TIKTOK_ZEITEN"] = "quatsch"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(tiktok.tiktok_zeiten(), [(14, 7), (18, 37)])

    def test_verteile_setzt_tiktok_zeiten(self):
        cands = [{"id": i, "run_id": 1, "clip": f"c{i}", "streamer": "s",
                  "vod_id": "1", "vod_url": "", "kanal": "haupt"} for i in range(3)]
        zeiten = {i: "2026-12-31T13:07:00Z" for i in range(3)}
        gruppen = daily_publish.verteile([0, 1, 2], cands, zeiten)
        eintraege = {c["clip"]: c for g in gruppen for c in g["clips"]}
        self.assertEqual(eintraege["c0"]["tiktok_zeit"], "2026-12-31T13:07:00Z")
        self.assertEqual(eintraege["c1"]["tiktok_zeit"], "2026-12-31T17:37:00Z")
        self.assertEqual(eintraege["c2"]["tiktok_zeit"], "")
        self.assertFalse(eintraege["c2"]["tiktok"])

    def test_tiktok_zeit_wird_als_termin_geplant(self):
        pfad = os.path.join("data", "uploads", "123_clip.json")
        stand.write_json(pfad, {"status": "fertig", "video_id": "yt-1", "streamer": "demo",
                                "title": "Titel", "publish_at": "2030-06-01T12:00:00Z",
                                "run_id": 123, "clip": "clip", "kanal": "haupt"})
        fake = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake), \
                mock.patch.object(stand, "commit_push", return_value=True):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "2030-06-01T12:00:00Z",
                kanal="haupt", tiktok_zeit="2030-06-01T16:37:00Z",
            )
        self.assertEqual(out["tiktok_status"], "fertig")
        payload = fake.post_json()
        self.assertEqual(payload["scheduledFor"], "2030-06-01T16:37:00Z")
        self.assertEqual(payload["timezone"], "UTC")


class PauseTests(BaseTikTokTest):
    def _pause(self, pfad, tag):
        os.makedirs(os.path.dirname(pfad), exist_ok=True)
        with open(pfad, "w", encoding="utf-8") as f:
            f.write(f"# Kommentar\n{tag}\n")

    def test_tiktok_pause_heute_kein_http(self):
        self._pause(os.path.join("data", "tiktok_pause.txt"), stand.berlin_today())
        fake = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, post_id, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "pause")
        self.assertIsNone(post_id)
        self.assertIn("TikTok-Pause", grund)
        self.assertEqual(fake.calls, [])

    def test_tiktok_pause_gilt_fuer_den_geplanten_tag(self):
        self._pause(os.path.join("data", "tiktok_pause.txt"), "2026-12-18")
        fake = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, _, grund = tiktok.upload(
                "clip_final.mp4", "Titel", geplant="2026-12-18T13:00:00Z"
            )
        self.assertEqual(status, "pause")
        self.assertIn("TikTok-Pause", grund)
        self.assertEqual(fake.calls, [])
        fake2 = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake2):
            status2, _, _ = tiktok.upload(
                "clip_final.mp4", "Titel", geplant="2026-12-19T13:00:00Z"
            )
        self.assertEqual(status2, "hochgeladen")

    def test_upload_pause_sperrt_weiterhin_alles(self):
        self._pause(os.path.join("data", "upload_pause.txt"), stand.berlin_today())
        fake = FakeZernio()
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            status, _, grund = tiktok.upload("clip_final.mp4", "Titel")
        self.assertEqual(status, "pause")
        self.assertIn("Upload-Pause", grund)
        self.assertEqual(fake.calls, [])

    def test_nach_youtube_tiktok_pause_ueberspringt_ohne_commit(self):
        pfad = os.path.join("data", "uploads", "123_clip.json")
        stand.write_json(pfad, {
            "status": "fertig", "video_id": "yt-1", "streamer": "demo",
            "title": "Titel", "publish_at": None, "run_id": 123, "clip": "clip",
        })
        self._pause(os.path.join("data", "tiktok_pause.txt"), stand.berlin_today())
        vorher = self._lesen(pfad)
        ausgabe = io.StringIO()
        with mock.patch("urllib.request.urlopen",
                        side_effect=AssertionError("kein HTTP")) as opener, \
                mock.patch.object(stand, "write_json",
                                  side_effect=AssertionError("kein Schreiben")), \
                mock.patch.object(stand, "commit_push",
                                  side_effect=AssertionError("kein Commit")), \
                redirect_stdout(ausgabe):
            out = daily_publish.tiktok_nach_youtube(
                pfad, "clip_final.mp4", "Titel", "demo", "", spiel="Fortnite"
            )
        self.assertEqual(out["tiktok_status"], "uebersprungen")
        self.assertIsNone(out["tiktok_id"])
        self.assertEqual(opener.call_count, 0)
        self.assertEqual(self._lesen(pfad), vorher)
        self.assertIn("TikTok-Pause", ausgabe.getvalue())

    def _lesen(self, pfad):
        return stand.read_json(pfad, {})


if __name__ == "__main__":
    unittest.main()
