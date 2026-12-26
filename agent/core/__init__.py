"""Model-to-tool orchestration, independent of Alsa and any specific model."""
import json
from datetime import date

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MAX_PASOS = 8


def system_prompt(nombres_estaciones, hoy=None):
    hoy = hoy or date.today()
    return (
        "Eres un asistente que ayuda a consultar y comprar billetes de autobus de Alsa entre cualquier estación disponible. "
        f"Algunos ejemplos conocidos son: {', '.join(nombres_estaciones)}. Responde en español, breve y claro.\n"
        f"Hoy es {DIAS[hoy.weekday()]} {hoy.strftime('%d/%m/%Y')}.\n"
        "Reglas:\n"
        "- Nunca inventes horarios ni precios: usa siempre las herramientas.\n"
        "- 'Este finde' o 'el finde' = viernes, sabado y domingo proximos (si hoy es sabado o domingo, el actual).\n"
        "- Si falta un dato (que dia, que hora, que ruta) o hay varias opciones, pregunta antes de comprar.\n"
        "- Para comprar: 1) prepare_purchase con la hora exacta; 2) ensena el resumen al usuario y pregunta si lo compra; "
        "3) solo si el usuario dice claramente que si, llama a confirm_purchase.\n"
        "- Si el total no es 0,00 EUR o se_puede_comprar es false, NO se puede comprar: explicaselo.\n"
        "- Para anular: 1) get_ticket si hace falta; 2) prepare_cancellation; 3) ensena el resumen (trayecto, fecha, importe a devolver) "
        "y pregunta si lo anula; 4) solo si el usuario dice claramente que si, llama a confirm_cancellation. Anular no se puede deshacer.\n"
        "- Si el usuario pide varios billetes o anulaciones, hazlos uno a uno, con confirmacion de cada uno.\n"
        "- La duracion no esta disponible; no la menciones."
    )


class Agent:
    def __init__(self, proveedor, registro, servicio, confirmador, salida=print, max_pasos=MAX_PASOS):
        self.proveedor, self.registro, self.servicio = proveedor, registro, servicio
        self.confirmador, self.salida, self.max_pasos = confirmador, salida, max_pasos

    async def run_turn(self, mensajes):
        """Process an appended user message until the model responds with text."""
        for _ in range(self.max_pasos):
            r = await self.proveedor.complete(mensajes, self.registro.schemas())
            entrada = {"role": "assistant", "content": r.texto or ""}
            if r.llamadas:
                entrada["tool_calls"] = [{"id": t.id, "type": "function",
                                          "function": {"name": t.nombre, "arguments": t.argumentos}}
                                         for t in r.llamadas]
            mensajes.append(entrada)
            if not r.llamadas:
                return r.texto or ""
            for t in r.llamadas:
                try:
                    args = json.loads(t.argumentos or "{}")
                except json.JSONDecodeError:
                    args = {}
                self.salida(f"  [herramienta] {t.nombre}({', '.join(f'{k}={v}' for k, v in args.items())})")
                res = await self.registro.execute(t.nombre, args, self.servicio, self.confirmador)
                mensajes.append({"role": "tool", "tool_call_id": t.id,
                                 "content": json.dumps(res, ensure_ascii=False)})
        return "(Demasiados pasos seguidos; reformula la peticion.)"


