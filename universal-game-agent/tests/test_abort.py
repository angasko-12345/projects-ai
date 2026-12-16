"""Tests for the Ctrl+F12 operator abort poller (fake user32, no Win32)."""

import tests._bootstrap  # noqa: F401

import unittest

from interface.abort import (
    DOWN_MASK,
    VK_CONTROL,
    VK_F12,
    AbortController,
    UserAbortError,
    ctrl_f12_down,
)


class FakeUser32:
    """Scripted GetAsyncKeyState keyed by virtual-key code."""

    def __init__(self, values=None, exc=None):
        self._values = dict(values or {})
        self._exc = exc
        self.calls = []

    def GetAsyncKeyState(self, vk):
        self.calls.append(vk)
        if self._exc is not None:
            raise self._exc
        return self._values.get(vk, 0)


class TestCtrlF12Down(unittest.TestCase):
    def test_both_high_bits_is_down(self):
        fake = FakeUser32({VK_CONTROL: DOWN_MASK, VK_F12: DOWN_MASK})
        self.assertTrue(ctrl_f12_down(fake))
        self.assertEqual(fake.calls, [VK_CONTROL, VK_F12])

    def test_signed_short_high_bits_is_down(self):
        fake = FakeUser32({VK_CONTROL: -32768, VK_F12: -32768})
        self.assertTrue(ctrl_f12_down(fake))

    def test_f12_high_ctrl_low_is_not_down(self):
        fake = FakeUser32({VK_CONTROL: 0, VK_F12: DOWN_MASK})
        self.assertFalse(ctrl_f12_down(fake))

    def test_bare_f12_alone_is_not_abort(self):
        fake = FakeUser32({VK_F12: DOWN_MASK})
        self.assertFalse(ctrl_f12_down(fake))

    def test_ctrl_high_f12_stale_bit_is_not_down(self):
        fake = FakeUser32({VK_CONTROL: DOWN_MASK, VK_F12: 0x0001})
        self.assertFalse(ctrl_f12_down(fake))

    def test_both_stale_bits_is_not_down(self):
        fake = FakeUser32({VK_CONTROL: 0x0001, VK_F12: 0x0001})
        self.assertFalse(ctrl_f12_down(fake))

    def test_exception_returns_false(self):
        fake = FakeUser32(exc=OSError("driver gone"))
        self.assertFalse(ctrl_f12_down(fake))

    def test_missing_function_returns_false(self):
        self.assertFalse(ctrl_f12_down(object()))


class TestAbortController(unittest.TestCase):
    def test_injected_poller_true(self):
        controller = AbortController(poller=lambda: True)
        self.assertTrue(controller.poll())

    def test_injected_poller_false(self):
        controller = AbortController(poller=lambda: False)
        self.assertFalse(controller.poll())

    def test_injected_poller_exception_is_false(self):
        def boom():
            raise RuntimeError("poller exploded")

        controller = AbortController(poller=boom)
        self.assertFalse(controller.poll())

    def test_check_raises_only_when_poll_is_true(self):
        with self.assertRaisesRegex(UserAbortError, "aborted by Ctrl\\+F12"):
            AbortController(poller=lambda: True).check()
        AbortController(poller=lambda: False).check()

    def test_controller_with_fake_user32(self):
        fake = FakeUser32({VK_CONTROL: DOWN_MASK, VK_F12: DOWN_MASK})
        controller = AbortController(user32=fake)
        self.assertTrue(controller.poll())
        with self.assertRaises(UserAbortError):
            controller.check()

    def test_default_controller_returns_bool_and_never_raises(self):
        result = AbortController().poll()
        self.assertIsInstance(result, bool)


if __name__ == "__main__":
    unittest.main()
