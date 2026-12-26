"""Model provider interface and OpenAI-compatible adapter (OpenRouter by default).

Implement Provider.complete to add another model or API without changing the app. Messages and
tools use OpenAI's dictionary format; other adapters translate inside complete()."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ToolCall:
    id: str
    nombre: str
    argumentos: str  # JSON exactly as returned by the model.


@dataclass
class ModelResponse:
    texto: str = ""
    llamadas: list = field(default_factory=list)


class Provider(ABC):
    modelo = "?"

    @abstractmethod
    async def complete(self, mensajes, herramientas) -> ModelResponse:
        """Make one model request."""


class OpenAIProvider(Provider):
    def __init__(self, api_key, modelo, base_url="https://openrouter.ai/api/v1"):
        from openai import AsyncOpenAI  # Import only when this provider is selected.
        self.modelo = modelo
        self._cliente = AsyncOpenAI(api_key=api_key, base_url=base_url)

    async def complete(self, mensajes, herramientas):
        r = await self._cliente.chat.completions.create(model=self.modelo, messages=mensajes,
                                                        tools=herramientas, tool_choice="auto")
        m = r.choices[0].message
        return ModelResponse(
            texto=m.content or "",
            llamadas=[ToolCall(t.id, t.function.name, t.function.arguments or "{}")
                      for t in (m.tool_calls or [])])


