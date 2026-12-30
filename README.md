# OdometrIA para Claude Code

Primeira peça da OdometrIA, medição de uso de IA.

**Rodou, ficou registrado.** O histórico de uso do Claude Code que fica no seu computador. Mostra quanto o seu
uso custaria ao preço de API, por projeto, modelo, sessão, subagente, skill e advisor, e mostra a distância
entre a soma dele e o custo que o próprio Claude Code gravou.

*English summary at the end.*

![Painel com dados simulados](docs/painel-claro.png)

## Comece em 2 minutos

Antes de instalar, confira o Python 3.9 ou mais novo (só a biblioteca padrão) e, no Windows, o Git Bash. Sem
Python, a coleta não acontece. Enquanto não houver uma primeira coleta, o Claude Code avisa ao abrir a sessão
(conferido no terminal, no Windows).

Funciona onde o Claude Code roda na sua máquina: terminal, extensão do VS Code, JetBrains e aba Code do app
Claude Desktop. Não lê o chat do claude.ai, o Claude Code na nuvem nem chamadas de API feitas por outros
programas. Vale para qualquer plano: Pro, Max ou API.

1. Instale, dentro de uma sessão do Claude Code:

   ```
   /plugin marketplace add agilit-br/odometria
   /plugin install odometria@odometria
   ```

   Ou no terminal, num comando só (Claude Code 2.1.292 ou mais novo):

   ```
   claude plugin install odometria --marketplace agilit-br/odometria
   ```

2. Abra uma sessão nova. A coleta começa sozinha, ao abrir e ao fechar cada sessão.
3. Peça `/odometria:painel`. Na primeira vez, ele pergunta o seu plano e se pode buscar a cotação do dólar.

Depois, peça em português mesmo:

- "agrupa o painel por cliente"
- "exporta os dados da OdometrIA"
- "mostra o painel de demonstração" (dados inventados, para mostrar a tela a alguém)

O `/usage` do Claude Code mostra 24 horas ou 7 dias, sem separar por projeto. O painel mostra o mês inteiro por
projeto, guarda o histórico depois que o Claude Code apaga as transcrições (30 dias, por padrão), soma o
advisor, compara a própria soma com o custo que o Claude Code gravou e converte para real ou pesos. A aba
Indicadores traz a projeção do mês, a economia do cache e a troca de modelo.

## Por que existe

- O Claude Code apaga as transcrições depois de um prazo (`cleanupPeriodDays`, 30 dias por padrão). O
  plugin copia os números para uma base local, que não expira, a cada abertura e fechamento de sessão.
- O consumo do advisor vem separado dentro de cada mensagem, fora do total dela. O plugin conta os dois.
- Nenhum painel feito a partir das transcrições enxerga tudo. Este compara, na sua máquina, a própria soma
  com o custo que o Claude Code gravou, e mostra a distância.

## Instalar

Precisa de Python 3.9 ou mais novo (só a biblioteca padrão). No Windows, precisa também do Git Bash.
Testado até agora no Windows, com Python 3.14 e 3.15; os testes automáticos também passam no Linux com Python 3.9.

```
/plugin marketplace add agilit-br/odometria
/plugin install odometria@odometria
```

Abra uma sessão nova e peça:

```
/odometria:painel
```

A coleta já começa na primeira sessão depois de instalar e roda em segundo plano, ao abrir e ao fechar.
Se uma sessão terminar sem isso (queda, computador desligado), ela entra na próxima coleta, desde que a
transcrição ainda exista. Se passar mais que o prazo de retenção sem nenhuma, o painel marca o mês com
"(lacuna)".

## O que dá para fazer

| Pedido | Resultado |
|---|---|
| `/odometria:painel` | configura o plano na primeira vez e abre o painel |
| "mostra o painel de demonstração" | o mesmo painel com dados inventados |
| `/odometria:tema` | veste o painel com as suas cores e a sua fonte |
| "agrupa o painel por cliente" | regras próprias de agrupamento |
| "esquece este projeto na OdometrIA" | apaga da base e não registra de novo (veja os limites em *Esquecer*), depois de mostrar o que sai |

O painel tem português e inglês, modo claro e escuro, filtro por mês e três frases no topo dizendo onde foi
o consumo.

Cada mês leva um rótulo quando não dá para garantir que está inteiro: "(em curso)" enquanto não termina,
"(pode faltar)" se começa antes da cobertura garantida e "(lacuna)" se ficou sem coleta por mais tempo que a
retenção. A cobertura garantida começa no que vier primeiro: 30 dias antes da sua 1.ª coleta (ou o prazo de
retenção, se for menor) ou o dia seguinte à conversa principal mais antiga que ainda existia nela. O Claude
Code apaga as conversas por idade, então o que é mais novo que essa conversa não foi apagado. Transcrições de
subagente não entram nessa conta, porque podem continuar no disco depois do prazo. Se você apagar
transcrições à mão, o painel não tem como saber.

A aba **Diagnóstico** mostra o motivo de cada mês, as últimas coletas, a configuração e os ajustes possíveis,
cada um com o pedido pronto para copiar e colar no Claude Code. A página não altera nada sozinha.

![Aba Diagnóstico com dados simulados](docs/painel-diagnostico.png)

A aba **Indicadores** segue o mesmo filtro de período e traz cinco números:

- **Projeção do mês.** Só aparece no mês em curso; nos outros meses, o cartão mostra o total. A conta é o
  acumulado até agora mais a média diária dos 7 dias completos até ontem, vezes os dias que faltam. Dia sem uso
  conta zero. Se o histórico começa dentro desses 7 dias, a média usa só os dias desde o início. Junto vão as
  vezes da mensalidade (com um plano de assinatura) e o ritmo contra a média diária do mês anterior, só se esse
  mês estiver completo. A página mostra a data do cálculo: aberta dias depois, ela não se atualiza sozinha.
- **Economia do cache.** Quanto o período custaria se todo token de entrada pagasse o preço normal, menos o
  custo real. A aba mostra as duas partes: o que a leitura do cache poupou e o que a escrita no cache custou a
  mais.
- **Troca de modelo.** Escolha o modelo de origem, o de destino e quais chamadas entram: todas, só a conversa
  principal, ou só subagentes e advisor. A conta repete os mesmos tokens com o preço do destino. Ela não sabe
  se o outro modelo chegaria ao mesmo resultado, nem com quantos tokens. Os destinos são o modelo mais novo de
  cada família na tabela de preços.
- **Horário de uso.** Uma grade de 7 dias × 24 horas, no fuso desta máquina, com um botão que alterna entre
  custo e número de chamadas.
- **Sessões mais caras.** As 10 do período, quanto elas somam do total, a duração (do 1.º ao último registro;
  uma sessão retomada dias depois conta o intervalo inteiro), a parte de subagentes e advisor e quanto da
  entrada veio do cache. O painel guarda as 50 sessões mais caras de cada mês, com as partes delas em todos os
  meses.

Chamada de modelo sem preço fica fora do cache e da troca, e a aba diz quantas ficaram de fora. Chamada com preço
estimado entra na conta (veja os limites em *O que o número é*).

![Aba Indicadores com dados simulados](docs/painel-indicadores.png)

## Levar os dados para outra ferramenta

**No painel**, o botão "Exportar CSV" baixa os totais do período escolhido, por dia, projeto, modelo, origem,
skill e agente. Em português sai com `;` e vírgula decimal, para abrir direto na planilha; em inglês, com `,`.

**Pelo chat** ("exporta os dados da OdometrIA") ou pela linha de comando, sai uma linha por chamada:

```
python scripts/odometria.py exportar [--formato csv|json] [--desde AAAA-MM-DD] [--ate AAAA-MM-DD] [--ocultar] [--planilha]
```

`--planilha` grava o CSV com `;`, vírgula decimal e acentos certos, para abrir no Excel em português. O arquivo
vai para a pasta de dados, a menos que você use `--saida`. Instalado pelo marketplace, o script fica na pasta
do plugin; pelo chat você não precisa saber onde.

**Nomes ocultos** (caixa no painel ou `--ocultar`): projeto, pasta, sessão, skill e agente viram códigos, e
título, caminho, plugin e servidor MCP saem do arquivo. Isso esconde nomes, mas não torna o arquivo anônimo:
datas e volumes continuam lá.

**Direto na base.** `consumo.db` é SQLite. A tabela `chamadas` tem uma linha por chamada: `ts`, `dia`,
`sessao`, `cwd`, `modelo`, `origem`, `entrada`, `saida`, `cache_lido`, `cache_5m`, `cache_1h`, `buscas`,
`velocidade`, `geo`, `skill`, `agente`, `plugin`, `mcp` e `custo`. Os títulos estão em `sessoes`. Abra só
para leitura: o agrupamento por projeto é calculado na hora e não está gravado ali.

## Esquecer

Para tirar uma pasta, uma sessão ou um projeto da base, e não registrar mais:

```
python scripts/odometria.py esquecer --pasta CAMINHO | --sessao ID_OU_TÍTULO | --projeto NOME
```

Sem `--confirmar`, o comando só mostra o que seria apagado. Com ele, apaga as chamadas, o título da sessão e os
registros de arquivo, e gera o painel de novo. A base passa a guardar um resumo criptográfico do que foi
esquecido, sem o nome nem o caminho, para a coleta não trazer de volta. Quem tem a base consegue testar se um
caminho que já conhece está entre os esquecidos. Uma sessão que passou pela pasta
esquecida e por outras perde o título e a comparação com o contador nativo; as chamadas das outras pastas ficam.
A prévia conta as sessões com chamadas a apagar. Uma sessão que só tem cópia dessas chamadas, ou que passou
pela pasta sem gastar nada, também perde o título e não entra nessa conta. Isso depende da transcrição dela: se já
saiu do disco, o título fica, e é preciso esquecer essa sessão também. A prévia diz também quantas das sessões que
ficam perdem o nome de um cliente. Quando todas as pastas de uma sessão saem, o que ela fez na pasta
temporária sai junto. A cópia de uma chamada esquecida em outra sessão também não entra.

Uma sessão ramificada (*fork*) copia o histórico da original, e o trecho copiado conta como da original. Esquecer a
original tira esse trecho das duas, e a ramificada perde o título. Esquecer a ramificada tira só o que foi feito
nela. Limite: a cópia feita por versão antiga do Claude Code não diz de onde veio (a 2.1.311 não diz; a 2.1.332 já
diz). Nesse caso, o trecho fica no nome da sessão que foi lida primeiro: esquecer essa tira o trecho das duas, e a
outra perde o título; esquecer a outra deixa o trecho na base. Se essa cópia está numa pasta já esquecida, o trecho
pode sair também da original.

Se a pasta é de um cliente descoberto só pelos arquivos tocados, `--pasta` com ela tira o nome dele das sessões e
não o descobre mais. As chamadas feitas a partir de outras pastas ficam, com o título da sessão. Um cliente de mesmo
nome em outra raiz continua sendo descoberto. As sessões dele que já não têm transcrição no disco perdem o nome, e
duas raízes com os dois últimos nomes iguais (`a/x/clientes` e `b/x/clientes`) contam como o mesmo lugar.

`--voltar` volta a registrar. O apagado só retorna se a transcrição ainda existir.

- `--voltar --pasta CAMINHO` tira o bloqueio de uma pasta. O que outros bloqueios tiraram continua fora.
  Exceção: se dois bloqueios cobriam a mesma sessão, o que ela fez na pasta temporária pode voltar.
- `--voltar --sessao ID` tira o de uma sessão, inclusive o de "sessão numa pasta". Exige o id inteiro, que a
  prévia mostra (antes da barra `|`). Anote: depois de apagada, não há onde procurar a sessão.
- `--voltar --tudo` tira todos.

O que o comando não faz: apagar as transcrições do Claude Code ou mudar um CSV ou JSON já exportado. O `--projeto`
usa o agrupamento do momento do pedido: uma pasta nova desse projeto, fora das já bloqueadas, volta a ser
registrada. Se a pasta do projeto só guarda outras (a pessoal, ou nomes como `dev` e `Documents` fora de um
repositório), sai só ela, sem as subpastas. Sessões novas de um cliente descoberto pelos arquivos tocados também voltam a levar o nome dele. Com
`--pasta` na pasta do cliente, o nome deixa de ser atribuído; as sessões continuam registradas, com o título.
No `--projeto`, um subprojeto se escreve como `área/subprojeto`.

## O que o número é

É quanto o seu uso custaria ao preço de API. **Não é a sua fatura.** Quem paga assinatura não paga esse valor.

Limites que vale saber antes de confiar:

- Só conta esta máquina, e só o que está nas transcrições. O cartão de conferência mostra a diferença para o
  contador do Claude Code, que varia por modelo.
- O que a limpeza apagou antes da primeira coleta não volta. Os meses afetados aparecem como incompletos.
- Os preços vêm de uma tabela no plugin ([scripts/precos.json](scripts/precos.json)), com a data de leitura.
  Depois de 60 dias o painel avisa. Um `precos.json` na pasta de dados vence o do plugin.
- Modelo que ainda não está na tabela usa, como estimativa, o preço do modelo anterior da mesma família (um Opus
  novo usa o do Opus anterior). O painel avisa, diz de qual modelo veio o preço e mostra quanto do total é estimado.
  O valor certo pode ser maior ou menor. Na exportação, a chamada estimada sai sem marca. Sem modelo anterior na
  tabela, a chamada fica fora do total, com aviso.
- O formato das transcrições não é uma interface pública e pode mudar. O painel avisa quando deixa de
  entender linhas.

## Privacidade

- Nada do seu uso sai do seu computador. Não há telemetria, e a página não faz requisição de rede.
- A única conexão é a busca da cotação do dólar, uma vez por dia (se falhar, tenta de novo depois de 6 h),
  para ver o painel em reais ou em pesos: a
  PTAX do Banco Central (`olinda.bcb.gov.br`) e a ExchangeRate-API (`open.er-api.com`). Ela não envia nenhum
  dado de uso; como toda requisição, revela a esses dois serviços o seu endereço IP e o dia da busca.
  Numa instalação nova, a busca fica desligada até você responder: o `/odometria:painel` pergunta na primeira
  vez, junto com o plano. Instalações que já tinham um plano válido gravado antes da versão 1.1.1, sem a chave
  `cotacao`, continuam buscando.
  Para desligar depois, use `config --cotacao nao`, ponha `"cotacao": false` no `config.json` ou defina
  `ODOMETRIA_SEM_REDE` com qualquer valor que não seja vazio nem `0` (por exemplo, `1`). O campo de cotação do
  painel continua aceitando o valor digitado.
- A base guarda números, o caminho completo das pastas e dos arquivos de transcrição, título de sessão, nomes
  de skill, agente, plugin e servidor MCP e, se você ligar a inferência, os nomes de cliente. Guarda também um
  identificador sorteado da instalação, que não vem da máquina nem de você e não sai da base. Não guarda o texto
  de pedidos nem de respostas. Depois de um `esquecer`, os caminhos das transcrições passam a ser guardados só como
  resumo criptográfico, enquanto houver bloqueio. Se todos forem tirados com `--voltar`, voltam a ser guardados por
  extenso.
- Por isso o painel pode revelar nome de cliente ou assunto. Confira antes de compartilhar; para mostrar a
  tela, use a demonstração.

## Onde ficam os dados

Em `~/.odometria/` (ou na pasta da variável `ODOMETRIA_DIR`). Fica fora da pasta do plugin de propósito:
desinstalar não apaga o seu histórico. Para apagar tudo, remova essa pasta. Para apagar uma parte, veja
*Esquecer*.

## Configuração

Pelo chat, `/odometria:painel` e `/odometria:tema` perguntam e gravam por você. Para editar à mão, tudo fica
na pasta de dados (`~/.odometria/`, ou a de `ODOMETRIA_DIR`; o comando `estado` mostra qual é). Um arquivo
com defeito não para a coleta: o painel mostra o aviso e segue com o que der.

**`config.json`**

```json
{
  "plano": { "nome": "Max 5x", "mensalidade_usd": 100 },
  "cotacao": true,
  "regras": [
    { "padrao": "/trabalho/clientes/([^/]+)", "area": "Clientes", "sub": "\\1" }
  ],
  "inferir_cliente": { "pastas": ["~/trabalho/clientes"] }
}
```

| Chave | Para que serve |
|---|---|
| `plano` | mensalidade em US$ para o cartão "Contra a mensalidade". `null` em `mensalidade_usd` para API paga por uso. Pelo comando: `config --plano pro\|max5\|max20\|api` ou `--mensalidade N`; numa instalação nova, sem `--cotacao sim`, a busca da cotação fica desligada |
| `cotacao` | `true` liga a busca da cotação; qualquer outro valor desliga. Sem a chave, a busca fica desligada enquanto o plano não estiver gravado. Pelo comando: `config --cotacao sim\|nao` |
| `regras` | agrupamento próprio por pasta (expressão regular). A primeira regra que casar vence |
| `inferir_cliente` | pastas onde cada subpasta é um cliente, para a regra com `"sub": "@inferir"` |

O detalhe de `regras` e `inferir_cliente` está em
[skills/painel/references/agrupamento.md](skills/painel/references/agrupamento.md).

**`precos.json`** (opcional): acrescenta ou corrige preços da tabela do plugin. Cada modelo tem uma lista de
vigências, em US$ por milhão de tokens: `input`, `output`, `read` (cache lido), `cw5` e `cw1h` (cache escrito
de 5 min e de 1 h) e `desde` (AAAA-MM-DD). As suas vigências se juntam às do plugin pela data `desde`; na
mesma data, vale a sua. Para um preço que mudou, basta a vigência nova: o histórico anterior continua com o
preço antigo. Entrada incompleta é ignorada com aviso. No exemplo, os valores são ilustrativos:

```json
{
  "modelos": {
    "claude-sonnet-5-5": [
      {
        "desde": "2027-01-01",
        "input": 2,
        "cw5": 2.5,
        "cw1h": 4,
        "read": 0.1,
        "output": 10
      }
    ]
  }
}
```

**`tema.css`** (opcional): cores e fonte do painel. Use `/odometria:tema`, que confere a legibilidade e guarda
o tema anterior para você poder desistir.

**Variáveis de ambiente**

| Variável | Efeito |
|---|---|
| `ODOMETRIA_DIR` | outra pasta de dados |
| `ODOMETRIA_SEM_REDE` | com qualquer valor que não seja vazio nem `0`, desliga a busca da cotação |
| `CLAUDE_CONFIG_DIR` | onde ler as transcrições, se o seu Claude Code usa outra pasta de configuração |

## Desenvolver

```
python -m unittest discover -s tests
python scripts/odometria.py demo
```

## English

### Get started in 2 minutes

You need Python 3.9 or newer (standard library only) and, on Windows, Git Bash. Without Python nothing is
collected; until the first collection, Claude Code shows a warning when a session starts (checked in the terminal,
on Windows).

It works wherever Claude Code runs on your machine: terminal, the VS Code extension, JetBrains and the Code tab
of the Claude Desktop app. It does not read claude.ai chat, Claude Code on the web, or API calls made by other
programs. Any plan works: Pro, Max or API.

1. Install, inside a Claude Code session:

   ```
   /plugin marketplace add agilit-br/odometria
   /plugin install odometria@odometria
   ```

   Or from your shell, in one command (Claude Code 2.1.292 or newer):

   ```
   claude plugin install odometria --marketplace agilit-br/odometria
   ```

2. Start a new session. Collection runs by itself when each session starts and ends.
3. Ask for `/odometria:painel`. The first time, it asks for your plan and whether it may fetch the exchange rate.

Then ask in plain words: "group the dashboard by client", "export the OdometrIA data", "show the demo
dashboard" (made-up data, safe to share on screen). Switch the dashboard to English with its Language selector.

### About

OdometrIA (odômetro, "odometer", ending in IA, Portuguese for AI) is a family of AI usage tools; this Claude Code plugin is the first one. It keeps a durable, local history of your usage and renders a
single-file dashboard: API-equivalent cost by project, model, session, subagent, skill and advisor. It keeps
the numbers after Claude Code cleans up old transcripts, and it shows how far its total is from the cost
Claude Code itself recorded. Python 3.9+, standard library only, no telemetry; the only network call is a once-a-day exchange-rate fetch (retried after 6 h on failure) for the
BRL and peso views, which can be turned off. An `esquecer` (forget) command deletes a folder, session or project from the local database and keeps it from being collected again (with a project, folders created later are collected). The dashboard has
an English view. An Indicators tab shows the month projection (last 7 full days), net cache savings, a model-switch simulation (same tokens, other price), a day × hour grid and the most expensive sessions. A Diagnostics tab explains why a month may be partial (in progress, before the first collection, or a
collection gap) and lists ready-to-paste adjustments. Settings live in `~/.odometria/config.json` (see *Configuração*). Commands: `/odometria:painel` and `/odometria:tema`.

## Autoria

Feito por Jonas R. Pacheco (AGILIT). Licença MIT. Projeto independente, sem vínculo com a Anthropic. Claude e
Claude Code são marcas da Anthropic.
