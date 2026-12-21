"""Tests fuer den zentralen Pruefstatus der Gemini-Videopruefung (Punkt 1).

Deckt Timeout, API-Fehler, ungueltige und leere Antworten, erfolgreichen Durchlauf und
Ablehnung durch Gemini ab. Kein Netzwerk, kein echtes Video, keine echten Gemini-Aufrufe:
ffmpeg/ffprobe und das gemini-Modul sind Attrappen.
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
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import pruefstatus  # noqa: E402

REVIEW = os.path.join(SCRIPTS, "review_clips.py")


def _gueltige_antwort(**extra):
    antwort = {
        "keep": True, "score": 9, "kind": "action", "spiel": "Fortnite", "event": "",
        "situations_tag": "Action", "title": "demo: Test", "hook_text": "Und dann passiert es",
        "peak_start": 10.0, "start": 2.0, "end": 18.0, "start_langweilig": False,
        "braucht_ueberlaenge": False, "schnitte": [],
        "hook": 8, "verstaendlich": 8, "pointe": 8, "emotion": 8, "reason": "Test",
    }
    antwort.update(extra)
    return antwort


class ZentralePruefungTests(unittest.TestCase):
    def _frage(self, antworten, **kw):
        """Ruft frage_mit_wiederholung mit einer Antwortfolge (Ausnahme oder Wert) auf."""
        aufrufe, geschlafen, logs = [], [], []
        folge = list(antworten)

        def ask(parts, schema, **kwargs):
            aufrufe.append((parts, schema, kwargs))
            wert = folge[min(len(aufrufe) - 1, len(folge) - 1)]
            if isinstance(wert, BaseException):
                raise wert
            return wert

        ans, fehler = pruefstatus.frage_mit_wiederholung(
            ask, [{"text": "x"}], {"type": "OBJECT"}, versuche=kw.get("versuche", 3),
            backoff=kw.get("backoff", 2.0), schlaf=geschlafen.append, log=logs.append,
        )
        return ans, fehler, aufrufe, geschlafen, logs

    def test_timeout_wiederholt_mit_backoff_und_bleibt_nicht_geprueft(self):
        ans, fehler, aufrufe, geschlafen, logs = self._frage(
            [TimeoutError("zeitueberschreitung")] * 3)
        self.assertIsNone(ans)
        self.assertIn("TimeoutError", fehler)
        self.assertEqual(len(aufrufe), 3)
        self.assertEqual(geschlafen, [2.0, 4.0])
        self.assertTrue(any("Versuch 1/3 fehlgeschlagen" in z for z in logs))
        status = pruefstatus.NICHT_GEPRUEFT
        self.assertFalse(pruefstatus.darf_veroeffentlicht_werden(status))

    def test_api_fehler_wird_begrenzt_wiederholt(self):
        ans, fehler, aufrufe, geschlafen, _logs = self._frage(
            [SystemExit("Gemini-Aufruf fehlgeschlagen: HTTP 503")] * 3)
        self.assertIsNone(ans)
        self.assertIn("HTTP 503", fehler)
        self.assertEqual(len(aufrufe), 3)
        self.assertEqual(geschlafen, [2.0, 4.0])

    def test_ungueltige_antwort_wird_wiederholt(self):
        for ungueltig in ({"keep": True}, {"keep": "ja", "score": 9, "start": 1, "end": 5},
                          {"keep": True, "score": "x", "start": 1, "end": 5},
                          {"keep": True, "score": 9, "start": 1, "end": 5}):
            with self.subTest(antwort=ungueltig):
                ans, fehler, aufrufe, geschlafen, _ = self._frage([ungueltig] * 3)
                self.assertIsNone(ans)
                self.assertIn("ungueltige", fehler)
                self.assertEqual(len(aufrufe), 3)
                self.assertEqual(geschlafen, [2.0, 4.0])

    def test_leere_antwort_wird_wiederholt(self):
        for leer in ({}, None, "", []):
            with self.subTest(antwort=leer):
                ans, fehler, aufrufe, geschlafen, _ = self._frage([leer] * 3)
                self.assertIsNone(ans)
                self.assertIn("leere", fehler)
                self.assertEqual(len(aufrufe), 3)
                self.assertEqual(geschlafen, [2.0, 4.0])

    def test_erfolgreicher_durchlauf_nach_kurzem_fehler(self):
        ans, fehler, aufrufe, geschlafen, logs = self._frage(
            [TimeoutError("einmal"), _gueltige_antwort()])
        self.assertIsNotNone(ans)
        self.assertEqual(fehler, "")
        self.assertEqual(len(aufrufe), 2)
        self.assertEqual(geschlafen, [2.0])
        self.assertEqual(aufrufe[0][2].get("attempts"), 1)
        self.assertTrue(any("Versuch 2/3 erfolgreich" in z for z in logs))
        status = pruefstatus.status_aus_keep(True)
        self.assertEqual(status, pruefstatus.BESTANDEN)
        self.assertTrue(pruefstatus.darf_veroeffentlicht_werden(status))

    def test_ablehnung_durch_gemini_ist_abgelehnt(self):
        for antwort in (_gueltige_antwort(keep=False), _gueltige_antwort(score=3)):
            with self.subTest(antwort=antwort):
                ans, fehler, aufrufe, geschlafen, _ = self._frage([antwort])
                self.assertIsNotNone(ans)
                self.assertEqual(fehler, "")
                self.assertEqual(len(aufrufe), 1)
                self.assertEqual(geschlafen, [])
                keep = bool(ans["keep"]) and ans["score"] >= 7
                status = pruefstatus.status_aus_keep(keep)
                self.assertEqual(status, pruefstatus.ABGELEHNT)
                self.assertFalse(pruefstatus.darf_veroeffentlicht_werden(status))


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


class ReviewClipsEndeZuEndeTests(unittest.TestCase):
    def _lauf(self, ask_fn, datei="clip.mp4"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        bin_dir = _fake_tools(tmp.name)
        raw = os.path.join(tmp.name, "raw.mp4")
        with open(raw, "wb") as f:
            f.write(b"video")
        latest = os.path.join(tmp.name, "latest.json")
        with open(latest, "w", encoding="utf-8") as f:
            json.dump({
                "language": "de",
                "transcript": [
                    {"start": 2.0, "end": 5.0, "text": "Hallo zusammen"},
                    {"start": 9.0, "end": 12.0, "text": "Und dann passiert es"},
                    {"start": 12.0, "end": 17.0, "text": "Alle lachen"},
                ],
                "words": [],
            }, f)
        review = os.path.join(tmp.name, "review.json")
        out_mp4 = os.path.join(tmp.name, "trimmed.mp4")

        fake = types.ModuleType("gemini")
        fake.calls = []

        def ask(parts, schema, **kwargs):
            fake.calls.append((parts, schema, kwargs))
            wert = ask_fn(len(fake.calls))
            if isinstance(wert, BaseException):
                raise wert
            return wert

        fake.ask = ask
        fake.video_part = lambda pfad: {"video": pfad}
        alt = sys.modules.get("gemini")
        sys.modules["gemini"] = fake
        geschlafen = []
        env = dict(os.environ)
        env.update({
            "PATH": bin_dir + os.pathsep + env.get("PATH", ""),
            "SEG_START_SEC": "0", "CLIP_START_SEC": "2", "CLIP_END_SEC": "18",
            "CLIP_TITLE": "demo: Test", "CLIP_KIND": "action", "SCHNITT": "0",
            "CLIP_STREAMER": "", "TWITCH_CLIENT_ID": "", "TWITCH_CLIENT_SECRET": "",
            "VOD_ID": "", "VOD_URL": "", "GEMINI_API_KEY": "test-key",
        })
        alter_argv = sys.argv
        ausgabe = io.StringIO()
        try:
            with mock.patch.dict(os.environ, env, clear=False), \
                    mock.patch.object(pruefstatus.time, "sleep", side_effect=geschlafen.append), \
                    redirect_stdout(ausgabe):
                sys.argv = [REVIEW, raw, latest, review, out_mp4]
                import runpy
                runpy.run_path(REVIEW, run_name="__main__")
        finally:
            sys.argv = alter_argv
            if alt is None:
                sys.modules.pop("gemini", None)
            else:
                sys.modules["gemini"] = alt
        with open(review, encoding="utf-8") as f:
            daten = json.load(f)
        return daten, out_mp4, fake, geschlafen, ausgabe.getvalue()

    def test_erfolgreicher_durchlauf_bestanden(self):
        daten, mp4, fake, geschlafen, log = self._lauf(
            lambda n: _gueltige_antwort(hook_art="Frage"))
        self.assertTrue(daten["keep"])
        self.assertTrue(daten["geprueft"])
        self.assertEqual(daten["pruefstatus"], "BESTANDEN")
        self.assertEqual(daten["hook_art"], "Frage")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(geschlafen, [])
        self.assertTrue(os.path.exists(mp4))
        self.assertIn("PRUEFSTATUS BESTANDEN", log)
        # Prompt fragt intern nach dem Interessantesten, dem Unbekannten und der spaeteren Aufloesung
        # und verlangt einen Hook ohne Spoiler sowie hook_art im Schema.
        prompt = fake.calls[0][0][0]["text"]
        schema = fake.calls[0][1]
        self.assertIn("Was ist das Interessanteste an der Situation?", prompt)
        self.assertIn("Was weiss der Zuschauer am Anfang noch nicht?", prompt)
        self.assertIn("Was soll erst spaeter aufgeloest werden?", prompt)
        self.assertIn("darf die Pointe bzw. den Ausgang nicht verraten", prompt)
        for art in ("Frage", "Behauptung", "Cliffhanger", "Beschreibung"):
            self.assertIn(art, prompt)
        self.assertIn("hook_art", schema["properties"])
        self.assertIn("hook_art", schema["required"])

    def test_hook_art_wird_normalisiert_und_fehlt_bei_nicht_geprueft(self):
        for roh, erwartet in (("frage", "Frage"), ("CLIFFHANGER", "Cliffhanger"),
                              ("Behauptung", "Behauptung"), ("irgendwas", "Beschreibung"),
                              ("", "Beschreibung")):
            with self.subTest(roh=roh):
                daten, _mp4, _fake, _geschlafen, _log = self._lauf(
                    lambda n, r=roh: _gueltige_antwort(hook_art=r))
                self.assertEqual(daten["hook_art"], erwartet)
        daten, _mp4, _fake, _geschlafen, _log = self._lauf(
            lambda n: TimeoutError("timeout"))
        self.assertEqual(daten["hook_art"], "")
        self.assertEqual(daten["hook_text"], "")

    def test_ablehnung_durch_gemini_ist_abgelehnt_und_kein_video(self):
        daten, mp4, fake, geschlafen, log = self._lauf(
            lambda n: _gueltige_antwort(keep=False))
        self.assertFalse(daten["keep"])
        self.assertTrue(daten["geprueft"])
        self.assertEqual(daten["pruefstatus"], "ABGELEHNT")
        self.assertEqual(len(fake.calls), 1)
        self.assertFalse(os.path.exists(mp4))
        self.assertIn("PRUEFSTATUS ABGELEHNT", log)

    def test_timeout_setzt_nicht_geprueft_und_veroeffentlicht_nicht(self):
        daten, mp4, fake, geschlafen, log = self._lauf(lambda n: TimeoutError("timeout"))
        self.assertFalse(daten["keep"])
        self.assertFalse(daten["geprueft"])
        self.assertEqual(daten["pruefstatus"], "NICHT_GEPRUEFT")
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(geschlafen, [2.0, 4.0])
        self.assertFalse(os.path.exists(mp4))
        # Zeiten und Titel der ersten Auswahl bleiben als Metadaten stehen.
        self.assertEqual(daten["title"], "demo: Test")
        self.assertEqual(daten["score"], 0.0)
        self.assertEqual((daten["start_rel"], daten["end_rel"]), (2.0, 18.0))
        self.assertIn("PRUEFSTATUS NICHT_GEPRUEFT", log)
        self.assertIn("NICHT veroeffentlicht", log)

    def test_api_fehler_setzt_nicht_geprueft(self):
        daten, mp4, fake, geschlafen, log = self._lauf(
            lambda n: SystemExit("Gemini-Aufruf fehlgeschlagen: HTTP 503"))
        self.assertFalse(daten["keep"])
        self.assertEqual(daten["pruefstatus"], "NICHT_GEPRUEFT")
        self.assertEqual(len(fake.calls), 3)
        self.assertFalse(os.path.exists(mp4))
        self.assertIn("PRUEFSTATUS NICHT_GEPRUEFT", log)

    def test_ungueltige_und_leere_antwort_setzen_nicht_geprueft(self):
        for antwort in ({}, {"keep": True}):
            with self.subTest(antwort=antwort):
                daten, mp4, fake, geschlafen, log = self._lauf(lambda n, a=antwort: a)
                self.assertFalse(daten["keep"])
                self.assertEqual(daten["pruefstatus"], "NICHT_GEPRUEFT")
                self.assertEqual(len(fake.calls), 3)
                self.assertEqual(geschlafen, [2.0, 4.0])
                self.assertFalse(os.path.exists(mp4))
                self.assertIn("PRUEFSTATUS NICHT_GEPRUEFT", log)


if __name__ == "__main__":
    unittest.main()
