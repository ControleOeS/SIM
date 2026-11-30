"""Lê os pacotes exportados do Power Automate e copia os destinatários (Para/Cc) de cada e-mail para a
configuração dos alertas do SIM. Os textos não são importados: o SIM usa as versões do catálogo.

Os e-mails ficam só no banco (configuração editável na Central), nunca no código.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from sim.alertas import motor
from sim.database import session_scope
from sim.models import AlertaConfig

# Trecho do assunto original -> alerta do SIM.
ASSUNTOS = (
    ("Lembrete de Envio", "sup_fechamento"),
    ("Fechamento de Medição", "sup_ultimo_aviso"),
    ("Medição Atrasada", "sup_atrasado"),
    ("5 dias de atraso", "sup_atrasado_5"),
    ("10 dias de atraso", "sup_atrasado_10"),
    ("FALTAM 10 DIAS", "sup_frs_10"),
    ("FALTAM 8 DIAS", "sup_frs_8"),
    ("FALTAM 5 DIAS", "sup_frs_5"),
    ("FALTAM 2 DIAS", "sup_frs_2"),
    ("ÚLTIMO DIA", "sup_frs_ultimo_dia"),
    ("FRS em Atraso", "sup_frs_atrasada"),
    ("FATURADO", "sup_frs_concluida"),
    ("BM Atrasado", "asap_analise_atrasada"),
    ("Aguardando Faturamento", "asap_aprovado_sem_faturamento"),
    ("Abaixo de 95%", "asap_abaixo_95"),
    ("Divergência de Valores", "asap_divergencia_emitido"),
)
_CAMPOS = {"Email": "{email_gestor}", "EmailGerente": "{email_gerente}"}


def _converter(texto: str | None) -> str:
    """Expressões do Power Automate -> campos do SIM; o que não for e-mail ou campo conhecido é descartado."""
    texto = re.sub(r"@\{items\('[^']+'\)\?\['(\w+)'\]\}", lambda m: _CAMPOS.get(m.group(1), ""), texto or "")
    partes = [p.strip() for p in re.split(r"[;,]", texto)]
    return "; ".join(p for p in partes if p and ("@" in p or p in _CAMPOS.values()))


def _emails(no, saida: list[dict]) -> None:
    if isinstance(no, dict):
        host = (no.get("inputs") or {}).get("host", {}) if isinstance(no.get("inputs"), dict) else {}
        if host.get("operationId") == "SendEmailV2":
            p = no["inputs"]["parameters"]
            saida.append({"assunto": p.get("emailMessage/Subject", ""), "para": p.get("emailMessage/To"),
                          "copia": p.get("emailMessage/Cc")})
        for valor in no.values():
            _emails(valor, saida)
    elif isinstance(no, list):
        for valor in no:
            _emails(valor, saida)


def ler_fluxos(pasta: Path) -> dict[str, dict]:
    destinatarios: dict[str, dict] = {}
    for definicao in sorted(pasta.rglob("definition.json")):
        emails: list[dict] = []
        _emails(json.loads(definicao.read_text(encoding="utf-8")), emails)
        for e in emails:
            chave = next((c for trecho, c in ASSUNTOS if trecho.casefold() in e["assunto"].casefold()), None)
            if chave and chave not in destinatarios:
                destinatarios[chave] = {"para": _converter(e["para"]), "copia": _converter(e["copia"])}
    return destinatarios


def aplicar(pasta: Path, gravar: bool) -> dict[str, dict]:
    destinatarios = ler_fluxos(pasta)
    if gravar:
        with session_scope() as s:
            cfgs = motor.configs(s)
            for chave, d in destinatarios.items():
                cfg: AlertaConfig = cfgs[chave]
                cfg.para, cfg.copia = d["para"] or cfg.para, d["copia"] or None
    return destinatarios
