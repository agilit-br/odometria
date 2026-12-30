"""Testes com transcrições sintéticas. Rodar na raiz: python -m unittest discover -s tests"""
import csv
from collections import Counter
import io
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from odm import coletar, comum, cotacao, demo, esquecer, exportar, indicadores, painel, tema  # noqa: E402
import odometria  # noqa: E402

PRECOS = comum.ler_json(comum.SCRIPTS / "precos.json", None)


def uso(ent=100, sai=200, lido=1000, c5=300, c1=0, **extra):
    return {"input_tokens": ent, "output_tokens": sai, "cache_read_input_tokens": lido,
            "cache_creation_input_tokens": c5 + c1,
            "cache_creation": {"ephemeral_5m_input_tokens": c5, "ephemeral_1h_input_tokens": c1}, **extra}


def resposta(n, u, sessao="s1", cwd="/w/proj", modelo="claude-opus-5-5", ts="2026-12-01T10:00:00Z", **extra):
    return {"type": "assistant", "sessionId": sessao, "cwd": cwd, "requestId": f"r{n}", "timestamp": ts,
            "message": {"id": f"m{n}", "model": modelo, "usage": u, "content": extra.pop("content", [])}, **extra}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dados, self.projetos = self.tmp / "dados", self.tmp / "projetos"
        self.dados.mkdir()
        self.projetos.mkdir()
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.tmp / "claude")
        os.environ["ODOMETRIA_SEM_REDE"] = "1"
        os.environ["ODOMETRIA_DIR"] = str(self.dados)

    def tearDown(self):
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        os.environ.pop("ODOMETRIA_DIR", None)
        os.environ.pop("ODOMETRIA_SEM_REDE", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def escrever(self, nome, linhas):
        p = self.projetos / nome
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in linhas), "utf-8")
        return p

    def coletar(self):
        return coletar.coletar(self.dados, self.projetos)

    def consulta(self, sql):
        db = coletar.abrir_base(self.dados)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()


class Coleta(Base):
    def test_advisor_vira_linha_propria(self):
        u = uso(iterations=[{"type": "advisor_message", "model": "claude-fable-5-2", **uso(10, 20, 0, 0)}])
        self.escrever("p/s.jsonl", [resposta(1, u)])
        self.coletar()
        self.assertEqual(self.consulta("SELECT origem, modelo, saida FROM chamadas ORDER BY origem"),
                         [("advisor", "claude-fable-5-2", 20), ("principal", "claude-opus-5-5", 200)])

    def test_topo_zerado_usa_iteracoes(self):
        u = uso(0, 0, 0, 0, iterations=[{"type": "message", **uso(1, 2, 3, 4)}, {"type": "message", **uso(1, 2, 3, 4)}])
        self.escrever("p/s.jsonl", [resposta(1, u)])
        self.coletar()
        self.assertEqual(self.consulta("SELECT entrada, saida, cache_lido, cache_5m FROM chamadas"), [(2, 4, 6, 8)])

    def test_streaming_e_copia_entre_arquivos_contam_uma_vez(self):
        self.escrever("p/a.jsonl", [resposta(1, uso(sai=5)), resposta(1, uso(sai=200))])
        self.escrever("p/b.jsonl", [resposta(1, uso(sai=200), sessao="s2", ts="2026-12-02T10:00:00Z")])
        self.coletar()
        self.assertEqual(self.consulta("SELECT sessao, saida, COUNT(*) FROM chamadas"), [("s1", 200, 1)])

    def test_cache_5m_e_1h_tem_precos_diferentes(self):
        so5 = coletar.custo(PRECOS, "claude-opus-5-5", "2026-12-01", 0, 0, 0, 1_000_000, 0, 0, None, None)
        so1 = coletar.custo(PRECOS, "claude-opus-5-5", "2026-12-01", 0, 0, 0, 0, 1_000_000, 0, None, None)
        self.assertEqual((so5, so1), (5.0, 8.0))

    def test_faixa_do_haiku(self):
        curto = coletar.custo(PRECOS, "claude-haiku-5-5", "2026-12-01", 100_000, 0, 0, 0, 0, 0, None, None)
        longo = coletar.custo(PRECOS, "claude-haiku-5-5", "2026-12-01", 100_001, 0, 0, 0, 0, 0, None, None)
        self.assertAlmostEqual(curto, 0.01)
        self.assertAlmostEqual(longo, 0.0500005)

    def test_modelo_desconhecido_fica_sem_preco(self):
        self.escrever("p/s.jsonl", [resposta(1, uso(), modelo="claude-novo-9")])
        self.coletar()
        self.assertEqual(self.consulta("SELECT custo FROM chamadas"), [(None,)])
        self.assertEqual(painel.montar(self.dados)["sem_preco"], ["claude-novo-9"])

    def test_formato_estranho_nao_derruba_e_avisa(self):
        self.escrever("p/s.jsonl", [resposta(1, uso()), "isto não é json", "[1, 2]",
                                    {"type": "assistant", "message": "texto"}, resposta(2, None)])
        self.coletar()
        arquivos, ruins, alertas = self.consulta("SELECT arquivos, linhas_ruins, alertas FROM coletas")[0]
        self.assertEqual((arquivos, ruins), (1, 3))
        self.assertIn("sem_uso", alertas)

    def test_historico_fica_depois_de_apagar_e_coleta_e_incremental(self):
        a = self.escrever("p/a.jsonl", [resposta(1, uso())])
        self.escrever("p/b.jsonl", [resposta(2, uso())])
        self.assertIn("lidos=2", self.coletar())
        a.unlink()
        resumo = self.coletar()
        self.assertIn("lidos=0", resumo)
        self.assertIn("chamadas=2", resumo)
        self.escrever("p/b.jsonl", [resposta(2, uso()), resposta(3, uso())])
        self.assertIn("lidos=1", self.coletar())
        self.assertEqual(self.consulta("SELECT COUNT(*) FROM chamadas"), [(3,)])

    def test_pasta_vazia_avisa(self):
        self.coletar()
        self.assertIn("sem_transcricao", self.consulta("SELECT alertas FROM coletas")[0][0])

    def test_trava_impede_duas_coletas(self):
        (self.dados / "coleta.lock").write_text("")
        self.assertIsNone(self.coletar())


class Defeitos(Base):
    def test_caractere_invalido_nao_trava_a_coleta(self):
        self.escrever("p/a.jsonl", [{"type": "ai-title", "sessionId": "s1", "aiTitle": "meio \ud83d emoji"},
                                    {"type": "custom-title", "sessionId": "s9", "customTitle": 5},
                                    resposta(1, uso(), attributionSkill="x\udc00")])
        self.escrever("p/b.jsonl", [resposta(2, uso(), sessao="s2")])
        self.assertIn("chamadas=2", self.coletar())
        painel.gerar(self.dados)

    def test_arquivo_que_nao_entra_na_base_nao_para_os_outros(self):
        self.escrever("p/a.jsonl", [resposta(1, uso(ent=10 ** 30))])
        self.escrever("p/b.jsonl", [resposta(2, uso(), sessao="s2")])
        self.assertIn("chamadas=1", self.coletar())
        self.assertIn("arquivo_ilegivel", self.consulta("SELECT alertas FROM coletas")[0][0])

    def test_arquivos_do_usuario_com_defeito_viram_aviso(self):
        self.escrever("p/s.jsonl", [resposta(1, uso(), cwd="/w/site")])
        casos = {"config.json": ["{ quebrado", "[1]", '{"plano": {}, "regras": 3}',
                                 '{"regras": [{"padrao": "(", "area": "x"}, {"padrao": "w"}, '
                                 '{"padrao": "w", "area": "A", "sub": "\\\\9"}]}',
                                 '{"regras": [{"padrao": "w", "area": 2026}]}', '{"regras": [{"padrao": "w", "area": ["x"]}]}'],
                 "precos.json": ["{ quebrado", '{"modelos": {"claude-opus-5-5": [{"input": 1}]}}',
                                 '{"web_search_por_mil": "10"}', '{"lido_em": "ontem"}',
                                 '{"modelos": {"claude-opus-5-5": [{"desde": "2000-01-01", "input": 1, "output": 1, '
                                 '"cw5": 1, "cw1h": 1, "read": 1, "longo": {"input": 2}}]}}']}
        for nome, textos in casos.items():
            for texto in textos:
                (self.dados / nome).write_text(texto, "utf-8")
                self.coletar()
                d = painel.montar(self.dados)
                self.assertTrue(d["erros_config"], texto)
                self.assertGreater(d["linhas"][0][10], 0, texto)
                self.assertEqual(exportar.gerar(self.dados)[1], 1, texto)
                (self.dados / nome).unlink()

    def test_pasta_de_cliente_com_defeito_nao_para_a_coleta(self):
        (self.dados / "config.json").write_text('{"inferir_cliente": {"pastas": ["~naoexiste/x", "/sem/permissao"]}}', "utf-8")
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        falha = {"~naoexiste/x": RuntimeError("usuário desconhecido")}

        def expandir(p):
            if str(p) in falha:
                raise falha[str(p)]
            return p
        with mock.patch.object(Path, "expanduser", expandir), \
                mock.patch.object(Path, "is_dir", lambda p: True), \
                mock.patch.object(Path, "iterdir", mock.Mock(side_effect=PermissionError("negado"))):
            self.assertIn("chamadas=1", self.coletar())

    def test_precos_parciais_so_mudam_o_modelo_citado(self):
        novo = {"desde": "2000-01-01", "input": 1, "output": 1, "cw5": 1, "cw1h": 1, "read": 1}
        (self.dados / "precos.json").write_text(json.dumps({"modelos": {"claude-novo-9": [novo]}}), "utf-8")
        self.escrever("p/s.jsonl", [resposta(1, uso()), resposta(2, uso(), modelo="claude-novo-9")])
        self.coletar()
        self.assertEqual(painel.montar(self.dados)["sem_preco"], [])

    def test_sessao_na_raiz_do_disco(self):
        self.escrever("p/s.jsonl", [resposta(1, uso(), cwd="/")])
        self.coletar()
        self.assertEqual(painel.montar(self.dados)["linhas"][0][1], "@sem")


class Promessas(Base):
    def test_intervalo_maior_que_a_retencao_vira_lacuna(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        db = coletar.abrir_base(self.dados)
        db.execute("UPDATE coletas SET ts='2026-01-01T10:00:00'")
        db.commit()
        db.close()
        self.coletar()
        self.assertEqual(painel.montar(self.dados)["lacunas"][0][0], "2026-01-01")

    def test_conferencia_nao_compensa_modelo_que_so_o_painel_contou(self):
        opus = coletar.custo(PRECOS, "claude-opus-5-5", "2026-12-01", 100, 200, 1000, 300, 0, 0, None, None)
        self.escrever("p/s.jsonl", [resposta(1, uso()), resposta(2, uso(), modelo="claude-fable-5-2"),
                                    {"type": "cost-state", "sessionId": "s1", "totalCostUSD": opus * 2,
                                     "modelUsage": {"claude-opus-5-5": {"costUSD": opus * 2}}}])
        self.coletar()
        c = painel.montar(self.dados)["conferencia"]
        self.assertAlmostEqual(c["nosso"] / c["deles"], 0.5, places=2)
        self.assertGreater(c["extra"], 0)

    def test_exportacao_oculta_tem_nome_proprio(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        self.assertNotEqual(exportar.gerar(self.dados)[0], exportar.gerar(self.dados, ocultar=True)[0])


class Planilha(Base):
    def test_csv_para_excel_em_portugues(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        arquivo, _ = exportar.gerar(self.dados, planilha=True)
        texto = arquivo.read_text("utf-8")
        self.assertTrue(texto.startswith("\ufeffdata;momento;"))
        self.assertRegex(texto.splitlines()[1], r";\d+,\d+$")


class Exportacoes(Base):
    def test_segunda_exportacao_nao_apaga_a_primeira(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        a, _ = exportar.gerar(self.dados)
        b, _ = exportar.gerar(self.dados)
        self.assertNotEqual(a, b)
        self.assertTrue(a.exists() and b.exists())

    def test_planilha_mantem_o_total(self):
        self.escrever("p/s.jsonl", [resposta(1, uso()), resposta(2, uso(sai=777))])
        self.coletar()
        arquivo, _ = exportar.gerar(self.dados, planilha=True)
        linhas = list(csv.DictReader(arquivo.read_text("utf-8-sig").splitlines(), delimiter=";"))
        soma = sum(float(l["custo_usd"].replace(",", ".")) for l in linhas)
        self.assertAlmostEqual(soma, self.consulta("SELECT SUM(custo) FROM chamadas")[0][0], places=8)

    def test_preco_zero_com_fast_nao_para_a_coleta(self):
        zero = {"desde": "2000-01-01", "input": 0, "output": 1, "cw5": 1, "cw1h": 1, "read": 1,
                "fast": {"input": 1, "output": 1}}
        (self.dados / "precos.json").write_text(json.dumps({"modelos": {"claude-opus-5-5": [zero]}}), "utf-8")
        self.escrever("p/s.jsonl", [resposta(1, uso(speed="fast"))])
        self.assertIn("chamadas=1", self.coletar())


PTAX = {'value': [{'cotacaoVenda': 5.6, 'dataHoraCotacao': '2026-12-04 13:05:00.1', 'tipoBoletim': 'Fechamento'}, {'cotacaoVenda': 5.6706, 'dataHoraCotacao': '2026-12-07 13:08:17.7', 'tipoBoletim': 'Fechamento'}, {'cotacaoVenda': 5.7, 'dataHoraCotacao': '2026-12-08 10:00:00.0', 'tipoBoletim': 'Intermediário'}]}
ERAPI = {'result': 'success', 'time_last_update_unix': 1796688151, 'rates': {'USD': 1, 'BRL': 5.69, 'MXN': 19.82, 'ARS': 1619.08, 'CLP': 1032.41, 'COP': 3498.01}}


def respostas(url):
    return PTAX if "olinda" in url else ERAPI


LIGADA = {"cotacao": True}


class Cotacao(Base):
    def setUp(self):
        super().setUp()
        os.environ.pop("ODOMETRIA_SEM_REDE", None)
        self.agora = __import__("datetime").datetime(2026, 12, 8, 9, 0)

    def test_le_ptax_de_fechamento_e_os_pesos(self):
        with mock.patch.object(cotacao, "_baixar", respostas):
            self.assertEqual(cotacao.buscar(self.dados, LIGADA, self.agora), [])
        m = cotacao.para_painel(self.dados)
        self.assertEqual(m["BRL"], {"valor": 5.6706, "data": "2026-12-07", "fonte": "ptax"})
        self.assertEqual(sorted(m), ["ARS", "BRL", "CLP", "COP", "MXN"])
        self.assertEqual(m["MXN"]["fonte"], "erapi")

    def test_uma_vez_por_dia(self):
        with mock.patch.object(cotacao, "_baixar", respostas):
            cotacao.buscar(self.dados, LIGADA, self.agora)
        with mock.patch.object(cotacao, "_baixar", side_effect=AssertionError("não devia buscar")):
            self.assertEqual(cotacao.buscar(self.dados, LIGADA, self.agora.replace(hour=18)), [])

    def test_falha_de_rede_mantem_a_anterior_e_espera_para_tentar(self):
        with mock.patch.object(cotacao, "_baixar", respostas):
            cotacao.buscar(self.dados, LIGADA, self.agora)
        amanha = self.agora + __import__("datetime").timedelta(days=1)
        with mock.patch.object(cotacao, "_baixar", side_effect=OSError("sem rede")):
            self.assertEqual(cotacao.buscar(self.dados, LIGADA, amanha), ["ptax", "erapi"])
        self.assertEqual(cotacao.para_painel(self.dados)["BRL"]["valor"], 5.6706)
        baixar = mock.Mock(side_effect=OSError("sem rede"))
        with mock.patch.object(cotacao, "_baixar", baixar):
            self.assertEqual(cotacao.buscar(self.dados, LIGADA, amanha.replace(hour=amanha.hour + 1)), [])
            self.assertEqual(baixar.call_count, 0)  # 1 h depois da falha: espera
            cotacao.buscar(self.dados, LIGADA, amanha.replace(hour=amanha.hour + 7))
            self.assertEqual(baixar.call_count, 2)  # 7 h depois: tenta as duas fontes de novo

    def test_resposta_estranha_nao_entra(self):
        ruim = dict(ERAPI, rates={"MXN": -1, "ARS": "x"})
        with mock.patch.object(cotacao, "_baixar", lambda u: PTAX if "olinda" in u else ruim):
            self.assertEqual(cotacao.buscar(self.dados, LIGADA, self.agora), ["erapi"])
        self.assertEqual(sorted(cotacao.para_painel(self.dados)), ["BRL"])

    def test_desligada_nao_usa_a_rede(self):
        baixar = mock.Mock(return_value={})
        with mock.patch.object(cotacao, "_baixar", baixar):
            cotacao.buscar(self.dados, {"cotacao": False}, self.agora)
            os.environ["ODOMETRIA_SEM_REDE"] = "1"
            cotacao.buscar(self.dados, LIGADA, self.agora)
        self.assertEqual(baixar.call_count, 0)
        self.assertFalse((self.dados / "cotacoes.json").exists())

    def test_variavel_sem_rede_desliga_com_qualquer_valor(self):
        for valor, desliga in (("1", True), ("true", True), ("yes", True), ("0", False), ("", False)):
            os.environ["ODOMETRIA_SEM_REDE"] = valor
            self.assertEqual(cotacao.desligada(LIGADA), desliga, repr(valor))

    def test_moedas_em_lista_nao_trava_a_atualizacao(self):
        (self.dados / "cotacoes.json").write_text(json.dumps({"moedas": [1, 2]}), "utf-8")
        with mock.patch.object(cotacao, "_baixar", respostas):
            self.assertEqual(cotacao.buscar(self.dados, LIGADA, self.agora), [])
        self.assertEqual(cotacao.para_painel(self.dados)["BRL"]["valor"], 5.6706)

    def test_tentativa_com_data_futura_nao_trava_a_busca(self):
        (self.dados / "cotacoes.json").write_text(json.dumps({"moedas": {}, "tentado_em": "2027-01-01T00:00:00"}), "utf-8")
        with mock.patch.object(cotacao, "_baixar", respostas):
            self.assertEqual(cotacao.buscar(self.dados, LIGADA, self.agora), [])
        self.assertEqual(cotacao.para_painel(self.dados)["BRL"]["valor"], 5.6706)

    def test_config_com_defeito_nao_religa_a_rede(self):
        import odometria
        (self.dados / "config.json").write_text('{"cotacao": false, "regras": [,]}', "utf-8")
        baixar = mock.Mock(return_value={})
        with mock.patch.object(cotacao, "_baixar", baixar):
            odometria.cotar()
        self.assertEqual(baixar.call_count, 0)
        self.assertFalse((self.dados / "cotacoes.json").exists())

    def test_valor_estranho_na_chave_desliga_a_rede(self):
        for valor in ('"false"', "0", '"off"', "null"):
            (self.dados / "config.json").write_text('{"cotacao": %s}' % valor, "utf-8")
            baixar = mock.Mock(return_value={})
            with mock.patch.object(cotacao, "_baixar", baixar):
                cotacao.buscar(self.dados, comum.configuracao(self.dados), self.agora)
            self.assertEqual(baixar.call_count, 0, valor)
            self.assertTrue(any("cotacao" in e for e in comum.configuracao(self.dados)["erros"]), valor)

    def test_instalacao_nova_nao_busca_antes_da_pergunta(self):
        os.environ["ODOMETRIA_DIR"] = str(self.dados)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("usou a rede")):
            odometria.cotar()  # é o que o gancho roda logo depois de instalar
        self.assertFalse((self.dados / "cotacoes.json").exists())
        self.assertEqual(cotacao.situacao({}), "nao_perguntada")

    def test_quem_ja_tinha_plano_continua_buscando(self):
        pro = {"nome": "Pro", "mensalidade_usd": 20}
        self.assertEqual(cotacao.situacao({"plano": pro}), "ligada")
        self.assertEqual(cotacao.situacao({"plano": pro, "cotacao": False}), "desligada")

    def test_plano_estranho_nao_liga_a_rede(self):
        for plano in ("max5", {"mensalidade_usd": 20}, [1]):
            self.assertEqual(cotacao.situacao({"plano": plano}), "nao_perguntada", repr(plano))
        (self.dados / "config.json").write_text('{"plano": "max5"}', "utf-8")
        os.environ["ODOMETRIA_DIR"] = str(self.dados)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("usou a rede")):
            odometria.cotar()  # o gancho
        self.assertFalse((self.dados / "cotacoes.json").exists())
        self.assertTrue(painel.montar(self.dados)["diagnostico"]["cotacao"]["desligada"])

    def test_plano_gravado_sozinho_deixa_a_busca_desligada(self):
        import subprocess
        r = subprocess.run([sys.executable, str(comum.SCRIPTS / "odometria.py"), "config", "--plano", "pro"],
                           capture_output=True, text=True, encoding="utf-8", env=dict(os.environ))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIs(json.loads((self.dados / "config.json").read_text("utf-8"))["cotacao"], False)
        self.assertIn("config --cotacao sim", r.stderr)
        r = subprocess.run([sys.executable, str(comum.SCRIPTS / "odometria.py"), "config", "--plano", "max5"],
                           capture_output=True, text=True, encoding="utf-8", env=dict(os.environ))
        self.assertIs(json.loads((self.dados / "config.json").read_text("utf-8"))["cotacao"], False)  # mantém
        self.assertEqual(cotacao.situacao({"cotacao": True}), "ligada")

    def test_primeira_configuracao_grava_plano_e_cotacao_juntos(self):
        import subprocess
        r = subprocess.run([sys.executable, str(comum.SCRIPTS / "odometria.py"), "config", "--plano", "pro",
                            "--cotacao", "nao"], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ))
        self.assertEqual(r.returncode, 0, r.stderr)
        cfg = json.loads((self.dados / "config.json").read_text("utf-8"))
        self.assertEqual((cfg["plano"]["nome"], cfg["cotacao"]), ("Pro", False))
        r = subprocess.run([sys.executable, str(comum.SCRIPTS / "odometria.py"), "estado"], capture_output=True,
                           text=True, encoding="utf-8", env=dict(os.environ))
        self.assertEqual(json.loads(r.stdout)["cotacao"], "desligada")

    def test_demonstracao_nao_usa_a_rede(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("usou a rede")):
            saida = demo.gerar(self.tmp / "demo.html")
        self.assertIn('"fonte":"simulada"', saida.read_text("utf-8"))

    def test_cotacao_vai_escapada_na_pagina(self):
        (self.dados / "cotacoes.json").write_text(json.dumps({"moedas": {"BRL": {
            "valor": 5, "data": "2026-12-07", "fonte": "</script><script>alert(1)</script>"}}}), "utf-8")
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        self.assertNotIn("</script><script>alert", painel.gerar(self.dados).read_text("utf-8"))


class LinhaDeComando(Base):
    def test_todos_os_comandos_montam(self):
        import subprocess
        script = Path(__file__).resolve().parent.parent / "scripts" / "odometria.py"
        for comando in ("atualizar", "abrir", "demo", "config", "estado", "exportar", "retencao", "tema"):
            r = subprocess.run([sys.executable, "-B", str(script), comando, "--help"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
            self.assertEqual(r.returncode, 0, comando + r.stderr[-300:])


class Retencao(Base):
    def rodar(self, dias):
        import odometria
        odometria.ajustar_retencao(dias)

    def test_muda_so_a_chave_e_guarda_copia(self):
        arq = self.tmp / "claude" / "settings.json"
        arq.parent.mkdir(parents=True, exist_ok=True)
        original = '{"model": "opus", "hooks": {"Stop": []}, "cleanupPeriodDays": 30}'
        arq.write_text(original, "utf-8")
        self.rodar(90)
        self.assertEqual(json.loads(arq.read_text("utf-8")), {"model": "opus", "hooks": {"Stop": []}, "cleanupPeriodDays": 90})
        self.assertEqual((arq.parent / "settings.json.antes-da-odometria").read_text("utf-8"), original)

    def test_arquivo_com_defeito_fica_intacto(self):
        arq = self.tmp / "claude" / "settings.json"
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text('{"model": "opus",}', "utf-8")
        with self.assertRaises(SystemExit):
            self.rodar(90)
        self.assertEqual(arq.read_text("utf-8"), '{"model": "opus",}')

    def test_segunda_vez_nao_apaga_a_copia_original(self):
        arq = self.tmp / "claude" / "settings.json"
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text('{"model": "opus"}', "utf-8")
        self.rodar(90)
        self.rodar(120)
        self.assertEqual((arq.parent / "settings.json.antes-da-odometria").read_text("utf-8"), '{"model": "opus"}')

    def test_nunca_baixa_o_prazo(self):
        arq = self.tmp / "claude" / "settings.json"
        arq.parent.mkdir(parents=True, exist_ok=True)
        arq.write_text('{"cleanupPeriodDays": 120}', "utf-8")
        self.rodar(90)
        self.assertEqual(json.loads(arq.read_text("utf-8"))["cleanupPeriodDays"], 120)

    def test_cria_o_arquivo_se_nao_existe(self):
        self.rodar(90)
        self.assertEqual(json.loads((self.tmp / "claude" / "settings.json").read_text("utf-8")), {"cleanupPeriodDays": 90})


class Agrupamento(Base):
    def areas(self):
        return sorted({(r[1], r[2]) for r in painel.montar(self.dados)["linhas"]})

    def test_raiz_do_repositorio_e_subpasta(self):
        raiz = self.tmp / "meu-repo"
        (raiz / ".git").mkdir(parents=True)
        (raiz / "api" / "src").mkdir(parents=True)
        self.escrever("p/s.jsonl", [resposta(1, uso(), cwd=str(raiz)), resposta(2, uso(), cwd=str(raiz / "api" / "src")),
                                    resposta(3, uso(), cwd=str(raiz / ".claude" / "worktrees" / "x"))])
        self.coletar()
        self.assertEqual(self.areas(), [("meu-repo", ""), ("meu-repo", "api")])

    def test_sem_repositorio_vale_a_pasta_onde_a_sessao_abriu(self):
        casa = Path.home().as_posix()
        self.escrever("p/a.jsonl", [resposta(1, uso(), cwd="/w/curso"),
                                    resposta(2, uso(), cwd="/w/curso/aula1/slides", ts="2026-12-02T10:00:00Z")])
        self.escrever("p/b.jsonl", [resposta(3, uso(), sessao="s2", cwd="/w/curso/aula2")])
        self.escrever("p/c.jsonl", [resposta(4, uso(), sessao="s3", cwd=casa + "/Documents"),
                                    resposta(5, uso(), sessao="s3", cwd=casa + "/Documents/tese", ts="2026-12-02T10:00:00Z")])
        self.coletar()
        self.assertEqual(self.areas(), [("Documents", ""), ("curso", ""), ("curso", "aula1"), ("curso", "aula2"),
                                        ("tese", "")])

    def test_temporario_vai_para_o_projeto_da_sessao(self):
        self.escrever("p/s.jsonl", [resposta(1, uso(), cwd="/w/site"),
                                    resposta(2, uso(), cwd="C:/Users/x/AppData/Local/Temp/claude/abc/scratchpad")])
        self.coletar()
        self.assertEqual(self.areas(), [("site", "")])

    def test_regra_e_cliente_inferido(self):
        for nome in ("ACME", "BETA"):
            (self.tmp / "trab" / "clientes" / nome).mkdir(parents=True)
        (self.dados / "config.json").write_text(json.dumps({
            "inferir_cliente": {"pastas": [str(self.tmp / "trab" / "clientes")]},
            "regras": [{"padrao": "suporte", "area": "Suporte", "sub": "@inferir"}]}), "utf-8")
        toque = [{"type": "tool_use", "input": {"file_path": f"D:\\trab\\clientes\\ACME\\a{i}.txt"}} for i in range(3)]
        mencao = [{"type": "tool_use", "input": {"content": "clientes/BETA/x"}}] * 9
        self.escrever("p/s.jsonl", [resposta(1, uso(), cwd="/w/suporte", content=toque + mencao)])
        self.coletar()
        self.assertEqual(self.areas(), [("Suporte", "ACME")])


class Pagina(Base):
    def test_titulo_nao_escapa_do_script(self):
        self.escrever("p/s.jsonl", [{"type": "ai-title", "sessionId": "s1", "aiTitle": "</script><img src=x>"},
                                    resposta(1, uso())])
        self.coletar()
        html = painel.gerar(self.dados).read_text("utf-8")
        self.assertEqual(len(re.findall("</script>", html)), 1)
        self.assertNotIn("<img", html)

    def test_conferencia_calculada(self):
        custo = coletar.custo(PRECOS, "claude-opus-5-5", "2026-12-01", 100, 200, 1000, 300, 0, 0, None, None)
        self.escrever("p/s.jsonl", [resposta(1, uso()), {"type": "cost-state", "sessionId": "s1", "totalCostUSD": custo * 2,
                                                         "modelUsage": {"claude-opus-5-5[1m]": {"costUSD": custo * 2}}}])
        self.coletar()
        c = painel.montar(self.dados)["conferencia"]
        self.assertAlmostEqual(c["nosso"] / c["deles"], 0.5, places=2)

    def test_demo_marca_dados_simulados_e_nao_usa_a_base_real(self):
        os.environ["ODOMETRIA_DIR"] = str(self.dados)
        try:
            html = demo.gerar().read_text("utf-8")
        finally:
            os.environ.pop("ODOMETRIA_DIR")
        self.assertIn('"demo":true', html)
        self.assertFalse((self.dados / "consumo.db").exists())


class Exportacao(Base):
    def preparar(self):
        for nome in ("cliente-secreto", "outro"):
            (self.tmp / nome / ".git").mkdir(parents=True)
        self.escrever("p/a.jsonl", [
            {"type": "custom-title", "sessionId": "s1", "customTitle": "=HYPERLINK(1) contrato secreto"},
            resposta(1, uso(), cwd=str(self.tmp / "cliente-secreto"), attributionSkill="skill-secreta",
                     attributionPlugin="plugin-secreto", ts="2026-11-30T12:00:00Z"),
            resposta(2, uso(), cwd=str(self.tmp / "outro"), ts="2026-12-02T12:00:00Z")])
        self.coletar()

    def linhas(self, **opcoes):
        arquivo, n = exportar.gerar(self.dados, **opcoes)
        texto = arquivo.read_text("utf-8")
        registros = json.loads(texto) if arquivo.suffix == ".json" else list(csv.DictReader(io.StringIO(texto)))
        self.assertEqual(len(registros), n)
        return texto, registros

    def test_totais_batem_com_a_base_e_o_painel(self):
        self.preparar()
        _, r = self.linhas()
        total = self.consulta("SELECT SUM(custo) FROM chamadas")[0][0]
        self.assertAlmostEqual(sum(float(x["custo_usd"]) for x in r), total, places=6)
        self.assertAlmostEqual(sum(x[10] for x in painel.montar(self.dados)["linhas"]), total, places=4)
        self.assertEqual([x["projeto"] for x in r], ["cliente-secreto", "outro"])

    def test_formula_sai_neutralizada_no_csv_e_intacta_no_json(self):
        self.preparar()
        self.assertTrue(self.linhas()[1][0]["titulo"].startswith("'="))
        self.assertTrue(self.linhas(formato="json")[1][0]["titulo"].startswith("="))

    def test_ocultar_nao_deixa_nome_titulo_nem_caminho(self):
        self.preparar()
        for formato in ("csv", "json"):
            texto, r = self.linhas(formato=formato, ocultar=True)
            for segredo in ("secret", "outro", "HYPERLINK", self.tmp.name, "s1"):
                self.assertNotIn(segredo, texto)
            self.assertNotIn("titulo", r[0])
            self.assertEqual([x["projeto"] for x in r], ["projeto-01", "projeto-02"])

    def test_filtro_de_datas_inclui_os_limites(self):
        self.preparar()
        self.assertEqual([x["data"] for x in self.linhas(desde="2026-12-02", ate="2026-12-02")[1]], ["2026-12-02"])
        self.assertEqual([x["data"] for x in self.linhas(ate="2026-11-30")[1]], ["2026-11-30"])


class Tema(Base):
    def recusa(self, css):
        p = self.dados / "tema.css"
        p.write_text(css, "utf-8")
        return tema.carregar(p)[1]

    def test_padrao_passa(self):
        for modo, cores in tema.PADRAO.items():
            self.assertEqual(tema.legibilidade(cores, modo), [])

    def test_tema_bom_aplica(self):
        self.assertEqual(self.recusa(":root{--fundo:#fffaf0;--texto:#101030;--fonte:Georgia, serif}"), [])
        cores, _ = tema.carregar(self.dados / "tema.css")
        self.assertEqual(cores["claro"]["fundo"], "#fffaf0")
        self.assertEqual(cores["escuro"]["fonte"], "Georgia, serif")

    def test_recusas(self):
        for css in (":root{--texto:#eeeeee}", ":root{--opus:#1f9e7a}", ":root{--fundo:url(http://x/a.png)}",
                    "@import 'http://x';:root{--fundo:#ffffff}", "body{display:none}", ":root{--x:#000000}",
                    ":root{--fonte:x;}</style><script>}", ':root{--fonte:"Foo}', ""):
            self.assertTrue(self.recusa(css), css)

    def test_recusado_volta_ao_padrao(self):
        self.recusa(":root{--texto:#eeeeee}")
        self.assertEqual(tema.carregar(self.dados / "tema.css")[0]["claro"]["texto"], tema.PADRAO["claro"]["texto"])


class Diagnostico(Base):
    def test_estado_de_cada_mes_e_a_prioridade(self):
        hoje = __import__("datetime").date(2026, 12, 9)
        e = painel.estados_dos_meses({"2026-09", "2026-10", "2026-11", "2026-12"}, "2026-10-05",
                                     [["2026-09-20", "2026-10-02"]], hoje)
        self.assertEqual({m: x["estado"] for m, x in e.items()},
                         {"2026-09": "lacuna", "2026-10": "lacuna", "2026-11": "completo", "2026-12": "em_curso"})
        e = painel.estados_dos_meses({"2026-09", "2026-10"}, "2026-10-05", [], hoje)
        self.assertEqual(e["2026-10"], {"estado": "pode_faltar", "desde": "2026-10-05"})
        self.assertEqual(e["2026-12"], {"estado": "em_curso"})  # o mês atual aparece mesmo sem dado

    def test_painel_traz_meses_e_diagnostico(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        d = painel.montar(self.dados)
        atual = __import__("datetime").date.today().isoformat()[:7]
        self.assertEqual(d["meses"][atual]["estado"], "em_curso")
        g = d["diagnostico"]
        self.assertEqual(len(g["coletas"]), 1)
        self.assertTrue(g["primeira_coleta"])
        self.assertEqual(g["retencao"], 30)
        self.assertTrue(g["cotacao"]["desligada"])  # ODOMETRIA_SEM_REDE está ligada nos testes

    def test_config_ilegivel_aparece_como_cotacao_desligada(self):
        os.environ.pop("ODOMETRIA_SEM_REDE", None)
        (self.dados / "config.json").write_text('{"cotacao": true,,}', "utf-8")
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        self.assertTrue(painel.montar(self.dados)["diagnostico"]["cotacao"]["desligada"])

    def test_demonstracao_mostra_os_quatro_estados_sem_caminho_da_maquina(self):
        (self.tmp / "claude").mkdir(exist_ok=True)
        (self.tmp / "claude" / "settings.json").write_text('{"cleanupPeriodDays": 90}', "utf-8")
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("usou a rede")):
            html = demo.gerar(self.tmp / "demo.html").read_text("utf-8")
        d = json.loads(re.search(r"const D = (\{.*?\});\n", html, re.S).group(1))
        self.assertEqual({x["estado"] for x in d["meses"].values()}, {"pode_faltar", "lacuna", "completo", "em_curso"})
        self.assertEqual(d["diagnostico"]["dados"], "~/.odometria")
        self.assertNotIn(str(self.tmp.name), html)
        self.assertEqual(json.loads(d["coleta"]["alertas"]), [])
        self.assertEqual(d["diagnostico"]["retencao"], 30)  # nem a retenção real da máquina

    def test_demonstracao_tem_os_quatro_estados_em_qualquer_dia_do_ano(self):
        # 29/12/2026: a lacuna ia de 28/10 a 01/11, marcava dois meses e nenhum ficava completo
        dt = __import__("datetime")
        for n in range(4 * 366):
            hoje = dt.date(2026, 12, 1) + dt.timedelta(days=n)
            for atraso in range(7):  # a 1.ª chamada inventada nem sempre cai no 1.º dia da janela
                inicio = hoje - dt.timedelta(days=demo.DIAS - atraso)
                meses = {(inicio + dt.timedelta(days=i)).isoformat()[:7] for i in range((hoje - inicio).days + 1)}
                cobertura = (inicio + dt.timedelta(days=3)).isoformat()
                estados = painel.estados_dos_meses(meses, cobertura, [demo.lacuna(hoje)], hoje)
                self.assertEqual({x["estado"] for x in estados.values()},
                                 {"pode_faltar", "lacuna", "completo", "em_curso"}, (hoje, atraso))

    def test_precos_do_usuario_se_juntam_aos_do_plugin(self):
        nova = {"desde": "2026-12-05", "input": 100, "output": 100, "cw5": 100, "cw1h": 100, "read": 100}
        (self.dados / "precos.json").write_text(json.dumps({"modelos": {"claude-opus-5-5": [nova]}}), "utf-8")
        self.escrever("p/s.jsonl", [resposta(1, uso(), ts="2026-12-01T10:00:00Z"),
                                    resposta(2, uso(), ts="2026-12-06T10:00:00Z")])
        self.coletar()
        antes, depois = [r[0] for r in self.consulta("SELECT custo FROM chamadas ORDER BY ts")]
        self.assertIsNotNone(antes)  # o histórico continua com o preço do plugin
        self.assertAlmostEqual(depois, (100 + 200 + 1000 + 300) * 100 / 1e6)
        self.assertGreater(depois, antes)

    def test_vigencia_do_usuario_na_mesma_data_vence(self):
        plugin = comum.precos(self.dados)["modelos"]["claude-opus-5-5"]
        igual = dict(plugin[0], input=plugin[0]["input"] + 1)
        (self.dados / "precos.json").write_text(json.dumps({"modelos": {"claude-opus-5-5": [igual]}}), "utf-8")
        juntas = comum.precos(self.dados)["modelos"]["claude-opus-5-5"]
        self.assertEqual(len(juntas), len(plugin))
        self.assertEqual(juntas[0]["input"], plugin[0]["input"] + 1)

    def test_config_liga_e_desliga_a_cotacao(self):
        import subprocess
        script = str(comum.SCRIPTS / "odometria.py")
        for valor, esperado in (("nao", False), ("sim", True)):
            r = subprocess.run([sys.executable, script, "config", "--cotacao", valor], capture_output=True, text=True,
                               encoding="utf-8", env=dict(os.environ))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIs(json.loads((self.dados / "config.json").read_text("utf-8"))["cotacao"], esperado)

class Robustez(Base):
    def cobertura(self):
        return self.consulta("SELECT valor FROM meta WHERE chave='cobertura_desde'")[0][0]

    def test_cobertura_vai_ate_a_transcricao_mais_antiga(self):
        import datetime as dt, time
        velho = time.time() - 120 * 86400
        os.utime(self.escrever("p/velho.jsonl", [resposta(1, uso())]), (velho, velho))
        self.escrever("p/novo.jsonl", [resposta(2, uso())])
        self.coletar()
        self.assertEqual(self.cobertura(), (dt.date.fromtimestamp(velho) + dt.timedelta(days=1)).isoformat())

    def test_sem_transcricao_antiga_fica_a_retencao(self):
        import datetime as dt
        self.escrever("p/novo.jsonl", [resposta(1, uso())])
        self.coletar()
        self.assertEqual(self.cobertura(), (dt.date.today() - dt.timedelta(days=30)).isoformat())

    def test_cobertura_por_evidencia_vale_uma_vez(self):
        import time
        self.escrever("p/novo.jsonl", [resposta(1, uso())])
        self.coletar()
        antes = self.cobertura()
        velho = time.time() - 300 * 86400  # aparece depois: não prova nada sobre a limpeza já feita
        os.utime(self.escrever("p/copiado.jsonl", [resposta(2, uso())]), (velho, velho))
        self.coletar()
        self.assertEqual(self.cobertura(), antes)

    def test_base_antiga_recalcula_pela_tabela_de_arquivos(self):
        import datetime as dt, time
        velho = time.time() - 90 * 86400
        os.utime(self.escrever("p/velho.jsonl", [resposta(1, uso())]), (velho, velho))
        self.coletar()
        db = coletar.abrir_base(self.dados)
        db.execute("DELETE FROM meta WHERE chave='cobertura_v2'")
        db.execute("UPDATE meta SET valor=? WHERE chave='cobertura_desde'", (dt.date.today().isoformat(),))
        db.commit(); db.close()
        (self.projetos / "p/velho.jsonl").unlink()  # já apagado pela limpeza: a tabela ainda guarda a data
        self.escrever("p/novo.jsonl", [resposta(2, uso())])
        self.coletar()
        self.assertEqual(self.cobertura(), (dt.date.fromtimestamp(velho) + dt.timedelta(days=1)).isoformat())

    def test_subagente_antigo_nao_estende_a_cobertura(self):
        import datetime as dt, time
        velho = time.time() - 200 * 86400  # a limpeza não visita subagents/: sobreviver não prova nada
        os.utime(self.escrever("p/s1/subagents/agent-a.jsonl", [resposta(1, uso())]), (velho, velho))
        self.escrever("p/s1.jsonl", [resposta(2, uso())])
        self.coletar()
        self.assertEqual(self.cobertura(), (dt.date.today() - dt.timedelta(days=30)).isoformat())

    def test_base_da_versao_anterior_avanca_a_cobertura(self):
        import datetime as dt, time
        velho = time.time() - 200 * 86400
        os.utime(self.escrever("p/s1/subagents/agent-a.jsonl", [resposta(1, uso())]), (velho, velho))
        self.escrever("p/s1.jsonl", [resposta(2, uso())])
        self.coletar()
        db = coletar.abrir_base(self.dados)  # como a v1.1 anterior deixava: cobertura recuada pelo subagente
        db.execute("DELETE FROM meta WHERE chave='cobertura_v2'")
        db.execute("UPDATE meta SET valor='2000-01-01' WHERE chave='cobertura_desde'")
        db.commit(); db.close()
        self.coletar()
        self.assertEqual(self.cobertura(), (dt.date.today() - dt.timedelta(days=30)).isoformat())

    def test_fonte_hostil_nao_trava(self):
        import time
        inicio = time.perf_counter()
        self.assertFalse(tema.fonte_valida(("a" + " " * 30 + ",") * 9 + "a !"))
        self.assertLess(time.perf_counter() - inicio, 1)
        for boa in ('system-ui, "Segoe UI", sans-serif', "Georgia, serif", "'Fira Code',monospace"):
            self.assertTrue(tema.fonte_valida(boa), boa)
        self.assertFalse(tema.fonte_valida(",".join(["a"] * 11)))

    def test_linha_estranha_nao_para_a_coleta(self):
        self.escrever("p/s.jsonl", ["[" * 200000, resposta(1, uso(), ts="0001-01-01T00:00:00Z"), resposta(2, uso())])
        self.escrever("p/t.jsonl", [resposta(3, uso(), sessao="s2")])
        self.coletar()
        # as duas chamadas normais entram; o ano 0001 vira linha ruim onde o fuso estoura (Windows) e entra
        # onde ele converte (Linux em UTC): o que importa é que nenhuma das duas linhas para a coleta
        normais = self.consulta("SELECT COUNT(*) FROM chamadas WHERE chave LIKE 'm2%' OR chave LIKE 'm3%'")[0][0]
        self.assertEqual(normais, 2)
        self.assertGreaterEqual(self.consulta("SELECT linhas_ruins FROM coletas")[0][0], 1)  # a aninhada demais

    def test_custo_do_claude_code_em_texto_nao_derruba_o_painel(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        db = coletar.abrir_base(self.dados)
        db.execute("INSERT OR REPLACE INTO custo_claude VALUES('s1', 1, 0, ?)",
                   (json.dumps({"claude-opus-5-5": {"costUSD": "1.5"}}),))
        db.commit(); db.close()
        self.assertIsNone(painel.montar(self.dados)["conferencia"])

class Esquema(Base):
    def test_base_nova_nasce_na_ultima_versao_com_id(self):
        db = coletar.abrir_base(self.dados)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(coletar.MIGRACOES))
        primeiro = coletar.meta(db, "instalacao_id")
        db.close()
        self.assertRegex(primeiro, r"^[0-9a-f]{32}$")
        db = coletar.abrir_base(self.dados)
        self.assertEqual(coletar.meta(db, "instalacao_id"), primeiro)  # sorteado uma vez só
        db.close()

    def test_quem_so_le_nao_espera_a_coleta(self):
        import sqlite3, time
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        outra = sqlite3.connect(self.dados / "consumo.db")
        outra.execute("BEGIN IMMEDIATE")  # como uma coleta longa segurando a escrita
        outra.execute("UPDATE arquivos SET mtime=NULL")
        try:
            inicio = time.perf_counter()
            painel.montar(self.dados)
            self.assertLess(time.perf_counter() - inicio, 5)
        finally:
            outra.rollback(); outra.close()

    def test_base_da_versao_1_ganha_os_indices(self):
        db = coletar.abrir_base(self.dados)
        db.execute("DROP INDEX chamadas_ts"); db.execute("PRAGMA user_version=1"); db.commit(); db.close()
        db = coletar.abrir_base(self.dados)
        indices = {r[1] for r in db.execute("PRAGMA index_list(chamadas)")}
        db.close()
        self.assertTrue({"chamadas_ts", "chamadas_sessao"} <= indices)

    def test_base_antiga_e_migrada_sem_perder_dado(self):
        import sqlite3
        db = sqlite3.connect(self.dados / "consumo.db")  # como a 1.ª versão: coletas sem alertas, user_version 0
        db.execute("CREATE TABLE coletas(ts TEXT, arquivos INTEGER, chamadas INTEGER, novas INTEGER, "
                   "linhas_ruins INTEGER, divergencias INTEGER, sem_preco INTEGER)")
        db.execute("INSERT INTO coletas VALUES('2026-12-01T10:00:00', 1, 2, 2, 0, 0, 0)")
        db.commit(); db.close()
        db = coletar.abrir_base(self.dados)
        self.assertIn("alertas", coletar._colunas(db, "coletas"))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM coletas").fetchone()[0], 1)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(coletar.MIGRACOES))
        db.close()
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()  # a coleta grava em coletas, com a coluna nova
        self.assertEqual(self.consulta("SELECT COUNT(*) FROM coletas")[0][0], 2)

class Recalculo(Base):
    def custo(self):
        return self.consulta("SELECT custo FROM chamadas WHERE chave LIKE 'm1%'")[0][0]

    def test_coleta_sem_novidade_nao_recalcula(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        with mock.patch.object(coletar, "custo_seguro", wraps=coletar.custo_seguro) as espiao:
            self.coletar()
        self.assertEqual(espiao.call_count, 0)

    def test_preco_novo_recalcula_o_historico(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        antes = self.custo()
        plugin = comum.precos(self.dados)["modelos"]["claude-opus-5-5"]
        caro = [dict(v, input=v["input"] * 10, output=v["output"] * 10) for v in plugin]
        (self.dados / "precos.json").write_text(json.dumps({"modelos": {"claude-opus-5-5": caro}}), "utf-8")
        self.coletar()
        self.assertGreater(self.custo(), antes)

    def test_chamada_relida_ganha_custo_novo(self):
        self.escrever("p/s.jsonl", [resposta(1, uso(sai=200))])
        self.coletar()
        antes = self.custo()
        self.escrever("p/s.jsonl", [resposta(1, uso(sai=200)), resposta(1, uso(sai=5000))])  # streaming terminou
        self.coletar()
        self.assertGreater(self.custo(), antes)

def chaves_dos_textos(html):
    """Caminhos das chaves de cada idioma no objeto T da página ({"pt": {"tAjustes", "rotuloMes.lacuna", ...}}).
    Pula strings e templates (com ${...} dentro); chave = identificador logo depois de "{" ou "," seguido de ":"."""
    i = html.index("const T = {") + len("const T = ")
    caminho, ultima, chaves, pilha = [], None, {}, []  # pilha: modos ("{", "`", "${")
    anterior = ""
    while True:
        c = html[i]
        modo = pilha[-1] if pilha else None
        if modo == "`":
            if c == "\\":
                i += 2; continue
            if c == "`":
                pilha.pop()
            elif html.startswith("${", i):
                pilha.append("${"); i += 2; continue
            i += 1; continue
        if c in "\"'":
            fim = i + 1
            while html[fim] != c:
                fim += 2 if html[fim] == "\\" else 1
            i = fim + 1; anterior = c; continue
        if c == "`":
            pilha.append("`"); i += 1; continue
        if c == "{":
            pilha.append("{"); caminho.append(ultima); ultima = None
        elif c == "}":
            if modo == "${":
                pilha.pop(); i += 1; continue
            pilha.pop(); caminho.pop()
            if not pilha:
                break
        elif (c.isalpha() or c == "_") and anterior in "{," and modo == "{":
            fim = i
            while html[fim].isalnum() or html[fim] == "_":
                fim += 1
            resto = html[fim:].lstrip()
            if resto.startswith(":"):
                ultima = html[i:fim]
                nomes = [x for x in caminho[1:] if x] + [ultima]
                if len(nomes) >= 2:
                    chaves.setdefault(nomes[0], set()).add(".".join(nomes[1:]))
            i = fim; anterior = "a"; continue
        if not c.isspace():
            anterior = c
        i += 1
    return chaves


class PrecoEstimado(Base):
    """Modelo novo, ainda fora da tabela, usa o preço do anterior da mesma família e aparece como estimado."""
    DIA = "2026-12-01"

    def tabela(self, **modelos):
        """{modelo: preço de entrada ou lista de (desde, preço)}"""
        linha = lambda desde, v: {"desde": desde, "input": v, "output": v, "cw5": v, "cw1h": v, "read": v}
        return {"modelos": {m.replace("_", "-"): [linha(*x) for x in (v if isinstance(v, list) else [("2000-01-01", v)])]
                            for m, v in modelos.items()}}

    def emprestou(self, precos, modelo, dia=DIA):
        linha, de = coletar.preco_do_dia(precos, modelo, dia)
        return (linha or {}).get("input"), de

    def test_opus_e_sonnet_5_6_tem_preco_proprio(self):
        for modelo in ("claude-opus-5-6", "claude-sonnet-5-6"):
            linha, de = coletar.preco_do_dia(PRECOS, modelo, self.DIA)
            self.assertIsNotNone(linha)
            self.assertIsNone(de)

    def test_usa_o_anterior_mais_proximo_da_mesma_familia(self):
        p = self.tabela(claude_opus_4_8=1, claude_opus_5=2, claude_opus_5_5=3, claude_opus_7=9, claude_sonnet_5_9=8)
        self.assertEqual(self.emprestou(p, "claude-opus-6"), (3, "claude-opus-5-5"))
        self.assertEqual(self.emprestou(p, "claude-opus-5-10"), (3, "claude-opus-5-5"))  # 10 > 5: compara número
        self.assertEqual(self.emprestou(p, "claude-opus-5-1"), (2, "claude-opus-5"))
        self.assertEqual(self.emprestou(p, "claude-opus-5-5"), (3, None))

    def test_nunca_usa_um_mais_novo_nem_outra_familia(self):
        p = self.tabela(claude_opus_4_5=5, claude_sonnet_5=2)
        for modelo in ("claude-opus-4-1", "claude-haiku-9", "claude-novo-9", "outro", "", None):
            self.assertEqual(self.emprestou(p, modelo), (None, None), modelo)

    def test_anterior_sem_preco_no_dia_passa_para_o_seguinte(self):
        p = self.tabela(claude_opus_5=2, claude_opus_5_5=[("2027-01-01", 3)])
        self.assertEqual(self.emprestou(p, "claude-opus-6"), (2, "claude-opus-5"))

    def test_painel_soma_o_estimado_e_diz_de_onde_veio(self):
        self.escrever("p/s.jsonl", [resposta(1, uso(), modelo="claude-opus-5-9"), resposta(2, uso(), modelo="claude-opus-5-6")])
        self.coletar()
        estimado, certo = [x[0] for x in self.consulta("SELECT custo FROM chamadas ORDER BY chave")]
        self.assertEqual(estimado, certo)
        r = painel.montar(self.dados)
        self.assertEqual(r["sem_preco"], [])
        self.assertEqual(r["estimados"], [["claude-opus-5-9", "claude-opus-5-6", None]])
        self.assertEqual(r["indicadores"]["sem_preco"], {})
        self.assertAlmostEqual(r["indicadores"]["cache"]["2026-12"][1], estimado + certo, places=4)

    def test_preco_proprio_do_usuario_vence_a_partir_da_data(self):
        novo = {"desde": "2026-12-05", "input": 50, "output": 50, "cw5": 50, "cw1h": 50, "read": 50}
        (self.dados / "precos.json").write_text(json.dumps({"modelos": {"claude-opus-5-9": [novo]}}), "utf-8")
        self.escrever("p/s.jsonl", [resposta(1, uso(), modelo="claude-opus-5-9"),
                                    resposta(2, uso(), modelo="claude-opus-5-9", ts="2026-12-06T10:00:00Z")])
        self.coletar()
        antes, depois = [x[0] for x in self.consulta("SELECT custo FROM chamadas ORDER BY chave")]
        self.assertGreater(antes, 0)
        self.assertGreater(depois, antes)
        r = painel.montar(self.dados)
        self.assertEqual(r["estimados"], [["claude-opus-5-9", "claude-opus-5-6", "2026-12-05"]])

    def test_pagina_usa_a_data_do_preco_proprio_no_aviso_e_no_diagnostico(self):
        html = (comum.SCRIPTS / "modelo.html").read_text("utf-8")
        self.assertIn("avisar(desde?t.estimadoAte(m,b,dataLonga(desde)):t.estimado(m,b))", html)
        self.assertIn("if(!desde)problemas.push([t.ajEstimado(m,b),t.frSemPreco(m)])", html)

    def test_so_com_preco_proprio_nada_e_estimado(self):
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        self.assertEqual(painel.montar(self.dados)["estimados"], [])

    def test_estimativa_vira_preco_certo_quando_a_tabela_chega(self):
        self.escrever("p/s.jsonl", [resposta(1, uso(), modelo="claude-opus-5-9")])
        self.coletar()
        antes = self.consulta("SELECT custo FROM chamadas")[0][0]
        certo = [dict(PRECOS["modelos"]["claude-opus-5-6"][0], input=40, output=200)]
        (self.dados / "precos.json").write_text(json.dumps({"modelos": {"claude-opus-5-9": certo}}), "utf-8")
        self.coletar()
        self.assertGreater(self.consulta("SELECT custo FROM chamadas")[0][0], antes)
        self.assertEqual(painel.montar(self.dados)["estimados"], [])


class Contrato(Base):
    def setUp(self):
        super().setUp()
        self.html = (comum.SCRIPTS / "modelo.html").read_text("utf-8")

    def test_colunas_da_pagina_sao_as_do_python(self):
        js = json.loads(re.search(r"const COLUNAS = (\[[^\]]*\]);", self.html).group(1))
        self.assertEqual(tuple(js), painel.COLUNAS)
        self.escrever("p/s.jsonl", [resposta(1, uso())])
        self.coletar()
        for linha in painel.montar(self.dados)["linhas"]:
            self.assertEqual(len(linha), len(painel.COLUNAS))

    def test_colunas_das_sessoes_da_pagina_sao_as_do_python(self):
        js = json.loads(re.search(r"const SESSAO_COLUNAS = (\[[^\]]*\]);", self.html).group(1))
        self.assertEqual(tuple(js), painel.SESSAO_COLUNAS)

    def test_portugues_e_ingles_tem_as_mesmas_chaves(self):
        chaves = chaves_dos_textos(self.html)
        self.assertEqual(set(chaves), {"pt", "en"})
        self.assertGreater(len(chaves["pt"]), 100)  # o leitor achou o objeto inteiro
        self.assertEqual(chaves["pt"] - chaves["en"], set(), "falta em inglês")
        self.assertEqual(chaves["en"] - chaves["pt"], set(), "falta em português")

    def test_cada_pedido_da_aba_esta_na_skill(self):
        pt = self.html[self.html.index("const T = {"):self.html.index("\nen:{")]
        skill = (comum.SCRIPTS.parent / "skills" / "painel" / "SKILL.md").read_text("utf-8")
        frases = re.findall(r"\bfr[A-Z]\w*:(?:\w+=>)?[\"`]([^\"`]*)", pt)
        self.assertGreaterEqual(len(frases), 7)
        for frase in frases:
            if frase.startswith("/odometria:"):  # pedido que é outra skill do plugin
                nome = frase.split()[0].split(":")[1]
                self.assertTrue((comum.SCRIPTS.parent / "skills" / nome / "SKILL.md").exists(), frase)
                continue
            fixo = re.split(r"\$\{|…|\d", frase)[0].strip().rstrip(".:").strip()
            self.assertIn(fixo, skill, frase)


class Indicadores(Base):
    """Aba Indicadores: cada número sai do Python, por mês."""

    def montar(self, linhas):
        self.escrever("p/s.jsonl", linhas)
        self.coletar()
        return painel.montar(self.dados)

    def test_destinos_sao_o_modelo_mais_novo_de_cada_familia(self):
        self.assertEqual(indicadores.destinos(PRECOS),
                         ["claude-fable-5-2", "claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"])

    def test_trocar_para_o_proprio_modelo_da_o_custo_real(self):
        r = self.montar([resposta(1, uso(), modelo="claude-opus-5-6", ts="2026-12-01T10:00:00Z"),
                         resposta(2, uso(5, 50, 300000, 2000), modelo="claude-opus-5-6", ts="2026-12-01T11:00:00Z"),  # contexto longo
                         resposta(3, uso(), modelo="claude-sonnet-5-6", ts="2026-12-01T12:00:00Z", isSidechain=True)])
        real = sum(x[0] for x in self.consulta("SELECT custo FROM chamadas"))
        troca = r["indicadores"]["troca"]
        mesmo = [x for x in troca if x[2] == x[3]]
        self.assertEqual({(x[1], x[2]) for x in mesmo},
                         {("principal", "claude-opus-5-6"), ("sub", "claude-sonnet-5-6")})
        for x in mesmo:
            self.assertAlmostEqual(x[4], x[5], places=9)
        self.assertAlmostEqual(sum(x[5] for x in mesmo), real, places=4)
        self.assertEqual(sum(x[6] for x in troca), 3 * len(indicadores.destinos(PRECOS)))

    def test_economia_liquida_e_leitura_menos_escrita(self):
        r = self.montar([resposta(1, uso(100, 200, 50000, 3000, 2000)),
                         resposta(2, uso(5, 50, 300000, 2000), ts="2026-12-01T11:00:00Z")])
        sem, real, poupou, escrita = r["indicadores"]["cache"]["2026-12"]
        self.assertAlmostEqual(sem - real, poupou - escrita, places=4)
        self.assertGreater(poupou, 0)
        self.assertGreater(escrita, 0)
        self.assertAlmostEqual(real, sum(x[0] for x in self.consulta("SELECT custo FROM chamadas")), places=4)

    def test_sem_cache_o_custo_sem_cache_e_o_real(self):
        r = self.montar([resposta(1, uso(100, 200, 0, 0))])
        sem, real, poupou, escrita = r["indicadores"]["cache"]["2026-12"]
        self.assertEqual((poupou, escrita), (0, 0))
        self.assertAlmostEqual(sem, real, places=9)

    def test_chamada_sem_preco_fica_fora_do_cache_e_da_troca(self):
        r = self.montar([resposta(1, uso()), resposta(2, uso(), modelo="claude-novo-9")])
        i = r["indicadores"]
        self.assertEqual(i["sem_preco"], {"2026-12": 1})
        self.assertNotIn("claude-novo-9", {x[2] for x in i["troca"]})
        self.assertEqual(sum(v[3] for v in i["horas"]["2026-12"]), 2)  # o horário conta as duas

    def test_horario_no_fuso_local_e_ano_0001_nao_derruba(self):
        ts = "2026-12-02T15:30:00Z"
        local = indicadores.dt.datetime(2026, 12, 2, 15, 30, tzinfo=indicadores.dt.timezone.utc).astimezone()
        r = self.montar([resposta(1, uso(), ts=ts), resposta(2, uso(), ts="0001-01-01T00:00:00Z")])
        horas = r["indicadores"]["horas"]
        celula = [h for m in horas.values() for h in m if h[:2] == [local.weekday(), local.hour]]
        self.assertEqual(len(celula), 1)
        self.assertIsNone(indicadores.momento("texto torto"))
        self.assertIsNone(indicadores.momento(None))

    def test_sessao_traz_duracao_subagentes_e_cache(self):
        r = self.montar([resposta(1, uso(100, 200, 900, 0), ts="2026-12-01T10:00:00Z"),
                         resposta(2, uso(100, 200, 900, 0), ts="2026-12-01T12:30:00Z", isSidechain=True)])
        s = dict(zip(painel.SESSAO_COLUNAS, r["sessoes"][0]))
        self.assertEqual(len(r["sessoes"][0]), len(painel.SESSAO_COLUNAS))
        self.assertEqual(s["fim"] - s["inicio"], 9000)
        self.assertAlmostEqual(s["usd_sub"], s["usd"] / 2, places=6)
        self.assertEqual((s["lido"], s["entrada"]), (1800, 2000))

    def test_advisor_entra_na_parte_de_subagentes_e_advisor(self):
        u = uso(iterations=[{"type": "advisor_message", "model": "claude-fable-5-2", **uso(10, 20, 0, 0)}])
        r = self.montar([resposta(1, u)])
        s = dict(zip(painel.SESSAO_COLUNAS, r["sessoes"][0]))
        advisor = self.consulta("SELECT custo FROM chamadas WHERE origem = 'advisor'")[0][0]
        self.assertGreater(advisor, 0)
        self.assertAlmostEqual(s["usd_sub"], advisor, places=4)

    def test_sessao_escolhida_leva_as_partes_de_todos_os_meses(self):
        caras = [resposta(i, uso(sai=1000), sessao=f"s{i}", ts="2026-11-10T10:00:00Z") for i in range(50)]
        ponte = [resposta(90, uso(sai=1), sessao="ponte", ts="2026-11-28T10:00:00Z"),
                 resposta(91, uso(sai=5000), sessao="ponte", ts="2026-12-02T10:00:00Z")]
        r = self.montar(caras + ponte)
        meses = {x[0] for x in r["sessoes"] if x[6] == "ponte"}
        self.assertEqual(meses, {"2026-11", "2026-12"})  # novembro vai junto, embora fora das 50 de lá

    def test_json_leva_as_50_sessoes_mais_caras_de_cada_mes(self):
        linhas = [resposta(i, uso(sai=10 * (i + 1)), sessao=f"s{i}", ts=f"2026-{m}-02T10:00:00Z")
                  for m in ("11", "12") for i in range(60)]
        for n, x in enumerate(linhas):
            x["requestId"], x["message"]["id"] = f"r{n}", f"m{n}"
        r = self.montar(linhas)
        meses = Counter(x[0] for x in r["sessoes"])
        self.assertEqual(meses, {"2026-11": 50, "2026-12": 50})
        self.assertEqual(min(x[5] for x in r["sessoes"]), 1)
        self.assertNotIn("s0", {x[6] for x in r["sessoes"]})  # a mais barata ficou de fora


class Ritmo(unittest.TestCase):
    HOJE = indicadores.dt.date(2026, 12, 10)  # dezembro tem 31 dias: faltam 21
    COMPLETO = {"2026-11": {"estado": "completo"}}

    def test_projecao_usa_os_7_dias_ate_ontem_com_zero_nos_dias_sem_uso(self):
        por_dia = {"2026-12-01": 100, "2026-12-03": 14, "2026-12-09": 56, "2026-12-10": 1000}
        r = indicadores.ritmo(por_dia, self.HOJE, {}, None)
        self.assertEqual(r["acumulado"], 1170)
        self.assertEqual(r["dias_media"], 7)
        self.assertAlmostEqual(r["media"], 10)  # 3 a 9: (14 + 56) / 7; hoje não entra
        self.assertAlmostEqual(r["projecao"], 1170 + 10 * 21)
        self.assertNotIn("vezes", r)
        self.assertNotIn("variacao", r)

    def test_vezes_a_mensalidade_e_comparacao_com_mes_anterior_completo(self):
        por_dia = {"2026-11-05": 300, "2026-12-05": 70}
        r = indicadores.ritmo(por_dia, self.HOJE, self.COMPLETO, 100)
        self.assertAlmostEqual(r["vezes"], round(r["projecao"] / 100, 2))
        self.assertAlmostEqual(r["media_anterior"], 10)  # 300 / 30 dias de novembro
        self.assertAlmostEqual(r["variacao"], 0)

    def test_sem_comparacao_se_o_mes_anterior_nao_esta_completo_ou_zerado(self):
        r = indicadores.ritmo({"2026-11-05": 300, "2026-12-05": 70}, self.HOJE,
                              {"2026-11": {"estado": "pode_faltar"}}, None)
        self.assertNotIn("variacao", r)
        r = indicadores.ritmo({"2026-12-05": 70}, self.HOJE, self.COMPLETO, None)
        self.assertNotIn("variacao", r)

    def test_base_que_comeca_dentro_da_janela_usa_so_os_dias_desde_o_inicio(self):
        r = indicadores.ritmo({"2026-12-08": 30, "2026-12-09": 10}, self.HOJE, {}, None)
        self.assertEqual(r["dias_media"], 2)
        self.assertAlmostEqual(r["media"], 20)

    def test_primeiro_dia_de_uso_e_hoje_nao_projeta(self):
        r = indicadores.ritmo({"2026-12-10": 5}, self.HOJE, {}, None)
        self.assertEqual(r["acumulado"], 5)
        self.assertNotIn("projecao", r)


POSIX = unittest.skipUnless(os.name == "posix", "permissão de arquivo só em Linux e macOS")


class Permissoes(Base):
    @POSIX
    def test_pasta_criada_pelo_plugin_fica_so_do_dono(self):
        os.environ["ODOMETRIA_DIR"] = str(self.tmp / "nova" / "dados")
        self.assertEqual(comum.pasta_dados().stat().st_mode & 0o777, 0o700)

    @POSIX
    def test_pasta_escolhida_pela_pessoa_nao_muda(self):
        escolhida = self.tmp / "escolhida"
        escolhida.mkdir(mode=0o755)
        os.chmod(escolhida, 0o755)
        os.environ["ODOMETRIA_DIR"] = str(escolhida)
        comum.pasta_dados()
        self.assertEqual(escolhida.stat().st_mode & 0o777, 0o755)

    @POSIX
    def test_base_e_log_ficam_so_do_dono(self):
        for nome in ("consumo.db", "coleta.log"):
            (self.dados / nome).touch()
            os.chmod(self.dados / nome, 0o644)
        coletar.abrir_base(self.dados).close()
        for nome in ("consumo.db", "coleta.log"):
            self.assertEqual((self.dados / nome).stat().st_mode & 0o777, 0o600, nome)

    @POSIX
    def test_gravacao_mantem_a_permissao_do_arquivo(self):
        alvo = self.tmp / "settings.json"
        alvo.write_text("{}", "utf-8")
        os.chmod(alvo, 0o644)
        comum.gravar_atomico(alvo, '{"a": 1}')
        self.assertEqual(alvo.stat().st_mode & 0o777, 0o644)

    def test_gravacao_mantem_o_link_simbolico(self):
        real = self.tmp / "dotfiles" / "settings.json"
        real.parent.mkdir()
        real.write_text("{}", "utf-8")
        link = self.tmp / "settings.json"
        try:
            link.symlink_to(real)
        except (OSError, NotImplementedError):
            self.skipTest("sem permissão para criar link simbólico")
        comum.gravar_atomico(link, '{"a": 1}')
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.read_text("utf-8"), '{"a": 1}')

A = ":root{--fundo:#fffaf0;--texto:#101030}"
B = ":root{--fundo:#f0f8ff;--texto:#102010}"


class TrocaDeTema(Base):
    def tema(self, css=None):
        p = self.dados / "tema.css"
        if css is None:
            return p.read_text("utf-8") if p.exists() else None
        p.write_text(css, "utf-8")

    def backup(self):
        p = self.dados / "tema.anterior.css"
        return p.read_text("utf-8") if p.exists() else None

    def test_desistir_volta_o_tema_de_antes(self):
        self.tema(A)
        self.assertEqual(tema.guardar(self.dados)[0], 0)
        self.tema(B)
        self.assertEqual(tema.desistir(self.dados)[0], 0)
        self.assertEqual((self.tema(), self.backup()), (A, None))

    def test_desistir_sem_tema_antes_volta_ao_padrao(self):
        tema.guardar(self.dados)
        self.assertEqual(self.backup(), "")
        self.tema(B)
        tema.desistir(self.dados)
        self.assertEqual((self.tema(), self.backup()), (None, None))

    def test_aprovar_mantem_o_novo_e_apaga_o_guardado(self):
        self.tema(A)
        tema.guardar(self.dados)
        self.tema(B)
        self.assertEqual(tema.aprovar(self.dados)[0], 0)
        self.assertEqual((self.tema(), self.backup()), (B, None))

    def test_aprovar_recusa_tema_ilegivel(self):
        tema.guardar(self.dados)
        self.tema(":root{--texto:#eeeeee}")
        self.assertEqual(tema.aprovar(self.dados)[0], 1)
        self.assertEqual(self.backup(), "")

    def test_conversa_que_caiu_nao_perde_nada_sem_perguntar(self):
        self.tema(A)
        tema.guardar(self.dados)
        self.tema(B)  # a conversa cai aqui, sem aprovar nem desistir
        codigo, msg = tema.guardar(self.dados)
        self.assertEqual(codigo, 2)
        self.assertIn("PENDENTE", msg)
        self.assertIn("#f0f8ff", msg)
        self.assertIn("#fffaf0", msg)
        self.assertEqual((self.tema(), self.backup()), (B, A))

    def test_pessoa_escolhe_o_anterior_ou_o_atual(self):
        self.tema(A)
        tema.guardar(self.dados)
        self.tema(B)
        self.assertEqual(tema.guardar(self.dados, "anterior")[0], 0)
        self.assertEqual(self.backup(), A)
        self.assertEqual(tema.guardar(self.dados, "atual")[0], 0)
        self.assertEqual(self.backup(), B)

    def test_sem_tema_css_e_com_guardado_escolher_atual_e_o_padrao(self):
        self.tema(A)
        tema.guardar(self.dados)
        (self.dados / "tema.css").unlink()  # a pessoa apagou o tema à mão
        self.assertIn("tema padrão", tema.guardar(self.dados)[1])
        tema.guardar(self.dados, "atual")
        self.tema(B)
        tema.desistir(self.dados)
        self.assertEqual((self.tema(), self.backup()), (None, None))

    def test_voltar_ao_padrao_apaga_os_dois(self):
        self.tema(A)
        tema.guardar(self.dados)
        self.tema(B)
        tema.padrao(self.dados)
        self.assertEqual((self.tema(), self.backup()), (None, None))
        self.assertEqual(tema.desistir(self.dados)[0], 1)  # nada a desfazer, e nada muda
        self.assertIsNone(self.tema())

    def test_segunda_troca_na_mesma_conversa_tem_volta(self):
        self.tema(A)
        tema.guardar(self.dados)
        self.tema(B)
        tema.desistir(self.dados)
        self.assertEqual(tema.guardar(self.dados)[0], 0)  # nova troca: guarda de novo
        self.tema(":root{--fundo:#fff0f5;--texto:#101030}")
        tema.desistir(self.dados)
        self.assertEqual((self.tema(), self.backup()), (A, None))

    def test_linha_de_comando(self):
        import subprocess
        script = str(comum.SCRIPTS / "odometria.py")
        rodar = lambda *a: subprocess.run([sys.executable, script, "tema", *a], capture_output=True, text=True,
                                          encoding="utf-8", env=dict(os.environ))
        self.tema(A)
        self.assertEqual(rodar("--guardar").returncode, 0)
        self.assertEqual(rodar("--guardar").returncode, 2)
        self.assertNotEqual(rodar("--manter", "atual").returncode, 0)
        self.assertEqual(rodar("--desistir").returncode, 0)
        self.assertEqual((self.tema(), self.backup()), (A, None))

class Esquecer(Base):
    def setUp(self):
        super().setUp()
        self.alvo = self.escrever("w-segredo/aaaaaaaa-1111.jsonl", [
            {"type": "custom-title", "sessionId": "aaaaaaaa-1111", "customTitle": "assunto segredo"},
            resposta(1, uso(), sessao="aaaaaaaa-1111", cwd="/w/segredo")])
        self.escrever("w-livre/bbbbbbbb-2222.jsonl", [resposta(2, uso(), sessao="bbbbbbbb-2222", cwd="/w/livre")])
        self.coletar()

    def cwds(self):
        return sorted(r[0] for r in self.consulta("SELECT cwd FROM chamadas"))

    def esquecer(self, **alvo):
        plano = esquecer.planejar(self.dados, **alvo)
        self.assertTrue(esquecer.apagar(self.dados, plano["blocos"]))
        self.coletar()
        return plano

    def reler_tudo(self):
        with mock.patch.object(coletar, "VERSAO_LEITOR", "outra"):
            self.coletar()

    def sem_rastro(self, palavra="segredo"):
        saida = painel.gerar(self.dados)
        arquivo, _ = exportar.gerar(self.dados, saida=self.tmp / "e.csv")
        for f in [saida, arquivo, *self.dados.glob("consumo.db*")]:
            self.assertNotIn(palavra.encode(), f.read_bytes(), f.name)

    def test_planejar_nao_muda_nada(self):
        plano = esquecer.planejar(self.dados, pasta="/w/segredo")
        self.assertEqual((plano["chamadas"], plano["sessoes"]), (1, 1))
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo"])

    def test_pasta_apagada_nao_volta(self):
        self.esquecer(pasta="/w/segredo/")
        self.assertEqual(self.cwds(), ["/w/livre"])
        self.sem_rastro()
        os.utime(self.alvo, (1, 2_000_000_000))  # transcrição mexida: é relida
        self.coletar()
        self.reler_tudo()
        self.assertEqual(self.cwds(), ["/w/livre"])
        self.sem_rastro()

    def test_subpasta_nova_nao_e_registrada(self):
        self.esquecer(pasta="/w/segredo")
        self.escrever("w-segredo-sub/cccccccc-3333.jsonl", [
            {"type": "ai-title", "sessionId": "cccccccc-3333", "aiTitle": "outro segredo"},
            resposta(3, uso(), sessao="cccccccc-3333", cwd="/w/segredo/sub")])
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre"])
        self.sem_rastro()

    def test_pasta_vizinha_com_o_mesmo_comeco_fica(self):
        self.escrever("v/dddddddd-4444.jsonl", [resposta(4, uso(), sessao="dddddddd-4444", cwd="/w/segredo2")])
        self.coletar()
        self.esquecer(pasta="/w/segredo")
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo2"])

    def test_sessao_pelo_comeco_do_id_e_pelo_titulo(self):
        for alvo in ("aaaaaaaa", "Assunto Segredo"):
            self.assertEqual(esquecer.planejar(self.dados, sessao=alvo)["blocos"], [("sessao", "aaaaaaaa-1111")])
        self.esquecer(sessao="aaaaaaaa")
        self.reler_tudo()
        self.assertEqual(self.cwds(), ["/w/livre"])
        self.sem_rastro("assunto segredo")

    def test_projeto_de_regra_leva_as_pastas_dele(self):
        regra = {"padrao": "/w/(segredo)", "area": "Clientes", "sub": r"\1"}
        (self.dados / "config.json").write_text(json.dumps({"regras": [regra]}), "utf-8")
        plano = self.esquecer(projeto="Clientes/segredo")
        self.assertEqual(plano["blocos"], [("arvore", "/w/segredo")])
        self.assertEqual(self.cwds(), ["/w/livre"])

    def test_projeto_de_pasta_mae_nao_leva_os_filhos_de_outro_projeto(self):
        self.escrever("w/eeeeeeee-5555.jsonl", [resposta(5, uso(), sessao="eeeeeeee-5555", cwd="/w/mae")])
        self.escrever("f/ffffffff-6666.jsonl", [resposta(6, uso(), sessao="ffffffff-6666", cwd="/w/mae/filho")])
        regra = {"padrao": "/w/mae/filho", "area": "Outro"}
        (self.dados / "config.json").write_text(json.dumps({"regras": [regra]}), "utf-8")
        self.coletar()
        plano = self.esquecer(projeto="mae")
        self.assertEqual(plano["blocos"], [("exata", "/w/mae")])
        self.assertIn("/w/mae/filho", self.cwds())
        self.assertNotIn("/w/mae", self.cwds())

    def test_sessao_mista_perde_titulo_e_contador_e_mantem_o_resto(self):
        sessao = "99999999-7777"
        self.escrever(f"m/{sessao}.jsonl", [
            {"type": "custom-title", "sessionId": sessao, "customTitle": "mistura segredo"},
            {"type": "cost-state", "sessionId": sessao, "totalCostUSD": 1, "modelUsage": {}},
            resposta(7, uso(), sessao=sessao, cwd="/w/livre")])
        # o subagente, lido antes do arquivo principal, é o único que passou pela pasta esquecida
        self.escrever(f"m/{sessao}/subagents/agent-1.jsonl", [resposta(8, uso(), sessao=sessao, cwd="/w/segredo")])
        self.coletar()
        self.esquecer(pasta="/w/segredo")
        self.reler_tudo()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/livre"])
        self.assertEqual(self.consulta(f"SELECT * FROM custo_claude WHERE sessao='{sessao}'"), [])
        self.assertEqual(self.consulta(f"SELECT * FROM sessoes WHERE sessao='{sessao}'"), [])
        self.sem_rastro()

    def test_sessao_mista_nova_depois_do_bloqueio(self):
        self.esquecer(pasta="/w/segredo")
        sessao = "88888888-7777"
        self.escrever(f"m/{sessao}.jsonl", [
            {"type": "custom-title", "sessionId": sessao, "customTitle": "mistura segredo"},
            {"type": "cost-state", "sessionId": sessao, "totalCostUSD": 1, "modelUsage": {}},
            resposta(9, uso(), sessao=sessao, cwd="/w/livre")])
        self.escrever(f"m/{sessao}/subagents/agent-1.jsonl", [resposta(10, uso(), sessao=sessao, cwd="/w/segredo")])
        self.coletar()  # o bloqueio desta sessão só é descoberto no meio da coleta
        self.assertEqual(self.consulta(f"SELECT * FROM custo_claude WHERE sessao='{sessao}'"), [])
        self.assertEqual(self.consulta(f"SELECT * FROM sessoes WHERE sessao='{sessao}'"), [])
        self.sem_rastro()

    def test_arquivo_sem_cwd_na_pasta_esquecida_nao_grava_o_caminho(self):
        self.escrever("w-segredo/aaaaaaaa-1111/subagents/workflows/wf_1/journal.jsonl", [{"type": "result"}])
        self.coletar()
        self.esquecer(pasta="/w/segredo")
        self.reler_tudo()
        self.sem_rastro()

    def test_copia_em_outra_sessao_nao_traz_de_volta(self):
        copia = [{"type": "custom-title", "sessionId": "cccccccc-3333", "customTitle": "fork segredo"},
                 resposta(1, uso(), sessao="cccccccc-3333", cwd="/w/livre", ts="2026-12-02T10:00:00Z")]
        self.escrever("w-livre/cccccccc-3333.jsonl", copia)
        self.coletar()
        self.esquecer(sessao="aaaaaaaa-1111")
        self.reler_tudo()
        self.assertEqual(self.cwds(), ["/w/livre"])
        self.sem_rastro()
        self.escrever("w-livre/dddddddd-4444.jsonl", [resposta(1, uso(), sessao="dddddddd-4444", cwd="/w/livre")])
        self.coletar()  # cópia que só aparece depois
        self.assertEqual(self.cwds(), ["/w/livre"])

    def test_voltar_traz_tambem_o_que_foi_barrado_como_copia(self):
        self.esquecer(sessao="aaaaaaaa-1111")
        esquecer.voltar(self.dados, sessao="aaaaaaaa-1111")
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo"])

    def test_projeto_nao_leva_outra_pasta_da_mesma_sessao(self):
        s = "eeeeeeee-5555"
        temp = "/x/Temp/claude/abc/scratchpad"
        linhas = [resposta(20, uso(), sessao=s, cwd="/w/p"), resposta(21, uso(), sessao=s, cwd="/w/p"),
                  resposta(22, uso(), sessao=s, cwd="/w/q"), resposta(23, uso(), sessao=s, cwd=temp)]
        self.escrever(f"p/{s}.jsonl", linhas)
        self.coletar()
        self.esquecer(projeto="p")
        self.reler_tudo()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/q", "/w/segredo"])
        self.escrever(f"p/{s}.jsonl", linhas + [resposta(24, uso(), sessao=s, cwd="/w/q")])
        self.coletar()
        self.assertEqual(self.cwds().count("/w/q"), 2)

    def test_temporario_de_sessao_toda_esquecida_vai_junto(self):
        temp = "/x/Temp/claude/abc/scratchpad"
        self.escrever("w-segredo/aaaaaaaa-1111/subagents/agent-1.jsonl",
                      [resposta(30, uso(), sessao="aaaaaaaa-1111", cwd=temp)])
        self.coletar()
        self.esquecer(pasta="/w/segredo")
        self.reler_tudo()
        self.assertEqual(self.cwds(), ["/w/livre"])
        s = "99999999-0000"  # sessão nova, com o temporário num arquivo separado
        self.escrever(f"n/{s}.jsonl", [resposta(31, uso(), sessao=s, cwd="/w/segredo")])
        self.escrever(f"n/{s}/subagents/agent-1.jsonl", [resposta(32, uso(), sessao=s, cwd=temp)])
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre"])
        self.escrever(f"n/{s}/subagents/agent-2.jsonl", [resposta(33, uso(), sessao=s, cwd=temp)])
        self.coletar()  # só o temporário é novo nesta coleta
        self.assertEqual(self.cwds(), ["/w/livre"])

    def test_copia_de_transcricao_ja_apagada_nao_volta(self):
        self.alvo.unlink()  # a limpeza do Claude Code já levou o original: só a base sabe o que ele tinha
        self.esquecer(sessao="aaaaaaaa-1111")
        self.escrever("w-livre/cccccccc-3333.jsonl",
                      [resposta(1, uso(), sessao="cccccccc-3333", cwd="/w/livre")])
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre"])

    def test_copia_de_chamada_que_nunca_entrou_na_base_nao_volta(self):
        self.esquecer(sessao="aaaaaaaa-1111")
        novo = self.escrever("w-segredo/aaaaaaaa-1111/subagents/agent-1.jsonl",
                             [resposta(60, uso(), sessao="aaaaaaaa-1111", cwd="/w/segredo")])
        self.coletar()  # barrada na entrada
        novo.unlink()
        self.escrever("w-livre/cccccccc-3333.jsonl",
                      [resposta(60, uso(), sessao="cccccccc-3333", cwd="/w/livre")])
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre"])

    def test_previa_conta_o_temporario(self):
        self.escrever("w-segredo/aaaaaaaa-1111/subagents/agent-1.jsonl",
                      [resposta(61, uso(), sessao="aaaaaaaa-1111", cwd="/x/Temp/claude/abc/scratchpad")])
        self.coletar()
        self.assertEqual(esquecer.planejar(self.dados, pasta="/w/segredo")["chamadas"], 2)

    def test_temporario_de_sessao_que_tem_pasta_livre_na_base_fica(self):
        temp, s = "/x/Temp/claude/abc/scratchpad", "66666666-9999"
        self.escrever(f"m/{s}.jsonl", [resposta(62, uso(), sessao=s, cwd="/w/livre")])
        self.coletar()
        self.esquecer(pasta="/w/segredo")
        self.escrever(f"m/{s}/subagents/agent-1.jsonl", [resposta(63, uso(), sessao=s, cwd="/w/segredo")])
        self.coletar()  # nesta coleta só se vê a pasta esquecida
        self.escrever(f"m/{s}/subagents/agent-2.jsonl", [resposta(64, uso(), sessao=s, cwd=temp)])
        self.coletar()
        self.assertIn(temp, self.cwds())

    def test_sessao_que_volta_a_pasta_livre_recupera_o_temporario(self):
        temp, s = "/x/Temp/claude/abc/scratchpad", "aaaaaaaa-1111"
        self.esquecer(pasta="/w/segredo")
        self.escrever(f"w-segredo/{s}/subagents/agent-1.jsonl",
                      [resposta(65, uso(), sessao=s, cwd="/w/outra"), resposta(66, uso(), sessao=s, cwd=temp)])
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/outra", temp])

    def test_pasta_livre_sem_chamada_desfaz_o_temporario_de_vez(self):
        temp, s = "/x/Temp/claude/abc/scratchpad", "aaaaaaaa-1111"
        self.esquecer(pasta="/w/segredo")
        self.escrever(f"w-segredo/{s}/subagents/agent-1.jsonl",
                      [{"type": "user", "sessionId": s, "cwd": "/w/outra"}])
        self.coletar()
        self.escrever(f"w-segredo/{s}/subagents/agent-2.jsonl", [resposta(67, uso(), sessao=s, cwd=temp)])
        self.coletar()
        self.assertIn(temp, self.cwds())

    def par_no_temporario(self):
        """Projeto "p" numa sessão que também passou por outro: o temporário dela vira um bloqueio de par."""
        temp, s = "/x/Temp/claude/abc/scratchpad", "eeeeeeee-5555"
        self.escrever(f"p/{s}.jsonl", [resposta(20, uso(), sessao=s, cwd="/w/p"),
                                       resposta(21, uso(), sessao=s, cwd="/w/p"),
                                       resposta(22, uso(), sessao=s, cwd="/w/q"),
                                       resposta(23, uso(), sessao=s, cwd=temp)])
        self.coletar()
        self.assertIn(("par", f"{s}|{temp}"), self.esquecer(projeto="p")["blocos"])
        self.assertNotIn(temp, self.cwds())
        return temp, s

    def test_voltar_a_sessao_tira_o_par(self):
        temp, s = self.par_no_temporario()
        self.assertGreater(esquecer.voltar(self.dados, sessao=s), 0)
        self.coletar()
        self.assertIn(temp, self.cwds())
        self.assertNotIn("/w/p", self.cwds())  # o pedido sobre a pasta continua

    def test_voltar_tudo_tira_o_par(self):
        temp, _ = self.par_no_temporario()
        esquecer.voltar(self.dados, tudo=True)
        self.coletar()
        self.assertIn(temp, self.cwds())
        self.assertIn("/w/p", self.cwds())

    def duas_pastas_esquecidas(self):
        """A sessão "aaaa" some com o temporário dela; outra pasta é esquecida à parte."""
        temp, s = "/x/Temp/claude/abc/scratchpad", "aaaaaaaa-1111"
        self.escrever(f"w-segredo/{s}/subagents/agent-1.jsonl", [resposta(70, uso(), sessao=s, cwd=temp)])
        self.escrever("o/cccccccc-3333.jsonl", [resposta(71, uso(), sessao="cccccccc-3333", cwd="/w/outra")])
        self.coletar()
        self.esquecer(pasta="/w/segredo")
        self.esquecer(pasta="/w/outra")
        return temp, s

    def test_voltar_uma_pasta_nao_traz_o_temporario_de_outra(self):
        temp, _ = self.duas_pastas_esquecidas()
        self.alvo.unlink()  # sem o principal, a releitura não tem como refazer a marca
        esquecer.voltar(self.dados, pasta="/w/outra")
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/outra"])

    def test_voltar_a_pasta_traz_o_temporario_mesmo_depois_de_a_sessao_voltar(self):
        temp, s = self.duas_pastas_esquecidas()
        self.escrever(f"w-segredo/{s}/subagents/agent-2.jsonl", [resposta(72, uso(), sessao=s, cwd="/w/nova")])
        self.coletar()
        esquecer.voltar(self.dados, pasta="/w/segredo")
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/nova", "/w/segredo", temp])

    def test_voltar_a_pasta_traz_o_temporario_dela_sem_o_principal(self):
        temp, _ = self.duas_pastas_esquecidas()
        self.alvo.unlink()
        esquecer.voltar(self.dados, pasta="/w/segredo")
        self.coletar()
        self.assertIn(temp, self.cwds())

    def test_linha_de_comando_anuncia_o_cliente(self):
        cliente, ler = self.cliente_inferido()
        self.escrever("s/ffffffff-6666.jsonl",
                      [resposta(40, uso(), sessao="ffffffff-6666", cwd="/w/suporte", content=ler)])
        self.coletar()
        import subprocess
        r = subprocess.run([sys.executable, str(comum.SCRIPTS / "odometria.py"), "esquecer", "--pasta",
                            cliente.as_posix()], capture_output=True, text=True, encoding="utf-8", env=dict(os.environ))
        self.assertIn("perdem o nome do cliente segredo", r.stdout)

    def test_voltar_tudo_nao_deixa_marca(self):
        temp, s = self.duas_pastas_esquecidas()
        self.escrever(f"w-segredo/{s}/subagents/agent-2.jsonl", [resposta(72, uso(), sessao=s, cwd="/w/nova")])
        self.coletar()
        esquecer.voltar(self.dados, tudo=True)
        self.assertEqual(self.consulta("SELECT * FROM bloqueios"), [])
        self.coletar()
        self.assertIn(temp, self.cwds())

    def test_previa_anuncia_o_cliente_que_sai(self):
        cliente, ler = self.cliente_inferido()
        self.escrever("s/ffffffff-6666.jsonl",
                      [resposta(40, uso(), sessao="ffffffff-6666", cwd="/w/suporte", content=ler)])
        self.coletar()
        self.assertEqual(esquecer.planejar(self.dados, pasta=cliente.as_posix())["clientes"], [("segredo", 1)])
        self.assertEqual(esquecer.planejar(self.dados, pasta="/w/livre")["clientes"], [])

    def test_previa_anuncia_o_cliente_de_sessao_mista(self):
        cliente, ler = self.cliente_inferido()
        s = "ffffffff-6666"
        self.escrever(f"s/{s}.jsonl", [resposta(40, uso(), sessao=s, cwd="/w/suporte", content=ler),
                                       resposta(41, uso(), sessao=s, cwd="/w/segredo")])
        self.coletar()
        self.assertEqual(esquecer.planejar(self.dados, pasta="/w/segredo")["clientes"], [("segredo", 1)])
        self.assertEqual(esquecer.planejar(self.dados, sessao=s)["clientes"], [])  # não sobra chamada dela

    def test_projeto_pelo_subprojeto_exige_a_area(self):
        regra = {"padrao": "/w/(segredo)", "area": "Clientes", "sub": r"\1"}
        (self.dados / "config.json").write_text(json.dumps({"regras": [regra]}), "utf-8")
        with self.assertRaises(esquecer.Recusa):
            esquecer.planejar(self.dados, projeto="segredo")
        self.assertEqual(esquecer.planejar(self.dados, projeto="Clientes")["chamadas"], 1)

    def test_projeto_pasta_pessoal_nao_leva_a_arvore(self):
        casa = Path.home().as_posix()
        self.escrever("c/cccccccc-3333.jsonl", [resposta(73, uso(), sessao="cccccccc-3333", cwd=casa)])
        self.coletar()
        blocos = esquecer.planejar(self.dados, projeto="(pasta pessoal)")["blocos"]
        self.assertEqual([t for t, _ in blocos], ["exata"])

    def test_esquecer_o_fork_nao_tira_o_titulo_da_original(self):
        self.escrever("w-livre/cccccccc-3333.jsonl", [
            resposta(1, uso(), sessao="cccccccc-3333", cwd="/w/livre", ts="2026-12-02T10:00:00Z"),
            resposta(80, uso(), sessao="cccccccc-3333", cwd="/w/livre")])
        self.coletar()
        self.esquecer(sessao="cccccccc-3333")
        self.reler_tudo()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo"])  # só a chamada própria do fork saiu
        self.assertEqual(self.consulta("SELECT titulo FROM sessoes WHERE sessao='aaaaaaaa-1111'"),
                         [("assunto segredo",)])

    def test_projeto_de_uma_sessao_nao_barra_o_trabalho_dela_em_outro(self):
        """O projeto decidido pela sessão (cliente inferido, pasta temporária) vale só onde ela estava."""
        _, ler = self.cliente_inferido()
        temp, s = "/x/Temp/claude/abc/scratchpad", "ffffffff-6666"
        self.escrever(f"s/{s}.jsonl", [resposta(40, uso(), sessao=s, cwd="/w/suporte", content=ler),
                                       resposta(41, uso(), sessao=s, cwd=temp)])
        self.coletar()
        plano = self.esquecer(projeto="Suporte/segredo")
        self.assertEqual({b[0] for b in plano["blocos"]}, {"par"})
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo"])
        self.escrever(f"s/{s}/subagents/agent-1.jsonl", [resposta(42, uso(), sessao=s, cwd=temp + "/novo")])
        self.coletar()  # o temporário novo continua sendo do que foi esquecido
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo"])
        self.escrever(f"s/{s}/subagents/agent-2.jsonl", [resposta(43, uso(), sessao=s, cwd="/w/outro")])
        self.coletar()  # a sessão retomada em outro projeto
        self.assertEqual(self.cwds(), ["/w/livre", "/w/outro", "/w/segredo"])
        esquecer.voltar(self.dados, sessao=s)
        self.coletar()
        self.assertIn("/w/suporte", self.cwds())

    def test_projeto_de_pasta_que_so_guarda_outras_nao_barra_projeto_novo(self):
        self.escrever("d/cccccccc-3333.jsonl", [resposta(90, uso(), sessao="cccccccc-3333", cwd="/w/dev")])
        self.coletar()
        self.assertEqual(self.esquecer(projeto="dev")["blocos"], [("exata", "/w/dev")])
        self.escrever("d/dddddddd-4444.jsonl", [resposta(91, uso(), sessao="dddddddd-4444", cwd="/w/dev/novo")])
        self.coletar()
        self.assertIn("/w/dev/novo", self.cwds())
        self.assertNotIn("/w/dev", self.cwds())
        self.assertEqual(esquecer.planejar(self.dados, pasta="/w/dev")["blocos"], [("arvore", "/w/dev")])

    def test_projeto_pasta_src_de_um_repositorio_leva_as_subpastas(self):
        self.escrever("r/cccccccc-3333.jsonl", [resposta(92, uso(), sessao="cccccccc-3333", cwd="/w/proj/src")])
        self.coletar()
        db = coletar.abrir_base(self.dados)
        db.execute("UPDATE pastas SET raiz='/w/proj' WHERE cwd='/w/proj/src'")
        db.commit()
        db.close()
        self.assertEqual(esquecer.planejar(self.dados, projeto="proj/src")["blocos"], [("arvore", "/w/proj/src")])

    def test_cliente_de_mesmo_nome_em_outra_raiz(self):
        """Esquecer clientes/segredo: o homônimo de outra raiz continua, e não faz descobrir o esquecido."""
        cliente, ler = self.cliente_inferido()
        outro = self.tmp / "antigos" / "Segredo"
        outro.mkdir(parents=True)
        cfg = json.loads((self.dados / "config.json").read_text("utf-8"))
        cfg["inferir_cliente"]["pastas"].append(outro.parent.as_posix())
        (self.dados / "config.json").write_text(json.dumps(cfg), "utf-8")
        ler_outro = [{"type": "tool_use", "name": "Read", "input": {"file_path": f"{outro.as_posix()}/a{i}.txt"}}
                     for i in range(3)]
        for n, conteudo in ((1, ler), (2, ler_outro)):
            self.escrever(f"s/ffffffff-000{n}.jsonl",
                          [resposta(40 + n, uso(), sessao=f"ffffffff-000{n}", cwd="/w/suporte", content=conteudo)])
        self.coletar()
        self.assertEqual(len([r for r in self.consulta("SELECT clientes FROM sessoes") if "egredo" in r[0]]), 2)
        self.esquecer(pasta=cliente.as_posix())
        self.reler_tudo()
        com_nome = self.consulta("SELECT sessao FROM sessoes WHERE clientes LIKE '%egredo%'")
        self.assertEqual(com_nome, [("ffffffff-0002",)])

    def ramificada(self, original, fork, cwd_fork="/w/copia"):
        """Como o Claude Code grava um fork: mesma chamada e mesmo horário, e a sessão de origem na linha copiada."""
        self.escrever(f"r/{original}.jsonl", [
            {"type": "custom-title", "sessionId": original, "customTitle": "titulo original"},
            resposta(100, uso(), sessao=original, cwd="/w/original")])
        self.escrever(f"r/{fork}.jsonl", [
            {"type": "custom-title", "sessionId": fork, "customTitle": "titulo do fork"},
            resposta(100, uso(), sessao=fork, cwd=cwd_fork, requestSessionId=original),
            resposta(101, uso(), sessao=fork, cwd=cwd_fork)])

    def so_da_ramificada(self):
        base = self.consulta("SELECT sessao, cwd FROM chamadas WHERE cwd NOT IN ('/w/livre', '/w/segredo') ORDER BY 1")
        return base, [t for (t,) in self.consulta("SELECT titulo FROM sessoes WHERE titulo LIKE 'titulo%'")]

    ORDENS = (("11111111-aaaa", "22222222-bbbb"), ("22222222-bbbb", "11111111-aaaa"))  # quem é lido antes

    def test_esquecer_original_ou_fork_nao_depende_da_ordem(self):
        for original, fork in self.ORDENS:
            for alvo in (original, fork):
                with self.subTest(original_primeiro=original < fork, esquece="fork" if alvo == fork else "original"):
                    self.tearDown()
                    self.setUp()
                    self.ramificada(original, fork)
                    self.coletar()
                    self.assertEqual(self.so_da_ramificada()[0],
                                     sorted([(original, "/w/original"), (fork, "/w/copia")]))
                    self.esquecer(sessao=alvo)
                    self.reler_tudo()
                    if alvo == fork:  # a original fica inteira
                        esperado = [(original, "/w/original")], ["titulo original"]
                    else:  # o trecho em comum sai também do fork, que perde o título; o que é só dele fica
                        esperado = [(fork, "/w/copia")], []
                    self.assertEqual(self.so_da_ramificada(), esperado)

    def test_pasta_do_fork_esquecida_nao_leva_a_chamada_da_original(self):
        for original, fork in self.ORDENS:
            with self.subTest(original_primeiro=original < fork):
                self.tearDown()
                self.setUp()
                self.esquecer(pasta="/w/segredo")
                self.ramificada(original, fork, cwd_fork="/w/segredo/copia")
                self.coletar()  # as duas aparecem na mesma coleta, com a pasta já bloqueada
                self.assertEqual(self.so_da_ramificada(), ([(original, "/w/original")], ["titulo original"]))

    def test_base_antiga_com_a_chamada_no_nome_do_fork_e_corrigida(self):
        for original, fork in self.ORDENS:
            with self.subTest(original_primeiro=original < fork):
                self.tearDown()
                self.setUp()
                self.ramificada(original, fork)
                self.coletar()
                db = coletar.abrir_base(self.dados)
                db.execute("UPDATE chamadas SET sessao=?, cwd='/w/copia' WHERE chave='m100|r100'", (fork,))
                db.commit()
                db.close()
                self.reler_tudo()
                self.assertEqual([s for s, _ in self.so_da_ramificada()[0]], sorted([original, fork]))

    def sem_a_marca(self, original, fork):
        """Cópia de versão antiga do Claude Code: não diz de que sessão veio."""
        self.ramificada(original, fork)
        p = self.projetos / f"r/{fork}.jsonl"
        linhas = [json.loads(x) for x in p.read_text("utf-8").splitlines()]
        self.escrever(f"r/{fork}.jsonl", [{k: v for k, v in x.items() if k != "requestSessionId"} for x in linhas])

    def test_copia_sem_origem_nao_toma_a_chamada(self):
        for original, fork in self.ORDENS:
            for sem_original in (False, True):
                with self.subTest(original_primeiro=original < fork, transcricao_apagada=sem_original):
                    self.tearDown()
                    self.setUp()
                    self.sem_a_marca(original, fork)
                    copia = self.projetos / f"r/{fork}.jsonl"
                    guardada = copia.read_text("utf-8")
                    copia.unlink()
                    self.coletar()  # a original entra antes, como no uso real
                    copia.write_text(guardada, "utf-8")
                    if sem_original:
                        (self.projetos / f"r/{original}.jsonl").unlink()
                    self.reler_tudo()  # a releitura da atualização
                    self.assertEqual(self.so_da_ramificada()[0],
                                     sorted([(original, "/w/original"), (fork, "/w/copia")]))
                    self.esquecer(sessao=fork)
                    self.reler_tudo()
                    self.assertEqual(self.so_da_ramificada(), ([(original, "/w/original")], ["titulo original"]))

    def test_projeto_com_regra_de_sessao_nao_leva_as_outras_sessoes(self):
        regra = {"padrao": "/rascunho", "area": "@sessao"}
        (self.dados / "config.json").write_text(json.dumps({"regras": [regra]}), "utf-8")
        for n, s, projeto in ((110, "cccccccc-3333", "p"), (120, "dddddddd-4444", "q")):
            self.escrever(f"{projeto}/{s}.jsonl", [resposta(n, uso(), sessao=s, cwd=f"/w/{projeto}"),
                                                   resposta(n + 1, uso(), sessao=s, cwd="/rascunho")])
        self.escrever("n/sem.jsonl", [resposta(130, uso(), sessao=None, cwd="/w/livre")])  # linha sem sessão
        self.coletar()
        self.esquecer(projeto="p")
        self.assertEqual(self.consulta("SELECT sessao FROM chamadas WHERE cwd='/rascunho'"), [("dddddddd-4444",)])

    def test_id_com_meio_emoji_nao_para_a_coleta(self):
        self.esquecer(pasta="/w/segredo")
        linha = resposta(130, uso(), sessao="aaaaaaaa-1111", cwd="/w/segredo")
        linha["message"]["id"] = "\ud83d"
        self.escrever("w-segredo/aaaaaaaa-1111/subagents/agent-1.jsonl", [linha])
        self.assertIsNotNone(self.coletar())
        self.assertEqual(self.cwds(), ["/w/livre"])

    def test_sessao_vazia_e_recusada(self):
        self.assertEqual(len(self.consulta("SELECT 1 FROM sessoes")), 1)
        db = coletar.abrir_base(self.dados)
        db.execute("DELETE FROM sessoes")  # sobra uma só sessão, sem título: o vazio a escolheria
        db.execute("DELETE FROM chamadas WHERE cwd='/w/livre'")
        db.commit()
        db.close()
        for vazio in ("", "  "):
            with self.assertRaises(esquecer.Recusa):
                esquecer.planejar(self.dados, sessao=vazio)

    def test_voltar_a_sessao_nao_libera_a_copia_do_que_a_pasta_ainda_cobre(self):
        self.esquecer(sessao="aaaaaaaa-1111")
        self.esquecer(pasta="/w/segredo")
        self.alvo.unlink()
        esquecer.voltar(self.dados, sessao="aaaaaaaa-1111")
        self.escrever("w-livre/cccccccc-3333.jsonl", [resposta(1, uso(), sessao="cccccccc-3333", cwd="/w/livre")])
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre"])

    def test_cliente_sai_mesmo_com_a_raiz_fora_do_ar(self):
        cliente, ler = self.cliente_inferido()
        self.escrever("s/ffffffff-6666.jsonl",
                      [resposta(40, uso(), sessao="ffffffff-6666", cwd="/w/suporte", content=ler)])
        self.coletar()
        cliente.parent.rename(self.tmp / "desconectado")
        self.assertEqual(self.esquecer(pasta=cliente.as_posix())["clientes"], [("segredo", 1)])
        self.assertEqual(self.clientes(), [])

    def test_linha_de_comando_coleta_antes_da_previa(self):
        import subprocess
        (self.tmp / "claude").mkdir()
        self.escrever("n/cccccccc-3333.jsonl", [resposta(140, uso(), sessao="cccccccc-3333", cwd="/w/segredo")])
        shutil.copytree(self.projetos, self.tmp / "claude" / "projects")
        rodar = lambda: subprocess.run([sys.executable, str(comum.SCRIPTS / "odometria.py"), "esquecer", "--pasta",
                                        "/w/segredo"], capture_output=True, text=True, encoding="utf-8",
                                       env=dict(os.environ))
        self.assertIn("Chamadas a apagar: 2, de 2", rodar().stdout)
        (self.dados / "coleta.lock").write_text("")
        self.assertNotEqual(rodar().returncode, 0)

    def test_coletor_antigo_nao_consegue_gravar(self):
        """Uma janela aberta antes da atualização segue com o coletor 1.2.0, que não conhece os bloqueios."""
        for sql in ("INSERT OR REPLACE INTO arquivos VALUES('x',1,1,'{}',0,0,0,0)",  # os dois que ele faz
                    "INSERT INTO coletas VALUES('x',0,0,0,0,0,0,'[]')"):
            with self.assertRaises(sqlite3.OperationalError, msg=sql):
                self.consulta(sql)

    def cliente_inferido(self):
        cliente = self.tmp / "clientes" / "segredo"
        cliente.mkdir(parents=True)
        cfg = {"inferir_cliente": {"pastas": [(self.tmp / "clientes").as_posix()]},
               "regras": [{"padrao": "/w/suporte", "area": "Suporte", "sub": "@inferir"}]}
        (self.dados / "config.json").write_text(json.dumps(cfg), "utf-8")
        ler = [{"type": "tool_use", "name": "Read", "input": {"file_path": f"{cliente.as_posix()}/a{i}.txt"}}
               for i in range(3)]
        return cliente, ler

    def clientes(self):
        return [r[0] for r in self.consulta("SELECT clientes FROM sessoes") if "segredo" in r[0]]

    def test_pasta_de_cliente_inferido_sai_da_base_e_do_painel(self):
        cliente, ler = self.cliente_inferido()
        self.escrever("s/ffffffff-6666.jsonl",
                      [resposta(40, uso(), sessao="ffffffff-6666", cwd="/w/suporte", content=ler)])
        self.coletar()
        self.assertTrue(self.clientes())
        self.esquecer(pasta=cliente.as_posix())
        self.reler_tudo()
        self.assertEqual(self.clientes(), [])
        self.assertIn("/w/suporte", self.cwds())

    def test_sessao_mista_nao_guarda_toques(self):
        cliente, ler = self.cliente_inferido()
        self.esquecer(pasta="/w/segredo")
        s = "77777777-8888"
        self.escrever(f"m/{s}.jsonl", [resposta(50, uso(), sessao=s, cwd="/w/suporte", content=ler)])
        self.coletar()  # o principal entra antes de a sessão tocar o esquecido
        self.escrever(f"m/{s}/subagents/agent-1.jsonl", [resposta(51, uso(), sessao=s, cwd="/w/segredo")])
        self.coletar()
        self.assertEqual(self.clientes(), [])
        self.assertEqual([r for r in self.consulta("SELECT toques FROM arquivos") if s in r[0]], [])

    def test_voltar_a_registrar(self):
        self.esquecer(pasta="/w/segredo")
        self.assertGreater(esquecer.voltar(self.dados, pasta="/w/segredo"), 0)
        self.coletar()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo"])
        self.assertEqual(self.consulta("SELECT titulo FROM sessoes WHERE sessao='aaaaaaaa-1111'"),
                         [("assunto segredo",)])
        self.assertEqual(esquecer.voltar(self.dados, pasta="/w/segredo"), 0)

    def test_pedido_que_nao_da_para_atender(self):
        for alvo in ({"pasta": "/"}, {"pasta": ""}, {"pasta": "C:/"}, {"sessao": "nada"}, {"projeto": "nada"}, {"projeto": ""}):
            with self.assertRaises(esquecer.Recusa, msg=alvo):
                esquecer.planejar(self.dados, **alvo)

    def test_coleta_em_andamento_nao_muda_nada(self):
        (self.dados / "coleta.lock").write_text("")
        self.assertFalse(esquecer.apagar(self.dados, [("arvore", "/w/segredo")]))
        (self.dados / "coleta.lock").unlink()
        self.assertEqual(self.cwds(), ["/w/livre", "/w/segredo"])

    def test_esquecido_recente_nao_vira_coletor_atrasado(self):
        # o que sobrou é antigo (igual à data da última chamada); só o esquecido tem arquivo novo
        ts = 1_796_119_200  # 2026-12-01T10:00:00Z
        os.utime(self.projetos / "w-livre/bbbbbbbb-2222.jsonl", (ts, ts))
        self.esquecer(pasta="/w/segredo")
        os.utime(self.alvo, (1, 2_000_000_000))
        for _ in range(2):  # na 1.ª o arquivo é relido; na 2.ª, pulado
            self.coletar()
            alertas = self.consulta("SELECT alertas FROM coletas ORDER BY rowid DESC LIMIT 1")[0][0]
            self.assertNotIn("coletor_atrasado", alertas)

    def test_linha_de_comando_so_apaga_com_confirmar(self):
        import subprocess
        (self.tmp / "claude").mkdir()
        shutil.copytree(self.projetos, self.tmp / "claude" / "projects")
        rodar = lambda *a: subprocess.run([sys.executable, str(comum.SCRIPTS / "odometria.py"), "esquecer", *a],
                                          capture_output=True, text=True, encoding="utf-8", env=dict(os.environ))
        r = rodar("--pasta", "/w/segredo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Nada foi apagado", r.stdout)
        self.assertIn("perdem o título", r.stdout)
        self.assertIn("cópia dessas chamadas", r.stdout)
        self.assertEqual(len(self.cwds()), 2)
        r = rodar("--pasta", "/w/segredo", "--confirmar")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.cwds(), ["/w/livre"])
        self.assertNotEqual(rodar("--tudo").returncode, 0)
        self.assertEqual(rodar("--tudo", "--voltar").returncode, 0)


class AvisoDePython(Base):
    """O gancho síncrono do SessionStart: o único que consegue mostrar mensagem à pessoa."""

    def rodar(self):
        import subprocess
        bash = shutil.which("bash")
        if not bash or "system32" in bash.lower():  # o bash do WSL não é o que o Claude Code usa
            git = shutil.which("git")
            bash = git and str(Path(git).resolve().parent.parent / "bin" / "bash.exe")
        if not bash or not Path(bash).exists():
            self.skipTest("sem bash")
        ganchos = comum.ler_json(comum.SCRIPTS.parent / "hooks" / "hooks.json", None)["hooks"]["SessionStart"]
        sincronos = [h for g in ganchos for h in g["hooks"] if not h.get("async")]
        self.assertEqual(len(sincronos), 1)
        env = dict(os.environ, PATH=str(self.tmp / "vazio"), ODOMETRIA_DIR=self.dados.as_posix())
        return subprocess.run([bash, "-c", sincronos[0]["command"]], capture_output=True, text=True,
                              encoding="utf-8", env=env)

    def test_sem_python_avisa(self):
        r = self.rodar()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Python", json.loads(r.stdout)["systemMessage"])

    def test_com_base_nao_procura_python(self):
        (self.dados / "consumo.db").write_bytes(b"")
        r = self.rodar()
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
