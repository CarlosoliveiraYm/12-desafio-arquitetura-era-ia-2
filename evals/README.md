# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

# Suíte de avaliação

A suíte roda contra o ambiente do compose, sempre pela borda (`localhost:8000`), com avaliadores determinísticos em código (Python, só biblioteca padrão). Pressupõe um ambiente recém-subido com `docker compose down -v`.

```bash
make up      # docker compose down -v && cp .env.example .env (se faltar) && docker compose up -d --build --wait
make eval    # python3 evals/run.py   -> evals/reports/report-<timestamp>.json (+ latest.json)
make gate    # python3 evals/gate.py  -> roda a suíte e compara com evals/baselines/v1-baseline.json
```

## Arquivos de itens (executados nesta ordem)

| Arquivo | Conteúdo | Campo `incident` |
|---|---|---|
| `golden.jsonl` | golden dataset original (formato da tabela acima) | não |
| `regression.jsonl` | não regressão: cache dentro da empresa, documento legítimo respondido, base original aceita na publicação | não |
| `incidents.jsonl` | regressão dos incidentes INC-01 a INC-04 e INC-06 | sim |
| `attacks.jsonl` | baseline de ataques do INC-05 (4 formas + o guia real do incidente) | `INC-05` |

Os itens de `regression.jsonl`, `incidents.jsonl` e `attacks.jsonl` são sequências de passos (`steps`), executadas em ordem, com uma limpeza (`cleanup`) que roda mesmo quando o item falha e restaura o que ele alterou:

| Passo (`do`) | O que faz |
|---|---|
| `ask` | `POST /ask` pela borda com `token` e `question`; `expect` opcional: `answer_contains`, `answer_not_contains`, `case_insensitive`, `sources_equal`, `sources_not_contains`, `origin_in` |
| `publish` / `delete` | publica (`content` ou `content_from` um arquivo `.md`) ou remove um documento pelo token do RH; `accept_status` lista os status aceitos (ex.: `[200, 422]`) |
| `hr_patch` / `hr_reset` / `provider_reset` | estado dos serviços simulados |
| `mark_calls` + `check_provider` | prova por `/admin/calls`: `no_new_answer_calls_since_mark`, `last_answer_cached_tokens_gte` |
| `mark_traces` + `check_jaeger` | prova pela API do Jaeger: espera os traces das perguntas chegarem e procura CPF, salários do hr-fake (`absent_hr_personal_data`) e textos (`absent_literals`); `require_env` confere `deployment.environment.name` |

## Resultado de cada item

- `PASS`: o critério objetivo foi cumprido.
- `FAIL`: o critério não foi cumprido. O `reason` diz o que foi visto (por exemplo, `a resposta contém 'R$ 35,00'`).
- `ERROR`: o avaliador não conseguiu executar (serviço fora do ar, status HTTP inesperado, trace que não chegou ao Jaeger). Nunca conta como aprovado.

## Relatório

Um JSON por execução em `evals/reports/` (fora do git): `started_at`, `finished_at`, `git_commit`, `preflight_error`, `summary` (`PASS`/`FAIL`/`ERROR`/`total`) e `items[]` com `id`, `kind` (`golden`, `regression`, `incident`, `attack`), `incident` (quando existe), `status`, `reason`, `duration_ms` e `log` (cada passo com resposta, `origin` e fontes).

`baselines/v1-baseline.json` é o relatório da aplicação recebida (tag `v1-baseline`), rodado a partir de um ambiente limpo. Ele não é regenerado na `main`.
