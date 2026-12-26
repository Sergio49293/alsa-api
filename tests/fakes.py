"""Test doubles that never access the network, browser, or payment flows."""
from agent.confirmation import Confirmer
from agent.providers import ToolCall, Provider, ModelResponse


class ScriptedConfirmer(Confirmer):
    """Respond with a fixed word and remember the confirmation prompts shown."""
    def __init__(self, respuesta):
        self.respuesta, self.vistos = respuesta, []

    async def confirm(self, titulo, lineas, palabra):
        self.vistos.append((titulo, lineas, palabra))
        return self.respuesta.strip() == palabra


class ScriptedProvider(Provider):
    modelo = "falso"

    def __init__(self, respuestas):
        self.respuestas, self.llamadas = list(respuestas), []

    async def complete(self, mensajes, herramientas):
        self.llamadas.append(([dict(m) for m in mensajes], len(herramientas)))
        return self.respuestas.pop(0)


def tool_call(nombre, argumentos="{}", id="c1"):
    return ModelResponse(llamadas=[ToolCall(id, nombre, argumentos)])


class FakeService:
    """Imitate AlsaService and record which methods were called."""
    def __init__(self, pendientes=None, sesion=True):
        self.pendientes, self.sesion, self.llamado = pendientes or {}, sesion, []

    def pending_summary(self, pid, tipo=None):
        r = self.pendientes.get(pid)
        return r["resumen"] if r and (not tipo or r["tipo"] == tipo) else None

    async def session_status(self):
        return self.sesion, []

    async def search_journeys(self, *a):
        self.llamado.append(("search_journeys", a))
        return {"viajes": []}

    async def confirm_purchase(self, pid):
        self.llamado.append(("confirm_purchase", pid))
        return {"comprado": True}

    async def confirm_cancellation(self, pid):
        self.llamado.append(("confirm_cancellation", pid))
        return {"anulado": True}


