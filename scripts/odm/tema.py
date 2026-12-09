"""Cores padrão e validação do tema do usuário (~/.odometria/tema.css).

O arquivo do usuário nunca entra na página como está: as declarações são lidas, conferidas e reescritas.
"""
import re
from itertools import combinations
from pathlib import Path

from . import comum

SERIES = ("opus", "sonnet", "fable", "haiku", "outros")
CORES = ("fundo", "cartao", "texto", "fraco", "linha", "barra", *SERIES, "aviso")
PADRAO = {
    "claro": dict(fundo="#fcfcfb", cartao="#ffffff", texto="#1c1c1a", fraco="#5f5f5a", linha="#e4e4df",
                  barra="#7a7d77", opus="#2e7db8", sonnet="#1f9e7a", fable="#a87a15", haiku="#8a5cc4",
                  outros="#c0504a", aviso="#c2650a", fonte='system-ui, "Segoe UI", sans-serif'),
    "escuro": dict(fundo="#1a1a19", cartao="#222221", texto="#ecece8", fraco="#a9a9a2", linha="#383835",
                   barra="#8f928c", opus="#3a86c4", sonnet="#25a886", fable="#c08a1e", haiku="#9e6dd6",
                   outros="#cc5f52", aviso="#d97706", fonte='system-ui, "Segoe UI", sans-serif'),
}
SELETORES = {":root": "claro", ':root[data-theme="dark"]': "escuro"}
RE_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
# um nome por vez, sem quantificadores aninhados: entrada hostil não trava a CPU
RE_NOME_FONTE = re.compile(r""""[A-Za-z0-9 \-]{1,60}"|'[A-Za-z0-9 \-]{1,60}'|[A-Za-z\-][A-Za-z0-9\-]*(?: [A-Za-z0-9\-]+)*""")


def fonte_valida(valor):
    partes = valor.split(",")
    return len(valor) <= 200 and len(partes) <= 10 and all(RE_NOME_FONTE.fullmatch(p.strip()) for p in partes)
CVD = {
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
}


def _linear(cor):
    canais = [int(cor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in canais]


def contraste(a, b):
    la, lb = (sum(p * c for p, c in zip((0.2126, 0.7152, 0.0722), _linear(x))) for x in (a, b))
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _oklab(rgb):
    r, g, b = rgb
    l, m, s = (max(0.0, x) ** (1 / 3) for x in (
        0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b,
        0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b,
        0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b))
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def distancia(a, b, visao=None):
    labs = []
    for cor in (a, b):
        rgb = _linear(cor)
        if visao:
            rgb = [min(1.0, max(0.0, sum(k * c for k, c in zip(linha, rgb)))) for linha in CVD[visao]]
        labs.append(_oklab(rgb))
    return 100 * sum((x - y) ** 2 for x, y in zip(*labs)) ** 0.5


def ler(texto):
    """Devolve ({"claro": {...}, "escuro": {...}}, erros). Aceita só os dois blocos e as variáveis conhecidas."""
    modos, erros = {"claro": {}, "escuro": {}}, []
    limpo = re.sub(r"/\*.*?\*/", "", texto, flags=re.S)

    def bloco(m):
        seletor = re.sub(r"\s+", "", m.group(1)).replace("'", '"')
        modo = SELETORES.get(seletor)
        if not modo:
            erros.append(f"seletor não aceito: {m.group(1).strip()[:60]}")
            return ""
        for decl in filter(None, (d.strip() for d in m.group(2).split(";"))):
            nome, _, valor = decl.partition(":")
            nome, valor = nome.strip().removeprefix("--"), valor.strip()
            if nome in CORES and RE_HEX.match(valor):
                modos[modo][nome] = valor.lower()
            elif nome == "fonte" and fonte_valida(valor):
                modos[modo][nome] = valor
            elif nome in CORES:
                erros.append(f"--{nome}: use cor no formato #rrggbb")
            else:
                erros.append(f"declaração não aceita: {decl[:60]}")
        return ""

    sobra = re.sub(r"([^{}]+)\{([^{}]*)\}", bloco, limpo).strip()
    if sobra:
        erros.append(f"texto fora dos blocos: {sobra[:60]}")
    if "fonte" in modos["claro"]:
        modos["escuro"].setdefault("fonte", modos["claro"]["fonte"])
    if not erros and not (modos["claro"] or modos["escuro"]):
        erros.append("o tema não define nada")
    return modos, erros


def legibilidade(cores, nome_modo):
    erros = []
    for tinta in ("texto", "fraco"):
        for fundo in ("fundo", "cartao"):
            c = contraste(cores[tinta], cores[fundo])
            if c < 4.5:
                erros.append(f"{nome_modo}: --{tinta} sobre --{fundo} tem contraste {c:.1f} (mínimo 4,5)")
    for serie in (*SERIES, "barra", "aviso"):
        c = contraste(cores[serie], cores["cartao"])
        if c < 3:
            erros.append(f"{nome_modo}: --{serie} sobre --cartao tem contraste {c:.1f} (mínimo 3)")
    vizinhas = list(zip(SERIES, SERIES[1:]))  # na pilha do gráfico
    for a, b in combinations(SERIES, 2):
        d, minimo = distancia(cores[a], cores[b]), 15 if (a, b) in vizinhas else 10
        if d < minimo:
            erros.append(f"{nome_modo}: --{a} e --{b} são parecidas demais ({d:.0f}, mínimo {minimo})")
    for a, b in vizinhas:
        d = min(distancia(cores[a], cores[b], v) for v in CVD)
        if d < 6:
            erros.append(f"{nome_modo}: --{a} e --{b} se confundem para daltônicos ({d:.0f}, mínimo 6)")
    return erros


def carregar(caminho):
    """Cores finais e motivos de recusa. Sem arquivo ou com tema recusado, valem as cores padrão."""
    padrao = {m: dict(v) for m, v in PADRAO.items()}
    try:
        texto = caminho.read_text("utf-8-sig")
    except FileNotFoundError:
        return padrao, []
    except (OSError, UnicodeDecodeError) as e:
        return padrao, [f"não consegui ler o tema: {e}"]
    modos, erros = ler(texto)
    if not erros:
        junto = {m: {**PADRAO[m], **modos[m]} for m in PADRAO}
        erros = legibilidade(junto["claro"], "claro") + legibilidade(junto["escuro"], "escuro")
        if not erros:
            return junto, []
    return padrao, erros


def css(cores):
    def bloco(d):
        return "".join(f"--{k}:{v};" for k, v in d.items())

    claro, escuro = bloco(cores["claro"]), bloco(cores["escuro"])
    return (f':root{{{claro}}}\n@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{{escuro}}}}}\n'
            f':root[data-theme="dark"]{{{escuro}}}')


# Troca de tema com volta garantida. O tema novo vale na próxima coleta, antes de a pessoa aprovar; por isso o de
# antes fica guardado em BACKUP até ela aprovar ou desistir. BACKUP vazio quer dizer "estava no tema padrão".
TEMA, BACKUP = "tema.css", "tema.anterior.css"


def _vazio(caminho):
    return not caminho.exists() or not caminho.read_bytes().strip()


def descrever(caminho):
    """Cores principais, para a pessoa reconhecer qual tema é."""
    if _vazio(caminho):
        return "tema padrão"
    cores, erros = carregar(caminho)
    if erros:
        return "tema recusado (o painel mostra o padrão)"
    c = cores["claro"]
    return f"fundo {c['fundo']}, opus {c['opus']}, sonnet {c['sonnet']}, barra {c['barra']}, fonte {c['fonte']}"


def guardar(dados, manter=None):
    """Antes da primeira escrita da conversa. Já havendo backup, nada muda até a pessoa dizer qual é o tema dela."""
    atual, anterior = Path(dados) / TEMA, Path(dados) / BACKUP
    if anterior.exists() and manter is None:
        return 2, ("PENDENTE: já existe um tema guardado. Uma conversa anterior pode ter parado no meio de uma troca "
                   "de tema, e o tema.css pode ser um rascunho. Nada foi alterado.\n"
                   f"- atual ({TEMA}): {descrever(atual)}\n"
                   f"- anterior ({BACKUP}): {descrever(anterior)}\n"
                   "Pergunte qual é o tema da pessoa e rode `tema --guardar --manter atual` ou "
                   "`tema --guardar --manter anterior`.")
    if manter == "anterior":
        if not anterior.exists():
            return 1, "Não há tema guardado para manter. Rode `tema --guardar`."
        return 0, f"GUARDADO: fica o anterior ({descrever(anterior)})."
    comum.gravar_atomico(anterior, atual.read_bytes() if atual.exists() else b"")
    return 0, f"GUARDADO: {descrever(anterior)}."


def aprovar(dados):
    atual, anterior = Path(dados) / TEMA, Path(dados) / BACKUP
    if atual.exists() and carregar(atual)[1]:
        return 1, "O tema.css está recusado. Rode `tema`, ajuste e aprove depois."
    anterior.unlink(missing_ok=True)
    return 0, f"APROVADO: {descrever(atual)}."


def desistir(dados):
    atual, anterior = Path(dados) / TEMA, Path(dados) / BACKUP
    if not anterior.exists():
        return 1, "Não há tema guardado: nada a desfazer. O tema.css ficou como está."
    if _vazio(anterior):
        atual.unlink(missing_ok=True)
    else:
        comum.gravar_atomico(atual, anterior.read_bytes())
    anterior.unlink()
    return 0, f"DESFEITO: volta o {descrever(atual)}."


def padrao(dados):
    for nome in (TEMA, BACKUP):
        (Path(dados) / nome).unlink(missing_ok=True)
    return 0, "PADRÃO: tema.css e tema guardado apagados."
