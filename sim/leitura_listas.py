"""Leitura das exportações das listas do SIM antigo (Microsoft Lists / SharePoint).

Aceita os dois formatos que o Lists gera:

- Excel antigo ("Base <lista> Lists.xlsx"): colunas com o nome interno (Title, Created...) e
  células já tipadas pelo Excel.
- CSV ("<lista>.csv", "Exportar para CSV"): colunas com o nome exibido na tela (Título, Criado...)
  e tudo como texto, com números e datas no formato regional da conta que exportou.

Em ambos os casos devolve uma lista de dicionários com os nomes internos e os valores já
convertidos (float, datetime, pd.Timestamp ou texto), para o importador tratar os dois iguais.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Nome exibido no CSV -> nome interno usado pelo importador (só o que difere).
RENOMEAR: dict[str, dict[str, str]] = {
    "Lista de Apoio": {
        "Centro de Custo": "Title",
        "Gestor da Obra": "Gestor de Obra",
        "Email Gestor": "Email",
    },
    "BMs": {
        "Título": "Title",
        "Centro de Custo": "Integração",
        "BM ou PO?": "Tipo1",
        "Valor BM/PO": "Valor BM",
        "Criado": "Created",
        "Modificado": "Modified",
    },
    "BM Semanal": {
        "Nome do Arquivo": "Title",
        "Centro de Custo": "Integração2",
        "Criado": "Created",
        "Modificado": "Modified",
    },
    "Historico BMs": {
        "Título": "Title",
        "Centro de Custo": "Integração",
        "Criado": "Created",
        "Modificado": "Modified",
    },
    "Valor Previsto": {
        "Centro de Custo": "Title",
        "Título": "Title",
    },
    "Lista de Apoio ASAP": {
        "Centro de Custo": "Title",
        "Início de Medição": "Inicio de Medição",
        "Período (M OU Q)": "Período",
        "Criado": "Created",
        "Modificado": "Modified",
    },
    "BMs ASAP": {
        "Título": "Title",
        "Criado": "Created",
        "Modificado": "Modified",
    },
    "Historico BMs ASAP": {
        "Título": "Title",
    },
}

# Tipos das colunas (nomes internos). O que não está aqui fica como texto.
NUMEROS = {
    "Valor BM", "Valor do BM", "Valor Aprovado", "Valor Liberado", "Valor Emitido", "Glosa", "Postergado",
    "Valor Previsto", "FRS", "Meta BM", "Meta FRS", "Inicio de Medição", "Fim de Medição", "Qtd_BMs",
}
INTEIROS = {"ID", "ID Original"}
DATAS = {"Prazo Envio BM", "Prazo Liberação FRS", "Data de Faturamento", "Mês de Apuração"}
DATAS_HORAS = {"Created", "Modified", "UltimoAlerta", "DataAprovacaoCliente"}
BOOLEANOS = {"Novo prazo"}

VERDADEIRO = {"true", "verdadeiro", "sim", "yes", "1"}
FALSO = {"false", "falso", "nao", "não", "no", "0"}


@dataclass
class Leitura:
    registros: list[dict]
    arquivo: Path | None
    avisos: list[str] = field(default_factory=list)


def _chave_nome(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.casefold().split())


def _localizar(pasta: Path, lista: str) -> Path | None:
    """Excel antigo primeiro; depois "<lista>.csv", aceitando acentos ("Histórico") e o sufixo
    " (1)" que o navegador acrescenta em downloads repetidos. Mais de um candidato = erro."""
    xlsx = pasta / f"Base {lista} Lists.xlsx"
    if xlsx.exists():
        return xlsx
    alvo = _chave_nome(lista)
    candidatos = [
        p for p in pasta.glob("*.csv")
        if _chave_nome(re.sub(r"\s*\(\d+\)$", "", p.stem)) == alvo
    ]
    if len(candidatos) > 1:
        nomes = ", ".join(sorted(p.name for p in candidatos))
        raise SystemExit(f"Mais de um arquivo para a lista '{lista}' em {pasta}: {nomes}. Deixe só um.")
    return candidatos[0] if candidatos else None


def _formato_datas(linhas: list[dict], colunas: set[str]) -> str:
    """'us' (mês/dia/ano, como no export em inglês) ou 'br' (dia/mês/ano). Decide pelo primeiro
    número de cada data: se algum passar de 12, só pode ser o dia."""
    primeiros = []
    for linha in linhas:
        for coluna in colunas & linha.keys():
            m = re.match(r"\s*(\d{1,2})/(\d{1,2})/\d{4}", linha[coluna] or "")
            if m:
                primeiros.append((int(m.group(1)), int(m.group(2))))
    if any(a > 12 for a, _ in primeiros):
        return "br"
    if any(b > 12 for _, b in primeiros):
        return "us"
    return "us"  # ambíguo em todas as linhas: o Lists exporta em inglês por padrão


def _numero(texto: str, formato: str) -> float:
    t = texto.replace("R$", "").replace("\xa0", "").replace(" ", "")
    if formato == "br":
        t = t.replace(".", "").replace(",", ".")
    else:
        t = t.replace(",", "")
    return float(t)


def _data_hora(texto: str, formato: str, com_hora: bool):
    import pandas as pd

    dia_mes = "%d/%m/%Y" if formato == "br" else "%m/%d/%Y"
    padroes = [f"{dia_mes} %I:%M %p", f"{dia_mes} %H:%M", f"{dia_mes} %H:%M:%S", dia_mes]
    for padrao in padroes:
        try:
            valor = datetime.strptime(texto.strip(), padrao)
        except ValueError:
            continue
        return pd.Timestamp(valor) if com_hora else valor
    raise ValueError(texto)


def _converter(coluna: str, texto: str, formato: str):
    if texto is None or not texto.strip():
        return None
    if coluna in INTEIROS:
        return int(_numero(texto, formato))
    if coluna in NUMEROS:
        return _numero(texto, formato)
    if coluna in DATAS:
        return _data_hora(texto, formato, com_hora=False)
    if coluna in DATAS_HORAS:
        return _data_hora(texto, formato, com_hora=True)
    if coluna in BOOLEANOS:
        chave = _chave_nome(texto)
        if chave in VERDADEIRO:
            return 1.0
        if chave in FALSO:
            return 0.0
        raise ValueError(texto)
    return texto


def _ler_xlsx(caminho: Path) -> list[dict]:
    import pandas as pd

    df = pd.read_excel(caminho)
    df.columns = [unicodedata.normalize("NFC", str(c)).replace("\xa0", " ").strip() for c in df.columns]
    return df.astype(object).where(df.notna(), None).to_dict("records")


def _ler_csv(caminho: Path, lista: str) -> Leitura:
    import pandas as pd

    df = pd.read_csv(caminho, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    nomes = [unicodedata.normalize("NFC", str(c)).replace("\xa0", " ").strip() for c in df.columns]
    renomear = RENOMEAR.get(lista, {})
    df.columns = [renomear.get(n, n) for n in nomes]
    brutos = df.to_dict("records")
    formato = _formato_datas(brutos, DATAS | DATAS_HORAS)
    leitura = Leitura([], caminho)
    for numero_linha, bruto in enumerate(brutos, start=2):  # linha 1 = cabeçalho
        linha = {}
        for coluna, texto in bruto.items():
            try:
                linha[coluna] = _converter(coluna, texto, formato)
            except ValueError:
                linha[coluna] = None
                ref = f"ID {bruto.get('ID')}" if bruto.get("ID") else f"linha {numero_linha}"
                leitura.avisos.append(
                    f"{caminho.name}, {ref}: '{texto}' não é válido na coluna '{coluna}'; ficou em branco."
                )
        leitura.registros.append(linha)
    return leitura


def ler_lista(pasta: Path, lista: str, colunas: list[str], obrigatoria: bool = True) -> Leitura:
    """Lê a exportação de uma lista e confere se as colunas que o importador usa estão lá."""
    caminho = _localizar(pasta, lista)
    if caminho is None:
        if obrigatoria:
            raise SystemExit(
                f"Exportação da lista '{lista}' não encontrada em {pasta} "
                f"(esperado 'Base {lista} Lists.xlsx' ou '{lista}.csv')."
            )
        return Leitura([], None, [f"Lista '{lista}' não exportada: etapa ignorada."])
    leitura = _ler_csv(caminho, lista) if caminho.suffix.lower() == ".csv" else Leitura(_ler_xlsx(caminho), caminho)
    if leitura.registros:
        faltando = [c for c in colunas if c not in leitura.registros[0]]
        if faltando:
            raise SystemExit(
                f"{caminho.name}: faltam as colunas {', '.join(faltando)}. "
                "Na lista, mostre essas colunas no modo de exibição antes de exportar."
            )
    return leitura
