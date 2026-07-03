import logging
from logging.handlers import RotatingFileHandler

from .config import LOG_DIR


MAX_BYTES = 5 * 1024 * 1024


def setup_logging(level: str = "WARNING") -> None:
    LOG_DIR.mkdir(exist_ok=True)
    root = logging.getLogger()
    if root.handlers:
        return

    numeric_level = getattr(logging, level.upper(), logging.WARNING)
    root.setLevel(logging.DEBUG)

    fmt = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
    formatter = logging.Formatter(fmt, datefmt="%Y-%m-%d %H:%M:%S")

    console = logging.StreamHandler()
    console.setLevel(numeric_level)
    console.setFormatter(formatter)
    root.addHandler(console)

    all_file = RotatingFileHandler(
        str(LOG_DIR / "editor_contact.log"),
        maxBytes=MAX_BYTES,
        backupCount=5,
        encoding="utf-8",
    )
    all_file.setLevel(logging.DEBUG)
    all_file.setFormatter(formatter)
    root.addHandler(all_file)

    error_file = RotatingFileHandler(
        str(LOG_DIR / "error.log"),
        maxBytes=MAX_BYTES,
        backupCount=3,
        encoding="utf-8",
    )
    error_file.setLevel(logging.WARNING)
    error_file.setFormatter(formatter)
    root.addHandler(error_file)
