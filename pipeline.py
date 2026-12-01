"""Executa o pipeline completo de CEPs em um único comando."""

from __future__ import annotations

import argparse
import logging

from extracao_bronze import extrair_cep
from logging_config import configurar_logging
from processamento_gold import processar_camada_gold
from processamento_silver import processar_camada_silver


logger = logging.getLogger(__name__)


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Executa o pipeline Bronze -> Silver -> Gold.")
    parser.add_argument(
        "--cep",
        action="append",
        default=[],
        help="CEP a extrair; repita a opção para consultar mais de um CEP",
    )
    parser.add_argument(
        "--somente-processar",
        action="store_true",
        help="Não consulta a API; reprocessa os arquivos já existentes na Bronze",
    )
    return parser


def main() -> int:
    configurar_logging()
    args = criar_parser().parse_args()
    if not args.somente_processar:
        ceps = args.cep or [input("Digite o CEP (somente números): ")]
        for cep in ceps:
            try:
                caminho, _ = extrair_cep(cep)
                logger.info("Bronze gerada: %s", caminho.name)
            except (ValueError, RuntimeError) as erro:
                logger.error("Erro ao extrair %s: %s", cep, erro)
                return 1

    total_silver = processar_camada_silver()
    if not total_silver:
        logger.error("Pipeline interrompido sem registros gerados na camada Silver.")
        return 1

    total_gold = processar_camada_gold()
    if not total_gold:
        logger.error("Pipeline interrompido sem registros gerados na camada Gold.")
        return 1

    logger.info("Pipeline concluído com sucesso para %d CEP(s).", total_gold)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
