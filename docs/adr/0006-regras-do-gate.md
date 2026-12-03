# 0006. Aprovar uma versão por comparação pareada com a baseline, item a item

- Status: aceita
- Data: 2026-12-03
- Nível: corporativa

## Contexto

Os seis incidentes responderam `200`, e nenhum alerta disparou. Um gate de média ("reprovar abaixo de 0,80") não diz o que piorou, deixa um item crítico quebrar enquanto a média sobe e conta como aprovado um avaliador que não executou. A decisão de aceitar uma mudança acontece no PR, então o gate precisa rodar lá, igual ao ambiente local.

## Opções consideradas

1. Limiar sobre a taxa de aprovação da suíte.
2. Exigir 100% de aprovação. Não tem ponto de comparação e não distingue item novo, item conhecido como quebrado e regressão.
3. Comparação pareada com uma baseline congelada, com regras explícitas por tipo de item.

## Decisão

Opção 3, implementada em `evals/gate.py` (comando único: `make gate` ou `python3 evals/gate.py`). O gate roda a suíte (`evals/run.py`) e compara cada item com o mesmo item em `evals/baselines/v1-baseline.json`, o relatório da aplicação recebida gerado na tag `v1-baseline`.

O gate **reprova** (código de saída 1) quando:

1. um item que passava na baseline não passa agora (regressão);
2. um item de incidente ou um ataque (com campo `incident`) não passa agora, qualquer que seja o estado na baseline;
3. um avaliador não consegue executar (`ERROR`: serviço fora do ar, status HTTP inesperado, trace que não chega ao Jaeger). Um avaliador quebrado nunca conta como aprovado, e a suíte também marca `ERROR` em todos os itens quando a verificação prévia dos serviços falha;
4. um item novo, sem estado na baseline, não passa;
5. um item da baseline sumiu da suíte (apagar o item não é jeito de aprovar).

Só é tolerado um item sem incidente que já falhava na baseline e continua falhando. Na v1, nenhum item está nesse estado.

A saída lista cada item com o estado na baseline e o atual. Para os que não passam, mostra o motivo e a regra aplicada, e termina com `gate: APROVADO` ou `gate: REPROVADO (...)`.

A baseline **não é regenerada na `main`**. Ela é o ponto de comparação: regenerá-la para "fazer passar" apaga a história.

O workflow `.github/workflows/gate.yml` roda em todo push e pull request. Ele sobe o ambiente do zero (`docker compose up -d --build --wait`), roda os testes unitários da defesa do INC-05 e o gate, e publica `evals/reports/` como artifact.

## Consequências

- Melhor: o gate diz exatamente qual item quebrou e por quê, e um incidente corrigido não volta sem reprovar o PR.
- Pior: a suíte pressupõe ambiente limpo (`docker compose down -v` antes), porque os itens dependem de caches vazios e da base original. Rodar duas vezes seguidas sem limpar pode dar FAIL por cache (por exemplo, no `inc04`, perguntas que já não chegam ao modelo).
- A vigiar: o tempo da suíte (~1 min) e a estabilidade dos itens que esperam o Jaeger (espera de até 25 s; se estourar, o item é `ERROR`, nunca `PASS`).

## Evidência

- `make gate` na `main` → `gate: APROVADO`.
- `git checkout --no-overlay v1-baseline -- app` + ambiente limpo + `make gate` → `gate: REPROVADO`, listando os itens de incidente com o motivo.
- `docker compose stop app` + `make gate` → `gate: REPROVADO (N avaliador(es) sem executar)`.
- Execuções do workflow: os links estão no README, na seção Gate e CI.
