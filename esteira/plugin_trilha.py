"""Plugin do ADK que leva para a trilha o que acontece dentro do framework.

Ele vê a conversa com o modelo, as pausas e as falhas de nó. O pedido estruturado, a
decisão do gestor e as chamadas aos sistemas são anotados por quem os produz, porque a
saída de um agente não chega ao plugin como saída de nó.
"""

from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from google.adk.models import LlmRequest, LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types

from esteira.registro import Registro


class PluginTrilha(BasePlugin):
    def __init__(self, registro: Registro) -> None:
        super().__init__(name="trilha")
        self._registro = registro

    async def on_user_message_callback(
        self, *, invocation_context: InvocationContext, user_message: types.Content
    ) -> None:
        for parte in user_message.parts or []:
            resposta = parte.function_response
            if resposta:
                detalhe = {"pendencia_id": resposta.id, "resposta": resposta.response}
                self._registro.anotar(invocation_context.session.id, "resposta_recebida", detalhe)
            elif parte.text:
                self._registro.anotar(invocation_context.session.id, "pedido_recebido", {"texto": parte.text})

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> None:
        partes = (llm_response.content.parts if llm_response.content else None) or []
        uso = llm_response.usage_metadata
        self._registro.anotar(
            callback_context.session.id,
            "resposta_do_modelo",
            {
                "modelo": llm_response.model_version,
                "texto": "".join(p.text or "" for p in partes if not p.thought),
                "tokens": uso.total_token_count if uso else None,
            },
        )

    async def on_model_error_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest, error: Exception
    ) -> None:
        self._registro.anotar(
            callback_context.session.id, "erro_do_modelo", {"modelo": llm_request.model, "erro": str(error)[:500]}
        )

    async def on_event_callback(self, *, invocation_context: InvocationContext, event: Event) -> None:
        pedido_id = invocation_context.session.id
        pergunta = pendencia_do_evento(event)
        if pergunta:
            etapa = "pergunta_ao_rh" if pergunta["tipo"] == "dado_faltante" else "aprovacao_solicitada"
            self._registro.anotar(pedido_id, etapa, pergunta)
        elif event.error_code:
            detalhe = {"no": event.node_info.name, "erro": event.error_code, "mensagem": event.error_message}
            self._registro.anotar(pedido_id, "tentativa_falhou", detalhe)


def pendencia_do_evento(event: Event) -> dict[str, Any] | None:
    """Traduz a pausa do ADK (uma chamada de função de longa duração) para a pendência da API."""
    esperando = event.long_running_tool_ids or set()
    for chamada in event.get_function_calls():
        if chamada.id in esperando:
            argumentos = chamada.args or {}
            payload = argumentos.get("payload") or {}
            return {
                "id": chamada.id,
                "tipo": payload.get("tipo"),
                "mensagem": argumentos.get("message"),
                **{k: v for k, v in payload.items() if k != "tipo"},
            }
    return None
