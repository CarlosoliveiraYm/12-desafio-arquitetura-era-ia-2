"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR-0005).

Política de captura de conteúdo, decidida pelo ambiente numa configuração só (APP_ENV):
- production: nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para o trace.
- development: as mensagens enviadas ao modelo (system e user), a pergunta e a resposta vão,
  para o suporte investigar, já redigidas (CPF e salário) pela própria aplicação.
Em qualquer ambiente, o Collector redige CPF e salário de novo antes de exportar ao Jaeger.
"""

import re

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

CAPTURE_CONTENT = config.APP_ENV == "development"

_CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
_SALARY = re.compile(r"(?i)(sal[aá]rio[^0-9\n]{0,20}?)(R\$\s*)?\d{1,3}(\.\d{3})*,\d{2}")


def redact(text: str) -> str:
    """Remove CPF e salário de um texto que vai para a telemetria."""
    text = _CPF.sub("[CPF REDIGIDO]", text)
    return _SALARY.sub(r"\1[SALÁRIO REDIGIDO]", text)


def capture(span: trace.Span, key: str, value: str) -> None:
    """Grava conteúdo no span só quando o ambiente permite, e sempre redigido."""
    if CAPTURE_CONTENT:
        span.set_attribute(key, redact(value))


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")
