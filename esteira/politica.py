"""Garantia 1: a lista de acessos sai de `dados/politica.json`, calculada em código.

As funções daqui recebem só o time e o nível já conferidos no diretório. Nada do que
o modelo escreveu chega até elas.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SISTEMAS = ("email", "github", "chat", "nuvem")
CHAVE_NA_POLITICA = {"github": "times_github", "chat": "canais", "nuvem": "papeis_nuvem"}
CONTA = "conta"  # nome do único recurso do e-mail

Acessos = dict[str, list[str]]  # sistema -> recursos


class PoliticaIncompleta(Exception):
    """O time ou o nível existe no diretório, mas a política não diz o que ele recebe."""


@dataclass(frozen=True)
class Plano:
    livres: Acessos
    sensiveis: Acessos


def ler_politica(caminho: Path) -> dict[str, Any]:
    return json.loads(caminho.read_text(encoding="utf-8"))


def _recursos(bloco: dict[str, Any], sistema: str) -> list[str]:
    if sistema == "email":
        return [CONTA] if bloco.get("email") else []
    return list(bloco.get(CHAVE_NA_POLITICA[sistema], []))


def _somar(blocos: list[dict[str, Any]]) -> Acessos:
    return {s: list(dict.fromkeys(r for b in blocos for r in _recursos(b, s))) for s in SISTEMAS}


def calcular_acessos(politica: dict[str, Any], time: str, nivel: str) -> Plano:
    """Soma `todos` + `por_time` + `por_nivel` e separa o que exige aprovação."""
    if time not in politica["por_time"] or nivel not in politica["por_nivel"]:
        raise PoliticaIncompleta(f"a política não define acessos para time={time}, nivel={nivel}")
    total = _somar([politica["todos"], politica["por_time"][time], politica["por_nivel"][nivel]])
    marcados = _somar([politica.get("sensiveis", {})])
    return Plano(
        livres={s: [r for r in total[s] if r not in marcados[s]] for s in SISTEMAS},
        sensiveis={s: [r for r in total[s] if r in marcados[s]] for s in SISTEMAS},
    )


def recursos_conhecidos(politica: dict[str, Any]) -> Acessos:
    """Tudo que aparece em qualquer bloco: é onde o desligamento procura sobras."""
    return _somar(
        [
            politica["todos"],
            *politica["por_time"].values(),
            *politica["por_nivel"].values(),
            politica.get("sensiveis", {}),
        ]
    )


def em_lista(acessos: Acessos) -> list[dict[str, str]]:
    return [{"sistema": s, "recurso": r} for s in SISTEMAS for r in acessos.get(s, [])]
