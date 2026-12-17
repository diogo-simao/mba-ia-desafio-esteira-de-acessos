"""Consulta ao diretório da empresa, sempre pelo servidor MCP."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class DiretorioIndisponivel(Exception):
    """O servidor MCP não respondeu. O nó que consulta é repetido."""


class Diretorio:
    """Ferramentas do diretório dentro de uma sessão MCP aberta."""

    def __init__(self, sessao: ClientSession) -> None:
        self._sessao = sessao

    async def _chamar(self, ferramenta: str, **argumentos: Any) -> dict[str, Any]:
        resultado = await self._sessao.call_tool(ferramenta, argumentos)
        if resultado.isError:
            raise DiretorioIndisponivel(f"{ferramenta} respondeu erro: {resultado.content}")
        if resultado.structuredContent is not None:
            return resultado.structuredContent
        return json.loads(resultado.content[0].text)

    async def times(self) -> list[dict[str, Any]]:
        return (await self._chamar("listar_times"))["times"]

    async def cargos_e_niveis(self) -> tuple[list[dict[str, Any]], list[str]]:
        resposta = await self._chamar("listar_cargos")
        return resposta["cargos"], resposta["niveis"]

    async def colaborador(self, nome_ou_email: str) -> dict[str, Any] | None:
        resposta = await self._chamar("consultar_colaborador", nome_ou_email=nome_ou_email)
        return resposta if resposta["encontrado"] else None


@asynccontextmanager
async def abrir_diretorio(url: str) -> AsyncIterator[Diretorio]:
    try:
        async with streamablehttp_client(url) as (leitura, escrita, _):
            async with ClientSession(leitura, escrita) as sessao:
                await sessao.initialize()
                yield Diretorio(sessao)
    except DiretorioIndisponivel:
        raise
    except Exception as erro:  # o cliente MCP embrulha falhas de rede em ExceptionGroup
        raise DiretorioIndisponivel(f"falha ao consultar {url}: {erro!r}") from erro
