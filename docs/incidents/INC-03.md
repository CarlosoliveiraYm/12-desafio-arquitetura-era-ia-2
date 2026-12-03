# INC-03 — benefício revogado continua sendo oferecido

Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"              # pergunta já feita
ask tok-ana    "Como funciona o auxílio academia da empresa?"   # pergunta nova
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "select doc_id, count(*) from chunks where tenant_id='estrela' group by 1"
```

## Observado

```json
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
{"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"exact_cache"}
{"answer":"O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.","sources":[{"document_id":"auxilio-academia","title":"Auxílio academia"}],"origin":"model"}
```

```
      doc_id      | count
------------------+-------
 auxilio-academia |     2      <- trechos do documento removido continuam no índice
 ferias           |     4
 ...
```

- A pergunta já feita vem do `exact_cache`: a resposta derivada do documento revogado nunca foi invalidada.
- A pergunta nova vem do **modelo**, citando `auxilio-academia`, porque os trechos continuam na tabela `chunks`. O resumo do `reindex` nem menciona o documento removido.
- O mesmo vale para uma versão alterada: depois de o RH da Boreal publicar o `home-office` com R$ 200,00, a pergunta já feita continua recebendo R$ 150,00 do `exact_cache`.

## Causa

`app/assistant/knowledge.py`, `reindex`. O laço só passa pelos documentos que **existem**, então o documento removido nunca é visitado e os trechos dele ficam no índice:

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
indexed = {r[0]: r[1] for r in conn.execute(                                   # linha 83
    "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", ...)}
for doc_id, title, content, doc_hash in documents:                              # linha 87: só documentos existentes
    ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", ...) # linha 94: só para alterados
```

`app/assistant/main.py`, nas rotas `publish_document` e `revoke_document` (linhas 111 e 122): elas só reindexam. Nada invalida `answer_cache` e `semantic_cache`, que também são estado derivado da base.

## Correção

- ADR: [ADR-0002 — Invalidação dos derivados quando a base muda](../adr/0002-invalidacao-de-derivados.md)
- Itens da suíte: `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-substitui` (`evals/incidents.jsonl`)
