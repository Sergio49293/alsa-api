"""Probe Alsa request limits without a login session. Increase request frequency gradually.

Use this to choose a reasonable interval for availability monitoring."""
import asyncio
import random
import time

from alsa.protocol import BASE, journey_search_url
from alsa.browser import get_auth_token

NIVELES_DEFECTO = [300, 180, 120, 90, 60, 45, 30]
ESTADOS_LIMITE = (403, 429, 503)
TEXTOS_BLOQUEO = ("incapsula incident", "request unsuccessful", "access denied", "captcha",
                  "are you a human", "too many requests", "unusual traffic")


async def check_request(ctx, o_id, d_id, fecha):
    """Run one request check and return its status, elapsed time, states, and limit reason."""
    page = await ctx.new_page()
    estados = []
    page.on("response", lambda r: estados.append(r.status)
            if r.url.startswith(BASE) and r.request.resource_type in ("document", "xhr", "fetch") else None)
    t0 = time.time()
    res = {"ok": False, "estados": estados, "explicito": False, "motivo": ""}
    try:
        await page.goto(BASE + "/", wait_until="domcontentloaded", timeout=45000)
        token = await get_auth_token(page)
        if not token:
            cuerpo = (await page.content()).lower()
            bloqueo = any(t in cuerpo for t in TEXTOS_BLOQUEO)
            res.update(motivo="sin p_auth" + (" (pagina de bloqueo)" if bloqueo else ""), explicito=bloqueo)
            return res
        async with page.expect_response(
                lambda r: "GetJourneyListResource" in r.url and "journeyDirection=I" in r.url, timeout=45000) as info:
            await page.goto(journey_search_url(token, o_id, d_id, fecha), wait_until="domcontentloaded", timeout=45000)
        resp = await info.value
        res["ok"] = resp.status == 200
        if not res["ok"]:
            res["motivo"] = f"lista de viajes con estado {resp.status}"
    except Exception as e:
        res["motivo"] = type(e).__name__
    finally:
        res["segundos"] = round(time.time() - t0, 1)
        if any(s in ESTADOS_LIMITE for s in estados):
            res["explicito"] = True
            res["ok"] = False
            res["motivo"] = f"estados HTTP {sorted({s for s in estados if s in ESTADOS_LIMITE})}"
        try:
            await page.close()
        except Exception:
            pass
    return res


async def probe_rate_limit(chequeo, niveles, checks, dormir=asyncio.sleep, log=print):
    """Summarize the probe limit, last successful interval, first failure, and check count."""
    fallos = 0
    n = 0
    ultimo_bueno = None
    for nivel in niveles:
        log(f"--- nivel: una comprobacion cada {nivel} s ({checks} comprobaciones) ---")
        for i in range(checks):
            r = await chequeo()
            n += 1
            estado = "OK" if r["ok"] else f"FALLO ({r['motivo']})"
            log(f"  #{n} [{nivel}s] {estado} - {r.get('segundos', '?')} s")
            if r["ok"]:
                fallos = 0
            else:
                fallos += 1
                if r["explicito"] or fallos >= 2:
                    return {"limite": True, "ultimo_bueno": ultimo_bueno, "fallo_en": nivel, "comprobaciones": n}
            if i < checks - 1 or nivel != niveles[-1]:
                await dormir(nivel * random.uniform(0.9, 1.1))
        if fallos == 0:
            ultimo_bueno = nivel
    return {"limite": False, "ultimo_bueno": ultimo_bueno, "fallo_en": None, "comprobaciones": n}


def summarize_probe(r):
    if r["limite"]:
        bueno = r["ultimo_bueno"]
        base = f"Se detecto limitacion o bloqueo al consultar cada {r['fallo_en']} s. "
        if bueno:
            return base + (f"El ultimo ritmo sin problemas fue cada {bueno} s; usa al menos "
                           f"{max(2 * bueno, 120)} s en monitor_availability (--cada-seg {max(2 * bueno, 120)}).")
        return base + "Ni el primer nivel funciono: espera un buen rato, mira si alsa.es abre en tu navegador y no repitas la prueba enseguida."
    sug = max(60, (r["ultimo_bueno"] or 300))
    return (f"No se detecto limitacion hasta consultar cada {r['ultimo_bueno']} s, en {r['comprobaciones']} comprobaciones. "
            f"Eso no garantiza que sea seguro durante dias; yo usaria {max(sug, 120)} s o mas (--cada-seg {max(sug, 120)}).")


