"""Tools an agent can request from the Alsa service.

This registry is the app's public agent API (README.md, D-006). The chat uses it today; an
orchestrator or MCP/HTTP server can use it later.

Each tool declares its risk:
    READ_ONLY      does not change anything outside the app (search, list, view).
    PREPARATION    prepares an operation without executing it.
    IRREVERSIBLE   purchases or cancels; always needs independent local confirmation.

Irreversible tools run only after the user enters the exact confirmation word. Errors are returned
as {"error": ...} for the model and do not crash the chat."""
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from errors import AlsaError

READ_ONLY, PREPARATION, IRREVERSIBLE = "read_only", "preparation", "irreversible"


@dataclass
class ConfirmationPrompt:
    palabra: str                 # Word the user must enter: COMPRAR / ANULAR.
    arg_id: str                  # Argument that identifies the prepared operation.
    tipo: str                    # "compra" | "anulacion" (kept separate from other operations).
    titulo: str
    inexistente: str             # Error returned when the proposal is missing or expired.
    rechazo: dict                # Result returned when the user declines.
    lineas: Callable[[Any, dict], Awaitable[list]]   # (service, summary) -> lines to display.


@dataclass
class Tool:
    nombre: str
    descripcion: str
    parametros: dict
    risk_level: str
    execute: Callable[[dict], Awaitable[Any]]
    confirmacion: Optional[ConfirmationPrompt] = None


def _object_schema(props, requeridos):
    return {"type": "object", "properties": props, "required": requeridos}


class ToolRegistry:
    def __init__(self, herramientas):
        self._h = {h.nombre: h for h in herramientas}
        for h in self._h.values():  # Safety invariant: every irreversible tool needs confirmation.
            if h.risk_level == IRREVERSIBLE and h.confirmacion is None:
                raise ValueError(f"{h.nombre}: una herramienta irreversible necesita ConfirmationPrompt")

    def names(self):
        return list(self._h)

    def risk_level(self, nombre):
        return self._h[nombre].risk_level

    def schemas(self):
        """Return tools in OpenAI function-calling format."""
        return [{"type": "function", "function": {"name": h.nombre, "description": h.descripcion,
                                                  "parameters": h.parametros}} for h in self._h.values()]

    async def execute(self, nombre, args, servicio, confirmador):
        try:
            h = self._h.get(nombre)
            if not h:
                return {"error": f"Tool desconocida: {nombre}"}
            c = h.confirmacion
            if c:
                res = servicio.pending_summary(args.get(c.arg_id), c.tipo)
                if not res:
                    return {"error": c.inexistente}
                if not await confirmador.confirm(c.titulo, await c.lineas(servicio, res), c.palabra):
                    return c.rechazo
            return await h.execute(args)
        except AlsaError as e:
            return {"error": str(e)}
        except Exception as e:  # Keep network and Playwright failures from crashing the chat.
            return {"error": f"{type(e).__name__}: {e}"}


async def _purchase_confirmation_lines(servicio, res):
    ok, _ = await servicio.session_status()
    out = []
    if not ok:
        out.append("AVISO: no hay sesion iniciada; la compra iria como invitado (no saldra en tu cuenta).")
    out.append(f"{res['ruta']} | {res['fecha']} {res['salida']} -> {res['llegada']} | total {res['total_a_pagar_eur']} EUR")
    return out


async def _cancellation_confirmation_lines(servicio, res):
    return [f"{res['localizador']} | {res['trayecto']} | {res['fecha']} {res['hora']} | "
            f"devolucion {res['importe_a_devolver_eur']} EUR"]


def build_tool_registry(servicio, nombres_estaciones):
    s = servicio
    ejemplos = ", ".join(nombres_estaciones)
    ruta = {
        "origen": {"type": "string", "description": f"Alsa station name; examples: {ejemplos}"},
        "destino": {"type": "string", "description": f"Alsa station name; examples: {ejemplos}"},
    }
    return ToolRegistry([
        Tool(
            "search_journeys",
            "Busca los viajes de autobus Alsa entre dos estaciones en una fecha. Devuelve salida, llegada, precio y si esta a la venta.",
            _object_schema({**ruta, "fecha": {"type": "string", "description": "dd/mm/aaaa"}}, ["origen", "destino", "fecha"]),
            READ_ONLY, lambda a: s.search_journeys(a["origen"], a["destino"], a["fecha"])),
        Tool(
            "search_weekend",
            "Busca viajes el viernes, sabado y domingo de un fin de semana. Pasa la fecha del viernes (dd/mm/aaaa).",
            _object_schema({**ruta, "viernes": {"type": "string", "description": "fecha del viernes, dd/mm/aaaa"}},
                 ["origen", "destino", "viernes"]),
            READ_ONLY, lambda a: s.search_weekend(a["origen"], a["destino"], a["viernes"])),
        Tool(
            "prepare_purchase",
            "Prepara la compra de UN journey concreto SIN comprarlo y devuelve el resumen y un id_compra. Usa la hora de salida exacta que devolvio search_journeys.",
            _object_schema({**ruta, "fecha": {"type": "string", "description": "dd/mm/aaaa"},
                  "hora": {"type": "string", "description": "HH:MM, hora de salida exacta"}},
                 ["origen", "destino", "fecha", "hora"]),
            PREPARATION, lambda a: s.prepare_purchase(a["origen"], a["destino"], a["fecha"], a["hora"])),
        Tool(
            "confirm_purchase",
            "Compra el journey preparado. Solo llamala si el usuario ha dicho claramente que quiere comprar ESE journey. El programa pedira una confirmacion final al usuario por teclado.",
            _object_schema({"id_compra": {"type": "string"}}, ["id_compra"]),
            IRREVERSIBLE, lambda a: s.confirm_purchase(a["id_compra"]),
            ConfirmationPrompt("COMPRAR", "id_compra", "compra", "CONFIRMACION",
                         "Esa compra no existe o ha caducado. Vuelve a prepararla.",
                         {"comprado": False, "motivo": "El usuario no confirmo en el teclado."}, _purchase_confirmation_lines)),
        Tool(
            "list_tickets",
            "Lista TODOS los proximos billetes de la cuenta de Alsa del usuario (los de 'Mis proximos viajes' de la web), comprados con este programa o no. Devuelve por localizador los tramos proximos y el detalle (fecha, salida, llegada, asiento, tarifa).",
            {"type": "object", "properties": {}}, READ_ONLY, lambda a: s.list_my_tickets()),
        Tool(
            "get_ticket",
            "Consulta en Alsa el estado de un billete por su localizador (numero de billete, trayecto, fecha, hora, si se puede anular o ya esta anulado). El documento lo pone el programa.",
            _object_schema({"localizador": {"type": "string"}}, ["localizador"]),
            READ_ONLY, lambda a: s.get_ticket(a["localizador"])),
        Tool(
            "prepare_cancellation",
            "Prepara la ANULACION de un billete SIN anularlo y devuelve el resumen (importe a devolver) y un id_anulacion. 'posicion' es el campo pos que devolvio get_ticket (normalmente 0).",
            _object_schema({"localizador": {"type": "string"}, "posicion": {"type": "string"}}, ["localizador"]),
            PREPARATION, lambda a: s.prepare_cancellation(a["localizador"], a.get("posicion", "0") or "0")),
        Tool(
            "confirm_cancellation",
            "Anula el billete preparado. IRREVERSIBLE. Solo llamala si el usuario ha dicho claramente que quiere anular ESE billete. El programa pedira una confirmacion final por teclado.",
            _object_schema({"id_anulacion": {"type": "string"}}, ["id_anulacion"]),
            IRREVERSIBLE, lambda a: s.confirm_cancellation(a["id_anulacion"]),
            ConfirmationPrompt("ANULAR", "id_anulacion", "anulacion", "CONFIRMACION DE ANULACION (no se puede deshacer)",
                         "Esa anulacion no existe o ha caducado. Vuelve a prepararla.",
                         {"anulado": False, "motivo": "El usuario no confirmo en el teclado."}, _cancellation_confirmation_lines)),
    ])



