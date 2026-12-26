"""Pure request builders for Alsa URLs, identifiers, and payloads.

No network calls are made here."""
from datetime import datetime
from urllib.parse import urlencode

from errors import AlsaError

BASE = "https://www.alsa.es"
PID = "com_babel_alsa_espania_purchase_web_PurchasePortlet"      # Purchase portlet.
PRIV = f"_{PID}_priv_r_p_"
GESTION = BASE + "/gestion-de-billetes/cambios-y-anulaciones"
APID = "AmendmentPortlet_WAR_Alsaportlet"                         # Change and Cancellation portlet.
TICKET_PID = "com_babel_alsa_ticketmanager_TicketManagerPortlet_INSTANCE_q60h3kVZnrte"
RECURSO_INFO = "com_babel_alsa_ticketmanager_jsonGetTicketDataResourceCommand"
PASAJEROS = {"joven": 4}                                          # passengerType-N parameter used by journey search.
COOKIES_LOGIN = ("CDNUM", "VALTOK", "BPKEYACC")                   # Present only during a logged-in session.
FORMATO_FECHA = "%d/%m/%Y"


def parse_date(t):
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(t).strip(), fmt)
        except ValueError:
            pass
    raise AlsaError("Fecha no valida: usa dd/mm/aaaa o aaaa-mm-dd")


def action_url(accion, token):
    """Build a purchase form action URL."""
    q = {"p_p_id": PID, "p_p_lifecycle": "1", "p_p_state": "normal", "p_p_mode": "view",
         f"_{PID}_javax.portlet.action": accion, "p_auth": token}
    return f"{BASE}/checkout?{urlencode(q)}"


def resource_url(recurso, extra=None, paso3=False):
    """Build a purchase AJAX resource URL, including step-three parameters when requested."""
    q = {"p_p_id": PID, "p_p_lifecycle": "2", "p_p_state": "normal", "p_p_mode": "view",
         "p_p_resource_id": recurso, "p_p_cacheability": "cacheLevelPage"}
    if paso3:
        q[PRIV + "mvcRenderCommandName"] = "Step3Render"
        q[PRIV + "javax.portlet.action"] = "Step3Action"
        q[PRIV + "p_p_lifecycle"] = "1"
    q.update(extra or {})
    return f"{BASE}/checkout?{urlencode(q)}"


def journey_search_url(token, origen_id, destino_id, fecha):
    """Build a one-way journey search URL for one young passenger."""
    q = {"p_p_id": PID, "p_p_lifecycle": "1", "p_p_state": "normal", "p_p_mode": "view",
         f"_{PID}_javax.portlet.action": "SearchJourneysAction", "p_auth": token, "alsaspam": "",
         "originStationId": origen_id, "destinationStationId": destino_id, "departureDate": fecha,
         "returnDate": "", "seats": "1", "promoCode": "", "youngPromoCode": "",
         "travelType": "OUTWARD", "employee": "false", f"passengerType-{PASAJEROS['joven']}": "1"}
    return f"{BASE}/checkout?{urlencode(q)}"


def ticket_info_url():
    """Build the ticket-detail resource URL."""
    return f"{BASE}/info?" + urlencode({
        "p_p_id": TICKET_PID, "p_p_lifecycle": "2", "p_p_state": "normal", "p_p_mode": "view",
        "p_p_resource_id": RECURSO_INFO, "p_p_cacheability": "cacheLevelPage"})


def find_ticket_url(token):
    """Build the Change and Cancellation ticket-search URL."""
    q = {"p_p_id": APID, "p_p_lifecycle": "1", "p_p_state": "normal", "p_p_mode": "view",
         f"_{APID}_javax.portlet.action": "searchTicketAction", "p_auth": token}
    return f"{GESTION}?{urlencode(q)}"


def ticket_search_fields(localizador, documento):
    """Return ticket-search form fields without the portlet prefix."""
    return {"searchType": "1", "locator": localizador, "nif": documento, "digits": "", "personalid": "",
            "creditfindby": "1", "searchdate": "", "ccard": "", "niforpassport2": "",
            "walletFindBy": "1", "searchdate2": ""}


def payment_payload(d):
    """Build the ProcessPaymentAction payload from passenger data."""
    info = {"name": d["nombre"], "surname": d["apellidos"],
            "document": {"documentType": {"documentType": 1, "documentDescription": "DNI español"},
                         "documentNumber": d["documento"]}}
    return {
        "contactData": {"selectedPaxIndex": 0, "personalInfo": info, "email": d["email"],
                        "sendSMS": False, "sendWhatsapp": False,
                        "phone": {"interDiallingCode": {"countryCode": "ES", "description": "España",
                                                        "diallingCode": "+34"},
                                  "phoneNumber": d["telefono"]}},
        "paymentData": {"mainPaymentMethodId": "8", "supplementaryPaymentMethodId": "",
                        "googlePayToken": None, "saveCreditCardToken": False,
                        "useCreditCardToken": False, "savePaypalToken": False,
                        "usePaypalToken": False, "paypalPayLater": False},
        "passengerDataArray": [{"paxIndex": 0, "giveData": True, "personalInfo": info}],
    }


def discount_payload(d):
    """Build the discount resource payload, or return None when no discount is configured."""
    desc = d.get("descuento")
    if not desc:
        return None
    return {"passengerIndex": 0, "appliedDiscountsToCancel": [],
            "passengerDiscountData": {"type": str(desc["type"]),
                                      "accumulative": desc.get("accumulative", "N"),
                                      "percentage": desc.get("percentage", 100)},
            "extraPassengerDiscountData": {"name": d["nombre"], "surname": d["apellidos"],
                                           "documentNumber": d["documento"]}}


