"""ID SharePoint dos BMs importados do histórico do Power Apps (importação repetível sem duplicar).

Revision ID: 0011
Revises: 0010
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TABELAS = ("superus_bms_mensais", "superus_bms_semanais")


def _sql_server() -> bool:
    # Funciona também no modo offline (alembic upgrade --sql), em que não há conexão.
    return op.get_context().dialect.name == "mssql"


def upgrade() -> None:
    for tabela in TABELAS:
        with op.batch_alter_table(tabela, schema=None) as batch_op:
            batch_op.add_column(sa.Column("id_legado", sa.Integer(), nullable=True))
            if not _sql_server():
                batch_op.create_unique_constraint(op.f(f"uq_{tabela}_id_legado"), ["id_legado"])
        if _sql_server():
            # No SQL Server uma UNIQUE aceita um único NULL, e todo BM lançado no SIM novo tem id_legado
            # NULL. O índice filtrado garante a mesma regra (ID SharePoint único) só entre os preenchidos.
            op.create_index(
                op.f(f"uq_{tabela}_id_legado"), tabela, ["id_legado"], unique=True,
                mssql_where=sa.text("id_legado IS NOT NULL"),
            )


def downgrade() -> None:
    for tabela in TABELAS:
        if _sql_server():
            op.drop_index(op.f(f"uq_{tabela}_id_legado"), table_name=tabela)
        with op.batch_alter_table(tabela, schema=None) as batch_op:
            if not _sql_server():
                batch_op.drop_constraint(op.f(f"uq_{tabela}_id_legado"), type_="unique")
            batch_op.drop_column("id_legado")
