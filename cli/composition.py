"""Build and connect the application dependencies in one place."""
from storage import Storage
from alsa.browser import Browser
from alsa.policy import PurchasePolicy
from alsa.protocol.stations import StationCatalog
from alsa.services import AlsaService
from audit_log.traffic import from_config


def create_storage(cfg):
    return Storage(cfg.data_dir, cfg.personal_data_path)


def create_service(cfg, headless=None):
    storage = create_storage(cfg)
    navegador = Browser(cfg.browser_profile, storage,
                          headless=cfg.headless if headless is None else headless,
                          trafico=from_config(cfg))
    return AlsaService(navegador, storage, StationCatalog.from_file(cfg.stations), PurchasePolicy())


