"""Tests fuer die optionale Kandidaten-Transkription mit grossem Whisper-Modell (Punkt 5).

Kein echtes Whisper-Modell: faster_whisper ist eine Attrappe, die Modellname und Aufrufe
protokolliert. Audio ist eine kleine erzeugte Stille-WAV-Datei (16 kHz, mono, 16 Bit).
"""
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
ANALYZE = os.path.join(SCRIPTS, "analyze.py")


def _wav(pfad, sekunden=17, rate=16000):
    with wave.open(pfad, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * int(sekunden * rate))


def _fake_whisper_lib(wurzel, log_pfad):
    lib = os.path.join(wurzel, "lib")
    os.makedirs(lib, exist_ok=True)
    inhalt = f"""
import json
LOG = {log_pfad!r}
class _W:
    def __init__(self, word, start, end):
        self.word, self.start, self.end = word, start, end
class _S:
    def __init__(self, words):
        self.words = words
        self.text = " ".join(w.word for w in words)
        self.start = 0.1
        self.end = 0.9
class _Info:
    language = "de"
class WhisperModel:
    def __init__(self, name, **kw):
        self.name = name
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({{"modell": name}}) + "\\n")
    def transcribe(self, samples, **kw):
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({{"samples": len(samples), "language": kw.get("language"),
                                  "words": True}}) + "\\n")
        return [_S([_W("Neu", 0.1, 0.4), _W("Text", 0.5, 0.9)])], _Info()
"""
    with open(os.path.join(lib, "faster_whisper.py"), "w", encoding="utf-8") as f:
        f.write(inhalt)
    return lib


class KandidatenWhisperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.wav_pfad = os.path.join(self.dir, "audio.wav")
        _wav(self.wav_pfad)
        self.latest_pfad = os.path.join(self.dir, "latest.json")
        self.clips_pfad = os.path.join(self.dir, "clips.json")
        self.log_pfad = os.path.join(self.dir, "whisper.log")
        self.latest = {
            "language": "de", "offset_sec": 100, "duration_sec": 17,
            "transcript": [
                {"start": 101, "end": 103, "text": "Vorher bleibt"},
                {"start": 105, "end": 108, "text": "Alt im ersten Fenster"},
                {"start": 112, "end": 114, "text": "Alt im zweiten Fenster"},
                {"start": 116, "end": 116.5, "text": "Danach bleibt"},
            ],
            "words": [
                {"word": "Vorher", "start": 101, "end": 101.5},
                {"word": "Alt1", "start": 105, "end": 105.5},
                {"word": "Alt2", "start": 112, "end": 112.5},
                {"word": "Danach", "start": 116, "end": 116.5},
            ],
            "loud_moments": [],
        }
        with open(self.latest_pfad, "w", encoding="utf-8") as f:
            json.dump(self.latest, f)
        with open(self.clips_pfad, "w", encoding="utf-8") as f:
            json.dump({"clips": [
                {"name": "1_a", "seg_start_sec": 104, "seg_end_sec": 110},
                {"name": "2_b", "seg_start_sec": 111, "seg_end_sec": 115},
            ]}, f)
        self.lib = _fake_whisper_lib(self.dir, self.log_pfad)

    def _lauf(self, env_extra):
        env = dict(os.environ)
        env.pop("WHISPER_KANDIDATEN_MODEL", None)
        env.pop("STREAMER", None)
        env["PYTHONPATH"] = self.lib + os.pathsep + env.get("PYTHONPATH", "")
        env.update(env_extra)
        return subprocess.run(
            [sys.executable, ANALYZE, "--kandidaten", self.wav_pfad,
             self.latest_pfad, self.clips_pfad],
            capture_output=True, text=True, env=env, cwd=self.dir, timeout=60,
        )

    def test_standard_ist_aus_und_aendert_nichts(self):
        r = self._lauf({})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("aus", r.stdout)
        self.assertFalse(os.path.exists(self.log_pfad))
        with open(self.latest_pfad, encoding="utf-8") as f:
            d = json.load(f)
        self.assertEqual(d, self.latest)
        self.assertNotIn("kandidaten_transkript", d)

    def test_nur_kandidaten_fenster_mit_grossem_modell(self):
        r = self._lauf({"WHISPER_KANDIDATEN_MODEL": "large-v3-turbo-test"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Kandidaten-Transkription", r.stdout)
        self.assertIn("Kandidat 1/2", r.stdout)
        self.assertIn("Kandidat 2/2", r.stdout)
        with open(self.log_pfad, encoding="utf-8") as f:
            ereignisse = [json.loads(z) for z in f if z.strip()]
        modelle = [e["modell"] for e in ereignisse if "modell" in e]
        self.assertEqual(modelle, ["large-v3-turbo-test"])
        aufrufe = [e for e in ereignisse if "samples" in e]
        self.assertEqual(len(aufrufe), 2)  # nur die zwei Kandidaten-Fenster, nicht das ganze VOD
        self.assertEqual(aufrufe[0]["language"], "de")
        self.assertTrue(aufrufe[0]["words"])
        # Fenster 1: 104..110 s = 4..10 s in audio.wav -> 6 s * 16000 Samples
        self.assertEqual(aufrufe[0]["samples"], 6 * 16000)
        # Fenster 2: 111..115 s = 11..15 s in audio.wav -> 4 s * 16000 Samples
        self.assertEqual(aufrufe[1]["samples"], 4 * 16000)

        with open(self.latest_pfad, encoding="utf-8") as f:
            d = json.load(f)
        texte = {x["text"]: x for x in d["transcript"]}
        self.assertIn("Vorher bleibt", texte)
        self.assertIn("Danach bleibt", texte)
        self.assertNotIn("Alt im ersten Fenster", texte)
        self.assertNotIn("Alt im zweiten Fenster", texte)
        # Neue Woerter aus Fenster 1 und 2 liegen auf der VOD-Zeitachse (Offset 100).
        starts = sorted(round(x["start"], 2) for x in d["words"] if x["word"] == "Neu")
        self.assertEqual(starts, [104.1, 111.1])
        self.assertEqual([x for x in d["words"] if x["word"] == "Danach"][0]["start"], 116)
        self.assertNotIn("Alt1", [x["word"] for x in d["words"]])
        self.assertNotIn("Alt2", [x["word"] for x in d["words"]])
        self.assertEqual(d["kandidaten_transkript"]["modell"], "large-v3-turbo-test")
        self.assertEqual(d["kandidaten_transkript"]["fenster"], 2)
        self.assertEqual(d["kandidaten_transkript"]["audio_s"], 10.0)

    def test_ueberlappende_fenster_werden_zusammengefasst(self):
        with open(self.clips_pfad, "w", encoding="utf-8") as f:
            json.dump({"clips": [
                {"name": "1_a", "seg_start_sec": 104, "seg_end_sec": 110},
                {"name": "2_b", "seg_start_sec": 109, "seg_end_sec": 114},
            ]}, f)
        r = self._lauf({"WHISPER_KANDIDATEN_MODEL": "gross"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.log_pfad, encoding="utf-8") as f:
            aufrufe = [json.loads(z) for z in f if z.strip() and "samples" in z]
        self.assertEqual(len(aufrufe), 1)
        self.assertEqual(aufrufe[0]["samples"], 10 * 16000)


if __name__ == "__main__":
    unittest.main()
