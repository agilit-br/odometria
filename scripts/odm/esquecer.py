"""Esquecer uma pasta, uma sessão ou um projeto, a pedido da pessoa.

É a única parte que apaga dado da base. Apaga o que há e grava o bloqueio, para a coleta não trazer de volta.
"""
import re
from collections import Counter

from . import coletar, comum, painel


class Recusa(Exception):
    """Pedido que não dá para atender. A mensagem é para a pessoa."""


def _pasta(texto):
    """Caminho como a base o guarda. Recusa o que apagaria o disco inteiro."""
    texto = str(texto).strip().replace("\\", "/")
    if texto.startswith("~"):
        texto = comum.Path(texto).expanduser().as_posix()
    elif not re.match(r"([A-Za-z]:|/)", texto):
        texto = comum.Path(texto).resolve().as_posix()
    chave = coletar.chave_pasta(texto)
    if not chave or re.fullmatch(r"[a-z]:", chave):
        raise Recusa("Informe uma pasta, não a raiz do disco.")
    return chave


def _pares(db):
    """{(sessao, cwd): chamadas} do que está na base."""
    return {(s, c): n for s, c, n in db.execute("SELECT sessao, cwd, COUNT(*) FROM chamadas GROUP BY 1, 2")}


def _nome(area, sub):
    area = painel.ESPECIAIS.get(area, area)
    return f"{area}/{sub}" if sub else area


def _achar_sessao(db, texto):
    titulos = dict(db.execute("SELECT sessao, titulo FROM sessoes"))
    todas = set(titulos) | {r[0] for r in db.execute("SELECT DISTINCT sessao FROM chamadas")}
    todas.discard(None)
    achadas = [s for s in todas if s == texto]
    if not achadas and len(texto) >= 8:
        achadas = [s for s in todas if s.startswith(texto)]
    if not achadas:
        achadas = [s for s in todas if (titulos.get(s) or "").casefold() == texto.casefold()]
    if not achadas:
        raise Recusa(f"Não achei a sessão {texto!r}. Use o id, o começo dele (8 ou mais) ou o título exato.")
    if len(achadas) > 1:
        raise Recusa("Mais de uma sessão serve:\n" + "\n".join(sorted(achadas)))
    return achadas[0]


def _do_projeto(db, cfg, nome, pares):
    """Lista de bloqueios que cobre um projeto, área ou subprojeto, como o painel os agrupa hoje."""
    _, projeto = painel.agrupador(db, cfg)
    alvo = nome.strip().casefold()
    classes = {p: projeto(*p) for p in pares}
    achados = {p for p, (area, sub, _) in classes.items()
               if alvo in (_nome(area, "").casefold(), sub.casefold(), _nome(area, sub).casefold())}
    if not alvo or not achados:
        nomes = sorted({_nome(a, s) for a, s, _ in classes.values()})
        raise Recusa(f"Não achei o projeto {nome!r}. Na base há:\n" + "\n".join(nomes))
    blocos = set()
    for sessao, cwd in achados:
        if classes[(sessao, cwd)][2] or not cwd or painel.RE_TEMPORARIO.search(cwd):
            blocos.add(("sessao", sessao))  # quem decide o projeto aqui é a sessão, não a pasta
            continue
        chave = coletar.chave_pasta(cwd)
        abaixo = {p for p in pares if (coletar.chave_pasta(p[1] or "") + "/").startswith(chave + "/")}
        blocos.add(("arvore" if abaixo <= achados else "exata", chave))
    return sorted(blocos)


def planejar(dados, pasta=None, sessao=None, projeto=None):
    """O que seria apagado, sem mudar nada."""
    db = coletar.abrir_base(dados)
    try:
        cfg = comum.configuracao(dados)
        pares = _pares(db)
        if pasta is not None:
            blocos = [("arvore", _pasta(pasta))]
        elif sessao is not None:
            blocos = [("sessao", _achar_sessao(db, sessao.strip()))]
        else:
            blocos = _do_projeto(db, cfg, projeto or "", pares)
        novo = coletar.Bloqueios(coletar.meta(db, "instalacao_id"))
        novo.marcas = {novo.marca(t, v) for t, v in blocos}
        atingidos = {p: n for p, n in pares.items() if novo.chamada(*p)}
        _, agrupar = painel.agrupador(db, cfg)
        projetos = Counter()
        for p, n in atingidos.items():
            projetos[_nome(*agrupar(*p)[:2])] += n
    finally:
        db.close()
    return {"blocos": blocos, "chamadas": sum(atingidos.values()), "sessoes": len({s for s, _ in atingidos}),
            "projetos": projetos.most_common()}


def exportacoes(dados):
    """Arquivos já exportados: o esquecer não mexe neles, e a pessoa precisa saber."""
    return sorted(p.name for p in comum.Path(dados).glob("export-*"))


def apagar(dados, blocos):
    """Grava o bloqueio e apaga. Devolve False se há uma coleta em andamento (nada muda)."""
    with coletar.trava(dados) as livre:
        if not livre:
            return False
        db = coletar.abrir_base(dados)
        try:
            db.execute("PRAGMA secure_delete=ON")
            bloqueio = coletar.bloqueios(db)
            novos = [bloqueio.marca(t, v) for t, v in blocos]
            db.executemany("INSERT OR IGNORE INTO bloqueios VALUES(?,?)", novos)
            bloqueio = coletar.bloqueios(db)
            atingidos = [p for p in _pares(db) if bloqueio.chamada(*p)]
            sessoes = {s for s, _ in atingidos} | {v for t, v in blocos if t == "sessao"}
            db.executemany("DELETE FROM chamadas WHERE sessao IS ? AND cwd IS ?", atingidos)
            for s in sessoes:
                db.execute("DELETE FROM custo_claude WHERE sessao=?", (s,))
                db.execute("DELETE FROM sessoes WHERE sessao=?", (s,))
                if s:
                    db.execute("INSERT OR IGNORE INTO bloqueios VALUES(?,?)", bloqueio.marca("tocada", s))
            for (cwd,) in db.execute("SELECT cwd FROM pastas").fetchall():
                if bloqueio.pasta(cwd):
                    db.execute("DELETE FROM pastas WHERE cwd=?", (cwd,))
            # o registro de arquivos traz caminhos; a próxima coleta relê o que há no disco, já filtrando
            db.execute("DELETE FROM arquivos")
            db.commit()
            db.execute("VACUUM")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            db.close()
    return True


def voltar(dados, pasta=None, sessao=None, tudo=False):
    """Tira o bloqueio. Devolve quantos saíram, ou None se há uma coleta em andamento."""
    with coletar.trava(dados) as livre:
        if not livre:
            return None
        db = coletar.abrir_base(dados)
        try:
            bloqueio = coletar.bloqueios(db)
            if tudo:
                alvos = [m for m in bloqueio.marcas if m[0] != "tocada"]
            elif pasta is not None:
                chave = _pasta(pasta)
                alvos = [bloqueio.marca(t, chave) for t in ("arvore", "exata")]
            else:
                alvos = [bloqueio.marca("sessao", (sessao or "").strip())]
            antes = db.total_changes
            db.executemany("DELETE FROM bloqueios WHERE tipo=? AND marca=?", alvos)
            saiu = db.total_changes - antes
            if saiu:  # as sessões tocadas se refazem na releitura, a partir do que continua bloqueado
                db.execute("DELETE FROM bloqueios WHERE tipo='tocada'")
                db.execute("DELETE FROM arquivos")
            db.commit()
        finally:
            db.close()
    return saiu
