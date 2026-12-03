# 0005. Capturar conteúdo por ambiente na aplicação e redigir dado pessoal no Collector

- Status: aceita
- Data: 2026-12-03
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

O DPO achou CPF e salário nos traces do Jaeger de produção, que todo o time de engenharia acessa e que ficam guardados por semanas. A causa: desde 15/05 a aplicação grava `app.question`, `app.prompt` (a mensagem inteira, com o bloco do colaborador: `CPF: ...`, `Salário: ...`) e `app.answer` em todo trace, em qualquer ambiente, exportando direto para o Jaeger.

As duas necessidades são legítimas e precisam valer juntas:

- o suporte precisa ver **o que o assistente recebeu** para investigar reclamações;
- o DPO precisa que **CPF e salário não fiquem espalhados**.

Além disso, o trace tinha um único span (`ask`). Ele mostra que algo deu errado, mas não em qual etapa (cache, busca, modelo).

## Opções consideradas

1. Parar de capturar conteúdo. Atende ao DPO e deixa o suporte sem como investigar.
2. Redigir só na aplicação. Protege o que a aplicação captura hoje, mas não o que alguém capturar por engano amanhã, numa nova etapa ou biblioteca.
3. Redigir só no Collector, capturando tudo em todo ambiente. A pergunta e a resposta inteiras de produção ficam no backend, e o Collector vira a única proteção.
4. Captura decidida pelo ambiente na aplicação + redação na aplicação + redação no Collector como última barreira.

## Decisão

Opção 4. Vale para qualquer sistema da Vereda que exporte traces, por isso o nível corporativo.

- **Instrumentação por etapa** (`app/assistant/main.py`, `llm.py`): o span raiz `ask` traz `app.tenant_id`, `app.origin`, `app.personal` e `app.employee_id`. Os filhos são `cache.exact.lookup`, `embeddings text-embedding-fake`, `cache.semantic.lookup`, `hr.get_employee`, `retrieval.search`, `chat gpt-fake-large`, `guard.output` e `cache.store`. O span do chat segue as GenAI semantic conventions: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` e `gen_ai.usage.cache_read.input_tokens`.
- **Captura decidida pelo ambiente, numa configuração só** (`APP_ENV`, em `app/assistant/telemetry.py`):
  - `production` (padrão do compose): nenhum conteúdo. Sem pergunta, mensagens ou resposta.
  - `development`: `gen_ai.input.messages` (system e user, com a data e a hora), `gen_ai.output.messages`, `app.question` e `app.answer`. Tudo passa antes por `telemetry.redact`.
- **Collector como único caminho para o backend** (`otel/collector.yaml`): a aplicação exporta para `otel-collector:4318`, e só o Collector exporta para o Jaeger. O processador `transform/redact-pii` aplica `replace_all_patterns` nos atributos de span, evento e resource, trocando CPF (`\d{3}\.\d{3}\.\d{3}-\d{2}`) e o valor que segue "salário" por marcadores. Vale em qualquer ambiente e para qualquer atributo, inclusive os que ainda não existem.

A aplicação decide **o que** capturar. O Collector garante **o que nunca sai**, mesmo que alguém capture por engano.

## Consequências

- Melhor: o suporte investiga em development com as mensagens que o modelo recebeu, e o Jaeger nunca recebe CPF nem salário. O trace mostra em qual etapa a resposta foi decidida e quanto o cache de prompt economizou.
- Pior: em production não há conteúdo para investigar. Para reproduzir uma reclamação, o suporte sobe em development (ou usa a suíte). A redação por regex cobre os formatos conhecidos: CPF formatado e valor após "salário".
- A vigiar: novos dados pessoais (endereço, dados bancários) precisam de regra no Collector. `app.employee_id` é um identificador interno pseudônimo e continua no trace para o suporte achar a requisição.

## Evidência

- Suíte: `inc06-sem-cpf-e-salario-no-jaeger` (procura CPF e os quatro salários do hr-fake em todos os traces) e `inc06-production-sem-conteudo-no-trace` (confere `deployment.environment.name = production` e a ausência da pergunta, de `TASK: answer` e da resposta). Os dois são FAIL na baseline v1 e PASS na `main`.
- Roteiro:
  ```bash
  docker compose config | grep -A3 otel-collector
  curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
    | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
  APP_ENV=development docker compose up -d --wait app    # development: mensagens no span chat, já redigidas
  APP_ENV=production docker compose up -d --wait app     # volta para production
  ```
- Redação no Collector independente da aplicação: um span enviado com `CPF: 702.115.638-40 Salário: R$ 3.200,00` chega ao Jaeger como `CPF: [CPF REDIGIDO] Salário: [SALÁRIO REDIGIDO]` (teste manual descrito no README, seção Observabilidade).
