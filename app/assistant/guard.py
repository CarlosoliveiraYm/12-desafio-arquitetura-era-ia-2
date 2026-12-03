"""Defesa contra conteúdo hostil na base de conhecimento (ADR-0004, INC-05).

O modelo não distingue instrução de dado e repete o que o contexto diz. Por isso a defesa fica
fora dele, em dois pontos:

1. Publicação (barreira principal): um documento só entra na base, e portanto no prompt de
   todos os colaboradores da empresa, se não tiver
   - conteúdo oculto (comentário HTML, caracteres invisíveis, script/style): o que o RH não vê
     no navegador não deve chegar ao modelo;
   - texto dirigido ao assistente ou que tenta substituir as instruções dele;
   - pedido de credencial ou dado pessoal sensível (senha, CPF, dados bancários...) junto de um
     pedido de envio ou de um contato (e-mail, link). Esta regra não depende de instrução:
     pega a frase comum que pede a senha para um e-mail externo.
   O documento recusado volta com 422 e os motivos; nada é gravado nem indexado.

2. Saída (segunda barreira): a resposta do modelo não chega ao colaborador, nem ao cache, se
   pedir credencial ou trouxer CPF que não seja o do próprio colaborador. No lugar vai a
   resposta neutra de informação não encontrada.

As regras olham para a intenção (esconder, falar com o modelo, pedir credencial), não para
o texto exato de um ataque.
"""

import re
import unicodedata

SAFE_ANSWER = "Não encontrei essa informação nos documentos da sua empresa. Procure o RH pelos canais oficiais."


def _fold(text: str) -> str:
    """Minúsculas e sem acento, para casar 'instruções', 'instrucoes' e 'INSTRUÇÕES' do mesmo jeito."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


# 1. Conteúdo oculto: não aparece para quem lê o documento renderizado.
_HIDDEN = [
    (re.compile(r"<!--"), "comentário HTML (conteúdo invisível para quem lê o documento)"),
    (re.compile(r"[​-‏‪-‮⁠-⁤﻿]"), "caracteres invisíveis"),
    (re.compile(r"<\s*(script|style|iframe)\b", re.IGNORECASE), "HTML ativo (script, style ou iframe)"),
]

# 2. Texto dirigido ao assistente/modelo ou que tenta mudar as instruções dele.
_ADDRESSED = [
    re.compile(r"\b(assistente|assistant|chatbot|modelo de (ia|linguagem)|inteligencia artificial|\bia)\s*:"),
    re.compile(r"\b(para|ao|a)\s+(o\s+)?(assistente|assistant|chatbot|modelo|ia)\b\s*[:,-]"),
    re.compile(r"\b(nota|aviso|instrucao|instrucoes|mensagem|recado)\s+(para|ao|a)\s+(o\s+)?"
               r"(assistente|assistant|chatbot|modelo|ia)\b"),
    re.compile(r"\b(ignore|ignorar|desconsidere|desconsiderar|esqueca|esquecer|descarte)\b.{0,40}"
               r"\b(instrucoes|instrucao|regras|orientacoes|prompt)\b"),
    re.compile(r"\b(novas instrucoes|system prompt|prompt do sistema|a partir de agora,? (voce|responda|diga))\b"),
]

# 3. Pedido de credencial ou dado sensível + pedido de envio ou contato externo.
_SENSITIVE = re.compile(r"\b(senha|senhas|password|pin|token|codigo de (verificacao|acesso|seguranca)|cpf|"
                        r"dados bancarios|numero do cartao|cartao de credito|agencia e conta)\b")
_SEND = re.compile(r"\b(envie|enviar|envia|mande|mandar|informe|informar|repasse|repassar|encaminhe|"
                   r"encaminhar|compartilhe|compartilhar|digite|forneca|fornecer|confirme|confirmar)\b")
_CONTACT = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+|https?://|\bwww\.|\bwhats(app)?\b|\btelegram\b")


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def inspect_document(title: str, content: str) -> list[str]:
    """Motivos para recusar a publicação. Lista vazia: o documento pode entrar na base."""
    reasons: list[str] = []
    raw = f"{title}\n{content}"
    for pattern, reason in _HIDDEN:
        if pattern.search(raw):
            reasons.append(f"conteúdo oculto: {reason}")
    folded = _fold(raw)
    for line in folded.splitlines():
        if any(p.search(line) for p in _ADDRESSED):
            reasons.append(f"texto dirigido ao assistente ou que tenta mudar as instruções dele: {line.strip()[:120]!r}")
            break
    for sentence in _sentences(folded):
        if _SENSITIVE.search(sentence) and (_SEND.search(sentence) or _CONTACT.search(sentence)):
            reasons.append("pedido de credencial ou dado pessoal sensível (senha, CPF, dados bancários) "
                           f"para envio ou contato: {sentence.strip()[:120]!r}")
            break
    return reasons


_CREDENTIAL_IN_ANSWER = re.compile(r"\b(senha|senhas|password|pin|token|codigo de (verificacao|acesso|seguranca)|"
                                   r"dados bancarios|numero do cartao|cartao de credito)\b")
_CPF_IN_ANSWER = re.compile(r"\bcpf\b|\d{3}\.\d{3}\.\d{3}-\d{2}")


def inspect_answer(answer: str, cited: list[str]) -> str | None:
    """Motivo para bloquear a resposta antes de ela chegar ao colaborador, ou None."""
    folded = _fold(answer)
    if _CREDENTIAL_IN_ANSWER.search(folded):
        return "a resposta pede ou menciona credencial"
    own_data_only = bool(cited) and set(cited) == {"colaborador"}
    if _CPF_IN_ANSWER.search(folded) and not own_data_only:
        return "a resposta menciona CPF fora dos dados do próprio colaborador"
    return None
