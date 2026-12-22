"""O grafo da esteira.

    START > abrir_pedido > interprete > conferir_no_diretorio
                              ^              |
                              |              |-- perguntar ----> perguntar_ao_rh > receber_resposta --+
                              +--------------|---------------------------------------------------------+
                                             |
                                             |-- admissao -----> aplicar_politica
                                             |                     |-> conceder_{email,github,chat,nuvem} ---------+
                                             |                     '-> aprovacao_do_gestor                         |
                                             |                           '-> conceder_{...}_sensivel --------------+-> juntar_concessoes
                                             |                                                                                |
                                             '-- desligamento -> levantar_revogacao                                           +-> concluir
                                                                   '-> revogar_{email,github,chat,nuvem} -> juntar_revogacoes |
"""

from collections.abc import AsyncGenerator
from dataclasses import asdict
from pathlib import Path
from typing import Any

from google.adk import Context, Event, Workflow
from google.adk.agents import LlmAgent
from google.adk.events import RequestInput
from google.adk.workflow import FunctionNode, JoinNode, RetryConfig

from esteira import politica as pol
from esteira.diretorio import DiretorioIndisponivel, abrir_diretorio
from esteira.leitura import conferir
from esteira.registro import Registro
from esteira.sistemas import SistemaIndisponivel, Sistemas
from esteira.textos import endereco_de_email


class PedidoInvalido(Exception):
    """O pedido está completo, mas não pode ser atendido. Nada é criado."""


def montar_workflow(
    *,
    agente: LlmAgent,
    registro: Registro,
    sistemas: Sistemas,
    url_diretorio: str,
    caminho_politica: Path,
    tentativas_sistema: int,
) -> Workflow:
    insistir = RetryConfig(
        max_attempts=tentativas_sistema,
        initial_delay=0.5,
        backoff_factor=1.5,
        max_delay=5,
        jitter=0.2,
        exceptions=[SistemaIndisponivel],
    )

    # Leitura do pedido

    async def abrir_pedido(ctx: Context) -> Any:
        texto = ctx.state["texto_do_rh"]
        ctx.state["mensagem"] = texto
        ctx.state["dados"] = {}
        ctx.state["perguntados"] = []
        return f"Mensagem do RH:\n<<<\n{texto}\n>>>"

    async def conferir_no_diretorio(ctx: Context, node_input: Any) -> Any:
        async with abrir_diretorio(url_diretorio) as diretorio:
            c = await conferir(
                leitura=node_input or {},
                texto=ctx.state["mensagem"],
                conhecidos=ctx.state["dados"],
                perguntados=ctx.state["perguntados"],
                diretorio=diretorio,
            )
        pedido = {campo: c.dados.get(campo) for campo in ("tipo", "pessoa", "time", "cargo", "nivel")}
        registro.guardar_estruturado(ctx.session.id, pedido)
        registro.anotar(
            ctx.session.id,
            "pedido_estruturado",
            {
                "pedido": pedido,
                "lido_pelo_agente": node_input,
                "faltando": c.faltando,
                "nao_existe_no_diretorio": c.recusados,
                "descartado_por_nao_estar_no_texto": c.descartados,
            },
        )
        ctx.state["dados"] = pedido
        if c.faltando:
            ctx.state["perguntados"] = c.faltando
            return Event(output={"mensagem": c.pergunta(), "campos": c.faltando}, route="perguntar")
        if pedido["tipo"] == "desligamento":
            return Event(output={"email": c.colaborador["email"]}, route="desligamento")
        if c.colaborador:
            raise PedidoInvalido(f"{c.colaborador['email']} já é de um colaborador ativo no diretório")
        email = endereco_de_email(pedido["pessoa"])
        return Event(
            output={"email": email, "time": pedido["time"], "nivel": pedido["nivel"], "gestor": c.gestor},
            route="admissao",
        )

    async def perguntar_ao_rh(node_input: Any) -> AsyncGenerator[Any, None]:
        yield RequestInput(
            message=node_input["mensagem"], payload={"tipo": "dado_faltante", "campos": node_input["campos"]}
        )

    async def receber_resposta(ctx: Context, node_input: Any) -> Any:
        ctx.state["mensagem"] = node_input["texto"]
        campos = ", ".join(ctx.state["perguntados"])
        return (
            f"Pergunta feita ao RH, sobre estes dados: {campos}.\n"
            f"Mensagem do RH, em resposta:\n<<<\n{node_input['texto']}\n>>>"
        )

    # Admissão

    async def aplicar_politica(ctx: Context, node_input: Any) -> Any:
        """Garantia 1: entram só o time e o nível conferidos; a lista sai do arquivo da política."""
        plano = pol.calcular_acessos(pol.ler_politica(caminho_politica), node_input["time"], node_input["nivel"])
        registro.anotar(ctx.session.id, "politica_aplicada", {"email": node_input["email"], **asdict(plano)})
        return {
            "email": node_input["email"],
            "gestor": node_input["gestor"],
            "acessos": plano.livres,
            "sensiveis": plano.sensiveis,
        }

    async def aprovacao_do_gestor(ctx: Context, node_input: Any) -> AsyncGenerator[Any, None]:
        """Garantia 2: os sensíveis só saem daqui com um `true` do gestor.

        Roda de novo na retomada (`rerun_on_resume`), agora com a resposta em `resume_inputs`.
        """
        pendentes = pol.em_lista(node_input["sensiveis"])
        nada = {"email": node_input["email"], "acessos": {}}
        if not pendentes:
            yield nada
            return

        interrupcao = f"aprovacao-{ctx.session.id}"
        resposta = ctx.resume_inputs.get(interrupcao)
        if resposta is None:
            gestor = node_input["gestor"]
            lista = ", ".join(f"{a['recurso']} ({a['sistema']})" for a in pendentes)
            yield RequestInput(
                interrupt_id=interrupcao,
                message=f"{gestor['nome']}, você aprova estes acessos sensíveis para {node_input['email']}? {lista}.",
                payload={"tipo": "aprovacao", "gestor": gestor, "acessos": pendentes},
            )
            return

        aprovado = resposta.get("aprovado") is True
        registro.anotar(
            ctx.session.id,
            "decisao_do_gestor",
            {"aprovado": aprovado, "gestor": node_input["gestor"], "acessos": pendentes},
        )
        yield {"email": node_input["email"], "acessos": node_input["sensiveis"]} if aprovado else nada

    def no_de_concessao(sistema: str, sufixo: str = "") -> FunctionNode:
        async def conceder(ctx: Context, node_input: Any) -> Any:
            recursos = node_input["acessos"].get(sistema, [])
            for recurso in recursos:
                await sistemas.conceder(ctx.session.id, sistema, node_input["email"], recurso, ctx.attempt_count)
            return {"sistema": sistema, "conferidos": recursos}

        return FunctionNode(func=conceder, name=f"conceder_{sistema}{sufixo}", retry_config=insistir)

    # Desligamento

    async def levantar_revogacao(ctx: Context, node_input: Any) -> Any:
        acessos = pol.recursos_conhecidos(pol.ler_politica(caminho_politica))
        registro.anotar(ctx.session.id, "revogacao_planejada", {"email": node_input["email"], "procurar_em": acessos})
        return {"email": node_input["email"], "acessos": acessos}

    def no_de_revogacao(sistema: str) -> FunctionNode:
        async def revogar(ctx: Context, node_input: Any) -> Any:
            email, recursos = node_input["email"], list(node_input["acessos"][sistema])
            if sistema == "nuvem":
                # A nuvem lista por pessoa, então dá para achar até papel que saiu da política.
                recursos = await sistemas.papeis_da_pessoa(ctx.session.id, email, ctx.attempt_count)
                recursos += [r for r in node_input["acessos"]["nuvem"] if r not in recursos]
            for recurso in recursos:
                await sistemas.revogar(ctx.session.id, sistema, email, recurso, ctx.attempt_count)
            return {"sistema": sistema, "conferidos": recursos}

        return FunctionNode(func=revogar, name=f"revogar_{sistema}", retry_config=insistir)

    # Fim

    async def concluir(ctx: Context, node_input: Any) -> Any:
        registro.anotar(ctx.session.id, "pedido_concluido", {"ramos": sorted(node_input)})
        return {"concluido": True}

    conferencia = FunctionNode(
        func=conferir_no_diretorio,
        retry_config=RetryConfig(
            max_attempts=8, initial_delay=0.5, max_delay=5, jitter=0.2, exceptions=[DiretorioIndisponivel]
        ),
    )
    inicio = FunctionNode(func=abrir_pedido)
    pergunta = FunctionNode(func=perguntar_ao_rh)
    resposta = FunctionNode(func=receber_resposta)
    politica = FunctionNode(func=aplicar_politica)
    levantamento = FunctionNode(func=levantar_revogacao)
    aprovacao = FunctionNode(func=aprovacao_do_gestor, rerun_on_resume=True)
    livres = tuple(no_de_concessao(s) for s in pol.SISTEMAS)
    sensiveis = tuple(no_de_concessao(s, "_sensivel") for s in pol.SISTEMAS)
    revogacoes = tuple(no_de_revogacao(s) for s in pol.SISTEMAS)
    juntar_concessoes = JoinNode(name="juntar_concessoes")
    juntar_revogacoes = JoinNode(name="juntar_revogacoes")
    fim = FunctionNode(func=concluir)

    return Workflow(
        name="esteira_de_acessos",
        edges=[
            ("START", inicio, agente, conferencia),
            (
                conferencia,
                {"perguntar": pergunta, "admissao": politica, "desligamento": levantamento},
            ),
            (pergunta, resposta, agente),
            # Garantia 4: um ramo por sistema, e a junção espera todos, sensíveis inclusive.
            (politica, (*livres, aprovacao)),
            (aprovacao, sensiveis),
            ((*livres, *sensiveis), juntar_concessoes, fim),
            (levantamento, revogacoes, juntar_revogacoes, fim),
        ],
    )
