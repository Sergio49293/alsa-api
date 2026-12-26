"""Application logging without secrets or personal data.

The package is named audit_log to avoid shadowing Python's standard-library logging module."""
from datetime import datetime


def create_logger(ruta=None, ahora=datetime.now):
    """Return a logger that prints timestamped messages and optionally appends them to a file."""
    def log(msg):
        check_line = f"{ahora().strftime('%d/%m %H:%M:%S')}  {msg}"
        print(check_line, flush=True)
        if ruta:
            try:
                ruta.parent.mkdir(parents=True, exist_ok=True)
                with open(ruta, "a", encoding="utf-8") as f:
                    f.write(check_line + "\n")
            except OSError:
                pass
    return log


