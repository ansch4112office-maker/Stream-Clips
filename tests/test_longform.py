"""Tests fuer das woechentliche Longform-Video (Regeln, Auswahl, Texte, Slot, Ablauf).

Alles mit erfundenen Daten: kein Netzwerk, kein Gemini, kein YouTube, kein ffmpeg.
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
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import daily_publish  # noqa: E402
import longform  # noqa: E402
import stand  # noqa: E402
import views  # noqa: E402

# Montag 21.12.2026 05:00 UTC = 06:00 Berlin. "Gestern" ist Sonntag 20.12.2026.
JETZT = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)


class _FakeDateTime(datetime):
    """Feste Uhrzeit fuer AblaufTests: Montag 12:00 UTC, eine Stunde vor dem 14-Uhr-Slot Berlin."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 21, 12, 0, tzinfo=tz or timezone.utc)
MONTAG_AKTUELL = "2026-12-14"     # Woche mit gestern (Faktor 1,0)
MONTAG_DAVOR = "2026-12-07"       # Faktor 0,85
MONTAG_VORLETZTE = "2026-11-30"   # Faktor 0,7


def _upload(i, streamer=None, datum=MONTAG_AKTUELL, dauer=20.0, views=100, chat=1.0,
            score=50.0, **extra):
    streamer = streamer or f"streamer{i}"
    d = {
        "status": stand.STATUS_FERTIG,
        "video_id": f"vid{i}",
        "run_id": 1000 + i,
        "clip": f"clip{i}",
        "streamer": streamer,
        "anzeigename": streamer.capitalize(),
        "vod_url": f"https://www.twitch.tv/videos/{5000 + i}",
        "vod_id": str(5000 + i),
        "start_abs": 3725 + i,
        "uploaded_at": f"{datum}T10:00:00+00:00",
        "title": f"Titel {i}",
        "titel_roh": f"Titel {i}",
        "kind": "reaktion",
        "laenge": dauer,
        "score": score,
        "signale": {"views": views, "chat_factor": chat},
        "haupt_artefakt": f"haupt-clips-{1000 + i}-1-1",
        "render_run_id": str(1000 + i),
    }
    d.update(extra)
    return d


def _cands(uploads, jetzt=JETZT, longform_zeilen=None):
    return longform.lade_kandidaten(jetzt, uploads=uploads, longform_zeilen=longform_zeilen or [])


def _gesamt(auswahl):
    return sum(float(c["dauer"]) for c in auswahl)


class WochenGewichtungTests(unittest.TestCase):
    def test_wochenfaktor_und_wiederholungsfaktor(self):
        uploads = [
            _upload(1, "anna", MONTAG_AKTUELL,
                    uploaded_at="2026-12-17T10:00:00+00:00"),
            _upload(2, "bob", MONTAG_DAVOR,
                    uploaded_at="2026-12-10T10:00:00+00:00"),
            _upload(3, "carl", MONTAG_VORLETZTE,
                    uploaded_at="2026-12-03T10:00:00+00:00"),
        ]
        cands = _cands(uploads)
        self.assertEqual([c["wochen_index"] for c in cands], [0, 1, 2])
        self.assertEqual([c["woche"] for c in cands], ["2026-W51", "2026-W50", "2026-W49"])
        self.assertEqual([c["wochen_faktor"] for c in cands], [1.0, 0.85, 0.7])
        bewertet = longform.punkte_berechnen(cands)
        basis = bewertet[0]["rang_mix"]
        self.assertAlmostEqual(bewertet[0]["punkte"], basis * 1.0, places=5)
        self.assertAlmostEqual(bewertet[1]["punkte"], basis * 0.85, places=5)
        self.assertAlmostEqual(bewertet[2]["punkte"], basis * 0.7, places=5)

        # Clip 1 war schon in einem Longform -> zusaetzlich x0,8 (auch fuer den Pool markiert).
        cands2 = _cands(uploads, longform_zeilen=[{"clip_id": "1001/clip1", "woche": "2026-W50"}])
        nach_id = {c["clip_id"]: c for c in longform.punkte_berechnen(cands2)}
        self.assertTrue(nach_id["1001/clip1"]["wiederholung"])
        self.assertAlmostEqual(nach_id["1001/clip1"]["punkte"], basis * 0.8, places=5)
        self.assertFalse(nach_id["1002/clip2"]["wiederholung"])

    def test_pool_nur_letzte_drei_kalenderwochen_bis_gestern(self):
        uploads = [
            _upload(1, datum="2026-12-14", uploaded_at="2026-12-14T00:30:00+00:00"),  # Montag neu
            _upload(2, datum="2026-12-20", uploaded_at="2026-12-20T22:30:00+00:00"),  # gestern
            _upload(3, datum="2026-12-21", uploaded_at="2026-12-21T00:30:00+00:00"),  # heute
            _upload(4, datum="2026-11-30", uploaded_at="2026-11-30T10:00:00+00:00"),  # Grenze alt
            _upload(5, datum="2026-11-29", uploaded_at="2026-11-29T22:00:00+00:00"),  # zu alt
            _upload(6, datum="2026-12-16", uploaded_at="2026-12-16T10:00:00+00:00",
                    haupt_artefakt=None),  # kein Artefakt
        ]
        cands = _cands(uploads)
        self.assertEqual(sorted(c["clip_id"] for c in cands),
                         ["1001/clip1", "1002/clip2", "1004/clip4"])


class AuswahlTests(unittest.TestCase):
    def test_wiederholungs_deckel_zwei_einhalb_minuten(self):
        # 6 Wiederholungs-Clips (je 30 s + 2,5 s Einblendung) waeren 195 s > 150 s.
        uploads = []
        for i in range(6):
            uploads.append(_upload(i, f"w{i}", MONTAG_AKTUELL, dauer=30.0, views=500,
                                   chat=5.0, score=90.0))
        for i in range(6, 16):
            uploads.append(_upload(i, f"n{i}", MONTAG_AKTUELL, dauer=35.0, views=100,
                                   chat=1.0, score=50.0))
        zeilen = [{"clip_id": f"{1000 + i}/clip{i}", "woche": "2026-W50"} for i in range(6)]
        cands = _cands(uploads, longform_zeilen=zeilen)
        auswahl = longform.waehle_clips(cands)
        self.assertTrue(auswahl)
        wdh = sum(c["dauer"] for c in auswahl if c["wiederholung"])
        self.assertLessEqual(wdh, longform.LONGFORM_WIEDERHOLUNG_MAX_S + 1e-6)
        self.assertGreater(wdh, 0)  # Wiederholungen sind erlaubt
        self.assertGreaterEqual(_gesamt(auswahl), longform.LONGFORM_MIN_S - 1e-6)

    def test_mindestanteil_aktuelle_woche_vier_minuten(self):
        uploads = []
        # Neueste Woche: 5 Clips a 50 s (52,5 s mit Einblendung) = 262,5 s, aber schwacher Score.
        for i in range(5):
            uploads.append(_upload(i, f"neu{i}", MONTAG_AKTUELL, dauer=50.0, views=10,
                                   chat=0.5, score=10.0))
        # Davor: 15 starke Clips a 30 s (32,5 s); ohne Minimum wuerden nur diese gewinnen.
        for i in range(5, 20):
            uploads.append(_upload(i, f"alt{i}", MONTAG_DAVOR, dauer=30.0, views=500,
                                   chat=5.0, score=90.0))
        cands = _cands(uploads)
        auswahl = longform.waehle_clips(cands)
        self.assertTrue(auswahl)
        aktuelle = sum(c["dauer"] for c in auswahl if c["wochen_index"] == 0)
        self.assertGreaterEqual(aktuelle, longform.LONGFORM_AKTUELLE_WOCHE_MIN_S - 1e-6)
        self.assertGreaterEqual(_gesamt(auswahl), longform.LONGFORM_MIN_S - 1e-6)
        self.assertLessEqual(_gesamt(auswahl), longform.LONGFORM_ZIEL_MAX_S + 1e-6)

    def test_laengenfenster_ziel_acht_bis_acht_einhalb(self):
        uploads = []
        for i in range(20):
            uploads.append(_upload(i, f"s{i}", MONTAG_AKTUELL, dauer=25.0 + (i % 3) * 2))
        cands = _cands(uploads)
        auswahl = longform.waehle_clips(cands)
        self.assertTrue(auswahl)
        gesamt = _gesamt(auswahl)
        self.assertGreaterEqual(gesamt, 480.0 - 1e-6)
        self.assertLessEqual(gesamt, 510.0 + 1e-6)

    def test_neun_minuten_nur_wenn_kein_zielbereich_moeglich(self):
        # Nur 4 Clips a 127,5 s + 2,5 s = 520 s: 480-510 ist nicht moeglich, 520 ist Notfall.
        uploads = [_upload(i, f"s{i}", MONTAG_AKTUELL, dauer=127.5) for i in range(4)]
        auswahl = longform.waehle_clips(_cands(uploads))
        self.assertTrue(auswahl)
        self.assertAlmostEqual(_gesamt(auswahl), 520.0, places=1)
        self.assertLessEqual(_gesamt(auswahl), longform.LONGFORM_HART_MAX_S + 1e-6)

        # Gibt es eine Auswahl im Zielbereich, wird sie dem 9-Minuten-Notfall vorgezogen.
        uploads2 = [_upload(i, f"lang{i}", MONTAG_AKTUELL, dauer=127.5, views=1000)
                    for i in range(4)]
        uploads2 += [_upload(10 + i, f"kurz{i}", MONTAG_AKTUELL, dauer=60.0, views=1)
                     for i in range(8)]
        auswahl2 = longform.waehle_clips(_cands(uploads2))
        self.assertTrue(auswahl2)
        self.assertLessEqual(_gesamt(auswahl2), longform.LONGFORM_ZIEL_MAX_S + 1e-6)

    def test_unter_acht_minuten_keine_auswahl(self):
        uploads = [_upload(i, f"s{i}", MONTAG_AKTUELL, dauer=30.0) for i in range(10)]
        # 10 * (30 + 2,5) = 325 s < 480 s
        self.assertEqual(longform.waehle_clips(_cands(uploads)), [])

    def test_fehlendes_artefakt_wird_uebersprungen(self):
        uploads = [_upload(i, f"s{i}", MONTAG_AKTUELL, dauer=40.0, views=100 - i)
                   for i in range(15)]
        cands = _cands(uploads)
        fehlt = {cands[0]["clip_id"], cands[1]["clip_id"]}
        geprueft = []

        def video_pruefen(c):
            geprueft.append(c["clip_id"])
            if c["clip_id"] in fehlt:
                return False
            c["_video_pfad"] = f"/tmp/{c['clip_id']}.mp4"
            return True

        auswahl = longform.waehle_clips(cands, video_pruefen=video_pruefen)
        self.assertTrue(auswahl)
        ids = {c["clip_id"] for c in auswahl}
        self.assertFalse(ids & fehlt)
        self.assertEqual(len(ids), len(auswahl))
        self.assertGreaterEqual(_gesamt(auswahl), 480.0 - 1e-6)
        self.assertLessEqual(_gesamt(auswahl), 510.0 + 1e-6)
        for c in auswahl:
            self.assertTrue(c["_video_pfad"].endswith("_haupt.mp4")
                            or c["_video_pfad"].endswith(".mp4"))


class ReihenfolgeTests(unittest.TestCase):
    def test_bester_zuerst_zweiter_zuletzt_und_keine_nachbarn(self):
        clips = []
        for i, streamer in enumerate(["anna", "bob", "anna", "carl", "bob", "dora", "anna"]):
            c = {
                "clip_id": f"{i}/c{i}", "streamer": streamer,
                "anzeigename": streamer.capitalize(), "punkte": 1.0 - i * 0.1,
                "views": 100 - i, "chat_factor": 1, "score": 50, "rang_mix": 1.0 - i * 0.1,
                "uploaded_at": f"2026-12-{10 + i:02d}T10:00:00+00:00",
            }
            clips.append(c)
        reihe = longform.ordne_clips(clips)
        self.assertEqual(reihe[0]["clip_id"], "0/c0")
        self.assertEqual(reihe[-1]["clip_id"], "1/c1")
        for a, b in zip(reihe, reihe[1:]):
            self.assertNotEqual(a["streamer"], b["streamer"])

    def test_unvermeidbare_gleiche_nachbarn_brechen_nicht(self):
        clips = [{"clip_id": f"{i}/c{i}", "streamer": "anna", "anzeigename": "Anna",
                  "punkte": 1.0 - i * 0.1, "rang_mix": 1.0 - i * 0.1,
                  "views": 10, "chat_factor": 1, "score": 10,
                  "uploaded_at": "2026-12-10T10:00:00+00:00"} for i in range(3)]
        reihe = longform.ordne_clips(clips)
        self.assertEqual(len(reihe), 3)
        self.assertEqual(reihe[0]["clip_id"], "0/c0")
        self.assertEqual(reihe[-1]["clip_id"], "1/c1")


class TexteTests(unittest.TestCase):
    def _clip(self, i, streamer="anna", name="Anna"):
        return {
            "clip_id": f"{1000 + i}/clip{i}", "streamer": streamer, "anzeigename": name,
            "hook_text": "Rastet komplett aus", "title": f"anna: Rastet komplett aus",
            "titel_roh": f"anna: Rastet komplett aus", "spiel": "Minecraft", "event": "",
            "vod_url": "https://www.twitch.tv/videos/1234", "start_abs": 3725,
            "punkte": 1.0 - i * 0.1, "views": 100 - i, "chat_factor": 1, "score": 5,
            "rang_mix": 1.0 - i * 0.1, "platz": i + 1,
        }

    def test_saetze_ohne_streamernamen_und_stummer_fallback(self):
        clips = [self._clip(0, "anna", "Anna"), self._clip(1, "bob", "Bob")]
        prompts = []

        def ask(prompt):
            prompts.append(prompt)
            return {"saetze": ["Anna rastet komplett aus!", "Bob verliert die Fassung."]}

        saetze = longform.saetze_bestimmen(clips, ask_fn=ask)
        self.assertEqual(len(saetze), 2)
        self.assertNotIn("Anna", saetze[0])
        self.assertNotIn("Bob", saetze[1])
        self.assertIn("rastet komplett aus", saetze[0])
        self.assertEqual(len(prompts), 1)
        self.assertNotIn("anna", prompts[0].lower().split("hook_text")[0])  # kein Name in den Regeln

        def kaputt(prompt):
            raise RuntimeError("kein Netz")
        saetze2 = longform.saetze_bestimmen(clips, ask_fn=kaputt)
        for s in saetze2:
            self.assertNotIn("Anna", s)
            self.assertNotIn("Bob", s)
            self.assertTrue(s.endswith((".", "!")))

    def test_titel_mit_gemini_und_lokal(self):
        clips = [self._clip(0, "anna", "Anna"), self._clip(1, "bob", "Bob"),
                 self._clip(2, "carl", "Carl")]
        lokal = longform.longform_titel(clips, 51, ask_fn=None) \
            if not os.environ.get("GEMINI_API_KEY") else longform.longform_titel_lokal(clips, 51)
        self.assertTrue(lokal.startswith("Die besten Twitch Clips der Woche"))
        self.assertIn("Anna", lokal)
        self.assertIn("KW 51", lokal)
        self.assertLessEqual(len(lokal), 100)

        def ask(prompt):
            self.assertIn("Die besten Twitch Clips der Woche", prompt)
            self.assertIn("KW 51", prompt)
            return {"titel": "Die besten Twitch Clips der Woche: Anna, Bob, Carl (KW 51)"}
        titel = longform.longform_titel(clips, 51, ask_fn=ask)
        self.assertEqual(titel, "Die besten Twitch Clips der Woche: Anna, Bob, Carl (KW 51)")

        def unpassend(prompt):
            return {"titel": "Ganz anderer Titel"}
        titel2 = longform.longform_titel(clips, 51, ask_fn=unpassend)
        self.assertTrue(titel2.startswith("Die besten Twitch Clips der Woche"))
        self.assertIn("KW 51", titel2)

    def test_beschreibung_kapitel_streamer_link_und_hashtags(self):
        clips = [self._clip(i, s, s.capitalize()) for i, s in enumerate(["anna", "bob", "carl"])]
        clips[0]["satz"] = "Es rastet komplett aus."
        clips[1]["satz"] = "Jemand verliert die Fassung."
        clips[2]["satz"] = "Das Spiel dreht sich."
        tags = longform.longform_hashtags(clips)
        beschr = longform.longform_beschreibung(
            clips, tags, {"1000/clip0": 0.0, "1001/clip1": 32.5, "1002/clip2": 70.0})
        zeilen = beschr.split("\n\n")[0].splitlines()
        self.assertEqual(len(zeilen), 3)
        self.assertTrue(zeilen[0].startswith("0:00 Anna:"))
        self.assertTrue(zeilen[1].startswith("0:32 Bob:"))
        self.assertTrue(zeilen[2].startswith("1:10 Carl:"))
        self.assertIn("Ganzer Stream: https://www.twitch.tv/videos/1234?t=1h2m5s", zeilen[0])
        self.assertTrue(beschr.endswith(" ".join(tags)))
        self.assertIn("#Minecraft", tags)
        self.assertEqual(longform.longform_api_tags(tags)[-2:], ["Twitch", "Clip"])


class SlotTests(unittest.TestCase):
    def test_publish_at_sommer_und_winter(self):
        sommer = longform.longform_slot(datetime(2026, 7, 6, 5, 0, tzinfo=timezone.utc))
        self.assertEqual(sommer[0], "2026-07-06T12:00:00Z")  # 14:00 CEST = 12:00 UTC
        self.assertEqual(sommer[1].hour, 14)
        winter = longform.longform_slot(datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc))
        self.assertEqual(winter[0], "2026-12-21T13:00:00Z")  # 14:00 CET = 13:00 UTC
        self.assertEqual(winter[1].hour, 14)
        # Montag nach 13:50 Berlin zeigt auf den naechsten Montag.
        spaet = longform.longform_slot(datetime(2026, 12, 21, 12, 55, tzinfo=timezone.utc))
        self.assertEqual(spaet[0], "2026-12-28T13:00:00Z")

    def test_montags_limit_acht_und_sonntag_neun(self):
        self.assertEqual(daily_publish.normale_clips_max(JETZT), 8)
        sonntag = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(daily_publish.normale_clips_max(sonntag), 9)
        with mock.patch.object(daily_publish, "MAX_UPLOADS", 12), \
                mock.patch.object(daily_publish, "NORMAL_MAX_UPLOADS", 9):
            self.assertEqual(daily_publish.normale_clips_max(JETZT), 9)
            self.assertEqual(daily_publish.normale_clips_max(sonntag), 9)

    def test_normale_slots_respektieren_montag_14_uhr(self):
        with mock.patch.object(daily_publish, "SLOT_STUNDEN", "14"), \
                mock.patch.object(daily_publish, "SLOT_KAPAZITAET", "3"), \
                mock.patch.object(daily_publish, "SLOT_VERSATZ_MIN", "1"), \
                mock.patch.object(daily_publish, "belegte_slots", return_value={}):
            montag = daily_publish.slot_zeiten(3, jetzt=JETZT)
            berlin = [stand.parse_iso(x).astimezone(stand.BERLIN).strftime("%H:%M")
                      for x in montag]
            self.assertEqual(berlin, ["14:01", "14:02", "14:03"])
            sonntag = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
            zeiten = daily_publish.slot_zeiten(3, jetzt=sonntag)
            berlin2 = [stand.parse_iso(x).astimezone(stand.BERLIN).strftime("%H:%M")
                       for x in zeiten]
            self.assertEqual(berlin2, ["14:00", "14:01", "14:02"])
            # Sommerzeit: 14:00 Berlin = 12:00 UTC; Montag reserviert 12:00 UTC.
            sommer = datetime(2026, 7, 6, 8, 0, tzinfo=timezone.utc)
            zeiten3 = daily_publish.slot_zeiten(3, jetzt=sommer)
            utc3 = [stand.parse_iso(x).strftime("%H:%M") for x in zeiten3]
            self.assertEqual(utc3, ["12:01", "12:02", "12:03"])


class AblaufTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_cwd = os.getcwd()
        os.chdir(self.tmp.name)
        # longform.main() prueft datetime.now() gegen den Slot; feste Uhrzeit macht den Test
        # unabhaengig vom echten Kalendertag (sonst z. B. montags nach 12:50 UTC rot).
        p = mock.patch.object(longform, "datetime", _FakeDateTime)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        os.chdir(self.old_cwd)
        self.tmp.cleanup()

    def _clips(self):
        uploads = [_upload(i, f"s{i}", MONTAG_AKTUELL, dauer=40.0, views=100 - i)
                   for i in range(12)]
        return _cands(uploads)

    def _fake_medien(self, clips, ausgabe, dauer=490.0):
        os.makedirs(os.path.dirname(ausgabe), exist_ok=True)
        with open(ausgabe, "wb") as f:
            f.write(b"video")
        start = 0.0
        startzeiten = {}
        for c in clips:
            startzeiten[c["clip_id"]] = round(start, 3)
            start += float(c.get("clip_dauer", 40.0)) + longform.LONGFORM_KARTE_S
        return {"dauer": dauer, "startzeiten": startzeiten, "startliste": [],
                "vorschau": ["longform_out/vorschau_1.png"], "segmente": [], "karten": []}

    def _slot(self):
        slot_berlin = datetime(2026, 12, 21, 14, 0, tzinfo=stand.BERLIN)
        return stand.iso_utc(slot_berlin), slot_berlin

    def test_testlauf_baut_und_aendert_nichts(self):
        clips = self._clips()
        summ = mock.Mock()
        upload = mock.Mock()
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GITHUB_STEP_SUMMARY": ""}, clear=False), \
                mock.patch.object(stand, "testlauf", lambda: True), \
                mock.patch.object(stand, "summary", summ), \
                mock.patch.object(stand, "commit_push") as commit, \
                mock.patch.object(longform, "lade_kandidaten", lambda *a, **k: clips), \
                mock.patch.object(longform, "waehle_clips", lambda *a, **k: [
                    dict(c) for c in sorted(clips, key=longform._punkte_sortierschluessel)[:10]]), \
                mock.patch.object(longform, "longform_slot", lambda jetzt=None: self._slot()), \
                mock.patch.object(longform, "saetze_bestimmen", lambda cs: ["Satz." for _ in cs]), \
                mock.patch.object(longform, "baue_video", side_effect=lambda cs, aus, **k: self._fake_medien(cs, aus)), \
                mock.patch.object(daily_publish, "youtube_upload", upload), \
                redirect_stdout(io.StringIO()):
            rc = longform.main()
        self.assertEqual(rc, 0)
        self.assertFalse(upload.called)
        self.assertFalse(commit.called)
        self.assertTrue(summ.called)
        text = summ.call_args[0][0]
        self.assertIn("Testlauf", text)
        self.assertIn("Gesamtlaenge", text)
        self.assertIn("Wiederholung", text)
        self.assertFalse(os.path.exists("data/longform.jsonl"))
        self.assertFalse(os.path.exists("data/longform"))

    def test_zu_kurz_kein_upload_und_keine_aenderung(self):
        clips = self._clips()
        summ = mock.Mock()
        upload = mock.Mock()
        with mock.patch.object(stand, "testlauf", lambda: False), \
                mock.patch.object(stand, "summary", summ), \
                mock.patch.object(stand, "git_pull", lambda: True), \
                mock.patch.object(stand, "upload_limit_grund", lambda *a: ""), \
                mock.patch.object(stand, "commit_push") as commit, \
                mock.patch.object(stand, "read_json", lambda *a, **k: None), \
                mock.patch.object(stand, "longform_rows", lambda: []), \
                mock.patch.object(longform, "lade_kandidaten", lambda *a, **k: clips), \
                mock.patch.object(longform, "waehle_clips", lambda *a, **k: [
                    dict(c) for c in sorted(clips, key=longform._punkte_sortierschluessel)[:5]]), \
                mock.patch.object(longform, "longform_slot", lambda jetzt=None: self._slot()), \
                mock.patch.object(longform, "saetze_bestimmen", lambda cs: ["Satz." for _ in cs]), \
                mock.patch.object(longform, "baue_video", side_effect=lambda cs, aus, **k: self._fake_medien(cs, aus, dauer=479.9)), \
                mock.patch.object(daily_publish, "youtube_upload", upload), \
                redirect_stdout(io.StringIO()):
            rc = longform.main()
        self.assertEqual(rc, 0)
        self.assertFalse(upload.called)
        self.assertFalse(commit.called)
        self.assertIn("ausserhalb", summ.call_args[0][0])
        self.assertFalse(os.path.exists("data/longform.jsonl"))

    def test_upload_erfolg_schreibt_status_longform_jsonl_und_uploads_jsonl(self):
        clips = self._clips()
        summ = mock.Mock()
        upload = mock.Mock(return_value=("hochgeladen", "LONG1", ""))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GITHUB_STEP_SUMMARY": ""}, clear=False), \
                mock.patch.object(stand, "testlauf", lambda: False), \
                mock.patch.object(stand, "summary", summ), \
                mock.patch.object(stand, "git_pull", lambda: True), \
                mock.patch.object(stand, "upload_limit_grund", lambda *a: ""), \
                mock.patch.object(stand, "commit_push", lambda *a, **k: True), \
                mock.patch.object(stand, "read_json", lambda *a, **k: None), \
                mock.patch.object(stand, "longform_rows", lambda: []), \
                mock.patch.object(longform, "lade_kandidaten", lambda *a, **k: clips), \
                mock.patch.object(longform, "waehle_clips", lambda *a, **k: [
                    dict(c) for c in sorted(clips, key=longform._punkte_sortierschluessel)[:10]]), \
                mock.patch.object(longform, "longform_slot", lambda jetzt=None: self._slot()), \
                mock.patch.object(longform, "saetze_bestimmen", lambda cs: ["Satz." for _ in cs]), \
                mock.patch.object(longform, "baue_video", side_effect=lambda cs, aus, **k: self._fake_medien(cs, aus)), \
                mock.patch.object(daily_publish, "youtube_upload", upload), \
                redirect_stdout(io.StringIO()):
            rc = longform.main()
        self.assertEqual(rc, 0)
        self.assertTrue(upload.called)
        kw = upload.call_args.kwargs
        self.assertIn("titel_voll", kw)
        self.assertIn("beschreibung_text", kw)
        self.assertIn("tags_liste", kw)
        self.assertEqual(stand.parse_iso(kw["publish_at"]).astimezone(stand.BERLIN).hour, 14)
        # Statusdatei
        zustand = stand.read_json(os.path.join("data", "longform", "2026-12-21.json"), {})
        self.assertEqual(zustand["status"], "fertig")
        self.assertEqual(zustand["video_id"], "LONG1")
        self.assertEqual(zustand["kw"], 52)
        # longform.jsonl: pro Clip Woche, Clip-ID, video_id, Wiederholung
        with open("data/longform.jsonl", encoding="utf-8") as f:
            zeilen = [json.loads(z) for z in f if z.strip()]
        self.assertEqual(len(zeilen), 10)
        for z in zeilen:
            for feld in ("woche", "clip_id", "video_id", "wiederholung"):
                self.assertIn(feld, z)
            self.assertEqual(z["longform_video_id"], "LONG1")
            self.assertEqual(z["longform_woche"], "2026-W52")
        # uploads.jsonl mit variante longform
        rows = stand.jsonl_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["video_id"], "LONG1")
        self.assertEqual(rows[0]["variante"], "longform")
        self.assertEqual(rows[0]["kind"], "longform")
        self.assertEqual(stand.parse_iso(rows[0]["publish_at"]).astimezone(stand.BERLIN).hour, 14)

    def test_unklar_setzt_status_unklar_und_zweiter_lauf_laedt_nicht_nochmal(self):
        clips = self._clips()
        summ = mock.Mock()
        upload = mock.Mock(return_value=("unklar", None, "Timeout"))
        common = dict(
            env={"GEMINI_API_KEY": "", "GITHUB_STEP_SUMMARY": ""},
            testlauf=lambda: False,
            summary=summ,
            git_pull=lambda: True,
            upload_limit_grund=lambda *a: "",
            commit_push=lambda *a, **k: True,
            longform_rows=lambda: [],
            lade_kandidaten=lambda *a, **k: clips,
            waehle_clips=lambda *a, **k: [dict(c) for c in sorted(
                clips, key=longform._punkte_sortierschluessel)[:10]],
            longform_slot=lambda jetzt=None: self._slot(),
            saetze_bestimmen=lambda cs: ["Satz." for _ in cs],
            baue_video=lambda cs, aus, **k: self._fake_medien(cs, aus),
        )
        with mock.patch.dict(os.environ, common["env"], clear=False), \
                mock.patch.object(stand, "testlauf", common["testlauf"]), \
                mock.patch.object(stand, "summary", common["summary"]), \
                mock.patch.object(stand, "git_pull", common["git_pull"]), \
                mock.patch.object(stand, "upload_limit_grund", common["upload_limit_grund"]), \
                mock.patch.object(stand, "commit_push", common["commit_push"]), \
                mock.patch.object(stand, "read_json", lambda *a, **k: None), \
                mock.patch.object(stand, "longform_rows", common["longform_rows"]), \
                mock.patch.object(longform, "lade_kandidaten", common["lade_kandidaten"]), \
                mock.patch.object(longform, "waehle_clips", common["waehle_clips"]), \
                mock.patch.object(longform, "longform_slot", common["longform_slot"]), \
                mock.patch.object(longform, "saetze_bestimmen", common["saetze_bestimmen"]), \
                mock.patch.object(longform, "baue_video", common["baue_video"]), \
                mock.patch.object(daily_publish, "youtube_upload", upload), \
                redirect_stdout(io.StringIO()):
            rc = longform.main()
        self.assertEqual(rc, 0)
        zustand = stand.read_json(os.path.join("data", "longform", "2026-12-21.json"), {})
        self.assertEqual(zustand["status"], "unklar")
        self.assertFalse(os.path.exists("data/longform.jsonl"))

        # Zweiter Lauf am selben Tag liest den Status "unklar" und laedt nie doppelt hoch.
        upload2 = mock.Mock()
        with mock.patch.object(stand, "testlauf", lambda: False), \
                mock.patch.object(stand, "summary", summ), \
                mock.patch.object(longform, "longform_slot", lambda jetzt=None: self._slot()), \
                mock.patch.object(daily_publish, "youtube_upload", upload2), \
                redirect_stdout(io.StringIO()):
            rc2 = longform.main()
        self.assertEqual(rc2, 0)
        self.assertFalse(upload2.called)

    def test_quota_upload_limit_setzt_status_fehler(self):
        clips = self._clips()
        summ = mock.Mock()
        upload = mock.Mock(return_value=("quota", None, "uploadLimitExceeded: voll"))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GITHUB_STEP_SUMMARY": ""}, clear=False), \
                mock.patch.object(stand, "testlauf", lambda: False), \
                mock.patch.object(stand, "summary", summ), \
                mock.patch.object(stand, "git_pull", lambda: True), \
                mock.patch.object(stand, "upload_limit_grund", lambda *a: ""), \
                mock.patch.object(stand, "commit_push", lambda *a, **k: True), \
                mock.patch.object(stand, "read_json", lambda *a, **k: None), \
                mock.patch.object(stand, "longform_rows", lambda: []), \
                mock.patch.object(stand, "upload_limit_setzen", lambda grund: (
                    stand.write_json(stand.UPLOAD_LIMIT, {"zeit": stand.iso_now(), "grund": grund})
                    or stand.UPLOAD_LIMIT)), \
                mock.patch.object(longform, "lade_kandidaten", lambda *a, **k: clips), \
                mock.patch.object(longform, "waehle_clips", lambda *a, **k: [
                    dict(c) for c in sorted(clips, key=longform._punkte_sortierschluessel)[:10]]), \
                mock.patch.object(longform, "longform_slot", lambda jetzt=None: self._slot()), \
                mock.patch.object(longform, "saetze_bestimmen", lambda cs: ["Satz." for _ in cs]), \
                mock.patch.object(longform, "baue_video", side_effect=lambda cs, aus, **k: self._fake_medien(cs, aus)), \
                mock.patch.object(daily_publish, "youtube_upload", upload), \
                redirect_stdout(io.StringIO()):
            rc = longform.main()
        self.assertEqual(rc, 0)
        zustand = stand.read_json(os.path.join("data", "longform", "2026-12-21.json"), {})
        self.assertEqual(zustand["status"], "fehler")
        self.assertTrue(os.path.exists(stand.UPLOAD_LIMIT))


class ViewsLongformMainTests(unittest.TestCase):
    def test_views_main_trennt_longform_von_normalen_clips(self):
        with tempfile.TemporaryDirectory() as tmp:
            alt = os.getcwd()
            os.chdir(tmp)
            try:
                os.makedirs("data", exist_ok=True)
                alt_zeit = stand.iso_utc(datetime.now(timezone.utc) - timedelta(days=4))
                with open("data/uploads.jsonl", "w", encoding="utf-8") as f:
                    f.write(json.dumps({"video_id": "NORMAL1", "streamer": "anna", "kind": "clip",
                                        "variante": "v4-klassisch-schnitt", "intro_gebaut": True,
                                        "intro_modus": "klassisch", "laenge": 20, "score": 60,
                                        "signale": {"views": 100}, "publish_at": ""}) + "\n")
                    f.write(json.dumps({"video_id": "LONG1", "streamer": "Longform",
                                        "kind": "longform", "variante": "longform",
                                        "title": "Die besten Twitch Clips der Woche: Anna (KW 51)",
                                        "laenge": 490, "publish_at": ""}) + "\n")
                with open("data/longform.jsonl", "w", encoding="utf-8") as f:
                    f.write(json.dumps({"woche": "2026-W50", "clip_id": "1/c", "video_id": "CLIP1",
                                        "wiederholung": False, "longform_video_id": "LONG1",
                                        "longform_woche": "2026-W51"}) + "\n")
                infos = {
                    "NORMAL1": {"video_id": "NORMAL1", "kanal": "K", "titel": "Normaler Clip",
                                "veroeffentlicht": alt_zeit, "views": 100, "likes": 5,
                                "kommentare": 1},
                    "LONG1": {"video_id": "LONG1", "kanal": "K",
                              "titel": "Die besten Twitch Clips der Woche: Anna (KW 51)",
                              "veroeffentlicht": alt_zeit, "views": 500, "likes": 30,
                              "kommentare": 5},
                }
                with mock.patch.dict(os.environ, {"YT_API_KEY": "x"}, clear=False), \
                        mock.patch.object(views, "video_infos", lambda ids: {i: infos[i] for i in ids}), \
                        mock.patch.object(views, "kanal_videos", lambda k: []), \
                        mock.patch.object(views.stand, "commit_push", lambda *a, **k: True):
                    rc = views.main()
                self.assertEqual(rc, 0)
                with open("data/viewsberichte_de.md", encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("1 Videos ausgewertet", text)
                self.assertIn("## Longform", text)
                self.assertIn("1 Longform-Videos ausgewertet", text)
                vor_longform = text.split("## Longform", 1)[0]
                nach_longform = text.split("## Longform", 1)[1]
                self.assertNotIn("LONG1", vor_longform)
                self.assertIn("LONG1", nach_longform)
            finally:
                os.chdir(alt)


class ViewsLongformTests(unittest.TestCase):
    def test_views_trennt_longform_von_shorts(self):
        alt_zeit = stand.iso_utc(datetime.now(timezone.utc) - timedelta(days=4))
        videos = [
            {"video_id": "NORMAL1", "kanal": "K", "titel": "Normaler Clip",
             "veroeffentlicht": alt_zeit, "views": 100, "likes": 5, "kommentare": 1,
             "streamer": "anna", "kind": "clip", "laenge": 20, "score": 60,
             "einzelnoten": {}, "signale": {}, "variante": "v4-klassisch-schnitt",
             "intro_gebaut": True, "intro_modus": "klassisch"},
            {"video_id": "LONG1", "kanal": "K", "titel": "Die besten Twitch Clips der Woche",
             "veroeffentlicht": alt_zeit, "views": 500, "likes": 30, "kommentare": 5,
             "streamer": "Longform", "kind": "longform", "laenge": 490, "score": None,
             "einzelnoten": None, "signale": None, "variante": "longform"},
        ]
        text = views.bericht(videos[:1], 0, longform_videos=[
            {**videos[1], "ist_longform": True}
        ])
        # Der normale Bericht hat keinen Longform-Clip in den Shorts, aber einen eigenen Abschnitt.
        self.assertIn("## Longform", text)
        self.assertIn("LONG1", text.split("## Longform", 1)[1])
        self.assertNotIn("LONG1", text.split("## Longform", 1)[0])


if __name__ == "__main__":
    unittest.main()
