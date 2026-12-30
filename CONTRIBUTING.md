# Como contribuir

*English below.*

- Achou um erro? Abra uma issue com o modelo de erro. Falha de segurança vai pelo [SECURITY.md](SECURITY.md).
- Correção pequena (erro, texto, preço de modelo): pode mandar o pull request direto.
- Funcionalidade nova: abra uma issue antes de escrever código. Assim você não gasta tempo em algo que não vai
  entrar.

O projeto tem um mantenedor só, e a resposta pode demorar.

## Preparar

Você precisa de Python 3.9 ou mais novo. Não há dependência para instalar.

    git clone https://github.com/agilit-br/odometria
    cd odometria
    python -m unittest discover -s tests
    python scripts/odometria.py demo

O último comando abre o painel com dados inventados. O repositório usa SHA-256: comece pelo `git clone`, porque um
`git init` comum não consegue buscar os commits.

## O que o pull request precisa respeitar

- Só a biblioteca padrão, em código que rode no Python 3.9.
- Correção de erro vem com um teste que falha sem ela. Teste novo herda da classe `Base`, que usa uma pasta
  temporária e desliga a rede.
- Conexão de rede só em `scripts/odm/cotacao.py`. A página do painel não faz requisição.
- Arquivo do usuário com defeito vira aviso, e a coleta continua.
- Nenhum dado real em teste, captura ou exemplo. Use a demonstração.
- Preço de modelo vem com o link da página oficial de onde saiu.

Os testes rodam no GitHub em Linux e Windows, com Python 3.9 e com o mais novo.

Quem participa segue o [código de conduta](CODE_OF_CONDUCT.md). A contribuição entra sob a licença MIT do projeto.

## English

Small fixes can go straight to a pull request. For a new feature, open an issue first. Python 3.9+, standard library
only; run `python -m unittest discover -s tests`. A bug fix needs a test that fails without it. Never include real
usage data: `python scripts/odometria.py demo` gives you an invented dashboard. Issues in English are welcome.
