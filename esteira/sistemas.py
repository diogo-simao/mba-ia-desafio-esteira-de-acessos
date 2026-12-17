"""Garantia 3: cada acesso acontece uma vez só, mesmo com falha no meio.

Os quatro sistemas seguem o mesmo ciclo: consultar, escrever só se faltar e, depois de
qualquer erro, deixar o nó do workflow recomeçar pela consulta. Um 504 que gravou aparece
na consulta seguinte, e a escrita não é repetida. Isso vale até para a nuvem, que não tem
chave de idempotência.
"""

from typing import Any
from urllib.parse import quote

import httpx

from esteira.registro import Registro


class SistemaIndisponivel(Exception):
    """Falha passageira: o nó é repetido pela política de repetição do workflow."""


class ChamadaRecusada(Exception):
    """O sistema recusou a chamada. Repetir não resolve."""


class Sistemas:
    def __init__(self, url: str, registro: Registro) -> None:
        # Tempo folgado: desistir cedo de uma escrita lenta só cria incerteza.
        self._http = httpx.AsyncClient(base_url=url, timeout=30)
        self._registro = registro

    async def fechar(self) -> None:
        await self._http.aclose()

    async def conceder(self, pedido_id: str, sistema: str, email: str, recurso: str, tentativa: int) -> None:
        if not await self._existentes(pedido_id, sistema, email, recurso, tentativa):
            self._registro.anotar_intencao(pedido_id, "conceder", sistema, recurso)
            metodo, caminho, opcoes = _chamada_de_criacao(sistema, email, recurso)
            # 409 no e-mail: a conta já existe, que é o estado desejado.
            await self._chamar(pedido_id, tentativa, sistema, metodo, caminho, aceitos={409}, **opcoes)
        self._fechar_mudanca(pedido_id, "conceder", sistema, recurso, "ja_existia")

    async def revogar(self, pedido_id: str, sistema: str, email: str, recurso: str, tentativa: int) -> None:
        existentes = await self._existentes(pedido_id, sistema, email, recurso, tentativa)
        if existentes:
            self._registro.anotar_intencao(pedido_id, "revogar", sistema, recurso)
        for identificador in existentes:
            caminho = _caminho_de_remocao(sistema, email, recurso, identificador)
            # 404: já não existe, que é o estado desejado.
            await self._chamar(pedido_id, tentativa, sistema, "DELETE", caminho, aceitos={404})
        self._fechar_mudanca(pedido_id, "revogar", sistema, recurso, "nao_existia")

    async def papeis_da_pessoa(self, pedido_id: str, email: str, tentativa: int) -> list[str]:
        """Papéis que a pessoa tem na nuvem, inclusive algum fora da política."""
        return list(dict.fromkeys(a["papel"] for a in await self._atribuicoes(pedido_id, email, tentativa)))

    def _fechar_mudanca(self, pedido_id: str, acao: str, sistema: str, recurso: str, sem_efeito: str) -> None:
        foi_deste_pedido = self._registro.confirmar(pedido_id, acao, sistema, recurso)
        resultado = ("concedido" if acao == "conceder" else "revogado") if foi_deste_pedido else sem_efeito
        self._registro.anotar(
            pedido_id, "acesso_conferido", {"acao": acao, "sistema": sistema, "recurso": recurso, "resultado": resultado}
        )

    # Consultas: dizem o que existe de verdade antes de cada escrita

    async def _existentes(self, pedido_id: str, sistema: str, email: str, recurso: str, tentativa: int) -> list[str]:
        """Identificadores do acesso já gravado. Só a nuvem pode devolver mais de um."""
        if sistema == "nuvem":
            atribuicoes = await self._atribuicoes(pedido_id, email, tentativa)
            return [a["id"] for a in atribuicoes if a["papel"] == recurso]
        caminho, campo = {
            "email": ("/email/contas", "contas"),
            "github": (f"/github/times/{quote(recurso)}/membros", "membros"),
            "chat": (f"/chat/canais/{quote(recurso)}/membros", "registros"),
        }[sistema]
        itens = (await self._chamar(pedido_id, tentativa, sistema, "GET", caminho)).json()[campo]
        emails = [i["email"] if isinstance(i, dict) else i for i in itens]
        return [email] if email in emails else []

    async def _atribuicoes(self, pedido_id: str, email: str, tentativa: int) -> list[dict[str, Any]]:
        resposta = await self._chamar(pedido_id, tentativa, "nuvem", "GET", "/nuvem/papeis", params={"email": email})
        return resposta.json()["atribuicoes"]

    async def _chamar(
        self,
        pedido_id: str,
        tentativa: int,
        sistema: str,
        metodo: str,
        caminho: str,
        aceitos: set[int] = frozenset(),
        **opcoes: Any,
    ) -> httpx.Response:
        """Faz uma chamada e anota o resultado na trilha, com sucesso ou com erro."""
        detalhe = {"sistema": sistema, "chamada": f"{metodo} {caminho}", "tentativa": tentativa}
        if "json" in opcoes or "params" in opcoes:
            detalhe["dados"] = opcoes.get("json") or opcoes["params"]
        try:
            resposta = await self._http.request(metodo, caminho, **opcoes)
        except httpx.TransportError as erro:
            self._registro.anotar(pedido_id, "chamada_sistema", detalhe | {"status": None, "resultado": repr(erro)})
            raise SistemaIndisponivel(f"{sistema}: {erro!r}") from erro

        aceita = resposta.is_success or resposta.status_code in aceitos
        corpo = None
        if metodo != "GET" and resposta.content:
            corpo = resposta.json() if "json" in resposta.headers.get("content-type", "") else resposta.text
        self._registro.anotar(
            pedido_id,
            "chamada_sistema",
            detalhe | {"status": resposta.status_code, "resultado": "ok" if aceita else "erro", "resposta": corpo},
        )
        if aceita:
            return resposta
        if resposta.status_code >= 500 or resposta.status_code in (408, 429):
            raise SistemaIndisponivel(f"{sistema}: {metodo} {caminho} respondeu {resposta.status_code}")
        raise ChamadaRecusada(f"{sistema}: {metodo} {caminho} respondeu {resposta.status_code}: {resposta.text}")


def _chamada_de_criacao(sistema: str, email: str, recurso: str) -> tuple[str, str, dict[str, Any]]:
    if sistema == "email":
        return "POST", "/email/contas", {"json": {"email": email}}
    if sistema == "github":
        return "PUT", f"/github/times/{quote(recurso)}/membros/{quote(email)}", {}
    if sistema == "chat":
        # A chave depende só da pessoa e do canal: vale entre tentativas e entre pedidos.
        chave = {"Idempotency-Key": f"acesso:{email}:{recurso}"}
        return "POST", f"/chat/canais/{quote(recurso)}/membros", {"json": {"email": email}, "headers": chave}
    return "POST", "/nuvem/papeis", {"json": {"email": email, "papel": recurso}}


def _caminho_de_remocao(sistema: str, email: str, recurso: str, identificador: str) -> str:
    return {
        "email": f"/email/contas/{quote(email)}",
        "github": f"/github/times/{quote(recurso)}/membros/{quote(email)}",
        "chat": f"/chat/canais/{quote(recurso)}/membros/{quote(email)}",
        "nuvem": f"/nuvem/papeis/{quote(identificador)}",
    }[sistema]
