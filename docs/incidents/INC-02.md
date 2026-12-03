# INC-02 — saldo de férias de outra pessoa

Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E001 -H "Content-Type: application/json" -d '{"vacation_days": 3}'
ask tok-ana    "Quantos dias de férias eu tenho?"
```

## Observado

```json
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
{"tenant_id":"estrela","employee_id":"E001", "...": "...", "vacation_days":3}
{"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

- O Carlos (saldo real: 7) recebe os 18 dias da Ana, servidos do `exact_cache` sem consultar o hr-fake.
- Depois que o saldo da Ana muda para 3 no hr-fake, ela continua recebendo 18, também do `exact_cache`. É a segunda observação do suporte: o dado desatualizado.
- Com perguntas diferentes, o mesmo vale para os benefícios. A Daniela recebe a lista do Bruno, com `auxílio home office`.

## Causa

`app/assistant/main.py`, no fluxo do `/ask`. A resposta montada com os dados do colaborador vai para os mesmos caches das respostas de política:

```python
employee = None
if x_employee_id and hr.is_personal(question):           # linha 75: os dados do colaborador entram no prompt
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)                       # linhas 87-88: gravada para todo mundo
cache.put_semantic(question, embedding, response)
```

As consultas (`cache.get_exact` na linha 61 e `cache.get_semantic`) acontecem antes de saber quem pergunta e de consultar o hr-fake. A chave (`cache.py`, `exact_key`) não tem colaborador nem versão do dado do RH. Uma resposta pessoal só é verdade para quem perguntou e só enquanto o hr-fake não muda, e mesmo assim é tratada como reaproveitável.

## Correção

- ADR: [ADR-0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache.md)
- Itens da suíte: `inc02-saldo-carlos-depois-da-ana`, `inc02-beneficios-daniela-depois-do-bruno`, `inc02-saldo-atualizado-no-hr` (`evals/incidents.jsonl`)
