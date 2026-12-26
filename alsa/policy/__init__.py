"""Central purchase safety rules.

Purchases are allowed only when the total is exactly EUR 0.00. Card payments are not implemented,
and the app blocks duplicate purchases."""
from dataclasses import dataclass


@dataclass(frozen=True)
class PurchasePolicy:
    solo_gratis: bool = True            # Require a total of exactly EUR 0.00.
    evitar_duplicados: bool = True      # Do not repurchase a journey already bought by this app.
    caducidad_propuesta_s: int = 12 * 60  # Alsa sessions expire after 15 minutes; keep a three-minute margin.
    max_errores_monitoring: int = 5
    suelo_monitoring_s: int = 30        # Minimum interval between monitoring checks.
    suelo_sondeo_s: int = 20            # Minimum interval between polling checks.

    def is_total_allowed(self, total):
        """Return whether the total is allowed for purchase."""
        if total is None:
            return False
        return total == 0.0 if self.solo_gratis else True

    def evaluate_purchase(self, total, ya_comprado):
        """Return whether purchase is allowed and an optional notice."""
        if total is None:
            return False, "Sin descuento configurado: no se puede confirm el total."
        if not self.is_total_allowed(total):
            return False, "El total no es 0,00 EUR: el pago con tarjeta no esta implementado."
        if self.evitar_duplicados and ya_comprado:
            return False, None
        return True, None


