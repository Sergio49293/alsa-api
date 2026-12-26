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
    p = argparse.ArgumentParser(prog="python -m cli", description="Search Alsa journeys and manage tickets.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("chat", help="chat with an AI model and Alsa tools")
    c.add_argument("--visible", action="store_true", help="show the browser window")
    login = sub.add_parser("login", help="sign in to Alsa")
    login.add_argument("--terminal", action="store_true",
                       help="use the terminal form instead of opening Chromium")
    sub.add_parser("tickets", help="list the upcoming tickets in your account")
    v = sub.add_parser("monitor", help="monitor a journey and buy a ticket when a seat is available")
    v.add_argument("origin")
    v.add_argument("destination")
    v.add_argument("date", help="dd/mm/yyyy")
    v.add_argument("hours", help="13:30 | 13:30,18:15 | 12:00-15:00")
    v.add_argument("--buy", action=argparse.BooleanOptionalAction,
                   default=True, help="buy automatically (default; use --no-buy to only send alerts)")
    v.add_argument("--interval-minutes", type=float, default=2, help="minutes between checks (minimum 2)")
    v.add_argument("--interval-seconds", type=int, default=None,
                   help="seconds between checks (minimum 30); overrides --interval-minutes")
    v.add_argument("--guest", action="store_true", help="allow buying without a signed-in session")
    v.add_argument("--visible", action="store_true", help="show the browser window")
    s = sub.add_parser("probe", help="measure Alsa's request rate limit without a signed-in session")
    s.add_argument("--origin", default="caceres")
    s.add_argument("--destination", default="merida")
    s.add_argument("--date", default=(date.today() + timedelta(days=7)).strftime("%d/%m/%Y"))
    s.add_argument("--checks", type=int, default=4)
    s.add_argument("--levels", default="300,180,120,90,60,45,30")
    s.add_argument("--visible", action="store_true", help="show the browser window")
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
        await servicio.resolve_stations(a.origin, a.destination)
        parse_date(a.date)
        encaja, hora_max = parse_hours(a.hours)
        if a.buy:
            desc = load_data(servicio.storage.ruta_datos).get("descuento")
            if not desc:
                raise SystemExit("--buy requires the discount in data.json (the 'descuento' section); "
                                 "without it the total would not be EUR 0 and no purchase would be made.")
            log(f"Descuento que se aplicara: tipo {desc.get('type')} al {desc.get('percentage', 100)}%")
    except AlsaError as e:
        await servicio.close()
        raise SystemExit(str(e))
    intervalo = max(a.interval_seconds, pol.suelo_monitoring_s) if a.interval_seconds else max(a.interval_minutes, 2) * 60
    if intervalo < 120:
        log(f"AVISO: intervalo corto ({intervalo:g} s). Si ves errores o bloqueos espera mas solo y para tras "
            f"{pol.max_errores_monitoring} consecutive failures; try 'probe' first.")
    codigo = 1
    try:
        ok, _ = await servicio.session_status()
        log(f"Sesion de Alsa: {'iniciada' if ok else 'NO iniciada'}")
        if a.buy and not ok and not a.guest:
            raise SystemExit("--buy requires a signed-in session (python -m cli login), "
                             "or use --guest to buy as a guest.")
        log(f"Monitoring {a.origin} -> {a.destination} on {a.date} ({a.hours}) every {intervalo / 60:g} min. "
            f"Mode: {'AUTOMATIC PURCHASE' if a.buy else 'alerts only'}. Press Ctrl+C to stop.")
        codigo = await monitor_availability(servicio, a.origin, a.destination, a.date, encaja, hora_max, a.buy,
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
        niveles = [int(x) for x in a.levels.split(",")]
    except (ValueError, AlsaError) as e:
        raise SystemExit(f"Argumentos no validos: {e}")
    lookup_profile = tempfile.mkdtemp(prefix="alsa_station_lookup_")
    lookup_storage = Storage(lookup_profile)
    lookup_service = AlsaService(
        Browser(lookup_profile, lookup_storage, headless=not a.visible), lookup_storage, cat)
    try:
        o_id, _, d_id, _ = await lookup_service.resolve_stations(a.origin, a.destination)
    except AlsaError as e:
        raise SystemExit(f"Estaciones no validas: {e}")
    finally:
        await lookup_service.close()
        shutil.rmtree(lookup_profile, ignore_errors=True)
    if min(niveles) < pol.suelo_sondeo_s:
        raise SystemExit(f"Por prudencia no bajo de {pol.suelo_sondeo_s} s entre comprobaciones.")
    if sorted(niveles, reverse=True) != niveles:
        raise SystemExit("Probe levels must be in descending order so the interval gradually decreases.")
    perfil = tempfile.mkdtemp(prefix="alsa_sondeo_")  # Fresh profile with no user session or cookies.
    try:
        async with async_playwright() as pw:
            ctx = await pw.chromium.launch_persistent_context(perfil, headless=not a.visible, locale="es-ES",
                                                              timezone_id="Europe/Madrid")
            try:
                print(f"Rate limit probe without a session: {a.origin} -> {a.destination} on {a.date}. "
                      f"Levels (seconds): {niveles}. Press Ctrl+C to stop.\n")
                r = await probe_rate_limit(lambda: check_request(ctx, o_id, d_id, a.date), niveles, a.checks)
            finally:
                await ctx.close()
    finally:
        shutil.rmtree(perfil, ignore_errors=True)
    print("\nRESULT:", summarize_probe(r))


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
        elif a.cmd == "tickets":
            asyncio.run(_run_tickets(cfg))
        elif a.cmd == "monitor":
            return asyncio.run(_run_monitor(cfg, a))
        elif a.cmd == "probe":
            asyncio.run(_run_poll(cfg, a))
    except KeyboardInterrupt:
        print("\nParado.")
        return 130
    return 0
