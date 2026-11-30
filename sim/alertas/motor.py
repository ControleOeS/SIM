"""Motor dos alertas: lê os dados, aplica as regras (sim/alertas/regras.py), registra os avisos e, se o envio
estiver autorizado, manda os e-mails.

Execução:
- Dentro do SIM: `executar_se_preciso()` roda no máximo a cada `intervalo_minutos` enquanto alguém usa o sistema
  (em segundo plano, sem travar a tela).
- Fora do SIM (agendador do Windows, cron da hospedagem): `python -m sim.alertas executar`.
Avisos repetidos são impedidos pelo banco (tipo + registro + referência únicos): se duas execuções coincidirem
(o SIM e o agendador, por exemplo), a segunda é recusada inteira pelo banco e nada se duplica; a próxima
rodada segue normalmente.

Sem autorização de e-mail (`envio_email_ativo` desligado ou SMTP não configurado), cada aviso fica registrado
no SIM (situação "registrado") e aparece na área de Alertas de quem tem acesso ao centro de custo.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select

from sim import envio_email
from sim.alertas import catalogo, regras
from sim.database import session_scope
from sim.logging_setup import get_logger
from sim.models import (
    AlertaConfig,
    AlertaRegistro,
    AsapBM,
    AsapCentroCusto,
    Configuracao,
    SuperusBMMensal,
    SuperusCentroCusto,
    SuperusValorPrevisto,
    utcnow,
)

log = get_logger("alertas")

CHAVE_PARAMETROS = "alertas.parametros"
CHAVE_ULTIMA_EXECUCAO = "alertas.ultima_execucao"
CHAVE_SUPERUS_ULTIMO_DIA = "alertas.superus_ultimo_dia"
CHAVE_INICIO = "alertas.inicio"  # avisos de valores ASAP só para BMs alterados depois daqui

REGISTRADO = "registrado"
A_ENVIAR = "a_enviar"
ENVIADO = "enviado"
FALHOU = "falhou"
SEM_DESTINATARIO = "sem_destinatario"
SITUACOES = {
    REGISTRADO: "Só no SIM (e-mail desligado)",
    A_ENVIAR: "Na fila de envio",
    ENVIADO: "E-mail enviado",
    FALHOU: "Falha no envio",
    SEM_DESTINATARIO: "Sem destinatário",
}


# --------------------------------------------------------- configuração ----


def _ler_config(session, chave: str):
    linha = session.get(Configuracao, chave)
    return None if linha is None or linha.valor is None else json.loads(linha.valor)


def _gravar_config(session, chave: str, valor, usuario_id: int | None = None) -> None:
    linha = session.get(Configuracao, chave)
    texto = json.dumps(valor, ensure_ascii=False, default=str)
    if linha is None:
        session.add(Configuracao(chave=chave, valor=texto, atualizado_por_id=usuario_id))
    else:
        linha.valor, linha.atualizado_por_id = texto, usuario_id


def parametros(session) -> dict:
    return {**catalogo.PARAMETROS_PADRAO, **(_ler_config(session, CHAVE_PARAMETROS) or {})}


def configs(session) -> dict[str, AlertaConfig]:
    """Configuração de cada tipo de alerta; os que ainda não existem no banco são criados com o padrão."""
    existentes = {c.chave: c for c in session.scalars(select(AlertaConfig))}
    for tipo in catalogo.TODOS.values():
        if tipo.chave not in existentes:
            nova = AlertaConfig(chave=tipo.chave, ativo=True, para=tipo.para, copia=tipo.copia or None,
                                assunto=tipo.assunto, corpo=tipo.corpo)
            session.add(nova)
            existentes[tipo.chave] = nova
    session.flush()
    return existentes


def envio_liberado(params: dict) -> bool:
    return bool(params.get("envio_email_ativo")) and envio_email.envio_configurado()


# ------------------------------------------------------------ coleta ----


def _somas_bms(session, cc_ids: list[int]) -> dict[tuple[int, str, str], tuple[Decimal, ...]]:
    if not cc_ids:
        return {}
    linhas = session.execute(
        select(
            SuperusBMMensal.centro_custo_id, SuperusBMMensal.ano, SuperusBMMensal.mes_referencia,
            func.sum(SuperusBMMensal.valor_bm), func.sum(SuperusBMMensal.valor_aprovado),
            func.sum(SuperusBMMensal.valor_liberado), func.sum(SuperusBMMensal.valor_emitido),
        )
        .where(SuperusBMMensal.centro_custo_id.in_(cc_ids))
        .group_by(SuperusBMMensal.centro_custo_id, SuperusBMMensal.ano, SuperusBMMensal.mes_referencia)
    )
    return {(c, str(a), m): tuple(Decimal(str(v or 0)) for v in vals) for c, a, m, *vals in linhas}


def _previstos(session, cc_ids: list[int]) -> dict[tuple[int, str, str], Decimal]:
    if not cc_ids:
        return {}
    return {
        (p.centro_custo_id, str(p.ano), p.mes_referencia): p.valor
        for p in session.scalars(select(SuperusValorPrevisto).where(SuperusValorPrevisto.centro_custo_id.in_(cc_ids)))
    }


def situacoes_superus(session, hoje: date, params: dict, cc_ids: set[int] | None = None,
                      mes_padrao: date | None = None) -> list[regras.SituacaoCobranca]:
    """Situação de cobrança de cada CC SUPERUS ativo (cc_ids=None: todos). CC sem mês de apuração usa
    `mes_padrao` (se informado) ou fica de fora."""
    consulta = select(SuperusCentroCusto).where(SuperusCentroCusto.ativo.is_(True))
    if cc_ids is not None:
        consulta = consulta.where(SuperusCentroCusto.id.in_(cc_ids or {-1}))
    centros = list(session.scalars(consulta.order_by(SuperusCentroCusto.titulo)))
    ids = [c.id for c in centros]
    somas, previstos = _somas_bms(session, ids), _previstos(session, ids)
    resultado = []
    for cc in centros:
        mes = cc.mes_apuracao or mes_padrao
        if mes is None:
            continue
        chave = (cc.id, str(mes.year), regras.MESES[mes.month - 1])
        enviado, aprovado, liberado, emitido = somas.get(chave, (Decimal(0),) * 4)
        dados = regras.DadosCC(
            id=cc.id, titulo=cc.titulo, obra=cc.obra_cliente, gestor=cc.gestor_obra, email_gestor=cc.email_gestor,
            email_gerente=cc.email_gerente, mes_apuracao=mes, fim_medicao=cc.fim_medicao, meta_bm=cc.meta_bm,
            meta_frs=cc.meta_frs, competencia_emissao=cc.competencia_emissao,
            encerramento_manual=(cc.encerramento_manual or "").strip().casefold() in ("sim", "true"),
            previsto=previstos.get(chave), enviado=enviado, aprovado=aprovado, liberado=liberado, emitido=emitido,
        )
        resultado.append(regras.calcular_cobranca(dados, hoje, params["meta_envio_pct"], params["meta_liberado_pct"]))
    return resultado


def bms_asap(session, cc_ids: set[int] | None = None) -> list[regras.DadosBMAsap]:
    consulta = select(AsapBM, AsapCentroCusto).join(AsapCentroCusto, AsapBM.centro_custo_id == AsapCentroCusto.id)
    if cc_ids is not None:
        consulta = consulta.where(AsapBM.centro_custo_id.in_(cc_ids or {-1}))
    return [
        regras.DadosBMAsap(
            id=bm.id, cc_id=cc.id, titulo=bm.titulo, cc=cc.titulo, cliente=cc.cliente, ano=bm.ano,
            mes_referencia=bm.mes_referencia, status=bm.status, valor_bm=bm.valor_bm,
            valor_aprovado=bm.valor_aprovado, valor_emitido=bm.valor_emitido, criado_em=bm.criado_em,
            atualizado_em=bm.atualizado_em, data_aprovacao_cliente=bm.data_aprovacao_cliente,
        )
        for bm, cc in session.execute(consulta)
    ]


# ------------------------------------------------------------- registro ----


@dataclass
class Resultado:
    simulacao: bool
    novos: list[dict] = field(default_factory=list)
    superus_processado: bool = False
    meses_avancados: list[str] = field(default_factory=list)
    status_atualizados: int = 0
    enviados: int = 0
    falhas: int = 0
    observacoes: list[str] = field(default_factory=list)
    agora: datetime | None = None  # momento da execução (UTC), gravado nos avisos


def _registrar(session, res: Resultado, cfg: AlertaConfig, tipo: catalogo.TipoAlerta, *, entidade: str,
               referencia: str, contexto: dict, titulo: str, enviar: bool, **donos) -> None:
    """Cria o aviso, se ainda não existe (tipo + entidade + referência). Em simulação, só descreve."""
    existe = session.scalar(
        select(AlertaRegistro.id).where(
            AlertaRegistro.chave_alerta == tipo.chave, AlertaRegistro.entidade == entidade,
            AlertaRegistro.referencia == referencia,
        )
    )
    if existe:
        return
    para = regras.preencher(cfg.para, contexto)
    copia = regras.preencher(cfg.copia or "", contexto)
    validos, _ = regras.lista_emails(para)
    if not enviar:
        situacao = REGISTRADO
    else:
        situacao = A_ENVIAR if validos else SEM_DESTINATARIO
    descricao = {
        "tipo": tipo.nome, "empresa": tipo.empresa, "titulo": titulo, "referencia": referencia,
        "para": para, "copia": copia, "situacao": situacao,
        "assunto": regras.preencher(cfg.assunto, contexto),
    }
    res.novos.append(descricao)
    if res.simulacao:
        return
    session.add(AlertaRegistro(
        chave_alerta=tipo.chave, empresa=tipo.empresa, entidade=entidade, referencia=referencia, titulo=titulo,
        para=para or None, copia=copia or None, assunto=descricao["assunto"][:500],
        corpo=regras.preencher(cfg.corpo, contexto), situacao=situacao, criado_em=res.agora or utcnow(), **donos,
    ))
    session.flush()


def _processar_superus(session, res: Resultado, agora: datetime, params: dict, cfgs: dict, enviar: bool) -> None:
    local = regras.agora_brasilia(agora)
    hoje = local.date()
    if not regras.dia_util(hoje) or local.hour < int(params["superus_hora_minima"]):
        res.observacoes.append("Cobrança SUPERUS: fora do horário (dias úteis, a partir das "
                               f"{params['superus_hora_minima']}h).")
        return
    if _ler_config(session, CHAVE_SUPERUS_ULTIMO_DIA) == hoje.isoformat() and not res.simulacao:
        res.observacoes.append("Cobrança SUPERUS: já processada hoje.")
        return
    mes_padrao = hoje.replace(day=1) if params.get("superus_iniciar_mes_atual") else None
    centros = {c.id: c for c in session.scalars(select(SuperusCentroCusto).where(SuperusCentroCusto.ativo.is_(True)))}
    for sit in situacoes_superus(session, hoje, params, mes_padrao=mes_padrao):
        cc = centros[sit.dados.id]
        if cc.mes_apuracao is None and not res.simulacao:
            cc.mes_apuracao = sit.dados.mes_apuracao
        if sit.status == (cc.status_cobranca or "VAZIO"):
            continue
        tipo = catalogo.POR_STATUS_SUPERUS.get(sit.status)
        cfg = cfgs.get(tipo.chave) if tipo else None
        if tipo and cfg and cfg.ativo:
            _registrar(
                session, res, cfg, tipo, entidade=f"superus_cc:{cc.id}",
                referencia=f"{sit.ano}-{sit.dados.mes_apuracao.month:02d}|{sit.status}", contexto=sit.contexto,
                titulo=f"{cc.titulo} — {cc.obra_cliente}", enviar=enviar, superus_cc_id=cc.id,
            )
        res.status_atualizados += 1
        if res.simulacao:
            continue
        cc.status_cobranca = sit.status
        if sit.status == regras.FRS_CONCLUIDA:  # mês concluído: a cobrança passa para o mês seguinte
            cc.mes_apuracao = regras.proximo_mes(sit.dados.mes_apuracao)
            res.meses_avancados.append(cc.titulo)
    res.superus_processado = True
    if not res.simulacao:
        _gravar_config(session, CHAVE_SUPERUS_ULTIMO_DIA, hoje.isoformat())


def _ultimo_aviso(session, chave: str, bm_id: int) -> datetime | None:
    return session.scalar(
        select(func.max(AlertaRegistro.criado_em)).where(
            AlertaRegistro.chave_alerta == chave, AlertaRegistro.entidade == f"asap_bm:{bm_id}"
        )
    )


def _processar_asap(session, res: Resultado, agora: datetime, params: dict, cfgs: dict, enviar: bool) -> None:
    inicio_valores = _ler_config(session, CHAVE_INICIO)
    desde = datetime.fromisoformat(inicio_valores) if inicio_valores else agora
    bms = {bm.id: bm for bm in session.scalars(select(AsapBM))}
    for dados in bms_asap(session):
        ctx = dados.contexto(params)
        titulo = f"{dados.titulo} — {dados.cc}"
        donos = {"asap_bm_id": dados.id, "asap_cc_id": dados.cc_id}
        recorrentes = (
            ("asap_analise_atrasada", regras.analise_atrasada(dados, agora, int(params["asap_dias_uteis_analise"])),
             params["asap_reforco_analise_horas"]),
            ("asap_aprovado_sem_faturamento",
             regras.aprovado_sem_faturamento(dados, agora, int(params["asap_horas_aprovado"])),
             params["asap_reforco_aprovado_horas"]),
        )
        for chave, condicao, reforcos in recorrentes:
            cfg = cfgs[chave]
            if not condicao or not cfg.ativo:
                continue
            ref = regras.momento_do_aviso(
                agora, _ultimo_aviso(session, chave, dados.id), inicio=int(params["asap_horario_inicio"]),
                fim=int(params["asap_horario_fim"]), reforcos=[int(h) for h in reforcos],
            )
            if ref:
                _registrar(session, res, cfg, catalogo.TODOS[chave], entidade=f"asap_bm:{dados.id}", referencia=ref,
                           contexto=ctx, titulo=titulo, enviar=enviar, **donos)
                if not res.simulacao:
                    bms[dados.id].ultimo_alerta = agora
        # Valores: como no fluxo BM REPROVADO (disparado por alteração), só BMs alterados depois da ativação.
        if dados.atualizado_em < desde:
            continue
        valores = (
            ("asap_abaixo_95", regras.abaixo_do_bm(dados, params["asap_abaixo_pct"], params["asap_diferenca_minima"]),
             f"{dados.valor_bm}|{dados.valor_aprovado}"),
            ("asap_divergencia_emitido",
             regras.emitido_divergente(dados, params["asap_divergencia_pct"], params["asap_diferenca_minima"]),
             f"{dados.valor_aprovado}|{dados.valor_emitido}"),
        )
        for chave, condicao, ref in valores:
            cfg = cfgs[chave]
            if condicao and cfg.ativo:
                _registrar(session, res, cfg, catalogo.TODOS[chave], entidade=f"asap_bm:{dados.id}", referencia=ref,
                           contexto=ctx, titulo=titulo, enviar=enviar, **donos)


# -------------------------------------------------------------- e-mail ----


def _enviar_fila(params: dict, res: Resultado) -> None:
    """Envia os avisos 'a_enviar' (um commit por e-mail, para não reenviar em caso de falha no meio)."""
    teste = (params.get("destinatario_teste") or "").strip()
    with session_scope() as s:
        fila = [r.id for r in s.scalars(select(AlertaRegistro).where(AlertaRegistro.situacao == A_ENVIAR))]
    for registro_id in fila:
        with session_scope() as s:
            r = s.get(AlertaRegistro, registro_id)
            if r is None or r.situacao != A_ENVIAR:
                continue
            para, _ = regras.lista_emails(r.para or "")
            copia, _ = regras.lista_emails(r.copia or "")
            assunto = r.assunto
            if teste:
                para, copia = [teste], []
                assunto = f"[TESTE SIM] {assunto}"
            try:
                envio_email.enviar(para, assunto, r.corpo, copia=copia, html=regras.corpo_html(r.corpo))
            except envio_email.EnvioIndisponivel as exc:
                r.situacao, r.erro = FALHOU, str(exc)[:1000]
                res.falhas += 1
                log.warning("Alerta %s não enviado: %s", registro_id, exc)
            else:
                r.situacao, r.enviado_em, r.erro = ENVIADO, utcnow(), None
                res.enviados += 1


def reenviar(registro_ids: list[int]) -> int:
    """Põe de volta na fila avisos que falharam ou ficaram sem destinatário (após corrigir a configuração)."""
    with session_scope() as s:
        n = 0
        for r in s.scalars(select(AlertaRegistro).where(AlertaRegistro.id.in_(registro_ids or [-1]))):
            if r.situacao in (FALHOU, REGISTRADO) and regras.lista_emails(r.para or "")[0]:
                r.situacao, r.erro = A_ENVIAR, None
                n += 1
        params = parametros(s)
    if n and envio_liberado(params):
        _enviar_fila(params, Resultado(simulacao=False))
    return n


# ------------------------------------------------------------ execução ----


def executar(agora: datetime | None = None, *, simular: bool = False) -> Resultado:
    """Uma rodada completa. `simular=True` calcula tudo e devolve o que seria gerado, sem gravar nada."""
    agora = agora or utcnow()
    res = Resultado(simulacao=simular, agora=agora)
    with session_scope() as session:
        params = parametros(session)
        cfgs = configs(session)
        if _ler_config(session, CHAVE_INICIO) is None and not simular:
            _gravar_config(session, CHAVE_INICIO, agora.isoformat())
        enviar = envio_liberado(params)
        _processar_superus(session, res, agora, params, cfgs, enviar)
        _processar_asap(session, res, agora, params, cfgs, enviar)
        if simular:
            session.rollback()
        else:
            _gravar_config(session, CHAVE_ULTIMA_EXECUCAO, agora.isoformat())
    if not simular and envio_liberado(params):
        _enviar_fila(params, res)
    log.info("Alertas %s: %d novo(s), %d enviado(s), %d falha(s)", "simulados" if simular else "executados",
             len(res.novos), res.enviados, res.falhas)
    return res


_trava = threading.Lock()


def executar_se_preciso(agora: datetime | None = None, *, em_segundo_plano: bool = True) -> bool:
    """Chamado pelas telas: roda os alertas se a execução automática está ligada e o intervalo passou."""
    agora = agora or utcnow()
    try:
        with session_scope() as s:
            params = parametros(s)
            ultima = _ler_config(s, CHAVE_ULTIMA_EXECUCAO)
    except Exception:  # banco ainda sem as tabelas, por exemplo: nunca derruba a tela
        log.exception("Não foi possível verificar a execução automática dos alertas")
        return False
    if not params.get("execucao_automatica"):
        return False
    if ultima and agora - datetime.fromisoformat(ultima) < timedelta(minutes=int(params["intervalo_minutos"])):
        return False
    if not _trava.acquire(blocking=False):
        return False

    def _rodar():
        try:
            executar(agora)
        except Exception:
            log.exception("Falha na execução automática dos alertas")
        finally:
            _trava.release()

    if em_segundo_plano:
        threading.Thread(target=_rodar, name="sim-alertas", daemon=True).start()
    else:
        _rodar()
    return True
