"""Adapter for Home Assistant's documented Android Debug Bridge action."""

from collections.abc import Mapping


class TransportError(RuntimeError):
    """No trustworthy result was returned by the selected ADB entity."""


class HomeAssistantADB:
    def __init__(self, hass, entity_id, identity_check):
        self.hass = hass
        self.entity_id = entity_id
        self.identity_check = identity_check

    async def __call__(self, command: str) -> str:
        if not self.identity_check():
            raise TransportError("A entidade ADB selecionada não corresponde à configuração.")
        try:
            result = await self.hass.services.async_call(
                "androidtv",
                "adb_command",
                {"command": command},
                target={"entity_id": self.entity_id},
                blocking=True,
                return_response=True,
            )
        except Exception as error:
            raise TransportError("Falha na ação androidtv.adb_command.") from error
        if not isinstance(result, Mapping):
            raise TransportError("A ação ADB não retornou dados.")
        entity_result = result.get(self.entity_id)
        if not isinstance(entity_result, Mapping):
            raise TransportError("Resposta sem identificação da entidade ADB selecionada.")
        response = entity_result.get("adb_response")
        if not isinstance(response, str) or not response.strip():
            raise TransportError("Resposta ADB vazia.")
        return response.strip()
