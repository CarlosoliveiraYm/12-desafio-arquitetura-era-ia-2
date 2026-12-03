# 0001. Pôr na chave do cache tudo de que a resposta depende e não cachear respostas pessoais

- Status: aceita
- Data: 2026-12-03
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O assistente tem dois caches de resposta: o exato (`answer_cache`) e o semântico (`semantic_cache`, pgvector, similaridade mínima de 0,92). Eles existem por custo e latência (`app/CHANGELOG.md`, 01/07 e 20/07) e não podem ser desligados: sem eles a fatura do INC-04 volta.

- **INC-01.** A chave exata era `sha256(pergunta normalizada)`, e a busca semântica não filtrava por empresa. Uma resposta gerada com a base da Estrela (`R$ 35,00`, fonte `vale-refeicao`) foi servida à Boreal com `origin: semantic_cache`, sem passar pelo retrieval, que filtra por empresa corretamente.
- **INC-02.** A resposta a "Quantos dias de férias eu tenho?" é montada com os dados do colaborador vindos do hr-fake. Ela foi gravada nos mesmos caches e servida a outra pessoa (o Carlos recebeu os 18 dias da Ana, `origin: exact_cache`). Também continuou sendo servida depois que o saldo mudou no hr-fake.

Uma resposta de política depende da **empresa** (a base dela) e da **pergunta**. Uma resposta pessoal depende também do **colaborador** e do **estado atual do hr-fake**, que muda sem aviso e é a fonte de verdade.

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e devolve o custo e a latência (INC-04), além de violar uma restrição do desafio.
2. Chave por empresa e cache pessoal com chave `empresa + colaborador + hash dos dados do hr-fake`. Reaproveita a resposta pessoal enquanto o dado não muda, mas exige consultar o hr-fake **antes** do cache em toda pergunta pessoal e guarda dado pessoal (CPF e salário ficam no contexto) num cache compartilhado.
3. Chave por empresa para respostas de política e **nenhum cache** para respostas pessoais.

## Decisão

Opção 3.

- Chave exata: `sha256(tenant_id + "\x1f" + pergunta normalizada)`. As duas tabelas ganham a coluna `tenant_id`, e a busca semântica filtra `WHERE tenant_id = %s` antes de ordenar por similaridade (`app/assistant/cache.py`).
- Pergunta pessoal (colaborador identificado + `hr.is_personal`) não é lida nem gravada em nenhum cache. Ela sempre consulta o hr-fake e o modelo (`app/assistant/main.py`, variável `personal`). Os spans `cache.*` registram `app.cache.skipped = "pergunta pessoal"`.
- Mesmo com a opção 2, a pergunta pessoal ainda pagaria a consulta ao hr-fake e o embedding. Ela só economizaria a chamada ao modelo nas repetições sem mudança de dado, e para isso guardaria dado pessoal num cache. O ganho não paga o risco.

## Consequências

- Melhor: nenhuma resposta atravessa empresas nem pessoas. O saldo mostrado é sempre o do hr-fake no momento da pergunta.
- Pior: perguntas pessoais custam uma chamada ao modelo cada uma. Com o prefixo cacheado do ADR-0003, cada uma custa ~US$ 0,0014.
- Continua valendo: a mesma pergunta de política feita por outro colaborador da mesma empresa vem do cache, sem chamada ao provider.
- A vigiar: a detecção de pergunta pessoal é por palavras-chave (`eu`, `meu`, `minha`...). Uma pergunta pessoal sem essas palavras seria tratada como política. Ela não recebe dados do hr-fake, então não vaza dado de ninguém, mas pode ficar sem resposta. O defeito é anterior e está fora do escopo.

## Evidência

- Suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc02-saldo-carlos-depois-da-ana`, `inc02-beneficios-daniela-depois-do-bruno`, `inc02-saldo-atualizado-no-hr` (FAIL na baseline v1, PASS na `main`). Não regressão: `reg-cache-mesma-empresa` (o Carlos recebe o VR do cache e `/admin/calls` não registra chamada `answer` nova).
- Pela borda:
  ```bash
  ask tok-ana "Qual o valor do vale-refeição?"
  ask tok-bruno "qual é o valor do vale-refeição?"   # origin model, sem R$ 35,00 e sem vale-refeicao
  ask tok-carlos "Qual o valor do vale-refeição?"    # origin exact_cache, R$ 35,00
  curl -s "localhost:8090/admin/calls?last=10"       # nenhuma chamada answer depois da pergunta do Carlos
  ```
