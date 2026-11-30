"""Catálogo dos alertas: os avisos que os fluxos do Power Automate enviavam, agora gerados pelo SIM.

Origem (pacotes exportados do Power Automate, 2026-11-24):
- "Cópia de - SIM Cobranças 2" (SUPERUS, dias úteis às 11h30): status de cobrança de cada centro de custo
  no mês de apuração — fechamento, prazo de envio do BM, atrasos e prazo da FRS. Um e-mail a cada mudança
  de status.
- "COBRANÇA ATRASO BMs ASAP" (a cada hora): BM em análise do cliente sem movimentação e BM aprovado
  aguardando faturamento, com reforços.
- "BM REPROVADO" (a cada alteração de BM ASAP): aprovado abaixo de 95% do valor do BM e divergência entre
  valor emitido e aprovado.

Os textos usam campos entre chaves, preenchidos na hora do aviso (ver CAMPOS_*). Destinatários aceitam
e-mails fixos e os campos {email_gestor} e {email_gerente} do centro de custo SUPERUS. Os e-mails fixos
reais não ficam no código: são cadastrados na Central de alertas (ou importados dos fluxos).
"""
from __future__ import annotations

from dataclasses import dataclass

SUPERUS = "SUPERUS"
ASAP = "ASAP"


@dataclass(frozen=True)
class TipoAlerta:
    chave: str
    empresa: str
    grupo: str
    nome: str
    quando: str  # explicação da regra, mostrada na Central
    status_cobranca: str | None  # SUPERUS: status que dispara o aviso
    para: str
    copia: str
    assunto: str
    corpo: str
    gravidade: str = "aviso"  # info | aviso | critico (cor na tela)


CAMPOS_SUPERUS = {
    "gestor": "Gestor da obra",
    "cc": "Código do centro de custo",
    "obra": "Obra/Cliente",
    "mes_referencia": "Mês de apuração (nome do mês)",
    "dia_fechamento": "Dia do fechamento da medição",
    "meta_bm": "Prazo para envio do BM (dias corridos após o fechamento)",
    "prazo_envio": "Data limite de envio do BM",
    "prazo_frs": "Data limite da FRS",
    "dias_restantes_frs": "Dias até o prazo da FRS",
    "valor_previsto": "Valor previsto do mês",
    "valor_enviado": "Soma dos BMs do mês",
    "situacao_envio": "Percentual do previsto e se está dentro da meta",
    "valor_aprovado": "Soma do valor aprovado",
    "valor_liberado": "Soma do valor liberado",
    "situacao_liberado": "Percentual do aprovado já liberado",
    "valor_emitido": "Soma do valor emitido",
    "regras_cobranca": "Texto 'Como funciona a cobrança automática'",
    "percentual_liberado": "Meta de liberação da FRS (ex.: 98,5%)",
}
CAMPOS_ASAP = {
    "bm": "Título do BM",
    "cc": "Centro de custo",
    "cliente": "Cliente",
    "mes_referencia": "Mês/ano de referência",
    "status": "Status do BM",
    "valor_bm": "Valor do BM",
    "valor_aprovado": "Valor aprovado",
    "valor_emitido": "Valor emitido",
    "ultima_modificacao": "Data da última modificação",
    "aprovado_em": "Data da aprovação pelo cliente",
    "dias_uteis_analise": "Dias úteis de tolerância em análise",
}
DESTINATARIOS_DINAMICOS = {"email_gestor": "E-mail do gestor do CC (SUPERUS)",
                           "email_gerente": "E-mail(s) do gerente do CC (SUPERUS)"}

_PRAZOS_ENVIO = """Confira os prazos de envio:

Centro de Custos: {cc} {obra}
Mês de referência: {mes_referencia}
Data de fechamento: Dia {dia_fechamento}
Prazo para envio: {meta_bm} dias corridos ({prazo_envio}).
Prazo para FRS: {prazo_frs}
Valor Previsto: {valor_previsto}
Valor Enviado: {valor_enviado} {situacao_envio}

{regras_cobranca}

Atenciosamente,
Sistema Integrado de Medição (SIM)"""

_VALORES_FRS = """Centro de Custo: {cc} {obra}
Mês de referência: {mes_referencia}
Prazo para FRS: {prazo_frs}
Valor Previsto: {valor_previsto}
Valor do BM: {valor_enviado} {situacao_envio}
Valor Aprovado: {valor_aprovado}
Valor Liberado: {valor_liberado} {situacao_liberado}
Valor Emitido: {valor_emitido}"""

_FRS_FALTAM = """Prezado(a) Gestor(a) {gestor},

Faltam {dias_restantes_frs} dias até a data limite de emissão do seu centro de custo ({cc}). Por favor, fique atento \
ao prazo de emissão.

Fique por dentro do processo de liberação da FRS juntamente com o cliente. A não emissão dentro do prazo significa \
colocar em risco as obrigações financeiras do grupo.

""" + _VALORES_FRS + """

{regras_cobranca}

Atenciosamente,
Sistema Integrado de Medição (SIM)"""

SUPERUS_ALERTAS = (
    TipoAlerta(
        "sup_fechamento", SUPERUS, "Envio do BM", "Lembrete de fechamento",
        "No dia do fechamento da medição do mês de apuração.", "FECHAMENTO",
        "{email_gestor}", "", "🔒 Lembrete de Envio 🔒 {cc}",
        "Olá {gestor}, como vai?\n\nEstou passando aqui apenas para te lembrar de enviar seu BM da obra {cc} no SIM "
        "quando você finalizar o fechamento.\n\n" + _PRAZOS_ENVIO, "info",
    ),
    TipoAlerta(
        "sup_ultimo_aviso", SUPERUS, "Envio do BM", "Último dia de envio",
        "No último dia do prazo de envio do BM (fechamento + Meta BM dias).", "ULTIMO AVISO",
        "{email_gestor}", "", "⏳ Fechamento de Medição no SIM ⏳ {cc}",
        "Olá {gestor}, como vai?\n\nInformamos que hoje é o último dia de envio do BM dentro do prazo referente à "
        "medição de {mes_referencia}. Fique atento!\n\n" + _PRAZOS_ENVIO,
    ),
    TipoAlerta(
        "sup_atrasado", SUPERUS, "Envio do BM", "Medição atrasada",
        "No dia seguinte ao prazo de envio, se o BM do mês não atingiu 95% do previsto.", "ATRASADO",
        "{email_gestor}; {email_gerente}", "", "🛑 Medição Atrasada 🛑 {cc}",
        "Olá {gestor}, como vai?\n\nIdentificamos no sistema que o seu BM referente ao período {mes_referencia} ainda "
        "não foi recebido.\n\nPara garantir que o cronograma de faturamento não seja afetado, pedimos que realize o "
        "preenchimento no Sistema de Medição (SIM) assim que possível. Caso tenha enviado, confira as condições de "
        "envio.\n\n" + _PRAZOS_ENVIO, "critico",
    ),
    TipoAlerta(
        "sup_atrasado_5", SUPERUS, "Envio do BM", "Medição com 5 dias de atraso",
        "5 dias após o prazo de envio, se o BM ainda não atingiu 95% do previsto.", "ATRASADO 5 DIAS",
        "{email_gestor}; {email_gerente}", "", "🛑🛑 Medição com 5 dias de atraso 🛑🛑 {cc}",
        "Prezados,\n\nInformamos que a medição de {mes_referencia} encontra-se com 5 dias de atraso.\n\nO envio "
        "imediato dos dados é essencial para evitar o represamento de faturamento e garantir a conformidade dos "
        "indicadores da unidade. Por favor, regularize a situação no sistema o mais breve possível.\n\n"
        + _PRAZOS_ENVIO, "critico",
    ),
    TipoAlerta(
        "sup_atrasado_10", SUPERUS, "Envio do BM", "Medição com 10 dias de atraso",
        "10 dias após o prazo de envio, se o BM ainda não atingiu 95% do previsto.", "ATRASADO 10 DIAS",
        "{email_gestor}; {email_gerente}", "", "🛑🛑🛑 Medição com 10 dias de atraso 🛑🛑🛑 {cc}",
        "Prezados,\n\nO prazo para envio da medição expirou há 10 dias. Este atraso compromete o fechamento "
        "financeiro da empresa.\n\nPedimos prioridade total no envio destas informações via Sistema Integrado de "
        "Medição (SIM).\n\n" + _PRAZOS_ENVIO, "critico",
    ),
    TipoAlerta(
        "sup_frs_10", SUPERUS, "FRS", "FRS: faltam 10 dias",
        "BM enviado (≥ 95% do previsto ou encerramento manual) e faltam 10 dias para o prazo da FRS.", "FRS 10 dias",
        "{email_gestor}", "", "{cc} FALTAM 10 DIAS", _FRS_FALTAM, "info",
    ),
    TipoAlerta(
        "sup_frs_8", SUPERUS, "FRS", "FRS: faltam 8 dias",
        "Faltam 8 dias para o prazo da FRS e o valor liberado ainda não chegou a 98,5% do aprovado.", "FRS 8 dias",
        "{email_gestor}", "", "{cc} FALTAM 8 DIAS", _FRS_FALTAM, "info",
    ),
    TipoAlerta(
        "sup_frs_5", SUPERUS, "FRS", "FRS: faltam 5 dias",
        "Faltam 5 dias para o prazo da FRS e o valor liberado ainda não chegou a 98,5% do aprovado.", "FRS 5 dias",
        "{email_gestor}; {email_gerente}", "", "{cc} FALTAM 5 DIAS", _FRS_FALTAM,
    ),
    TipoAlerta(
        "sup_frs_2", SUPERUS, "FRS", "FRS: faltam 2 dias",
        "Faltam 2 dias para o prazo da FRS e o valor liberado ainda não chegou a 98,5% do aprovado.", "FRS 2 dias",
        "{email_gestor}; {email_gerente}", "", "{cc} FALTAM 2 DIAS", _FRS_FALTAM,
    ),
    TipoAlerta(
        "sup_frs_ultimo_dia", SUPERUS, "FRS", "FRS: último dia",
        "No dia do prazo da FRS, se o valor liberado não chegou a 98,5% do aprovado.", "FRS 1 dia (Último Dia)",
        "{email_gestor}; {email_gerente}", "", "{cc} ÚLTIMO DIA",
        "Prezados,\n\nHoje é o último dia para emissão dentro do prazo do centro de custo ({cc}) e nós ainda não "
        "identificamos a emissão desse centro de custo. Peço que fiquem atentos ao prazo de emissão.\n\n"
        + _VALORES_FRS + "\n\n{regras_cobranca}\n\nAtenciosamente,\nSistema Integrado de Medição (SIM)", "critico",
    ),
    TipoAlerta(
        "sup_frs_atrasada", SUPERUS, "FRS", "FRS em atraso",
        "Prazo da FRS vencido sem o valor liberado chegar a 98,5% do aprovado.", "FRS Atrasada",
        "{email_gestor}; {email_gerente}", "", "🛑 FRS em Atraso 🛑 {cc}",
        "Prezados,\n\nA FRS referente a {mes_referencia} está com o prazo de envio expirado.\n\nSolicitamos que o "
        "documento seja enviado para o FATURAMENTO para evitar que o processo de faturamento seja postergado, "
        "causando prejuízos financeiros à empresa.\n\n" + _VALORES_FRS
        + "\n\n{regras_cobranca}\n\nAtenciosamente,\nSistema Integrado de Medição (SIM)", "critico",
    ),
    TipoAlerta(
        "sup_frs_concluida", SUPERUS, "FRS", "Faturamento liberado",
        "Valor liberado ≥ 98,5% do aprovado: o mês está concluído e a cobrança passa para o mês seguinte.",
        "FRS Concluída",
        "{email_gestor}; {email_gerente}", "", "🎉✅ {cc} FATURADO ✅🎉",
        "Prezados,\n\nO centro de custo ({cc}) tem todo seu faturamento liberado. Seguimos para emissão.\n\n"
        + _VALORES_FRS + "\n\nCondição de conclusão: o valor liberado (preenchido pelo Faturamento) é maior ou igual a "
        "{percentual_liberado} do valor aprovado (preenchido pela obra). ✅\n\nAtenciosamente,\n"
        "Sistema Integrado de Medição (SIM)", "info",
    ),
)

ASAP_ALERTAS = (
    TipoAlerta(
        "asap_analise_atrasada", ASAP, "BM em análise", "BM em análise sem movimentação",
        "BM com status 'BM em Análise do Cliente' há mais de 3 dias úteis. Um aviso em horário comercial e um "
        "reforço por dia (14h) enquanto não mudar.", None,
        "", "", "ASAP - BM Atrasado — {bm}",
        "Prezados,\n\nO Boletim de Medição abaixo está sem movimentação há mais de {dias_uteis_analise} dias úteis:\n\n"
        "- BM: {bm}\n- Centro de custo: {cc}\n- Status: {status}\n- Última modificação: {ultima_modificacao}\n\n"
        "Solicitamos posicionamento urgente: a nota precisa ser emitida e o auxílio da operação é fundamental para "
        "o bem-estar da saúde financeira da empresa.\n\nAtenciosamente,\nSistema Integrado de Medição (SIM)",
        "critico",
    ),
    TipoAlerta(
        "asap_aprovado_sem_faturamento", ASAP, "Faturamento", "BM aprovado aguardando faturamento",
        "BM aprovado pelo cliente há mais de 24 horas e ainda não faturado. Um aviso em horário comercial e "
        "reforços às 8h e às 16h.", None,
        "", "", "ASAP - BM Aprovado Aguardando Faturamento 👎 — {bm}",
        "Prezados,\n\nO Boletim de Medição abaixo foi aprovado pelo cliente há mais de 1 dia e ainda não foi "
        "faturado:\n\n- BM: {bm}\n- Centro de custo: {cc}\n- Valor do BM: {valor_bm}\n- Status: {status}\n"
        "- Aprovado em: {aprovado_em}\n\nFavor providenciar o faturamento com urgência.\n\nAtenciosamente,\n"
        "Sistema Integrado de Medição (SIM)", "critico",
    ),
    TipoAlerta(
        "asap_abaixo_95", ASAP, "Valores", "BM aprovado abaixo de 95%",
        "Valor aprovado maior que zero, abaixo de 95% do valor do BM e com diferença de pelo menos R$ 100. "
        "Um aviso por combinação de valores.", None,
        "", "", "ASAP - BM Abaixo de 95% 👎 — {bm}",
        "Prezados,\n\nO Boletim de Medição abaixo foi aprovado pelo cliente com valor inferior a 95% do valor "
        "original apresentado:\n\n- BM: {bm}\n- Centro de custo: {cc}\n- Valor do BM: {valor_bm}\n"
        "- Valor Aprovado: {valor_aprovado}\n\nSolicitamos que sejam tomadas as providências necessárias junto ao "
        "cliente para revisão e aprovação do valor integral do BM ou justificativa para o ocorrido.\n\n"
        "Atenciosamente,\nSistema Integrado de Medição (SIM)",
    ),
    TipoAlerta(
        "asap_divergencia_emitido", ASAP, "Valores", "Divergência entre emitido e aprovado",
        "Valor emitido abaixo de 98,5% do aprovado, com diferença de pelo menos R$ 100. Um aviso por combinação "
        "de valores.", None,
        "", "", "ASAP - Divergência de Valores BM — {bm}",
        "Prezados,\n\nO Boletim de Medição abaixo apresenta divergência entre o Valor Emitido e o Valor Aprovado:\n\n"
        "- BM: {bm}\n- Centro de custo: {cc}\n- Valor Aprovado: {valor_aprovado}\n- Valor Emitido: {valor_emitido}\n\n"
        "Favor verificar e corrigir.\n\nAtenciosamente,\nSistema Integrado de Medição (SIM)",
    ),
)

TODOS = {t.chave: t for t in (*SUPERUS_ALERTAS, *ASAP_ALERTAS)}
POR_STATUS_SUPERUS = {t.status_cobranca: t for t in SUPERUS_ALERTAS}

# Parâmetros (valores originais dos fluxos). Editáveis na Central de alertas.
PARAMETROS_PADRAO = {
    "envio_email_ativo": False,  # liga o envio real; sem isso os avisos ficam só no SIM
    "destinatario_teste": "",  # se preenchido, TODOS os e-mails vão só para este endereço (fase de testes)
    "execucao_automatica": True,  # o SIM verifica os alertas sozinho enquanto está em uso
    "intervalo_minutos": 60,
    "superus_hora_minima": 11,  # o fluxo da SUPERUS rodava às 11h30, em dias úteis
    "superus_iniciar_mes_atual": True,  # CC sem mês de apuração passa a ser cobrado a partir do mês atual
    "meta_envio_pct": 95.0,  # BM enviado = soma dos BMs ≥ 95% do previsto
    "meta_liberado_pct": 98.5,  # FRS entregue = liberado ≥ 98,5% do aprovado
    "asap_dias_uteis_analise": 3,
    "asap_horas_aprovado": 24,
    "asap_horario_inicio": 8,
    "asap_horario_fim": 17,
    "asap_reforco_analise_horas": [14],
    "asap_reforco_aprovado_horas": [8, 16],
    "asap_abaixo_pct": 95.0,
    "asap_divergencia_pct": 98.5,
    "asap_diferenca_minima": 100.0,
}
