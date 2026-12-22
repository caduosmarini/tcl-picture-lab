"""Offline Android TV hardware, CEC and confirmed input selection tests."""

import unittest
from unittest.mock import AsyncMock, patch

from custom_components.tcl_picture_lab.hdmi import HDMI_COMMAND, parse_hdmi, select_hdmi, set_cec
from custom_components.tcl_picture_lab.source_probe import HDMI_COMMAND as SOURCE_COMMAND, SourceProbe
from custom_components.tcl_picture_lab.transport import TransportError


SERVICE = "com.tcl.tvinput/.TvPassThroughService/"
CEC = """  mIsCecAvailable: false
    mSystemAudioActivated: true
    mArcEstablished: false
eARC local device: TX, mEarcStatus: 3
    hdmi_cec_enabled (int): 1 (default: 1) [modifiable]
    tv_wake_on_one_touch_play (int): 0 (default: 1) [modifiable]
    tv_send_standby_on_sleep (int): 1 (default: 1) [modifiable]
    volume_control_enabled (int): 1 (default: 1)
"""


def hardware(device, port, state, compact=False):
    raw = f"{SERVICE}HW{device}"
    if compact:
        return (
            f"TvInputHardwareInfo {{id={device}, type=9, hdmi_port={port}}}\n"
            f"{device}: {raw}\n{raw}: {raw}; state: {state}\n"
        )
    return (
        f"  {raw}: info: TvInputInfo{{id={raw}, pkg=com.tcl.tvinput, "
        f"service=com.tcl.tvinput.TvPassThroughService}}; state: {state}\n"
        f"    TvInputHardwareInfo {{id={device}, type=9, audio_type=0, audio_addr=null, "
        f"hdmi_port={port}, cable_connection_status=2}}\n"
        f"  {device}: {raw}\n"
    )


class HdmiStatesTests(unittest.TestCase):
    def test_maps_physical_hardware_independently_of_cable_and_cec(self):
        for compact in (False, True):
            payload = CEC + "".join(hardware(*row, compact) for row in (
                (37, 2, 0), (18, 1, 1), (20, 4, 2), (15, 3, 0)
            ))
            with self.subTest(compact=compact):
                self.assertEqual(parse_hdmi(payload.replace("\n", "\r\n")), {
                    "hdmi1": "Em espera ou indeterminada", "hdmi2": "Conectada",
                    "hdmi3": "Conectada", "hdmi4": "Desconectada",
                    "arc": False, "earc": True, "system_audio": True, "cec_available": False,
                    "cec_enabled": True, "volume_control": None,
                    "wake_on_play": False, "standby_on_sleep": True,
                })

    def test_ambiguous_incomplete_and_unrelated_hardware(self):
        base = hardware(15, 1, 0)
        invalid = (
            base * 2, base + hardware(19, 1, 2), base + hardware(15, 2, 1),
            base.replace("id=15,", "id=16,"), base.replace("15: com.", "16: com."),
            base.replace("type=9", "type=8"), base.replace("state: 0", "state: 9"),
            base.replace("HW15, pkg", "HW16, pkg"), base.replace("HW15", "HDMI100004"),
            base.replace("HW15", "HW15; echo"), base.replace("com.tcl.", "com.vendor."),
            base.splitlines()[1], base.splitlines()[0], "Permission denied", "",
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                parsed = parse_hdmi(payload + "\n" + hardware(42, 4, 2))
                self.assertIsNone(parsed["hdmi1"])
                self.assertEqual(parsed["hdmi4"], "Desconectada")

    def test_missing_conflicting_or_locked_settings_remain_unavailable(self):
        for payload in ("", "permission denied", CEC * 2):
            self.assertTrue(all(value is None for value in parse_hdmi(payload).values()))
        parsed = parse_hdmi(CEC.replace(" [modifiable]", ""))
        for key in ("cec_enabled", "wake_on_play", "standby_on_sleep", "volume_control"):
            self.assertIsNone(parsed[key])
        self.assertIsNone(parse_hdmi(CEC.replace("mEarcStatus: 3", "mEarcStatus: 5"))["earc"])
        self.assertIs(parse_hdmi(CEC.replace("mEarcStatus: 3", "mEarcStatus: 0"))["earc"], False)
        self.assertIsNone(parse_hdmi(CEC.replace("mArcEstablished: false", "mArcEstablished: 1"))["arc"])


class HdmiActionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        sleep = patch("custom_components.tcl_picture_lab.hdmi.asyncio.sleep", new_callable=AsyncMock)
        sleep.start()
        self.addCleanup(sleep.stop)

    async def test_selects_discovered_hardware_once_and_confirms_cec_alias(self):
        old = f"{SERVICE}HW19"
        alias = f"{SERVICE}HDMI200004"
        before = f"{old}\n{hardware(19, 1, 0)}{old}"
        after = (
            f"{alias}\n4: {alias}\nport_id: 2, type: HDMI_IN, address: 0x2000, cec: true\n"
            f"mActiveSource: (0x04, 0x2000)\n{alias}"
        )
        shell = AsyncMock(side_effect=[
            before, CEC + hardware(37, 2, 0, compact=True),
            "Starting: Intent { ... }\nTCL_HDMI_REQUESTED", before, after,
        ])
        probe = SourceProbe(shell, {}, AsyncMock(return_value=None))
        self.assertEqual(await select_hdmi(shell, probe, "HDMI2"), "HDMI2")
        calls = [call.args[0] for call in shell.await_args_list]
        self.assertEqual([calls[0], calls[1], *calls[3:]], [SOURCE_COMMAND, HDMI_COMMAND, SOURCE_COMMAND, SOURCE_COMMAND])
        self.assertIn("-a android.intent.action.VIEW", calls[2])
        self.assertIn("-t vnd.android.cursor.item/channel", calls[2])
        self.assertIn("-n com.tcl.tv/com.tcl.player.TVActivity", calls[2])
        self.assertIn("content://android.media.tv/passthrough/com.tcl.tvinput%2F.TvPassThroughService%2FHW37", calls[2])

    async def test_noop_and_unknown_targets_do_not_launch(self):
        shell = AsyncMock(return_value=f"{SERVICE}HW37")
        probe = SourceProbe(shell, {"HW37": "HDMI2"}, AsyncMock(return_value=None))
        for target in ("HDMI2; echo", "HDMI0", "HDMI5", "hdmi2", "apps", None):
            with self.assertRaises(ValueError):
                await select_hdmi(shell, probe, target)
        shell.assert_not_awaited()
        self.assertEqual(await select_hdmi(shell, probe, "HDMI2"), "HDMI2")
        self.assertEqual(shell.await_count, 1)

    async def test_explicit_map_and_ambiguous_hardware_block_launch(self):
        for response, mapping in (
            (hardware(37, 2, 2), {"HW37": "HDMI2"}),
            (hardware(37, 2, 0), {"HW37": "HDMI1"}),
            (hardware(37, 2, 0), {"HW19": "HDMI1"}),
            (hardware(37, 2, 0) * 2, {"HW37": "HDMI2"}),
        ):
            shell = AsyncMock(side_effect=[f"{SERVICE}HW19", response])
            probe = SourceProbe(shell, mapping, AsyncMock(return_value=None))
            with self.assertRaises(ValueError):
                await select_hdmi(shell, probe, "HDMI2")
            self.assertEqual(shell.await_count, 2)

    async def test_failed_or_unconfirmed_switch_not_retried(self):
        old = f"{SERVICE}HW19"
        for response in ("Error: unknown\nTCL_HDMI_REQUESTED", "timeout", "TCL_HDMI_REQUESTED"):
            shell = AsyncMock(side_effect=[old, hardware(37, 2, 0), response, old, old, old])
            probe = SourceProbe(shell, {"HW37": "HDMI2"}, AsyncMock(return_value=None))
            with self.assertRaises(ValueError):
                await select_hdmi(shell, probe, "HDMI2")
            self.assertEqual(sum(c.args[0].startswith("am start") for c in shell.await_args_list), 1)

    async def test_only_power_sync_keys_and_booleans_allowed(self):
        shell = AsyncMock()
        for key, value in (
            ("volume_control", False), ("cec_enabled", True), ("earc", True),
            ("wake_on_play", 1), ("standby_on_sleep", "false"), ("wake_on_play; echo", True),
        ):
            with self.assertRaises(ValueError):
                await set_cec(shell, key, value)
        shell.assert_not_awaited()

    async def test_set_cec_readback_for_each_power_flag(self):
        for key, field, value in (
            ("wake_on_play", "tv_wake_on_one_touch_play", True),
            ("standby_on_sleep", "tv_send_standby_on_sleep", False),
        ):
            before = f"{field} = {int(not value)}"
            after = f"{field} = {int(value)}"
            get = f"cmd hdmi_control cec_setting get {field}"
            put = f"cmd hdmi_control cec_setting set {field} {int(value)} && echo TCL_CEC_OK"
            for receipt in (f"{after}\r\nTCL_CEC_OK", "TCL_CEC_OK"):
                with self.subTest(key=key, receipt=receipt):
                    shell = AsyncMock(side_effect=[CEC, before, receipt, after])
                    self.assertIs(await set_cec(shell, key, value), value)
                    self.assertEqual([call.args[0] for call in shell.await_args_list[1:]], [get, put, get])

    async def test_marker_does_not_mask_errors_or_conflicting_echoes(self):
        before = "tv_wake_on_one_touch_play = 0"
        for receipt in (
            "tv_wake_on_one_touch_play = 1", f"{before}\nTCL_CEC_OK",
            "Permission denied\nTCL_CEC_OK", "TCL_CEC_OK\nTCL_CEC_OK", "other TCL_CEC_OK",
        ):
            with self.subTest(receipt=receipt), self.assertRaises(ValueError):
                await set_cec(AsyncMock(side_effect=[CEC, before, receipt]), "wake_on_play", True)

    async def test_noop_disabled_locked_stale_or_unconfirmed_cec(self):
        before = "tv_wake_on_one_touch_play = 0"
        after = "tv_wake_on_one_touch_play = 1"
        shell = AsyncMock(side_effect=[CEC, before])
        self.assertIs(await set_cec(shell, "wake_on_play", False), False)
        self.assertEqual(shell.await_count, 2)
        for replies in (
            [CEC.replace("hdmi_cec_enabled (int): 1", "hdmi_cec_enabled (int): 0")],
            [CEC.replace("0 (default: 1) [modifiable]", "0 (default: 1)")],
            [CEC, after], [CEC, before, "error"], [CEC, before, "TCL_CEC_OK", before],
            [CEC, before, f"{after}\nTCL_CEC_OK", "Permission denied"],
        ):
            shell = AsyncMock(side_effect=replies)
            with self.assertRaises(ValueError):
                await set_cec(shell, "wake_on_play", True)
            self.assertEqual(shell.await_count, len(replies))
        with self.assertRaises(TransportError):
            await set_cec(AsyncMock(side_effect=TransportError("offline")), "wake_on_play", True)
