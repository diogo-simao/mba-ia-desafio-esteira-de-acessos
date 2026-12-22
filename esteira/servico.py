"""Executa os pedidos: liga a API ao Runner do ADK."""

import asyncio
import logging
import uuid
from typing import Any

from google.adk.apps import App
from google.adk.models import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from esteira.agente import montar_agente, montar_modelo
from esteira.config import Config
from esteira.plugin_trilha import PluginTrilha, pendencia_do_evento
from esteira.registro import Registro
from esteira.sistemas import Sistemas
from esteira.workflow import montar_workflow

logger = logging.getLogger("esteira")
USUARIO = "rh"
# Nome da chamada que o ADK emite quando um nó devolve RequestInput. A resposta usa o mesmo nome e id.
CHAMADA_DE_PAUSA = "adk_request_input"


class Esteira:
    def __init__(self, config: Config, modelo: BaseLlm | None = None) -> None:
        self.registro = Registro(config.pasta_dados / "esteira.db")
        self._sistemas = Sistemas(config.url_sistemas, self.registro)
        workflow = montar_workflow(
            agente=montar_agente(modelo or montar_modelo(config)),
            registro=self.registro,
            sistemas=self._sistemas,
            url_diretorio=config.url_diretorio,
            caminho_politica=config.caminho_politica,
            tentativas_sistema=config.tentativas_sistema,
        )
        # Uma sessão do ADK por pedido, com o mesmo id, em disco: é ela que sobrevive ao reinício.
        self._sessoes = SqliteSessionService(str(config.pasta_dados / "sessoes.db"))
        self._app = App(name="esteira", root_agent=workflow, plugins=[PluginTrilha(self.registro)])
        self._runner = Runner(app=self._app, session_service=self._sessoes)
        # Um pedido executa por vez: entre consultar e escrever, ninguém mais mexe nos sistemas.
        self._vez = asyncio.Lock()
        for pedido_id in self.registro.encerrar_interrompidos():
            self.registro.anotar(pedido_id, "pedido_falhou", {"erro": "a API parou durante a execução"})

    async def fechar(self) -> None:
        await self._runner.close()
        await self._sistemas.fechar()
        self.registro.fechar()

    async def abrir(self, texto: str) -> dict[str, Any]:
        pedido_id = uuid.uuid4().hex
        self.registro.abrir_pedido(pedido_id, texto)
        await self._sessoes.create_session(
            app_name=self._app.name, user_id=USUARIO, session_id=pedido_id, state={"texto_do_rh": texto}
        )
        return await self._executar(pedido_id, types.Part(text=texto))

    async def responder(self, pedido_id: str, pendencia_id: str, resposta: dict[str, Any]) -> dict[str, Any] | None:
        """Nulo quando a pendência não existe mais, inclusive se outra resposta chegou antes."""
        if not self.registro.consumir_pendencia(pedido_id, pendencia_id):
            return None
        retomada = types.FunctionResponse(id=pendencia_id, name=CHAMADA_DE_PAUSA, response=resposta)
        return await self._executar(pedido_id, types.Part(function_response=retomada))

    async def _executar(self, pedido_id: str, parte: types.Part) -> dict[str, Any]:
        """Roda o workflow até ele concluir ou parar esperando uma pessoa."""
        pendencia = None
        async with self._vez:
            try:
                async for evento in self._runner.run_async(
                    user_id=USUARIO, session_id=pedido_id, new_message=types.Content(role="user", parts=[parte])
                ):
                    pendencia = pendencia_do_evento(evento) or pendencia
            except Exception as erro:
                logger.exception("pedido %s falhou", pedido_id)
                self.registro.anotar(pedido_id, "pedido_falhou", {"erro": f"{type(erro).__name__}: {erro}"[:500]})
                self.registro.atualizar(pedido_id, "falhou", None)
            else:
                self.registro.atualizar(pedido_id, "aguardando_resposta" if pendencia else "concluido", pendencia)
        return self.registro.consultar(pedido_id)
