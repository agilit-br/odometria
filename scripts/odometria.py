#!/usr/bin/env python3
"""Linha de comando do plugin da OdometrIA. Uso: python odometria.py <comando>  (--help lista)."""
import argparse
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import time
import traceback
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from odm import coletar, comum, cotacao, demo, exportar, painel, tema  # noqa: E402


def atualizar(espera=180):
    resumo = coletar.coletar()
    limite = time.monotonic() + espera
    if resumo is None:
        print("Há outra coleta em andamento; esperando ela terminar.", flush=True)
    while resumo is None and time.monotonic() < limite:
        time.sleep(2)
        resumo = coletar.coletar()
    print(resumo or "A outra coleta não terminou; o painel sai com o que já está na base.")
    cotar()
    return painel.gerar()


def cotar():
    """Cotação do dia para a troca de moeda. Falha de rede nunca impede o painel."""
    try:
        dados = comum.pasta_dados()
        cfg, erro = comum.ler_do_usuario(dados / "config.json")
        if erro:  # sem ler o arquivo não dá para saber se a pessoa desligou a busca: na dúvida, não busca
            return
        cotacao.buscar(dados, cfg)
    except Exception:
        with open(comum.pasta_dados() / "coleta.log", "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} cotação: {traceback.format_exc(limit=1)}\n")


def desprender():
    """Dispara a atualização num processo próprio e volta na hora: a sessão não espera nem o mata ao fechar."""
    extra = {"start_new_session": True}
    if os.name == "nt":
        extra = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "silencioso"], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **extra)


def silencioso():
    try:
        if coletar.coletar() is not None:
            cotar()
            painel.gerar()
    except Exception:
        with open(comum.pasta_dados() / "coleta.log", "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} ERRO\n{traceback.format_exc()}\n")


def configurar(a):
    dados = comum.pasta_dados()
    cfg, erro = comum.ler_do_usuario(dados / "config.json")
    if erro:  # gravar por cima perderia as regras da pessoa
        sys.exit(f"Corrija o arquivo antes: {erro}")
    nao_perguntada = cotacao.situacao(cfg) == "nao_perguntada"
    if a.plano == "api":
        cfg["plano"] = {"nome": "API", "mensalidade_usd": None}
    elif a.plano:
        nome, valor = comum.PLANOS[a.plano]
        cfg["plano"] = {"nome": nome, "mensalidade_usd": valor}
    if a.mensalidade is not None:
        cfg.setdefault("plano", {"nome": "personalizado"})["mensalidade_usd"] = a.mensalidade
    if a.cotacao:
        cfg["cotacao"] = a.cotacao == "sim"
    elif nao_perguntada:  # plano gravado sem a resposta da cotação: a rede só liga com o sim da pessoa
        cfg["cotacao"] = False
        print("A busca da cotação ficou desligada. Para ligar: config --cotacao sim", file=sys.stderr)
    comum.gravar_atomico(dados / "config.json", json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(cfg, ensure_ascii=False))


def instalacao(dados):
    """Identificador sorteado da base, para costurar dados no futuro; não sai do computador."""
    if not (dados / "consumo.db").exists():
        return None
    try:
        db = coletar.abrir_base(dados)
    except sqlite3.Error:  # base travada por uma migração em curso: o estado sai mesmo assim
        return None
    try:
        return coletar.meta(db, "instalacao_id")
    finally:
        db.close()


def estado():
    dados = comum.pasta_dados()
    cfg = comum.configuracao(dados)
    print(json.dumps({
        "dados": dados.as_posix(),
        "plano": cfg.get("plano"),
        "erros": cfg["erros"],
        "retencao_dias": comum.retencao_dias(),
        "settings": (comum.pasta_claude() / "settings.json").as_posix(),
        "tem_base": (dados / "consumo.db").exists(),
        "instalacao": instalacao(dados),
        "cotacao": cotacao.situacao(cfg),
        "sem_rede": os.environ.get("ODOMETRIA_SEM_REDE", "").strip() not in ("", "0"),
        "tema": (dados / "tema.css").as_posix(),
    }, ensure_ascii=False, indent=2))


def ajustar_retencao(dias):
    """Sobe cleanupPeriodDays no settings.json do Claude Code. Muda só essa chave e guarda uma cópia antes."""
    if not 1 <= dias <= 3650:
        sys.exit("Use um número de dias entre 1 e 3650.")
    caminho = comum.pasta_claude() / "settings.json"
    cfg, erro = comum.ler_do_usuario(caminho)
    if erro:  # gravar por cima perderia as configurações da pessoa
        sys.exit(f"Não alterei nada. Corrija o arquivo antes: {erro}")
    atual = comum.retencao_dias()
    if dias <= atual:  # baixar o prazo apagaria transcrições: o plugin nunca faz isso
        print(f"Nada a fazer: a retenção já é de {atual} dias.")
        return
    copia = caminho.with_name("settings.json.antes-da-odometria")
    if caminho.exists() and not copia.exists():
        comum.gravar_atomico(copia, caminho.read_text("utf-8-sig"))
    else:
        caminho.parent.mkdir(parents=True, exist_ok=True)
    cfg["cleanupPeriodDays"] = dias
    comum.gravar_atomico(caminho, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    print(f"Retenção: de {atual} para {dias} dias em {caminho.as_posix()}.")


def conferir_tema(caminho):
    caminho = Path(caminho or comum.pasta_dados() / "tema.css")
    if not caminho.exists():
        print(f"Sem tema em {caminho}: valem as cores padrão.")
        return 0
    _, erros = tema.carregar(caminho)
    if erros:
        print("RECUSADO\n" + "\n".join("- " + e for e in erros))
        return 1
    print("APROVADO")
    return 0


def trocar_tema(a):
    if a.manter and not a.guardar:
        sys.exit("--manter só vale junto com --guardar.")
    dados = comum.pasta_dados()
    if a.guardar:
        codigo, msg = tema.guardar(dados, a.manter)
    elif a.aprovar:
        codigo, msg = tema.aprovar(dados)
    elif a.desistir:
        codigo, msg = tema.desistir(dados)
    elif a.padrao:
        codigo, msg = tema.padrao(dados)
    else:
        return conferir_tema(a.arquivo)
    print(msg)
    return codigo


def main():
    if os.name == "posix":
        os.umask(0o077)  # base, log e painel novos só para o dono; vale também para o processo silencioso
    for saida in (sys.stdout, sys.stderr):
        if saida and hasattr(saida, "reconfigure"):
            saida.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="odometria", description="Histórico de uso do Claude Code.")
    sub = p.add_subparsers(dest="comando", required=True)
    sub.add_parser("atualizar", help="coleta e gera o painel")
    sub.add_parser("abrir", help="atualiza e abre o painel no navegador")
    d = sub.add_parser("demo", help="painel com dados inventados")
    d.add_argument("--sem-abrir", action="store_true")
    c = sub.add_parser("config", help="grava o plano e liga ou desliga a busca da cotação")
    c.add_argument("--plano", choices=[*comum.PLANOS, "api"])
    c.add_argument("--mensalidade", type=float)
    c.add_argument("--cotacao", choices=["sim", "nao"], help="busca diária da cotação do dólar (a única rede)")
    sub.add_parser("estado", help="mostra onde estão os dados e a retenção atual")
    ex = sub.add_parser("exportar", help="uma linha por chamada, em CSV ou JSON")
    ex.add_argument("--formato", choices=["csv", "json"], default="csv")
    ex.add_argument("--desde", type=dt.date.fromisoformat, help="AAAA-MM-DD")
    ex.add_argument("--ate", type=dt.date.fromisoformat, help="AAAA-MM-DD, inclusive")
    ex.add_argument("--ocultar", action="store_true", help="troca nomes por códigos e tira títulos e caminhos")
    ex.add_argument("--saida")
    ex.add_argument("--planilha", action="store_true", help='CSV para Excel em português (";" e vírgula decimal)')
    rt = sub.add_parser("retencao", help="sobe o prazo de retenção das transcrições (só depois do sim da pessoa)")
    rt.add_argument("--dias", type=int, required=True)
    tm = sub.add_parser("tema", help="confere o tema.css; com uma ação, guarda ou desfaz a troca de tema")
    tm.add_argument("arquivo", nargs="?")
    acao = tm.add_mutually_exclusive_group()
    acao.add_argument("--guardar", action="store_true", help="no começo de cada troca de tema, antes de escrever o tema.css")
    acao.add_argument("--aprovar", action="store_true", help="a pessoa aprovou: apaga o tema guardado")
    acao.add_argument("--desistir", action="store_true", help="volta o tema guardado")
    acao.add_argument("--padrao", action="store_true", help="apaga o tema e o tema guardado")
    tm.add_argument("--manter", choices=["atual", "anterior"], help="com --guardar, quando já há tema guardado")
    sub.add_parser("gatilho", help="uso interno: dispara a coleta em segundo plano")
    sub.add_parser("silencioso", help="uso interno")
    a = p.parse_args()

    if a.comando == "gatilho":
        desprender()
    elif a.comando == "silencioso":
        silencioso()
    elif a.comando == "atualizar":
        print(atualizar())
    elif a.comando == "abrir":
        saida = atualizar()
        print(saida)
        webbrowser.open(saida.as_uri())
    elif a.comando == "demo":
        saida = demo.gerar()
        print(saida)
        if not a.sem_abrir:
            webbrowser.open(saida.as_uri())
    elif a.comando == "config":
        configurar(a)
    elif a.comando == "retencao":
        ajustar_retencao(a.dias)
    elif a.comando == "estado":
        estado()
    elif a.comando == "exportar":
        arquivo, n = exportar.gerar(formato=a.formato, desde=a.desde, ate=a.ate, ocultar=a.ocultar, saida=a.saida,
                                       planilha=a.planilha)
        print(f"{n} chamadas em {arquivo}")
    elif a.comando == "tema":
        return trocar_tema(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
