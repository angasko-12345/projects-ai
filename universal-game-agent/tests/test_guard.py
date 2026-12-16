"""Tests for the pre-attach safety gate (fake user32/kernel32, no Win32)."""

import tests._bootstrap  # noqa: F401

import ctypes
import io
import unittest

from interface.guard import (
    KERNEL_ANTI_CHEAT,
    AntiCheatRefusal,
    AttachRefusedError,
    LiveMultiplayerRefusal,
    classify_attach,
    guard_attach,
    process_image_name,
)


class FakeUser32:
    """GetWindowThreadProcessId that writes a scripted pid via byref."""

    def __init__(self, pid=4321, exc=None):
        self._pid = pid
        self._exc = exc
        self.calls = []

    def GetWindowThreadProcessId(self, hwnd, pid_ptr):
        self.calls.append(hwnd)
        if self._exc is not None:
            raise self._exc
        target = ctypes.cast(pid_ptr, ctypes.POINTER(ctypes.c_ulong)).contents
        target.value = self._pid
        return 1


class FakeKernel32:
    """Scripted OpenProcess / QueryFullProcessImageNameW / CloseHandle."""

    def __init__(self, image_path=r"C:\Games\RobloxPlayerBeta.exe", handle=777, query_ok=True):
        self._image_path = image_path
        self._handle = handle
        self._query_ok = query_ok
        self.open_calls = []
        self.query_calls = []
        self.closed = []

    def OpenProcess(self, access, inherit, pid):
        self.open_calls.append((access, inherit, pid))
        return self._handle

    def QueryFullProcessImageNameW(self, handle, flags, buffer, size_ptr):
        self.query_calls.append((handle, flags))
        if not self._query_ok:
            return 0
        buffer.value = self._image_path
        target = ctypes.cast(size_ptr, ctypes.POINTER(ctypes.c_ulong)).contents
        target.value = len(self._image_path)
        return 1

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


class TestClassifyAttach(unittest.TestCase):
    def test_every_kernel_name_in_title_refuses(self):
        for name in KERNEL_ANTI_CHEAT:
            with self.subTest(name=name):
                verdict = classify_attach(f"Now Playing {name} Deluxe")
                self.assertFalse(verdict.allowed)
                self.assertFalse(verdict.requires_confirmation)
                self.assertEqual(verdict.reason, "kernel anti-cheat target")

    def test_every_kernel_name_in_process_name_refuses(self):
        for name in KERNEL_ANTI_CHEAT:
            with self.subTest(name=name):
                verdict = classify_attach("Friendly Window", f"{name}.exe")
                self.assertFalse(verdict.allowed)
                self.assertFalse(verdict.requires_confirmation)
                self.assertEqual(verdict.reason, "kernel anti-cheat target")

    def test_kernel_match_is_case_insensitive(self):
        verdict = classify_attach("VALORANT")
        self.assertFalse(verdict.allowed)

    def test_roblox_player_title_requires_confirmation(self):
        verdict = classify_attach("Roblox Player")
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.requires_confirmation)
        self.assertEqual(verdict.reason, "live multiplayer client")

    def test_robloxplayerbeta_process_requires_confirmation(self):
        verdict = classify_attach("Some Game", "RobloxPlayerBeta.exe")
        self.assertTrue(verdict.allowed)
        self.assertTrue(verdict.requires_confirmation)
        self.assertEqual(verdict.reason, "live multiplayer client")

    def test_roblox_studio_title_allowed_silently(self):
        verdict = classify_attach("Roblox Studio")
        self.assertTrue(verdict.allowed)
        self.assertFalse(verdict.requires_confirmation)
        self.assertEqual(verdict.reason, "")

    def test_robloxstudiobeta_process_allowed_silently(self):
        verdict = classify_attach("Editor", "RobloxStudioBeta.exe")
        self.assertTrue(verdict.allowed)
        self.assertFalse(verdict.requires_confirmation)
        self.assertEqual(verdict.reason, "")

    def test_unknown_title_allowed(self):
        verdict = classify_attach("My Indie Game", "indie.exe")
        self.assertTrue(verdict.allowed)
        self.assertFalse(verdict.requires_confirmation)
        self.assertEqual(verdict.reason, "")
        self.assertEqual(verdict.title, "My Indie Game")
        self.assertEqual(verdict.process_name, "indie.exe")


class TestProcessImageName(unittest.TestCase):
    def test_success_returns_lowercase_basename_and_closes_handle(self):
        kernel = FakeKernel32(image_path=r"C:\Games\RobloxPlayerBeta.exe")
        result = process_image_name(4242, user32=FakeUser32(), kernel32=kernel)
        self.assertEqual(result, "robloxplayerbeta.exe")
        self.assertEqual(kernel.open_calls, [(0x1000, False, 4321)])
        self.assertEqual(kernel.closed, [777])

    def test_open_process_zero_returns_none(self):
        kernel = FakeKernel32(handle=0)
        result = process_image_name(4242, user32=FakeUser32(), kernel32=kernel)
        self.assertIsNone(result)
        self.assertEqual(kernel.closed, [])

    def test_query_failure_returns_none_and_closes_handle(self):
        kernel = FakeKernel32(query_ok=False)
        result = process_image_name(4242, user32=FakeUser32(), kernel32=kernel)
        self.assertIsNone(result)
        self.assertEqual(kernel.closed, [777])

    def test_nonpositive_hwnd_returns_none_without_calls(self):
        user = FakeUser32()
        kernel = FakeKernel32()
        for hwnd in (0, -5, None):
            with self.subTest(hwnd=hwnd):
                self.assertIsNone(process_image_name(hwnd, user32=user, kernel32=kernel))
        self.assertEqual(user.calls, [])
        self.assertEqual(kernel.open_calls, [])

    def test_lookup_exception_returns_none(self):
        user = FakeUser32(exc=OSError("no such window"))
        kernel = FakeKernel32()
        self.assertIsNone(process_image_name(4242, user32=user, kernel32=kernel))
        self.assertEqual(kernel.open_calls, [])


class TestGuardAttachRefusal(unittest.TestCase):
    def test_refusal_hierarchy(self):
        self.assertTrue(issubclass(AntiCheatRefusal, AttachRefusedError))
        self.assertTrue(issubclass(LiveMultiplayerRefusal, AttachRefusedError))

    def test_every_kernel_name_in_title_raises(self):
        for name in KERNEL_ANTI_CHEAT:
            with self.subTest(name=name):
                with self.assertRaises(AntiCheatRefusal) as caught:
                    guard_attach(f"Now Playing {name}")
                message = str(caught.exception)
                self.assertIn(name.lower(), message.lower())
                self.assertIn("zero-bypass", message)

    def test_every_kernel_name_in_process_name_raises(self):
        for name in KERNEL_ANTI_CHEAT:
            with self.subTest(name=name):
                with self.assertRaises(AntiCheatRefusal):
                    guard_attach("Friendly Window", process_name=f"{name}.exe")

    def test_kernel_process_resolved_from_hwnd_raises(self):
        kernel = FakeKernel32(image_path=r"C:\Games\VALORANT-Win64-Shipping.exe")
        with self.assertRaises(AntiCheatRefusal) as caught:
            guard_attach("Shooter", hwnd=99, user32=FakeUser32(), kernel32=kernel)
        self.assertIn("valorant", str(caught.exception).lower())
        self.assertEqual(kernel.closed, [777])


class TestGuardAttachLiveMultiplayer(unittest.TestCase):
    def test_allow_live_skips_prompting(self):
        stream = io.StringIO()
        prompts = []

        def confirm(prompt=""):
            prompts.append(prompt)
            return "n"

        verdict = guard_attach(
            "Roblox Player", allow_live=True, confirm=confirm, stream=stream, isatty=True
        )
        self.assertTrue(verdict.requires_confirmation)
        self.assertEqual(prompts, [])
        self.assertEqual(stream.getvalue(), "")

    def test_tty_confirm_y_returns_verdict(self):
        stream = io.StringIO()
        prompts = []

        def confirm(prompt=""):
            prompts.append(prompt)
            return "y"

        verdict = guard_attach("Roblox Player", confirm=confirm, stream=stream, isatty=True)
        self.assertTrue(verdict.allowed)
        self.assertEqual(len(prompts), 1)
        warning = stream.getvalue()
        self.assertIn("Roblox Player", warning)
        self.assertIn("live multiplayer", warning)
        self.assertEqual(warning.count("\n"), 1)

    def test_tty_confirm_yes_uppercase_returns_verdict(self):
        verdict = guard_attach(
            "Roblox Player",
            confirm=lambda prompt="": "YES",
            stream=io.StringIO(),
            isatty=lambda: True,
        )
        self.assertTrue(verdict.allowed)

    def test_tty_confirm_zero_arg_callable(self):
        verdict = guard_attach(
            "Roblox Player",
            confirm=lambda: "y",
            stream=io.StringIO(),
            isatty=True,
        )
        self.assertTrue(verdict.allowed)

    def test_tty_confirm_n_raises(self):
        stream = io.StringIO()
        with self.assertRaises(LiveMultiplayerRefusal):
            guard_attach(
                "Roblox Player",
                confirm=lambda prompt="": "n",
                stream=stream,
                isatty=True,
            )
        self.assertIn("live multiplayer", stream.getvalue())

    def test_tty_confirm_empty_raises(self):
        with self.assertRaises(LiveMultiplayerRefusal):
            guard_attach(
                "Roblox Player",
                confirm=lambda prompt="": "",
                stream=io.StringIO(),
                isatty=True,
            )

    def test_tty_confirm_eof_raises(self):
        def confirm(prompt=""):
            raise EOFError

        with self.assertRaises(LiveMultiplayerRefusal):
            guard_attach("Roblox Player", confirm=confirm, stream=io.StringIO(), isatty=True)

    def test_non_tty_raises_with_allow_live_hint(self):
        stream = io.StringIO()
        prompts = []

        def confirm(prompt=""):
            prompts.append(prompt)
            return "y"

        with self.assertRaises(LiveMultiplayerRefusal) as caught:
            guard_attach("Roblox Player", confirm=confirm, stream=stream, isatty=False)
        self.assertIn("--allow-live", str(caught.exception))
        self.assertEqual(prompts, [])
        self.assertIn("live multiplayer", stream.getvalue())

    def test_live_process_resolved_from_hwnd_non_tty_raises(self):
        kernel = FakeKernel32(image_path=r"C:\Games\RobloxPlayerBeta.exe")
        with self.assertRaises(LiveMultiplayerRefusal):
            guard_attach(
                "Some Game",
                hwnd=99,
                user32=FakeUser32(),
                kernel32=kernel,
                stream=io.StringIO(),
                isatty=False,
            )
        self.assertEqual(kernel.closed, [777])


class TestGuardAttachAllowed(unittest.TestCase):
    def test_unknown_title_allowed_silently(self):
        stream = io.StringIO()

        def confirm(prompt=""):
            raise AssertionError("must not prompt for a safe target")

        verdict = guard_attach("My Indie Game", confirm=confirm, stream=stream, isatty=True)
        self.assertTrue(verdict.allowed)
        self.assertFalse(verdict.requires_confirmation)
        self.assertEqual(stream.getvalue(), "")

    def test_roblox_studio_allowed_silently(self):
        verdict = guard_attach(
            "Roblox Studio",
            process_name="RobloxStudioBeta.exe",
            stream=io.StringIO(),
            isatty=False,
        )
        self.assertTrue(verdict.allowed)
        self.assertFalse(verdict.requires_confirmation)


if __name__ == "__main__":
    unittest.main()
