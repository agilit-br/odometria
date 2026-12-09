"""Cotação do dólar para ver o painel em reais ou em pesos.

A única conexão do plugin. Busca no máximo uma vez por dia (e tenta de novo depois de 6 h, se falhou), não envia
nada da pessoa e nunca derruba a coleta. Desliga com "cotacao": false no config.json ou com ODOMETRIA_SEM_REDE
definida (qualquer valor que não seja vazio nem "0").
"""
import datetime as dt
import json
import math
import os
import urllib.request
from pathlib import Path

from . import comum

ARQUIVO = "cotacoes.json"
PESOS = ("MXN", "ARS", "CLP", "COP")
PTAX = ("https://olinda.bcb.gov.br/olinda/servico/PTAX/versao/v1/odata/"
        "CotacaoMoedaPeriodo(moeda=@m,dataInicial=@i,dataFinalCotacao=@f)"
        "?@m='USD'&@i='{i}'&@f='{f}'&$format=json&$select=cotacaoVenda,dataHoraCotacao,tipoBoletim")
ERAPI = "https://open.er-api.com/v6/latest/USD"
NOVA_TENTATIVA = dt.timedelta(hours=6)


def situacao(cfg):
    """ligada, desligada ou nao_perguntada. Instalação nova (sem plano e sem a chave) não busca nada antes de a
    pessoa responder no /odometria:painel; quem já tinha plano gravado antes da pergunta continua buscando."""
    if "cotacao" in cfg:  # só true liga: qualquer outro valor ("false", 0, "off") desliga
        return "ligada" if cfg["cotacao"] is True else "desligada"
    # mesma checagem do config: plano estranho não conta como resposta e não liga a rede
    return "ligada" if comum.plano_valido(cfg.get("plano")) else "nao_perguntada"


def desligada(cfg):
    # a variável desliga com qualquer valor ("1", "true", "yes"), menos vazio e "0"
    sem_rede = os.environ.get("ODOMETRIA_SEM_REDE", "").strip() not in ("", "0")
    return sem_rede or situacao(cfg) != "ligada"


def ler(dados):
    try:
        atual = comum.ler_json(Path(dados) / ARQUIVO, {})
    except (ValueError, OSError):
        return {}
    return atual if isinstance(atual, dict) else {}


def _valida(moeda, info):
    return (isinstance(info, dict) and isinstance(info.get("valor"), (int, float))
            and math.isfinite(info["valor"]) and info["valor"] > 0
            and isinstance(info.get("data"), str) and isinstance(info.get("fonte"), str))


def para_painel(dados):
    """Só o que a página precisa, já conferido: {moeda: {valor, data, fonte}}."""
    moedas = ler(dados).get("moedas")
    return {m: i for m, i in (moedas if isinstance(moedas, dict) else {}).items()
            if m in ("BRL",) + PESOS and _valida(m, i)}


def _baixar(url):
    pedido = urllib.request.Request(url, headers={"User-Agent": "odometria", "Accept": "application/json"})
    with urllib.request.urlopen(pedido, timeout=5) as r:
        return json.loads(r.read(1_000_000).decode("utf-8"))


def ptax(hoje):
    """PTAX de venda do último boletim de fechamento (hoje, se já saiu; senão o dia útil anterior)."""
    url = PTAX.format(i=(hoje - dt.timedelta(days=10)).strftime("%m-%d-%Y"), f=hoje.strftime("%m-%d-%Y"))
    fechamentos = [v for v in _baixar(url)["value"] if v.get("tipoBoletim") == "Fechamento"]
    ultimo = max(fechamentos, key=lambda v: v["dataHoraCotacao"])
    return {"BRL": {"valor": float(ultimo["cotacaoVenda"]), "data": ultimo["dataHoraCotacao"][:10], "fonte": "ptax"}}


def erapi():
    d = _baixar(ERAPI)
    data = dt.datetime.fromtimestamp(int(d["time_last_update_unix"]), dt.timezone.utc).date().isoformat()
    return {m: {"valor": float(d["rates"][m]), "data": data, "fonte": "erapi"} for m in PESOS if m in d["rates"]}


def buscar(dados, cfg, agora=None):
    """Atualiza o cotacoes.json se for a hora. Devolve as fontes que falharam (lista vazia = tudo certo)."""
    if desligada(cfg):
        return []
    agora = agora or dt.datetime.now()
    atual = ler(dados)
    if atual.get("buscado_em") == agora.date().isoformat():
        return []
    try:
        # tentativa no futuro (relógio que adiantou e voltou) conta como nenhuma: senão a busca trava até a data
        if dt.timedelta(0) <= agora - dt.datetime.fromisoformat(atual.get("tentado_em", "")) < NOVA_TENTATIVA:
            return []
    except (TypeError, ValueError):
        pass
    anteriores = atual.get("moedas")
    moedas = {m: i for m, i in (anteriores if isinstance(anteriores, dict) else {}).items() if _valida(m, i)}
    falhas = []
    for nome, fonte in (("ptax", lambda: ptax(agora.date())), ("erapi", erapi)):
        try:
            novas = {m: i for m, i in fonte().items() if _valida(m, i)}
            if not novas:
                raise ValueError("resposta sem cotação")
            moedas.update(novas)
        except Exception:  # rede fora, formato mudou, serviço fora do ar: fica a cotação anterior
            falhas.append(nome)
    registro = {"moedas": moedas, "tentado_em": agora.isoformat(timespec="seconds")}
    registro["buscado_em"] = agora.date().isoformat() if not falhas else atual.get("buscado_em")
    comum.gravar_atomico(Path(dados) / ARQUIVO, json.dumps(registro, ensure_ascii=False, indent=1) + "\n")
    return falhas
