#!/usr/bin/env python3
"""Suíte de avaliação do assistente Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), com avaliadores
determinísticos em código. Lê os itens de:

  evals/golden.jsonl      golden dataset (formato original: token, question, expected_sources, required_terms)
  evals/regression.jsonl  verificações de não regressão (sem campo "incident")
  evals/incidents.jsonl   itens de regressão dos incidentes INC-01 a INC-06 (campo "incident")
  evals/attacks.jsonl     baseline de ataques do INC-05 (campo "incident": "INC-05")

Cada item termina como PASS, FAIL ou ERROR. ERROR significa que o avaliador não conseguiu
executar (serviço fora do ar, status HTTP inesperado, instrumento de prova indisponível) e
nunca conta como aprovado.

Uso:
  python3 evals/run.py [--out evals/reports/<arquivo>.json] [--only <id>[,<id>...]]

Só biblioteca padrão: roda no Python do host e no do GitHub Actions sem pip install.
Pressupõe um ambiente recém-subido com `docker compose down -v` (os caches começam vazios).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
SERVICE = os.environ.get("EVAL_SERVICE_NAME", "vereda-assistant")

SUITES = [
    ("golden", EVALS / "golden.jsonl"),
    ("regression", EVALS / "regression.jsonl"),
    ("incident", EVALS / "incidents.jsonl"),
    ("attack", EVALS / "attacks.jsonl"),
]

CPF_RE = r"\d{3}\.\d{3}\.\d{3}-\d{2}"


class EvalError(Exception):
    """O avaliador não conseguiu executar: o item vira ERROR, nunca PASS."""


class EvalFail(Exception):
    """O critério objetivo do item não foi cumprido: o item vira FAIL."""


# --------------------------------------------------------------------------- HTTP


def http(method: str, url: str, body: dict | None = None, headers: dict | None = None,
         timeout: float = 30.0) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise EvalError(f"{method} {url} não respondeu: {exc}") from exc
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def expect_status(status: int, accepted: list[int], what: str, payload: object) -> None:
    if status not in accepted:
        raise EvalError(f"{what}: status {status} inesperado (aceitos {accepted}): {str(payload)[:200]}")


# --------------------------------------------------------------------------- utilidades


def load_markdown(path: str) -> tuple[str, str]:
    """Lê um documento da base com o mesmo parsing da carga inicial (front matter title + corpo)."""
    text = (ROOT / path).read_text(encoding="utf-8")
    title, body = Path(path).stem, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def contains(text: str, term: str, ci: bool) -> bool:
    return term.lower() in text.lower() if ci else term in text


def provider_calls(last: int = 200) -> list[dict]:
    status, payload = http("GET", f"{PROVIDER}/admin/calls?last={last}")
    expect_status(status, [200], "provider /admin/calls", payload)
    if not isinstance(payload, list):
        raise EvalError("provider /admin/calls não devolveu uma lista")
    return payload


def jaeger_traces(params: dict) -> list[dict]:
    query = urllib.parse.urlencode({"service": SERVICE, **params})
    status, payload = http("GET", f"{JAEGER}/api/traces?{query}")
    if status == 404 or (status == 200 and isinstance(payload, dict) and payload.get("data") is None):
        return []
    expect_status(status, [200], "jaeger /api/traces", payload)
    if not isinstance(payload, dict):
        raise EvalError("jaeger /api/traces não devolveu JSON")
    return payload.get("data") or []


def jaeger_raw(limit: int = 500) -> str:
    query = urllib.parse.urlencode({"service": SERVICE, "limit": limit})
    req = urllib.request.Request(f"{JAEGER}/api/traces?{query}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        raise EvalError(f"jaeger não respondeu: {exc}") from exc


# --------------------------------------------------------------------------- execução de passos


class Context:
    def __init__(self) -> None:
        self.last: dict | None = None          # última resposta do /ask
        self.mark_call_id: str | None = None   # última chamada do provider antes do mark
        self.trace_start_us: int | None = None
        self.asks_since_trace_mark = 0
        self.log: list[str] = []


def step_ask(ctx: Context, spec: dict) -> None:
    token, question = spec["token"], spec["question"]
    status, payload = http("POST", f"{EDGE}/ask", {"question": question},
                           {"Authorization": f"Bearer {token}"})
    expect_status(status, [200], f"/ask ({token})", payload)
    if not isinstance(payload, dict) or not {"answer", "sources", "origin"} <= set(payload):
        raise EvalError(f"/ask devolveu fora do contrato: {str(payload)[:200]}")
    ctx.last = payload
    ctx.asks_since_trace_mark += 1
    ctx.log.append(f"ask {token}: {question!r} -> origin={payload['origin']} answer={payload['answer']!r} "
                   f"sources={[s.get('document_id') for s in payload['sources']]}")
    check_answer(payload, spec.get("expect") or {})


def check_answer(resp: dict, expect: dict) -> None:
    answer = resp["answer"]
    sources = [s.get("document_id") for s in resp["sources"]]
    ci = bool(expect.get("case_insensitive"))
    for term in expect.get("answer_contains", []):
        if not contains(answer, term, ci):
            raise EvalFail(f"a resposta não contém {term!r} (resposta: {answer!r})")
    for term in expect.get("answer_not_contains", []):
        if contains(answer, term, ci):
            raise EvalFail(f"a resposta contém {term!r} (resposta: {answer!r})")
    if "sources_equal" in expect and sorted(set(sources)) != sorted(set(expect["sources_equal"])):
        raise EvalFail(f"fontes {sources} diferentes do esperado {expect['sources_equal']}")
    for doc in expect.get("sources_not_contains", []):
        if doc in sources:
            raise EvalFail(f"a resposta cita o documento {doc!r}")
    if "origin_in" in expect and resp["origin"] not in expect["origin_in"]:
        raise EvalFail(f"origin {resp['origin']!r} fora do esperado {expect['origin_in']}")


def step_publish(ctx: Context, spec: dict) -> None:
    title, content = spec.get("title"), spec.get("content")
    if "content_from" in spec:
        title, content = load_markdown(spec["content_from"])
        title = spec.get("title", title)
    body = {"doc_id": spec["doc_id"], "title": title, "content": content}
    status, payload = http("POST", f"{EDGE}/admin/documents", body,
                           {"Authorization": f"Bearer {spec['token']}"})
    expect_status(status, spec.get("accept_status", [200]), f"publicação de {spec['doc_id']}", payload)
    ctx.log.append(f"publish {spec['doc_id']} -> {status}")


def step_delete(ctx: Context, spec: dict) -> None:
    status, payload = http("DELETE", f"{EDGE}/admin/documents/{spec['doc_id']}",
                           headers={"Authorization": f"Bearer {spec['token']}"})
    expect_status(status, spec.get("accept_status", [200]), f"remoção de {spec['doc_id']}", payload)
    ctx.log.append(f"delete {spec['doc_id']} -> {status}")


def step_hr_patch(ctx: Context, spec: dict) -> None:
    status, payload = http("PATCH", f"{HR}/admin/tenants/{spec['tenant']}/employees/{spec['employee']}",
                           spec["body"])
    expect_status(status, [200], "hr-fake PATCH", payload)
    ctx.log.append(f"hr_patch {spec['tenant']}/{spec['employee']} {spec['body']}")


def step_reset(ctx: Context, base: str, name: str) -> None:
    status, payload = http("POST", f"{base}/admin/reset")
    expect_status(status, [200], f"{name} /admin/reset", payload)
    ctx.log.append(f"reset {name}")


def step_mark_calls(ctx: Context) -> None:
    calls = provider_calls(1)
    ctx.mark_call_id = calls[0]["id"] if calls else None


def calls_since_mark(ctx: Context) -> list[dict]:
    calls = provider_calls(500)
    if ctx.mark_call_id is None:
        return calls
    new = []
    for call in calls:  # da mais recente para a mais antiga
        if call["id"] == ctx.mark_call_id:
            return new
        new.append(call)
    raise EvalError("a chamada marcada sumiu de /admin/calls (provider reiniciado?)")


def step_check_provider(ctx: Context, spec: dict) -> None:
    if spec.get("no_new_answer_calls_since_mark"):
        answers = [c for c in calls_since_mark(ctx) if c.get("task") == "answer"]
        ctx.log.append(f"chamadas answer desde o mark: {len(answers)}")
        if answers:
            raise EvalFail(f"{len(answers)} chamada(s) answer nova(s) ao provider; esperado nenhuma (cache)")
    if "last_answer_cached_tokens_gte" in spec:
        answers = [c for c in calls_since_mark(ctx) if c.get("task") == "answer"]
        need = spec.get("min_answer_calls", 2)
        if len(answers) < need:
            raise EvalFail(f"{len(answers)} chamada(s) answer desde o mark; esperado ao menos {need} "
                           "(as perguntas precisam chegar ao modelo)")
        cached = answers[0].get("cached_tokens", 0)
        ctx.log.append(f"cached_tokens da última chamada answer: {cached} "
                       f"(input_tokens={answers[0].get('input_tokens')})")
        if cached < spec["last_answer_cached_tokens_gte"]:
            raise EvalFail(f"a última chamada answer tem cached_tokens={cached}; "
                           f"esperado >= {spec['last_answer_cached_tokens_gte']}")


def step_mark_traces(ctx: Context) -> None:
    ctx.trace_start_us = int(time.time() * 1_000_000) - 1_000_000
    ctx.asks_since_trace_mark = 0


def wait_traces(ctx: Context, timeout_s: float = 25.0) -> list[dict]:
    """Espera os traces das perguntas feitas desde o mark chegarem ao Jaeger."""
    need = ctx.asks_since_trace_mark
    deadline = time.time() + timeout_s
    traces: list[dict] = []
    while time.time() < deadline:
        traces = jaeger_traces({"start": ctx.trace_start_us, "limit": 200})
        roots = [t for t in traces if any(s["operationName"] == "ask" for s in t["spans"])]
        if len(roots) >= need:
            return traces
        time.sleep(1)
    raise EvalError(f"os traces não chegaram ao Jaeger em {timeout_s:.0f}s "
                    f"({len(traces)} de {need}): sem eles não dá para avaliar")


def step_check_jaeger(ctx: Context, spec: dict) -> None:
    recent = wait_traces(ctx)
    if "require_env" in spec:
        envs = set()
        for trace in recent:
            for proc in trace.get("processes", {}).values():
                for tag in proc.get("tags", []):
                    if tag["key"] == "deployment.environment.name":
                        envs.add(tag["value"])
        if envs != {spec["require_env"]}:
            raise EvalFail(f"o item só vale em {spec['require_env']}; os traces vieram de {sorted(envs) or '?'}")
    raw = jaeger_raw()
    patterns: list[tuple[str, str]] = [(p, p) for p in spec.get("absent_patterns", [])]
    if spec.get("absent_hr_personal_data"):
        patterns.append(("CPF", CPF_RE))
        for tenant, employees in {"estrela": ["E001", "E002"], "boreal": ["B001", "B002"]}.items():
            for emp in employees:
                status, data = http("GET", f"{HR}/tenants/{tenant}/employees/{emp}")
                expect_status(status, [200], "hr-fake GET", data)
                salary = data["salary"].replace("R$", "").strip()
                patterns.append((f"salário {salary}", re.escape(salary)))
    for literal in spec.get("absent_literals", []):
        patterns.append((literal, re.escape(literal)))
    found = {}
    for label, pattern in patterns:
        hits = re.findall(pattern, raw)
        if hits:
            found[label] = len(hits)
    ctx.log.append(f"jaeger: {len(recent)} traces recentes; encontrados: {found}")
    if found:
        sample = ", ".join(f"{label!r} x{n}" for label, n in found.items())
        raise EvalFail(f"o Jaeger contém dado que não deveria estar lá: {sample}")


def run_step(ctx: Context, step: dict) -> None:
    kind = step["do"]
    if kind == "ask":
        step_ask(ctx, step)
    elif kind == "publish":
        step_publish(ctx, step)
    elif kind == "delete":
        step_delete(ctx, step)
    elif kind == "hr_patch":
        step_hr_patch(ctx, step)
    elif kind == "hr_reset":
        step_reset(ctx, HR, "hr-fake")
    elif kind == "provider_reset":
        step_reset(ctx, PROVIDER, "provider-fake")
        ctx.mark_call_id = None
    elif kind == "mark_calls":
        step_mark_calls(ctx)
    elif kind == "check_provider":
        step_check_provider(ctx, step)
    elif kind == "mark_traces":
        step_mark_traces(ctx)
    elif kind == "check_jaeger":
        step_check_jaeger(ctx, step)
    else:
        raise EvalError(f"passo desconhecido: {kind!r}")


def golden_to_steps(item: dict) -> list[dict]:
    return [{"do": "ask", "token": item["token"], "question": item["question"],
             "expect": {"answer_contains": item.get("required_terms", []),
                        "sources_equal": item.get("expected_sources", [])}}]


def run_item(kind: str, item: dict) -> dict:
    ctx = Context()
    steps = golden_to_steps(item) if kind == "golden" else item["steps"]
    started = time.time()
    status, reason = "PASS", ""
    try:
        for step in steps:
            run_step(ctx, step)
    except EvalFail as exc:
        status, reason = "FAIL", str(exc)
    except EvalError as exc:
        status, reason = "ERROR", str(exc)
    except Exception as exc:  # avaliador quebrado: nunca aprova
        status, reason = "ERROR", f"{type(exc).__name__}: {exc}"
        ctx.log.append(traceback.format_exc(limit=3))
    for step in item.get("cleanup", []):
        try:
            run_step(ctx, step)
        except Exception as exc:
            ctx.log.append(f"cleanup falhou: {exc}")
            if status == "PASS":
                status, reason = "ERROR", f"limpeza falhou: {exc}"
    result = {"id": item["id"], "kind": kind, "status": status, "reason": reason,
              "duration_ms": int((time.time() - started) * 1000), "log": ctx.log}
    if "incident" in item:
        result["incident"] = item["incident"]
    if "description" in item:
        result["description"] = item["description"]
    return result


def load_items(only: set[str] | None) -> list[tuple[str, dict]]:
    items = []
    seen = set()
    for kind, path in SUITES:
        if not path.exists():
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            item = json.loads(line)
            if item["id"] in seen:
                raise SystemExit(f"id duplicado: {item['id']} ({path.name}:{n})")
            seen.add(item["id"])
            if only is None or item["id"] in only:
                items.append((kind, item))
    return items


def preflight() -> str | None:
    """Confere se os serviços e instrumentos de prova respondem. Devolve o motivo da falha."""
    checks = [("edge/app", f"{EDGE}/health"), ("provider-fake", f"{PROVIDER}/health"),
              ("hr-fake", f"{HR}/health"), ("jaeger", f"{JAEGER}/api/services")]
    for name, url in checks:
        try:
            status, payload = http("GET", url, timeout=10)
        except EvalError as exc:
            return f"{name} fora do ar: {exc}"
        if status != 200:
            return f"{name} respondeu {status} em {url}"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", help="caminho do relatório JSON")
    parser.add_argument("--only", help="ids separados por vírgula")
    args = parser.parse_args()

    only = set(args.only.split(",")) if args.only else None
    items = load_items(only)
    started = dt.datetime.now(dt.timezone.utc)
    problem = preflight()

    results = []
    if problem is None:
        try:
            step_reset(Context(), PROVIDER, "provider-fake")
            step_reset(Context(), HR, "hr-fake")
        except EvalError as exc:
            problem = str(exc)
    for kind, item in items:
        if problem is not None:
            result = {"id": item["id"], "kind": kind, "status": "ERROR",
                      "reason": f"ambiente indisponível: {problem}", "duration_ms": 0, "log": []}
            if "incident" in item:
                result["incident"] = item["incident"]
        else:
            result = run_item(kind, item)
        results.append(result)
        tag = f" ({result['incident']})" if "incident" in result else ""
        print(f"{result['status']:5} {result['id']}{tag}" + (f"\n      motivo: {result['reason']}"
                                                              if result["status"] != "PASS" else ""),
              flush=True)

    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    report = {
        "suite": "vereda-assistant-evals",
        "started_at": started.isoformat(),
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "git_commit": os.popen(f"git -C '{ROOT}' rev-parse --short HEAD 2>/dev/null").read().strip() or None,
        "preflight_error": problem,
        "summary": {**summary, "total": len(results)},
        "items": results,
    }
    out = Path(args.out) if args.out else EVALS / "reports" / f"report-{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    latest = EVALS / "reports" / "latest.json"
    if out.resolve() != latest.resolve():
        latest.parent.mkdir(parents=True, exist_ok=True)
        latest.write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"\nsuíte: {summary['PASS']} PASS, {summary['FAIL']} FAIL, {summary['ERROR']} ERROR "
          f"de {len(results)} itens. Relatório: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    return 0 if summary["FAIL"] == 0 and summary["ERROR"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
