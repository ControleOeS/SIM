"""Regras dos alertas, reproduzindo os fluxos do Power Automate (funções puras, sem banco — testáveis).

Horários: o banco guarda UTC; as regras de calendário (dia útil, horário comercial, "hoje") usam o horário
de Brasília (UTC-3, sem horário de verão desde 2019), como os fluxos ('E. South America Standard Time').
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from html import escape

FUSO_BRASILIA = timedelta(hours=-3)
MESES = ("Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro",
         "Novembro", "Dezembro")

STATUS_ANALISE = "BM em Análise do Cliente"
STATUS_APROVADO = "BM Aprovado pelo Cliente"

# Status de cobrança SUPERUS (mesmos textos gravados pelo fluxo em StatusCobrança).
FECHAMENTO = "FECHAMENTO"
ULTIMO_AVISO = "ULTIMO AVISO"
ATRASADO = "ATRASADO"
ATRASADO_5 = "ATRASADO 5 DIAS"
ATRASADO_10 = "ATRASADO 10 DIAS"
AGUARDANDO = "AGUARDANDO"
AGUARDANDO_FRS = "Aguardando FRS"
FRS_CONCLUIDA = "FRS Concluída"
FRS_ATRASADA = "FRS Atrasada"
FRS_ULTIMO_DIA = "FRS 1 dia (Último Dia)"


def agora_brasilia(agora_utc: datetime) -> datetime:
    return agora_utc + FUSO_BRASILIA


def para_brasilia(valor_utc: datetime | None) -> datetime | None:
    return None if valor_utc is None else valor_utc + FUSO_BRASILIA


def dia_util(dia: date) -> bool:
    return dia.weekday() < 5


def somar_dias_uteis(inicio: datetime, dias: int) -> datetime:
    atual = inicio
    while dias > 0:
        atual += timedelta(days=1)
        if dia_util(atual.date()):
            dias -= 1
    return atual


def _ultimo_dia(ano: int, mes: int) -> int:
    return calendar.monthrange(ano, mes)[1]


def _somar_meses(d: date, meses: int) -> date:
    total = d.year * 12 + (d.month - 1) + meses
    return date(total // 12, total % 12 + 1, 1)


def proximo_mes(d: date) -> date:
    return _somar_meses(d, 1)


def _dec(v) -> Decimal:
    return Decimal(0) if v is None else Decimal(v)


def moeda(v) -> str:
    texto = f"{_dec(v):,.2f}"
    return "R$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def percentual(v: float | None) -> str:
    return "" if v is None else f"{v:.1f}".replace(".", ",") + "%"


def data_br(d: date | datetime | None) -> str:
    if d is None:
        return "—"
    return d.strftime("%d/%m/%Y %H:%M") if isinstance(d, datetime) else d.strftime("%d/%m/%Y")


# --------------------------------------------------------------- SUPERUS ----


@dataclass
class DadosCC:
    """O que a regra precisa de um centro de custo SUPERUS e dos BMs/previsto do mês de apuração."""

    id: int
    titulo: str
    obra: str
    gestor: str
    email_gestor: str | None
    email_gerente: str | None
    mes_apuracao: date
    fim_medicao: Decimal | None
    meta_bm: Decimal | None
    meta_frs: Decimal | None
    competencia_emissao: str | None
    encerramento_manual: bool
    previsto: Decimal | None = None
    enviado: Decimal = Decimal(0)
    aprovado: Decimal = Decimal(0)
    liberado: Decimal = Decimal(0)
    emitido: Decimal = Decimal(0)


@dataclass
class SituacaoCobranca:
    dados: DadosCC
    mes_nome: str
    ano: str
    fechamento: date
    prazo_envio: date
    prazo_frs: date
    dias_restantes_frs: int
    pct_enviado: float | None
    pct_liberado: float | None
    bm_enviado: bool
    frs_entregue: bool
    status: str
    contexto: dict = field(default_factory=dict)

    @property
    def fase(self) -> str:
        return "FRS" if self.bm_enviado else "Envio do BM"


def _texto_regras(meta_envio: float, meta_liberado: float) -> str:
    return (
        "Como funciona a cobrança automática:\n\n"
        "Para que o BM seja considerado ENVIADO:\n"
        f"1. O valor BM/PO enviado deve ser maior ou igual a {percentual(meta_envio)} do valor previsto.\n"
        "OU\n"
        f"2. Em caso de fechamento abaixo dos {percentual(meta_envio)}, o encerramento será feito manualmente via "
        "SIM pelo Controle, mediante solicitação da obra com justificativa do desvio.\n\n"
        "Para que a FRS seja considerada ENTREGUE:\n"
        f"1. O valor liberado (preenchido pelo Faturamento) deve ser maior ou igual a {percentual(meta_liberado)} do "
        "valor aprovado (preenchido pela obra - não aceita zerado).\n\n"
        "Como as mensagens são automatizadas, a cobrança continua até que as condições acima sejam cumpridas."
    )


def calcular_cobranca(d: DadosCC, hoje: date, meta_envio_pct: float = 95.0,
                      meta_liberado_pct: float = 98.5) -> SituacaoCobranca:
    """Status de cobrança do mês de apuração do CC (expressão 'StatusHoje' do fluxo SIM Cobranças)."""
    base = d.mes_apuracao.replace(day=1)
    ultimo = _ultimo_dia(base.year, base.month)
    dia_fech = min(int(d.fim_medicao or 1), ultimo)
    fechamento = base.replace(day=dia_fech)
    prazo_envio = fechamento + timedelta(days=int(d.meta_bm or 0))

    seguinte = "seguinte" in (d.competencia_emissao or "").casefold()
    mes_frs = proximo_mes(base) if seguinte else base
    dias_mes_frs = _ultimo_dia(mes_frs.year, mes_frs.month)
    # Sem Meta FRS o fluxo falhava; aqui o prazo vira o último dia do mês da FRS.
    dia_frs = min(int(d.meta_frs), dias_mes_frs) if d.meta_frs else dias_mes_frs
    prazo_frs = mes_frs + timedelta(days=max(dia_frs, 1) - 1)
    dias_frs = (prazo_frs - hoje).days

    previsto, enviado = _dec(d.previsto), _dec(d.enviado)
    aprovado, liberado = _dec(d.aprovado), _dec(d.liberado)
    fator_envio, fator_liberado = Decimal(str(meta_envio_pct)) / 100, Decimal(str(meta_liberado_pct)) / 100
    bm_enviado = (enviado > 0 and enviado >= previsto * fator_envio) or d.encerramento_manual
    frs_entregue = aprovado > 0 and liberado >= aprovado * fator_liberado
    pct_enviado = float(enviado / previsto * 100) if previsto > 0 else None
    pct_liberado = float(liberado / aprovado * 100) if aprovado > 0 else None

    if bm_enviado:
        if frs_entregue:
            status = FRS_CONCLUIDA
        elif dias_frs < 0:
            status = FRS_ATRASADA
        elif dias_frs == 0:
            status = FRS_ULTIMO_DIA
        elif dias_frs == 1:
            status = "FRS 1 dia"
        elif dias_frs <= 10:
            status = f"FRS {dias_frs} dias"
        else:
            status = AGUARDANDO_FRS
    elif hoje == fechamento:
        status = FECHAMENTO
    elif hoje == prazo_envio:
        status = ULTIMO_AVISO
    elif hoje >= prazo_envio + timedelta(days=10):
        status = ATRASADO_10
    elif hoje >= prazo_envio + timedelta(days=5):
        status = ATRASADO_5
    elif hoje > prazo_envio:
        status = ATRASADO
    else:
        status = AGUARDANDO

    if previsto <= 0:
        situacao_envio = ""
    elif enviado >= previsto * fator_envio:
        situacao_envio = f"({percentual(pct_enviado)} do Valor Previsto ✅ Dentro da meta)"
    elif d.encerramento_manual:
        situacao_envio = f"({percentual(pct_enviado)} do Valor Previsto ✅ Encerramento Manual)"
    else:
        situacao_envio = f"({percentual(pct_enviado)} do Valor Previsto ❌ Abaixo da meta de {percentual(meta_envio_pct)})"
    if aprovado <= 0:
        situacao_liberado = "(PENDÊNCIA: PREENCHIMENTO DE VALOR APROVADO ❌)"
    elif frs_entregue:
        situacao_liberado = f"({percentual(pct_liberado)} do Valor Aprovado ✅)"
    else:
        situacao_liberado = f"({percentual(pct_liberado)} do Valor Aprovado ❌)"

    mes_nome = MESES[base.month - 1]
    contexto = {
        "gestor": d.gestor or "", "cc": d.titulo, "obra": d.obra or "", "mes_referencia": mes_nome,
        "dia_fechamento": str(dia_fech), "meta_bm": str(int(d.meta_bm or 0)), "prazo_envio": data_br(prazo_envio),
        "prazo_frs": data_br(prazo_frs), "dias_restantes_frs": str(dias_frs),
        "valor_previsto": moeda(previsto), "valor_enviado": moeda(enviado), "situacao_envio": situacao_envio,
        "valor_aprovado": moeda(aprovado), "valor_liberado": moeda(liberado), "situacao_liberado": situacao_liberado,
        "valor_emitido": moeda(d.emitido), "regras_cobranca": _texto_regras(meta_envio_pct, meta_liberado_pct),
        "percentual_liberado": percentual(meta_liberado_pct),
        "email_gestor": d.email_gestor or "", "email_gerente": d.email_gerente or "",
    }
    return SituacaoCobranca(d, mes_nome, str(base.year), fechamento, prazo_envio, prazo_frs, dias_frs,
                            pct_enviado, pct_liberado, bool(bm_enviado), frs_entregue, status, contexto)


# ------------------------------------------------------------------ ASAP ----


@dataclass
class DadosBMAsap:
    id: int
    cc_id: int
    titulo: str
    cc: str
    cliente: str
    ano: str
    mes_referencia: str
    status: str
    valor_bm: Decimal | None
    valor_aprovado: Decimal | None
    valor_emitido: Decimal | None
    criado_em: datetime  # UTC
    atualizado_em: datetime  # UTC
    data_aprovacao_cliente: datetime | None  # UTC

    def contexto(self, params: dict) -> dict:
        return {
            "bm": self.titulo, "cc": self.cc, "cliente": self.cliente or "",
            "mes_referencia": f"{self.mes_referencia}/{self.ano}", "status": self.status,
            "valor_bm": moeda(self.valor_bm), "valor_aprovado": moeda(self.valor_aprovado),
            "valor_emitido": moeda(self.valor_emitido),
            "ultima_modificacao": data_br(para_brasilia(self.atualizado_em)),
            "aprovado_em": data_br(para_brasilia(self.data_aprovacao_cliente)),
            "dias_uteis_analise": str(params["asap_dias_uteis_analise"]),
        }


def analise_atrasada(bm: DadosBMAsap, agora_utc: datetime, dias_uteis: int = 3) -> bool:
    """Em análise do cliente há mais de N dias úteis (o fluxo usava 3 dias se criado seg/ter, senão 5)."""
    if bm.status != STATUS_ANALISE:
        return False
    limite = somar_dias_uteis(agora_brasilia(bm.criado_em), dias_uteis)
    return agora_brasilia(agora_utc) >= limite


def aprovado_sem_faturamento(bm: DadosBMAsap, agora_utc: datetime, horas: int = 24) -> bool:
    return (
        bm.status == STATUS_APROVADO
        and bm.data_aprovacao_cliente is not None
        and agora_utc - bm.data_aprovacao_cliente >= timedelta(hours=horas)
    )


def abaixo_do_bm(bm: DadosBMAsap, pct: float = 95.0, minimo: float = 100.0) -> bool:
    """Aprovado > 0, abaixo de 95% do BM e com diferença de pelo menos R$ 100 (fluxo BM REPROVADO)."""
    aprovado, valor = bm.valor_aprovado, bm.valor_bm
    if not aprovado or not valor or aprovado <= 0:
        return False
    return aprovado < valor * Decimal(str(pct)) / 100 and valor - aprovado >= Decimal(str(minimo))


def emitido_divergente(bm: DadosBMAsap, pct: float = 98.5, minimo: float = 100.0) -> bool:
    """Emitido abaixo de 98,5% do aprovado, com diferença de pelo menos R$ 100; os dois preenchidos."""
    if bm.valor_emitido is None or bm.valor_aprovado is None:
        return False
    return (bm.valor_emitido < bm.valor_aprovado * Decimal(str(pct)) / 100
            and bm.valor_aprovado - bm.valor_emitido >= Decimal(str(minimo)))


def momento_do_aviso(agora_utc: datetime, ultimo_aviso_utc: datetime | None, *, inicio: int, fim: int,
                     reforcos: list[int], intervalo_min_horas: int = 4) -> str | None:
    """Decide se um aviso recorrente (ASAP) sai agora. Só em dias úteis.

    - Primeiro aviso: dentro do horário comercial (inicio..fim, inclusive).
    - Reforço: no horário de reforço mais recente já alcançado hoje, se o último aviso foi antes desse horário
      e há pelo menos `intervalo_min_horas` horas.
    Retorna a referência do aviso ("inicial" ou "reforco:AAAA-MM-DD:HH") ou None.
    """
    local = agora_brasilia(agora_utc)
    if not dia_util(local.date()):
        return None
    if ultimo_aviso_utc is None:
        return "inicial" if inicio <= local.hour <= fim else None
    alcancados = [h for h in sorted(reforcos) if local.hour >= h]
    if not alcancados:
        return None
    slot = alcancados[-1]
    inicio_slot = datetime.combine(local.date(), datetime.min.time()).replace(hour=slot) - FUSO_BRASILIA
    if ultimo_aviso_utc < inicio_slot and agora_utc - ultimo_aviso_utc >= timedelta(hours=intervalo_min_horas):
        return f"reforco:{local.date().isoformat()}:{slot:02d}"
    return None


# --------------------------------------------------------- textos/e-mail ----

_CAMPO = re.compile(r"\{([a-z_]+)\}")


def preencher(modelo: str, contexto: dict) -> str:
    """Substitui {campo} pelo valor do contexto; campo desconhecido fica como está (aparece na prévia)."""
    return _CAMPO.sub(lambda m: str(contexto.get(m.group(1), m.group(0))), modelo or "")


_EMAIL = re.compile(r"^[^@\s;,]+@[^@\s;,]+\.[^@\s;,]+$")


def lista_emails(texto: str) -> tuple[list[str], list[str]]:
    """Separa por ; , ou espaço, tira repetidos (sem diferenciar maiúsculas). Retorna (válidos, inválidos)."""
    validos, invalidos, vistos = [], [], set()
    for parte in re.split(r"[;,\s]+", texto or ""):
        parte = parte.strip()
        if not parte or parte.casefold() in vistos:
            continue
        vistos.add(parte.casefold())
        (validos if _EMAIL.match(parte) else invalidos).append(parte)
    return validos, invalidos


def corpo_html(texto: str) -> str:
    """Texto simples -> HTML: escapa, mantém quebras de linha e destaca rótulos '- Campo:'."""
    linhas = []
    for linha in escape(texto).split("\n"):
        linha = re.sub(r"^(- [^:]{1,40}:)", r"<b>\1</b>", linha)
        linha = re.sub(r"^([A-ZÀ-ú][^:]{1,30}:)(\s)", r"<b>\1</b>\2", linha)
        linhas.append(linha)
    return ('<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;line-height:1.5">'
            + "<br>".join(linhas) + "</div>")
