"""Modo demonstração: transcrições inventadas passam pelo mesmo coletor do uso real."""
import datetime as dt
import json
import os
import random
import shutil
import tempfile
from pathlib import Path

from . import coletar, comum, painel

PROJETOS = [("loja-virtual", ["", "api", "web"]), ("app-entregas", ["mobile", "backend"]),
            ("tcc-irrigacao", [""]), ("blog-pessoal", [""])]
TITULOS = ["Corrigir cálculo de frete", "Tela de cadastro de produtos", "Testes da API de pedidos",
           "Revisar capítulo de resultados", "Migração do banco", "Publicar artigo novo",
           "Notificações no celular", "Leitura dos sensores"]
MODELOS = [("claude-opus-5-6", 5), ("claude-sonnet-5-6", 4), ("claude-haiku-5-5", 2), ("claude-fable-5-2", 1)]


def uso(sorte, escala=1.0):
    n = lambda a, b: int(sorte.randint(a, b) * escala)
    escrito = n(500, 6000)
    return {"input_tokens": n(2, 900), "output_tokens": n(100, 2500), "cache_read_input_tokens": n(8000, 90000),
            "cache_creation_input_tokens": escrito,
            "cache_creation": {"ephemeral_5m_input_tokens": escrito, "ephemeral_1h_input_tokens": 0}}


# horário de trabalho com pico de manhã e à tarde, alguma noite e pouco fim de semana (a grade dia × hora)
HORAS = [0.2] * 7 + [1, 3, 6, 7, 6, 3, 2, 5, 6, 6, 5, 3, 2, 2, 1.5, 1, 0.5]


def momento(sorte, agora, dias):
    local = agora.astimezone()
    while True:
        dia = local - dt.timedelta(days=1 + sorte.randrange(dias - 1))
        if dia.weekday() >= 5 and sorte.random() < 0.75:
            continue
        hora = sorte.choices(range(24), weights=HORAS)[0]
        return dia.replace(hour=hora, minute=sorte.randrange(60)).astimezone(dt.timezone.utc)


def escrever(pasta, dias=45, semente=7):
    sorte = random.Random(semente)
    agora = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)  # nenhuma chamada no futuro
    precos = comum.ler_json(comum.SCRIPTS / "precos.json", None)
    contador = 0
    for s in range(dias * 2):
        quando = momento(sorte, agora, dias)
        nome, subs = sorte.choices(PROJETOS, weights=[5, 3, 2, 1])[0]
        sessao = f"{s:04d}demo-0000-4000-8000-{sorte.randrange(10 ** 12):012d}"
        cwd = "/demo/" + "/".join(x for x in (nome, sorte.choice(subs)) if x)
        modelo = sorte.choices([m for m, _ in MODELOS], weights=[p for _, p in MODELOS])[0]
        linhas = [{"type": "ai-title", "sessionId": sessao, "aiTitle": sorte.choice(TITULOS)}]
        gasto = {}

        def somar(m, u):
            usd = coletar.custo(precos, m, "2099-01-01", *coletar.tokens(u), 0, None, None)
            gasto[m] = gasto.get(m, 0) + usd

        for i in range(sorte.randint(15, 140)):
            contador += 1
            u = uso(sorte, 2.5)
            somar(modelo, u)
            if sorte.random() < 0.04:
                a = uso(sorte, 1.5)
                somar("claude-fable-5-2", a)
                u["iterations"] = [{"type": "advisor_message", "model": "claude-fable-5-2", **a}]
            linha = {"type": "assistant", "sessionId": sessao, "cwd": cwd if i else f"/demo/{nome}", "requestId": f"req_demo{contador}",
                     "timestamp": (quando + dt.timedelta(minutes=i)).isoformat().replace("+00:00", "Z"),
                     "message": {"id": f"msg_demo{contador}", "model": modelo, "usage": u, "content": []}}
            if sorte.random() < 0.2:
                linha["isSidechain"] = True
                linha["attributionAgent"] = sorte.choice(["Explore", "revisor", "testador"])
            if sorte.random() < 0.15:
                linha["attributionSkill"] = sorte.choice(["code-review", "dataviz", "tdd"])
            linhas.append(linha)
        linhas.append({"type": "cost-state", "sessionId": sessao, "totalCostUSD": sum(gasto.values()) * 1.04,
                       "modelUsage": {m: {"costUSD": v * 1.04} for m, v in gasto.items()}})
        destino = pasta / nome / f"{sessao}.jsonl"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in linhas), "utf-8")
        # o arquivo tem a data da última chamada, como uma transcrição real (senão o alerta de coletor atrasado dispara)
        fim = (quando + dt.timedelta(minutes=i)).timestamp()
        os.utime(destino, (fim, fim))


DIAS = 100


def lacuna(hoje):
    """Até cinco dias em volta de 60 dias atrás, sem passar de um mês para o outro.

    Uma lacuna em dois meses marcaria os dois, e em alguns dias do ano não sobraria nenhum mês completo.
    """
    centro = hoje - dt.timedelta(days=60)
    de, ate = centro - dt.timedelta(days=2), centro + dt.timedelta(days=2)
    if de.month != centro.month:
        de = centro.replace(day=1)
    if ate.month != centro.month:
        ate = ate.replace(day=1) - dt.timedelta(days=1)
    return [de.isoformat(), ate.isoformat()]


def gerar(saida=None):
    dados_reais = comum.pasta_dados()
    saida = Path(saida or dados_reais / "painel-demo.html")
    tmp = Path(tempfile.mkdtemp(prefix="odometria-demo-"))
    try:
        (tmp / "dados").mkdir()
        (tmp / "dados" / "config.json").write_text(
            json.dumps({"plano": {"nome": "Max 5x", "mensalidade_usd": 100}}), "utf-8")
        # cotações fixas: a demonstração nunca usa a rede
        simulada = {m: {"valor": v, "data": dt.date.today().isoformat(), "fonte": "simulada"}
                    for m, v in (("BRL", 5.5), ("MXN", 19.5), ("ARS", 1600.0), ("CLP", 1000.0), ("COP", 3500.0))}
        (tmp / "dados" / "cotacoes.json").write_text(json.dumps({"moedas": simulada}), "utf-8")
        escrever(tmp / "projetos", dias=DIAS)
        coletar.coletar(tmp / "dados", tmp / "projetos")
        db = coletar.abrir_base(tmp / "dados")
        # 100 dias cobrem ao menos 4 meses, e a aba Diagnóstico mostra os quatro estados: o 1.º mês começa antes
        # da cobertura (pode faltar), uma lacuna cai uns 60 dias atrás, há um mês completo e o atual segue em curso
        inicio = dt.date.fromisoformat(db.execute("SELECT MIN(dia) FROM chamadas").fetchone()[0])
        hoje = dt.date.today()
        coletar.meta(db, "cobertura_desde", (inicio + dt.timedelta(days=3)).isoformat())
        coletar.meta(db, "lacunas", json.dumps([lacuna(hoje)]))
        db.commit()
        db.close()
        return painel.gerar(tmp / "dados", saida, demo=True, arquivo_tema=dados_reais / "tema.css")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
