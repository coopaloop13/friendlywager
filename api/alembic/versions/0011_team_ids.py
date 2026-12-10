"""games keep ESPN's team ids (for a team's recent games)

Revision ID: 0011
"""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"


def upgrade() -> None:
    op.add_column("games", sa.Column("home_team_id", sa.String))
    op.add_column("games", sa.Column("away_team_id", sa.String))


def downgrade() -> None:
    op.drop_column("games", "away_team_id")
    op.drop_column("games", "home_team_id")
