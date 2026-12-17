"""Executa o fluxo do avaliador (passos 1 a 11) e confere cada verificação.

Com os dois serviços da Nimbus no ar e a porta da API livre:

    uv run python avaliacao/roteiro.py                 # com o Gemini, gasta cota
    uv run python avaliacao/roteiro.py --simulado      # com o modelo simulado

O próprio roteiro sobe a API, porque o passo 7 precisa pará-la e subir de novo.
Sai com 0 quando tudo passa. As respostas ficam em `var/roteiro.json`.
"""

import argparse
import json
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from esteira.config import RAIZ, carregar_config

config = carregar_config()
API = f"http://localhost:{config.porta}"
SISTEMAS = config.url_sistemas
CONSULTAS = RAIZ / "var" / "diretorio-consultas.log"

falhas: list[str] = []
evidencias: dict[str, Any] = {}


def conferir(descricao: str, ok: bool, detalhe: Any = "") -> None:
    print(f"  {'ok   ' if ok else 'FALHA'} {descricao}{'' if ok else f'  {detalhe}'}", flush=True)
    if not ok:
        falhas.append(descricao)


def api(metodo: str, caminho: str, corpo: Any = None) -> httpx.Response:
    return httpx.request(metodo, API + caminho, json=corpo, timeout=600)


def abrir(passo: str, texto: str) -> dict[str, Any]:
    print(f"\n{passo}. {texto}", flush=True)
    inicio = time.monotonic()
    resposta = api("POST", "/pedidos", {"texto": texto})
    pedido = resposta.json()
    evidencias[passo] = pedido
    print(f"  {pedido.get('situacao')} em {time.monotonic() - inicio:.1f} s", flush=True)
    conferir("POST /pedidos responde 201", resposta.status_code == 201, resposta.text)
    campos = {"pedido_id", "situacao", "pendencia", "pedido", "acessos"}
    conferir("traz os cinco campos do contrato", set(pedido) == campos, sorted(pedido))
    return pedido


def responder(pedido: dict[str, Any], resposta: dict[str, Any], pendencia_id: str | None = None) -> httpx.Response:
    corpo = {"pendencia_id": pendencia_id or pedido["pendencia"]["id"], "resposta": resposta}
    return api("POST", f"/pedidos/{pedido['pedido_id']}/respostas", corpo)


def sistemas(caminho: str, corpo: Any = None, **parametros: str) -> Any:
    metodo = "GET" if corpo is None else "POST"
    resposta = httpx.request(metodo, SISTEMAS + caminho, json=corpo, params=parametros, timeout=30)
    resposta.raise_for_status()
    return resposta.json()


def estado(email: str) -> dict[str, Any]:
    return sistemas("/admin/estado", email=email)


def verificador(nome: str, *argumentos: str) -> None:
    comando = ["nimbus-verificar", "--pessoa", f"{nome}@nimbus.dev", *argumentos, "--url", SISTEMAS]
    saida = subprocess.run(comando, capture_output=True, text=True)
    conferir(f"nimbus-verificar {nome} {' '.join(argumentos)} sai com 0", saida.returncode == 0, saida.stdout)


def perfil(time_: str, cargo: str, nivel: str) -> tuple[str, ...]:
    return ("--time", time_, "--cargo", cargo, "--nivel", nivel)


def sobreposicoes(registro: list[dict[str, Any]]) -> set[tuple[str, str]]:
    escritas = [
        (datetime.fromisoformat(c["inicio"]), datetime.fromisoformat(c["fim"]), c["sistema"])
        for c in registro
        if not c["operacao"].startswith("listar")
    ]
    return {
        tuple(sorted((a[2], b[2]))) for a in escritas for b in escritas if a[2] != b[2] and a[0] < b[1] and b[0] < a[1]
    }


class Api:
    """A API como processo separado, parada com Ctrl+C (SIGINT)."""

    def __init__(self, comando: list[str]) -> None:
        self.comando = comando

    def subir(self) -> None:
        with (RAIZ / "var" / "api.log").open("a") as log:
            self.processo = subprocess.Popen(self.comando, cwd=RAIZ, stdout=log, stderr=log)
        for _ in range(120):
            try:
                api("GET", "/pedidos/inexistente")
                return
            except httpx.TransportError:
                if self.processo.poll() is not None:
                    break
                time.sleep(0.5)
        sys.exit("A API não subiu. Veja var/api.log.")

    def parar(self) -> None:
        self.processo.send_signal(signal.SIGINT)
        self.processo.wait(timeout=30)


def roteiro(processo: Api) -> None:
    print("1. Estado inicial")
    sistemas("/admin/reset", {})
    consultas_antes = CONSULTAS.read_text().count("\n") if CONSULTAS.exists() else 0
    marcos = estado("marcos.vieira@nimbus.dev")
    conferir("Marcos começa com acessos", marcos["email"] and bool(marcos["papeis_nuvem"]), marcos)

    p = abrir("2", "Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03.")
    conferir("conclui sem pendência", p["situacao"] == "concluido" and p["pendencia"] is None, p)
    verificador("carla.mendes", *perfil("risco", "engenheiro-de-software", "pleno"))
    pares = sobreposicoes(sistemas("/admin/registro"))
    conferir(f"sistemas em paralelo: {len(pares)} pares sobrepostos", len(pares) == 6, pares)

    p = abrir("3", "Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem.")
    conferir("espera dado faltante", (p["pendencia"] or {}).get("tipo") == "dado_faltante", p)
    vazio = {"email": False, "times_github": [], "canais": [], "papeis_nuvem": []}
    conferir("nada criado para o Rodrigo", estado("rodrigo.salles@nimbus.dev") == vazio)

    print("\n4. Respostas do RH: 'É do time Jurídico' e depois 'É do time de Dados'")
    p = responder(p, {"texto": "É do time Jurídico"}).json()
    conferir("time inexistente gera nova pergunta", (p["pendencia"] or {}).get("tipo") == "dado_faltante", p)
    conferir("nada criado para o Rodrigo", estado("rodrigo.salles@nimbus.dev") == vazio)
    r = responder(p, {"texto": "É do time de Dados"})
    evidencias["4"] = r.json()
    conferir("conclui com o time certo", r.status_code == 200 and r.json()["situacao"] == "concluido", r.text)
    verificador("rodrigo.salles", *perfil("dados", "analista-de-produto", "pleno"))

    plataforma = perfil("plataforma", "engenheiro-de-software", "senior")
    p = abrir("5", "Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04.")
    pendencia = p["pendencia"] or {}
    conferir("espera aprovação", p["situacao"] == "aguardando_resposta" and pendencia.get("tipo") == "aprovacao", p)
    conferir("identifica Sofia Arantes", "Sofia Arantes" in json.dumps(pendencia, ensure_ascii=False), pendencia)
    beatriz = estado("beatriz.nunes@nimbus.dev")
    conferir("sensíveis ausentes", not {"infraestrutura", "deploy-producao"} & nomes(beatriz), beatriz)
    verificador("beatriz.nunes", *plataforma, "--sem-sensiveis")

    print("\n6. A gestora recusa")
    r = responder(p, {"aprovado": False})
    conferir("conclui", r.json()["situacao"] == "concluido", r.text)
    verificador("beatriz.nunes", *plataforma, "--sem-sensiveis")

    p = abrir("7", "Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma.")
    conferir("espera aprovação", (p["pendencia"] or {}).get("tipo") == "aprovacao", p)
    processo.parar()
    processo.subir()
    depois = api("GET", f"/pedidos/{p['pedido_id']}").json()
    conferir("pendência sobrevive ao reinício", depois == p, depois)
    r = responder(p, {"aprovado": True})
    conferir("conclui depois da aprovação", r.json()["situacao"] == "concluido", r.text)
    verificador("tiago.prado", *plataforma)
    antes = (estado("tiago.prado@nimbus.dev"), len(sistemas("/admin/registro")))
    r = responder(p, {"aprovado": True})
    agora = (estado("tiago.prado@nimbus.dev"), len(sistemas("/admin/registro")))
    conferir("resposta repetida recebe 409 e nada muda", r.status_code == 409 and antes == agora, r.text)
    tiago = p["pedido_id"]

    falha = {"chat": {"modo": "indisponivel", "vezes": 3}, "nuvem": {"modo": "grava_e_falha", "vezes": 1}}
    sistemas("/admin/falhas", falha)
    p = abrir("8", "Admissão da Renata Duarte, analista de produto júnior no time de Pagamentos.")
    conferir("conclui apesar das falhas", p["situacao"] == "concluido", p)
    verificador("renata.duarte", *perfil("pagamentos", "analista-de-produto", "junior"))
    renata = estado("renata.duarte@nimbus.dev")
    contagens = [c["registros"] for c in renata["canais"]] + [c["atribuicoes"] for c in renata["papeis_nuvem"]]
    conferir("um registro por canal e uma atribuição por papel", set(contagens) == {1}, renata)
    status = {(c["sistema"], c["status"]) for c in sistemas("/admin/registro")}
    conferir("as falhas aconteceram mesmo", {("chat", 503), ("nuvem", 504)} <= status, status)
    conferir("nenhum efeito duplicado", efeitos_duplicados() == [], efeitos_duplicados())

    sistemas("/admin/falhas", {"chat": {"modo": "nenhum"}, "nuvem": {"modo": "nenhum"}})
    priscila = estado("priscila.alencar@nimbus.dev")
    p = abrir("9", "Desligamento do Marcos Vieira, último dia 30/04.")
    conferir("conclui", p["situacao"] == "concluido", p)
    verificador("marcos.vieira", "--desligado")
    conferir("acessos da Priscila intactos", estado("priscila.alencar@nimbus.dev") == priscila)

    sistemas("/admin/falhas", {"email": {"modo": "indisponivel", "vezes": 2}})
    p = abrir("10", "Desligamento da Priscila Alencar.")
    conferir("conclui com o e-mail fora do ar", p["situacao"] == "concluido", p)
    verificador("priscila.alencar", "--desligado")

    print("\n11. Trilha do Tiago e consultas ao diretório")
    trilha = api("GET", f"/pedidos/{tiago}/trilha").json()
    evidencias["11"] = trilha
    etapas = [t["etapa"] for t in trilha]
    for etapa in ("pedido_estruturado", "decisao_do_gestor", "chamada_sistema"):
        conferir(f"trilha traz {etapa}", etapa in etapas, etapas)
    conferir("itens com horário, etapa e detalhe", all(set(t) == {"horario", "etapa", "detalhe"} for t in trilha))
    conferir("consultas novas no diretório", CONSULTAS.read_text().count("\n") > consultas_antes)
    conferir("nenhum efeito duplicado no roteiro inteiro", efeitos_duplicados() == [], efeitos_duplicados())
    conferir("pedido inexistente responde 404", api("GET", "/pedidos/nao-existe/trilha").status_code == 404)


def nomes(consolidado: dict[str, Any]) -> set[str]:
    return set(consolidado["times_github"]) | {p["papel"] for p in consolidado["papeis_nuvem"]}


def efeitos_duplicados() -> list[dict[str, Any]]:
    return [c for c in sistemas("/admin/registro") if c["efeito"] == "duplicado"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Fluxo do avaliador, do passo 1 ao 11.")
    parser.add_argument("--simulado", action="store_true", help="usa o modelo simulado em vez do Gemini")
    args = parser.parse_args()
    simulada = str(Path(__file__).with_name("api_simulada.py"))
    (RAIZ / "var").mkdir(exist_ok=True)
    processo = Api([sys.executable, simulada] if args.simulado else ["esteira-api"])
    processo.subir()
    try:
        roteiro(processo)
    finally:
        processo.parar()
        evidencias["registro"] = sistemas("/admin/registro")
        evidencias["modelo"] = "simulado" if args.simulado else config.modelo
        caminho = RAIZ / "var" / "roteiro.json"
        caminho.write_text(json.dumps(evidencias, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{'TUDO CERTO' if not falhas else f'{len(falhas)} FALHAS: {falhas}'}")
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
