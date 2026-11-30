"""Importação a partir das exportações em CSV do Microsoft Lists (nomes de coluna da tela,
números e datas no formato regional) — SUPERUS e ASAP."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from sim import database
from sim.importacao_asap import importar as importar_asap
from sim.importacao_legado import importar as importar_superus
from sim.leitura_listas import ler_lista
from sim.models import AsapBM, AsapCentroCusto, SuperusBMMensal, SuperusBMSemanal, SuperusCentroCusto


def _csv(pasta, nome, texto):
    (pasta / nome).write_text(texto.strip() + "\n", encoding="utf-8-sig")


APOIO = '''
"Centro de Custo","Obra/Cliente","Gestor da Obra","Coligada","Nº do Contrato","Cidade","Inicio de Medição","Fim de Medição","Meta BM","Meta FRS","Novo prazo","Competência de Emissão","Email Gestor","Email Gerente","Gerente","StatusCobrança","EncerramentoManual","Qtd_BMs","Mês de Apuração","Motivo Encerramento","Modificado por"
"26008","Vale Andaimes","Davi","Superus Engenharia",,,"21","20","5","5","Falso","Seguinte","d@x.test",,,"AGUARDANDO",,,"11/1/2026",,"Paulo"
"23030","SYLVAMO","Wellington","SUPERUS ENGENHARIA ",,,"1","31","5","25","True","Seguinte","w@x.test",,,"FRS 2 dias","True","10","10/1/2026",,"Paulo"
"00001","Cliente X Y Z","Paulo","O&S",,,"1","15","5","25","Falso","Seguinte","p@x.test",,,,"True",,,,"Paulo"
'''

BMS = '''
"Título","ID","Centro de Custo","Obra/Cliente","Gestor de Obra","Coligada","Nº do Contrato","Cidade","Ano","Mês de Referência","BM ou PO?","Valor BM/PO","Glosa","Postergado","Valor Aprovado","Valor Liberado","Valor Emitido","FRS","PO","Centro de Custo2","Fim de Medição","Status","Prazo Envio BM","Prazo Liberação FRS","Criado","Criado por","Modificado por","Modificado","Data de Faturamento"
"BM 02","462","26008","Vale","Davi","Superus Engenharia","5900134347","ITABIRITO","2026","Junho","BM","840,497.55","0.00",,"840,497.42","840,497.42","840,497.42",,,"26008","20","Faturado Total","3/31/2026","4/15/2026","6/30/2026 6:30 AM","A","B","7/17/2026 10:20 AM","7/13/2026"
"BM sem CC","782",,,,,"5900134347","nova lima","2026","Setembro","BM","1,226,033.49","0.00",,"1,226,033.49",,,,,,,"BM Aprovado pelo Cliente",,,"10/21/2026 8:56 AM","A","B","10/21/2026 8:56 AM",
"teste","259","00001","Cliente X Y Z","Paulo","O&S","1","BH","2026","Abril","BM","90,000.00",,,,,,,,"00001","15","BM Aprovado pelo Cliente",,,"4/27/2026 6:40 AM","A","B","4/30/2026 6:39 AM",
,"737",,,,,,,"2026",,,,,,,,"47,248.00",,,,,"Faturado Total",,,"10/7/2026 12:33 PM","A","B","10/7/2026 12:35 PM","10/7/2026"
'''

SEMANAL = '''
"Nome do Arquivo","ID","Centro de Custo","Coligada","Obra/Cliente","Gestor de Obra","Valor do BM","Mês de Referência","Semana","Criado por","Modificado por","Anexos","Criado","Modificado"
"BM SEMANA 12","39","23030","Superus Holding","SYLVAMO","W","73,382.46","Abril","Semana 3","A","B","1","3/21/2026 2:50 PM","4/30/2026 7:56 AM"
'''

APOIO_ASAP = '''
"Centro de Custo","Cliente","Nº do Contrato","Cidade","Início de Medição","Fim de Medição","E-mail","Meta BM","Período (M OU Q)","Criado","Modificado"
"BSB01.22001","LATAM",,,"1","31","a@x.test",,"MENSAL","6/1/2026 7:04 AM","6/1/2026 7:04 AM"
"BSB01.25021 - PIETRATEC","PIETRATEC LTDA",,,"1","15","b@x.test",,"Quinzenal","5/25/2026 5:34 AM","5/25/2026 5:34 AM"
"BSB01.25021 - PIETRATEC","PIETRATEC",,,"16","31","b@x.test",,"QUINZENAL","6/9/2026 9:16 AM","6/9/2026 9:16 AM"
'''

BMS_ASAP = '''
"Título","Centro de Custo","Cliente","Nº do Contrato","Ano","Mês de Referência","Valor BM","Valor Aprovado","Valor Emitido","FRS","Status","Anexos","Observações","Valor Liberado","Glosa","Período","Criado","Modificado","UltimoAlerta","DataAprovacaoCliente"
"LATAM NACIONAL","BSB01.22001","LATAM",,"2026","Maio","2,155,848.73",,"2,155,848.73",,"Faturado Total","1",".",,,"MENSAL","6/1/2026 7:12 AM","6/1/2026 10:52 AM",,
"SALA VIP","BSB01.22001","LATAM",,"2026","Junho","37,402.6","37,402.6","37,402.6",,"Faturado Total","1","Vencimento 16/07.

Incluir a OC 4700095098",,"2,330.3","MENSAL","7/2/2026 5:10 AM","7/3/2026 6:05 AM","7/15/2026 12:00 AM","7/17/2026 11:26 AM"
"SEM CC",,,,"2026","Setembro","100",,,,"Faturado Total","1",,,,,"10/1/2026 11:53 AM","10/2/2026 6:30 AM",,
,,,,,,,,,,"Faturado Total","0",,,,,"10/9/2026 5:15 AM","10/9/2026 5:15 AM",,
'''


@pytest.fixture
def pasta(tmp_path):
    _csv(tmp_path, "Lista de Apoio.csv", APOIO)
    _csv(tmp_path, "BMs.csv", BMS)
    _csv(tmp_path, "BM Semanal.csv", SEMANAL)
    _csv(tmp_path, "Lista de Apoio ASAP (1).csv", APOIO_ASAP)  # sufixo de download repetido é aceito
    _csv(tmp_path, "BMs ASAP.csv", BMS_ASAP)
    return tmp_path


def _contar(modelo) -> int:
    with database.session_scope() as s:
        return s.scalar(select(func.count()).select_from(modelo))


def test_leitura_converte_formato_us_e_renomeia_colunas(pasta):
    bm = ler_lista(pasta, "BMs", ["Title", "Integração", "Tipo1", "Valor BM", "Created"]).registros[0]
    assert (bm["Title"], bm["Integração"], bm["Tipo1"], bm["ID"]) == ("BM 02", "26008", "BM", 462)
    assert bm["Valor BM"] == 840497.55
    assert bm["Created"].to_pydatetime() == datetime(2026, 6, 30, 6, 30)
    assert bm["Data de Faturamento"] == datetime(2026, 7, 13)
    apoio = ler_lista(pasta, "Lista de Apoio", ["Title", "Email", "Novo prazo"]).registros
    assert [a["Novo prazo"] for a in apoio] == [0.0, 1.0, 0.0]


def test_leitura_formato_brasileiro(tmp_path):
    _csv(tmp_path, "BM Semanal.csv", '''
"Nome do Arquivo","ID","Centro de Custo","Valor do BM","Mês de Referência","Semana","Criado","Modificado"
"BM","1","23030","1.234.567,89","Abril","Semana 1","21/03/2026 14:50","21/03/2026 14:52"
''')
    item = ler_lista(tmp_path, "BM Semanal", ["Valor do BM"]).registros[0]
    assert item["Valor do BM"] == 1234567.89
    assert item["Created"].to_pydatetime() == datetime(2026, 3, 21, 14, 50)


def test_coluna_faltando_e_valor_invalido(tmp_path):
    _csv(tmp_path, "BMs.csv", '"Título","ID","Valor BM/PO"\n"A","1","abc"')
    with pytest.raises(SystemExit, match="faltam as colunas"):
        ler_lista(tmp_path, "BMs", ["Title", "Integração"])
    leitura = ler_lista(tmp_path, "BMs", ["Title"])
    assert leitura.registros[0]["Valor BM"] is None and "abc" in leitura.avisos[0]


def test_superus_csv_sem_historico_nem_previsto(ambiente, pasta):
    rel = importar_superus(pasta, aplicar=True)
    assert rel.contagem["Centros de custo importados"] == 2
    assert rel.contagem["BMs mensais importados"] == 2
    assert rel.contagem["BMs semanais importados"] == 1
    assert any("Historico BMs" in a for a in rel.avisos) and any("Valor Previsto" in a for a in rel.avisos)
    assert any("ID 782" in a and "26008" in a for a in rel.avisos)  # CC recuperado pelo contrato
    assert any("ID 737" in i for i in rel.ignorados) and any("00001" in i for i in rel.ignorados)
    with database.session_scope() as s:
        bm = s.scalar(select(SuperusBMMensal).where(SuperusBMMensal.id_legado == 462))
        assert (bm.valor_bm, bm.valor_aprovado, bm.ano) == (Decimal("840497.55"), Decimal("840497.42"), "2026")
        assert bm.prazo_envio_bm == date(2026, 3, 31) and bm.data_faturamento == date(2026, 7, 13)
        assert bm.criado_em == datetime(2026, 6, 30, 9, 30)  # Brasília -> UTC
        cc = s.scalar(select(SuperusCentroCusto).where(SuperusCentroCusto.titulo == "23030"))
        assert cc.novo_prazo is True and cc.ativo and cc.encerramento_manual == "Sim"
    assert importar_superus(pasta, aplicar=True).contagem["BMs mensais já importados (mantidos)"] == 2
    assert _contar(SuperusBMSemanal) == 1


def test_asap_csv_e_repetivel(ambiente, pasta):
    rel = importar_asap(pasta, aplicar=True)
    assert rel.contagem["Centros de custo ASAP importados"] == 2
    assert rel.contagem["BMs ASAP importados"] == 2
    assert rel.contagem["BMs ASAP sem Valor Aprovado (assumido o Valor BM)"] == 1
    assert any("PIETRATEC" in a and "mais de uma vez" in a for a in rel.avisos)
    assert any("SEM CC" in i for i in rel.ignorados) and any("sem valor" in i for i in rel.ignorados)
    with database.session_scope() as s:
        ccs = {c.titulo: c for c in s.scalars(select(AsapCentroCusto))}
        assert ccs["BSB01.22001"].periodo == "Mensal"
        assert ccs["BSB01.25021 - PIETRATEC"].fim_medicao == Decimal("15")  # vale a primeira linha
        bms = {b.titulo: b for b in s.scalars(select(AsapBM))}
        assert bms["LATAM NACIONAL"].valor_aprovado == Decimal("2155848.73")
        assert bms["LATAM NACIONAL"].observacoes is None  # "." = vazio
        sala = bms["SALA VIP"]
        assert "\n" in sala.observacoes and sala.glosa == Decimal("2330.30")
        assert sala.data_aprovacao_cliente == datetime(2026, 7, 17, 14, 26)
    segunda = importar_asap(pasta, aplicar=True)
    assert segunda.contagem["BMs ASAP já importados (mantidos)"] == 2
    assert _contar(AsapBM) == 2
