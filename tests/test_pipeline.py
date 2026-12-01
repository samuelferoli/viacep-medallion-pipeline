import csv
import json
import logging
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import dashboard_server
import extracao_bronze
import pipeline
from extracao_bronze import extrair_cep, normalizar_cep
from processamento_gold import calcular_distribuicao, processar_camada_gold
from processamento_silver import (
    extrair_data_arquivo,
    limpar_e_padronizar,
    processar_camada_silver,
)


class RestauraLoggingRaizMixin:
    """Remove handlers que main() instala no logger raiz, evitando vazamento entre testes."""

    def setUp(self):
        super().setUp()
        raiz = logging.getLogger()
        handlers, nivel = list(raiz.handlers), raiz.level

        def restaurar():
            for handler in list(raiz.handlers):
                if handler not in handlers:
                    raiz.removeHandler(handler)
            raiz.setLevel(nivel)

        self.addCleanup(restaurar)


class TestExtracaoBronze(RestauraLoggingRaizMixin, unittest.TestCase):
    def test_normaliza_cep_com_ou_sem_hifen(self):
        self.assertEqual(normalizar_cep("01001-000"), "01001000")
        self.assertEqual(normalizar_cep("01001000"), "01001000")

    def test_rejeita_cep_invalido(self):
        for cep in ("123", "abcdefgh", "01001 000"):
            with self.subTest(cep=cep), self.assertRaises(ValueError):
                normalizar_cep(cep)

    @patch("extracao_bronze.requests.get")
    def test_extracao_usa_timeout_e_salva_json(self, requisicao_get):
        resposta = Mock()
        resposta.json.return_value = {"cep": "01001-000", "uf": "SP"}
        resposta.raise_for_status.return_value = None
        requisicao_get.return_value = resposta

        with tempfile.TemporaryDirectory() as temporario:
            caminho, dados = extrair_cep("01001000", Path(temporario), timeout=3)

            requisicao_get.assert_called_once_with(
                "https://viacep.com.br/ws/01001000/json/", timeout=3
            )
            self.assertEqual(json.loads(caminho.read_text(encoding="utf-8")), dados)
            self.assertRegex(caminho.name, r"dados_cep_\d{8}_\d{6}_\d{6}\.json")

    @patch("extracao_bronze.requests.get")
    def test_converte_erro_de_rede_em_erro_da_aplicacao(self, requisicao_get):
        requisicao_get.side_effect = requests.Timeout("tempo excedido")
        with tempfile.TemporaryDirectory() as temporario:
            with self.assertRaisesRegex(RuntimeError, "Falha ao consultar"):
                extrair_cep("01001000", Path(temporario))

    @patch("extracao_bronze.extrair_cep")
    def test_main_registra_sucesso_em_info(self, mock_extrair):
        caminho = Path("/tmp/dados_cep_20260702_142537.json")
        mock_extrair.return_value = (caminho, {"cep": "01001-000"})
        with patch.object(sys, "argv", ["extracao_bronze.py", "01001000"]):
            with self.assertLogs("extracao_bronze", level="INFO") as cm:
                codigo = extracao_bronze.main()
        self.assertEqual(codigo, 0)
        self.assertTrue(any("INFO:extracao_bronze:Arquivo bruto salvo em:" in msg for msg in cm.output))

    @patch("extracao_bronze.extrair_cep")
    def test_main_registra_aviso_quando_cep_nao_existe(self, mock_extrair):
        caminho = Path("/tmp/dados_cep_20260702_142537.json")
        mock_extrair.return_value = (caminho, {"erro": True})
        with patch.object(sys, "argv", ["extracao_bronze.py", "99999999"]):
            with self.assertLogs("extracao_bronze", level="WARNING") as cm:
                codigo = extracao_bronze.main()
        self.assertEqual(codigo, 0)
        self.assertTrue(any("WARNING:extracao_bronze:" in msg and "não existe" in msg for msg in cm.output))

    @patch("extracao_bronze.extrair_cep")
    def test_main_registra_erro_quando_extracao_falha(self, mock_extrair):
        mock_extrair.side_effect = RuntimeError("timeout")
        with patch.object(sys, "argv", ["extracao_bronze.py", "01001000"]):
            with self.assertLogs("extracao_bronze", level="ERROR") as cm:
                codigo = extracao_bronze.main()
        self.assertEqual(codigo, 1)
        self.assertTrue(any("ERROR:extracao_bronze:Falha na extração da API: timeout" in msg for msg in cm.output))


class TestCamadaSilver(unittest.TestCase):
    def test_extrai_timestamp_antigo_e_novo(self):
        self.assertEqual(
            extrair_data_arquivo("dados_cep_20260702_142537.json"),
            datetime(2026, 7, 2, 14, 25, 37),
        )
        self.assertEqual(
            extrair_data_arquivo("dados_cep_20260702_142537_123456.json"),
            datetime(2026, 7, 2, 14, 25, 37, 123456),
        )

    def test_limpa_campos_e_adiciona_linhagem(self):
        dados = {"cep": "01001-000", "bairro": " Sé ", "complemento": ""}
        resultado = limpar_e_padronizar(
            dados,
            "dados_cep_20260702_142537.json",
            datetime(2026, 7, 2, 14, 25, 37),
        )
        self.assertEqual(resultado["cep"], "01001000")
        self.assertEqual(resultado["bairro"], "Sé")
        self.assertIsNone(resultado["complemento"])
        self.assertEqual(
            resultado["metadata_arquivo_origem"],
            "dados_cep_20260702_142537.json",
        )

    def test_deduplica_e_remove_saida_obsoleta(self):
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            bronze = raiz / "bronze"
            silver = raiz / "silver"
            bronze.mkdir()
            silver.mkdir()
            (silver / "cep_99999999.json").write_text("{}", encoding="utf-8")
            (bronze / "dados_cep_20260101_100000.json").write_text(
                json.dumps({"cep": "01001-000", "bairro": "Antigo"}),
                encoding="utf-8",
            )
            (bronze / "dados_cep_20260102_100000.json").write_text(
                json.dumps({"cep": "01001-000", "bairro": "Atual", "novo": "campo"}),
                encoding="utf-8",
            )
            (bronze / "dados_cep_20260103_100000.json").write_text(
                json.dumps({"erro": True}), encoding="utf-8"
            )

            with self.assertLogs("processamento_silver", level="INFO") as cm:
                self.assertEqual(processar_camada_silver(bronze, silver), 1)
            self.assertTrue(
                any("WARNING:processamento_silver:Ignorando dados_cep_20260103_100000.json" in msg for msg in cm.output)
            )
            self.assertTrue(
                any("INFO:processamento_silver:Processamento concluído. 1 CEP(s) únicos salvos na Silver." in msg for msg in cm.output)
            )
            registro = json.loads(
                (silver / "cep_01001000.json").read_text(encoding="utf-8")
            )
            self.assertEqual(registro["bairro"], "Atual")
            self.assertEqual(registro["novo"], "campo")
            self.assertFalse((silver / "cep_99999999.json").exists())
            with (silver / "consolidado_ceps.csv").open(
                encoding="utf-8", newline=""
            ) as arquivo:
                self.assertEqual(len(list(csv.DictReader(arquivo))), 1)

    def test_registra_aviso_quando_bronze_vazia(self):
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            bronze = raiz / "bronze"
            silver = raiz / "silver"
            bronze.mkdir()
            with self.assertLogs("processamento_silver", level="WARNING") as cm:
                self.assertEqual(processar_camada_silver(bronze, silver), 0)
            self.assertTrue(any("Nenhum arquivo encontrado na camada Bronze" in msg for msg in cm.output))

    def test_registra_aviso_em_arquivo_invalido_e_erro_sem_registros_validos(self):
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            bronze = raiz / "bronze"
            silver = raiz / "silver"
            bronze.mkdir()
            (bronze / "dados_cep_20260101_100000.json").write_text("{invalido", encoding="utf-8")
            with self.assertLogs("processamento_silver", level="WARNING") as cm:
                self.assertEqual(processar_camada_silver(bronze, silver), 0)
            self.assertTrue(
                any("WARNING:processamento_silver:Ignorando dados_cep_20260101_100000.json" in msg for msg in cm.output)
            )
            self.assertTrue(
                any("ERROR:processamento_silver:Nenhum registro válido foi encontrado" in msg for msg in cm.output)
            )


class TestCamadaGold(unittest.TestCase):
    def test_calcula_distribuicao_com_nao_informado(self):
        dados = [{"uf": "SP"}, {"uf": "RJ"}, {"uf": "SP"}, {"uf": ""}]
        self.assertEqual(
            calcular_distribuicao(dados, "uf"),
            {"SP": 2, "Não Informado": 1, "RJ": 1},
        )

    def test_gera_relatorio_consistente(self):
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            silver = raiz / "silver"
            gold = raiz / "gold"
            silver.mkdir()
            with (silver / "consolidado_ceps.csv").open(
                "w", encoding="utf-8", newline=""
            ) as arquivo:
                escritor = csv.DictWriter(
                    arquivo, fieldnames=["cep", "uf", "regiao", "localidade", "ddd"]
                )
                escritor.writeheader()
                escritor.writerows(
                    [
                        {"cep": "01001000", "uf": "SP", "regiao": "Sudeste", "localidade": "São Paulo", "ddd": "11"},
                        {"cep": "20040002", "uf": "RJ", "regiao": "Sudeste", "localidade": "Rio de Janeiro", "ddd": "21"},
                    ]
                )

            with self.assertLogs("processamento_gold", level="INFO") as cm:
                self.assertEqual(processar_camada_gold(silver, gold), 2)
            self.assertTrue(
                any("INFO:processamento_gold:Camada Gold concluída para 2 CEP(s)." in msg for msg in cm.output)
            )
            relatorio = json.loads(
                (gold / "relatorio_metricas.json").read_text(encoding="utf-8")
            )
            self.assertEqual(relatorio["metadata"]["total_registros_analisados"], 2)
            self.assertEqual(
                relatorio["metricas"]["distribuicao_por_regiao"], {"Sudeste": 2}
            )

    def test_registra_erro_quando_csv_silver_nao_existe(self):
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            with self.assertLogs("processamento_gold", level="ERROR") as cm:
                self.assertEqual(processar_camada_gold(raiz / "silver", raiz / "gold"), 0)
            self.assertTrue(any("Arquivo Silver não encontrado" in msg for msg in cm.output))

    def test_registra_aviso_quando_csv_silver_vazio(self):
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            silver = raiz / "silver"
            silver.mkdir()
            (silver / "consolidado_ceps.csv").write_text("cep,uf,regiao,localidade,ddd\n", encoding="utf-8")
            with self.assertLogs("processamento_gold", level="WARNING") as cm:
                self.assertEqual(processar_camada_gold(silver, raiz / "gold"), 0)
            self.assertTrue(any("Nenhum dado encontrado no arquivo consolidado da Silver" in msg for msg in cm.output))


class TestPipeline(RestauraLoggingRaizMixin, unittest.TestCase):
    @patch("pipeline.processar_camada_gold", return_value=3)
    @patch("pipeline.processar_camada_silver", return_value=3)
    def test_pipeline_main_somente_processar_registra_conclusao(self, _mock_silver, _mock_gold):
        with patch.object(sys, "argv", ["pipeline.py", "--somente-processar"]):
            with self.assertLogs("pipeline", level="INFO") as cm:
                codigo = pipeline.main()
        self.assertEqual(codigo, 0)
        self.assertTrue(
            any("INFO:pipeline:Pipeline concluído com sucesso para 3 CEP(s)." in msg for msg in cm.output)
        )

    @patch("pipeline.extrair_cep", side_effect=RuntimeError("falha de rede"))
    def test_pipeline_main_registra_erro_ao_falhar_extracao(self, _mock_extrair):
        with patch.object(sys, "argv", ["pipeline.py", "--cep", "01001000"]):
            with self.assertLogs("pipeline", level="ERROR") as cm:
                codigo = pipeline.main()
        self.assertEqual(codigo, 1)
        self.assertTrue(any("ERROR:pipeline:Erro ao extrair 01001000: falha de rede" in msg for msg in cm.output))

    @patch("pipeline.processar_camada_gold")
    @patch("pipeline.processar_camada_silver", return_value=0)
    def test_pipeline_main_registra_erro_quando_silver_sem_registros(self, _mock_silver, mock_gold):
        with patch.object(sys, "argv", ["pipeline.py", "--somente-processar"]):
            with self.assertLogs("pipeline", level="ERROR") as cm:
                codigo = pipeline.main()
        self.assertEqual(codigo, 1)
        mock_gold.assert_not_called()
        self.assertTrue(any("sem registros gerados na camada Silver." in msg for msg in cm.output))

    @patch("pipeline.processar_camada_gold", return_value=0)
    @patch("pipeline.processar_camada_silver", return_value=2)
    def test_pipeline_main_registra_erro_quando_gold_sem_registros(self, _mock_silver, _mock_gold):
        with patch.object(sys, "argv", ["pipeline.py", "--somente-processar"]):
            with self.assertLogs("pipeline", level="ERROR") as cm:
                codigo = pipeline.main()
        self.assertEqual(codigo, 1)
        self.assertTrue(any("sem registros gerados na camada Gold." in msg for msg in cm.output))


class TestDashboardServer(unittest.TestCase):
    @patch("dashboard_server.ServidorDashboard")
    def test_iniciar_servidor_registra_url_e_encerramento(self, mock_servidor_cls):
        servidor = mock_servidor_cls.return_value.__enter__.return_value
        servidor.serve_forever.side_effect = KeyboardInterrupt()

        with self.assertLogs("dashboard_server", level="INFO") as cm:
            dashboard_server.iniciar_servidor(porta=8123, abrir_navegador=False)

        self.assertTrue(any("Dashboard disponível em http://127.0.0.1:8123" in msg for msg in cm.output))
        self.assertTrue(any("Servidor encerrado pelo usuário." in msg for msg in cm.output))

    def _handler_falso(self):
        handler = dashboard_server.DashboardHTTPRequestHandler.__new__(
            dashboard_server.DashboardHTTPRequestHandler
        )
        handler.client_address = ("127.0.0.1", 12345)
        return handler

    def test_log_message_escapa_caracteres_de_controle(self):
        handler = self._handler_falso()
        with self.assertLogs("dashboard_server", level="INFO") as cm:
            handler.log_message("%s", "GET /\x1b[2J\r\n")
        self.assertEqual(len(cm.records), 1)
        mensagem = cm.records[0].getMessage()
        self.assertNotIn("\x1b", mensagem)
        self.assertNotIn("\r", mensagem)
        self.assertIn("\\x1b", mensagem)

    def test_log_error_registra_em_warning(self):
        handler = self._handler_falso()
        with self.assertLogs("dashboard_server", level="INFO") as cm:
            handler.log_error("code %d, message %s", 404, "Recurso não encontrado")
        self.assertEqual(cm.records[0].levelno, logging.WARNING)
        self.assertIn("code 404", cm.records[0].getMessage())


if __name__ == "__main__":
    unittest.main()
