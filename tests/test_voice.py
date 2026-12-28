import asyncio
import hashlib
import threading
import time

import pytest

from elen import kokoro_voice
from elen.tts import Speaker


class FakeVoice:
    def __init__(self, delay=0.0):
        self.made = []
        self.delay = delay
        self.threads = set()

    def load(self):
        pass

    def synthesize(self, text):
        time.sleep(self.delay)
        self.threads.add(threading.get_ident())
        self.made.append(text)
        return text.encode() + b"|"


@pytest.fixture
def speaker(monkeypatch, tmp_path):
    monkeypatch.setattr(kokoro_voice, "problem", lambda *a: "")
    out = tmp_path / "played"

    def make(voice, play=f"cat >> {out}"):
        sp = Speaker({"enabled": True, "engine": "kokoro", "max_chars": 1000, "play_command": ["sh", "-c", play]})
        sp.kokoro = voice
        return sp

    make.out = out
    return make


async def test_sentences_play_in_order_from_one_thread(speaker):
    voice = FakeVoice()
    sp = speaker(voice)
    await sp.say("One. Two! Three?")
    assert speaker.out.read_text() == "One.|Two!|Three?|"
    assert len(voice.threads) == 1


async def test_next_sentence_is_made_while_one_plays(speaker):
    voice = FakeVoice()
    sp = speaker(voice, "cat > /dev/null; sleep 0.5")
    sp.begin()
    sp.feed("One. Two. ")
    await asyncio.sleep(0.25)
    assert voice.made == ["One.", "Two."]
    await sp.stop()


async def test_stop_while_audio_is_made_then_speak_again(speaker):
    voice = FakeVoice(delay=0.2)
    sp = speaker(voice)
    sp.begin()
    sp.feed("Old one. Old two. Old three. ")
    await asyncio.sleep(0.05)
    await sp.stop()
    await sp.say("New.")
    assert speaker.out.read_text() == "New.|"
    assert "Old three." not in voice.made


async def test_a_bad_sentence_does_not_stop_speech(speaker):
    class Picky(FakeVoice):
        def synthesize(self, text):
            if "bad" in text:
                raise ValueError("no phonemes")
            return super().synthesize(text)

    sp = speaker(Picky())
    await sp.say("A bad one. A good one.")
    assert speaker.out.read_text() == "A good one.|"


async def test_missing_model_turns_speech_off_with_a_reason(make_core):
    core = await make_core([], tts={"enabled": True, "engine": "kokoro"})
    assert not core.speaker.enabled
    assert core.status()["speech"]  # says why
    await core.stop()


def test_download_checks_the_file(monkeypatch, tmp_path):
    good = hashlib.sha256(b"model").hexdigest()
    monkeypatch.setattr(kokoro_voice, "SHA256", {"a.bin": good, "b.bin": "0" * 64})
    monkeypatch.setattr(
        kokoro_voice.urllib.request, "urlretrieve", lambda url, path: path.write_bytes(b"model")
    )
    with pytest.raises(RuntimeError, match="checksum"):
        kokoro_voice.download(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["a.bin"]
