"""Require a current policy, protected write and effective Android readback."""

import unittest
from unittest.mock import AsyncMock

from custom_components.tcl_picture_lab.sleep_timer import READ_TIMER, SleepTimer, TimerError, read_timer, set_timer


def reported(sleep=1139000, screen=600000, attentive=-1, user=10):
    return (
        f"{user}\n{sleep}\n{screen}\nAttentive timeout: {attentive} ms\n"
        f"Sleep timeout: {sleep} ms\nScreen off timeout: {screen} ms\n{user}"
    )


class AndroidTimerTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_seconds_and_device_limits(self):
        shell = AsyncMock(return_value=reported(screen=630001, attentive=3600000))
        self.assertEqual(await read_timer(shell), SleepTimer(10, 1139, 631, 3600))
        shell.assert_awaited_once_with(READ_TIMER)

    async def test_disabled_ambiguous_or_changed_user_denied(self):
        for response in (
            "Permission denial", "null", reported(-1), reported(0), reported(1139001),
            reported() + "\nerror", reported()[:-1] + "1", reported(user=-1),
            reported().replace("Sleep timeout: 1139000", "Sleep timeout: 1200000"),
            reported().replace("Screen off timeout: 600000", "Screen off timeout: 300000"),
        ):
            with self.subTest(response=response), self.assertRaises(TimerError):
                await read_timer(AsyncMock(return_value=response))

    async def test_no_call_for_invalid_input(self):
        shell = AsyncMock()
        for value in (-1, 0, 599, 3601, True, 600.1, "600"):
            with self.subTest(value=value), self.assertRaises(TimerError):
                await set_timer(shell, SleepTimer(10, 1139, 600, 3600), value)
        shell.assert_not_awaited()

    async def test_rejects_user_change_before_put(self):
        shell = AsyncMock(return_value=reported(user=11))
        with self.assertRaises(TimerError):
            await set_timer(shell, SleepTimer(10, 1139, 600, 43200), 1800)
        shell.assert_awaited_once_with(READ_TIMER)

    async def test_confirm_effective_setting_after_put(self):
        timer = SleepTimer(10, 1139, 600, 43200)
        shell = AsyncMock(side_effect=[reported(), "TCL_TIMER_OK", reported(1800000)])
        self.assertEqual((await set_timer(shell, timer, 1800)).seconds, 1800)
        before, put, after = [call.args[0] for call in shell.await_args_list]
        self.assertEqual(before, READ_TIMER)
        self.assertEqual(after, READ_TIMER)
        self.assertIn('am get-current-user', put)
        self.assertIn('get secure sleep_timeout)" = "1139000"', put)
        self.assertIn("settings --user 10 put secure sleep_timeout 1800000", put)
        self.assertNotIn("screen_off_timeout", put)
        for receipt, readback in (
            ("Permission denied", reported(1800000)), ("TCL_TIMER_OK", reported()),
            ("TCL_TIMER_OK", reported(1800000, user=11)),
        ):
            with self.subTest(receipt=receipt, readback=readback), self.assertRaises(TimerError):
                await set_timer(AsyncMock(side_effect=[reported(), receipt, readback]), timer, 1800)
