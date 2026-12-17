"""Configuração lida do ambiente e do `.env`. Nenhum segredo tem valor padrão aqui."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    modelo: str
    modelo_reserva: str
    url_sistemas: str
    url_diretorio: str
    host: str
    porta: int
    tentativas_sistema: int
    caminho_politica: Path
    pasta_dados: Path


def carregar_config() -> Config:
    load_dotenv(RAIZ / ".env")

    def ler(nome: str, padrao: str) -> str:
        # Variável presente mas vazia no .env vale como ausente.
        return (os.environ.get(nome) or "").strip() or padrao

    return Config(
        modelo=ler("GEMINI_MODELO", "gemini-3.8-flash"),
        modelo_reserva=(os.environ.get("GEMINI_MODELO_RESERVA") or "").strip(),
        url_sistemas=ler("NIMBUS_SISTEMAS_URL", "http://localhost:8100"),
        url_diretorio=ler("NIMBUS_DIRETORIO_URL", "http://localhost:8765/mcp"),
        host=ler("ESTEIRA_HOST", "127.0.0.1"),
        porta=int(ler("ESTEIRA_PORTA", "8000")),
        tentativas_sistema=int(ler("ESTEIRA_TENTATIVAS_SISTEMA", "60")),
        caminho_politica=RAIZ / "dados" / "politica.json",
        pasta_dados=Path(ler("ESTEIRA_PASTA_DADOS", str(RAIZ / "var"))),
    )
