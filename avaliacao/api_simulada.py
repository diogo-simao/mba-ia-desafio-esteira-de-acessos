"""Sobe a API com um modelo simulado, para testar o resto da esteira sem chave e sem gastar cota.

    uv run python avaliacao/api_simulada.py

Só a leitura do texto é simulada, com expressões regulares que cobrem as frases do
roteiro. Diretório, política, workflow, sistemas e trilha são os de verdade.
"""

import json
import re
from collections.abc import AsyncGenerator

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types

from esteira.api import servir
from esteira.config import carregar_config

NOME = r"[A-ZÀ-Ú][a-zà-ú]+(?: [A-ZÀ-Ú][a-zà-ú]+)+"


def ler(texto: str) -> dict[str, str | None]:
    def achar(padrao: str) -> str | None:
        achado = re.search(padrao, texto)
        return achado.group(1) if achado else None

    tipo = {"admiss": "admissao", "deslig": "desligamento"}.get((texto.strip()[:6]).lower())
    return {
        "tipo": tipo,
        "pessoa": achar(rf"(?:Admissão|Desligamento) d[ao] ({NOME})"),
        "time": achar(r"time (?:de |do )?([A-ZÀ-Ú][a-zà-ú]+)"),
        "cargo": achar(r"((?:engenheir[ao]|analista) de [a-zà-ú]+)"),
        "nivel": achar(r"\b(júnior|plen[ao]|sênior)\b"),
    }


class ModeloSimulado(BaseLlm):
    model: str = "simulado"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        prompt = llm_request.contents[-1].parts[-1].text
        mensagem = prompt.split("<<<\n", 1)[1].rsplit("\n>>>", 1)[0]
        resposta = json.dumps(ler(mensagem), ensure_ascii=False)
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=resposta)]))


if __name__ == "__main__":
    servir(carregar_config(), ModeloSimulado())
