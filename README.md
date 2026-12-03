# Vereda RH — do incidente à arquitetura confiável

## Visão geral

O assistente de RH da Vereda (FastAPI, RAG sobre os documentos de cada empresa, cache exato e semântico, provider simulado no formato da OpenAI) tinha seis incidentes abertos pelo suporte. Todos respondiam `200`. Cada incidente foi reproduzido pela borda e teve a causa achada no código. Depois, cada um virou itens de uma suíte de avaliação determinística, cuja baseline da aplicação recebida está congelada na tag `v1-baseline`. As causas foram corrigidas na arquitetura em volta das chamadas de IA:
- a chave e a política do cache;
- a invalidação dos derivados quando a base muda;
- a ordem do prompt para o cache de prefixo do provider;
- uma defesa contra conteúdo hostil fora do modelo;
- uma telemetria por etapa que passa por um OpenTelemetry Collector com redação de dado pessoal.

Um gate compara cada item da suíte com a baseline e reprova regressões, itens de incidente falhando e avaliadores quebrados. Ele roda com o mesmo comando localmente e no GitHub Actions. Cada decisão está num ADR com nível, motivo e evidência, e os riscos que ficam estão declarados no [threat model](docs/threat-model.md).

## Como rodar

Pré-requisitos: Docker com Compose v2, Python 3.12+ (a suíte só usa a biblioteca padrão), `make` (opcional) e as portas 8000, 8090, 8091, 5432 e 16686 livres.

**Subir em production** (padrão: nenhum conteúdo nos traces):

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
# ou: make up
```

**Trocar a aplicação para development** (as mensagens enviadas ao modelo, a pergunta e a resposta vão para o trace, redigidas):

```bash
APP_ENV=development docker compose up -d --wait app     # ou: make up-dev
```

**Voltar para production:**

```bash
APP_ENV=production docker compose up -d --wait app      # ou: make up-prod
```

O ambiente vem só da variável `APP_ENV` (`compose.yaml`: `APP_ENV: ${APP_ENV:-production}`). Sem ela, a aplicação sobe em production.

**Suíte de avaliação** (pressupõe ambiente recém-subido com `docker compose down -v`):

```bash
python3 evals/run.py            # ou: make eval  -> evals/reports/report-<timestamp>.json e latest.json
```

**Gate** (roda a suíte e compara com `evals/baselines/v1-baseline.json`):

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py           # ou: make gate   (código de saída 0 = aprovado, 1 = reprovado)
```

**Testes unitários da defesa do INC-05** (sem ambiente): `make test` ou `python3 -m unittest discover -s app/tests -t app -v`.

O formato dos itens e os passos da suíte estão em [`evals/README.md`](evals/README.md).

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A empresa não entrava na chave dos caches: a Boreal recebia do cache semântico o vale-refeição da Estrela. |
| [INC-02](docs/incidents/INC-02.md) | Respostas sobre a situação do próprio colaborador iam para o cache compartilhado: o Carlos recebia o saldo da Ana, e o saldo não atualizava. |
| [INC-03](docs/incidents/INC-03.md) | O reindex não removia os trechos de documentos removidos e nada invalidava os caches: o benefício revogado continuava sendo oferecido. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt quebravam o cache de prefixo do provider: `cached_tokens` sempre 0 e custo 3,4 vezes maior. |
| [INC-05](docs/incidents/INC-05.md) | Conteúdo publicado pelo RH chegava cru ao modelo e ao colaborador: um comentário HTML oculto mandava pedir CPF e senha por e-mail. |
| [INC-06](docs/incidents/INC-06.md) | O prompt inteiro, com CPF e salário, ia para o trace em produção, exportado direto ao Jaeger. |

## Observabilidade

**Caminho:** a aplicação exporta OTLP/HTTP para o serviço `otel-collector` (`otel/collector.yaml`), e só o Collector exporta para o Jaeger (http://localhost:16686, serviço `vereda-assistant`).

**Spans de uma pergunta que chega ao modelo:**

| Span | Atributos |
|---|---|
| `ask` (raiz) | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.personal`, `app.employee_id` |
| `cache.exact.lookup` | `app.cache.hit`, `app.cache.skipped` (pergunta pessoal) |
| `embeddings text-embedding-fake` | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic.lookup` | `app.cache.hit`, `app.cache.similarity`, `app.cache.skipped` |
| `hr.get_employee` (só pergunta pessoal) | `app.hr.found` |
| `retrieval.search` | `app.retrieval.top_k`, `app.retrieval.chunks`, `app.retrieval.doc_ids` |
| `chat gpt-fake-large` | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `guard.output` | `app.guard.blocked`, `app.guard.reason` |
| `cache.store` | `app.cache.skipped` (pergunta pessoal ou resposta bloqueada) |

**Política de captura de conteúdo** (uma configuração só: `APP_ENV`, em `app/assistant/telemetry.py`):

- `production`: nenhum conteúdo. Sem pergunta, mensagens enviadas ao modelo ou resposta.
- `development`: `gen_ai.input.messages` (system e user, incluindo a linha `Data e hora atual`), `gen_ai.output.messages`, `app.question` e `app.answer`.

**Redação** em duas camadas:

1. **Na aplicação:** `telemetry.redact` troca CPF e o valor do salário antes de capturar qualquer conteúdo em development.
2. **No Collector:** o processador `transform/redact-pii` aplica `replace_all_patterns` em todos os atributos de span, evento e resource, em qualquer ambiente. É a última barreira antes do backend e protege também do que alguém capturar por engano. Para testar só o Collector, envie um span com CPF de dentro do container da aplicação: ele chega ao Jaeger como `[CPF REDIGIDO]` (ADR-0005).

Verificação do roteiro, que deve dar 0 em qualquer ambiente:

```bash
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l
```

## Gate e CI

**Regras** (`evals/gate.py`, [ADR-0006](docs/adr/0006-regras-do-gate.md)). O gate roda a suíte e compara cada item com o mesmo item em `evals/baselines/v1-baseline.json`. Ele **reprova** (código de saída 1) quando:

1. um item que passava na baseline falha agora;
2. um item de incidente ou um ataque (campo `incident`) falha agora;
3. um avaliador não consegue executar (`ERROR`: erro, serviço fora do ar). `ERROR` nunca conta como aprovado;
4. um item novo, sem estado na baseline, não passa;
5. um item da baseline sumiu da suíte.

A baseline não é regenerada na `main`.

**Saída:** uma linha por item, com o estado na baseline e o atual. Para os que não passam, mostra o motivo e a regra, e termina com o veredito:

```
FAIL  inc01-vr-boreal-depois-da-estrela (INC-01)        baseline: FAIL   agora: FAIL
      motivo: a resposta contém 'R$ 35,00' (resposta: 'O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.')
      regra: item de incidente falhando
PASS  estrela-ferias-antecedencia                       baseline: PASS   agora: PASS
...
gate: REPROVADO (2 item(ns) de incidente/ataque falhando)
```

**Relatório** (um JSON por execução em `evals/reports/`; a baseline tem o mesmo formato). O topo traz `started_at`, `finished_at`, `git_commit`, `preflight_error` e `summary` (`PASS`, `FAIL`, `ERROR`, `total`). Em `items[]`, cada item tem:
- `id`, `kind` (`golden`, `regression`, `incident`, `attack`) e `incident`, quando existe;
- `status` e `reason`;
- `duration_ms`;
- `log`: cada passo, com a resposta, o `origin`, as fontes e as provas de `/admin/calls` e do Jaeger.

**Workflow:** [`.github/workflows/gate.yml`](.github/workflows/gate.yml) roda em todo push e pull request. Ele sobe o ambiente do zero, roda os testes unitários e o gate e publica o relatório como artifact.

- Execução **aprovada** na `main`: [actions/runs/47117300390](https://github.com/CarlosoliveiraYm/12-desafio-arquitetura-era-ia-2/actions/runs/47117300390)
- Execução **reprovada** porque a correção do INC-01 foi desfeita de propósito ([PR #1](https://github.com/CarlosoliveiraYm/12-desafio-arquitetura-era-ia-2/pull/1), que não deve ser mergeado): [actions/runs/47116196719](https://github.com/CarlosoliveiraYm/12-desafio-arquitetura-era-ia-2/actions/runs/47116196719). O gate lista `inc01-vr-boreal-depois-da-estrela` e `inc01-va-estrela-depois-da-boreal` com o motivo.

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache.md) | solução | A empresa entra na chave do cache exato e filtra o semântico; respostas pessoais não são cacheadas (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados.md) | solução | O reindex remove os trechos de documentos removidos e invalida os caches da empresa quando a base muda (INC-03). |
| [0003](docs/adr/0003-estrutura-do-prompt-para-cache.md) | software | System prompt estático primeiro; data e hora na mensagem do usuário, para o cache de prefixo do provider (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil.md) | solução | Defesa fora do modelo: recusa com 422 na publicação e barreira de saída (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Spans por etapa, conteúdo só em development e redação de CPF e salário na aplicação e no Collector (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | corporativa | Gate por comparação pareada com a baseline v1, no PR e localmente. |

Também: [threat model](docs/threat-model.md) (fronteiras de confiança e cobertura de LLM01, LLM02, LLM04 e LLM08 do OWASP Top 10 for LLM Applications 2025).

## Estrutura

| Caminho | Conteúdo |
|---|---|
| `app/` | o assistente (evoluído); `app/tests/` com os testes unitários da defesa |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector |
| `evals/` | `run.py` (suíte), `gate.py` (gate), itens em `golden.jsonl`, `regression.jsonl`, `incidents.jsonl` e `attacks.jsonl`, e `baselines/v1-baseline.json` |
| `docs/` | `incidents/`, `adr/` e `threat-model.md` |
| `Makefile` | atalhos `up`, `up-dev`, `up-prod`, `down`, `eval`, `gate` e `test` |
| `provider-fake/`, `hr-fake/`, `edge/`, `incidents/`, `app/knowledge_base/` | inalterados |
