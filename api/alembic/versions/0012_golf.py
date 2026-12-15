"""golf: tournaments, their fields and picks; league_state accepts pga

Revision ID: 0012
"""
from alembic import op

revision = "0012"
down_revision = "0011"


def _run(sql: str) -> None:
    for stmt in sql.split(";"):  # asyncpg takes one statement at a time
        if stmt.strip():
            op.execute(stmt)


def upgrade() -> None:
    # golf_picks and golf_pick_players point at each other; the winner side is checked when the transaction ends
    _run("""
        CREATE TABLE tournaments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            external_id varchar NOT NULL UNIQUE,
            season smallint NOT NULL,
            week smallint NOT NULL,
            name varchar NOT NULL,
            starts_at timestamptz NOT NULL,
            status varchar NOT NULL,
            winning_score smallint,
            result_pushed_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_tournaments_status
                CHECK (status IN ('scheduled','in_progress','final','postponed','canceled')),
            CONSTRAINT uq_tournaments_week UNIQUE (season, week)
        );
        CREATE TABLE tournament_players (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            tournament_id uuid NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
            external_id varchar NOT NULL,
            name varchar NOT NULL,
            score smallint,
            made_cut boolean NOT NULL DEFAULT false,
            position smallint,
            withdrawn boolean NOT NULL DEFAULT false,
            CONSTRAINT uq_tournament_players_external UNIQUE (tournament_id, external_id),
            CONSTRAINT uq_tournament_players_pair UNIQUE (tournament_id, id)
        );
        CREATE TABLE golf_picks (
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tournament_id uuid NOT NULL REFERENCES tournaments(id) ON DELETE CASCADE,
            winner_player_id uuid NOT NULL,
            winning_score smallint NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, tournament_id),
            CONSTRAINT ck_golf_picks_score CHECK (winning_score BETWEEN -60 AND 40)
        );
        CREATE INDEX ix_golf_picks_tournament ON golf_picks (tournament_id);
        CREATE TABLE golf_pick_players (
            user_id uuid NOT NULL,
            tournament_id uuid NOT NULL,
            slot smallint NOT NULL,
            player_id uuid NOT NULL,
            PRIMARY KEY (user_id, tournament_id, slot),
            CONSTRAINT ck_golf_pick_players_slot CHECK (slot BETWEEN 1 AND 6),
            CONSTRAINT uq_golf_pick_players_player UNIQUE (user_id, tournament_id, player_id),
            CONSTRAINT fk_golf_pick_players_pick FOREIGN KEY (user_id, tournament_id)
                REFERENCES golf_picks (user_id, tournament_id) ON DELETE CASCADE,
            CONSTRAINT fk_golf_pick_players_player FOREIGN KEY (tournament_id, player_id)
                REFERENCES tournament_players (tournament_id, id) ON DELETE CASCADE
        );
        ALTER TABLE golf_picks ADD CONSTRAINT fk_golf_picks_winner
            FOREIGN KEY (user_id, tournament_id, winner_player_id)
            REFERENCES golf_pick_players (user_id, tournament_id, player_id)
            DEFERRABLE INITIALLY DEFERRED;
        ALTER TABLE league_state DROP CONSTRAINT ck_league_state_league;
        ALTER TABLE league_state ADD CONSTRAINT ck_league_state_league CHECK (league IN ('nfl','cfb','pga'));
    """)


def downgrade() -> None:
    _run("""
        DELETE FROM league_state WHERE league = 'pga';
        ALTER TABLE league_state DROP CONSTRAINT ck_league_state_league;
        ALTER TABLE league_state ADD CONSTRAINT ck_league_state_league CHECK (league IN ('nfl','cfb'));
        ALTER TABLE golf_picks DROP CONSTRAINT fk_golf_picks_winner;
        DROP TABLE golf_pick_players;
        DROP TABLE golf_picks;
        DROP TABLE tournament_players;
        DROP TABLE tournaments;
    """)
