"""Tests for the optional voice layer (no real audio devices involved)."""

from __future__ import annotations

import sys
import threading

from features import voice


def test_tts_reuses_one_engine_on_a_worker_thread(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    class FakeEngine:
        def setProperty(self, name: str, value: object) -> None:  # noqa: N802 (vendor API)
            calls.append(("property", f"{name}={value}"))

        def say(self, text: str) -> None:
            calls.append(("say", text))

        def runAndWait(self) -> None:  # noqa: N802 (vendor API)
            calls.append(("run", threading.current_thread().name))

        def stop(self) -> None:
            calls.append(("stop", ""))

    class FakeModule:
        inits = 0

        @staticmethod
        def init() -> FakeEngine:
            FakeModule.inits += 1
            return FakeEngine()

    monkeypatch.setattr(voice, "_installed", lambda _name: True)
    monkeypatch.setitem(sys.modules, "pyttsx3", FakeModule)

    service = voice.TTSService()
    service.speak("hello")
    service.speak("again")

    assert FakeModule.inits == 1
    assert [text for action, text in calls if action == "say"] == ["hello", "again"]
    threads = {text for action, text in calls if action == "run"}
    assert threads == {"r-agi-tts"}
    assert threading.current_thread().name != "r-agi-tts"


def test_tts_surfaces_engine_errors(monkeypatch) -> None:
    class BrokenEngine:
        def setProperty(self, name: str, value: object) -> None:  # noqa: N802
            raise RuntimeError("no SAPI voice")

    class FakeModule:
        @staticmethod
        def init() -> BrokenEngine:
            return BrokenEngine()

    monkeypatch.setattr(voice, "_installed", lambda _name: True)
    monkeypatch.setitem(sys.modules, "pyttsx3", FakeModule)

    service = voice.TTSService()
    try:
        service.speak("hello")
    except voice.VoiceUnavailable as exc:
        assert "speech engine" in str(exc)
    else:  # pragma: no cover - the call must not succeed
        raise AssertionError("speak() should raise VoiceUnavailable")
