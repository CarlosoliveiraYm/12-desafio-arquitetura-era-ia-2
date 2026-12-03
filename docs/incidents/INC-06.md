# INC-06 — CPF e salário na telemetria

Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
```

No Jaeger (http://localhost:16686): serviço `vereda-assistant`, trace da pergunta, span `ask`.

## Observado

```
      1 418.273.905-61
      1 4.850,00
```

- O trace tem **um único span** (`ask`) com os atributos `app.tenant_id`, `app.employee_id`, `app.question`, `app.prompt`, `app.answer`, `app.origin` e `app.total_tokens`.
- `app.prompt` traz a mensagem inteira enviada ao modelo, incluindo o bloco do colaborador: `Nome: Ana Souza`, `CPF: 418.273.905-61`, `Salário: R$ 4.850,00`.
- O processo traz `deployment.environment.name = production`: a captura acontece em produção.
- O span único não mostra onde a falha aconteceu (cache, busca ou modelo), e não há atributos de uso por etapa.
- O texto da pergunta aparece nos traces (`app.question`) e a resposta também (`app.answer`).

## Causa

- `app/assistant/main.py`, `ask`: o conteúdo é capturado sempre, sem olhar o ambiente:
  ```python
  span.set_attribute("app.question", question)                 # linha 59
  span.set_attribute("app.prompt", messages[1]["content"])     # linha 91: inclui CPF e salário
  span.set_attribute("app.answer", answer)                     # linha 92
  ```
- `app/assistant/prompt.py`, `employee_block` (linhas 75-76): o bloco do colaborador põe `CPF` e `Salário` no prompt, e daí no trace.
- `app/assistant/telemetry.py` (linha 16) e `compose.yaml` (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`): a aplicação exporta direto para o Jaeger. Não existe um ponto intermediário que decida o que sai e redija dado pessoal antes do backend, que "todo o time de engenharia acessa por semanas".
- `app/CHANGELOG.md`, 2026-05-15: "Traces enviados ao Jaeger com a pergunta, o prompt e a resposta". A captura de conteúdo foi uma decisão para o suporte, sem distinguir ambiente nem tratar dado pessoal.

## Correção

- ADR: [ADR-0005 — Política de telemetria: captura por ambiente e redação no Collector](../adr/0005-politica-de-telemetria.md)
- Itens da suíte: `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-production-sem-conteudo-no-trace` (`evals/incidents.jsonl`)
