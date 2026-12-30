# Segurança

*English below.*

## Versões com correção

Só a última versão publicada recebe correção de segurança. Atualize o plugin antes de relatar.

## Como relatar uma falha

Não abra issue pública. Use o relato privado do GitHub:
[Report a vulnerability](https://github.com/agilit-br/odometria/security/advisories/new). É preciso ter conta no
GitHub.

Conte o que acontece, como repetir e quais versões você usa (plugin, Claude Code, Python e sistema). Não envie a sua
base `consumo.db`, transcrições nem o painel real: eles podem ter nome de cliente e caminho de pasta. O painel de
demonstração usa dados inventados e serve de exemplo.

O projeto tem um mantenedor só, então não há prazo garantido de resposta. A conversa segue no próprio relato, e a
falha confirmada é divulgada depois que a correção sair.

## O que interessa saber

- Dado de uso saindo do computador. A única conexão do plugin é a busca da cotação do dólar.
- Título de sessão, tema ou cotação que consiga executar código na página do painel.
- Fórmula que passe para a planilha no CSV exportado.
- Nome que continue visível numa exportação com nomes ocultos.
- Arquivo do usuário apagado ou alterado sem consentimento.

## English

Only the latest release gets security fixes. Please do not open a public issue: use
[Report a vulnerability](https://github.com/agilit-br/odometria/security/advisories/new). Include steps to reproduce
and your plugin, Claude Code, Python and OS versions. Do not attach your `consumo.db`, transcripts or real dashboard,
as they may contain client names and paths. There is a single maintainer, so response time is not guaranteed.
