"""Central de alertas (Controle e Controle Geral): visão geral, configuração de cada alerta (destinatários e
texto), envio de e-mail e parâmetros, histórico e execução manual. Substitui a edição dos fluxos do Power
Automate."""
from collections import Counter

import pandas as pd
import streamlit as st

from sim.alertas import catalogo, motor, regras, servico
from sim.auth import exigir_controlador
from sim.errors import SimError
from sim.models import utcnow
from sim.ui import common as ui
from sim.ui.layout import estado_vazio, topo

NS = "central_alertas"
exigir_controlador()

topo(["O&S Gestão", "Central de alertas"])
st.title("Central de alertas", anchor=False)
st.caption("Visão geral das cobranças, configuração dos avisos e do envio de e-mail.")
ui.mostrar_flash()

envio = ui.carregar(servico.estado_envio)
ultima = servico.ultima_execucao()
(st.success if envio.liberado else st.info)(
    f"{envio.descricao}  Última verificação: "
    f"{regras.data_br(regras.para_brasilia(ultima)) if ultima else 'ainda não executada'}.",
    icon=":material/mark_email_read:" if envio.liberado else ":material/notifications:",
)

aba_geral, aba_config, aba_envio, aba_hist = st.tabs(
    ["Visão geral", "Alertas e mensagens", "Envio de e-mail e parâmetros", "Histórico e execução"]
)

# ----------------------------------------------------------- visão geral ----
with aba_geral:
    situacoes = ui.carregar(servico.cobranca_superus)
    hoje = regras.agora_brasilia(utcnow()).date()
    limite = regras.proximo_mes(hoje.replace(day=1))
    ativas = [s for s in situacoes if s.dados.mes_apuracao <= limite]
    pend_asap = ui.carregar(servico.pendencias_asap)

    st.subheader("SUPERUS · cobrança", anchor=False)
    c = st.columns(5)
    c[0].metric("CCs em cobrança", len(ativas))
    c[1].metric("Aguardando envio do BM", sum(1 for s in ativas if not s.bm_enviado))
    c[2].metric("BM atrasado", sum(1 for s in ativas if s.status.startswith("ATRASADO")))
    c[3].metric("FRS em prazo crítico", sum(1 for s in ativas if s.status.startswith("FRS ") and s.status != regras.FRS_ATRASADA))
    c[4].metric("FRS atrasada", sum(1 for s in ativas if s.status == regras.FRS_ATRASADA))
    if ativas:
        g1, g2 = st.columns(2)
        with g1:
            st.markdown("**Centros de custo por situação**")
            contagem = Counter(s.status for s in ativas)
            st.bar_chart(pd.DataFrame({"CCs": contagem}).sort_values("CCs", ascending=False), horizontal=True,
                         height=320)
        with g2:
            st.markdown("**Valores do mês de apuração (R$)**")
            st.dataframe(
                pd.DataFrame([{
                    "Previsto": float(sum((s.dados.previsto or 0) for s in ativas)),
                    "Enviado": float(sum(s.dados.enviado for s in ativas)),
                    "Aprovado": float(sum(s.dados.aprovado for s in ativas)),
                    "Liberado": float(sum(s.dados.liberado for s in ativas)),
                }]).T.rename(columns={0: "Total"}),
                width="stretch", column_config={"Total": st.column_config.NumberColumn(format="%.2f")},
            )
            sem_previsto = [s.dados.titulo for s in ativas if s.dados.previsto is None and not s.bm_enviado]
            if sem_previsto:
                st.warning(f"{len(sem_previsto)} CC(s) aguardando envio sem valor previsto no mês: "
                           "sem previsto, qualquer BM enviado conta como dentro da meta.", icon=":material/warning:")

    st.subheader("ASAP · BMs", anchor=False)
    a = st.columns(4)
    a[0].metric("BMs com pendência", len(pend_asap))
    for col, (chave, rotulo) in zip(a[1:], list(servico.PROBLEMAS_ASAP.items())[:3]):
        col.metric(rotulo, sum(1 for p in pend_asap if rotulo in p.problemas))

    st.subheader("Avisos gerados (30 dias)", anchor=False)
    resumo = ui.carregar(servico.resumo_avisos, 30)
    if not resumo:
        st.caption("Nenhum aviso nos últimos 30 dias.")
    else:
        st.dataframe(
            pd.DataFrame([
                {"Alerta": catalogo.TODOS[k].nome if k in catalogo.TODOS else k,
                 "Empresa": catalogo.TODOS[k].empresa if k in catalogo.TODOS else "",
                 **{motor.SITUACOES.get(sit, sit): n for sit, n in v.items()}}
                for k, v in resumo.items()
            ]).fillna(0), hide_index=True, width="stretch",
        )

# ------------------------------------------------------ alertas/mensagens ----
with aba_config:
    cfgs = ui.carregar(servico.listar_configs)
    st.caption("Ligue/desligue cada aviso e ajuste destinatários e texto. Campos entre chaves, como {cc}, são "
               "preenchidos na hora. Desligar um aviso também tira ele da área de Alertas (não é registrado).")
    empresa = st.segmented_control("Empresa", ["SUPERUS", "ASAP"], default="SUPERUS", key=ui.chave(NS, "emp"))
    tipos = [t for t in catalogo.TODOS.values() if t.empresa == (empresa or "SUPERUS")]
    st.dataframe(
        pd.DataFrame([{"Ligado": cfgs[t.chave].ativo, "Grupo": t.grupo, "Alerta": t.nome, "Quando": t.quando,
                       "Para": cfgs[t.chave].para or "—", "Cópia": cfgs[t.chave].copia or "—"} for t in tipos]),
        hide_index=True, width="stretch",
        column_config={"Ligado": st.column_config.CheckboxColumn(), "Quando": st.column_config.TextColumn(width="large")},
    )
    escolhido = st.selectbox("Editar alerta", tipos, format_func=lambda t: f"{t.grupo} · {t.nome}",
                             key=ui.chave(NS, "editar", empresa))
    cfg = cfgs[escolhido.chave]
    k = lambda nome: ui.chave(NS, nome, escolhido.chave)  # noqa: E731
    st.info(escolhido.quando, icon=":material/rule:")
    ativo = st.toggle("Alerta ligado", value=cfg.ativo, key=k("ativo"))
    campos_dest = catalogo.DESTINATARIOS_DINAMICOS if escolhido.empresa == catalogo.SUPERUS else {}
    ajuda_dest = "Separe por ponto e vírgula." + (
        " Use {email_gestor} e {email_gerente} para os e-mails cadastrados no centro de custo." if campos_dest else "")
    para = st.text_input("Para", value=cfg.para, key=k("para"), help=ajuda_dest)
    copia = st.text_input("Cópia (Cc)", value=cfg.copia or "", key=k("copia"), help=ajuda_dest)
    assunto = st.text_input("Assunto", value=cfg.assunto, key=k("assunto"))
    corpo = st.text_area("Mensagem", value=cfg.corpo, height=320, key=k("corpo"))
    campos = catalogo.CAMPOS_SUPERUS if escolhido.empresa == catalogo.SUPERUS else catalogo.CAMPOS_ASAP
    with st.expander("Campos disponíveis", icon=":material/data_object:"):
        st.markdown("\n".join(f"- `{{{nome}}}` — {desc}" for nome, desc in campos.items()))
    b1, b2, b3 = st.columns([1, 1, 2])
    if b1.button("Salvar", type="primary", icon=":material/save:", key=k("salvar")):
        ui.executar(NS, lambda: servico.salvar_config(escolhido.chave, ativo=ativo, para=para, copia=copia,
                                                      assunto=assunto, corpo=corpo),
                    f"Alerta '{escolhido.nome}' salvo.")
    if b2.button("Prévia", icon=":material/preview:", key=k("previa")):
        try:
            p = servico.previa(escolhido.chave, para, copia, assunto, corpo)
        except SimError as exc:
            st.error(exc.message)
        else:
            with st.container(border=True):
                st.caption(f"Para: {p['para'] or '—'} · Cc: {p['copia'] or '—'} (dados de exemplo)")
                st.markdown(f"**{p['assunto']}**")
                st.html(p["html"])
    if b3.button("Restaurar texto original", icon=":material/restart_alt:", key=k("restaurar")):
        ui.executar(NS, lambda: servico.restaurar_texto_padrao(escolhido.chave),
                    "Assunto e mensagem voltaram ao texto original.", reiniciar_ns=[NS])
    ui.resumo_erros(NS, {"para": "Para", "copia": "Cópia", "assunto": "Assunto", "corpo": "Mensagem"})

# ------------------------------------------------- envio e parâmetros ----
with aba_envio:
    p = ui.carregar(servico.obter_parametros)
    st.markdown("#### Envio de e-mail")
    st.markdown(
        f"- Servidor de e-mail (configurado pelo TI no servidor): **{'configurado' if envio.configurado else 'não configurado'}**"
        f" — modo `{envio.modo}`" + (f", remetente `{envio.remetente}`" if envio.remetente else "") + "\n"
        "- Enquanto o envio estiver desligado, os avisos são gerados normalmente e ficam visíveis em **Alertas** "
        "para quem tem acesso ao centro de custo."
    )
    with st.form(ui.chave(NS, "form_param")):
        envio_ativo = st.toggle("Enviar e-mails", value=bool(p["envio_email_ativo"]),
                                help="Só tem efeito com o servidor de e-mail configurado (variáveis SIM_EMAIL_* / SMTP).")
        teste = st.text_input("Destinatário de teste", value=p["destinatario_teste"],
                              help="Preenchido: TODOS os e-mails vão só para este endereço, com [TESTE SIM] no "
                                   "assunto. Use na validação com o TI e apague para valer de verdade.")
        st.markdown("#### Execução")
        e1, e2 = st.columns(2)
        automatica = e1.toggle("Verificar automaticamente enquanto o SIM está em uso", value=bool(p["execucao_automatica"]))
        intervalo = e2.number_input("Intervalo (minutos)", 5, 1440, int(p["intervalo_minutos"]))
        st.markdown("#### Regras")
        r1, r2, r3 = st.columns(3)
        meta_envio = r1.number_input("Meta de envio do BM (% do previsto)", 1.0, 100.0, float(p["meta_envio_pct"]), 0.5)
        meta_lib = r2.number_input("FRS entregue (% liberado do aprovado)", 1.0, 100.0, float(p["meta_liberado_pct"]), 0.5)
        hora_sup = r3.number_input("SUPERUS: verificar a partir de (hora)", 0, 23, int(p["superus_hora_minima"]))
        r4, r5, r6 = st.columns(3)
        dias_analise = r4.number_input("ASAP: dias úteis em análise", 1, 30, int(p["asap_dias_uteis_analise"]))
        horas_aprov = r5.number_input("ASAP: horas aprovado sem faturar", 1, 240, int(p["asap_horas_aprovado"]))
        dif_min = r6.number_input("ASAP: diferença mínima (R$)", 0.0, 1_000_000.0, float(p["asap_diferenca_minima"]), 10.0)
        r7, r8, r9 = st.columns(3)
        abaixo = r7.number_input("ASAP: aprovado abaixo de (% do BM)", 1.0, 100.0, float(p["asap_abaixo_pct"]), 0.5)
        diverg = r8.number_input("ASAP: emitido abaixo de (% do aprovado)", 1.0, 100.0, float(p["asap_divergencia_pct"]), 0.5)
        iniciar = r9.toggle("SUPERUS: CC sem mês de apuração começa no mês atual", value=bool(p["superus_iniciar_mes_atual"]))
        h1, h2 = st.columns(2)
        horario = h1.slider("ASAP: horário comercial do 1º aviso", 0, 23,
                            (int(p["asap_horario_inicio"]), int(p["asap_horario_fim"])))
        reforco_txt = h2.text_input(
            "ASAP: horários de reforço (análise | aprovado)",
            f"{', '.join(map(str, p['asap_reforco_analise_horas']))} | {', '.join(map(str, p['asap_reforco_aprovado_horas']))}",
        )
        if st.form_submit_button("Salvar parâmetros", type="primary", icon=":material/save:"):
            def _horas(txt):
                return sorted({int(h) for h in txt.replace(";", ",").split(",") if h.strip()})

            try:
                analise_txt, aprovado_txt = (reforco_txt.split("|") + [""])[:2]
                novos = {
                    "envio_email_ativo": envio_ativo, "destinatario_teste": teste.strip(),
                    "execucao_automatica": automatica, "intervalo_minutos": int(intervalo),
                    "meta_envio_pct": meta_envio, "meta_liberado_pct": meta_lib, "superus_hora_minima": int(hora_sup),
                    "superus_iniciar_mes_atual": iniciar, "asap_dias_uteis_analise": int(dias_analise),
                    "asap_horas_aprovado": int(horas_aprov), "asap_diferenca_minima": dif_min,
                    "asap_abaixo_pct": abaixo, "asap_divergencia_pct": diverg,
                    "asap_horario_inicio": horario[0], "asap_horario_fim": horario[1],
                    "asap_reforco_analise_horas": _horas(analise_txt), "asap_reforco_aprovado_horas": _horas(aprovado_txt),
                }
            except ValueError:
                st.error("Horários de reforço: use horas separadas por vírgula, ex.: 14 | 8, 16")
            else:
                ui.executar(NS, lambda: servico.salvar_parametros(novos), "Parâmetros salvos.")
    if envio_ativo and not envio.configurado:
        st.warning("O envio está ligado aqui, mas o servidor de e-mail ainda não foi configurado: nada será enviado "
                   "até o TI configurar.", icon=":material/warning:")
    ui.resumo_erros(NS, {"destinatario_teste": "Destinatário de teste", "parametros": "Parâmetros"})
    with st.expander("O que o TI precisa configurar para liberar o e-mail", icon=":material/dns:"):
        st.markdown(
            "Variáveis de ambiente do servidor do SIM (nunca no código):\n\n"
            "```\nSIM_EMAIL_MODO=smtp\nSIM_EMAIL_REMETENTE=<conta que envia, ex.: a do SIM>\n"
            "SIM_SMTP_HOST=smtp.office365.com\nSIM_SMTP_PORTA=587\nSIM_SMTP_STARTTLS=true\n"
            "SIM_SMTP_USUARIO=<conta>\nSIM_SMTP_SENHA=<senha ou senha de app>\n```\n"
            "No Microsoft 365 a conta precisa ter **SMTP AUTH** liberado. Para testar sem enviar de verdade, "
            "use `SIM_EMAIL_MODO=arquivo` (grava cada e-mail como .eml na pasta de dados).\n\n"
            "Fora do horário de uso do SIM, a verificação pode rodar pelo Agendador de Tarefas: "
            "`python -m sim.alertas executar` (a cada hora, por exemplo)."
        )

# ---------------------------------------------------- histórico/execução ----
with aba_hist:
    x1, x2, _ = st.columns([1, 1, 2])
    if x1.button("Simular agora", icon=":material/science:", help="Mostra o que seria gerado agora, sem gravar."):
        st.session_state[ui.chave(NS, "resultado")] = ui.carregar(servico.executar_agora, simular=True)
    if x2.button("Executar agora", type="primary", icon=":material/play_arrow:",
                 help="Gera os avisos pendentes agora (e envia, se o e-mail estiver liberado)."):
        st.session_state[ui.chave(NS, "resultado")] = ui.carregar(servico.executar_agora, simular=False)
    res = st.session_state.get(ui.chave(NS, "resultado"))
    if res is not None:
        with st.container(border=True):
            st.markdown(f"**{'Simulação' if res.simulacao else 'Execução'}**: {len(res.novos)} aviso(s) novo(s), "
                        f"{res.status_atualizados} status de cobrança alterado(s), {res.enviados} e-mail(s) enviado(s)"
                        + (f", {res.falhas} falha(s)" if res.falhas else "") + ".")
            for obs in res.observacoes:
                st.caption(obs)
            if res.meses_avancados:
                st.caption("Mês de apuração avançado (FRS concluída): " + ", ".join(res.meses_avancados))
            if res.novos:
                st.dataframe(pd.DataFrame(res.novos)[["empresa", "tipo", "titulo", "assunto", "para", "situacao"]],
                             hide_index=True, width="stretch")

    st.markdown("#### Histórico")
    f1, f2, f3, f4 = st.columns(4)
    dias = f1.selectbox("Período", [1, 7, 30, 90, 365], index=2, format_func=lambda d: f"Últimos {d} dias")
    emp = f2.selectbox("Empresa", [None, "SUPERUS", "ASAP"], format_func=lambda e: e or "Todas")
    chave = f3.selectbox("Alerta", [None, *catalogo.TODOS], format_func=lambda c: catalogo.TODOS[c].nome if c else "Todos")
    sit = f4.selectbox("Situação", [None, *motor.SITUACOES], format_func=lambda s: motor.SITUACOES[s] if s else "Todas")
    registros = ui.carregar(servico.avisos, dias, empresa=emp, chave=chave, situacao=sit)
    if not registros:
        estado_vazio("Nenhum aviso com esses filtros.")
    else:
        tabela = pd.DataFrame([
            {"id": r.id, "Quando": regras.para_brasilia(r.criado_em),
             "Alerta": catalogo.TODOS[r.chave_alerta].nome if r.chave_alerta in catalogo.TODOS else r.chave_alerta,
             "Registro": r.titulo, "Situação": motor.SITUACOES.get(r.situacao, r.situacao), "Para": r.para,
             "Cópia": r.copia, "Assunto": r.assunto, "Erro": r.erro}
            for r in registros
        ])
        selecao = st.dataframe(
            tabela, hide_index=True, width="stretch", on_select="rerun", selection_mode="multi-row",
            column_config={"id": None, "Quando": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm")},
            key=ui.chave(NS, "historico"),
        )
        linhas = selecao.selection.rows if selecao else []
        if linhas:
            escolhidos = [int(tabela.iloc[i]["id"]) for i in linhas]
            if len(escolhidos) == 1:
                r = next(x for x in registros if x.id == escolhidos[0])
                with st.container(border=True):
                    st.markdown(f"**{r.assunto}**")
                    st.text(r.corpo)
            if st.button(f"Pôr {len(escolhidos)} aviso(s) na fila de envio", icon=":material/send:",
                         help="Para avisos que falharam ou que ficaram só no SIM (envio desligado na época)."):
                ui.executar(NS, lambda: servico.reenviar(escolhidos), "Avisos colocados na fila de envio.")
