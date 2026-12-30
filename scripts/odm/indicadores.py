"""Números da aba Indicadores: ritmo do mês, economia do cache, troca de modelo e horário de uso.

Cada número sai daqui pronto, por mês. A página só soma os meses do período escolhido e formata.
"""
import calendar
import datetime as dt
import re
from collections import Counter, defaultdict

from . import coletar

FAMILIAS_DESTINO = ("fable", "opus", "sonnet", "haiku")
RE_VERSAO = re.compile(r"^claude-(fable|opus|sonnet|haiku)-(\d+)(?:-(\d+))?$")
# subagente e advisor: modelo escolhido pela ferramenta, não pela pessoa na sessão
GRUPO = {"principal": "principal"}


def destinos(precos):
    """O modelo mais novo de cada família na tabela de preços: os destinos da simulação de troca."""
    melhor = {}
    for modelo in precos["modelos"]:
        r = RE_VERSAO.match(modelo)
        if r:
            versao = (int(r.group(2)), int(r.group(3) or 0))
            if r.group(1) not in melhor or versao > melhor[r.group(1)][0]:
                melhor[r.group(1)] = (versao, modelo)
    return [melhor[f][1] for f in FAMILIAS_DESTINO if f in melhor]


def momento(ts, _memoria={}):
    """(dia da semana com 0 = segunda, hora, instante em segundos) no fuso desta máquina, com precisão de minuto.

    None quando o ts não converte: data fora do que o sistema aceita (ano 0001), texto torto ou ausente.
    """
    if not isinstance(ts, str):
        return None
    chave = ts[:16]
    if chave not in _memoria:
        try:
            d = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(second=0, microsecond=0).astimezone()
            _memoria[chave] = (d.weekday(), d.hour, d.timestamp())
        except (ValueError, OverflowError, OSError, TypeError):
            _memoria[chave] = None
        if len(_memoria) > 200_000:
            _memoria.clear()
    return _memoria[chave]


def fuso():
    """Deslocamento do fuso desta máquina, como UTC-03:00."""
    s = dt.datetime.now().astimezone().strftime("%z") or "+0000"
    return f"UTC{s[0]}{s[1:3]}:{s[3:5]}"


class Acumulador:
    def __init__(self, precos):
        self.precos = precos
        self.destinos = destinos(precos)
        self.cache = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # mes -> [sem cache, real, leitura poupou, escrita a mais]
        self.troca = defaultdict(lambda: [0.0, 0.0, 0, 0])  # (mes, grupo, origem, destino) -> [real, destino, n, fora]
        self.horas = defaultdict(lambda: [0.0, 0])  # (mes, dia da semana, hora) -> [usd, n]
        self.sem_preco = Counter()  # mes -> chamadas sem preço (fora do cache e da troca)
        self.estimados = defaultdict(set)  # modelo -> modelos que emprestaram o preço
        self._vigente = {}
        self._do_dia = {}

    def preco_do_dia(self, modelo, dia):
        chave = (modelo, dia)
        if chave not in self._do_dia:
            self._do_dia[chave] = coletar.preco_do_dia(self.precos, modelo, dia)
        return self._do_dia[chave]

    def vigente(self, modelo, dia):
        chave = (modelo, dia)
        if chave not in self._vigente:
            self._vigente[chave] = coletar.vigente(self.precos, modelo, dia)
        return self._vigente[chave]

    def somar(self, dia, modelo, origem, ent, sai, lido, c5, c1, buscas, velocidade, geo, usd, quando):
        mes = dia[:7]
        if quando:
            h = self.horas[(mes, quando[0], quando[1])]
            h[0] += usd or 0
            h[1] += 1
        if usd is None:
            self.sem_preco[mes] += 1
            return

        linha, emprestou = self.preco_do_dia(modelo, dia)
        if emprestou:
            self.estimados[modelo].add(emprestou)

        def preco(p, e, l, w5, w1):
            return coletar.custo_com(self.precos, p, e, sai, l, w5, w1, buscas, velocidade, geo)

        real = preco(linha, ent, lido, c5, c1)
        if real is None:  # preço gravado de uma tabela que não está mais aqui
            self.sem_preco[mes] += 1
            return
        # a soma da entrada é a mesma nas três contas, então a faixa de contexto longo também é
        so_escrita = preco(linha, ent + lido, 0, c5, c1)  # cache lido cobrado como entrada normal
        sem = preco(linha, ent + lido + c5 + c1, 0, 0, 0)  # nada de cache
        c = self.cache[mes]
        c[0] += sem
        c[1] += real
        c[2] += so_escrita - real
        c[3] += so_escrita - sem
        grupo = GRUPO.get(origem, "sub")
        for destino in self.destinos:
            # o destino só entra com preço próprio no dia: simular sobre uma estimativa somaria dois palpites
            v = preco(self.vigente(destino, dia), ent, lido, c5, c1)
            t = self.troca[(mes, grupo, modelo, destino)]
            if v is None:
                t[3] += 1
            else:
                t[0] += real
                t[1] += v
                t[2] += 1

    def resultado(self):
        r4 = lambda xs: [round(x, 4) if isinstance(x, float) else x for x in xs]
        return {
            "destinos": self.destinos,
            "cache": {m: r4(v) for m, v in sorted(self.cache.items())},
            "troca": [list(k) + r4(v) for k, v in sorted(self.troca.items())],
            "horas": {m: [[d, h] + r4(v) for (mm, d, h), v in sorted(self.horas.items()) if mm == m]
                      for m in sorted({k[0] for k in self.horas})},
            "sem_preco": dict(sorted(self.sem_preco.items())),
            "fuso": fuso(),
        }


def ritmo(por_dia, hoje, estados, mensalidade):
    """Projeção do mês em curso: acumulado (com hoje) + média dos 7 dias completos até ontem × dias que faltam.

    Dia sem uso conta zero na média. Se a base começa dentro da janela, a média usa só os dias desde o
    primeiro dia com uso. A comparação usa o mês anterior inteiro (custo ÷ dias do calendário) e só aparece
    se esse mês estiver completo e tiver custo.
    """
    mes = hoje.isoformat()[:7]
    r = {"mes": mes, "calculado": hoje.isoformat(),
         "acumulado": round(sum(v for d, v in por_dia.items() if d[:7] == mes), 4)}
    primeiro = min(por_dia) if por_dia else None
    janela = [(hoje - dt.timedelta(days=k)).isoformat() for k in range(1, 8)]
    validos = [d for d in janela if primeiro and d >= primeiro]
    if not validos:
        return r
    media = sum(por_dia.get(d, 0) for d in validos) / len(validos)
    restantes = calendar.monthrange(hoje.year, hoje.month)[1] - hoje.day
    projecao = r["acumulado"] + media * restantes
    r.update(media=round(media, 4), dias_media=len(validos), restantes=restantes, projecao=round(projecao, 4))
    if mensalidade:
        r["vezes"] = round(projecao / mensalidade, 2)
    fim_anterior = hoje.replace(day=1) - dt.timedelta(days=1)
    anterior = fim_anterior.isoformat()[:7]
    if (estados.get(anterior) or {}).get("estado") == "completo":
        total = sum(v for d, v in por_dia.items() if d[:7] == anterior)
        if total > 0:
            media_anterior = total / fim_anterior.day
            r.update(mes_anterior=anterior, media_anterior=round(media_anterior, 4),
                     variacao=round(media / media_anterior - 1, 4))
    return r
