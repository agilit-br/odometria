---
name: painel
description: Abre o painel local da OdometrIA, com o histórico de uso e o custo equivalente do Claude Code, e faz a configuração inicial (plano e retenção). Também apaga da base uma pasta, sessão ou projeto ("esquece este cliente na OdometrIA"). Use quando pedirem "odometria", "painel de consumo", "exportar o consumo", "quanto gastei no Claude", "quanto usei de tokens", "custo por projeto", "usage dashboard", ou para a demonstração com dados inventados.
---

# OdometrIA: painel

Responda no idioma de quem pediu. O script é `${CLAUDE_PLUGIN_ROOT}/scripts/odometria.py`. Rode com o
primeiro interpretador que funcionar: `python3`, `python` ou `py` (3.9 ou mais novo). Sem nenhum, diga que
falta o Python e pare.

## Passos

1. Rode `estado`. Ele mostra o plano gravado, a retenção das transcrições e a pasta dos dados.
2. **Só se `plano` for nulo**, faça duas perguntas e grave as respostas juntas:
   - Qual é o plano: Pro, Max 5x, Max 20x, ou API paga por uso. Se a pessoa paga outro valor, some
     `--mensalidade N` (em US$).
   - Se ela quer a busca da cotação, para ver o painel em reais ou pesos. Explique que a busca roda uma vez por
     dia no Banco Central e na ExchangeRate-API, não envia dado de uso e revela a esses serviços o endereço IP e
     o dia. Sem a busca, o painel aceita a cotação digitada.

   Grave com `config --plano pro|max5|max20|api --cotacao sim|nao`. Até essa resposta, a busca fica desligada.
3. **Só se o `plano` era nulo no passo 1 e `retencao_dias` for menor que 90**, explique: o Claude Code apaga transcrições
   depois desse prazo. O plugin guarda os números do que já coletou, mas perde o que for apagado antes de
   uma coleta, o que acontece em quem fica muito tempo sem abrir uma sessão. Ofereça subir `cleanupPeriodDays`
   para 90. Diga que as conversas passam a ocupar disco por mais tempo.
   **Somente com um sim explícito**, rode `retencao --dias 90`. O comando muda só essa chave, guarda uma cópia
   do arquivo antes e não altera nada se o arquivo tiver defeito. Nunca edite o `settings.json` à mão.
4. Rode `abrir`. Informe o caminho do painel e, em duas linhas, o que o resumo da coleta mostrou.

Para a demonstração (dados inventados, bom para mostrar a tela a outra pessoa), rode `demo`.

## Ao explicar o número

- É o preço de API do que foi usado. Não é a fatura, e quem tem assinatura não paga esse valor.
- Se o painel avisar "Preço estimado", diga: o modelo não tem preço próprio (ou não tinha antes da data do aviso), e o
  valor usa o preço do modelo anterior da mesma família.
- Só conta o que está nas transcrições desta máquina. O cartão de conferência no painel mostra a distância
  para o contador do próprio Claude Code.
- A base e o painel têm nomes de pasta e títulos de sessão. Avise antes de a pessoa compartilhar o arquivo.

## Exportar

Para levar os dados a outra ferramenta, rode `exportar` (uma linha por chamada). Opções: `--formato csv|json`,
`--desde` e `--ate` (AAAA-MM-DD, inclusive), `--saida caminho`, `--ocultar` e `--planilha`. Se a pessoa
escreve em português e não nomeia outra ferramenta, use `--planilha` (separador `;`, vírgula decimal e acentos
certos, para o Excel em português). Informe o caminho do arquivo e
quantas linhas saíram. Se a pessoa disser que vai enviar o arquivo a alguém, ofereça `--ocultar` antes: ele
troca nomes por códigos e tira títulos e caminhos, mas datas e volumes continuam. Para um resumo pronto por
dia e projeto, o botão "Exportar CSV" do painel basta.

## Esquecer

Para apagar uma pasta, sessão ou projeto da base e não registrar mais, use `esquecer` com um destes:
`--pasta caminho` (ela e as subpastas; passe o caminho inteiro, no Windows como `C:/pasta`), `--sessao` (id, os 8
primeiros caracteres ou o título exato) ou `--projeto nome` (como aparece no painel).

1. Rode **sem** `--confirmar`. Nada é apagado: o comando atualiza a base e mostra quantas chamadas sairiam, de quais projetos, e o que
   deixa de ser registrado.
2. Mostre a saída à pessoa e diga que apagar não tem volta para o que o Claude Code já limpou do disco.
3. **Somente com um sim explícito** depois dessa saída, repita com `--confirmar`.

Para voltar a registrar: `esquecer --voltar` com `--pasta`, `--sessao` (id inteiro) ou `--tudo`. O que saiu só
volta se a transcrição ainda existir. Os bloqueios "sessão" e "sessão numa pasta" não saem com `--pasta`: se a
prévia mostrar algum, entregue à pessoa o id inteiro (antes da barra `|`), porque depois não há onde procurar.

Diga, quando valer: as transcrições do Claude Code não são tocadas; CSV ou JSON já exportado não muda; com
`--projeto`, uma pasta nova do projeto volta a entrar, e sessões novas de um cliente descoberto pelos arquivos
tocados voltam a levar o nome dele. Com `--pasta` na pasta do cliente, o nome deixa de ser atribuído, mas as
sessões continuam registradas, com o título.

## Moeda

O painel mostra os valores em US$, R$ ou pesos (MXN, ARS, CLP, COP) pelo seletor **Moeda**. A cotação vem
sugerida (PTAX do Banco Central para o real, ExchangeRate-API para os pesos) e a pessoa pode editar o campo.
A busca roda uma vez por dia; se falhar, tenta de novo depois de 6 h.
Os preços oficiais são em US$; a exportação pelo comando continua em US$.

## Agrupamento

Por padrão, o projeto é a raiz do repositório (ou a pasta) e o subprojeto é a primeira pasta abaixo. Se a
pessoa quiser outro agrupamento, siga `references/agrupamento.md`.

## Ajustes

A aba **Diagnóstico** do painel sugere pedidos para a pessoa colar aqui. Cada um vira um comando:

- "Mude o plano da OdometrIA para …": `config --plano pro|max5|max20|api`, ou `--mensalidade N` (em US$). Se o
  `estado` mostrar `cotacao: nao_perguntada`, faça antes a pergunta da cotação do passo 2 e grave as duas juntas.
  Sem `--cotacao`, o comando grava a busca como desligada.
- "Ligue a busca da cotação da OdometrIA" ou "Desligue a busca da cotação da OdometrIA": `config --cotacao sim|nao`. Se a variável
  `ODOMETRIA_SEM_REDE` estiver definida no ambiente, ela vence o `config.json`: diga isso à pessoa.
- "Suba a retenção das transcrições da OdometrIA para N dias": diga que as conversas passam a ocupar disco por
  mais tempo. O pedido com o número de dias já é o sim explícito. Rode `retencao --dias N`.
- "Corrija este erro da OdometrIA: …": abra o arquivo citado na pasta de dados (veja `estado`), mostre o defeito
  à pessoa e corrija preservando as outras chaves e regras.
- "Acrescente ao precos.json da OdometrIA o preço do modelo …": confira o preço na página do campo `fonte` de
  `${CLAUDE_PLUGIN_ROOT}/scripts/precos.json` e grave no `precos.json` da pasta de dados só a vigência nova. Ela
  se junta às do plugin pela data `desde`. No 1.º preço de um modelo, use `"desde": "2000-01-01"`, como a tabela do
  plugin: com a data de hoje, o uso anterior continuaria estimado. Se o preço mudou, use a data da mudança.
- "Agrupe o painel da OdometrIA por cliente": siga `references/agrupamento.md`.
- O comando de atualizar o plugin (`claude plugin marketplace update odometria && claude plugin update
  odometria@odometria`) vai no terminal. Depois, o Claude Code precisa ser reiniciado para carregar a versão nova.

Depois de qualquer ajuste, rode `atualizar` e confira os avisos do painel.
