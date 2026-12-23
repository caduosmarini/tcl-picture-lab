"""HTTP recovery, state validation and write safety without a TV or aiohttp."""

from base64 import b64encode
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components.tcl_picture_lab.bridge import AuthError, BridgeClient, BridgeError
from test_extra_entities import CoordinatorEntityStub  # Re-export for the sleep entity tests.


class FakeClientError(Exception):
    """aiohttp.ClientError stand-in for the dependency-free test suite."""


def details(**changes):
    return {
        "api": 2, "online": True, "screen_on": True, "firmware": "V8-T653T01-LF1V632",
        "input": "HDMI3", "raw_input": "com.tcl.tvinput/.TvPassThroughService/HW15",
        "mode": 51, "backlight": 80, "audio": "arc", "contrast": 90,
        "sleep_timeout": 1800, "selectable_ports": ["HDMI1", "HDMI3"],
        "can_picture": True, "can_audio": True, "can_mode": True,
        **changes,
    }


class Response:
    def __init__(self, status=200, data=None, content_type="application/json"):
        self.status = status
        self.content_type = content_type
        if data is None:
            data = details()
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.content_length = len(body)
        self.read = AsyncMock(return_value=body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class BridgeRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(sys.modules, {"aiohttp": SimpleNamespace(ClientError=FakeClientError)}))
        self.session = Mock()
        self.password = "teste-local-ç:123"
        self.client = BridgeClient(None, "192.168.1.25", 8787, self.password, session=self.session)

    async def test_details_uses_basic_header_only_and_no_redirects(self):
        self.session.request.return_value = Response()
        self.assertEqual(await self.client.state(), details())
        auth = "Basic " + b64encode(("tv:" + self.password).encode()).decode()
        self.session.request.assert_called_once_with(
            "GET", "http://192.168.1.25:8787/api/v1/details",
            headers={"Authorization": auth}, json=None, allow_redirects=False,
        )

    async def test_session_recovers_after_transport_failure_and_real_sleep(self):
        sleeping = details(screen_on=False, can_audio=False, can_picture=False, can_mode=False)
        self.session.request.side_effect = [
            TimeoutError(), OSError(self.password), FakeClientError(self.password),
            Response(503), Response(data=sleeping), Response(),
        ]
        for _ in range(4):
            with self.assertRaises(BridgeError) as error:
                await self.client.state()
            self.assertNotIn(self.password, str(error.exception))
        self.assertFalse((await self.client.state())["screen_on"])
        self.assertTrue((await self.client.state())["screen_on"])
        self.assertEqual(self.session.request.call_count, 6)

    async def test_auth_refusal_and_redirects_never_forward_credentials(self):
        for status in (401, 301, 302, 307, 308):
            for write in (False, True):
                with self.subTest(status=status, write=write):
                    self.session.reset_mock()
                    response = Response(status, data={"error": self.password})
                    self.session.request.return_value = response
                    with self.assertRaises(AuthError if status == 401 else BridgeError) as error:
                        if write:
                            await self.client.adjust("audio", "tv")
                        else:
                            await self.client.state()
                    self.assertNotIn(self.password, str(error.exception))
                    self.session.request.assert_called_once()
                    self.assertIs(self.session.request.call_args.kwargs["allow_redirects"], False)
                    response.read.assert_not_awaited()

    async def test_only_one_retry_for_busy_read(self):
        self.session.request.side_effect = [Response(429), Response(), Response(429), Response(429)]
        with patch("asyncio.sleep", new_callable=AsyncMock) as sleep:
            self.assertEqual(await self.client.state(), details())
            with self.assertRaises(BridgeError):
                await self.client.state()
            self.assertEqual(sleep.await_count, 2)
        self.assertEqual(self.session.request.call_count, 4)

    async def test_busy_or_uncertain_write_is_never_replayed(self):
        for failure in (Response(429), Response(503), TimeoutError(), FakeClientError()):
            self.session.request.reset_mock()
            self.session.request.side_effect = [failure]
            with self.assertRaises(BridgeError):
                await self.client.adjust("audio", "tv")
            self.session.request.assert_called_once()

    async def test_reject_incompatible_or_malformed_details_then_recover(self):
        incomplete = details()
        del incomplete["sleep_timeout"]
        no_length = Response()
        no_length.content_length = None
        for response in (
            Response(data=details(firmware="unverified")), Response(data=details(api=1)),
            Response(data=details(online=False)), Response(data=details(screen_on=1)),
            Response(data=details(can_mode="true")), Response(data=incomplete),
            Response(data=[]), Response(data=b"{"), Response(data=b""),
            Response(data=b" " * 32769), no_length, Response(content_type="text/html"),
        ):
            self.session.request.return_value = response
            with self.assertRaises(BridgeError):
                await self.client.state()
        no_length.read.assert_not_awaited()
        self.session.request.return_value = Response()
        self.assertEqual(await self.client.state(), details())

    async def test_writes_carry_the_live_context_and_require_a_matching_reply(self):
        expected = {key: details()[key] for key in ("input", "raw_input", "mode")}
        self.session.request.return_value = Response(data=details(backlight=60))
        result = await self.client.adjust("temporary_backlight", 60, **expected)
        self.assertEqual(result["backlight"], 60)
        request = self.session.request.call_args
        self.assertEqual(request.args, ("POST", "http://192.168.1.25:8787/api/v1/adjust"))
        self.assertEqual(request.kwargs["json"], {"control": "temporary_backlight", "value": 60, **expected})
        self.assertFalse(request.kwargs["allow_redirects"])
        for different in ({"input": "HDMI1"}, {"raw_input": "HW12"}, {"mode": 47}, {"backlight": 1}):
            self.session.request.return_value = Response(data=details(**different))
            with self.assertRaises(BridgeError):
                await self.client.adjust("backlight", 80, **expected)
        self.session.request.return_value = Response(data=details(mode=47))
        self.assertEqual((await self.client.adjust("mode", 47, **expected))["mode"], 47)
        self.session.request.return_value = Response(data=details(input="HDMI1"))
        self.assertEqual((await self.client.adjust("hdmi", "HDMI1"))["input"], "HDMI1")
        self.session.request.return_value = Response(data=details(wake_on_play=1))
        with self.assertRaises(BridgeError):
            await self.client.adjust("wake_on_play", True)

    def test_only_private_addresses_and_real_ports(self):
        for host, port, password in (
            ("127.0.0.1", 8787, "test"), ("203.0.113.1", 8787, "test"),
            ("169.254.1.2", 8787, "test"), ("192.168.1.25", True, "test"),
            ("192.168.1.25", 0, "test"), ("192.168.1.25", 65536, "test"),
            ("192.168.1.25", 8787, ""),
        ):
            with self.assertRaises(BridgeError):
                BridgeClient(None, host, port, password, session=self.session)
        self.session.request.assert_not_called()
