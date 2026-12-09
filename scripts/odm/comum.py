"""Caminhos, configuração e utilidades. Os dados ficam fora da pasta do plugin e sobrevivem à desinstalação."""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
PLANOS = {"pro": ("Pro", 20), "max5": ("Max 5x", 100), "max20": ("Max 20x", 200)}


def pasta_dados():
    p = Path(os.environ.get("ODOMETRIA_DIR") or Path.home() / ".odometria").expanduser().resolve()
    if not p.exists():  # só a pasta que o plugin cria fica restrita ao dono; a escolhida pela pessoa não muda
        p.parent.mkdir(parents=True, exist_ok=True)
        p.mkdir(mode=0o700, exist_ok=True)
    return p


def proteger(caminho):
    """Arquivo do plugin com dados de uso: só o dono lê (Linux e macOS; no Windows vale a permissão da pasta)."""
    if os.name == "posix":
        try:
            os.chmod(caminho, 0o600)
        except OSError:
            pass


def pasta_claude():
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def ler_json(caminho, padrao):
    try:
        return json.loads(Path(caminho).read_text("utf-8-sig"))
    except FileNotFoundError:
        return padrao


def gravar_atomico(caminho, conteudo):
    """Texto (UTF-8, LF) ou bytes; quem lê nunca vê o arquivo pela metade."""
    caminho = Path(caminho)
    if caminho.is_symlink():  # grava no destino real: o link (dotfiles versionados) continua de pé
        caminho = caminho.resolve()
    modo = stat.S_IMODE(caminho.stat().st_mode) if caminho.exists() else None
    fd, tmp = tempfile.mkstemp(dir=caminho.parent, suffix=".tmp")
    if modo is not None:
        os.chmod(tmp, modo)  # mantém a permissão que o arquivo já tinha
    if isinstance(conteudo, bytes):
        with os.fdopen(fd, "wb") as f:
            f.write(conteudo)
    else:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(conteudo)
    os.replace(tmp, caminho)


def ler_do_usuario(caminho):
    """(conteúdo, erro). Arquivo editado à mão com defeito não derruba nada: é ignorado e o erro é mostrado."""
    try:
        conteudo = ler_json(caminho, {})
    except json.JSONDecodeError as e:
        return {}, f"{caminho.name}, linha {e.lineno}: JSON inválido ({e.msg})"
    except (OSError, UnicodeDecodeError) as e:
        return {}, f"{caminho.name}: não consegui ler ({e})"
    if not isinstance(conteudo, dict):
        return {}, f"{caminho.name}: o conteúdo precisa ser um objeto {{...}}"
    return conteudo, None


def plano_valido(plano):
    return isinstance(plano, dict) and "nome" in plano and isinstance(plano.get("mensalidade_usd"), (int, float, type(None)))


def configuracao(dados):
    """A chave "erros" lista o que foi ignorado."""
    cfg, erro = ler_do_usuario(Path(dados) / "config.json")
    cfg["erros"] = [erro] if erro else []
    plano = cfg.get("plano")
    if plano is not None and not plano_valido(plano):
        cfg["erros"].append("config.json: a chave plano está incompleta")
        del cfg["plano"]
    if "cotacao" in cfg and not isinstance(cfg["cotacao"], bool):
        cfg["erros"].append("config.json: cotacao precisa ser true ou false; a busca da cotação ficou desligada")
    if not isinstance(cfg.get("regras", []), list):
        cfg["erros"].append("config.json: regras precisa ser uma lista")
        del cfg["regras"]
    return cfg


def _numero(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0


def _preco_ok(p, desde=True):
    chaves = ("input", "output", "cw5", "cw1h", "read")
    if not (isinstance(p, dict) and all(_numero(p.get(k)) for k in chaves)):
        return False
    if desde and not (isinstance(p.get("desde"), str) and RE_DATA.match(p["desde"])):
        return False
    longo = p.get("longo")
    if longo is not None and not (_preco_ok(longo, False) and _numero(longo.get("acima_de"))):
        return False
    fast = p.get("fast")
    return fast is None or (p["input"] > 0 and isinstance(fast, dict) and _numero(fast.get("input")) and _numero(fast.get("output")))


RE_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ESCALARES = {"lido_em": lambda v: isinstance(v, str) and RE_DATA.match(v),
             "web_search_por_mil": _numero, "multiplicador_geo_us": _numero}


def precos(dados):
    """Tabela do plugin, com o precos.json do usuário por cima.

    O usuário traz só os modelos e as vigências que mudam: as dele se juntam às do plugin pela data "desde", e na
    mesma data vale a dele. Assim, acrescentar um preço novo não tira o custo do histórico daquele modelo.
    """
    tabela = ler_json(SCRIPTS / "precos.json", None)
    meu, erro = ler_do_usuario(Path(dados) / "precos.json")
    tabela["erros"] = [erro] if erro else []
    for chave, valido in ESCALARES.items():
        if chave in meu:
            if valido(meu[chave]):
                tabela[chave] = meu[chave]
            else:
                tabela["erros"].append(f"precos.json: {chave} inválido, mantido o valor do plugin")
    modelos = meu.get("modelos")
    for nome, vigencias in (modelos if isinstance(modelos, dict) else {}).items():
        if isinstance(vigencias, list) and vigencias and all(map(_preco_ok, vigencias)):
            juntas = {p["desde"]: p for p in tabela["modelos"].get(nome, [])}
            juntas.update({p["desde"]: p for p in vigencias})
            tabela["modelos"][nome] = sorted(juntas.values(), key=lambda p: p["desde"])
        else:
            tabela["erros"].append(f"precos.json: entrada incompleta para {nome}")
    return tabela


def retencao_dias():
    try:
        return int(ler_json(pasta_claude() / "settings.json", {}).get("cleanupPeriodDays") or 30)
    except (ValueError, TypeError, AttributeError):
        return 30
