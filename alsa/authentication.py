"""Alsa login through the JSON resource observed in the browser.

Uses browser cookies, not command-line credentials, to handle the anti-bot login flow."""
from urllib.parse import urlencode

import requests

from alsa.protocol import BASE, COOKIES_LOGIN
from errors import AlsaError

_PORTLET = "com_babel_alsa_alsaplus_AlsaplusAuthLoginPortlet_INSTANCE_linkMenuLoginForm"
_LOGIN_URL = BASE + "/home?" + urlencode({
    "p_p_id": _PORTLET,
    "p_p_lifecycle": "2",
    "p_p_state": "normal",
    "p_p_mode": "view",
    "p_p_resource_id": "loginPasswordResource",
    "p_p_cacheability": "cacheLevelPage",
})


def _playwright_cookies(cookie_jar):
    """Keep only cookie attributes required by Playwright."""
    cookies = []
    for cookie in cookie_jar:
        if "alsa.es" not in (cookie.domain or ""):
            continue
        rest = getattr(cookie, "_rest", {})
        item = {
            "name": cookie.name,
            "value": cookie.value,
            "domain": cookie.domain,
            "path": cookie.path or "/",
            "secure": bool(cookie.secure),
            "httpOnly": any(str(k).lower() == "httponly" for k in rest),
        }
        if cookie.expires is not None:
            item["expires"] = cookie.expires
        same_site = next((v for k, v in rest.items() if str(k).lower() == "samesite"), None)
        if same_site:
            normalized = str(same_site).capitalize()
            if normalized in ("Strict", "Lax", "None"):
                item["sameSite"] = normalized
        cookies.append(item)
    return cookies


def login_from_terminal(identifier, password, storage):
    """Sign in and save cookies in the project's local storage."""
    if not identifier or not password:
        raise AlsaError("El usuario y la contraseña no pueden estar vacíos.")
    try:
        with requests.Session() as session:
            session.headers.update({"Accept-Language": "es-ES,es;q=0.9"})
            home = session.get(BASE + "/", timeout=30)
            home.raise_for_status()
            response = session.post(
                _LOGIN_URL,
                json={"identifier": identifier, "password": password},
                headers={
                    "Accept": "application/json, text/plain, */*",
                    "Origin": BASE,
                    "Referer": BASE + "/",
                },
                timeout=30,
            )
            result = response.json()
            cookies = _playwright_cookies(session.cookies)
    except requests.exceptions.JSONDecodeError:
        raise AlsaError(
            f"Alsa respondió con una página inesperada (HTTP {response.status_code}). "
            "Puede haber una verificación o protección activa; prueba `python -m cli login` "
            "para iniciar sesión con navegador."
        ) from None
    except requests.RequestException as exc:
        raise AlsaError(f"No se pudo conectar con Alsa ({type(exc).__name__}).") from None
    except ValueError:
        raise AlsaError(
            f"Alsa respondió con una página inesperada (HTTP {response.status_code}). "
            "Puede haber una verificación o protección activa; prueba `python -m cli login` "
            "para iniciar sesión con navegador."
        ) from None

    if not isinstance(result, dict) or result.get("status") != "success":
        raise AlsaError(
            f"Alsa no confirmó el inicio de sesión (HTTP {response.status_code}). "
            "Comprueba los datos o usa `python -m cli login` con navegador."
        )

    present = {cookie["name"] for cookie in cookies}
    if not set(COOKIES_LOGIN).issubset(present):
        raise AlsaError(
            "Alsa respondió correctamente, pero no entregó todas las cookies de sesión esperadas. "
            "No se guardó la sesión; prueba el login con navegador."
        )
    storage.save_cookies(cookies)
    return True


