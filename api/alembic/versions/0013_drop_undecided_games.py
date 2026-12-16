"""drop games loaded before their opponent was known; the sync loads them again once it is

Revision ID: 0013
"""
from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    # never one somebody picked
    op.execute("""
        DELETE FROM games g
        WHERE (g.home_team_id LIKE '-%' OR g.away_team_id LIKE '-%')
          AND NOT EXISTS (SELECT 1 FROM picks p WHERE p.game_id = g.id)
    """)


def downgrade() -> None:
    pass
