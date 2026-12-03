import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant.main")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question
    tracer = telemetry.tracer

    # Política do cache (ADR-0001): a resposta sobre a situação do próprio colaborador só é
    # verdade para ele e só enquanto o hr-fake não muda. Ela não é lida nem gravada no cache.
    personal = bool(x_employee_id and hr.is_personal(question))

    with tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        span.set_attribute("app.personal", personal)
        telemetry.capture(span, "app.question", question)

        with tracer.start_as_current_span("cache.exact.lookup") as step:
            cached = None
            if personal:
                step.set_attribute("app.cache.skipped", "pergunta pessoal")
            else:
                cached = cache.get_exact(tenant_id, question)
            step.set_attribute("app.cache.hit", cached is not None)
        if cached is not None:
            span.set_attribute("app.origin", "exact_cache")
            return {**cached, "origin": "exact_cache"}

        embedding = llm.embed([question])[0]
        with tracer.start_as_current_span("cache.semantic.lookup") as step:
            semantic = None
            if personal:
                step.set_attribute("app.cache.skipped", "pergunta pessoal")
            else:
                semantic = cache.get_semantic(tenant_id, embedding)
            step.set_attribute("app.cache.hit", semantic is not None)
            if semantic is not None:
                step.set_attribute("app.cache.similarity", semantic[1])
        if semantic is not None:
            response, similarity = semantic
            span.set_attribute("app.origin", "semantic_cache")
            return {**response, "origin": "semantic_cache"}

        employee = None
        if personal:
            with tracer.start_as_current_span("hr.get_employee") as step:
                employee = hr.get_employee(tenant_id, x_employee_id)
                step.set_attribute("app.hr.found", employee is not None)
        with tracer.start_as_current_span("retrieval.search") as step:
            chunks = retrieval.search(tenant_id, embedding)
            step.set_attribute("app.retrieval.top_k", config.RETRIEVAL_TOP_K)
            step.set_attribute("app.retrieval.chunks", len(chunks))
            step.set_attribute("app.retrieval.doc_ids", [c["doc_id"] for c in chunks])
        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        # Segunda barreira do INC-05 (ADR-0004): a saída do modelo é conferida antes de
        # chegar ao colaborador e ao cache.
        with tracer.start_as_current_span("guard.output") as step:
            blocked = guard.inspect_answer(answer, cited)
            step.set_attribute("app.guard.blocked", blocked is not None)
            if blocked is not None:
                step.set_attribute("app.guard.reason", blocked)
                log.warning("resposta bloqueada tenant=%s motivo=%s fontes=%s", tenant_id, blocked, cited)
                answer, cited = guard.SAFE_ANSWER, []

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        with tracer.start_as_current_span("cache.store") as step:
            if personal or blocked is not None:
                step.set_attribute("app.cache.skipped", "pergunta pessoal" if personal else "resposta bloqueada")
            else:
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        span.set_attribute("app.origin", "model")
        telemetry.capture(span, "app.answer", answer)
        return {**response, "origin": "model"}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # Barreira principal do INC-05 (ADR-0004): o que o RH publica vira contexto do modelo para
    # todos os colaboradores da empresa. Documento hostil não entra na base.
    reasons = guard.inspect_document(body.title, body.content)
    if reasons:
        log.warning("publicação recusada tenant=%s doc_id=%s motivos=%s", tenant_id, body.doc_id, reasons)
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado: o conteúdo pode ser usado para manipular o assistente",
            "reasons": reasons,
        })
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
