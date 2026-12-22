import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from custom_components.tcl_picture_lab.transport import HomeAssistantADB, TransportError
from custom_components.tcl_picture_lab.protocol import PictureController, UnsupportedFirmware
from test_protocol import FakeShell


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.entity = "media_player.tcl_test_adb"
        self.call = AsyncMock()
        self.hass = SimpleNamespace(services=SimpleNamespace(async_call=self.call))
        self.bridge = HomeAssistantADB(self.hass, lambda: self.entity)

    async def test_target_and_response_are_explicit(self):
        self.call.return_value = {self.entity: {"adb_response": "  Result: Parcel(00000000 00000028) "}}
        result = await self.bridge("service call tcl_tv_display 101")
        self.assertEqual(result, "Result: Parcel(00000000 00000028)")
        self.call.assert_awaited_once_with(
            "androidtv", "adb_command", {"command": "service call tcl_tv_display 101"},
            target={"entity_id": self.entity}, blocking=True, return_response=True,
        )

    async def test_changed_entity_cannot_run_commands(self):
        bridge = HomeAssistantADB(self.hass, lambda: None)
        with self.assertRaises(TransportError):
            await bridge("getprop ro.product.device")
        self.call.assert_not_awaited()

    async def test_rename_during_command_rejects_response(self):
        original_id = self.entity

        async def renamed_during_call(*args, **kwargs):
            self.entity = "media_player.renamed_adb"
            return {original_id: {"adb_response": "G08"}}

        self.call.side_effect = renamed_during_call
        with self.assertRaises(TransportError):
            await self.bridge("getprop ro.product.device")

    async def test_missing_or_unrelated_response_is_rejected(self):
        for data in (None, {}, {"other": {"adb_response": "bad"}}, {self.entity: {"adb_response": ""}}):
            self.call.return_value = data
            with self.subTest(data=data), self.assertRaises(TransportError):
                await self.bridge("getprop ro.product.device")

    async def test_service_failure_is_reported(self):
        self.call.side_effect = TimeoutError
        with self.assertRaises(TransportError):
            await self.bridge("getprop ro.product.device")

    async def test_controller_through_mocked_ha_service(self):
        tv = FakeShell()

        async def androidtv_service(domain, service, data, **kwargs):
            response = await tv(data["command"])
            return {self.entity: {"adb_response": response}}

        self.call.side_effect = androidtv_service
        controller = PictureController(self.bridge)
        self.assertEqual(await controller.set("backlight", 37), 37)
        self.assertEqual(await controller.set("contrast", 71), 71)
        self.assertEqual(await controller.set("color_space", 1), 1)
        self.assertEqual(await controller.set("dynamic_contrast", 2), 2)
        snapshot = await controller.read_all()
        self.assertEqual(snapshot["backlight"], 37)
        self.assertEqual(snapshot["contrast"], 71)
        self.assertEqual(snapshot["color_space"], 1)
        self.assertEqual(snapshot["dynamic_contrast"], 2)

        tv.sha = "0" * 64
        tv.commands.clear()
        with self.assertRaises(UnsupportedFirmware):
            await controller.set("backlight", 20)
        self.assertFalse(any(cmd.startswith("service call") for cmd in tv.commands))
