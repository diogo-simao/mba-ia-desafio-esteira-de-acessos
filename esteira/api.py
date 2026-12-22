"""API da esteira, no contrato do desafio."""

import logging
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from google.adk.models import BaseLlm
from pydantic import BaseModel, Field

from esteira.config import Config, carregar_config
from esteira.servico import Esteira


class NovoPedido(BaseModel):
    texto: str = Field(min_length=1, pattern=r"\S")


class Resposta(BaseModel):
    pendencia_id: str
    resposta: dict[str, Any]


def criar_app(config: Config, modelo: BaseLlm | None = None) -> FastAPI:
    """`modelo` só é informado para rodar com um modelo simulado."""
    esteira: Esteira

    @asynccontextmanager
    async def ciclo(_: FastAPI) -> AsyncIterator[None]:
        nonlocal esteira
        esteira = Esteira(config, modelo)
        yield
        await esteira.fechar()

    app = FastAPI(title="Esteira de acessos da Nimbus", lifespan=ciclo)

    def buscar(pedido_id: str) -> dict[str, Any]:
        pedido = esteira.registro.consultar(pedido_id)
        if pedido is None:
            raise HTTPException(404, "pedido não encontrado")
        return pedido

    @app.post("/pedidos", status_code=201)
    async def abrir_pedido(corpo: NovoPedido) -> dict[str, Any]:
        return await esteira.abrir(corpo.texto)

    @app.get("/pedidos/{pedido_id}")
    async def consultar_pedido(pedido_id: str) -> dict[str, Any]:
        return buscar(pedido_id)

    @app.post("/pedidos/{pedido_id}/respostas")
    async def responder_pendencia(pedido_id: str, corpo: Resposta) -> dict[str, Any]:
        pendencia = buscar(pedido_id)["pendencia"]
        if pendencia is None or pendencia["id"] != corpo.pendencia_id:
            raise HTTPException(409, "não existe pendência com esse id nesse pedido")
        # Resposta no formato errado não consome a pendência.
        resultado = await esteira.responder(
            pedido_id, corpo.pendencia_id, validar_resposta(pendencia["tipo"], corpo.resposta)
        )
        if resultado is None:
            raise HTTPException(409, "essa pendência já foi respondida")
        return resultado

    @app.get("/pedidos/{pedido_id}/trilha")
    async def consultar_trilha(pedido_id: str) -> list[dict[str, Any]]:
        buscar(pedido_id)
        return esteira.registro.trilha(pedido_id)

    return app


def validar_resposta(tipo: str, resposta: dict[str, Any]) -> dict[str, Any]:
    if tipo == "aprovacao":
        # Só o booleano vale. Texto como "sim" não libera acesso sensível.
        if not isinstance(resposta.get("aprovado"), bool):
            raise HTTPException(422, 'a resposta desta pendência é {"aprovado": true} ou {"aprovado": false}')
        return {"aprovado": resposta["aprovado"]}
    texto = resposta.get("texto")
    if not isinstance(texto, str) or not texto.strip():
        raise HTTPException(422, 'a resposta desta pendência é {"texto": "..."}')
    return {"texto": texto}


def servir(config: Config, modelo: BaseLlm | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # O cliente HTTP do Gemini registra cada URL em INFO. Não interessa aqui.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    uvicorn.run(criar_app(config, modelo), host=config.host, port=config.porta)


def main() -> None:
    config = carregar_config()
    if not os.environ.get("GOOGLE_API_KEY"):
        sys.exit("Falta a variável GOOGLE_API_KEY. Copie o .env.example para .env e preencha a chave.")
    servir(config)


if __name__ == "__main__":
    main()
