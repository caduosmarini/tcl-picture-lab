"""Local-only HTTP client. Never redirect authorization or replay a write."""

import asyncio
from base64 import b64encode
from ipaddress import IPv4Address, IPv4Network
import json


class BridgeError(Exception):
    """No verified response from Picture Lab."""


class AuthError(BridgeError):
    """The TV declined the configured credentials."""


class BridgeClient:
    def __init__(self, hass, host, port, password, *, session=None):
        if not any(IPv4Address(host) in IPv4Network(net) for net in
                   ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            raise BridgeError("Endereço fora da rede privada.")
        if type(port) is not int or not 1 <= port <= 65535 or not password:
            raise BridgeError("Confira a configuração do painel.")
        if session is None:
            from homeassistant.helpers.aiohttp_client import async_get_clientsession
            session = async_get_clientsession(hass)
        self._session = session
        self.host = host
        self._url = f"http://{host}:{port}/api/v1/"
        self._auth = "Basic " + b64encode(("tv:" + password).encode()).decode()

    async def state(self):
        return await self._request("details")

    async def adjust(self, control, value, **expected):
        data = await self._request("adjust", {"control": control, "value": value, **expected})
        key = {"temporary_backlight": "backlight", "hdmi": "input"}.get(control, control)
        if type(data.get(key)) is not type(value) or data[key] != value:
            raise BridgeError("Valor não confirmado pela TV.")
        if expected and (data.get("raw_input") != expected["raw_input"]
                         or data.get("input") != expected["input"]
                         or data.get("mode") != (value if control == "mode" else expected["mode"])):
            raise BridgeError("A entrada ou o modo mudou.")
        return data

    async def _request(self, path, payload=None):
        import aiohttp
        for attempt in range(2):
            try:
                async with asyncio.timeout(14):
                    async with self._session.request(
                        "GET" if payload is None else "POST", self._url + path,
                        headers={"Authorization": self._auth}, json=payload, allow_redirects=False,
                    ) as response:
                        if response.status == 401:
                            raise AuthError("Senha do painel recusada.")
                        if response.status == 429 and payload is None and not attempt:
                            await asyncio.sleep(1)
                            continue
                        if response.status != 200:
                            raise BridgeError(f"Painel HTTP {response.status}. Confira o estado da TV.")
                        if response.content_type != "application/json" or not 0 < (response.content_length or 0) <= 32768:
                            raise BridgeError("Resposta inesperada do painel.")
                        data = json.loads(await response.read())
            except (TimeoutError, OSError, aiohttp.ClientError, ValueError):
                raise BridgeError("O painel não respondeu corretamente.") from None
            if (not isinstance(data, dict) or data.get("api") != 2 or data.get("online") is not True
                    or data.get("firmware") != "V8-T653T01-LF1V632"
                    or any(type(data.get(k)) is not bool for k in
                           ("screen_on", "can_picture", "can_mode", "can_audio"))
                    or (path == "details" and not {"contrast", "sleep_timeout", "selectable_ports"} <= data.keys())):
                raise BridgeError("Confira a versão do app e o firmware.")
            return data
