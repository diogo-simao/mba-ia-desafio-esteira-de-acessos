"""Banco local da esteira: pedidos, trilha de auditoria e intenções de escrita.

Fica em SQLite para sobreviver ao reinício da API. As sessões do ADK ficam em outro
arquivo, gerenciado pelo próprio ADK.
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ESQUEMA = """
CREATE TABLE IF NOT EXISTS pedidos (
    id TEXT PRIMARY KEY,
    criado_em TEXT NOT NULL,
    texto TEXT NOT NULL,
    situacao TEXT NOT NULL,
    pendencia TEXT,
    pedido TEXT
);
CREATE TABLE IF NOT EXISTS trilha (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id TEXT NOT NULL REFERENCES pedidos(id),
    horario TEXT NOT NULL,
    etapa TEXT NOT NULL,
    detalhe TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS trilha_por_pedido ON trilha(pedido_id, seq);
CREATE TABLE IF NOT EXISTS mudancas (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id TEXT NOT NULL REFERENCES pedidos(id),
    acao TEXT NOT NULL,
    sistema TEXT NOT NULL,
    recurso TEXT NOT NULL,
    confirmada INTEGER NOT NULL DEFAULT 0,
    UNIQUE (pedido_id, acao, sistema, recurso)
);
"""


def agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _json(valor: Any) -> str | None:
    return None if valor is None else json.dumps(valor, ensure_ascii=False, default=str)


class Registro:
    def __init__(self, caminho: Path) -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(caminho, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(ESQUEMA)

    def fechar(self) -> None:
        self._db.close()

    # Pedidos

    def abrir_pedido(self, pedido_id: str, texto: str) -> None:
        self._db.execute(
            "INSERT INTO pedidos (id, criado_em, texto, situacao) VALUES (?, ?, ?, 'aguardando_resposta')",
            (pedido_id, agora(), texto),
        )

    def atualizar(self, pedido_id: str, situacao: str, pendencia: dict[str, Any] | None) -> None:
        self._db.execute(
            "UPDATE pedidos SET situacao = ?, pendencia = ? WHERE id = ?",
            (situacao, _json(pendencia), pedido_id),
        )

    def guardar_estruturado(self, pedido_id: str, pedido: dict[str, Any]) -> None:
        self._db.execute("UPDATE pedidos SET pedido = ? WHERE id = ?", (_json(pedido), pedido_id))

    def consultar(self, pedido_id: str) -> dict[str, Any] | None:
        """O pedido no formato do contrato da API."""
        linha = self._db.execute("SELECT * FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
        if linha is None:
            return None
        mudancas = self._db.execute(
            "SELECT acao, sistema, recurso FROM mudancas WHERE pedido_id = ? AND confirmada = 1 ORDER BY seq",
            (pedido_id,),
        ).fetchall()

        def da_acao(acao: str) -> list[dict[str, str]]:
            return [{"sistema": m["sistema"], "recurso": m["recurso"]} for m in mudancas if m["acao"] == acao]

        return {
            "pedido_id": linha["id"],
            "situacao": linha["situacao"],
            "pendencia": json.loads(linha["pendencia"]) if linha["pendencia"] else None,
            "pedido": json.loads(linha["pedido"]) if linha["pedido"] else None,
            "acessos": {"criados": da_acao("conceder"), "revogados": da_acao("revogar")},
        }

    def consumir_pendencia(self, pedido_id: str, pendencia_id: str) -> bool:
        """Baixa a pendência numa instrução só: a segunda resposta igual não acha nada."""
        cursor = self._db.execute(
            "UPDATE pedidos SET pendencia = NULL WHERE id = ? AND json_extract(pendencia, '$.id') = ?",
            (pedido_id, pendencia_id),
        )
        return cursor.rowcount == 1

    def encerrar_interrompidos(self) -> list[str]:
        """Pedidos que estavam executando quando a API caiu: sem pendência e sem fim."""
        linhas = self._db.execute(
            "UPDATE pedidos SET situacao = 'falhou' "
            "WHERE situacao = 'aguardando_resposta' AND pendencia IS NULL RETURNING id"
        ).fetchall()
        return [linha["id"] for linha in linhas]

    # Trilha

    def anotar(self, pedido_id: str, etapa: str, detalhe: dict[str, Any]) -> None:
        self._db.execute(
            "INSERT INTO trilha (pedido_id, horario, etapa, detalhe) VALUES (?, ?, ?, ?)",
            (pedido_id, agora(), etapa, _json(detalhe)),
        )

    def trilha(self, pedido_id: str) -> list[dict[str, Any]]:
        linhas = self._db.execute(
            "SELECT horario, etapa, detalhe FROM trilha WHERE pedido_id = ? ORDER BY seq", (pedido_id,)
        ).fetchall()
        return [{"horario": t["horario"], "etapa": t["etapa"], "detalhe": json.loads(t["detalhe"])} for t in linhas]

    # Intenções de escrita

    def anotar_intencao(self, pedido_id: str, acao: str, sistema: str, recurso: str) -> None:
        """Gravada antes da chamada: depois de um erro, diz se o efeito pode ser nosso."""
        self._db.execute(
            "INSERT OR IGNORE INTO mudancas (pedido_id, acao, sistema, recurso) VALUES (?, ?, ?, ?)",
            (pedido_id, acao, sistema, recurso),
        )

    def confirmar(self, pedido_id: str, acao: str, sistema: str, recurso: str) -> bool:
        """Marca a mudança como feita. Falso quando este pedido nunca tentou fazê-la."""
        cursor = self._db.execute(
            "UPDATE mudancas SET confirmada = 1 WHERE pedido_id = ? AND acao = ? AND sistema = ? AND recurso = ?",
            (pedido_id, acao, sistema, recurso),
        )
        return cursor.rowcount == 1
