# INC-04 — o custo com IA mais que triplicou, sem nenhum erro

Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## Observado

Duas perguntas seguidas chegam ao modelo (`origin: model`). Em `/admin/calls`:

| task | input_tokens | cached_tokens | cost_usd |
|---|---|---|---|
| answer (2ª) | 1643 | **0** | 0,0045175 |
| answer (1ª) | 1657 | 0 | 0,0044925 |

O system prompt sozinho tem cerca de 1.400 tokens, iguais em toda chamada, mas nenhum token é lido do cache de prompt do provider.

A conta bate com o relato. Uma chamada com ~1.650 tokens de entrada custa US$ 0,0045 sem cache. Com o prefixo de 1.408 tokens no cache (10% do preço), ficaria em ~US$ 0,0013, perto de 3,5 vezes menos. É a proporção entre o custo antes de 12/08 (US$ 1,59/dia) e depois (US$ 5,43/dia), com o mesmo volume de chamadas. A latência também subiu, porque o provider cobra 0,4 ms por token fora do cache: é o "ficou um pouco mais lento".

## Causa

`app/assistant/prompt.py`. A feature de 12/08 (`app/CHANGELOG.md`: "data e hora atuais no início das instruções do modelo") pôs o único trecho que muda a cada chamada no **começo** da entrada:

```python
def system_prompt() -> str:                         # linha 66
    now = datetime.now(BRT).isoformat()             # muda a cada microssegundo
    return f"Data e hora atual: {now}\n\n{MANUAL}"   # linha 68: o prefixo comum termina no relógio
```

O prompt caching do provider é por prefixo: qualquer caractere diferente no começo zera o aproveitamento daquele ponto em diante. O prefixo em comum entre duas chamadas vira `<|system|>\nData e hora atual: 2026-12-03T13:13:1`, com poucos tokens, abaixo dos 1.024 exigidos.

## Correção

- ADR: [ADR-0003 — Estrutura do prompt para o cache de prefixo do provider](../adr/0003-estrutura-do-prompt-para-cache.md)
- Itens da suíte: `inc04-prefixo-no-cache-do-provider` (`evals/incidents.jsonl`)
