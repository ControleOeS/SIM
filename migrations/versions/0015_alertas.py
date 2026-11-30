"""Alertas (substituem os fluxos do Power Automate): configuração, parâmetros e registro dos avisos.

Revision ID: 0015
Revises: 0014
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "configuracoes",
        sa.Column("chave", sa.String(length=100), nullable=False),
        sa.Column("valor", sa.Text(), nullable=True),
        sa.Column("atualizado_em", sa.DateTime(), nullable=False),
        sa.Column("atualizado_por_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["atualizado_por_id"], ["usuarios.id"],
            name=op.f("fk_configuracoes_atualizado_por_id_usuarios"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("chave", name=op.f("pk_configuracoes")),
    )
    op.create_table(
        "alertas_config",
        sa.Column("chave", sa.String(length=60), nullable=False),
        sa.Column("ativo", sa.Boolean(), nullable=False),
        sa.Column("para", sa.Text(), nullable=False),
        sa.Column("copia", sa.Text(), nullable=True),
        sa.Column("assunto", sa.String(length=500), nullable=False),
        sa.Column("corpo", sa.Text(), nullable=False),
        sa.Column("atualizado_em", sa.DateTime(), nullable=False),
        sa.Column("atualizado_por_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["atualizado_por_id"], ["usuarios.id"],
            name=op.f("fk_alertas_config_atualizado_por_id_usuarios"), ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("chave", name=op.f("pk_alertas_config")),
    )
    op.create_table(
        "alertas_registros",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chave_alerta", sa.String(length=60), nullable=False),
        sa.Column("empresa", sa.String(length=20), nullable=False),
        sa.Column("entidade", sa.String(length=60), nullable=False),
        sa.Column("referencia", sa.String(length=120), nullable=False),
        sa.Column("superus_cc_id", sa.Integer(), nullable=True),
        sa.Column("asap_cc_id", sa.Integer(), nullable=True),
        sa.Column("asap_bm_id", sa.Integer(), nullable=True),
        sa.Column("titulo", sa.String(length=255), nullable=False),
        sa.Column("para", sa.Text(), nullable=True),
        sa.Column("copia", sa.Text(), nullable=True),
        sa.Column("assunto", sa.String(length=500), nullable=False),
        sa.Column("corpo", sa.Text(), nullable=False),
        sa.Column("situacao", sa.String(length=20), nullable=False),
        sa.Column("erro", sa.Text(), nullable=True),
        sa.Column("criado_em", sa.DateTime(), nullable=False),
        sa.Column("enviado_em", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["superus_cc_id"], ["superus_centros_custo.id"],
            name=op.f("fk_alertas_registros_superus_cc_id_superus_centros_custo"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asap_cc_id"], ["asap_centros_custo.id"],
            name=op.f("fk_alertas_registros_asap_cc_id_asap_centros_custo"), ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["asap_bm_id"], ["asap_bms.id"],
            name=op.f("fk_alertas_registros_asap_bm_id_asap_bms"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alertas_registros")),
        # O mesmo aviso (tipo + registro + referência) nunca é gerado duas vezes, nem com execuções simultâneas.
        sa.UniqueConstraint("chave_alerta", "entidade", "referencia", name=op.f("uq_alertas_registros_aviso")),
    )
    op.create_index(op.f("ix_alertas_registros_criado_em"), "alertas_registros", ["criado_em"])
    op.create_index(op.f("ix_alertas_registros_superus_cc_id"), "alertas_registros", ["superus_cc_id"])
    op.create_index(op.f("ix_alertas_registros_asap_cc_id"), "alertas_registros", ["asap_cc_id"])
    op.create_index(op.f("ix_alertas_registros_asap_bm_id"), "alertas_registros", ["asap_bm_id"])


def downgrade() -> None:
    for indice in ("asap_bm_id", "asap_cc_id", "superus_cc_id", "criado_em"):
        op.drop_index(op.f(f"ix_alertas_registros_{indice}"), table_name="alertas_registros")
    op.drop_table("alertas_registros")
    op.drop_table("alertas_config")
    op.drop_table("configuracoes")
