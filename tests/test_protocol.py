"""Offline tests against an emulated ADB shell. No networking or HA imports."""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

path = pathlib.Path(__file__).parents[1] / "custom_components/tcl_picture_lab/protocol.py"
spec = importlib.util.spec_from_file_location("protocol", path)
assert spec and spec.loader
protocol = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = protocol
spec.loader.exec_module(protocol)


def parcel(value, status=0):
    return f"Result: Parcel({status:08x} {value:08x}   '........')"


class FakeShell:
    def __init__(self):
        self.calls = []
        self.commands = []
        self.sha = protocol.REFERENCE_PROFILE.jar_sha256
        self.device = "G08"
        self.firmware = "V8-T653T01-LF1V632"
        self.values = {"backlight": 50, "contrast": 60, "color_space": 0}
        self.setter_result = 1
        self.ignore_next_set = False

    async def __call__(self, command):
        self.calls.append(command)
        if command.startswith("echo __TCL_"):
            lines = []
            for step in command.split("; "):
                if step.startswith("echo "):
                    lines.append(step.removeprefix("echo "))
                else:
                    lines.append(self._execute(step).rstrip("\n"))
            return "\n".join(lines)
        return self._execute(command)

    def _execute(self, command):
        self.commands.append(command)
        props = {
            "getprop ro.product.device": self.device,
            "getprop ro.build.version.release": "14",
            "getprop ro.software.version_id": self.firmware,
            "getprop ro.build.fingerprint": "TCL/G08_4K_GB/G08:14/FAKE/test:user/release-keys",
        }
        if command in props:
            return props[command]
        if command == f"sha256sum {protocol.DISPLAY_JAR}":
            return f"{self.sha}  {protocol.DISPLAY_JAR}\n"
        for name, setting in protocol.SETTINGS.items():
            prefix = "service call tcl_tv_display "
            get_command = prefix + str(setting.getter) + "".join(f" i32 {a}" for a in setting.getter_args)
            if command == get_command:
                return f"Result: Parcel(00000000 {self.values.get(name, setting.minimum):08x})"
            if setting.setter is not None and command.startswith(prefix + f"{setting.setter} "):
                parts = command[len(prefix):].split()
                values = tuple(int(i) for i in parts[2::2])
                if not self.ignore_next_set and self.setter_result == 1:
                    self.values[name] = values[len(setting.setter_prefix)]
                return f"Result: Parcel(00000000 {self.setter_result:08x})"
        raise AssertionError(f"Unexpected command {command}")


class ParserTests(unittest.TestCase):
    def test_inline_scalar(self):
        self.assertEqual(protocol.parse_parcel("Result: Parcel(00000000 00000032)"), 50)
        self.assertEqual(protocol.parse_parcel(parcel(50)), 50)

    def test_multiline_scalar(self):
        self.assertEqual(protocol.parse_parcel(
            "Result: Parcel(\n  0x00000000: 00000000 00000032 '....2...'\n)"), 50)

    def test_android_scalar_dumps_across_picture_range(self):
        for value in range(101):
            # Android prints printable bytes literally, including 0x27 (apostrophe).
            character = chr(value) if value >= 32 else "."
            words = f"00000000 {value:08x}"
            preview = f"....{character}..."
            with self.subTest(value=value):
                inline = f"Result: Parcel(\t{words}   '{preview}')"
                offset = f"Result: Parcel(\t\n  0x00000000: {words}   '{preview}        '\n)"
                self.assertEqual(protocol.parse_parcel(inline), value)
                self.assertEqual(protocol.parse_parcel(offset), value)

    def test_failures(self):
        for malformed in (
            "",
            "Permission denied",
            "Result: Parcel(00000003 00000001)",
            "Result: Parcel(00000000)",
            "warning 00000000 00000001",
            "Result: Parcel(00000000 00000001)\nERROR",
            "Result: Parcel(00000000 00000027   '....'...)",
            "Result: Parcel(00000000 00000027   '....'...'' )",
            "Result: Parcel(00000000 00000027   '....'...' ERROR)",
            "Result: Parcel(00000000 00000027   '....\n...')",
            "Result: Parcel(00000000 00000027   '....\t...')",
            "Result: Parcel(00000000 00000027   '....'...'\n0x00000008: 00000000)",
            "Result: Parcel(00000001 00000027   '....'...')",
            "Result: Parcel(00000000 00000028   '....'...')",
        ):
            with self.subTest(malformed=malformed), self.assertRaises(protocol.DisplayError):
                protocol.parse_parcel(malformed)


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.shell = FakeShell()
        self.controller = protocol.PictureController(self.shell)

    async def read_with_response(self, target, transform):
        async def shell(command):
            response = await self.shell(command)
            return transform(response) if target in command else response

        return await protocol.PictureController(shell).read_all()

    async def test_snapshot_takes_two_calls_in_verified_order(self):
        values = await self.controller.read_all()
        self.assertEqual(set(values), set(protocol.SETTINGS))
        firmware, getters = self.shell.calls
        self.assertEqual(firmware.count("getprop "), 4)
        self.assertNotIn("service call", firmware)
        self.assertTrue(firmware.endswith(f"sha256sum {protocol.DISPLAY_JAR}; echo __TCL_5__"))
        mode = "service call tcl_tv_display 27"
        self.assertTrue(getters.startswith(f"echo __TCL_0__; {mode}; "))
        self.assertTrue(getters.endswith(f"; {mode}; echo __TCL_12__"))
        self.assertEqual(getters.count(mode), 3)
        self.assertEqual(getters.count("service call"), len(protocol.SETTINGS) + 2)

    async def test_snapshot_rejects_unknown_or_incomplete_firmware_before_binder(self):
        for device, sha in (("G08", "f" * 64), ("G08", "invalid"), ("", self.shell.sha)):
            self.shell.device, self.shell.sha = device, sha
            with self.subTest(device=device, sha=sha), self.assertRaises(protocol.DisplayError):
                await self.controller.read_all()
        self.assertFalse(any("service call" in command for command in self.shell.calls))

    async def test_malformed_batches_are_never_used(self):
        damage = {
            "truncated": lambda s: s.rsplit("\n", 1)[0],
            "missing": lambda s: s.replace("__TCL_2__\n", ""),
            "repeated": lambda s: s.replace("__TCL_2__", "__TCL_2__\n__TCL_2__"),
            "swapped": lambda s: s.replace("_1__", "_x__").replace("_2__", "_1__").replace("_x__", "_2__"),
            "extra": lambda s: s + "\n__TCL_99__",
            "prefix": lambda s: "warning\n" + s,
            "suffix": lambda s: s + "\nwarning",
            "empty": lambda s: "",
        }
        for target in ("getprop", "service call"):
            for kind, transform in damage.items():
                with self.subTest(target=target, kind=kind):
                    self.shell.calls.clear()
                    with self.assertRaisesRegex(protocol.DisplayError, "ADB batch"):
                        await self.read_with_response(target, transform)
                    self.assertEqual(len(self.shell.calls), 1 if target == "getprop" else 2)

    async def test_mixed_getter_responses_keep_their_positions(self):
        def mixed(response):
            response = response.replace("Result: Parcel(00000000 00000032)", "")
            response = response.replace("Result: Parcel(00000000 0000003c)", "Permission denied")
            response = response.replace(
                "Result: Parcel(00000000 00000027)",
                "Result: Parcel(\n  0x00000000: 00000000 00000027 '....'...'\n)",
            )
            return response.replace("\n", "\r\n")

        self.shell.values["hue"] = 39
        values = await self.read_with_response("service call", mixed)
        self.assertEqual(set(values), set(protocol.SETTINGS) - {"backlight", "contrast"})
        self.assertEqual(values["hue"], 39)

    async def test_mode_must_be_readable_and_consistent_throughout_batch(self):
        self.shell.values["picture_mode"] = 11
        for position in range(3):
            for changed in (parcel(12), "Permission denied"):
                def change_mode(response):
                    lines = response.splitlines()
                    modes = [i for i, line in enumerate(lines) if line == "Result: Parcel(00000000 0000000b)"]
                    lines[modes[position]] = changed
                    return "\n".join(lines)

                with self.subTest(position=position, changed=changed), self.assertRaises(protocol.DisplayError):
                    await self.read_with_response("service call", change_mode)

    async def test_profile_without_mode_keeps_first_and_last_getters(self):
        settings = {key: protocol.SETTINGS[key] for key in ("backlight", "contrast")}
        profile = protocol.DisplayProfile(self.shell.sha, settings)
        values = await protocol.PictureController(self.shell, profile).read_all()
        self.assertEqual(values, {"backlight": 50, "contrast": 60})

    async def test_read_all_skips_invalid_getter(self):
        self.shell.values["hue"] = 101
        values = await self.controller.read_all()
        self.assertEqual(values["backlight"], 50)
        self.assertNotIn("hue", values)
        self.assertEqual(sum(cmd.startswith("sha256sum") for cmd in self.shell.commands), 1)

    async def test_read_all_transport_failure(self):
        async def broken_shell(command):
            if "service call" in command:
                raise TimeoutError("offline")
            return await self.shell(command)
        controller = protocol.PictureController(broken_shell)
        with self.assertRaises(TimeoutError):
            await controller.read_all()

    async def test_read(self):
        self.assertEqual(await self.controller.read("backlight"), 50)
        self.assertEqual(self.shell.commands[-1], "service call tcl_tv_display 101")

    async def test_two_way_write(self):
        self.assertEqual(await self.controller.set("backlight", 42), 42)
        self.assertEqual(self.shell.calls[-3:], self.shell.commands[-3:])
        self.assertEqual(self.shell.commands[-3:], [
            "service call tcl_tv_display 101",
            "service call tcl_tv_display 100 i32 0 i32 42 i32 2",
            "service call tcl_tv_display 101",
        ])

    async def test_contrast_command(self):
        self.assertEqual(await self.controller.set("contrast", 30), 30)
        self.assertIn("service call tcl_tv_display 31 i32 0 i32 0 i32 30 i32 2", self.shell.commands)

    async def test_guard_blocks_before_setter(self):
        async def guard():
            raise RuntimeError("HDMI changed")
        with self.assertRaisesRegex(RuntimeError, "HDMI changed"):
            await self.controller.set("backlight", 42, expected_picture_mode=0, guard=guard)
        self.assertFalse(any(cmd.startswith("service call tcl_tv_display 100") for cmd in self.shell.commands))

    async def test_mode_switch_blocks_before_setter(self):
        self.shell.values["picture_mode"] = 60
        with self.assertRaisesRegex(protocol.DisplayError, "Picture mode changed"):
            await self.controller.set("backlight", 42, expected_picture_mode=0)
        self.assertFalse(any(cmd.startswith("service call tcl_tv_display 100") for cmd in self.shell.commands))

    async def test_noop_does_not_write(self):
        self.assertEqual(await self.controller.set("backlight", 50), 50)
        self.assertNotIn("service call tcl_tv_display 100", " ".join(self.shell.commands))

    async def test_refuses_unknown_sha(self):
        self.shell.sha = "f" * 64
        with self.assertRaises(protocol.UnsupportedFirmware):
            await self.controller.set("backlight", 42)
        self.assertFalse(any(cmd.startswith("service call ") for cmd in self.shell.commands))

    async def test_refuses_unknown_device(self):
        self.shell.device = "another"
        with self.assertRaises(protocol.UnsupportedFirmware):
            await self.controller.read("backlight")
        self.assertFalse(any(cmd.startswith("service call ") for cmd in self.shell.commands))

    async def test_refuses_custom_profile_firmware_mismatch(self):
        profile = protocol.DisplayProfile(protocol.REFERENCE_PROFILE.jar_sha256, protocol.SETTINGS,
                                          firmware="V8-T653T01-LF1V000")
        with self.assertRaises(protocol.UnsupportedFirmware):
            await protocol.PictureController(self.shell, profile).set("backlight", 42)

    async def test_validation(self):
        for name, value in (("backlight", -1), ("backlight", 101), ("backlight", True),
                            ("backlight", "50"), ("picture_mode", 1), ("nonsense", 1)):
            with self.subTest(name=name, value=value), self.assertRaises(protocol.DisplayError):
                await self.controller.set(name, value)
        self.assertEqual(self.shell.commands, [])

    async def test_readback_mismatch(self):
        self.shell.ignore_next_set = True
        with self.assertRaisesRegex(protocol.DisplayError, "reported 50, requested 42"):
            await self.controller.set("backlight", 42)

    async def test_rejected_setter(self):
        self.shell.setter_result = 0
        with self.assertRaisesRegex(protocol.DisplayError, "rejected"):
            await self.controller.set("backlight", 42)

    async def test_firmware_change_between_calls(self):
        await self.controller.read("backlight")
        self.shell.sha = "a" * 64
        with self.assertRaises(protocol.UnsupportedFirmware):
            await self.controller.set("backlight", 10)
        self.assertFalse(any(cmd.startswith("service call tcl_tv_display 100") for cmd in self.shell.commands))

    async def test_out_of_range_getter(self):
        self.shell.values["backlight"] = 101
        with self.assertRaises(protocol.DisplayError):
            await self.controller.read("backlight")


if __name__ == "__main__":
    unittest.main()
