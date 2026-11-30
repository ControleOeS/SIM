"""Alertas: situação de cobrança e avisos dos centros de custo que a pessoa acessa (substitui os e-mails
do Power Automate dentro do SIM). Todos os perfis; cada um vê só o seu escopo (sim/alertas/servico.py)."""
import pandas as pd
import streamlit as st

from sim.alertas import catalogo, motor, regras, servico
from sim.models import utcnow
from sim.ui import common as ui
from sim.ui.layout import estado_vazio, topo

NS = "alertas"
CORES = {"critico": "🔴", "aviso": "🟠", "info": "🔵"}

topo(["O&S Gestão", "Alertas"])
st.title("Alertas", anchor=False)
st.caption("Prazos de envio do BM, FRS e faturamento dos centros de custo que você acessa. "
           "As mesmas regras dos e-mails automáticos do SIM antigo.")
ui.mostrar_flash()

abas = []
if servico.ve_superus():
    abas.append("SUPERUS · Cobrança do mês")
if servico.ve_asap():
    abas.append("ASAP · BMs com pendência")
abas.append("Avisos recebidos")
guias = dict(zip(abas, st.tabs(abas)))


def _status_rotulo(status: str) -> str:
    tipo = catalogo.POR_STATUS_SUPERUS.get(status)
    if status in (regras.AGUARDANDO, regras.AGUARDANDO_FRS):
        return f"⚪ {status}"
    if status == regras.FRS_CONCLUIDA:
        return f"🟢 {status}"
    return f"{CORES.get(tipo.gravidade if tipo else 'aviso', '🟠')} {status}"


if "SUPERUS · Cobrança do mês" in guias:
    with guias["SUPERUS · Cobrança do mês"]:
        situacoes = ui.carregar(servico.cobranca_superus)
        hoje = regras.agora_brasilia(utcnow()).date()
        # Obras paradas ficavam com o mês de apuração no futuro (ex.: 2030); o mês só avança 1 por vez.
        limite = regras.proximo_mes(hoje.replace(day=1))
        suspensas = [s for s in situacoes if s.dados.mes_apuracao > limite]
        ativas = [s for s in situacoes if s not in suspensas]
        if not ativas:
            estado_vazio("Nenhum centro de custo SUPERUS em cobrança.", " Os CCs aparecem aqui quando têm mês de apuração.")
        else:
            atencao = [s for s in ativas if s.status not in (regras.AGUARDANDO, regras.AGUARDANDO_FRS, regras.FRS_CONCLUIDA)]
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Centros de custo", len(ativas))
            c2.metric("Envio do BM atrasado", sum(1 for s in ativas if s.status.startswith("ATRASADO")))
            c3.metric("FRS vencendo (≤ 10 dias)", sum(1 for s in ativas if s.status.startswith("FRS ") and "Atrasada" not in s.status))
            c4.metric("FRS atrasada", sum(1 for s in ativas if s.status == regras.FRS_ATRASADA))
            so_atencao = st.toggle("Mostrar só o que precisa de atenção", value=bool(atencao), key=ui.chave(NS, "atencao"))
            lista = atencao if so_atencao else ativas
            st.dataframe(
                pd.DataFrame([
                    {
                        "Situação": _status_rotulo(s.status),
                        "Centro de Custo": s.dados.titulo,
                        "Obra/Cliente": s.dados.obra,
                        "Gestor": s.dados.gestor,
                        "Apuração": f"{s.mes_nome}/{s.ano}",
                        "Fase": s.fase + (" (enc. manual)" if s.dados.encerramento_manual else ""),
                        "Fechamento": s.fechamento,
                        "Prazo envio BM": s.prazo_envio,
                        "Previsto (R$)": float(s.dados.previsto) if s.dados.previsto is not None else None,
                        "Enviado (R$)": float(s.dados.enviado),
                        "% do previsto": s.pct_enviado,
                        "Prazo FRS": s.prazo_frs,
                        "Dias p/ FRS": s.dias_restantes_frs,
                        "Aprovado (R$)": float(s.dados.aprovado),
                        "Liberado (R$)": float(s.dados.liberado),
                        "% liberado": s.pct_liberado,
                    }
                    for s in lista
                ]),
                hide_index=True, width="stretch",
                column_config={
                    "Fechamento": st.column_config.DateColumn(format="DD/MM/YYYY"),
                    "Prazo envio BM": st.column_config.DateColumn(format="DD/MM/YYYY"),
                    "Prazo FRS": st.column_config.DateColumn(format="DD/MM/YYYY"),
                    **{c: st.column_config.NumberColumn(format="%.2f") for c in
                       ("Previsto (R$)", "Enviado (R$)", "Aprovado (R$)", "Liberado (R$)")},
                    "% do previsto": st.column_config.NumberColumn(format="%.1f%%"),
                    "% liberado": st.column_config.NumberColumn(format="%.1f%%"),
                },
            )
            with st.expander("Como a situação é calculada", icon=":material/help:"):
                st.markdown(
                    "- **Envio do BM**: o BM do mês conta como enviado quando a soma dos BMs chega a **95% do valor "
                    "previsto**, ou quando o Controle faz o encerramento manual do mês. Antes disso: lembrete no "
                    "dia do fechamento, último dia do prazo e atrasos de 1, 5 e 10 dias.\n"
                    "- **FRS**: depois do envio, conta o prazo da FRS (Meta FRS, no mês corrente ou seguinte conforme "
                    "a competência de emissão). A FRS é entregue quando o **valor liberado chega a 98,5% do "
                    "aprovado**; aí o mês é concluído e a cobrança passa para o mês seguinte.\n"
                    "- Sem valor previsto cadastrado, qualquer BM enviado conta como dentro da meta."
                )
        if suspensas:
            st.caption(f"{len(suspensas)} CC(s) com cobrança suspensa (mês de apuração no futuro): "
                       + ", ".join(f"{s.dados.titulo} ({s.mes_nome}/{s.ano})" for s in suspensas))

if "ASAP · BMs com pendência" in guias:
    with guias["ASAP · BMs com pendência"]:
        pendencias = ui.carregar(servico.pendencias_asap)
        if not pendencias:
            estado_vazio("Nenhum BM ASAP com pendência.", " BMs em análise ou aprovados aparecem aqui quando passam do prazo.")
        else:
            st.dataframe(
                pd.DataFrame([
                    {
                        "Pendência": " · ".join(p.problemas),
                        "BM": p.dados.titulo,
                        "Centro de Custo": p.dados.cc,
                        "Referência": f"{p.dados.mes_referencia}/{p.dados.ano}",
                        "Status": p.dados.status,
                        "Valor BM (R$)": float(p.dados.valor_bm or 0),
                        "Aprovado (R$)": float(p.dados.valor_aprovado or 0),
                        "Emitido (R$)": None if p.dados.valor_emitido is None else float(p.dados.valor_emitido),
                        "Última modificação": regras.para_brasilia(p.dados.atualizado_em),
                    }
                    for p in pendencias
                ]),
                hide_index=True, width="stretch",
                column_config={
                    **{c: st.column_config.NumberColumn(format="%.2f") for c in
                       ("Valor BM (R$)", "Aprovado (R$)", "Emitido (R$)")},
                    "Última modificação": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"),
                },
            )

with guias["Avisos recebidos"]:
    f1, f2 = st.columns([1, 3])
    dias = f1.selectbox("Período", [7, 30, 90, 365], index=2, format_func=lambda d: f"Últimos {d} dias",
                        key=ui.chave(NS, "dias"))
    registros = ui.carregar(servico.avisos, dias)
    if not registros:
        estado_vazio("Nenhum aviso no período.",
                     " Os avisos são gerados automaticamente quando a situação de um centro de custo ou BM muda.")
    else:
        for r in registros[:200]:
            tipo = catalogo.TODOS.get(r.chave_alerta)
            icone = CORES.get(tipo.gravidade if tipo else "aviso", "🟠")
            quando = regras.data_br(regras.para_brasilia(r.criado_em))
            with st.expander(f"{icone} {quando} · {tipo.nome if tipo else r.chave_alerta} · {r.titulo}"):
                st.caption(f"{r.empresa} · {motor.SITUACOES.get(r.situacao, r.situacao)}"
                           + (f" · Para: {r.para}" if r.para else ""))
                st.markdown(f"**{r.assunto}**")
                st.text(r.corpo)
        if len(registros) > 200:
            st.caption(f"Mostrando os 200 mais recentes de {len(registros)}.")
