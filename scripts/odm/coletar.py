"""Lê as transcrições do Claude Code e acumula uma linha por chamada de API em consumo.db.

Só insere ou atualiza, nunca apaga: o que a limpeza do Claude Code remover continua na base.
Não grava texto de prompt nem de resposta (só o título da sessão).
"""
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from . import comum

ESQUEMA = """
CREATE TABLE IF NOT EXISTS chamadas(
  chave TEXT PRIMARY KEY, ts TEXT, dia TEXT, sessao TEXT, cwd TEXT, modelo TEXT, origem TEXT,
  entrada INTEGER, saida INTEGER, cache_lido INTEGER, cache_5m INTEGER, cache_1h INTEGER,
  buscas INTEGER, velocidade TEXT, geo TEXT, skill TEXT, agente TEXT, plugin TEXT, mcp TEXT, custo REAL);
CREATE TABLE IF NOT EXISTS sessoes(sessao TEXT PRIMARY KEY, titulo TEXT, clientes TEXT);
CREATE TABLE IF NOT EXISTS custo_claude(sessao TEXT PRIMARY KEY, total_usd REAL, desconhecido INTEGER, modelos TEXT);
CREATE TABLE IF NOT EXISTS coletas(ts TEXT, arquivos INTEGER, chamadas INTEGER, novas INTEGER,
  linhas_ruins INTEGER, divergencias INTEGER, sem_preco INTEGER, alertas TEXT);
CREATE TABLE IF NOT EXISTS arquivos(caminho TEXT PRIMARY KEY, tamanho INTEGER, mtime INTEGER, toques TEXT,
  ruins INTEGER, divergencias INTEGER, respostas INTEGER, sem_uso INTEGER);
CREATE TABLE IF NOT EXISTS pastas(cwd TEXT PRIMARY KEY, raiz TEXT);
CREATE TABLE IF NOT EXISTS meta(chave TEXT PRIMARY KEY, valor TEXT);
CREATE TABLE IF NOT EXISTS bloqueios(tipo TEXT, marca TEXT, PRIMARY KEY(tipo, marca));
"""
COLS = ("chave ts dia sessao cwd modelo origem entrada saida cache_lido cache_5m cache_1h "
        "buscas velocidade geo skill agente plugin mcp").split()
DA_PRIMEIRA = ("ts", "dia", "sessao", "cwd")  # vêm da cópia mais antiga; o resto, da de maior saída
VERSAO_LEITOR = "2"  # mudar força a releitura de todos os arquivos
VERSAO_CUSTO = "2"  # mudar a fórmula de custo() força o recálculo da base inteira


RE_FAMILIA = re.compile(r"^claude-(fable|mythos|opus|sonnet|haiku)-(\d{1,2})(?:-(\d{1,2}))?$")


def normalizar_modelo(m):
    return re.sub(r"(-\d{8})?(\[1m\])?$", "", m or "?")


def dia_local(ts):
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")


def limpo(valor):
    """Texto que a base aceita. Meio emoji (substituto solto) ou um número no lugar do texto não passam."""
    if not isinstance(valor, str):
        return None
    return valor.encode("utf-8", "replace").decode("utf-8")


def tokens(u):
    """(entrada, saida, cache_lido, cache_5m, cache_1h). O excedente sem TTL conta como 5m."""
    cc = u.get("cache_creation") or {}
    c5 = cc.get("ephemeral_5m_input_tokens") or 0
    c1 = cc.get("ephemeral_1h_input_tokens") or 0
    total = u.get("cache_creation_input_tokens") or 0
    c5 += max(0, total - c5 - c1)
    return (u.get("input_tokens") or 0, u.get("output_tokens") or 0,
            u.get("cache_read_input_tokens") or 0, c5, c1)


def custo(precos, modelo, dia, ent, sai, lido, c5, c1, buscas, velocidade, geo):
    if modelo == "<synthetic>":
        return 0.0
    return custo_com(precos, preco_do_dia(precos, modelo, dia)[0], ent, sai, lido, c5, c1, buscas, velocidade, geo)


def vigente(precos, modelo, dia):
    """A linha de preço do modelo em vigor no dia, ou None."""
    vigencias = [p for p in precos["modelos"].get(modelo, []) if p["desde"] <= dia]
    return max(vigencias, key=lambda x: x["desde"]) if vigencias else None


def preco_do_dia(precos, modelo, dia):
    """(linha de preço, modelo que emprestou o preço). O segundo é None quando o preço é do próprio modelo.

    Modelo novo sem preço na tabela usa, como estimativa, o do modelo anterior mais próximo da mesma família.
    Nunca o de um mais novo: um modelo antigo pode ter custado bem mais. Sem anterior, fica sem preço.
    """
    linha = vigente(precos, modelo, dia)
    alvo = RE_FAMILIA.match(modelo or "")
    if linha or not alvo:
        return linha, None
    versao = lambda r: (int(r.group(2)), int(r.group(3) or 0))
    anteriores = [(versao(r), m) for m in precos["modelos"] for r in [RE_FAMILIA.match(m)]
                  if r and r.group(1) == alvo.group(1) and versao(r) < versao(alvo)]
    for _, m in sorted(anteriores, reverse=True):
        linha = vigente(precos, m, dia)
        if linha:
            return linha, m
    return None, None


def custo_com(precos, p, ent, sai, lido, c5, c1, buscas, velocidade, geo):
    """Custo com a linha de preço já escolhida (vigente). None se não há linha."""
    if p is None:
        return None
    longo = p.get("longo")
    if longo and ent + lido + c5 + c1 > longo["acima_de"]:
        p = longo
    fator_ent, preco_sai = 1.0, p["output"]
    if velocidade == "fast" and p.get("fast"):
        fator_ent = p["fast"]["input"] / p["input"]
        preco_sai = p["fast"]["output"]
    usd = ((ent * p["input"] + c5 * p["cw5"] + c1 * p["cw1h"] + lido * p["read"]) * fator_ent
           + sai * preco_sai) / 1e6
    if geo == "us":
        usd *= precos["multiplicador_geo_us"]
    return usd + (buscas or 0) * precos["web_search_por_mil"] / 1000


def textos(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from textos(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from textos(v)


class Inferencia:
    """Opcional: atribui a sessão a um cliente pelos arquivos que ela tocou.

    config.json: "inferir_cliente": {"pastas": ["/trabalho/clientes"]}
    Cada subpasta de uma pasta listada é um cliente (nomes começados por _ ou . ficam fora).
    """

    def __init__(self, cfg, bloqueio=None):
        self.nomes, partes, self.raizes = {}, [], []
        self.bloqueio, self.finais = bloqueio, defaultdict(list)
        pastas = cfg.get("pastas") if isinstance(cfg, dict) else None
        for pasta in pastas if isinstance(pastas, list) else []:
            try:
                pasta = Path(str(pasta)).expanduser()
                self.raizes.append(pasta.as_posix().rstrip("/"))  # o esquecer usa mesmo com o disco desconectado
                if not pasta.is_dir():
                    continue
                for d in pasta.iterdir():
                    if d.is_dir() and not d.name.startswith(("_", ".")):
                        if not (bloqueio and bloqueio.pasta(d.as_posix())):  # cliente esquecido não é inferido
                            self.nomes.setdefault(d.name.lower(), d.name)
            except (RuntimeError, OSError):  # "~outro" sem esse usuário, pasta sem permissão
                continue
            # os dois últimos nomes bastam: o mesmo lugar aparece com raízes diferentes nos comandos
            final = "/".join(self.raizes[-1].split("/")[-2:])
            self.finais[final.lower()].append(self.raizes[-1])
            partes.append(re.escape(final))
        self.rx = re.compile(r"(?:%s)/([A-Za-z][\w\-]*)(?![\w\-.])" % "|".join(partes), re.I) if partes else None

    def achar(self, texto):
        if not self.rx:
            return []
        return [self.nomes[m[1].lower()] for m in self.rx.finditer(texto.replace("\\", "/"))
                if m[1].lower() in self.nomes and not self.esquecido(m[0][:-len(m[1]) - 1], m[1])]

    def esquecido(self, final, nome):
        """Outro cliente de mesmo nome, em outra raiz, não descobre o que foi esquecido: decide a pasta, não o nome."""
        return bool(self.bloqueio) and any(self.bloqueio.pasta(f"{raiz}/{n}") for raiz in self.finais[final.lower()]
                                           for n in {nome, self.nomes[nome.lower()]})

    def marca(self):
        return json.dumps([self.rx.pattern if self.rx else "", sorted(self.nomes)])


def tipo_do_agente(arquivo):
    try:
        return json.loads(arquivo.with_suffix(".meta.json").read_text("utf-8")).get("agentType")
    except (OSError, ValueError, AttributeError):
        return None


def raiz_do_repositorio(cwd):
    p = Path(cwd)
    if not p.is_dir():
        return None
    casa = Path.home()
    for d in (p, *p.parents):
        if d == casa or d == d.parent:  # um .git na pasta pessoal não faz dela um projeto
            return None
        if (d / ".git").exists():
            return d.as_posix()
    return None


RE_TEMPORARIO = re.compile(r"(?i)(/temp/claude(/|-)|^(/private)?/tmp/claude|^/var/folders/.*claude)")


def chave_pasta(cwd):
    """A pasta como o bloqueio a compara. No Windows, maiúscula e minúscula são a mesma pasta."""
    cwd = str(cwd).replace("\\", "/").rstrip("/")
    return cwd.casefold() if re.match(r"[A-Za-z]:", cwd) else cwd


class Bloqueios:
    """O que a pessoa mandou esquecer. A base guarda só o resumo criptográfico, nunca o nome ou o caminho.

    Pedidos: "arvore" (pasta e subpastas), "exata" (só a pasta), "sessao" e "par:<sessão>" (ela numa pasta).
    Derivados, refeitos pela coleta:
    - "tocada": sessão que passou pelo esquecido; fica sem título, contador nativo e toques;
    - "temp": sessão cujas pastas reais foram todas esquecidas; o que ela fez na pasta temporária vai junto;
    - "temp-dep:<pedido>": de qual pedido o "temp" veio;
    - "chamada:<pedido>": a chamada barrada, para a cópia dela em outra sessão não trazê-la de volta.
    """

    def __init__(self, sal, marcas=()):
        self.sal, self.marcas = sal, set(marcas)
        self.chaves = {m for t, m in self.marcas if t.startswith("chamada:")}
        self._pastas = {}

    def __bool__(self):
        return bool(self.marcas)

    def marca(self, tipo, valor):
        if tipo == "par":  # o resumo da sessão vai no tipo: o "voltar" acha os pares sem saber as pastas
            tipo = "par:" + self.marca("sessao", valor.partition("|")[0])[1]
        base = tipo.split(":")[0]
        return tipo, hashlib.sha256(f"{self.sal}|{base}|{valor}".encode("utf-8", "replace")).hexdigest()

    def pasta(self, cwd):
        if cwd not in self._pastas:
            partes = chave_pasta(cwd or "").split("/")
            alvos = [("exata", "/".join(partes))]
            alvos += [("arvore", "/".join(partes[:i])) for i in range(1, len(partes) + 1)]
            self._pastas[cwd] = [m[1] for m in (self.marca(*a) for a in alvos) if m in self.marcas] if cwd else []
        return self._pastas[cwd]

    def motivos(self, sessao, cwd):
        """Os pedidos que cobrem a chamada (o resumo de cada um). Tirar um não libera o que outro ainda cobre."""
        pedidos = [self.marca("sessao", sessao), self.marca("par", f"{sessao}|{chave_pasta(cwd or '')}")]
        if cwd and RE_TEMPORARIO.search(cwd):
            pedidos.append(self.marca("temp", sessao))
        return [m[1] for m in pedidos if m in self.marcas] + self.pasta(cwd)

    def motivo(self, sessao, cwd):
        return next(iter(self.motivos(sessao, cwd)), None)

    def esquecida(self, chave):
        return self.marca("chamada", chave)[1] in self.chaves

    def tocou(self, sessao, cwds):
        return (self.marca("sessao", sessao) in self.marcas or self.marca("tocada", sessao) in self.marcas
                or any(self.motivo(sessao, c) for c in cwds))

    def temporario(self, sessao, cwds):
        """Se todas as pastas reais da sessão foram esquecidas, a temporária dela também é.

        Devolve as linhas a gravar: a marca e, para o "voltar", os pedidos de que ela veio ("temp-dep:<pedido>").
        """
        reais = [c for c in cwds if c and not RE_TEMPORARIO.search(c)]
        marca = self.marca("temp", sessao)
        if reais:
            motivos = [self.motivo(sessao, c) for c in reais]
            if all(motivos):
                self.marcas.add(marca)
                return [marca] + [(f"temp-dep:{m}", marca[1]) for m in set(motivos)]
            self.marcas.discard(marca)
        return []


def bloqueios(db):
    return Bloqueios(meta(db, "instalacao_id"), db.execute("SELECT tipo, marca FROM bloqueios").fetchall())


def guardar_marcas(db, marcas):
    db.executemany("INSERT OR IGNORE INTO bloqueios VALUES(?,?)", list(marcas))


def aprender(db, bloqueio, lidas):
    """1.ª passada sobre o que mudou: o que um arquivo revela vale para todos, seja qual for a ordem de leitura."""
    locais, chamadas, vistas = defaultdict(set), [], set()
    for _, _, (novas, titulos, custos, toques, _, pastas) in lidas:
        for sessao, cwds in pastas.items():
            locais[sessao] |= cwds
        chamadas += novas.values()
        vistas.update(pastas, titulos, custos, toques, (c["sessao"] for c in novas.values()))
    for sessao in vistas:  # na base só há o que não foi esquecido: uma pasta real ali desfaz o "temp"
        cwds = locais[sessao] | {r[0] for r in db.execute("SELECT DISTINCT cwd FROM chamadas WHERE sessao=?", (sessao,))}
        temp = bloqueio.marca("temp", sessao)
        linhas = bloqueio.temporario(sessao, cwds)
        if linhas:
            guardar_marcas(db, linhas)
        elif temp not in bloqueio.marcas:
            db.execute("DELETE FROM bloqueios WHERE tipo=? AND marca=?", temp)
    tocadas = {s for s in vistas if bloqueio.tocou(s, locais.get(s, ()))}
    novas_marcas = set()
    for c in chamadas:
        # a cópia está na pasta da ramificada: só a original diz se a chamada é de uma pasta esquecida
        motivos = bloqueio.motivos(c["sessao"], "" if c["copiada"] else c["cwd"])
        # a chamada que a base ainda tem é de outra sessão (o fork copia a original): não é o esquecido
        if motivos and not db.execute("SELECT 1 FROM chamadas WHERE chave=?", (c["chave"],)).fetchone():
            novas_marcas |= {bloqueio.marca(f"chamada:{m}", c["chave"]) for m in motivos}
    bloqueio.chaves |= {m for _, m in novas_marcas}
    tocadas |= {c["copiada"] or c["sessao"] for c in chamadas if bloqueio.esquecida(c["chave"])}
    novas_marcas |= {bloqueio.marca("tocada", s) for s in tocadas}
    bloqueio.marcas |= novas_marcas
    guardar_marcas(db, novas_marcas)
    return tocadas


def ler_arquivo(arq, inferencia, de_subagente):
    chamadas, titulos, custos = {}, {}, {}
    toques = defaultdict(Counter)
    locais = defaultdict(set)  # pastas de cada sessão, inclusive de linhas sem consumo: é o que o bloqueio olha
    conferidas = {}
    ruins = respostas = sem_uso = 0
    agente_do_arquivo = tipo_do_agente(arq) if de_subagente else None

    def guardar(linha):
        antiga = chamadas.get(linha["chave"])
        if antiga is None:
            chamadas[linha["chave"]] = linha
            return
        primeira = min(antiga, linha, key=lambda x: x["ts"])
        maior = linha if linha["saida"] >= antiga["saida"] else antiga
        chamadas[linha["chave"]] = {**maior, **{k: primeira[k] for k in (*DA_PRIMEIRA, "copiada")}}

    with open(arq, encoding="utf-8", errors="replace") as f:
        for bruta in f:
            try:
                d = json.loads(bruta)
                tipo = d.get("type")
                sessao = limpo(d.get("sessionId"))
                if d.get("cwd"):
                    locais[sessao].add((limpo(d["cwd"]) or "").replace("\\", "/"))
                if tipo == "custom-title":
                    titulos[sessao] = (2, limpo(d.get("customTitle")))
                elif tipo == "ai-title" and titulos.get(sessao, (0,))[0] < 2:
                    titulos[sessao] = (1, limpo(d.get("aiTitle")))
                elif tipo == "cost-state":
                    if (d.get("totalCostUSD") or 0) >= (custos.get(sessao, {}).get("totalCostUSD") or -1):
                        custos[sessao] = d
                if tipo != "assistant":
                    continue
                msg = d.get("message") or {}
                for bloco in msg.get("content") or []:
                    if isinstance(bloco, dict) and bloco.get("type") == "tool_use":
                        entrada = bloco.get("input") or {}
                        # só caminho e comando: texto escrito em arquivo ou prompt não é "arquivo tocado"
                        for t in textos([entrada.get(k) for k in ("file_path", "path", "notebook_path", "command")]):
                            toques[sessao].update(inferencia.achar(t))
                u = msg.get("usage")
                respostas += 1
                if not u or not d.get("timestamp"):
                    sem_uso += 1
                    continue
                base = limpo(f'{msg.get("id") or d.get("uuid")}|{d.get("requestId") or ""}')
                iteracoes = u.get("iterations") or []
                topo = tokens(u)
                msgs = [tokens(it) for it in iteracoes if it.get("type") == "message"]
                soma = tuple(map(sum, zip(*msgs))) if msgs else topo
                # em algumas mensagens o topo vem zerado e o consumo só está nas iterações
                zerado = sum(soma[:3]) > sum(topo[:3])
                ent, sai, lido, c5, c1 = soma if zerado else topo
                # fica só a última linha de cada mensagem: as parciais do streaming não contam
                conferidas[base] = soma[:3] != topo[:3]
                # a sessão ramificada (fork) copia o histórico; a linha copiada diz de que sessão veio a chamada
                original = limpo(d.get("requestSessionId")) or sessao
                comum_linha = {
                    "ts": limpo(d["timestamp"]), "dia": dia_local(d["timestamp"]), "sessao": original,
                    "copiada": sessao if original != sessao else None,  # a sessão em que a cópia está
                    "cwd": (limpo(d.get("cwd")) or "").replace("\\", "/"),
                    "velocidade": limpo(u.get("speed")), "geo": limpo(u.get("inference_geo")),
                    "skill": limpo(d.get("attributionSkill")),
                    "agente": limpo(d.get("attributionAgent") or agente_do_arquivo),
                    "plugin": limpo(d.get("attributionPlugin")), "mcp": limpo(d.get("attributionMcpServer")),
                }
                guardar({**comum_linha, "chave": base, "modelo": normalizar_modelo(limpo(msg.get("model"))),
                         "origem": "subagente" if de_subagente or d.get("isSidechain") else "principal",
                         "entrada": ent, "saida": sai, "cache_lido": lido, "cache_5m": c5, "cache_1h": c1,
                         "buscas": (u.get("server_tool_use") or {}).get("web_search_requests") or 0})
                for i, it in enumerate(iteracoes):
                    if it.get("type") != "advisor_message":
                        continue
                    ent, sai, lido, c5, c1 = tokens(it)
                    guardar({**comum_linha, "chave": f"{base}|adv{i}", "modelo": normalizar_modelo(limpo(it.get("model"))),
                             "origem": "advisor", "entrada": ent, "saida": sai, "cache_lido": lido,
                             "cache_5m": c5, "cache_1h": c1, "buscas": 0})
            except Exception:  # qualquer linha estranha (aninhada demais, data fora da faixa) conta como ruim
                if bruta.endswith("\n"):  # sem \n = sessão aberta, fica para a próxima coleta
                    ruins += 1
    resumo = (ruins, sum(conferidas.values()), respostas, sem_uso)
    return chamadas, titulos, custos, toques, resumo, locais


@contextlib.contextmanager
def trava(dados, expira=900):
    """Impede duas coletas juntas. Entrega False se já há outra rodando."""
    caminho = Path(dados) / "coleta.lock"
    try:
        if time.time() - caminho.stat().st_mtime > expira:
            caminho.unlink()
    except OSError:
        pass
    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        yield False
        return
    try:
        os.close(fd)
        yield True
    finally:
        with contextlib.suppress(OSError):
            caminho.unlink()


def _colunas(db, tabela):
    return [c[1] for c in db.execute(f"PRAGMA table_info({tabela})")]


# Mudança de esquema entra aqui, nunca só no ESQUEMA: a posição na lista é o user_version da base.
# Cada passo confere antes de mudar, porque o ESQUEMA de uma base nova já pode trazer a coluna.
MIGRACOES = [
    lambda db: "alertas" in _colunas(db, "coletas") or db.execute("ALTER TABLE coletas ADD COLUMN alertas TEXT"),
    lambda db: [db.execute(f"CREATE INDEX IF NOT EXISTS chamadas_{c} ON chamadas({c})") for c in ("ts", "sessao")],
    lambda db: db.execute("CREATE TABLE IF NOT EXISTS bloqueios(tipo TEXT, marca TEXT, PRIMARY KEY(tipo, marca))"),
    # as colunas a mais fazem os INSERTs do coletor 1.2.0 falharem: uma janela ainda nele não traz de volta o que
    # foi esquecido. Em "arquivos" barra cada transcrição; em "coletas", o que ele grava depois delas (as pastas)
    lambda db: [db.execute(f"ALTER TABLE {t} ADD COLUMN leitor TEXT") for t in ("arquivos", "coletas")
                if "leitor" not in _colunas(db, t)],
]


def abrir_base(dados):
    for nome in ("consumo.db", "consumo.db-wal", "consumo.db-shm", "coleta.log"):  # antes do WAL copiar a permissão
        if (Path(dados) / nome).exists():
            comum.proteger(Path(dados) / nome)
    db = sqlite3.connect(Path(dados) / "consumo.db", timeout=30)
    db.execute("PRAGMA journal_mode=WAL")  # quem lê não espera quem está coletando

    def pendente():
        try:
            return db.execute("PRAGMA user_version").fetchone()[0] < len(MIGRACOES) or meta(db, "instalacao_id") is None
        except sqlite3.OperationalError:  # base nova, ainda sem as tabelas
            return True

    if pendente():  # só então pede a trava de escrita: quem só lê não espera uma coleta longa
        db.executescript(ESQUEMA)
        db.execute("BEGIN IMMEDIATE")  # dois processos abrindo a base ao mesmo tempo não migram duas vezes
        versao = db.execute("PRAGMA user_version").fetchone()[0]
        for numero, migrar in enumerate(MIGRACOES[versao:], versao + 1):
            migrar(db)
            db.execute(f"PRAGMA user_version={numero}")
        if meta(db, "instalacao_id") is None:  # sorteado, sem nada da máquina nem da pessoa; não sai da base
            meta(db, "instalacao_id", uuid.uuid4().hex)
        db.commit()
    return db


def meta(db, chave, valor=None):
    if valor is not None:
        db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (chave, valor))
        return valor
    r = db.execute("SELECT valor FROM meta WHERE chave=?", (chave,)).fetchone()
    return r[0] if r else None


def sql_upsert():
    # a cópia do fork tem o mesmo horário da original. No empate, a sessão só atualiza a linha que já é dela, e a
    # cópia só devolve à original a linha gravada em nome da ramificada. Fora disso, fica a primeira lida: cópia de
    # versão antiga do Claude Code não traz a origem, e não pode tomar a chamada da outra
    primeira = ("excluded.ts < chamadas.ts OR (excluded.ts = chamadas.ts AND chamadas.sessao IS "
                "CASE WHEN :copiada IS NULL THEN excluded.sessao ELSE :copiada END)")
    mudar = []
    for c in COLS[1:]:
        condicao = primeira if c in DA_PRIMEIRA else "excluded.saida >= chamadas.saida"
        mudar.append(f"{c}=CASE WHEN {condicao} THEN excluded.{c} ELSE chamadas.{c} END")
    return (f"INSERT INTO chamadas({','.join(COLS)}) VALUES({','.join(':' + c for c in COLS)}) "
            f"ON CONFLICT(chave) DO UPDATE SET {','.join(mudar)},custo=NULL")  # relida: custo de novo


def custo_seguro(precos, *args):
    """Tabela com defeito vira chamada sem preço, nunca coleta parada."""
    try:
        return custo(precos, *args)
    except (ArithmeticError, TypeError, KeyError, ValueError):
        return None


def registrar_lacuna(db, hoje, retencao):
    """Passou mais que a retenção sem coletar: o que rodou nesse intervalo pode ter sido apagado antes."""
    ultima = db.execute("SELECT MAX(ts) FROM coletas").fetchone()[0]
    if not ultima:
        return
    desde = dt.date.fromisoformat(ultima[:10])
    if (hoje - desde).days > retencao:
        lacunas = json.loads(meta(db, "lacunas") or "[]")
        lacunas.append([desde.isoformat(), (hoje - dt.timedelta(days=retencao)).isoformat()])
        meta(db, "lacunas", json.dumps(lacunas))


def principal(relativo):
    """Conversa principal = `<projeto>/<sessao>.jsonl`. É o que a limpeza do Claude Code apaga por idade;
    subagentes e workflows ficam em subpastas que ela não visita, então não provam nada."""
    return len(Path(relativo).parts) == 2


def estender_cobertura(db, projetos, mais_antiga):
    """Uma vez por base: se uma conversa principal com data M sobreviveu até a coleta, nenhuma mais nova que M
    foi apagada pela limpeza por idade; o dia de M pode ter perdido parte. A cobertura é o que vier primeiro
    entre isso e a retenção antes da 1.ª coleta. Bases antigas usam também as datas já registradas em
    `arquivos` e são recalculadas do zero (a versão anterior contava subagentes)."""
    if meta(db, "cobertura_v2"):
        return
    raiz = projetos.as_posix().rstrip("/") + "/"
    registradas = [m / 1e9 for c, m in db.execute("SELECT caminho, mtime FROM arquivos WHERE mtime IS NOT NULL")
                   if c.startswith(raiz) and principal(c[len(raiz):])]
    candidatas = [x for x in [mais_antiga, *registradas] if x]
    primeira = db.execute("SELECT MIN(ts) FROM coletas").fetchone()[0]
    inicio = dt.date.fromisoformat(primeira[:10]) if primeira else dt.date.today()
    cobertura = inicio - dt.timedelta(days=min(comum.retencao_dias(), 30))
    if candidatas:
        try:
            cobertura = min(cobertura, dt.date.fromtimestamp(min(candidatas)) + dt.timedelta(days=1))
        except (OverflowError, OSError, ValueError):
            pass
    meta(db, "cobertura_desde", cobertura.isoformat())
    meta(db, "cobertura_v2", "1")


def coletar(dados=None, projetos=None):
    dados = Path(dados or comum.pasta_dados())
    projetos = Path(projetos or comum.pasta_claude() / "projects")
    with trava(dados) as livre:
        if not livre:
            return None
        return _coletar(dados, projetos)


def _coletar(dados, projetos):
    precos = comum.precos(dados)
    db = abrir_base(dados)
    bloqueio = bloqueios(db)
    inferencia = Inferencia(comum.configuracao(dados).get("inferir_cliente"), bloqueio)
    if meta(db, "cobertura_desde") is None:
        # antes disso a limpeza do Claude Code já podia ter apagado transcrições. No máximo 30 dias para trás:
        # quem subiu a retenção há pouco não tem mais que o padrão
        meta(db, "cobertura_desde", (dt.date.today() - dt.timedelta(days=min(comum.retencao_dias(), 30))).isoformat())
    db.commit()
    registrar_lacuna(db, dt.date.today(), comum.retencao_dias())
    marca = hashlib.sha256((VERSAO_LEITOR + inferencia.marca()).encode()).hexdigest()
    if meta(db, "marca_leitor") != marca:
        db.execute("UPDATE arquivos SET mtime=NULL")
        meta(db, "marca_leitor", marca)

    antes = db.execute("SELECT COUNT(*) FROM chamadas").fetchone()[0]
    conhecidos = {r[0]: (r[1], r[2]) for r in db.execute("SELECT caminho, tamanho, mtime FROM arquivos")}
    arquivos, lidos, falhas, mais_nova, mais_antiga = 0, 0, 0, None, None
    sessoes_tocadas, cwds = set(), set()
    respostas_novas = sem_uso_novas = 0
    upsert = sql_upsert()
    if bloqueio:  # o que entra e sai na mesma coleta não pode ficar em página livre do arquivo
        db.execute("PRAGMA secure_delete=ON")
    def mudados():
        """(arquivo, stat, conteúdo lido) do que é novo ou mudou desde a última coleta."""
        nonlocal arquivos, falhas, mais_nova, mais_antiga
        for arq in sorted(projetos.rglob("*.jsonl")):
            try:
                st = arq.stat()
                arquivos += 1
                partes = arq.relative_to(projetos).parts
                if principal(arq.relative_to(projetos)):
                    mais_antiga = min(mais_antiga or st.st_mtime, st.st_mtime)
                caminho = arq.as_posix()
                marca = bloqueio.marca("arquivo", caminho)[1]
                igual = (st.st_size, st.st_mtime_ns)
                if conhecidos.get("#!" + marca) == igual:
                    continue  # transcrição do que foi esquecido: também não conta como atividade recente
                if igual in (conhecidos.get("#" + marca), conhecidos.get(caminho)):
                    mais_nova = max(mais_nova or 0, st.st_mtime)
                    continue
                conteudo = ler_arquivo(arq, inferencia, "subagents" in partes or "workflows" in partes)
            except Exception:  # arquivo ilegível fica de fora, sem parar as outras transcrições
                falhas += 1
                continue
            yield arq, st, conteudo

    atingidas = set()
    lidas = mudados()
    if bloqueio:
        lidas = [(a, st, c) for a, st, c in lidas]
        atingidas = aprender(db, bloqueio, lidas)

    for arq, st, (chamadas, titulos, custos, toques, resumo, pastas) in lidas:
        caminho = gravado = arq.as_posix()
        if bloqueio:  # o caminho traz o nome da pasta do projeto: havendo bloqueio, nenhum é gravado em claro
            tocadas = atingidas & (set(titulos) | set(custos) | set(toques) | set(pastas)
                                   | {c["sessao"] for c in chamadas.values()})
            gravado = ("#!" if tocadas else "#") + bloqueio.marca("arquivo", caminho)[1]
            chamadas = {k: c for k, c in chamadas.items()
                        if not (bloqueio.motivo(c["sessao"], c["cwd"]) or bloqueio.esquecida(c["chave"]))}
            titulos, custos, toques = ({s: v for s, v in x.items() if s not in tocadas}
                                       for x in (titulos, custos, toques))
        if not gravado.startswith("#!"):
            mais_nova = max(mais_nova or 0, st.st_mtime)
        db.execute("SAVEPOINT arquivo")
        try:
            lidos += 1
            respostas_novas += resumo[2]
            sem_uso_novas += resumo[3]
            db.executemany(upsert, chamadas.values())
            cwds.update(c["cwd"] for c in chamadas.values())
            for sessao, (peso, titulo) in titulos.items():
                if not titulo:
                    continue
                db.execute("INSERT OR IGNORE INTO sessoes VALUES(?,NULL,'{}')", (sessao,))
                db.execute("UPDATE sessoes SET titulo=? WHERE sessao=?", (titulo, sessao))
            for sessao, c in custos.items():
                antigo = db.execute("SELECT total_usd FROM custo_claude WHERE sessao=?", (sessao,)).fetchone()
                if not antigo or (c.get("totalCostUSD") or 0) >= antigo[0]:
                    db.execute("INSERT OR REPLACE INTO custo_claude VALUES(?,?,?,?)",
                               (sessao, c.get("totalCostUSD") or 0, int(bool(c.get("hasUnknownModelCost"))),
                                json.dumps(c.get("modelUsage") or {})))
            versoes = [caminho]
            if bloqueio:
                marca = gravado.lstrip("#!")
                versoes += ["#" + marca, "#!" + marca]
            onde = f"caminho IN ({','.join('?' * len(versoes))})"
            anterior = db.execute(f"SELECT toques FROM arquivos WHERE {onde}", versoes).fetchone()
            sessoes_tocadas.update(toques)
            sessoes_tocadas.update(json.loads(anterior[0]) if anterior and anterior[0] else {})
            if bloqueio:
                db.execute(f"DELETE FROM arquivos WHERE {onde}", versoes)
            db.execute("INSERT OR REPLACE INTO arquivos VALUES(?,?,?,?,?,?,?,?,?)",
                       (gravado, st.st_size, st.st_mtime_ns, json.dumps(toques), *resumo, VERSAO_LEITOR))
        except (sqlite3.Error, ValueError, TypeError, AttributeError, OverflowError):
            db.execute("ROLLBACK TO arquivo")  # fica de fora e é tentado de novo na próxima coleta
            falhas += 1
        db.execute("RELEASE arquivo")

    estender_cobertura(db, projetos, mais_antiga)

    # o título e o contador podem ter entrado por outro arquivo da mesma sessão, lido antes
    for sessao in atingidas:
        db.execute("DELETE FROM custo_claude WHERE sessao=?", (sessao,))
        db.execute("DELETE FROM sessoes WHERE sessao=?", (sessao,))
    sessoes_tocadas -= atingidas
    if atingidas:  # toques gravados antes, quando ainda não se sabia que a sessão passou pelo esquecido
        for caminho, bruto in db.execute("SELECT caminho, toques FROM arquivos").fetchall():
            toques = json.loads(bruto or "{}")
            if atingidas & set(toques):
                sobra = {s: v for s, v in toques.items() if s not in atingidas}
                db.execute("UPDATE arquivos SET toques=? WHERE caminho=?", (json.dumps(sobra), caminho))

    # contagem por sessão = soma dos arquivos; o maior valor já visto fica, mesmo que o arquivo suma
    if sessoes_tocadas:
        somas = defaultdict(Counter)
        for (bruto,) in db.execute("SELECT toques FROM arquivos"):
            for sessao, contagem in json.loads(bruto or "{}").items():
                if sessao in sessoes_tocadas:
                    somas[sessao].update(contagem)
        for sessao, soma in somas.items():
            db.execute("INSERT OR IGNORE INTO sessoes VALUES(?,NULL,'{}')", (sessao,))
            antigo = db.execute("SELECT clientes FROM sessoes WHERE sessao=?", (sessao,)).fetchone()[0]
            db.execute("UPDATE sessoes SET clientes=? WHERE sessao=?",
                       (json.dumps(Counter(json.loads(antigo or "{}")) | soma), sessao))

    # a raiz do repositório é guardada agora: a pasta pode ser apagada depois
    cwds.update(r[0] for r in db.execute("SELECT DISTINCT cwd FROM chamadas "
                                         "WHERE cwd NOT IN (SELECT cwd FROM pastas)"))
    for cwd in cwds:
        raiz = raiz_do_repositorio(cwd) if cwd else None
        if raiz:
            db.execute("INSERT OR REPLACE INTO pastas VALUES(?,?)", (cwd, raiz))
        else:
            db.execute("INSERT OR IGNORE INTO pastas VALUES(?,NULL)", (cwd,))

    # mudar a tabela de preços (ou a fórmula) recalcula a base inteira e corrige o histórico; sem mudança,
    # só o que está sem custo: chamadas novas, relidas (o upsert zera o custo) ou sem preço conhecido
    marca_precos = hashlib.sha256((VERSAO_CUSTO + json.dumps(precos, sort_keys=True, default=str)).encode()).hexdigest()
    filtro = "" if meta(db, "marca_precos") != marca_precos else " WHERE custo IS NULL"
    linhas = db.execute("SELECT chave, modelo, dia, entrada, saida, cache_lido, cache_5m, cache_1h, "
                        "buscas, velocidade, geo FROM chamadas" + filtro).fetchall()
    db.executemany("UPDATE chamadas SET custo=? WHERE chave=?", [(custo_seguro(precos, *l[1:]), l[0]) for l in linhas])
    meta(db, "marca_precos", marca_precos)

    total = db.execute("SELECT COUNT(*) FROM chamadas").fetchone()[0]
    sem_preco = db.execute("SELECT COUNT(*) FROM chamadas WHERE custo IS NULL").fetchone()[0]
    ruins, diverg = db.execute("SELECT COALESCE(SUM(ruins),0), COALESCE(SUM(divergencias),0) "
                              "FROM arquivos").fetchone()
    alertas = []
    if not arquivos:
        alertas.append({"c": "sem_transcricao", "pasta": projetos.as_posix()})
    if falhas:
        alertas.append({"c": "arquivo_ilegivel", "n": falhas})
    if respostas_novas and sem_uso_novas / respostas_novas > 0.01:
        alertas.append({"c": "sem_uso", "n": sem_uso_novas, "total": respostas_novas})
    ultima = db.execute("SELECT MAX(ts) FROM chamadas").fetchone()[0]
    if mais_nova and (not ultima or mais_nova - dt.datetime.fromisoformat(
            ultima.replace("Z", "+00:00")).timestamp() > 86400):
        alertas.append({"c": "coletor_atrasado"})
    agora = dt.datetime.now().isoformat(timespec="seconds")
    db.execute("INSERT INTO coletas VALUES(?,?,?,?,?,?,?,?,?)",
               (agora, arquivos, total, total - antes, ruins, diverg, sem_preco,
                json.dumps(alertas, ensure_ascii=False), VERSAO_LEITOR))
    db.commit()
    db.close()
    resumo = (f"{agora} arquivos={arquivos} lidos={lidos} chamadas={total} novas={total - antes} "
              f"linhas_ruins={ruins} divergencias={diverg} sem_preco={sem_preco} alertas={len(alertas)}")
    with open(dados / "coleta.log", "a", encoding="utf-8") as f:
        f.write(resumo + "\n")
    return resumo
