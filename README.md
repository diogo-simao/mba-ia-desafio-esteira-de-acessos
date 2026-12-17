# Esteira de acessos da Nimbus

Um pedido do RH em texto livre vira exatamente os acessos previstos na política, criados uma única vez, com aprovação do gestor para o que é sensível. No desligamento, a pessoa sai dos quatro sistemas sem deixar sobra.

O modelo lê o pedido, a política decide o acesso e o código garante que ele aconteça uma vez só.

Feito com Python 3.12, Google ADK 2.16.1 (versão exata fixada no `pyproject.toml`), Gemini e FastAPI. O código da solução fica em `esteira/`. As pastas `dados/`, `nimbus/` e `testes/` são as do repositório base, sem alteração.

## Arquitetura

### O grafo

```mermaid
flowchart TD
    START([START]) --> abrir[abrir_pedido]
    abrir --> agente{{interprete<br/>agente Gemini}}
    agente --> conferir[conferir_no_diretorio<br/>MCP]
    conferir -- perguntar --> perguntar[/perguntar_ao_rh<br/>pausa/]
    perguntar --> receber[receber_resposta]
    receber --> agente
    conferir -- admissao --> politica[aplicar_politica]
    conferir -- desligamento --> levantar[levantar_revogacao]

    politica --> ce[conceder_email] & cg[conceder_github] & cc[conceder_chat] & cn[conceder_nuvem] & aprovacao[/aprovacao_do_gestor<br/>pausa/]
    aprovacao --> ses[conceder_email_sensivel] & sgs[conceder_github_sensivel] & scs[conceder_chat_sensivel] & sns[conceder_nuvem_sensivel]
    ce & cg & cc & cn & ses & sgs & scs & sns --> jc([juntar_concessoes])

    levantar --> re[revogar_email] & rg[revogar_github] & rc[revogar_chat] & rn[revogar_nuvem]
    re & rg & rc & rn --> jr([juntar_revogacoes])

    jc --> fim[concluir]
    jr --> fim
```

Só `interprete` usa o modelo. Todos os outros nós são código. O grafo está em [`esteira/workflow.py`](esteira/workflow.py).

| Nó | O que faz | Por que é assim |
| --- | --- | --- |
| `abrir_pedido` | Guarda o texto do RH no estado da sessão e monta a mensagem para o agente. | O texto original fica disponível para a conferência em código. |
| `interprete` | Agente Gemini com `output_schema`. Copia do texto o tipo, a pessoa, o time, o cargo e o nível. | Ler português livre é a única tarefa que precisa de modelo. Ele não tem ferramentas, não vê a política e devolve trechos do texto, não ids nem acessos. |
| `conferir_no_diretorio` | Confere cada trecho contra o texto do RH e contra o diretório, pelo MCP. Escolhe o caminho: perguntar, admissão ou desligamento. | A conferência em código dá sempre a mesma resposta e economiza chamadas ao modelo, que no plano gratuito são poucas. |
| `perguntar_ao_rh` | Pausa com `RequestInput`, dizendo o que falta ou o que não existe no diretório. | O fluxo volta ao agente com a resposta, quantas vezes for preciso, antes de qualquer criação. |
| `receber_resposta` | Monta a nova leitura com a pergunta e a resposta. | Uma resposta curta como "Dados" só faz sentido ao lado da pergunta. |
| `aplicar_politica` | Calcula os acessos e separa os sensíveis. | Garantia 1. |
| `conceder_*` | Um nó por sistema: consulta, cria o que falta e insiste em caso de falha. | Garantias 3 e 4. |
| `aprovacao_do_gestor` | Pausa quando há acesso sensível. Sem sensível, passa direto. | É um ramo ao lado dos outros, então a espera não segura os acessos comuns. |
| `conceder_*_sensivel` | Igual aos `conceder_*`, com a lista que saiu da aprovação. A lista é vazia na recusa. | O mesmo grafo serve para aprovação, recusa e perfil sem sensível, e a junção sempre recebe todos os ramos. |
| `levantar_revogacao` | Lista todos os times, canais e papéis da política. | Garantia 5. |
| `revogar_*` | Um nó por sistema: consulta, remove o que existe e insiste em caso de falha. | Garantias 3 e 5. |
| `juntar_*` | `JoinNode`: espera todos os ramos. | O pedido só conclui quando os quatro sistemas terminam. |
| `concluir` | Anota o fim na trilha. | |

### O agente e o modelo

O agente está em [`esteira/agente.py`](esteira/agente.py). O modelo é configurável no `.env`. O padrão é o `gemini-3.8-flash`, com o `gemini-3.5-flash-lite` de reserva: os dois aparecem como gratuitos na tabela de preços do Google em dezembro de 2026, e o limite diário é contado por modelo. A troca acontece sozinha quando o principal responde 429 ou erro 5xx (`FallbackModel`, do próprio ADK), ou quando passa 25 segundos sem responder (`GeminiComPrazo`). Um pedido completo gasta uma chamada, e cada resposta do RH gasta mais uma. A aprovação do gestor não gasta nenhuma.

Resposta vazia, cortada ou fora do formato é repetida, assim como o limite por minuto. Se o modelo continuar falhando depois de seis tentativas, o pedido termina como `falhou` sem ter criado nada.

### As peças em volta

- [`esteira/api.py`](esteira/api.py): as quatro rotas do contrato, com FastAPI.
- [`esteira/servico.py`](esteira/servico.py): liga a API ao `Runner` do ADK. Cada pedido tem uma sessão própria, em disco, com o mesmo id do pedido.
- [`esteira/leitura.py`](esteira/leitura.py) e [`esteira/textos.py`](esteira/textos.py): a conferência do que o modelo leu.
- [`esteira/diretorio.py`](esteira/diretorio.py): cliente MCP do diretório.
- [`esteira/politica.py`](esteira/politica.py): cálculo dos acessos.
- [`esteira/sistemas.py`](esteira/sistemas.py): chamadas aos quatro sistemas.
- [`esteira/registro.py`](esteira/registro.py): banco SQLite com os pedidos, a trilha e as intenções de escrita.
- [`esteira/plugin_trilha.py`](esteira/plugin_trilha.py): plugin do ADK que alimenta a trilha.

Os dois bancos ficam em `var/`, fora do Git: `esteira.db`, da solução, e `sessoes.db`, do ADK.

### A trilha

`GET /pedidos/{id}/trilha` devolve a lista em ordem. As etapas principais são `pedido_recebido`, `resposta_do_modelo`, `pedido_estruturado`, `pergunta_ao_rh`, `resposta_recebida`, `politica_aplicada`, `aprovacao_solicitada`, `decisao_do_gestor`, `chamada_sistema` (uma por chamada, inclusive as que falharam e as consultas), `acesso_conferido`, `tentativa_falhou` e `pedido_concluido`.

### O que encontrei no ADK e como contornei

- **A saída do agente não chega ao plugin como saída de nó.** O plugin registra a resposta do modelo em `after_model_callback`, e o nó `conferir_no_diretorio` registra o pedido estruturado.
- **Resposta vazia do modelo não é erro para o ADK.** O nó terminaria com saída nula e o grafo seguiria. O `after_model_callback` do agente (`exigir_resposta`) transforma isso em erro, e a política de repetição do nó tenta de novo.
- **O `FallbackModel` só troca de modelo quando recebe um código HTTP.** No teste com o Gemini sobrecarregado, algumas chamadas ficaram sem resposta nenhuma e a reserva nunca entrava. O `GeminiComPrazo` limita cada chamada a 25 segundos e transforma o silêncio em 504.
- **Um nó que se repete roda inteiro de novo.** Por isso todo nó que escreve começa consultando o que já existe.
- **A contagem de tentativas não sobrevive à pausa.** Depois de uma retomada, os nós começam da tentativa 1. Não afeta as garantias, porque a decisão de escrever vem da consulta ao sistema, e não da contagem.

### Limites conhecidos

- Se a API cair no meio da criação dos acessos, o pedido aparece como `falhou` quando ela voltar. Abrir o mesmo pedido de novo completa o que faltou, sem duplicar.
- Se um sistema ficar fora do ar por mais tempo do que as tentativas cobrem (60 por sistema, cerca de cinco minutos), o pedido termina como `falhou`. Vale a mesma saída: abrir de novo.
- A nuvem não tem chave de idempotência, então a proteção é consultar antes de cada escrita. Para isso valer, só a esteira pode estar criando acessos para aquela pessoa naquele momento. Dentro da esteira, um pedido executa por vez.
- O diretório é somente leitura e não recebe quem a esteira admite. Um desligamento de quem não está nele vira pergunta ao RH.

## Garantias

### Garantia 1: quem decide acesso é a política

Em [`esteira/politica.py`](esteira/politica.py), `calcular_acessos` soma os três blocos de `dados/politica.json` e separa os sensíveis:

```python
    total = _somar([politica["todos"], politica["por_time"][time], politica["por_nivel"][nivel]])
```

O nó `aplicar_politica`, em [`esteira/workflow.py`](esteira/workflow.py), é o único que chama essa função, e passa só o time e o nível.

**Por que não depende do modelo:** o formato de saída do agente (`Leitura`, em [`esteira/agente.py`](esteira/agente.py)) não tem campo para acesso, então não há por onde o modelo pedir um. O time e o nível também não são aceitos como ele os escreve. Em [`esteira/leitura.py`](esteira/leitura.py), `conferir` descarta o trecho que não está no texto do RH e procura o item correspondente no diretório:

```python
        if trecho and not textos.aparece(trecho, texto):
            c.descartados[campo] = trecho
```

Se o modelo inventar um time, o trecho não aparece no texto e o fluxo pergunta ao RH.

### Garantia 2: nada sensível sem o gestor

Em [`esteira/workflow.py`](esteira/workflow.py), `aprovacao_do_gestor` pausa com o gestor e a lista dos acessos. Os nós `conceder_*_sensivel` só recebem recursos depois de um `true`:

```python
        aprovado = resposta.get("aprovado") is True
```

Os `conceder_*` comuns recebem outra lista, `plano.livres`, que não contém nenhum sensível. A pausa fica na sessão do ADK e a pendência no banco da esteira, os dois em disco, e por isso o pedido continua depois de um reinício.

A API só aceita booleano nessa resposta (`validar_resposta`, em [`esteira/api.py`](esteira/api.py)), e a pendência é baixada numa única instrução SQL (`consumir_pendencia`, em [`esteira/registro.py`](esteira/registro.py)). A segunda resposta igual não encontra pendência e recebe `409`.

**Por que não depende do modelo:** não há modelo depois da leitura. O gestor vem do diretório, pelo time conferido, e a decisão vai da API para o nó sem passar pelo agente.

### Garantia 3: cada acesso acontece uma vez só

Em [`esteira/sistemas.py`](esteira/sistemas.py), `conceder` só escreve quando a consulta diz que falta:

```python
        if not await self._existentes(pedido_id, sistema, email, recurso, tentativa):
            self._registro.anotar_intencao(pedido_id, "conceder", sistema, recurso)
```

Uma falha passageira vira `SistemaIndisponivel`, e o `RetryConfig` do nó (`insistir`, em [`esteira/workflow.py`](esteira/workflow.py)) roda o nó de novo, desde a consulta. Se o sistema gravou e respondeu 504, o acesso aparece na consulta e a escrita não se repete. É o que resolve a nuvem, que não tem chave de idempotência. O chat tem uma segunda proteção, a `Idempotency-Key`, formada pela pessoa e pelo canal.

A intenção gravada antes da chamada serve para a conta final: depois de um 504, ela mostra que o acesso encontrado foi criado por este pedido, e não por outro.

**Por que não depende do modelo:** a decisão de escrever compara a lista da política com o que o sistema respondeu.

### Garantia 4: os quatro sistemas em paralelo

Em [`esteira/workflow.py`](esteira/workflow.py), `aplicar_politica` abre um ramo por sistema, e o `JoinNode` espera todos:

```python
            (politica, (*livres, aprovacao)),
            (aprovacao, sensiveis),
            ((*livres, *sensiveis), juntar_concessoes, fim),
```

Cada ramo tem a sua política de repetição. Um sistema fora do ar não atrasa os outros.

**Por que não depende do modelo:** o paralelismo está nas arestas do grafo, montado quando a API sobe.

### Garantia 5: desligamento não deixa sobra

Em [`esteira/politica.py`](esteira/politica.py), `recursos_conhecidos` reúne tudo o que aparece em qualquer bloco da política, inclusive os sensíveis. Em [`esteira/sistemas.py`](esteira/sistemas.py), `revogar` consulta cada item e remove o que existir:

```python
        for identificador in existentes:
```

Na nuvem, que lista por pessoa, o nó também remove papéis que já saíram da política e atribuições repetidas. Se um sistema estiver fora do ar, vale a mesma repetição da garantia 3. Acesso de outra pessoa não é tocado, porque toda remoção leva o e-mail da pessoa ou o id de uma atribuição dela.

**Por que não depende do modelo:** o modelo só aponta de quem é o desligamento. O e-mail usado nas remoções é o que o diretório devolve, e o time da pessoa não limita a busca.

## Como rodar

### Pré-requisitos

- [uv](https://docs.astral.sh/uv/) e Python 3.12 ou superior (o uv baixa o Python, se faltar).
- Uma chave do [Google AI Studio](https://aistudio.google.com/apikey).
- As portas 8000, 8100 e 8765 livres.

### Configuração

```bash
cp .env.example .env
uv sync
```

Preencha a chave no `.env`:

| Variável | Obrigatória | Para que serve |
| --- | --- | --- |
| `GOOGLE_API_KEY` | sim | Chave do Google AI Studio. |
| `GEMINI_MODELO` | não | Modelo que lê os pedidos. Padrão: `gemini-3.8-flash`. |
| `GEMINI_MODELO_RESERVA` | não | Modelo usado quando o principal falha ou fica sem cota. Vazio desliga a reserva. |
| `NIMBUS_SISTEMAS_URL` | não | Endereço dos sistemas. Padrão: `http://localhost:8100`. |
| `NIMBUS_DIRETORIO_URL` | não | Endereço do diretório. Padrão: `http://localhost:8765/mcp`. |
| `ESTEIRA_HOST` e `ESTEIRA_PORTA` | não | Onde a API escuta. Padrão: `127.0.0.1` e `8000`. |
| `ESTEIRA_TENTATIVAS_SISTEMA` | não | Tentativas por sistema antes de desistir. Padrão: 60. |

### Subir

Na raiz do projeto, cada comando em um terminal:

```bash
uv run nimbus-sistemas     # http://localhost:8100
```

```bash
uv run nimbus-diretorio    # http://localhost:8765/mcp
```

```bash
uv run esteira-api         # http://localhost:8000
```

Para parar a API, use Ctrl+C. Para continuar de onde parou, repita o comando.

### Usar

```bash
curl -s localhost:8000/pedidos -H 'content-type: application/json' \
  -d '{"texto": "Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04."}'
```

Com o `pedido_id` e o `id` da pendência que vieram na resposta:

```bash
curl -s localhost:8000/pedidos/PEDIDO_ID/respostas -H 'content-type: application/json' \
  -d '{"pendencia_id": "PENDENCIA_ID", "resposta": {"aprovado": true}}'
```

```bash
curl -s localhost:8000/pedidos/PEDIDO_ID/trilha
```

### Conferir o fluxo inteiro

O roteiro executa os passos 1 a 11 do avaliador, roda o verificador e confere o registro. Ele sobe e derruba a própria API, então deixe no ar só os dois serviços da Nimbus:

```bash
uv run python avaliacao/roteiro.py
```

Com `--simulado`, a leitura do texto é feita por um modelo simulado, sem chave e sem gastar cota. O resto do caminho é o mesmo.
