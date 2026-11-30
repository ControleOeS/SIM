"""Importação do histórico do SIM antigo da ASAP (listas "Lista de Apoio ASAP" e "BMs ASAP").

- Lista de Apoio ASAP -> asap_centros_custo (casados pelo título do CC)
- BMs ASAP            -> asap_bms

A exportação da ASAP não traz a coluna ID, então cada BM é identificado por centro de custo +
título + data de criação. Com isso a importação é repetível: CC já cadastrado e BM já importado
são mantidos como estão, sem sobrescrever o que foi alterado no SIM novo.

Regras:
- CC repetido na lista (mesmo título): vale a primeira linha; as outras saem no relatório.
- Período padronizado só na caixa ("MENSAL" -> "Mensal"), sem mudar o significado.
- BM sem Valor Aprovado: recebe o Valor BM (a coluna é obrigatória no SIM novo), com aviso.
- BM sem centro de custo, sem valor ou sem mês/ano: fica de fora, com o motivo no relatório.
- Anexos não vêm na exportação. Para editar um BM importado no SIM novo é preciso anexar um arquivo.

Sem --aplicar, só mostra o relatório (nada é gravado).

Executar:  python -m sim.importacao_asap <pasta com as exportações> [--aplicar]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select

from sim.bootstrap import inicializar
from sim.database import session_scope
from sim.formatters import normalizar_chave
from sim.importacao_legado import Relatorio, _dinheiro, _numero, _texto, _utc, _vazio
from sim.leitura_listas import ler_lista
from sim.models import AsapBM, AsapCentroCusto, Empresa
from sim.services.asap import EMPRESA

COLUNAS = {
    "Lista de Apoio ASAP": [
        "Title", "Cliente", "Nº do Contrato", "Cidade", "Inicio de Medição", "Fim de Medição", "E-mail",
        "Meta BM", "Período", "Created", "Modified",
    ],
    "BMs ASAP": [
        "Title", "Centro de Custo", "Ano", "Mês de Referência", "Valor BM", "Valor Aprovado", "Valor Emitido",
        "FRS", "Status", "Observações", "Valor Liberado", "Glosa", "Created", "Modified", "UltimoAlerta",
        "DataAprovacaoCliente",
    ],
}


def _ler(pasta: Path, lista: str, rel: Relatorio) -> list[dict]:
    leitura = ler_lista(pasta, lista, COLUNAS[lista])
    rel.avisos.extend(leitura.avisos)
    return leitura.registros


def _periodo(valor) -> str | None:
    texto = _texto(valor)
    return texto[:1].upper() + texto[1:].lower() if texto else None


def _importar_centros(session, apoio: list[dict], rel: Relatorio) -> dict[str, AsapCentroCusto]:
    empresa_id = session.scalar(select(Empresa.id).where(Empresa.codigo == EMPRESA))
    centros: dict[str, AsapCentroCusto] = {}
    vistos: dict[str, dict] = {}
    for item in apoio:
        titulo = _texto(item["Title"])
        if titulo is None:
            rel.ignorados.append("Centro de custo ASAP sem título (linha vazia).")
            continue
        chave = normalizar_chave(titulo)
        if chave in vistos:
            primeiro = vistos[chave]
            diferencas = [
                f"{coluna}: '{_texto(primeiro[coluna]) or ''}' x '{_texto(item[coluna]) or ''}'"
                for coluna in ("Cliente", "Inicio de Medição", "Fim de Medição", "E-mail", "Período")
                if _texto(primeiro[coluna]) != _texto(item[coluna])
            ]
            rel.avisos.append(
                f"CC ASAP '{titulo}' aparece mais de uma vez na lista; mantida a primeira linha"
                + (f" (diferenças: {'; '.join(diferencas)})." if diferencas else " (linhas iguais).")
            )
            continue
        vistos[chave] = item
        existente = session.scalar(select(AsapCentroCusto).where(AsapCentroCusto.titulo_chave == chave))
        if existente:
            centros[chave] = existente
            rel.contagem["Centros de custo ASAP já existentes (mantidos)"] += 1
            continue
        faltando = [c for c in ("Cliente", "Inicio de Medição", "Fim de Medição", "E-mail") if _vazio(item[c])]
        if faltando:
            rel.ignorados.append(f"CC ASAP '{titulo}': sem {', '.join(faltando)} (obrigatórios no SIM novo).")
            continue
        cc = AsapCentroCusto(
            empresa_id=empresa_id,
            titulo=titulo,
            titulo_chave=chave,
            cliente=_texto(item["Cliente"]),
            numero_contrato=_texto(item["Nº do Contrato"]),
            cidade=_texto(item["Cidade"]),
            inicio_medicao=_numero(item["Inicio de Medição"]),
            fim_medicao=_numero(item["Fim de Medição"]),
            email=_texto(item["E-mail"]),
            meta_bm=_numero(item["Meta BM"]),
            periodo=_periodo(item["Período"]),
            criado_em=_utc(item["Created"]),
            atualizado_em=_utc(item["Modified"]),
        )
        session.add(cc)
        session.flush()
        centros[chave] = cc
        rel.contagem["Centros de custo ASAP importados"] += 1
    return centros


def _importar_bms(session, bms: list[dict], centros: dict[str, AsapCentroCusto], rel: Relatorio) -> None:
    existentes = {
        (cc_id, titulo, criado) for cc_id, titulo, criado in session.execute(
            select(AsapBM.centro_custo_id, AsapBM.titulo, AsapBM.criado_em)
        )
    }
    for numero, item in enumerate(bms, start=2):
        titulo = _texto(item["Title"])
        ref = f"BM ASAP '{titulo or 'sem título'}' (linha {numero}, criado {item['Created'] or '?'})"
        if _vazio(item["Valor BM"]) or _vazio(item["Mês de Referência"]) or _vazio(item["Ano"]):
            rel.ignorados.append(f"{ref}: sem valor, mês ou ano.")
            continue
        codigo = _texto(item["Centro de Custo"])
        cc = centros.get(normalizar_chave(codigo)) if codigo else None
        if cc is None:
            rel.ignorados.append(f"{ref}: centro de custo {codigo or 'não informado'} não importado.")
            continue
        criado = _utc(item["Created"])
        chave = (cc.id, titulo or "(sem título)", criado)
        if chave in existentes:
            rel.contagem["BMs ASAP já importados (mantidos)"] += 1
            continue
        aprovado = _dinheiro(item["Valor Aprovado"])
        if aprovado is None:
            aprovado = _dinheiro(item["Valor BM"])
            rel.contagem["BMs ASAP sem Valor Aprovado (assumido o Valor BM)"] += 1
        session.add(
            AsapBM(
                centro_custo_id=cc.id,
                titulo=chave[1],
                ano=_texto(item["Ano"]),
                mes_referencia=_texto(item["Mês de Referência"]),
                status=_texto(item["Status"]) or "Faturado Total",
                valor_bm=_dinheiro(item["Valor BM"]),
                valor_aprovado=aprovado,
                valor_emitido=_dinheiro(item["Valor Emitido"]),
                glosa=_dinheiro(item["Glosa"]),
                frs=_numero(item["FRS"]),
                valor_liberado=_dinheiro(item["Valor Liberado"]),
                observacoes=_texto_multilinha(item["Observações"]),
                data_aprovacao_cliente=_utc(item["DataAprovacaoCliente"]),
                ultimo_alerta=_utc(item["UltimoAlerta"]),
                criado_em=criado,
                atualizado_em=_utc(item["Modified"]),
            )
        )
        existentes.add(chave)
        rel.contagem["BMs ASAP importados"] += 1


def _texto_multilinha(valor) -> str | None:
    """Observações podem ter várias linhas; preserva as quebras e ignora o '.' usado como 'nada'."""
    if _vazio(valor):
        return None
    texto = str(valor).strip()
    return None if texto in {".", "-"} else texto


def importar(pasta: Path, aplicar: bool = False) -> Relatorio:
    """Importa tudo numa única transação; na simulação, desfaz no final."""
    rel = Relatorio()
    apoio, bms = _ler(pasta, "Lista de Apoio ASAP", rel), _ler(pasta, "BMs ASAP", rel)
    with session_scope() as session:
        centros = _importar_centros(session, apoio, rel)
        _importar_bms(session, bms, centros, rel)
        session.flush()
        if not aplicar:
            session.rollback()
    return rel


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Importa o histórico da ASAP (exportações das listas SharePoint).")
    parser.add_argument("pasta", type=Path, help="Pasta com 'Lista de Apoio ASAP.csv' e 'BMs ASAP.csv'.")
    parser.add_argument("--aplicar", action="store_true", help="Grava no banco (sem isso, só simula).")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # o console do Windows (cp1252) não mostra todos os acentos
    inicializar()
    importar(args.pasta, args.aplicar).imprimir(args.aplicar)


if __name__ == "__main__":
    main()
