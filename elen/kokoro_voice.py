"""Kokoro: a natural voice that runs on this computer, without a GPU or the cloud.

Kokoro-82M (Apache 2.0) through kokoro-onnx. `elen setup-voice` gets the model.
"""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import urllib.request
from pathlib import Path
from typing import Any

BASE_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL, VOICES = "kokoro-v1.0.onnx", "voices-v1.0.bin"
SHA256 = {
    MODEL: "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    VOICES: "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}
SAMPLE_RATE = 24000
PAUSE_SECONDS = 0.2  # after each sentence
# The first letter of a voice name is its language.
LANGUAGES = {"a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi", "i": "it", "p": "pt-br"}
PLAYERS = (
    ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(SAMPLE_RATE), "-c", "1", "-"],
    ["paplay", "--raw", "--format=s16le", f"--rate={SAMPLE_RATE}", "--channels=1"],
)


def player_command() -> list[str] | None:
    return next((p for p in PLAYERS if shutil.which(p[0])), None)


def problem(folder: Path, play_command: list[str] | None = None) -> str:
    """Why the voice cannot be used, or an empty string."""
    if importlib.util.find_spec("kokoro_onnx") is None:
        return "the kokoro-onnx package is not installed (run ./install.sh again)"
    if not all((folder / name).exists() for name in SHA256):
        return "the voice model is missing (run: elen setup-voice)"
    if not play_command and player_command() is None:
        return "no audio player found (install alsa-utils)"
    return ""


class KokoroVoice:
    """Loads at first use (about 1 s, 600 MB of memory). Call it from one worker thread."""

    def __init__(self, cfg: dict[str, Any], folder: Path):
        self.voice = cfg.get("voice") or "af_heart"
        self.speed = float(cfg.get("speed") or 1.0)
        self.lang = cfg.get("lang") or LANGUAGES.get(self.voice[0], "en-us")
        self.folder = folder
        self._kokoro: Any = None

    def load(self) -> None:
        if self._kokoro is None:
            from kokoro_onnx import Kokoro

            self._kokoro = Kokoro(str(self.folder / MODEL), str(self.folder / VOICES))

    def synthesize(self, text: str) -> bytes:
        """Text to raw audio: 16 bit, mono, SAMPLE_RATE."""
        import numpy as np

        self.load()
        audio, rate = self._kokoro.create(text, voice=self.voice, speed=self.speed, lang=self.lang)
        pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
        return pcm + bytes(2 * int(rate * PAUSE_SECONDS))


def download(folder: Path) -> None:
    """Get the model files (350 MB) and check them."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in SHA256.items():
        target = folder / name
        if target.exists():
            continue
        print(f"Downloading {name} …")
        part = target.with_suffix(".part")
        urllib.request.urlretrieve(BASE_URL + name, part)
        with open(part, "rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        if digest != expected:
            part.unlink()
            raise RuntimeError(f"{name}: wrong checksum. The file was deleted; try again.")
        part.replace(target)
