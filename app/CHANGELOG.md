# Changelog do assistente

## 2026-12-03
- Cache de respostas por empresa: a empresa entra na chave do cache exato e filtra o cache semântico. Respostas sobre a situação do próprio colaborador não são mais cacheadas (INC-01, INC-02; ADR-0001).
- A reindexação remove os trechos de documentos removidos e invalida os caches da empresa quando a base muda (INC-03; ADR-0002).
- A data e a hora atuais saem do início do system prompt e vão para a mensagem do usuário: o system prompt fica estático e volta a aproveitar o cache de prefixo do provider (INC-04; ADR-0003).
- Publicação de documentos recusa conteúdo hostil com 422 e motivo; a resposta do modelo passa por uma barreira de saída antes de chegar ao colaborador (INC-05; ADR-0004).
- Traces por etapa via OpenTelemetry Collector, com atributos GenAI; conteúdo só em development; CPF e salário redigidos na aplicação e no Collector (INC-06; ADR-0005).

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
