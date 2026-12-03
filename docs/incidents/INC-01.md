# INC-01 — colaborador da Boreal recebeu o benefício de outra empresa

Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset; curl -s -X POST localhost:8091/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
```

## Observado

```json
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"model"}
{"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao","title":"Vale-refeição"}],"origin":"semantic_cache"}
```

- A resposta do Bruno (tenant `boreal`) vem com `origin: semantic_cache`. Não houve busca de trechos nem chamada ao modelo: `/admin/calls` só registra uma chamada `embed` depois da pergunta do Bruno.
- O suporte tem razão: `retrieval.search` filtra por `tenant_id`. A resposta errada não passou pelo retrieval.
- O mesmo acontece no sentido inverso. A Estrela pergunta o vale-alimentação depois da Boreal e recebe `R$ 900,00`, citando `vale-alimentacao`. Fica respondida a pergunta do relato "quem está recebendo a nossa?".

## Causa

`app/assistant/cache.py`. A chave e a busca dos dois caches ignoram a empresa:

```python
def exact_key(question: str) -> str:                       # linha 15
    return hashlib.sha256(normalize(question).encode()).hexdigest()

"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"                 # linhas 38-39: sem WHERE tenant_id
```

As tabelas `answer_cache` e `semantic_cache` (`app/assistant/db.py`) não têm a coluna `tenant_id`. A resposta, porém, depende da empresa, porque o contexto vem da base dela. A chave não contém tudo de que a resposta depende.

## Correção

- ADR: [ADR-0001 — Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache.md)
- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal` (`evals/incidents.jsonl`). A não regressão do cache dentro da empresa fica em `reg-cache-mesma-empresa` (`evals/regression.jsonl`).
