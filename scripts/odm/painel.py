"""Gera o painel (um arquivo HTML, sem rede) a partir de consumo.db."""
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import coletar, comum, cotacao, indicadores, tema

FAMILIAS = tema.SERIES[:-1]  # ordem fixa = cor fixa; o resto é "outros"
MINIMO_TOQUES = 3
RE_TEMPORARIO = coletar.RE_TEMPORARIO
ESPECIAIS = {"@sem": "(sem pasta)", "@casa": "(pasta pessoal)", "@temporario": "(temporário)"}
RE_WORKTREE = re.compile(r"/\.claude/worktrees/.*$")
GENERICAS = {"documents", "documentos", "desktop", "downloads", "users", "home", "dev", "projects", "projetos",
             "repos", "code", "src", "workspace", "git", "github"}


# Contrato com a página: cada linha de "linhas" tem estas colunas, nesta ordem. O modelo.html repete a lista
# (const COLUNAS) e lê as linhas pelo nome; um teste confere que as duas são iguais.
COLUNAS = ("dia", "area", "sub", "inf", "modelo", "fam", "origem", "skill", "agente",
           "n", "usd", "ent", "sai", "lido", "escr")
# Mesmo contrato para cada sessão de "sessoes" (const SESSAO_COLUNAS na página). inicio e fim: instante em
# segundos do 1.º e do último registro da sessão naquele mês; usd_sub: parte de subagentes e advisor (tudo que não é a
# conversa principal);
# entrada: toda a entrada (normal, cache lido e cache escrito), para a taxa de cache.
SESSAO_COLUNAS = ("mes", "titulo", "area", "sub", "usd", "n", "id", "inicio", "fim", "usd_sub", "lido", "entrada")
SESSOES_POR_MES = 50


def classificador(regras, erros=None):
    compiladas = []
    for i, r in enumerate(regras, 1):
        try:
            rx = re.compile(r["padrao"], re.I)
            if not isinstance(r["area"], str) or not isinstance(r.get("sub", ""), (str, type(None))):
                raise TypeError("area e sub precisam ser texto")
            if r.get("sub") and r["sub"] != "@inferir":  # grupo inexistente só apareceria na hora de usar
                rx.sub(r["sub"], "")
            compiladas.append((rx, r))
        except (re.error, KeyError, TypeError, IndexError, AttributeError) as e:
            if erros is not None:
                erros.append(f"config.json: regra {i} ignorada ({type(e).__name__}: {e})")

    def aplicar(cwd):
        for rx, r in compiladas:
            m = rx.search(cwd)
            if m:
                sub = m.expand(r["sub"]) if r.get("sub") else ""
                return r["area"], sub.lower() if r.get("minusculas") else sub
        return None

    return aplicar


def generica(pasta, casa):
    """Pasta que só guarda outras pastas: não serve de projeto para o que está abaixo dela."""
    nome = pasta.split("/")[-1].lower()
    return pasta.lower() == casa.lower() or pasta.count("/") == 0 or nome in GENERICAS or nome.startswith("onedrive")


def automatico(raizes, casa, inicios=()):
    """Projeto = raiz do repositório; sem repositório, a pasta mais alta em que uma sessão foi aberta e que
    contém a chamada. Subprojeto = 1.ª pasta abaixo."""
    abertas = {RE_WORKTREE.sub("", i).rstrip("/") for i in inicios}
    abertas = sorted((i for i in abertas if i and not generica(i, casa) and not RE_TEMPORARIO.search(i)), key=len)

    def local(cwd):
        cwd = RE_WORKTREE.sub("", cwd).rstrip("/")
        raiz = raizes.get(cwd)
        if raiz:
            raiz = RE_WORKTREE.sub("", raiz)
        if not raiz:
            # pasta que não existia mais na coleta: aproveita a raiz conhecida de uma pasta acima
            acima = [r for r in set(raizes.values()) if r and (cwd + "/").startswith(r + "/")]
            raiz = max(acima, key=len) if acima else None
        if not raiz:
            raiz = next((i for i in abertas if (cwd.lower() + "/").startswith(i.lower() + "/")), cwd)
        resto = cwd[len(raiz):].strip("/") if cwd.lower().startswith(raiz.lower()) else ""
        return raiz, resto.split("/")[0]

    nomes = defaultdict(set)
    for cwd in raizes:
        raiz = local(cwd)[0]
        nomes[raiz.split("/")[-1].lower()].add(raiz.lower())

    def aplicar(cwd):
        if not cwd:
            return "@sem", ""
        if RE_TEMPORARIO.search(cwd):
            return "@sessao", ""
        raiz, sub = local(cwd)
        if not raiz:
            return "@sem", ""
        if raiz.lower() == casa.lower():
            return "@casa", ""
        partes = raiz.split("/")
        nome = partes[-1] or raiz
        if len(nomes.get(nome.lower(), ())) > 1 and len(partes) > 1:
            nome = "/".join(partes[-2:])
        return nome, sub

    return aplicar


def cliente_inferido(contagem):
    topo = Counter(contagem).most_common(2)
    if topo and topo[0][1] >= MINIMO_TOQUES and (len(topo) == 1 or topo[0][1] > topo[1][1]):
        return topo[0][0]
    return None


def familia(modelo):
    return next((f for f in FAMILIAS if f in modelo or (f == "fable" and "mythos" in modelo)), "outros")


def conferencia(db):
    """Compara com o contador do próprio Claude Code (cost-state), nesta máquina."""
    deles, nossos, sessoes = Counter(), Counter(), 0
    nosso_por_sessao = defaultdict(Counter)
    for sessao, modelo, usd in db.execute(
            "SELECT sessao, modelo, SUM(custo) FROM chamadas WHERE custo IS NOT NULL GROUP BY 1, 2"):
        nosso_por_sessao[sessao][modelo] += usd
    for sessao, modelos in db.execute("SELECT sessao, modelos FROM custo_claude WHERE desconhecido=0"):
        if sessao not in nosso_por_sessao:
            continue
        try:
            contado = {m: (v.get("costUSD") or 0) for m, v in json.loads(modelos).items()}
        except (ValueError, AttributeError, TypeError, RecursionError):
            continue
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in contado.values()):
            continue
        if not sum(contado.values()):
            continue
        sessoes += 1
        for modelo, usd in contado.items():
            deles[coletar.normalizar_modelo(modelo)] += usd
        nossos.update(nosso_por_sessao[sessao])
    comparados = [m for m, v in deles.most_common() if v > 0]
    if not comparados:
        return None
    # modelo que só o painel contou não entra no total: compensaria o que faltou em outro
    return {"sessoes": sessoes, "nosso": round(sum(nossos[m] for m in comparados), 4),
            "deles": round(sum(deles[m] for m in comparados), 4),
            "extra": round(sum(v for m, v in nossos.items() if m not in comparados), 4),
            "modelos": [[m, round(nossos[m], 4), round(deles[m], 4)] for m in comparados]}


def agrupador(db, cfg):
    """Devolve ({sessao: (titulo, clientes)}, projeto(sessao, cwd) -> (area, sub, inferido))."""
    sessoes = {s: (t, json.loads(c or "{}")) for s, t, c in db.execute("SELECT * FROM sessoes")}
    raizes = {RE_WORKTREE.sub("", c).rstrip("/"): r for c, r in db.execute("SELECT * FROM pastas")}
    regras = classificador(cfg.get("regras", []), cfg.get("erros"))
    inicios = [r[0] for r in db.execute("SELECT cwd, MIN(ts) FROM chamadas GROUP BY sessao")]
    auto = automatico(raizes, Path.home().as_posix(), inicios)

    def aplicar(cwd):
        return regras(cwd) or auto(cwd)

    pastas = defaultdict(Counter)
    for sessao, cwd, n in db.execute("SELECT sessao, cwd, COUNT(*) FROM chamadas GROUP BY 1, 2"):
        pastas[sessao][cwd] += n
    principal = {}
    for sessao, contagem in pastas.items():
        for cwd, _ in contagem.most_common():
            if aplicar(cwd)[0] != "@sessao":
                principal[sessao] = cwd
                break

    def projeto(sessao, cwd):
        area, sub = aplicar(cwd)
        if area == "@sessao":
            if sessao not in principal:
                return "@temporario", "", False
            area, sub = aplicar(principal[sessao])
        if sub == "@inferir":
            nome = cliente_inferido(sessoes.get(sessao, (None, {}))[1])
            return area, nome or "", bool(nome)
        return area, sub, False

    return sessoes, projeto


def estados_dos_meses(meses, cobertura, lacunas, hoje):
    """Estado de cada mês e o dado do motivo. Prioridade: lacuna > pode faltar > em curso > completo.

    - lacuna: ficou mais que a retenção sem coleta; o que rodou no intervalo pode ter sido apagado.
    - pode_faltar: o mês começa antes de cobertura_desde (1.ª coleta menos a retenção conhecida).
    - em_curso: o mês ainda não terminou.
    """
    atual = hoje.isoformat()[:7]
    estados = {}
    for mes in sorted(set(meses) | {atual}):
        lacuna = next(([a, b] for a, b in lacunas if a[:7] <= mes <= b[:7]), None)
        if lacuna:
            estados[mes] = {"estado": "lacuna", "de": lacuna[0], "ate": lacuna[1]}
        elif mes + "-01" < cobertura:
            estados[mes] = {"estado": "pode_faltar", "desde": cobertura}
        elif mes == atual:
            estados[mes] = {"estado": "em_curso"}
        else:
            estados[mes] = {"estado": "completo"}
    return estados


def montar(dados):
    precos = comum.precos(dados)
    cfg = comum.configuracao(dados)
    db = coletar.abrir_base(dados)
    db.row_factory = None
    sessoes, projeto = agrupador(db, cfg)

    acumulador = indicadores.Acumulador(precos)
    linhas, por_sessao, por_dia = defaultdict(lambda: [0] * 6), {}, Counter()
    for (ts, dia, sessao, cwd, modelo, origem, ent, sai, lido, c5, c1, buscas, velocidade, geo, skill, agente,
         usd) in db.execute(
            "SELECT ts, dia, sessao, cwd, modelo, origem, entrada, saida, cache_lido, cache_5m, cache_1h, buscas, "
            "velocidade, geo, skill, agente, custo FROM chamadas WHERE modelo <> '<synthetic>'"):
        area, sub, inferido = projeto(sessao, cwd)
        v = linhas[(dia, area, sub, int(inferido), modelo, familia(modelo), origem, skill or "", agente or "")]
        for i, x in enumerate((1, usd or 0, ent, sai, lido, c5 + c1)):
            v[i] += x
        por_dia[dia] += usd or 0
        quando = indicadores.momento(ts)
        acumulador.somar(dia, modelo, origem, ent, sai, lido, c5, c1, buscas, velocidade, geo, usd, quando)
        s = por_sessao.setdefault((dia[:7], sessao), {"usd": 0, "n": 0, "proj": Counter(), "inicio": None,
                                                      "fim": None, "sub": 0, "lido": 0, "ent": 0})
        s["usd"] += usd or 0
        s["n"] += 1
        s["proj"][(area, sub)] += usd or 0
        s["lido"] += lido
        s["ent"] += ent + lido + c5 + c1
        if origem != "principal":
            s["sub"] += usd or 0
        if quando:
            s["inicio"] = min(s["inicio"] or quando[2], quando[2])
            s["fim"] = max(s["fim"] or quando[2], quando[2])

    lista = []
    for (mes, sessao), s in por_sessao.items():
        sessao = sessao or "?"
        area, sub = s["proj"].most_common(1)[0][0]
        inteiro = lambda x: None if x is None else int(x)
        lista.append([mes, sessoes.get(sessao, (None, {}))[0] or sessao[:8], area, sub, round(s["usd"], 4), s["n"],
                      sessao, inteiro(s["inicio"]), inteiro(s["fim"]), round(s["sub"], 4), s["lido"], s["ent"]])
    lista.sort(key=lambda x: -x[4])
    # as 50 mais caras de cada mês, com as partes dessas sessões em todos os meses (o período "Tudo" soma inteiro)
    por_mes, escolhidas = Counter(), set()
    for x in lista:
        por_mes[x[0]] += 1
        if por_mes[x[0]] <= SESSOES_POR_MES:
            escolhidas.add(x[6])
    lista = [x for x in lista if x[6] in escolhidas]

    colunas = [c[1] for c in db.execute("PRAGMA table_info(coletas)")]
    recentes = [dict(zip(colunas, r)) for r in db.execute("SELECT * FROM coletas ORDER BY ts DESC LIMIT 10")]
    ultima = recentes[0] if recentes else None
    hoje = dt.date.today()
    cobertura = coletar.meta(db, "cobertura_desde") or hoje.isoformat()
    lacunas = json.loads(coletar.meta(db, "lacunas") or "[]")
    estado_cotacao = cotacao.ler(dados)
    data_ou_nada = lambda v: v if isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}", v) else None
    # config.json ilegível: a busca não roda (odometria.cotar), então o diagnóstico também diz desligada
    config_ilegivel = comum.ler_do_usuario(Path(dados) / "config.json")[1] is not None
    meses = estados_dos_meses({k[0][:7] for k in linhas}, cobertura, lacunas, hoje)
    plano = cfg.get("plano")
    mensalidade = plano.get("mensalidade_usd") if isinstance(plano, dict) else None
    resultado = {
        "gerado": dt.datetime.now().isoformat(timespec="seconds"),
        "coleta": ultima,
        "plano": cfg.get("plano"),
        "cobertura": cobertura,
        "lacunas": lacunas,
        "meses": meses,
        "precos_lidos": precos["lido_em"],
        "linhas": [list(k) + [v[0], round(v[1], 5)] + v[2:] for k, v in sorted(linhas.items())],
        "sessoes": lista,
        "indicadores": dict(acumulador.resultado(), ritmo=indicadores.ritmo(por_dia, hoje, meses, mensalidade)),
        "sem_preco": [r[0] for r in db.execute("SELECT DISTINCT modelo FROM chamadas WHERE custo IS NULL")],
        # [modelo, modelo que emprestou o preço, 1.º dia com preço próprio ou None]: antes desse dia, é estimativa
        "estimados": [[m, ", ".join(sorted(bases)), min((p["desde"] for p in precos["modelos"].get(m, [])), default=None)]
                      for m, bases in sorted(acumulador.estimados.items())],
        "conferencia": conferencia(db),
        "erros_config": cfg["erros"] + precos["erros"],
        "cotacoes": cotacao.para_painel(dados),
        "diagnostico": {
            "coletas": recentes,
            "primeira_coleta": db.execute("SELECT MIN(ts) FROM coletas").fetchone()[0],
            "dados": Path(dados).as_posix(),
            "retencao": comum.retencao_dias(),
            "erros_config": cfg["erros"],
            "erros_precos": precos["erros"],
            "cotacao": {"desligada": config_ilegivel or cotacao.desligada(cfg),
                        "nao_perguntada": not config_ilegivel and cotacao.situacao(cfg) == "nao_perguntada",
                        "buscado_em": data_ou_nada(estado_cotacao.get("buscado_em")),
                        "tentado_em": data_ou_nada(estado_cotacao.get("tentado_em"))},
        },
    }
    db.close()
    return resultado


def gerar(dados=None, saida=None, demo=False, arquivo_tema=None):
    dados = Path(dados or comum.pasta_dados())
    saida = Path(saida or dados / "painel.html")
    cores, erros_tema = tema.carregar(Path(arquivo_tema or dados / "tema.css"))
    conteudo = montar(dados)
    conteudo["demo"] = demo
    conteudo["erros_tema"] = erros_tema
    conteudo["tema_proprio"] = Path(arquivo_tema or dados / "tema.css").exists()
    if demo:  # a demonstração não mostra caminho da máquina de quem a gerou
        conteudo["diagnostico"]["dados"] = "~/.odometria"
        conteudo["diagnostico"]["retencao"] = 30  # nem a retenção real da máquina
    # "<" escapado: título de sessão não consegue fechar o <script>
    bruto = json.dumps(conteudo, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    modelo = (comum.SCRIPTS / "modelo.html").read_text("utf-8")
    comum.gravar_atomico(saida, modelo.replace("/*TEMA*/", tema.css(cores), 1).replace("/*DADOS*/null", bruto, 1))
    return saida
