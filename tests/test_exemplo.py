"""O livro de exemplo/ importa, valida e todas as abas do painel abrem."""

from __future__ import annotations

import sys
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import pytest

ROOT = Path(__file__).resolve().parent.parent
ABAS = ["Resumo", "Ciclo", "Planejamento", "Gastos", "Receitas", "Contas",
        "Lancar", "Pendencias", "Simulador", "Buscar", "Importar"]


def test_usa_dados_de_teste(data_dir):
    from app.paths import DATA

    assert DATA == data_dir.resolve(), "os testes nunca podem tocar a pasta de dados real"


def test_build_gera_imported(ledger):
    assert (ledger.parent / "imported.beancount").exists()


def test_livro_valido(ledger):
    from beancount import loader

    _, errors, _ = loader.load_file(str(ledger))
    assert not errors, "\n".join(str(e) for e in errors[:5])


@pytest.fixture(scope="module")
def client(ledger):
    from fava.application import create_app

    sys.path.insert(0, str(ROOT))  # para o Fava achar a extensão app.fava_resumo
    app = create_app([ledger])
    app.testing = True
    return app.test_client()


@pytest.fixture(scope="module")
def base(client):
    r = client.get("/")
    assert r.status_code == 302
    return r.headers["Location"].split("/extension/")[0]


@pytest.mark.parametrize("aba", ABAS)
def test_aba_abre(client, base, aba):
    r = client.get(f"{base}/extension/{aba}/")
    assert r.status_code == 200, f"{aba}: HTTP {r.status_code}"
    assert b"Traceback" not in r.data


@pytest.mark.parametrize("aba", ABAS)
def test_js_da_aba(client, base, aba):
    r = client.get(f"{base}/extension_js_module/{aba}.js")
    assert r.status_code == 200


def test_previa_do_planejamento(client, base):
    r = client.post(f"{base}/extension/Planejamento/simular", json={})
    assert r.status_code == 200


def test_importar_responde_com_pendencias(client, base):
    arquivo = (BytesIO(b"nao,reconhecido\n1,2\n"), "teste-importar.csv")
    r = client.post(f"{base}/extension/Importar/enviar", data={"files": arquivo}, content_type="multipart/form-data")
    try:
        assert r.status_code == 200
        j = r.get_json()
        assert j["ok"] is True
        assert isinstance(j["pendencias"], int)
    finally:
        client.post(f"{base}/extension/Importar/descartar", json={"nome": "teste-importar.csv"})


CORA_CSV = """Data,Transação,Tipo Transação,Identificação,Valor
05/03/2030,Transf Pix enviada,DÉBITO,FORNECEDOR TESTE,-10.00
05/03/2030,Transf Pix enviada,DÉBITO,FORNECEDOR TESTE,-10.00
06/03/2030,Transf Pix enviada,DÉBITO,SO NO CSV TESTE,-7.00
"""
CORA_OFX = """OFXHEADER:100
<OFX><BANKACCTFROM><ACCTID>99999999</ACCTID></BANKACCTFROM><BANKTRANLIST>
<DTSTART>20300301000000[-3:BRT]</DTSTART><DTEND>20300305000000[-3:BRT]</DTEND>
<STMTTRN><DTPOSTED>20300305000000[-3:BRT]</DTPOSTED><TRNAMT>-10.00</TRNAMT><FITID>a</FITID>
<MEMO>Transf Pix enviada - FORNECEDOR TESTE - ***.000.000-**</MEMO></STMTTRN>
<STMTTRN><DTPOSTED>20300305000000[-3:BRT]</DTPOSTED><TRNAMT>-10.00</TRNAMT><FITID>b</FITID>
<MEMO>Transf Pix enviada - FORNECEDOR TESTE - ***.000.000-**</MEMO></STMTTRN>
</BANKTRANLIST></OFX>
"""


def test_cora_csv_e_ofx_nao_duplicam(ledger, data_dir, monkeypatch):
    from app import parsers
    from app.build import build

    conf = {"99999999": {"conta": "Assets:Cora:PJ", "tipo": "cora_pj", "pasta": "cora-pj"}}
    monkeypatch.setattr(parsers, "ofx_config", lambda: conf)
    pasta = data_dir / "statements" / "cora-pj"
    pasta.mkdir(parents=True, exist_ok=True)
    arquivos = [pasta / "2030-03-01_a_2030-03-06.csv", pasta / "2030-03-01_a_2030-03-05.ofx"]
    arquivos[0].write_text(CORA_CSV)
    arquivos[1].write_text(CORA_OFX)
    try:
        build(verbose=False)
        linhas = (ledger.parent / "imported.beancount").read_text().splitlines()
        fornecedor = [x for x in linhas if x.startswith("2030-03-05") and "FORNECEDOR TESTE" in x]
        assert len(fornecedor) == 2, "dois Pix iguais no mesmo dia continuam dois, sem dobrar entre CSV e OFX"
        assert all("***.000.000-**" in x for x in fornecedor), "o texto do OFX é o que fica"
        assert sum(x.startswith("2030-03-06") and "SO NO CSV TESTE" in x for x in linhas) == 1
    finally:
        for f in arquivos:
            f.unlink()
        build(verbose=False)


INTER_CSV = '"Data","Lançamento","Categoria","Tipo","Valor"\n'


def _inter(*compras):
    return INTER_CSV + "".join(f'"{d}","LOJA TESTE","OUTROS","Compra à vista","R$ {v}"\n' for d, v in compras)


@pytest.fixture
def cartao_inter(tmp_path, monkeypatch):
    """inbox/ e statements/inter-cartao/ temporárias, com a fatura de outubro/2030 já guardada."""
    import functools

    from app import organize as org

    for nome, d in (("INBOX", tmp_path / "inbox"), ("STATEMENTS", tmp_path / "statements")):
        d.mkdir()
        monkeypatch.setattr(org, nome, d)
    monkeypatch.setattr(org, "DATA", tmp_path)
    from app import nfse
    monkeypatch.setattr(nfse, "NOTAS", tmp_path / "notas")
    pasta = tmp_path / "statements" / "inter-cartao"
    pasta.mkdir()
    guardada = pasta / "fatura_2030-10.csv"
    guardada.write_text(_inter(("10/09/2030", "10,00"), ("20/09/2030", "20,00")))
    fonte = {"inter_card": "Liabilities:Teste", "inter_card_csv": "Liabilities:Teste"}
    return tmp_path / "inbox", guardada, functools.partial(org.organize, fonte, verbose=False)


@pytest.mark.parametrize("nome, compras", [
    ("inter-from-2030-10-01-to-2030-11-30.csv", [("08/10/2030", "5,00")]),  # período no nome
    ("fatura-inter-2030-10.csv", [("10/09/2030", "10,00"), ("29/11/2030", "5,00")]),  # compra depois do vencimento
    ("fatura-inter-2030-10.csv", [("01/10/2030", "5,00")]),  # nada em comum com a guardada
])
def test_inter_arquivo_que_nao_e_a_fatura_fica_na_inbox(cartao_inter, nome, compras):
    inbox, guardada, organize = cartao_inter
    antes = guardada.read_text()
    (inbox / nome).write_text(_inter(*compras))
    rep = organize()
    assert rep["unknown"] == [nome] and not rep["apagado"]
    assert (inbox / nome).exists() and guardada.read_text() == antes


def test_inter_fatura_reexportada_substitui_a_antiga(cartao_inter):
    import os

    inbox, guardada, organize = cartao_inter
    os.utime(guardada, (1, 1))
    nova = _inter(("10/09/2030", "10,00"), ("20/09/2030", "20,00"), ("25/09/2030", "30,00"))
    (inbox / "fatura-inter-2030-10-2.csv").write_text(nova)
    rep = organize()
    assert not rep["unknown"] and not list(inbox.iterdir())
    assert [f.name for f in guardada.parent.iterdir()] == ["fatura_2030-10.csv"] and guardada.read_text() == nova


def test_inter_poda_nao_apaga_fatura_sem_nada_em_comum(cartao_inter):
    _, guardada, organize = cartao_inter
    outra = guardada.with_name("fatura_2030-10_v2.csv")
    outra.write_text(_inter(("01/10/2030", "5,00")))
    organize()
    assert guardada.exists() and outra.exists()


def _nubank(tmp_path, monkeypatch, ext, linhas):
    from app import parsers

    if ext == "csv":
        f = tmp_path / "Nubank_2099-01-14.csv"
        f.write_text("date,title,amount\n" + "".join(f'{d},{t},"{v}"\n' for d, t, v in linhas))
        return parsers.parse_nubank_card(f, "Liabilities:Teste")
    conf = {"777": {"conta": "Liabilities:Teste", "cartao": True, "pasta": "nubank-cartao"}}
    monkeypatch.setattr(parsers, "ofx_config", lambda: conf)
    f = tmp_path / "Nubank_2099-01-14.ofx"
    f.write_text("OFXHEADER:100\n<OFX><ACCTID>777</ACCTID><DTSTART>20981207</DTSTART><DTEND>20990107</DTEND>" + "".join(
        f"<STMTTRN><DTPOSTED>{d.replace('-', '')}</DTPOSTED><TRNAMT>-{v.replace(',', '.')}</TRNAMT><FITID>x</FITID>"
        f"<MEMO>{t}</MEMO></STMTTRN>" for d, t, v in linhas) + "</OFX>")
    return parsers.parse_ofx(f)


@pytest.mark.parametrize("ext", ["csv", "ofx"])
@pytest.mark.parametrize("linhas, futura", [
    ([("2098-12-25", "Loja - Parcela 2/6", "50,00")], True),
    ([("2020-12-25", "Loja - Parcela 2/6", "50,00")], False),  # já cobrada, mesmo só com parcelas
    ([("2098-12-25", "Loja - Parcela 2/6", "50,00"), ("2098-12-26", "Mercado", "10,00")], False),
])
def test_nubank_parcela_e_fatura_futura(tmp_path, monkeypatch, ext, linhas, futura):
    p = _nubank(tmp_path, monkeypatch, ext, linhas)
    assert p.txns[0].meta["parcela"] == "2/6" and p.txns[0].desc == "Loja - Parcela 2/6"
    assert bool(p.meta.get("futura")) is futura


@pytest.mark.parametrize("ext", ["csv", "ofx"])
def test_nubank_saldo_da_fatura_anterior_nao_e_gasto(tmp_path, monkeypatch, ext):
    """Fatura paga em atraso: o saldo anterior já está no livro; a multa é gasto novo."""
    p = _nubank(tmp_path, monkeypatch, ext, [
        ("2020-12-14", "Valor pendente do mês anterior", "500,00"),
        ("2020-12-15", "Multa por fatura atrasada", "10,00"),
    ])
    assert [(t.desc, str(t.amount)) for t in p.txns] == [("Multa por fatura atrasada", "-10.00")]


@pytest.mark.parametrize("com_segunda", [False, True])
def test_nubank_previsao_nao_duplica_parcelas(com_segunda):
    from datetime import date

    from beancount.parser import parser

    from app.forecast import forecast

    texto = ""
    for d, n, v in [("2030-11-10", 1, "50.01"), ("2030-12-09", 2, "50.00")][:2 if com_segunda else 1]:
        texto += (f'{d} * "Loja - Parcela {n}/6"\n  parcela: "{n}/6"\n'
                  f"  Expenses:Teste  {v} BRL\n  Liabilities:Teste  -{v} BRL\n\n")
    fc = forecast(parser.parse_string(texto)[0], date(2030, 12, 30) if com_segunda else date(2030, 11, 30))
    assert [p["parcela"] for p in fc["parcelas"]] == [f"{n}/6" for n in range(3 if com_segunda else 2, 7)]
    assert {p["desc"] for p in fc["parcelas"]} == {"Loja"}


def test_previsao_nao_repete_extras_antigos():
    from datetime import date
    from decimal import Decimal

    from beancount.parser import parser

    from app.forecast import forecast

    texto = ""
    for mes in ("08", "09", "10"):
        texto += (f'2030-{mes}-02 * "Salário"\n  Assets:Banco  1100 BRL\n  Income:Trabalho:Teste  -1000 BRL\n'
                  f'  Income:Trabalho:Teste:Extra  -100 BRL\n\n'
                  f'2030-{mes}-03 * "Mercado"\n  Expenses:Variaveis:Mercado  10 BRL\n  Assets:Banco  -10 BRL\n\n')
    cfg = {"receitas": {"Income:Trabalho:Teste": {"modo": "fixo", "valor": 1000}},
           "extras_receita": [{"fonte": "Income:Trabalho:Teste", "mes": "2030-12", "valor": 500}]}
    fc = forecast(parser.parse_string(texto)[0], date(2030, 11, 30), cfg=cfg)
    assert [t["rec"] for t in fc["totals"][:2]] == [Decimal(1500), Decimal(1000)]


def test_assinatura_anual_so_no_mes_da_renovacao(tmp_path, monkeypatch):
    from datetime import date
    from decimal import Decimal

    from beancount.parser import parser

    from app import assinaturas as ass
    from app.forecast import forecast

    monkeypatch.setattr(ass, "CONFIG", tmp_path / "assinaturas.yaml")
    texto = "".join(f'2030-11-15 * "Pix enviado - {n}"\n  Expenses:Fixas:Assinaturas  {v} BRL\n  Assets:Banco  -{v} BRL\n\n'
                    for n, v in (("Dominio Teste", 30), ("Streaming Teste", 25)))
    entries = parser.parse_string(texto)[0]
    hoje = date(2030, 11, 30)
    subs = {s["key"]: s for s in ass.detectar(entries, hoje)}
    assert set(subs) == {"dominio", "streaming"}, "duas assinaturas pagas por Pix não podem ter a mesma chave"

    ass.cancelar("outra", "Outra", hoje)
    ass.marcar_anual("dominio", "Dominio Teste", date(2031, 10, 20))
    assert "outra" in ass.load()["canceladas"], "marcar como anual não apaga as canceladas"
    subs = ass.detectar(entries, hoje)
    assert ass.mensal(subs) == {"Expenses:Fixas:Assinaturas": Decimal(25)}
    datas = [c["date"] for c in ass.cobrancas(subs, hoje, date(2032, 12, 31)) if c["key"] == "dominio"]
    assert datas == [date(2031, 10, 20), date(2032, 10, 20)]
    fc = forecast(entries, hoje, horizon=12, cfg={})
    por_mes = fc["per_account"]["Expenses:Fixas:Assinaturas"]
    assert por_mes[(2031, 9)] == Decimal(25) and por_mes[(2031, 10)] == Decimal(55)
    tarde = {s["key"]: s for s in ass.detectar(entries, date(2031, 6, 1))}
    assert tarde["dominio"]["status"] == "ativa" and tarde["streaming"]["status"] == "parada"

    ass.marcar_mensal("dominio")
    assert ass.mensal(ass.detectar(entries, hoje)) == {"Expenses:Fixas:Assinaturas": Decimal(55)}


DEMO_CHECK = f"""
import os, shutil, sys
sys.path.insert(0, {str(ROOT)!r})
shutil.rmtree("/tmp/finance-demo", ignore_errors=True)  # começa limpo, como uma instância nova da Vercel
import demo
c = demo.app.test_client()
b = "/" + {quote("finanças-exemplo")!r}
assert c.post(b + "/extension/Lancar/lancar", json={{}}).status_code == 403
assert c.post(b + "/extension/Planejamento/salvar", json={{}}).status_code == 403
assert c.post(b + "/extension/Planejamento/simular", json={{}}).status_code == 200
r = c.get(b + "/extension/Resumo/")
assert r.status_code == 200 and "Demonstração".encode() in r.data
assert b'property="og:image" content="https://finance-demo.iagobragas.com.br/og.jpg"' in r.data
og = c.get("/og.jpg")
assert og.status_code == 200 and og.mimetype == "image/jpeg"
"""


def test_demo_somente_leitura():
    # demo.py (entrada da Vercel) define o próprio FINANCE_DATA, então roda em outro processo
    import os
    import subprocess

    env = {k: v for k, v in os.environ.items() if k != "FINANCE_DATA"}
    r = subprocess.run([sys.executable, "-c", DEMO_CHECK], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
