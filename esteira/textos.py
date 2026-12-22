"""Comparação de textos em código, para não depender do que o modelo afirma.

O modelo só aponta o trecho do pedido que fala de cada dado. Aqui o código confere
se o trecho está mesmo no texto do RH e a qual item do diretório ele corresponde.
"""

import re
import unicodedata
from collections.abc import Iterable

PARTICULAS = {"de", "do", "da", "dos", "das", "e"}
MARCAS_DE_TIME = {"time", "equipe", "squad", "area", "setor", "departamento"}
RUIDO = PARTICULAS | MARCAS_DE_TIME | {"o", "a", "os", "as", "no", "na", "nos", "nas", "para", "pro", "pra", "ao", "em"}
ABREVIACOES_DE_NIVEL = {"jr": "junior", "pl": "pleno", "sr": "senior"}


def normalizar(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def palavras(texto: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", normalizar(texto))


def raiz(palavra: str) -> str:
    """Tira a flexão de gênero e número: engenheira e engenheiro viram a mesma raiz."""
    return re.sub(r"(es|as|os|a|o|e|s)$", "", palavra) if len(palavra) >= 4 else palavra


def aparece(trecho: str, texto: str) -> bool:
    """O trecho apontado pelo modelo está no que o RH escreveu?"""
    no_texto = {raiz(p) for p in palavras(texto)}
    do_trecho = [p for p in palavras(trecho) if p not in RUIDO]
    return bool(do_trecho) and all(raiz(p) in no_texto for p in do_trecho)


def _combina(palavra: str, alvo: str) -> bool:
    """Compara uma palavra do RH com uma do diretório, aceitando abreviação ("eng")."""
    palavra = ABREVIACOES_DE_NIVEL.get(palavra, palavra)
    return raiz(palavra) == raiz(alvo) or (len(palavra) >= 3 and raiz(alvo).startswith(palavra))


def _significativas(texto: str) -> list[str]:
    return [p for p in palavras(texto) if p not in PARTICULAS]


def _unico(ids: Iterable[str]) -> str | None:
    encontrados = list(dict.fromkeys(ids))
    return encontrados[0] if len(encontrados) == 1 else None


def achar_mencao(trecho: str, catalogo: dict[str, str]) -> str | None:
    """Id do único item cujo nome aparece, em sequência, dentro do trecho."""
    do_trecho = _significativas(trecho)

    def mencionado(nome: str) -> bool:
        alvo = _significativas(nome)
        janelas = (do_trecho[i : i + len(alvo)] for i in range(len(do_trecho) - len(alvo) + 1))
        return any(all(_combina(p, a) for p, a in zip(janela, alvo)) for janela in janelas)

    return _unico(id_ for id_, nome in catalogo.items() if mencionado(nome))


def achar_exato(trecho: str, catalogo: dict[str, str]) -> str | None:
    """Id do item cujo nome é o trecho inteiro, fora palavras como "time de".

    Mais rígido que `achar_mencao`: "Plataforma de Dados" não pode virar "Dados".
    """
    do_trecho = palavras(trecho)
    marcas = [i for i, p in enumerate(do_trecho) if p in MARCAS_DE_TIME]
    if marcas and marcas[-1] + 1 < len(do_trecho):
        do_trecho = do_trecho[marcas[-1] + 1 :]
    do_trecho = [p for p in do_trecho if p not in RUIDO]

    def igual(nome: str) -> bool:
        alvo = _significativas(nome)
        return len(alvo) == len(do_trecho) and all(_combina(p, a) for p, a in zip(do_trecho, alvo))

    return _unico(id_ for id_, nome in catalogo.items() if igual(nome))


def nome_completo(nome: str) -> bool:
    return len(_significativas(nome)) >= 2


def endereco_de_email(nome: str) -> str:
    """Regra de negócio 3: primeiro nome e último sobrenome, sem acentos, em minúsculas."""
    partes = [re.sub(r"[^a-z0-9]", "", p) for p in normalizar(nome).split()]
    partes = [p for p in partes if p]
    if len(partes) < 2:
        raise ValueError(f"nome incompleto para montar o e-mail: {nome!r}")
    return f"{partes[0]}.{partes[-1]}@nimbus.dev"
