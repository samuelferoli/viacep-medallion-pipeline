# Spec — Issue #1: Logging estruturado nos módulos do pipeline

- **Issue:** https://github.com/samuelferoli/viacep-medallion-pipeline/issues/1
- **Título:** Substituir `print()` por logging estruturado nos módulos do pipeline

## Objetivo

Substituir todas as chamadas `print()` pelo módulo padrão `logging` do Python nos módulos do pipeline (`extracao_bronze.py`, `processamento_silver.py`, `processamento_gold.py`, `pipeline.py` e `dashboard_server.py`) e validar os logs emitidos nos testes via `assertLogs`.

## Escopo

### Incluído
- Definir `logger = logging.getLogger(__name__)` em cada módulo.
- Configurar `logging.basicConfig(...)` com horário e nível no `main()` de `pipeline.py` e no `main()` de cada script para execução isolada.
- Substituir `print()` por `logger.info(...)`, `logger.warning(...)` (arquivos/registros ignorados) e `logger.error(...)` (falhas).
- Atualizar/adicionar testes em `tests/test_pipeline.py` utilizando `assertLogs`.

### Fora de escopo
- Substituir `input()` interativo em `extracao_bronze.py` e `pipeline.py`.
- Adicionar dependências externas em `requirements.txt`.
- Implementar gravação em arquivo (`FileHandler`), rotação de logs ou novas flags de CLI.
- Alterar formatos de saída do `datalake/` ou do `index.html`.

## Padrão de Configuração

Cada módulo declara no topo:

```python
import logging

logger = logging.getLogger(__name__)
```

A configuração do root logger deve ocorrer apenas dentro de `main()` (evitando efeitos colaterais na importação dos módulos):

```python
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
```

> Na execução via `pipeline.py`, `pipeline.main()` configura o root logger uma única vez e os demais módulos herdam a configuração pelo nome do logger.

## Alterações por Módulo

### `extracao_bronze.py`
- Chamar `configurar_logging()` (de `logging_config.py`, que encapsula `logging.basicConfig(...)`) em `main()`.
- Substituir `print()` em `main()`:
  - (`Iniciando extração da API...`) → `logger.info(...)`
  - (`ERRO: {erro}`) → `logger.error("Falha na extração da API: %s", erro)`
  - (`AVISO: o ViaCEP informou que o CEP não existe...`) → `logger.warning("O ViaCEP informou que o CEP não existe. Resposta arquivada em: %s", caminho)`
  - (`SUCESSO! Arquivo bruto salvo em: {caminho}`) → `logger.info("Arquivo bruto salvo em: %s", caminho)`
- Manter `normalizar_cep()` e `extrair_cep()` apenas lançando exceções (`ValueError`, `RuntimeError`) para evitar logs duplicados entre a função e `main()`.

### `processamento_silver.py`
- Chamar `configurar_logging()` (de `logging_config.py`, que encapsula `logging.basicConfig(...)`) em `main()`.
- Substituir `print()` em `processar_camada_silver()`:
  - (`Iniciando processamento da Camada Silver...`) → `logger.info(...)`
  - (`Nenhum arquivo encontrado na camada Bronze para processar.`) → `logger.warning(...)`
  - (`Encontrados N arquivos na camada Bronze.`) → `logger.info("Encontrados %d arquivos na camada Bronze.", len(arquivos_bronze))`
  - (`Ignorando {arquivo}: resposta de CEP inválido.`) → `logger.warning("Ignorando %s: resposta de CEP inválido.", caminho_arquivo.name)`
  - (`Ignorando {arquivo}: {erro}.`) → `logger.warning("Ignorando %s: %s.", caminho_arquivo.name, erro)`
  - (`Nenhum registro válido foi encontrado na camada Bronze.`) → `logger.error(...)`
  - (`Processamento concluído. N CEP(s) únicos salvos na Silver.`) → `logger.info("Processamento concluído. %d CEP(s) únicos salvos na Silver.", len(registros))`

### `processamento_gold.py`
- Chamar `configurar_logging()` (de `logging_config.py`, que encapsula `logging.basicConfig(...)`) em `main()`.
- Substituir `print()` em `processar_camada_gold()`:
  - (`Iniciando processamento da Camada Gold...`) → `logger.info(...)`
  - (`Erro: arquivo Silver não encontrado...`) → `logger.error("Arquivo Silver não encontrado em %s", caminho_csv)`
  - (`Nenhum dado encontrado no arquivo consolidado da Silver.`) → `logger.warning(...)`
  - (`Camada Gold concluída para N CEP(s).`) → `logger.info("Camada Gold concluída para %d CEP(s).", len(dados_silver))`

### `pipeline.py`
- Chamar `configurar_logging()` no início de `main()`.
- Substituir `print()` em `main()`:
  - (`Bronze gerada: {caminho.name}`) → `logger.info("Bronze gerada: %s", caminho.name)`
  - (`ERRO ao extrair {cep}: {erro}`) → `logger.error("Erro ao extrair %s: %s", cep, erro)`
  - (`if not total_gold:`): registrar `logger.error("Pipeline interrompido sem registros gerados na camada Gold.")` antes de retornar `1`.
  - (`Pipeline concluído com sucesso para N CEP(s).`) → `logger.info("Pipeline concluído com sucesso para %d CEP(s).", total_gold)`

### `dashboard_server.py`
- Chamar `configurar_logging()` (de `logging_config.py`, que encapsula `logging.basicConfig(...)`) em `main()`.
- Substituir `print()` em `iniciar_servidor()`:
  - (`Dashboard disponível em {url}`) → `logger.info("Dashboard disponível em %s", url)`
  - (`Para encerrar o servidor, pressione CTRL+C.`) → `logger.info("Para encerrar o servidor, pressione CTRL+C.")`
  - (`\nServidor encerrado pelo usuário.`) → `logger.info("Servidor encerrado pelo usuário.")`
- Sobrescrever `DashboardHTTPRequestHandler.log_message` para encaminhar logs de requisições HTTP do `SimpleHTTPRequestHandler` ao `logger.info(...)` em vez de escrever diretamente em `sys.stderr`.

## Plano de Testes (`tests/test_pipeline.py`)

Validar emissões com `with self.assertLogs("<modulo>", level=...)`:

1. **`TestExtracaoBronze`**:
   - `main()` com sucesso → `INFO` contendo salvamento do arquivo.
   - `main()` com retorno `{"erro": True}` → `WARNING` sobre CEP inexistente.
   - `main()` com `ValueError`/`RuntimeError` → `ERROR` e retorno `1`.
2. **`TestCamadaSilver`**:
   - Arquivo com `{"erro": True}` ignorado → `WARNING` + conclusão em `INFO`.
   - Arquivo Bronze corrompido/inválido → `WARNING` indicando arquivo ignorado e `ERROR` se nenhum registro válido restar.
   - Pasta Bronze vazia → `WARNING` e retorno `0`.
3. **`TestCamadaGold`**:
   - Execução com sucesso → `INFO` de início e conclusão.
   - `consolidado_ceps.csv` ausente → `ERROR` e retorno `0`.
   - `consolidado_ceps.csv` vazio → `WARNING` e retorno `0`.
4. **`TestPipeline`** (novo):
   - Fluxo de sucesso em `pipeline.main()` → `INFO` de conclusão.
   - Falha na extração em `pipeline.main()` → `ERROR` e retorno `1`.
5. **`TestDashboardServer`** (novo):
   - `iniciar_servidor()` com `ServidorDashboard` mockado e `KeyboardInterrupt` → `INFO` com URL e encerramento.

## Critérios de Aceite

- [ ] Nenhum `print(` restante nos 5 módulos.
- [ ] `logger = logging.getLogger(__name__)` presente em todos os 5 módulos.
- [ ] `configurar_logging()` (`logging.basicConfig(...)` com horário e nível em `pipeline.py` e nos blocos `main()` dos demais scripts).
- [ ] Arquivos ignorados com `logger.warning(...)` e falhas com `logger.error(...)`.
- [ ] `python -m unittest discover -s tests -v` passando integralmente com cobertura via `assertLogs`.
