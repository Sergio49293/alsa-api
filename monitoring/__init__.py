"""Check journey availability periodically and optionally purchase one available ticket.

This layer receives the Alsa service, a notification callback, and a logger. It does not implement
the website protocol or notification transport."""
import asyncio
import random
from datetime import datetime

from alsa.policy import PurchasePolicy
from alsa.protocol import parse_date
from errors import AlsaError

FATALES = ("descuento no es valido", "Falta datos.json", "datos.json: falta")  # Retrying cannot fix these errors.
TRANSITORIOS = ("No hay journey a las", "no esta a la venta")  # A seat can disappear between requests; keep monitoring.


def parse_hours(txt):
    """Parse a single time, comma-separated times, or a time range."""
    def ok(h):
        try:
            datetime.strptime(h, "%H:%M")
        except ValueError:
            raise AlsaError(f"Hora no valida: '{h}' (usa HH:MM)")
        return h
    if "-" in txt:
        a, b = [ok(x.strip()) for x in txt.split("-", 1)]
        return (lambda h: a <= h <= b), b
    lista = [ok(x.strip()) for x in txt.split(",") if x.strip()]
    return (lambda h: h in lista), max(lista)


async def monitor_availability(servicio, origen, destino, fecha, encaja, hora_max, comprar, intervalo_s, avisar, log,
                  politica=None, dormir=asyncio.sleep, ahora=datetime.now):
    politica = politica or PurchasePolicy()
    f = parse_date(fecha)
    limite = datetime.strptime(f"{f.strftime('%Y-%m-%d')} {hora_max}", "%Y-%m-%d %H:%M")
    maximo = politica.max_errores_monitoring
    errores = 0
    intento = 0
    while True:
        if ahora() > limite:
            avisar(f"El journey de las {hora_max} del {fecha} ya ha pasado sin conseguir billete. Dejo de monitor_availability.")
            return 5
        intento += 1
        try:
            r = await servicio.search_journeys(origen, destino, fecha)
            errores = 0
            salidas = [v for v in r["viajes"] if encaja(v["salida"])]
            libres = [v for v in salidas if v["a_la_venta"]]
            agotados = [v for v in salidas if not v["a_la_venta"]]
            detalle = f" (agotado: {agotados[0].get('aviso') or 'no a la venta'})" if agotados and not libres else ""
            log(f"#{intento}: {len(r['viajes'])} viajes ese dia; "
                f"{len(salidas)} en tu horario; {len(libres)} a la venta{detalle}")
            if libres:
                elegido = min(libres, key=lambda v: v["salida"])
                if not comprar:
                    avisar(f"HAY PLAZA: {r['ruta']} el {fecha} a las {elegido['salida']} "
                           f"({elegido['precio_eur']} EUR). Modo aviso: no compro.")
                    return 2
                res = await servicio.prepare_purchase(origen, destino, fecha, elegido["salida"])
                if not res["se_puede_comprar"]:
                    motivo = res.get("aviso") or ("ya lo compraste" if res.get("ya_comprado") else "motivo desconocido")
                    avisar(f"HAY PLAZA a las {elegido['salida']} pero NO compro: {motivo}.")
                    return 2
                out = await servicio.confirm_purchase(res["id_compra"])
                if out.get("comprado"):
                    avisar(f"COMPRADO: {res['ruta']} el {fecha} a las {res['salida']}. "
                           f"Localizador: {out.get('localizador') or '(mira tu email)'}")
                    return 0
                avisar("No pude confirm la compra. REVISA tu email y tu cuenta antes de repetir. "
                       "No vuelvo a intentarlo.")
                return 3
        except AlsaError as e:
            if any(t in str(e) for t in TRANSITORIOS):
                log(f"#{intento}: la plaza desaparecio antes de comprar ({e}). Sigo vigilando.")
            elif any(t.lower() in str(e).lower() for t in FATALES):
                avisar(f"Error que no se arregla reintentando, dejo de monitor_availability: {e}")
                return 4
            else:
                errores += 1
                log(f"#{intento}: error {errores}/{maximo}: {e}")
        except Exception as e:
            errores += 1
            log(f"#{intento}: fallo {errores}/{maximo}: {type(e).__name__}: {e}")
        if errores >= maximo:
            avisar(f"{maximo} fallos seguidos; dejo de monitor_availability. Mira monitor_availability.log.")
            return 4
        espera = intervalo_s * (1 + min(errores, 3)) if errores else intervalo_s
        await dormir(espera * random.uniform(0.9, 1.1))


