"""Consultas e ações das telas de alertas, com as permissões do SIM.

- Alertas (todos os perfis): situação de cobrança e avisos SÓ dos centros de custo que a pessoa acessa
  (mesma regra dos BMs: `escopos_centros`). Usuário de obras vê os seus CCs; Planejador, Faturamento e
  Controles veem todos.
- Central de alertas (Controle e Controle Geral): visão geral, configuração, parâmetros, histórico e execução.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import false, func, or_, select

from sim import envio_email
from sim.alertas import catalogo, motor, regras
from sim.auth import escopos_centros, exigir_controlador, principal_atual
from sim.config import load_settings
from sim.errors import ValidationError
from sim.models import AlertaConfig, AlertaRegistro, utcnow
from sim.services.common import leitura, transacao

PROBLEMAS_ASAP = {
    "asap_analise_atrasada": "Em análise do cliente sem movimentação",
    "asap_aprovado_sem_faturamento": "Aprovado aguardando faturamento",
    "asap_abaixo_95": "Aprovado abaixo de 95% do BM",
    "asap_divergencia_emitido": "Emitido diverge do aprovado",
}


def _hoje() -> date:
    return regras.agora_brasilia(utcnow()).date()


def ve_superus() -> bool:
    p = principal_atual()
    return p.ve_todas_obras or p.area_adm or any(e == "SUPERUS" for e, _ in p.escopos)


def ve_asap() -> bool:
    p = principal_atual()
    return p.ve_todas_obras or p.area_adm or any(e == "ASAP" for e, _ in p.escopos)


# ------------------------------------------------------------ consultas ----


def cobranca_superus() -> list[regras.SituacaoCobranca]:
    """Situação de cobrança de hoje dos CCs SUPERUS ativos que a pessoa acessa (calculada na hora)."""
    escopo = escopos_centros("SUPERUS")
    with leitura() as s:
        params = motor.parametros(s)
        mes_padrao = _hoje().replace(day=1) if params.get("superus_iniciar_mes_atual") else None
        return motor.situacoes_superus(s, _hoje(), params, escopo, mes_padrao=mes_padrao)


@dataclass
class PendenciaAsap:
    dados: regras.DadosBMAsap
    problemas: list[str]


def pendencias_asap() -> list[PendenciaAsap]:
    """BMs ASAP com algum problema hoje. Valores (95%/divergência) só de BMs dos últimos 90 dias."""
    escopo = escopos_centros("ASAP")
    agora = utcnow()
    with leitura() as s:
        params = motor.parametros(s)
        bms = motor.bms_asap(s, escopo)
    recentes = agora - timedelta(days=90)
    resultado = []
    for bm in bms:
        problemas = []
        if regras.analise_atrasada(bm, agora, int(params["asap_dias_uteis_analise"])):
            problemas.append(PROBLEMAS_ASAP["asap_analise_atrasada"])
        if regras.aprovado_sem_faturamento(bm, agora, int(params["asap_horas_aprovado"])):
            problemas.append(PROBLEMAS_ASAP["asap_aprovado_sem_faturamento"])
        if bm.criado_em >= recentes:
            if regras.abaixo_do_bm(bm, params["asap_abaixo_pct"], params["asap_diferenca_minima"]):
                problemas.append(PROBLEMAS_ASAP["asap_abaixo_95"])
            if regras.emitido_divergente(bm, params["asap_divergencia_pct"], params["asap_diferenca_minima"]):
                problemas.append(PROBLEMAS_ASAP["asap_divergencia_emitido"])
        if problemas:
            resultado.append(PendenciaAsap(bm, problemas))
    return sorted(resultado, key=lambda p: p.dados.criado_em, reverse=True)


def _filtro_escopo(consulta):
    """Avisos visíveis: SUPERUS pelos CCs SUPERUS da pessoa, ASAP pelos CCs ASAP."""
    sup, asap = escopos_centros("SUPERUS"), escopos_centros("ASAP")
    if sup is None and asap is None:
        return consulta
    condicoes = []
    if sup is None:
        condicoes.append(AlertaRegistro.empresa == "SUPERUS")
    elif sup:
        condicoes.append(AlertaRegistro.superus_cc_id.in_(sup))
    if asap is None:
        condicoes.append(AlertaRegistro.empresa == "ASAP")
    elif asap:
        condicoes.append(AlertaRegistro.asap_cc_id.in_(asap))
    return consulta.where(or_(*condicoes) if condicoes else false())


def avisos(dias: int = 90, *, empresa: str | None = None, chave: str | None = None, situacao: str | None = None,
           limite: int = 1000) -> list[AlertaRegistro]:
    consulta = select(AlertaRegistro).where(AlertaRegistro.criado_em >= utcnow() - timedelta(days=dias))
    if empresa:
        consulta = consulta.where(AlertaRegistro.empresa == empresa)
    if chave:
        consulta = consulta.where(AlertaRegistro.chave_alerta == chave)
    if situacao:
        consulta = consulta.where(AlertaRegistro.situacao == situacao)
    consulta = _filtro_escopo(consulta).order_by(AlertaRegistro.criado_em.desc(), AlertaRegistro.id.desc())
    with leitura() as s:
        return list(s.scalars(consulta.limit(limite)))


def contar_pendencias() -> int:
    """Número para o selo da barra lateral: CCs SUPERUS em atraso/prazo de FRS e BMs ASAP com problema."""
    try:
        n = 0
        if ve_superus():
            n += sum(1 for s in cobranca_superus() if s.status not in (regras.AGUARDANDO, regras.AGUARDANDO_FRS))
        if ve_asap():
            n += len(pendencias_asap())
        return n
    except Exception:  # o selo nunca derruba a tela
        return 0


# --------------------------------------------------------------- central ----


@dataclass
class EstadoEnvio:
    modo: str
    configurado: bool
    ativo_no_sim: bool
    liberado: bool
    remetente: str
    destinatario_teste: str

    @property
    def descricao(self) -> str:
        if self.liberado:
            alvo = f" (modo teste: tudo vai para {self.destinatario_teste})" if self.destinatario_teste else ""
            return f"Enviando e-mails ({self.modo}){alvo}."
        if not self.configurado:
            return "E-mail não configurado no servidor: os avisos ficam registrados só no SIM."
        return "E-mail configurado, mas o envio está desligado aqui na Central: os avisos ficam só no SIM."


def estado_envio() -> EstadoEnvio:
    settings = load_settings()
    with leitura() as s:
        params = motor.parametros(s)
    configurado = envio_email.envio_configurado(settings)
    return EstadoEnvio(settings.email_modo, configurado, bool(params["envio_email_ativo"]),
                       configurado and bool(params["envio_email_ativo"]), settings.email_remetente,
                       params.get("destinatario_teste") or "")


def ultima_execucao() -> datetime | None:
    with leitura() as s:
        valor = motor._ler_config(s, motor.CHAVE_ULTIMA_EXECUCAO)
    return datetime.fromisoformat(valor) if valor else None


def resumo_avisos(dias: int = 30) -> dict[str, dict[str, int]]:
    exigir_controlador()
    with leitura() as s:
        linhas = s.execute(
            select(AlertaRegistro.chave_alerta, AlertaRegistro.situacao, func.count())
            .where(AlertaRegistro.criado_em >= utcnow() - timedelta(days=dias))
            .group_by(AlertaRegistro.chave_alerta, AlertaRegistro.situacao)
        )
        resumo: dict[str, dict[str, int]] = {}
        for chave, situacao, n in linhas:
            resumo.setdefault(chave, {})[situacao] = n
        return resumo


def listar_configs() -> dict[str, AlertaConfig]:
    exigir_controlador()
    with transacao("alertas.configs") as tx:  # cria as configurações que ainda não existem
        cfgs = motor.configs(tx.session)
        tx.session.expunge_all()
        return cfgs


def _validar_emails(campo: str, texto: str) -> str:
    sem_campos = regras.preencher(texto, {k: "" for k in catalogo.DESTINATARIOS_DINAMICOS})
    _, invalidos = regras.lista_emails(sem_campos)
    if invalidos:
        raise ValidationError({campo: f"Endereço(s) inválido(s): {', '.join(invalidos)}"})
    return "; ".join(p.strip() for p in texto.replace(",", ";").split(";") if p.strip())


def salvar_config(chave: str, *, ativo: bool, para: str, copia: str, assunto: str, corpo: str) -> None:
    exigir_controlador()
    if chave not in catalogo.TODOS:
        raise ValidationError({"chave": "Alerta desconhecido."})
    para, copia = _validar_emails("para", para or ""), _validar_emails("copia", copia or "")
    if not (assunto or "").strip():
        raise ValidationError({"assunto": "Informe o assunto."})
    if not (corpo or "").strip():
        raise ValidationError({"corpo": "Informe o texto da mensagem."})
    with transacao("alertas.salvar_config") as tx:
        cfg = motor.configs(tx.session)[chave]
        cfg.ativo, cfg.para, cfg.copia = ativo, para, copia or None
        cfg.assunto, cfg.corpo = assunto.strip()[:500], corpo.strip()
        cfg.atualizado_por_id = principal_atual().id


def restaurar_texto_padrao(chave: str) -> None:
    exigir_controlador()
    tipo = catalogo.TODOS[chave]
    with transacao("alertas.restaurar") as tx:
        cfg = motor.configs(tx.session)[chave]
        cfg.assunto, cfg.corpo, cfg.atualizado_por_id = tipo.assunto, tipo.corpo, principal_atual().id


def obter_parametros() -> dict:
    with leitura() as s:
        return motor.parametros(s)


def salvar_parametros(novos: dict) -> None:
    exigir_controlador()
    desconhecidos = set(novos) - set(catalogo.PARAMETROS_PADRAO)
    if desconhecidos:
        raise ValidationError({"parametros": f"Parâmetros desconhecidos: {', '.join(sorted(desconhecidos))}"})
    teste = (novos.get("destinatario_teste") or "").strip()
    if teste:
        validos, invalidos = regras.lista_emails(teste)
        if invalidos or len(validos) != 1:
            raise ValidationError({"destinatario_teste": "Informe um único e-mail válido (ou deixe em branco)."})
    for campo in ("meta_envio_pct", "meta_liberado_pct", "asap_abaixo_pct", "asap_divergencia_pct"):
        if campo in novos and not 0 < float(novos[campo]) <= 100:
            raise ValidationError({campo: "Use um percentual entre 0 e 100."})
    with transacao("alertas.parametros") as tx:
        atuais = motor.parametros(tx.session)
        motor._gravar_config(tx.session, motor.CHAVE_PARAMETROS, {**atuais, **novos}, principal_atual().id)


def executar_agora(*, simular: bool) -> motor.Resultado:
    exigir_controlador()
    return motor.executar(simular=simular)


def reenviar(registro_ids: list[int]) -> int:
    exigir_controlador()
    return motor.reenviar(registro_ids)


def previa(chave: str, para: str, copia: str, assunto: str, corpo: str) -> dict:
    """Mensagem montada com dados de exemplo (o primeiro CC/BM real disponível, ou valores fictícios)."""
    exigir_controlador()
    tipo = catalogo.TODOS[chave]
    contexto: dict = {}
    with leitura() as s:
        params = motor.parametros(s)
        if tipo.empresa == catalogo.SUPERUS:
            sits = motor.situacoes_superus(s, _hoje(), params, mes_padrao=_hoje().replace(day=1))
            if sits:
                contexto = sits[0].contexto
        else:
            bms = motor.bms_asap(s)
            if bms:
                contexto = bms[-1].contexto(params)
    return {
        "para": regras.preencher(para, contexto), "copia": regras.preencher(copia, contexto),
        "assunto": regras.preencher(assunto, contexto), "corpo": regras.preencher(corpo, contexto),
        "html": regras.corpo_html(regras.preencher(corpo, contexto)),
    }
