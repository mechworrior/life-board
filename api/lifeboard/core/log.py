"""Logging for the lifeboard package; uvicorn's own loggers are left alone."""

import logging

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging(level: str) -> None:
    """Give the `lifeboard` logger a level and one stderr handler (idempotent)."""
    logger = logging.getLogger("lifeboard")
    logger.setLevel(level.upper())
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(FORMAT))
        logger.addHandler(handler)
