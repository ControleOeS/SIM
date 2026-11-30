"""Linha de comando dos alertas.

  python -m sim.alertas executar [--simular]        uma rodada (para o Agendador de Tarefas / cron)
  python -m sim.alertas importar-fluxos <pasta> [--aplicar]
                                                    destinatários dos pacotes do Power Automate
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sim.bootstrap import inicializar


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m sim.alertas", description="Alertas do SIM.")
    sub = parser.add_subparsers(dest="comando", required=True)
    ex = sub.add_parser("executar", help="Verifica os alertas uma vez (gera avisos e envia, se autorizado).")
    ex.add_argument("--simular", action="store_true", help="Só mostra o que seria gerado, sem gravar.")
    imp = sub.add_parser("importar-fluxos", help="Copia os destinatários dos fluxos do Power Automate.")
    imp.add_argument("pasta", type=Path)
    imp.add_argument("--aplicar", action="store_true", help="Grava na configuração (sem isso, só mostra).")
    args = parser.parse_args(argv)
    inicializar()

    if args.comando == "executar":
        from sim.alertas import motor

        res = motor.executar(simular=args.simular)
        print("SIMULAÇÃO (nada gravado)" if res.simulacao else "EXECUÇÃO")
        for obs in res.observacoes:
            print(f"  {obs}")
        print(f"  Avisos novos: {len(res.novos)} | status de cobrança alterados: {res.status_atualizados} | "
              f"e-mails enviados: {res.enviados} | falhas: {res.falhas}")
        if res.meses_avancados:
            print(f"  Mês de apuração avançado (FRS concluída): {', '.join(res.meses_avancados)}")
        for n in res.novos:
            print(f"  - [{n['empresa']}] {n['tipo']}: {n['titulo']} ({n['situacao']})")
    else:
        from sim.alertas import importar_fluxos

        destinatarios = importar_fluxos.aplicar(args.pasta, args.aplicar)
        print("GRAVADO" if args.aplicar else "SIMULAÇÃO (use --aplicar para gravar)")
        for chave, d in sorted(destinatarios.items()):
            print(f"  {chave}\n    Para: {d['para']}\n    Cc:   {d['copia'] or '—'}")


if __name__ == "__main__":
    main()
