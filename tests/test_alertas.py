"""Alertas (substitutos dos fluxos do Power Automate): regras, motor, e-mail e permissões."""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from sim import database
from sim.alertas import importar_fluxos, motor, regras, servico
from sim.auth import PERFIL_USUARIO, Principal, usando_principal
from sim.errors import AuthorizationError
from sim.models import (
    AlertaRegistro,
    AsapBM,
    AsapCentroCusto,
    Empresa,
    SuperusBMMensal,
    SuperusCentroCusto,
    SuperusValorPrevisto,
    Usuario,
)


def _dados(**extra) -> regras.DadosCC:
    base = dict(id=1, titulo="25010", obra="HYDRO", gestor="Tulio", email_gestor="g@x.test",
                email_gerente="ge@x.test", mes_apuracao=date(2026, 11, 1), fim_medicao=Decimal(15),
                meta_bm=Decimal(5), meta_frs=Decimal(5), competencia_emissao="Seguinte", encerramento_manual=False,
                previsto=Decimal(1000))
    return regras.DadosCC(**{**base, **extra})


# ----------------------------------------------------------------- regras ----


@pytest.mark.parametrize("hoje, status", [
    (date(2026, 11, 10), regras.AGUARDANDO),
    (date(2026, 11, 15), regras.FECHAMENTO),  # dia do fechamento
    (date(2026, 11, 20), regras.ULTIMO_AVISO),  # fechamento + Meta BM (5)
    (date(2026, 11, 21), regras.ATRASADO),
    (date(2026, 11, 25), regras.ATRASADO_5),
    (date(2026, 11, 30), regras.ATRASADO_10),
])
def test_fase_de_envio_do_bm(hoje, status):
    assert regras.calcular_cobranca(_dados(enviado=Decimal(900)), hoje).status == status  # 90% < 95%


@pytest.mark.parametrize("hoje, status", [
    (date(2026, 11, 20), regras.AGUARDANDO_FRS),
    (date(2026, 11, 25), "FRS 10 dias"),  # prazo FRS: 5º dia do mês seguinte (competência Seguinte)
    (date(2026, 12, 4), "FRS 1 dia"),
    (date(2026, 12, 5), regras.FRS_ULTIMO_DIA),
    (date(2026, 12, 6), regras.FRS_ATRASADA),
])
def test_fase_da_frs(hoje, status):
    sit = regras.calcular_cobranca(_dados(enviado=Decimal(950), aprovado=Decimal(950)), hoje)
    assert sit.bm_enviado and sit.prazo_frs == date(2026, 12, 5)
    assert sit.status == status


def test_frs_concluida_competencia_corrente_e_encerramento_manual():
    sit = regras.calcular_cobranca(
        _dados(competencia_emissao="Corrente", meta_frs=Decimal(40), encerramento_manual=True, enviado=Decimal(10),
               aprovado=Decimal(100), liberado=Decimal("98.5")),
        date(2026, 11, 3),
    )
    assert sit.prazo_frs == date(2026, 11, 30)  # Meta FRS maior que o mês: último dia
    assert sit.status == regras.FRS_CONCLUIDA
    assert "Encerramento Manual" in sit.contexto["situacao_envio"]


def test_dias_uteis_e_momento_do_aviso():
    # Criado numa quarta 10h (Brasília) -> 3 dias úteis = segunda 10h
    assert regras.somar_dias_uteis(datetime(2026, 11, 18, 10), 3) == datetime(2026, 11, 23, 10)
    seg_9h = datetime(2026, 11, 23, 12)  # 9h em Brasília
    assert regras.momento_do_aviso(seg_9h, None, inicio=8, fim=17, reforcos=[14]) == "inicial"
    assert regras.momento_do_aviso(datetime(2026, 11, 22, 12), None, inicio=8, fim=17, reforcos=[14]) is None  # domingo
    ultimo = datetime(2026, 11, 20, 13)  # sexta
    assert regras.momento_do_aviso(seg_9h, ultimo, inicio=8, fim=17, reforcos=[14]) is None  # antes das 14h
    assert regras.momento_do_aviso(datetime(2026, 11, 23, 17, 5), ultimo, inicio=8, fim=17,
                                   reforcos=[14]) == "reforco:2026-11-23:14"


def test_textos_e_emails():
    assert regras.preencher("Olá {gestor}, {desconhecido}", {"gestor": "Ana"}) == "Olá Ana, {desconhecido}"
    assert regras.lista_emails("a@x.com; A@X.com, b@y.com  invalido") == (["a@x.com", "b@y.com"], ["invalido"])
    assert regras.moeda(Decimal("1234567.8")) == "R$ 1.234.567,80"


# ------------------------------------------------------------------ motor ----


ONZE_E_MEIA = datetime(2026, 11, 23, 14, 30)  # segunda, 11h30 em Brasília


@pytest.fixture(autouse=True)
def _conta_do_principal(request):
    """O principal dos testes (id 1) precisa existir: a configuração guarda quem alterou."""
    if "ambiente" not in request.fixturenames and "cc_superus" not in request.fixturenames:
        return
    request.getfixturevalue("ambiente")
    with database.session_scope() as s:
        s.add(Usuario(email="teste@empresa.test", email_normalizado="teste@empresa.test", nome="Teste",
                      senha_hash="x", perfil="controle", ativo=True, deve_trocar_senha=False))


@pytest.fixture
def cc_superus(ambiente):
    with database.session_scope() as s:
        empresa = s.scalar(select(Empresa.id).where(Empresa.codigo == "SUPERUS"))
        cc = SuperusCentroCusto(
            empresa_id=empresa, titulo="25010", titulo_chave="25010", obra_cliente="HYDRO", gestor_obra="Tulio",
            coligada="SUPERUS HOLDING", inicio_medicao=16, fim_medicao=15, meta_bm=5, meta_frs=5,
            competencia_emissao="Seguinte", email_gestor="g@x.test", email_gerente="ge@x.test",
            mes_apuracao=date(2026, 11, 1), status_cobranca="AGUARDANDO",
        )
        s.add(cc)
        s.flush()
        s.add(SuperusValorPrevisto(centro_custo_id=cc.id, ano="2026", mes_referencia="Novembro", valor=Decimal(1000)))
        return cc.id


def _bm(cc_id, **valores):
    with database.session_scope() as s:
        s.add(SuperusBMMensal(centro_custo_id=cc_id, titulo="BM", numero_contrato="1", cidade="X", ano="2026",
                              mes_referencia="Novembro", tipo="BM", status="BM Aprovado pelo Cliente",
                              id_legado=valores.pop("id_legado", None), **valores))


def _registros():
    with database.session_scope() as s:
        return list(s.scalars(select(AlertaRegistro).order_by(AlertaRegistro.id)))


def test_motor_registra_mudanca_de_status_sem_repetir(cc_superus):
    res = motor.executar(ONZE_E_MEIA)  # 23/11: prazo de envio era 20/11 -> ATRASADO
    assert [n["tipo"] for n in res.novos] == ["Medição atrasada"]
    r = _registros()[0]
    assert r.situacao == motor.REGISTRADO and r.para == "g@x.test; ge@x.test" and "25010" in r.assunto
    assert "Novembro" in r.corpo and "R$ 1.000,00" in r.corpo
    assert motor.executar(datetime(2026, 11, 23, 18)).novos == []  # mesmo dia: já processado
    with database.session_scope() as s:
        assert s.get(SuperusCentroCusto, cc_superus).status_cobranca == "ATRASADO"


def test_motor_avanca_mes_quando_frs_concluida(cc_superus):
    _bm(cc_superus, valor_bm=Decimal(1000), valor_aprovado=Decimal(1000), valor_liberado=Decimal(990))
    res = motor.executar(ONZE_E_MEIA)
    assert res.meses_avancados == ["25010"] and res.novos[0]["tipo"] == "Faturamento liberado"
    with database.session_scope() as s:
        cc = s.get(SuperusCentroCusto, cc_superus)
        assert cc.mes_apuracao == date(2026, 12, 1) and cc.status_cobranca == regras.FRS_CONCLUIDA


def test_motor_respeita_horario_simulacao_e_cc_inativo(cc_superus):
    assert motor.executar(datetime(2026, 11, 23, 12)).novos == []  # 9h: antes das 11h
    assert len(motor.executar(ONZE_E_MEIA, simular=True).novos) == 1
    assert _registros() == []  # simulação não grava
    with database.session_scope() as s:
        s.get(SuperusCentroCusto, cc_superus).ativo = False
    assert motor.executar(ONZE_E_MEIA).novos == []


def test_alerta_desligado_nao_gera(cc_superus):
    servico.salvar_config("sup_atrasado", ativo=False, para="{email_gestor}", copia="", assunto="A", corpo="B")
    assert motor.executar(ONZE_E_MEIA).novos == []


def test_envio_por_arquivo_com_destinatario_de_teste(cc_superus, ambiente, monkeypatch):
    monkeypatch.setenv("SIM_EMAIL_MODO", "arquivo")
    servico.salvar_parametros({"envio_email_ativo": True, "destinatario_teste": "teste@x.test"})
    res = motor.executar(ONZE_E_MEIA)
    assert res.enviados == 1
    assert _registros()[0].situacao == motor.ENVIADO
    eml = next((ambiente.data_dir / "emails").glob("*.eml")).read_text(encoding="utf-8")
    assert "To: teste@x.test" in eml and "[TESTE SIM]" in eml and "g@x.test" not in eml.split("\n\n")[0]


def test_asap_analise_atrasada_e_valores(ambiente):
    with database.session_scope() as s:
        empresa = s.scalar(select(Empresa.id).where(Empresa.codigo == "ASAP"))
        cc = AsapCentroCusto(empresa_id=empresa, titulo="BSB01", titulo_chave="bsb01", cliente="LATAM",
                             inicio_medicao=1, fim_medicao=31, email="c@x.test")
        s.add(cc)
        s.flush()
        s.add(AsapBM(centro_custo_id=cc.id, titulo="BM X", ano="2026", mes_referencia="Novembro",
                     status=regras.STATUS_ANALISE, valor_bm=Decimal(1000), valor_aprovado=Decimal(1000),
                     criado_em=datetime(2026, 11, 17, 13), atualizado_em=datetime(2026, 11, 17, 13)))
    motor.executar(datetime(2026, 11, 17, 14))  # ativa os alertas de valores a partir daqui
    res = motor.executar(ONZE_E_MEIA)
    assert [n["tipo"] for n in res.novos] == ["BM em análise sem movimentação"]
    assert motor.executar(datetime(2026, 11, 23, 15)).novos == []  # 12h: sem reforço ainda
    assert motor.executar(datetime(2026, 11, 23, 18)).novos == []  # 15h: só 3h30 desde o aviso (mínimo 4h)
    assert len(motor.executar(datetime(2026, 11, 23, 19)).novos) == 1  # 16h: reforço das 14h
    with database.session_scope() as s:
        bm = s.scalar(select(AsapBM))
        bm.valor_aprovado, bm.status = Decimal(800), "Faturado Total"
    assert [n["tipo"] for n in motor.executar(datetime(2026, 11, 24, 14)).novos] == ["BM aprovado abaixo de 95%"]


# ----------------------------------------------------------- permissões ----


def test_usuario_ve_so_os_seus_ccs_e_nao_abre_a_central(cc_superus):
    motor.executar(ONZE_E_MEIA)
    com_acesso = Principal(9, "u@x.test", "U", PERFIL_USUARIO, 1, (("SUPERUS", cc_superus),))
    sem_acesso = Principal(9, "u@x.test", "U", PERFIL_USUARIO, 1, (("SUPERUS", cc_superus + 1),))
    with usando_principal(com_acesso):
        assert [s.dados.titulo for s in servico.cobranca_superus()] == ["25010"]
        assert len(servico.avisos()) == 1 and not servico.ve_asap()
        with pytest.raises(AuthorizationError):
            servico.listar_configs()
        with pytest.raises(AuthorizationError):
            servico.executar_agora(simular=True)
    with usando_principal(sem_acesso):
        assert servico.cobranca_superus() == [] and servico.avisos() == []


def test_salvar_config_valida_emails(ambiente):
    from sim.errors import ValidationError

    with pytest.raises(ValidationError):
        servico.salvar_config("sup_atrasado", ativo=True, para="nao-e-email", copia="", assunto="A", corpo="B")
    servico.salvar_config("sup_atrasado", ativo=True, para="{email_gestor}, x@y.com", copia="", assunto="A", corpo="B")
    assert servico.listar_configs()["sup_atrasado"].para == "{email_gestor}; x@y.com"


def test_importar_destinatarios_dos_fluxos(ambiente, tmp_path):
    definicao = {"actions": {"Enviar": {"type": "OpenApiConnection", "inputs": {
        "host": {"operationId": "SendEmailV2"},
        "parameters": {"emailMessage/To": "@{items('Aplicar_a_cada')?['Email']}; controle@x.test",
                       "emailMessage/Cc": "chefe@x.test", "emailMessage/Subject": "🛑 Medição Atrasada 🛑 @{x}"}}}}}
    pasta = tmp_path / "fluxo" / "Microsoft.Flow"
    pasta.mkdir(parents=True)
    (pasta / "definition.json").write_text(json.dumps(definicao), encoding="utf-8")
    importar_fluxos.aplicar(tmp_path, gravar=True)
    cfg = servico.listar_configs()["sup_atrasado"]
    assert (cfg.para, cfg.copia) == ("{email_gestor}; controle@x.test", "chefe@x.test")
    with database.session_scope() as s:
        assert s.scalar(select(func.count()).select_from(AlertaRegistro)) == 0
