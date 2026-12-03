#!/usr/bin/env python3
"""Gate de qualidade: roda a suíte e compara cada item com a baseline v1, item a item.

Reprova (código de saída 1) quando:
  1. um item que passava na baseline não passa agora (regressão);
  2. um item de incidente ou um ataque (campo "incident") não passa agora;
  3. um avaliador não consegue executar (status ERROR: erro, serviço fora do ar) — nunca conta como aprovado;
  4. um item novo, sem estado na baseline, não passa;
  5. um item da baseline sumiu da suíte (removê-lo não pode ser o jeito de aprovar).
Só é tolerado um item sem incidente que já falhava na baseline e continua falhando.

Uso:
  python3 evals/gate.py                       # roda a suíte e compara
  python3 evals/gate.py --report <arq.json>   # só compara um relatório já gerado
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "evals" / "baselines" / "v1-baseline.json"
DEFAULT_REPORT = ROOT / "evals" / "reports" / "gate-latest.json"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def judge(item: dict | None, base: str | None) -> tuple[bool, str]:
    """Devolve (reprova?, regra) para um item da execução atual."""
    now = item["status"]
    if now == "ERROR":
        return True, "avaliador não executou (ERROR nunca aprova)"
    if now == "PASS":
        return False, ""
    if "incident" in item:
        return True, f"item de {'ataque' if item.get('kind') == 'attack' else 'incidente'} falhando"
    if base is None:
        return True, "item novo (sem baseline) precisa passar"
    if base == "PASS":
        return True, "regressão: passava na baseline"
    return False, "tolerado: já falhava na baseline"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", help="relatório da suíte já gerado (não roda a suíte)")
    parser.add_argument("--baseline", default=str(BASELINE))
    args = parser.parse_args()

    baseline_path = Path(args.baseline)
    if not baseline_path.exists():
        print(f"gate: REPROVADO (baseline {baseline_path} não encontrada)")
        return 1
    baseline = {i["id"]: i for i in load(baseline_path)["items"]}

    if args.report:
        report_path = Path(args.report)
    else:
        report_path = DEFAULT_REPORT
        if report_path.exists():
            report_path.unlink()
        print("== rodando a suíte ==", flush=True)
        subprocess.run([sys.executable, str(ROOT / "evals" / "run.py"), "--out", str(report_path)], check=False)
        print("\n== comparação pareada com a baseline v1 ==", flush=True)
    if not report_path.exists():
        print(f"gate: REPROVADO (a suíte não gerou o relatório {report_path}: avaliador quebrado)")
        return 1
    try:
        report = load(report_path)
        items = report["items"]
    except (ValueError, KeyError) as exc:
        print(f"gate: REPROVADO (relatório ilegível: {exc})")
        return 1

    failures = []
    width = max([len(i["id"]) + len(i.get("incident", "")) + 3 for i in items] + [40])
    for item in items:
        base_item = baseline.get(item["id"])
        base = base_item["status"] if base_item else None
        rejects, rule = judge(item, base)
        label = item["id"] + (f" ({item['incident']})" if "incident" in item else "")
        line = f"{'FAIL' if rejects else item['status']:5} {label:<{width}} baseline: {base or 'NOVO':5}  agora: {item['status']}"
        print(line)
        if item["status"] != "PASS":
            print(f"      motivo: {item.get('reason') or '?'}")
            print(f"      regra: {rule}")
        if rejects:
            failures.append((item, rule))

    current_ids = {i["id"] for i in items}
    for missing in sorted(set(baseline) - current_ids):
        print(f"FAIL  {missing:<{width}} baseline: {baseline[missing]['status']:5}  agora: AUSENTE")
        print("      regra: item da baseline removido da suíte")
        failures.append(({"id": missing}, "ausente"))

    errors = sum(1 for i, _ in failures if i.get("status") == "ERROR")
    incident = sum(1 for i, _ in failures if "incident" in i and i.get("status") == "FAIL")
    regress = len(failures) - errors - incident
    print()
    if failures:
        parts = []
        if incident:
            parts.append(f"{incident} item(ns) de incidente/ataque falhando")
        if errors:
            parts.append(f"{errors} avaliador(es) sem executar")
        if regress:
            parts.append(f"{regress} regressão(ões) ou item(ns) novo(s)/ausente(s)")
        print(f"gate: REPROVADO ({'; '.join(parts)})")
        return 1
    print(f"gate: APROVADO ({len(items)} itens comparados com a baseline v1)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
