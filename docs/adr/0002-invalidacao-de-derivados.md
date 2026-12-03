# 0002. Tratar índice e caches como derivados da base e invalidá-los quando ela muda

- Status: aceita
- Data: 2026-12-03
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O RH da Estrela removeu o `auxilio-academia`. A remoção respondeu com sucesso e o documento sumiu da lista, mas o assistente continuou respondendo `R$ 80,00` e citando o documento por dois caminhos:

- A pergunta já feita vinha do `exact_cache`. Nada invalidava as respostas guardadas.
- A pergunta nova vinha do **modelo**, porque `knowledge.reindex` só percorria os documentos que existem. Os 2 trechos do documento removido continuavam na tabela `chunks`, e o resumo do reindex nem mencionava o documento.

Um documento alterado tem o segundo problema resolvido (o reindex apaga e recria os trechos dele quando o hash muda), mas não o primeiro: o `home-office` da Boreal publicado com R$ 200,00 continuava respondendo R$ 150,00 do cache.

Índice (`chunks`), `answer_cache` e `semantic_cache` são todos estado derivado dos documentos de uma empresa.

## Opções consideradas

1. Reindexar tudo do zero a cada publicação. Corrige o índice, não corrige os caches e paga embeddings de toda a base a cada mudança.
2. Reindex incremental que também remove órfãos + invalidação seletiva: guardar em cada resposta cacheada os documentos (e hashes) de que ela veio e apagar só essas.
3. Reindex incremental que também remove órfãos + invalidação **de todos os caches da empresa** quando o reindex muda alguma coisa.

## Decisão

Opção 3 (`app/assistant/knowledge.py`, `reindex`):

- O reindex leva o índice ao estado dos documentos publicados. Indexa novos e alterados (pelo `content_hash`), pula os sem mudança e **apaga os trechos de `doc_id` que não existem mais**. É idempotente: rodar duas vezes seguidas não muda nada.
- Se algo mudou (`indexed` ou `removed` não vazios), chama `cache.invalidate_tenant` e apaga as respostas guardadas daquela empresa nos dois caches. O resumo devolvido pela rota passa a trazer `removed` e `cache_invalidated`.

A invalidação seletiva (opção 2) não cobre todos os casos. Uma resposta "não encontrei" não tem fonte, e passa a estar errada quando o RH publica um documento que responde a pergunta. Além disso, um documento novo pode mudar qual trecho é o mais próximo de perguntas que antes citavam outro documento. Invalidar a empresa inteira é simples e sempre correto. O custo é o cache esfriar só para a empresa que mudou a base, e publicações são raras perto das perguntas.

## Consequências

- Melhor: depois de qualquer publicação ou remoção, nenhuma resposta vem de uma versão anterior da base, seja a pergunta nova ou repetida.
- Pior: depois de cada publicação, as primeiras perguntas da empresa vão ao modelo (cache frio). Republicar um documento sem mudança não invalida nada.
- A vigiar: a reindexação e a invalidação não são uma transação única com a gravação do documento. Uma pergunta concorrente durante a publicação pode ler o estado intermediário (concorrência está fora do escopo).

## Evidência

- Suíte: `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-substitui` (FAIL na baseline v1, PASS na `main`).
- Pela borda:
  ```bash
  ask tok-ana "Qual o valor do auxílio academia?"     # R$ 80,00
  curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
  # {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"],"cache_invalidated":N}}
  ask tok-carlos "Qual o valor do auxílio academia?"  # origin model, sem R$ 80,00 e sem o documento
  docker compose exec -T postgres psql -U vereda -d vereda -c "select count(*) from chunks where doc_id='auxilio-academia'"  # 0
  ```
