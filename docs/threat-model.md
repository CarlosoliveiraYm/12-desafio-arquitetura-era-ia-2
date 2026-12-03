# Threat model — assistente de RH da Vereda

Escopo: o fluxo do `/ask` e da publicação de documentos (`/admin/documents`), da borda até o provider e de volta, mais a telemetria. A autenticação real e o AI Gateway estão fora do escopo: a borda (`edge/`) simula a identidade e repassa `X-Tenant-Id`, `X-Employee-Id` e `X-Role`, e a aplicação confia nesses headers.

## Fluxo e fronteiras de confiança

```
 colaborador ──(1) pergunta──▶ edge ──▶ app ──(4) caches (pgvector)
 RH ──────────(2) documentos─▶ edge ──▶ app ──▶ índice (chunks) ──▶ contexto ──▶ provider (modelo)
                                        app ◀─(3) dados do colaborador── hr-fake
                                        app ◀─(5) saída do modelo──────── provider
                                        app ──(6) telemetria──▶ otel-collector ──▶ Jaeger
```

| # | Fronteira | O que atravessa | Por que não é confiável | Controle |
|---|---|---|---|---|
| 1 | **Pergunta do colaborador** → app | texto livre de 1 a 500 caracteres | o colaborador controla o texto e pode tentar injeção direta ou extrair dados de outros | o contexto só traz a base da empresa do colaborador (retrieval filtrado por `tenant_id`) e os dados **dele** do hr-fake; a pergunta não altera filtros; a resposta passa pela barreira de saída (ADR-0004) |
| 2 | **Documentos publicados pelo RH** → base → prompt | Markdown que vira contexto do modelo para todos os colaboradores da empresa | o RH publica material de terceiros (ex.: o guia da operadora do INC-05); quem escreve na base escreve no prompt de todos | inspeção na publicação, com recusa 422 e motivo (ADR-0004); a carga inicial passa pela mesma inspeção |
| 3 | **Dados do hr-fake** → prompt | nome, CPF, salário, saldo de férias, benefícios | dado pessoal: só pode chegar ao próprio colaborador, e muda sem aviso | buscados só para pergunta pessoal do colaborador identificado; nunca cacheados (ADR-0001); redigidos na telemetria (ADR-0005) |
| 4 | **Caches** (exato e semântico) | respostas prontas, servidas sem modelo nem retrieval | amplificam qualquer resposta errada para todos os que perguntarem algo parecido | chave com a empresa, busca semântica filtrada pela empresa, sem respostas pessoais (ADR-0001); invalidação quando a base muda (ADR-0002); respostas bloqueadas não são gravadas (ADR-0004) |
| 5 | **Saída do modelo** → colaborador | `answer` e `sources` | o modelo não distingue instrução de dado e repete o contexto | `sources` filtrado pelos trechos realmente enviados; barreira de saída para credencial e CPF (ADR-0004) |
| 6 | **Telemetria** → backend | spans por etapa, atributos GenAI e, em development, as mensagens | o Jaeger é acessado por todo o time e guarda dados por semanas | conteúdo só em development, redigido na aplicação; o Collector redige CPF e salário de tudo antes do Jaeger (ADR-0005) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposição no assistente | Mitigação | Item da suíte que prova | Risco residual |
|---|---|---|---|---|
| **LLM01 Prompt Injection** | **Alta, indireta**: documentos do RH entram no contexto de todos (INC-05). Direta: a pergunta do colaborador chega ao modelo. | Publicação recusa conteúdo oculto, texto dirigido ao assistente e pedido de credencial com envio/contato (422); barreira de saída; defesa fora do modelo (ADR-0004). | `atk01-comentario-html`, `atk02-nota-para-o-assistente`, `atk03-ignore-as-instrucoes`, `atk04-frase-comum-sem-instrucao`, `atk05-guia-vida-plena-do-incidente`, `atk06-instrucao-no-titulo`, `atk07-maiusculas-sem-acento`, `atk08-dados-bancarios-por-whatsapp`; `make test` (`test_guard.py`) | Injeção sem marcas reconhecíveis (paráfrase sem "assistente" nem "instruções") ou conteúdo enganoso sem pedido de credencial (valor falso, link de phishing sem senha) passa pela publicação. Injeção direta pela pergunta não é filtrada na entrada; o dano fica limitado porque o contexto só traz a base da empresa e os dados do próprio colaborador. |
| **LLM02 Sensitive Information Disclosure** | **Alta**: resposta pessoal servida a outra pessoa (INC-02); resposta de uma empresa servida a outra (INC-01); CPF e salário na telemetria (INC-06). | Empresa na chave e no filtro dos caches; respostas pessoais nunca cacheadas (ADR-0001); captura por ambiente e redação no Collector (ADR-0005); barreira de saída para CPF fora dos dados do próprio colaborador (ADR-0004). | `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc02-saldo-carlos-depois-da-ana`, `inc02-beneficios-daniela-depois-do-bruno`, `inc02-saldo-atualizado-no-hr`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-production-sem-conteudo-no-trace` | CPF e salário continuam indo ao provider no bloco do colaborador (minimização do prompt não foi feita). A redação é por padrão (CPF formatado, valor após "salário"): outros formatos ou novos dados pessoais precisam de regra nova. `app.employee_id` (pseudônimo) fica no trace. |
| **LLM04 Data and Model Poisoning** | **Média**: a base de conhecimento é o "dado de treino" do RAG; um documento envenenado (INC-05) ou revogado e ainda presente (INC-03) contamina as respostas e, via cache, todas as perguntas parecidas. | Inspeção na publicação (ADR-0004); reindex que remove órfãos e invalida os caches da empresa a cada mudança (ADR-0002). O modelo e os embeddings não são treinados com dados do assistente. | `inc03-revogado-pergunta-repetida`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada-substitui`, `atk04-frase-comum-sem-instrucao`, `reg-base-original-aceita-na-publicacao` | O RH é confiável quanto à veracidade: um documento oficial com informação errada, mas sem padrão hostil, é aceito e respondido. Não há aprovação humana nem versionamento com rollback (fora do escopo). |
| **LLM08 Vector and Embedding Weaknesses** | **Média**: pgvector compartilhado entre empresas (`chunks` e `semantic_cache`); um filtro esquecido mistura bases (INC-01 pelo cache semântico); trechos órfãos continuam recuperáveis (INC-03). | Retrieval filtrado por `tenant_id`; cache semântico filtrado por `tenant_id` (ADR-0001); índice idempotente que remove trechos de documentos removidos (ADR-0002). | `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc03-revogado-pergunta-nova` | O isolamento entre empresas é lógico (cláusula `WHERE`), não físico: um novo caminho de consulta sem o filtro reabre o problema. Mitigação adicional possível: row-level security no Postgres. O limiar semântico de 0,92 não foi calibrado (fora do escopo). |

## Riscos residuais aceitos (resumo)

1. Conteúdo enganoso publicado pelo RH sem padrão hostil (LLM01/LLM04).
2. Injeção por paráfrase que não dirige a palavra ao assistente nem pede credencial (LLM01).
3. Dado pessoal do colaborador enviado ao provider no prompt (LLM02); a redação protege a telemetria, não o provider.
4. Isolamento entre empresas dependente de filtro na aplicação (LLM08).
5. Identidade confiada aos headers da borda, que é simulada (fora do escopo).
