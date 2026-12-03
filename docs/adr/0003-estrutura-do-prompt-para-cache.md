# 0003. Montar o prompt do estático para o variável, para aproveitar o cache de prefixo do provider

- Status: aceita
- Data: 2026-12-03
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

A fatura diária passou de US$ 1,59 para US$ 5,43 a partir de 12/08, com o mesmo volume de chamadas. O CHANGELOG de 12/08 registra que a data e a hora atuais passaram a entrar "no início das instruções do modelo". O cache de prompt do provider é por **prefixo**: a partir de 1.024 tokens iguais ao começo de uma chamada dos últimos 5 minutos, a entrada repetida custa 10%. Com o relógio na primeira linha, o prefixo comum entre duas chamadas acaba no segundo do horário, e `/admin/calls` mostra `cached_tokens: 0` em toda chamada `answer`.

O system prompt (`MANUAL`) tem ~5.600 caracteres, ~1.400 tokens: sozinho, ele já passa do limite de 1.024 tokens, se vier primeiro e idêntico.

Restrição: a feature de 12/08 continua. O modelo recebe a data e a hora atuais em toda chamada.

## Opções consideradas

1. Tirar a data e a hora do prompt. Resolve o custo e quebra a feature.
2. Arredondar o horário (por exemplo, para a hora cheia). O prefixo só se repetiria dentro da mesma hora, e a informação deixaria de ser a hora atual.
3. Ordenar o prompt do mais estável para o mais variável: o system prompt estático primeiro, e a data/hora e a pergunta depois.

## Decisão

Opção 3 (`app/assistant/prompt.py`):

- `system_prompt()` devolve só o `MANUAL`, idêntico em toda chamada.
- A linha `Data e hora atual: <ISO 8601, BRT>` vai na mensagem do usuário, entre `QUESTION:` e `CONTEXT:`. O provider ignora essas linhas para escolher a tarefa, mas elas chegam ao modelo, como chegariam num modelo real.

A conta, com a chamada medida: entrada de 1.639 tokens, dos quais 1.408 em comum com a chamada anterior (`<|system|>` + `MANUAL` + o início da mensagem do usuário, arredondados para baixo em blocos de 128).

- Antes: 1.639 × US$ 2,50/1M = **US$ 0,0041** de entrada por chamada.
- Depois: 231 × US$ 2,50/1M + 1.408 × US$ 0,25/1M = **US$ 0,0009** de entrada por chamada.

A entrada fica ~4,5 vezes mais barata. A latência também cai ~0,56 s por chamada (o provider cobra 0,4 ms por token fora do cache).

## Consequências

- Melhor: o custo de entrada volta ao patamar de antes de 12/08, e a resposta fica mais rápida.
- Regra para quem mexer no prompt: **nada que varie por chamada pode entrar antes do conteúdo estático**. Isso vale para data, empresa, colaborador e pergunta. Alterar o `MANUAL` zera o cache por até 5 minutos, o que é esperado.
- A vigiar: `gen_ai.usage.cache_read.input_tokens` no span `chat` e `cached_tokens` em `/admin/calls`. Uma queda para 0 indica que alguém quebrou o prefixo.

## Evidência

- Suíte: `inc04-prefixo-no-cache-do-provider` (FAIL na baseline v1 com `cached_tokens=0`, PASS na `main` com `cached_tokens=1408`).
- Pela borda:
  ```bash
  curl -s -X POST localhost:8090/admin/reset
  ask tok-daniela "Qual a operadora do plano de saúde?"
  ask tok-daniela "As férias coletivas são descontadas do saldo?"
  curl -s "localhost:8090/admin/calls?last=10"   # a chamada answer mais recente com cached_tokens >= 1024
  ```
- Data e hora no modelo: em development, o atributo `gen_ai.input.messages` do span `chat gpt-fake-large` mostra a linha `Data e hora atual: ...` na mensagem do usuário (veja o ADR-0005).
