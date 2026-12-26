"""Command-line entry point. This is the only layer that reads configuration and environment variables."""
import argparse
import asyncio
import json
import sys
from datetime import date, timedelta

from alsa.browser import interactive_login
from alsa.policy import PurchasePolicy
from alsa.protocol import parse_date
from alsa.protocol.stations import StationCatalog
from storage import load_data
from errors import AlsaError


def _parser():
    p = argparse.ArgumentParser(prog="python -m cli", description="Alsa: consultar, comprar y anular billetes.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("chat", help="chat con un modelo y herramientas de Alsa")
    c.add_argument("--visible", action="store_true", help="mostrar la ventana del navegador")
    login = sub.add_parser("login", help="iniciar sesion en Alsa")
    login.add_argument("--terminal", action="store_true",
                       help="usar el formulario de terminal en lugar de abrir Chromium")
    sub.add_parser("billetes", help="listar los proximos billetes de tu cuenta")
    v = sub.add_parser("vigilar", help="vigilar un viaje y comprarlo cuando haya plaza")
    v.add_argument("origen")
    v.add_argument("destino")
    v.add_argument("fecha", help="dd/mm/aaaa")
    v.add_argument("horas", help="13:30 | 13:30,18:15 | 12:00-15:00")
    v.add_argument("--comprar", dest="comprar", action=argparse.BooleanOptionalAction,
                   default=True, help="comprar automaticamente (por defecto; usa --no-comprar para solo avisar)")
    v.add_argument("--cada", type=float, default=2, help="minutos entre comprobaciones (minimo 2)")
    v.add_argument("--cada-seg", type=int, default=None, dest="cada_seg",
                   help="segundos entre comprobaciones (minimo 30); sustituye a --cada")
    v.add_argument("--invitado", action="store_true", help="permitir comprar sin sesion iniciada")
    v.add_argument("--visible", action="store_true")
    s = sub.add_parser("sondeo", help="medir, sin sesion, a que ritmo limita Alsa")
    s.add_argument("--origen", default="caceres")
    s.add_argument("--destino", default="merida")
    s.add_argument("--fecha", default=(date.today() + timedelta(days=7)).strftime("%d/%m/%Y"))
    s.add_argument("--checks", type=int, default=4)
    s.add_argument("--niveles", default="300,180,120,90,60,45,30")
    s.add_argument("--visible", action="store_true")
    sub.add_parser("doctor", help="check installation and configuration")
    return p


async def _authenticate_if_needed(cfg):
    """Log in with environment credentials when no usable cookies remain."""
    from alsa.protocol import COOKIES_LOGIN
    from cli.composition import create_storage

    storage = create_storage(cfg)
    names = {c.get("name") for c in storage.load_cookies()}
    if set(COOKIES_LOGIN).issubset(names):
        return True
    if not (cfg.alsa_login_identifier and cfg.alsa_login_password):
        return False

    from alsa.authentication import login_from_terminal
    await asyncio.to_thread(
        login_from_terminal,
        cfg.alsa_login_identifier,
        cfg.alsa_login_password,
        storage,
    )
    return True


async def _run_chat(cfg, visible):
    from agent.confirmation import ConsoleConfirmer
    from agent.tools import build_tool_registry
    from agent.core import Agent, system_prompt
    from agent.providers import OpenAIProvider
    from cli.composition import create_service
    if not cfg.llm_api_key:
        raise SystemExit("Falta OPENROUTER_API_KEY (o LLM_API_KEY) en el entorno o en .env")
    await _authenticate_if_needed(cfg)
    servicio = create_service(cfg, headless=False if visible else None)
    confirmador = ConsoleConfirmer()
    agent = Agent(OpenAIProvider(cfg.llm_api_key, cfg.llm_model, cfg.llm_base_url),
                    build_tool_registry(servicio, servicio.catalogo.names()), servicio, confirmador)
    try:
        ok, cks = await servicio.session_status()
        print("Sesion de Alsa:", "iniciada" if ok else
              f"NO iniciada (cookies: {cks or 'ninguna'}). Ejecuta: python -m cli login")
        mensajes = [{"role": "system", "content": system_prompt(servicio.catalogo.names())}]
        print(f"Agent Alsa (modelo: {cfg.llm_model}). Escribe 'salir' para terminar.\n")
        while True:
            txt = (await confirmador.pedir("Tu: ")).strip()
            if txt.lower() in ("salir", "exit", "quit"):
                break
            if not txt:
                continue
            mensajes.append({"role": "user", "content": txt})
            try:
                print("\nAsistente:", await agent.run_turn(mensajes), "\n")
            except Exception as e:
                print(f"\n[error con el modelo] {type(e).__name__}: {e}\n")
    finally:
        await servicio.close()


def _run_login(cfg, terminal=False):
    from cli.composition import create_storage
    storage = create_storage(cfg)
    if terminal:
        import getpass
        from alsa.authentication import login_from_terminal
        identifier = input("Usuario (DNI/email): ").strip()
        password = getpass.getpass("Contraseña: ")
        login_from_terminal(identifier, password, storage)
        print("Inicio de sesión correcto. Sesión guardada en", cfg.session_path)
        return
    res = asyncio.run(interactive_login(cfg.browser_profile, storage))
    print("Cookies de login guardadas:", res or "NINGUNA (no parece que hayas iniciado sesion)")


async def _run_tickets(cfg):
    from cli.composition import create_service
    await _authenticate_if_needed(cfg)
    servicio = create_service(cfg)
    try:
        print(json.dumps(await servicio.list_my_tickets(), ensure_ascii=False, indent=1))
    except AlsaError as e:
        raise SystemExit(str(e))
    finally:
        await servicio.close()


async def _run_monitor(cfg, a):
    from notifications import Notifier
    from cli.composition import create_service
    from audit_log import create_logger
    from monitoring import parse_hours, monitor_availability
    pol = PurchasePolicy()
    await _authenticate_if_needed(cfg)
    servicio = create_service(cfg, headless=False if a.visible else None)
    log = create_logger(cfg.monitor_log_path)
    avisar = Notifier(log, cfg.telegram_token, cfg.telegram_chat)
    try:
        await servicio.resolve_stations(a.origen, a.destino)
        parse_date(a.fecha)
        encaja, hora_max = parse_hours(a.horas)
        if a.comprar:
            desc = load_data(servicio.storage.ruta_datos).get("descuento")
            if not desc:
                raise SystemExit("Con --comprar hace falta el descuento en datos.json (bloque 'descuento'), "
                                 "porque sin el el total no seria 0 EUR y no compraria nada.")
            log(f"Descuento que se aplicara: tipo {desc.get('type')} al {desc.get('percentage', 100)}%")
    except AlsaError as e:
        await servicio.close()
        raise SystemExit(str(e))
    intervalo = max(a.cada_seg, pol.suelo_monitoring_s) if a.cada_seg else max(a.cada, 2) * 60
    if intervalo < 120:
        log(f"AVISO: intervalo corto ({intervalo:g} s). Si ves errores o bloqueos espera mas solo y para tras "
            f"{pol.max_errores_monitoring} fallos seguidos, pero no abuses: prueba antes con 'sondeo'.")
    codigo = 1
    try:
        ok, _ = await servicio.session_status()
        log(f"Sesion de Alsa: {'iniciada' if ok else 'NO iniciada'}")
        if a.comprar and not ok and not a.invitado:
            raise SystemExit("Con --comprar necesitas la sesion iniciada (python -m cli login), "
                             "o usa --invitado para comprar como invitado.")
        log(f"Vigilando {a.origen} -> {a.destino} el {a.fecha} ({a.horas}) cada {intervalo / 60:g} min. "
            f"Modo: {'COMPRA AUTOMATICA' if a.comprar else 'solo aviso'}. Ctrl+C para parar.")
        codigo = await monitor_availability(servicio, a.origen, a.destino, a.fecha, encaja, hora_max, a.comprar,
                               intervalo, avisar, log, pol)
    except KeyboardInterrupt:
        log("Parado por el usuario.")
    finally:
        await servicio.close()
    return codigo


async def _run_poll(cfg, a):
    import shutil
    import tempfile
    from playwright.async_api import async_playwright
    from monitoring.polling import summarize_probe, check_request, probe_rate_limit
    from alsa.browser import Browser
    from alsa.services import AlsaService
    from storage import Storage
    pol = PurchasePolicy()
    cat = StationCatalog.from_file(cfg.stations)
    try:
        niveles = [int(x) for x in a.niveles.split(",")]
    except (ValueError, AlsaError) as e:
        raise SystemExit(f"Argumentos no validos: {e}")
    lookup_profile = tempfile.mkdtemp(prefix="alsa_station_lookup_")
    lookup_storage = Storage(lookup_profile)
    lookup_service = AlsaService(
        Browser(lookup_profile, lookup_storage, headless=not a.visible), lookup_storage, cat)
    try:
        o_id, _, d_id, _ = await lookup_service.resolve_stations(a.origen, a.destino)
    except AlsaError as e:
        raise SystemExit(f"Estaciones no validas: {e}")
    finally:
        await lookup_service.close()
        shutil.rmtree(lookup_profile, ignore_errors=True)
    if min(niveles) < pol.suelo_sondeo_s:
        raise SystemExit(f"Por prudencia no bajo de {pol.suelo_sondeo_s} s entre comprobaciones.")
    if sorted(niveles, reverse=True) != niveles:
        raise SystemExit("Los niveles deben ir de mayor a menor (se va acelerando poco a poco).")
    perfil = tempfile.mkdtemp(prefix="alsa_sondeo_")  # Fresh profile with no user session or cookies.
    try:
        async with async_playwright() as pw:
            ctx = await pw.chromium.launch_persistent_context(perfil, headless=not a.visible, locale="es-ES",
                                                              timezone_id="Europe/Madrid")
            try:
                print(f"PollingTests SIN sesion: {a.origen} -> {a.destino} el {a.fecha}. Niveles (s): {niveles}. Ctrl+C para parar.\n")
                r = await probe_rate_limit(lambda: check_request(ctx, o_id, d_id, a.fecha), niveles, a.checks)
            finally:
                await ctx.close()
    finally:
        shutil.rmtree(perfil, ignore_errors=True)
    print("\nRESULTADO:", summarize_probe(r))


def _run_diagnostics(cfg):
    """Run local checks without printing secret values."""
    def check_line(ok, texto):
        print(("[OK]    " if ok else "[FALTA] ") + texto)
    for mod in ("playwright", "openai", "dotenv", "requests"):
        try:
            __import__(mod)
            check_line(True, f"paquete {mod}")
        except ImportError:
            check_line(False, f"paquete {mod}: pip install -r requirements.txt")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            import os
            check_line(os.path.exists(pw.chromium.executable_path), "Chromium de Playwright (playwright install chromium)")
    except Exception as e:
        check_line(False, f"Chromium: {type(e).__name__}")
    try:
        n = len(StationCatalog.from_file(cfg.stations).names())
        check_line(n > 0, f"estaciones ({n}) en {cfg.stations}")
    except AlsaError as e:
        check_line(False, str(e))
    try:
        d = load_data(cfg.personal_data_path)
        check_line(True, f"datos personales en {cfg.personal_data_path}")
        check_line(bool(d.get("descuento")), "bloque 'descuento' (necesario para comprar)")
    except (AlsaError, ValueError, OSError) as e:
        check_line(False, str(e))
    from storage import Storage
    names = {c["name"] for c in Storage(cfg.data_dir).load_cookies()}
    from alsa.protocol import COOKIES_LOGIN
    check_line(all(n in names for n in COOKIES_LOGIN), "cookies de sesion guardadas (python -m cli login)")
    check_line(bool(cfg.llm_api_key), "clave del modelo (OPENROUTER_API_KEY / LLM_API_KEY)")
    check_line(bool(cfg.alsa_login_identifier and cfg.alsa_login_password),
          "credenciales Alsa (ALSA_LOGIN_IDENTIFIER / ALSA_LOGIN_PASSWORD)")
    check_line(bool(cfg.telegram_token and cfg.telegram_chat), "notifications por Telegram (opcional)")
    print(f"        log de trafico: {'ACTIVO en ' + str(cfg.traffic) if cfg.traffic else 'desactivado (ALSA_TRAFFIC=1)'}")
    print(f"        carpeta de datos: {cfg.data_dir}")


def main(argv=None):
    from dotenv import load_dotenv
    from cli.config import Config
    load_dotenv()
    a = _parser().parse_args(argv)
    cfg = Config.from_environment()
    try:
        if a.cmd == "doctor":
            return _run_diagnostics(cfg) or 0
        if a.cmd == "chat":
            asyncio.run(_run_chat(cfg, a.visible))
        elif a.cmd == "login":
            _run_login(cfg, a.terminal)
        elif a.cmd == "billetes":
            asyncio.run(_run_tickets(cfg))
        elif a.cmd == "vigilar":
            return asyncio.run(_run_monitor(cfg, a))
        elif a.cmd == "sondeo":
            asyncio.run(_run_poll(cfg, a))
    except KeyboardInterrupt:
        print("\nParado.")
        return 130
    return 0
