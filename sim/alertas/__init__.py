"""Alertas do SIM: substituem os fluxos do Power Automate (cobrança SUPERUS, atrasos e valores ASAP).

- catalogo.py  tipos de alerta, textos padrão e parâmetros
- regras.py    regras puras (status de cobrança, dias úteis, 95%/98,5%)
- motor.py     execução: gera avisos, atualiza status/mês de apuração e envia e-mails (se autorizado)
- servico.py   consultas e ações das telas, com as permissões do SIM
"""
