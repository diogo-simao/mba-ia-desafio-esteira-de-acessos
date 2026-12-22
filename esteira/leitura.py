"""Confere o que o modelo leu, em código: o trecho existe no texto e no diretório?

É esta conferência que impede valor inventado. O modelo pode errar à vontade: um dado só
entra no pedido se as palavras dele estiverem no texto do RH e se corresponderem a um
único item do diretório.
"""

from dataclasses import dataclass, field
from typing import Any

from esteira import textos
from esteira.diretorio import Diretorio

CATALOGADOS = ("time", "cargo", "nivel")
PERGUNTAS = {
    "tipo": "O pedido é de admissão ou de desligamento?",
    "pessoa": "Qual é o nome completo da pessoa, com nome e sobrenome?",
    "time": "Qual é o time{de_quem}?",
    "cargo": "Qual é o cargo{de_quem}?",
    "nivel": "Qual é o nível{de_quem}?",
}


ROTULOS = {"pessoa": "a pessoa", "time": "o time", "cargo": "o cargo", "nivel": "o nível"}


@dataclass
class Conferencia:
    dados: dict[str, Any]  # tipo, pessoa, time, cargo, nivel: só o que foi confirmado
    faltando: list[str] = field(default_factory=list)
    recusados: dict[str, str] = field(default_factory=dict)  # campo -> trecho que não existe no diretório
    descartados: dict[str, str] = field(default_factory=dict)  # campo -> trecho que não está no texto
    opcoes: dict[str, list[str]] = field(default_factory=dict)
    gestor: dict[str, Any] | None = None
    colaborador: dict[str, Any] | None = None

    def pergunta(self) -> str:
        pessoa = self.dados.get("pessoa")
        de_quem = f" de {pessoa}" if pessoa else ""
        frases = []
        for campo in self.faltando:
            if campo in self.recusados:
                frases.append(f'Não encontrei {ROTULOS[campo]} "{self.recusados[campo]}" no diretório.')
            frases.append(PERGUNTAS[campo].format(de_quem=de_quem))
            if campo in self.opcoes:
                frases.append(f"Opções: {', '.join(self.opcoes[campo])}.")
        return " ".join(frases)


async def conferir(
    leitura: dict[str, Any],
    texto: str,
    conhecidos: dict[str, Any],
    perguntados: list[str],
    diretorio: Diretorio,
) -> Conferencia:
    """Junta a leitura nova ao que já estava confirmado.

    `texto` é só a mensagem que acabou de ser lida. `perguntados` está vazio na primeira leitura.
    """
    primeira = not perguntados
    c = Conferencia(dados=dict(conhecidos))

    citados = {}
    for campo in ("pessoa", *CATALOGADOS):
        trecho = (leitura.get(campo) or "").strip()
        if trecho and not textos.aparece(trecho, texto):
            c.descartados[campo] = trecho
        elif trecho:
            citados[campo] = trecho

    # Tipo e pessoa só mudam quando foram perguntados: uma resposta sobre o time não troca a pessoa.
    if (primeira or "tipo" in perguntados) and leitura.get("tipo"):
        c.dados["tipo"] = leitura["tipo"]
    if not (primeira or "pessoa" in perguntados):
        citados.pop("pessoa", None)
    # "Jurídico" devolvido também como cargo, numa pergunta sobre o time, é ruído do modelo.
    dos_perguntados = {textos.normalizar(citados[p]) for p in perguntados if p in citados}
    for campo in CATALOGADOS:
        if not primeira and campo not in perguntados and textos.normalizar(citados.get(campo, "")) in dos_perguntados:
            citados.pop(campo, None)

    desligamento = c.dados.get("tipo") == "desligamento"
    if not desligamento:
        await _conferir_catalogo(c, citados, diretorio)
    await _conferir_pessoa(c, citados.get("pessoa"), desligamento, diretorio)

    obrigatorios = ("tipo", "pessoa") if desligamento else ("tipo", "pessoa", *CATALOGADOS)
    c.faltando = [campo for campo in obrigatorios if not c.dados.get(campo)]
    if desligamento:
        for campo in CATALOGADOS:
            c.dados.pop(campo, None)
    return c


async def _conferir_catalogo(c: Conferencia, citados: dict[str, str], diretorio: Diretorio) -> None:
    times = await diretorio.times()
    cargos, niveis = await diretorio.cargos_e_niveis()
    catalogos = {
        "time": {t["id"]: t["nome"] for t in times},
        "cargo": {cargo["id"]: cargo["nome"] for cargo in cargos},
        "nivel": {n: n for n in niveis},
    }
    c.opcoes = {campo: list(catalogo.values()) for campo, catalogo in catalogos.items()}
    for campo, catalogo in catalogos.items():
        if campo not in citados:
            continue
        achar = textos.achar_exato if campo == "time" else textos.achar_mencao
        # Trecho que não existe no diretório derruba até o valor anterior: o RH quis mudar, e é melhor perguntar.
        c.dados[campo] = achar(citados[campo], catalogo)
        if c.dados[campo] is None:
            c.recusados[campo] = citados[campo]
    c.gestor = next((t["gestor"] for t in times if t["id"] == c.dados.get("time")), None)


async def _conferir_pessoa(c: Conferencia, citada: str | None, desligamento: bool, diretorio: Diretorio) -> None:
    pessoa = citada or c.dados.get("pessoa")
    c.dados["pessoa"] = None
    if not pessoa:
        return
    if desligamento:
        c.colaborador = await diretorio.colaborador(pessoa)
        if c.colaborador:
            c.dados["pessoa"] = c.colaborador["nome"]
        else:
            c.recusados["pessoa"] = pessoa
    elif textos.nome_completo(pessoa) and "@" not in pessoa:
        c.dados["pessoa"] = pessoa
        c.colaborador = await diretorio.colaborador(textos.endereco_de_email(pessoa))
