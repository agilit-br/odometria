"""Exporta a base, uma linha por chamada, para usar em outra ferramenta (CSV ou JSON)."""
import csv
import datetime as dt
import io
import json
from pathlib import Path

from . import coletar, comum, painel

ESPECIAIS = {"@sem": "(sem pasta)", "@casa": "(pasta pessoal)", "@temporario": "(temporário)"}
COLUNAS = ("data momento sessao titulo projeto pasta caminho modelo origem skill agente plugin mcp chamadas "
           "tokens_entrada tokens_saida tokens_cache_lido tokens_cache_escrito tokens_cache_5m tokens_cache_1h "
           "buscas_web velocidade geo custo_usd").split()
SAEM_AO_OCULTAR = ("titulo", "caminho", "plugin", "mcp")
VIRAM_CODIGO = ("sessao", "projeto", "pasta", "skill", "agente")


def linhas(dados, desde=None, ate=None):
    db = coletar.abrir_base(dados)
    try:
        sessoes, projeto = painel.agrupador(db, comum.configuracao(dados))
        for (ts, dia, sessao, cwd, modelo, origem, ent, sai, lido, c5, c1, buscas, velocidade, geo,
             skill, agente, plugin, mcp, usd) in db.execute(
                "SELECT ts, dia, sessao, cwd, modelo, origem, entrada, saida, cache_lido, cache_5m, cache_1h, "
                "buscas, velocidade, geo, skill, agente, plugin, mcp, custo FROM chamadas "
                "WHERE modelo <> '<synthetic>' AND dia >= ? AND dia <= ? ORDER BY ts, chave",
                (str(desde or "0000-00-00"), str(ate or "9999-99-99"))):
            area, sub, _ = projeto(sessao, cwd)
            yield dict(zip(COLUNAS, (
                dia, ts, sessao or "", sessoes.get(sessao, (None, {}))[0] or "", ESPECIAIS.get(area, area), sub,
                cwd, modelo, origem, skill or "", agente or "", plugin or "", mcp or "", 1,
                ent, sai, lido, c5 + c1, c5, c1, buscas, velocidade or "", geo or "",
                None if usd is None else round(usd, 8))))
    finally:
        db.close()


def ocultar_nomes(registros):
    """Troca nomes por códigos que valem dentro do arquivo. Datas e volumes continuam: não é anonimato."""
    codigos = {c: {} for c in VIRAM_CODIGO}
    for r in registros:
        for campo in VIRAM_CODIGO:
            valor = r[campo]
            if valor and valor not in ESPECIAIS.values():
                mapa = codigos[campo]
                r[campo] = mapa.setdefault(valor, f"{campo}-{len(mapa) + 1:02d}")
        yield {k: v for k, v in r.items() if k not in SAEM_AO_OCULTAR}


def sem_formula(valor):
    """Texto começado por = + - @ viraria fórmula na planilha."""
    if isinstance(valor, str) and valor.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + valor
    return valor


def decimal(valor, planilha):
    if planilha and isinstance(valor, float):
        return format(valor, ".8f").rstrip("0").rstrip(".").replace(".", ",") or "0"
    return valor


def gerar(dados=None, formato="csv", desde=None, ate=None, ocultar=False, saida=None, planilha=False):
    """planilha: separador ";", vírgula decimal e BOM, como o Excel em português espera."""
    dados = Path(dados or comum.pasta_dados())
    if saida:
        saida = Path(saida).expanduser()
    else:
        periodo = f"{desde or 'inicio'}_a_{ate or dt.date.today().isoformat()}"
        base = f"export-{periodo}{'-oculto' if ocultar else ''}"
        saida, n = dados / f"{base}.{formato}", 2
        while saida.exists():  # outra exportação com o mesmo período fica intacta
            saida, n = dados / f"{base}-{n}.{formato}", n + 1
    registros = linhas(dados, desde, ate)
    colunas = COLUNAS
    if ocultar:
        registros = ocultar_nomes(registros)
        colunas = [c for c in COLUNAS if c not in SAEM_AO_OCULTAR]
    registros = list(registros)
    if formato == "json":
        texto = json.dumps(registros, ensure_ascii=False, indent=1) + "\n"
    else:
        buffer = io.StringIO()
        escritor = csv.DictWriter(buffer, colunas, lineterminator="\n", delimiter=";" if planilha else ",")
        escritor.writeheader()
        escritor.writerows({k: decimal(sem_formula(v), planilha) for k, v in r.items()} for r in registros)
        texto = ("\ufeff" if planilha else "") + buffer.getvalue()
    comum.gravar_atomico(saida, texto)
    return saida, len(registros)
