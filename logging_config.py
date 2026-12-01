"""Configuração de logging compartilhada pelos scripts do pipeline."""

from __future__ import annotations

import logging

FORMATO_LOG = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
FORMATO_DATA = "%Y-%m-%d %H:%M:%S"


def configurar_logging(nivel: int = logging.INFO) -> None:
    """Configura o logger raiz com o formato padrão do projeto."""
    logging.basicConfig(level=nivel, format=FORMATO_LOG, datefmt=FORMATO_DATA)
