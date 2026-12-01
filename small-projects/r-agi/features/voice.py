"""Optional offline voice input and text-to-speech.

Both features are strictly local and strictly optional:

* TTS uses ``pyttsx3`` (Windows SAPI5 / eSpeak on Linux / NSSpeech on macOS).
* Speech-to-text uses ``vosk`` with a local model folder plus ``sounddevice``
  for the microphone. No audio leaves the machine and no cloud API is involved.

Missing packages or an unconfigured model raise :class:`VoiceUnavailable` with
instructions the interface shows as a toast.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

INSTALL_HINT_STT = (
    "Offline speech recognition needs two optional packages and a local model:\n"
    "1. python -m pip install vosk sounddevice\n"
    "2. Download a Vosk model (for example vosk-model-small-en-us-0.15), unzip it "
    "inside this project, and set the folder in Settings > Voice.\n"
    "No audio ever leaves this computer."
)

INSTALL_HINT_TTS = (
    "Text-to-speech needs the `pyttsx3` package. Install it with "
    "`python -m pip install pyttsx3` and restart R-AGI."
)


class VoiceUnavailable(RuntimeError):
    """Raised when an optional voice capability cannot run."""


@dataclass(frozen=True, slots=True)
class VoiceCapabilities:
    """What the current installation can actually do."""

    tts: bool
    stt: bool
    detail: str
    stt_detail: str


def _installed(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


class TTSService:
    """Blocking text-to-speech wrapper intended for worker threads."""

    def __init__(self) -> None:
        self._engine: Any = None
        self._lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        return _installed("pyttsx3")

    def speak(self, text: str, *, rate: int = 175, volume: float = 0.9) -> None:
        if not text.strip():
            return
        if not self.available():
            raise VoiceUnavailable(INSTALL_HINT_TTS)
        try:
            import pyttsx3
        except ImportError as exc:  # pragma: no cover - guarded above
            raise VoiceUnavailable(INSTALL_HINT_TTS) from exc

        try:
            engine = pyttsx3.init()
            engine.setProperty("rate", max(80, min(320, int(rate))))
            engine.setProperty("volume", max(0.0, min(1.0, volume)))
            with self._lock:
                self._engine = engine
            engine.say(text)
            engine.runAndWait()
        except Exception as exc:  # noqa: BLE001 - SAPI failures are platform-specific
            logger.info("Text-to-speech failed: %s", exc)
            raise VoiceUnavailable(
                "The system speech engine didn't accept that request. "
                "Check that a Windows SAPI voice is installed."
            ) from exc
        finally:
            with self._lock:
                self._engine = None

    def stop(self) -> None:
        with self._lock:
            engine = self._engine
        if engine is None:
            return
        try:
            engine.stop()
        except Exception:  # noqa: BLE001 - stopping is best effort
            logger.debug("Could not stop the speech engine", exc_info=True)


class SpeechRecognizer:
    """Offline microphone transcription through Vosk."""

    _models: dict[str, Any] = {}
    _model_lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        return _installed("vosk") and _installed("sounddevice")

    @staticmethod
    def model_configured(model_path: str) -> bool:
        if not model_path:
            return False
        candidate = Path(model_path).expanduser()
        return candidate.is_dir() and (candidate / "conf").exists()

    def status(self, model_path: str) -> str:
        if not _installed("vosk") or not _installed("sounddevice"):
            return "Add-ons not installed"
        if not self.model_configured(model_path):
            return "Model not selected"
        return "Ready"

    def listen(
        self,
        *,
        model_path: str,
        duration: float = 6.0,
        stop_event: threading.Event | None = None,
    ) -> str:
        if not _installed("vosk") or not _installed("sounddevice"):
            raise VoiceUnavailable(INSTALL_HINT_STT)
        if not self.model_configured(model_path):
            raise VoiceUnavailable(
                "No Vosk model is configured. Download a model, unzip it inside "
                "the project, then choose the folder in Settings > Voice.\n\n"
                + INSTALL_HINT_STT
            )

        try:
            import sounddevice as sd
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except ImportError as exc:  # pragma: no cover - guarded above
            raise VoiceUnavailable(INSTALL_HINT_STT) from exc

        SetLogLevel(-1)
        try:
            model = self._load_model(Model, model_path)
        except Exception as exc:  # noqa: BLE001 - model loading is vendor-specific
            logger.exception("Could not load the Vosk model")
            raise VoiceUnavailable(
                "That Vosk model folder couldn't be loaded. Make sure it is an "
                "unzipped model directory (it should contain a `conf` folder)."
            ) from exc

        audio_queue: queue.Queue[bytes] = queue.Queue()

        def callback(indata: bytes, frames: int, time_info: Any, status: Any) -> None:  # noqa: ARG001
            if status:
                logger.debug("Microphone status: %s", status)
            audio_queue.put(bytes(indata))

        recognizer = KaldiRecognizer(model, 16_000)
        collected: list[str] = []
        started = time.monotonic()

        try:
            with sd.RawInputStream(
                samplerate=16_000,
                blocksize=8_000,
                dtype="int16",
                channels=1,
                callback=callback,
            ):
                while time.monotonic() - started < max(1.0, duration):
                    if stop_event is not None and stop_event.is_set():
                        break
                    try:
                        chunk = audio_queue.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if recognizer.AcceptWaveform(chunk):
                        partial = json.loads(recognizer.Result()).get("text", "").strip()
                        if partial:
                            collected.append(partial)
                        if collected:
                            break
        except Exception as exc:  # noqa: BLE001 - audio device errors vary
            logger.info("Microphone capture failed: %s", exc)
            raise VoiceUnavailable(
                "I couldn't open the microphone. Check Windows microphone "
                "permissions for Python, then try again."
            ) from exc

        final = json.loads(recognizer.FinalResult()).get("text", "").strip()
        if final:
            collected.append(final)
        text = " ".join(collected).strip()
        if not text:
            raise VoiceUnavailable(
                "I didn't catch any speech. Try again, slightly closer to the microphone."
            )
        return text

    @classmethod
    def _load_model(cls, model_class: Any, model_path: str) -> Any:
        resolved = str(Path(model_path).expanduser().resolve())
        with cls._model_lock:
            cached = cls._models.get(resolved)
            if cached is not None:
                return cached
            logger.info("Loading Vosk model from %s", resolved)
            model = model_class(resolved)
            cls._models[resolved] = model
            return model

    @classmethod
    def clear_models(cls) -> None:
        with cls._model_lock:
            cls._models.clear()


class VoiceService:
    """Facade shared by the interface and diagnostics."""

    def __init__(self) -> None:
        self.tts = TTSService()
        self.stt = SpeechRecognizer()

    def capabilities(self, *, model_path: str = "") -> VoiceCapabilities:
        tts = self.tts.available()
        stt = self.stt.available()
        if tts and stt:
            detail = "Offline text-to-speech and microphone ready"
        elif tts:
            detail = "Text-to-speech available; speech input needs optional packages"
        elif stt:
            detail = "Speech input available; text-to-speech needs pyttsx3"
        else:
            detail = "Voice add-ons are not installed (optional)"
        return VoiceCapabilities(
            tts=tts,
            stt=stt,
            detail=detail,
            stt_detail=self.stt.status(model_path),
        )


__all__ = [
    "VoiceService",
    "VoiceCapabilities",
    "VoiceUnavailable",
    "TTSService",
    "SpeechRecognizer",
    "INSTALL_HINT_STT",
    "INSTALL_HINT_TTS",
]
