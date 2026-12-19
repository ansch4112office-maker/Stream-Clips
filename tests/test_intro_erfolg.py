"""Tests fuer Intro-Felder auf dem Weg Upload-Datei -> uploads.jsonl -> Auswertung.

Alles mit erfundenen Daten, ohne Netzwerk, ffmpeg oder Zugangsdaten.
Aufruf: python3 -m unittest discover -s tests
"""
import io
import json
import os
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

import abschluss  # noqa: E402
import daily_publish  # noqa: E402
import stand  # noqa: E402
import views  # noqa: E402


class CwdMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp.name)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.tmp.cleanup()


def _zeile(video_id, **extra):
    row = {name: None for name in stand.ROW_FIELDS}
    row.update({
        "uploaded_at": "2026-12-19T10:00:00+00:00",
        "video_id": video_id,
        "streamer": "demo",
        "vod_url": "https://www.twitch.tv/videos/1",
        "title": f"Titel {video_id}",
        "kind": "witz",
        "laenge": 20.0,
        "start_abs": 100,
        "end_abs": 120,
        "untertitel": True,
        "privacy": "public",
        "score": 8.0,
        "publish_at": None,
        "variante": "v4-klassisch-ohne-schnitt",
        "spiel": None,
        "intro_angefordert": True,
        "intro_gebaut": True,
        "intro_modus": "klassisch",
        "intro_fehler": "",
        "peak_start": 8.0,
        "intro_start": 8.0,
        "vorlauf_s": 8.0,
        "nachlauf_s": 12.0,
        "schnitte": [],
    })
    row.update(extra)
    return row


class UploadZeileTests(CwdMixin, unittest.TestCase):
    def _gruppe_mit_fake_finalize(self, info, intro=True):
        os.makedirs(os.path.join("clips", "500"), exist_ok=True)
        stand.write_json(os.path.join("data", "anzeigenamen.json"), {})
        stand.write_json(os.path.join("clips", "500", "1_demo.json"), {
            "geprueft": True, "title": "demo: Rastet aus", "titel_roh": "demo: Rastet aus",
            "kind": "reaktion", "score": 9.0, "laenge": 20.0,
            "start_abs": 100, "end_abs": 120,
            "peak_start": 8.0, "intro_start": 8.0, "hook_text": "Er rastet aus",
        })
        for name in ("1_demo.mp4", "1_demo_src.mp4"):
            with open(os.path.join("clips", "500", name), "wb") as f:
                f.write(b"video")
        stand.write_json("gruppe.json", [{
            "run_id": 500, "clip": "1_demo", "streamer": "demo", "vod_id": "111",
            "vod_url": "https://www.twitch.tv/videos/111", "publish_at": "", "intro": intro,
        }])

        def fake_run(cmd, *args, **kwargs):
            final = cmd[-1]
            with open(final, "wb") as f:
                f.write(b"final")
            pfad = os.path.splitext(final)[0] + "_info.json"
            with open(pfad, "w", encoding="utf-8") as f:
                json.dump(info, f)
            return types.SimpleNamespace(returncode=0)

        yt = mock.Mock(return_value=("hochgeladen", "VID1", ""))
        tt = mock.Mock(return_value={"tiktok_status": "uebersprungen", "tiktok_id": None,
                                     "grund": "", "stoppt": "", "datei_geaendert": False})
        with mock.patch.dict(os.environ, {
                "TESTLAUF": "", "GITHUB_RUN_ID": "777", "GRUPPE_NR": "1",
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
            rc = daily_publish.gruppe("gruppe.json")
        self.assertEqual(rc, 0)

    def test_intro_felder_kommen_in_upload_datei_und_gruppen_zeile_an(self):
        self.assertIn("intro_modus", stand.ROW_FIELDS)
        self._gruppe_mit_fake_finalize({
            "untertitel": True, "intro_gebaut": True, "intro_modus": "loop",
            "intro_fehler": "", "peak_start": 8.4, "intro_start": 8.4,
            "transkript_anfang": "Text",
        })
        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        for feld in ("intro_angefordert", "intro_gebaut", "intro_modus", "intro_fehler",
                     "peak_start", "intro_start"):
            self.assertIn(feld, upload)
        self.assertTrue(upload["intro_angefordert"])
        self.assertTrue(upload["intro_gebaut"])
        self.assertEqual(upload["intro_modus"], "loop")
        self.assertEqual(upload["intro_fehler"], "")
        self.assertEqual(upload["peak_start"], 8.4)
        self.assertEqual(upload["intro_start"], 8.4)
        erg = stand.read_json(os.path.join("data", "gruppen", "777_1_1.json"), {})
        zeile = erg["clips"][0]["zeile"]
        self.assertEqual(set(zeile.keys()), set(stand.ROW_FIELDS))
        self.assertTrue(zeile["intro_gebaut"])
        self.assertEqual(zeile["intro_modus"], "loop")

        # Und die Zeile kommt so in uploads.jsonl an.
        dazu, entfernt = abschluss.merge_uploads_jsonl(abschluss.sammle_zeilen([erg]))
        self.assertEqual((dazu, entfernt), (1, 0))
        rows = stand.jsonl_rows()
        self.assertEqual(len(rows), 1)
        for feld in ("intro_angefordert", "intro_gebaut", "intro_modus", "intro_fehler",
                     "peak_start", "intro_start"):
            self.assertIn(feld, rows[0])
        self.assertEqual(rows[0]["intro_modus"], "loop")

    def test_gescheitertes_intro_landet_als_kein_mit_kurztext(self):
        self._gruppe_mit_fake_finalize({
            "untertitel": True, "intro_gebaut": False, "intro_modus": "klassisch",
            "intro_fehler": "intro.py fehlgeschlagen (Rueckgabewert 1)",
            "transkript_anfang": "Text",
        })
        upload = stand.read_json(os.path.join("data", "uploads", "500_1_demo.json"), {})
        self.assertTrue(upload["intro_angefordert"])
        self.assertFalse(upload["intro_gebaut"])
        self.assertEqual(upload["intro_modus"], "kein")
        self.assertIn("fehlgeschlagen", upload["intro_fehler"])


class MergeTests(CwdMixin, unittest.TestCase):
    def test_merge_schreibt_neue_zeile_mit_allen_feldern(self):
        os.makedirs("data/uploads", exist_ok=True)
        d = _zeile("vid1", intro_angefordert=True, intro_gebaut=False, intro_modus="kein",
                   intro_fehler="kein Hook-Text und kein Titel", peak_start=7.5, intro_start=7.5)
        d["status"] = "fertig"
        stand.write_json("data/uploads/500_1_demo.json", d)
        dazu, entfernt = abschluss.merge_uploads_jsonl(
            abschluss.sammle_zeilen([])
        )
        self.assertEqual((dazu, entfernt), (1, 0))
        row = stand.jsonl_rows()[0]
        self.assertEqual(row["video_id"], "vid1")
        self.assertEqual(row["intro_angefordert"], True)
        self.assertEqual(row["intro_gebaut"], False)
        self.assertEqual(row["intro_modus"], "kein")
        self.assertEqual(row["intro_fehler"], "kein Hook-Text und kein Titel")
        self.assertEqual(row["peak_start"], 7.5)
        self.assertEqual(row["intro_start"], 7.5)

    def test_merge_ergaenzt_fehlende_felder_ohne_werte_zu_ueberschreiben(self):
        os.makedirs("data/uploads", exist_ok=True)
        alt = _zeile("vid1", title="Alter Titel")
        for feld in ("intro_angefordert", "intro_gebaut", "intro_modus", "intro_fehler",
                     "peak_start", "intro_start"):
            alt.pop(feld, None)
        stand.write_jsonl([alt])
        neu = _zeile("vid1", title="Neuer Titel",
                     intro_angefordert=True, intro_gebaut=True, intro_modus="loop",
                     intro_fehler="", peak_start=9.0, intro_start=9.0)
        dazu, entfernt = abschluss.merge_uploads_jsonl([neu])
        self.assertEqual((dazu, entfernt), (0, 0))
        row = stand.jsonl_rows()[0]
        # nichts doppelt, vorhandene Werte bleiben, fehlende Intro-Felder kommen dazu
        self.assertEqual(len(stand.jsonl_rows()), 1)
        self.assertEqual(row["title"], "Alter Titel")
        self.assertEqual(row["intro_angefordert"], True)
        self.assertEqual(row["intro_gebaut"], True)
        self.assertEqual(row["intro_modus"], "loop")
        self.assertEqual(row["intro_fehler"], "")
        self.assertEqual(row["peak_start"], 9.0)
        self.assertEqual(row["intro_start"], 9.0)
        # zweiter Merge aendert nichts mehr
        self.assertEqual(abschluss.merge_uploads_jsonl([neu]), (0, 0))

    def test_merge_setzt_vorhandene_werte_nicht_zurueck(self):
        os.makedirs("data/uploads", exist_ok=True)
        vorhanden = _zeile("vid1", intro_gebaut=True, intro_modus="loop", intro_fehler="")
        stand.write_jsonl([vorhanden])
        neu = _zeile("vid1", intro_gebaut=False, intro_modus="kein",
                     intro_fehler="spaeter gemeldet", peak_start=None, intro_start=None)
        abschluss.merge_uploads_jsonl([neu])
        row = stand.jsonl_rows()[0]
        self.assertTrue(row["intro_gebaut"])
        self.assertEqual(row["intro_modus"], "loop")
        self.assertEqual(row["intro_fehler"], "")
        self.assertEqual(row["peak_start"], 8.0)

    def test_alte_zeile_ohne_intro_felder_bleibt_unangetastet(self):
        os.makedirs("data/uploads", exist_ok=True)
        alt = {
            "uploaded_at": "2026-11-30T12:00:00+00:00", "video_id": "alt1",
            "streamer": "demo", "title": "Alter Clip", "laenge": 15.0,
        }
        stand.write_jsonl([alt])
        # alte Upload-Datei ohne Intro-Felder (row_of liefert None fuer die neuen Felder)
        stand.write_json(os.path.join("data", "uploads", "1_alt.json"), {
            "video_id": "alt1", "streamer": "demo", "status": "fertig",
            "uploaded_at": "2026-11-30T12:00:00+00:00",
        })
        dazu, entfernt = abschluss.merge_uploads_jsonl(abschluss.sammle_zeilen([]))
        self.assertEqual((dazu, entfernt), (0, 0))
        row = stand.jsonl_rows()[0]
        self.assertEqual(row, alt)
        # views behandelt die alte Zeile als unbekannt (alt)
        self.assertEqual(views.intro_gruppe(row.get("intro_gebaut")), "unbekannt (alt)")
        self.assertEqual(views.intro_modus_gruppe(row.get("intro_modus")), "unbekannt (alt)")


class ZusammenfassungTests(CwdMixin, unittest.TestCase):
    def test_intro_uebersicht_zaehlt_angefordert_gebaut_modi_und_fehler(self):
        zeilen = [
            _zeile("v1", intro_angefordert=True, intro_gebaut=True, intro_modus="loop",
                   intro_fehler=""),
            _zeile("v2", intro_angefordert=True, intro_gebaut=True, intro_modus="loop",
                   intro_fehler=""),
            _zeile("v3", intro_angefordert=True, intro_gebaut=True, intro_modus="klassisch",
                   intro_fehler=""),
            _zeile("v4", intro_angefordert=True, intro_gebaut=False, intro_modus="kein",
                   intro_fehler="kein Hook-Text und kein Titel"),
            _zeile("v5", intro_angefordert=True, intro_gebaut=False, intro_modus="kein",
                   intro_fehler="kein Hook-Text und kein Titel"),
            _zeile("v6", intro_angefordert=False, intro_gebaut=False, intro_modus="kein",
                   intro_fehler=""),
            {"video_id": "alt"},
        ]
        u = abschluss.intro_uebersicht(zeilen)
        self.assertEqual(u["gesamt"], 7)
        self.assertEqual(u["angefordert"], 5)
        self.assertEqual(u["gebaut"], 3)
        self.assertEqual(u["quote"], 60.0)
        self.assertEqual(u["modi"], {"loop": 2, "klassisch": 1, "kein": 3})
        self.assertEqual(u["fehler"], {"kein Hook-Text und kein Titel": 2})
        self.assertEqual(u["alt"], 1)

    def test_zusammenfassung_enthaelt_intro_block_mit_zahlen(self):
        os.makedirs(os.path.join("data", "gruppen"), exist_ok=True)
        os.makedirs(os.path.join("data", "uploads"), exist_ok=True)
        clips = []
        for vid, gebaut, modus, fehler in (
            ("v1", True, "loop", ""),
            ("v2", True, "klassisch", ""),
            ("v3", False, "kein", "kein Hook-Text und kein Titel"),
            ("v4", False, "kein", "Intro nicht in der Endfassung"),
            ("v5", False, "kein", "Intro nicht in der Endfassung"),
        ):
            zeile = _zeile(vid, intro_angefordert=True, intro_gebaut=gebaut,
                           intro_modus=modus, intro_fehler=fehler)
            stand.write_json(os.path.join("data", "uploads", f"500_{vid}.json"), zeile)
            zeile_ergebnis = {k: zeile.get(k) for k in stand.ROW_FIELDS}
            clips.append({
                "run_id": "500", "clip": vid, "streamer": "demo", "titel": f"T{vid}",
                "status": "hochgeladen", "untertitel": True, "video_id": vid,
                "grund": "", "zeile": zeile_ergebnis,
            })
        stand.write_json(os.path.join("data", "gruppen", "777_1_1.json"), {
            "workflow_run": "777", "attempt": 1, "gruppe": "1", "clips": clips,
        })
        zusammenfassung = os.path.join(self.tmp.name, "summary.md")
        with mock.patch.dict(os.environ, {
                "TESTLAUF": "", "GITHUB_RUN_ID": "777", "GITHUB_STEP_SUMMARY": zusammenfassung},
                clear=False), \
                mock.patch.object(stand, "commit_push", return_value=True), \
                redirect_stdout(io.StringIO()):
            rc = abschluss.main()
        self.assertEqual(rc, 0)
        with open(zusammenfassung, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("### Intro", text)
        self.assertIn("Angefordert: 5", text)
        self.assertIn("Gebaut: 2 (Quote 40.0 %)", text)
        self.assertIn("Verteilung: loop 1, klassisch 1, kein 3", text)
        self.assertIn("2x Intro nicht in der Endfassung", text)
        self.assertIn("1x kein Hook-Text und kein Titel", text)


class ViewsMitNeuenUndAltenDatenTests(CwdMixin, unittest.TestCase):
    def _video(self, i, intro=None, modus=None):
        v = {
            "video_id": f"v{i}", "kanal": "K", "titel": f"T{i}",
            "veroeffentlicht": "2026-12-01T10:00:00Z", "views": 100 + i * 10,
            "likes": 1, "kommentare": 0, "streamer": "demo", "kind": "witz",
            "laenge": 20, "score": 8, "einzelnoten": {}, "signale": {},
            "variante": "v4-klassisch-ohne-schnitt",
        }
        if intro is not None:
            v["intro_gebaut"] = intro
        if modus is not None:
            v["intro_modus"] = modus
        return v

    def test_neue_daten_und_alte_zeilen_in_den_tabellen(self):
        videos = []
        # 10 mit Intro (5 loop, 5 klassisch), 5 ohne Intro (kein), 5 alte Zeilen ohne Felder
        for i in range(5):
            videos.append(self._video(i, True, "loop"))
        for i in range(5, 10):
            videos.append(self._video(i, True, "klassisch"))
        for i in range(10, 15):
            videos.append(self._video(i, False, "kein"))
        for i in range(15, 20):
            videos.append(self._video(i))
        text = views.bericht(videos, 0)
        self.assertIn("| mit Intro | 10 |", text)
        self.assertIn("| ohne Intro | 5 |", text)
        self.assertIn("| unbekannt (alt) | 5 |", text)
        self.assertIn("| loop | 5 |", text)
        self.assertIn("| klassisch | 5 |", text)
        self.assertIn("| kein | 5 |", text)

    def test_gruppen_unter_fuenf_werden_nicht_angezeigt(self):
        videos = [self._video(i, True, "loop") for i in range(4)]
        videos += [self._video(i, False, "kein") for i in range(4, 9)]
        text = views.bericht(videos, 0)
        self.assertIn("| ohne Intro | 5 |", text)
        self.assertNotIn("| mit Intro |", text)
        self.assertNotIn("| loop |", text)
        # alte Zeilen unter 5 werden ebenfalls ausgeblendet
        self.assertNotIn("unbekannt (alt)", text)


if __name__ == "__main__":
    unittest.main()
