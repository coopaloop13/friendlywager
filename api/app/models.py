import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, SmallInteger, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import DateTime

TS = DateTime(timezone=True)
UUID_PK = dict(primary_key=True, server_default=text("gen_random_uuid()"))


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="ck_users_email_lower"),
        CheckConstraint("handle ~ '^[a-z0-9_]{3,20}$'", name="ck_users_handle_format"),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUID_PK)
    email: Mapped[str] = mapped_column(String, unique=True)
    handle: Mapped[str] = mapped_column(String, unique=True)
    password_hash: Mapped[str | None] = mapped_column(String)  # legacy; sign-in is by emailed code
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    reminded_at: Mapped[datetime | None] = mapped_column(TS)  # last "picks lock soon" push
    result_pushes: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))  # off: muted in Settings


class DeviceToken(Base):
    """A phone that gets this user's push reminders. A device has one owner: whoever signed in on it last."""

    __tablename__ = "device_tokens"
    __table_args__ = (CheckConstraint("platform IN ('ios','android')", name="ck_device_tokens_platform"),)
    token: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class LoginCode(Base):
    """One live sign-in code per email. A new request replaces it."""

    __tablename__ = "login_codes"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="ck_login_codes_email_lower"),
        CheckConstraint("attempts BETWEEN 0 AND 5", name="ck_login_codes_attempts"),
    )
    email: Mapped[str] = mapped_column(String, primary_key=True)
    code_hash: Mapped[str] = mapped_column(String)
    expires_at: Mapped[datetime] = mapped_column(TS)
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default="0")


class Friendship(Base):
    __tablename__ = "friendships"
    __table_args__ = (
        CheckConstraint("status IN ('pending','accepted')", name="ck_friendships_status"),
        CheckConstraint("requester_id <> addressee_id", name="ck_friendships_not_self"),
        Index(
            "uq_friendships_pair",
            func.least(text("requester_id"), text("addressee_id")),
            func.greatest(text("requester_id"), text("addressee_id")),
            unique=True,
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUID_PK)
    requester_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    addressee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    accepted_at: Mapped[datetime | None] = mapped_column(TS)


class Block(Base):
    """blocker never hears from blocked again: their friend requests are dropped without telling them."""

    __tablename__ = "blocks"
    __table_args__ = (CheckConstraint("blocker_id <> blocked_id", name="ck_blocks_not_self"),)
    blocker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    blocked_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Game(Base):
    __tablename__ = "games"
    __table_args__ = (
        CheckConstraint("league IN ('nfl','cfb')", name="ck_games_league"),
        CheckConstraint(
            "status IN ('scheduled','in_progress','final','postponed','canceled')",
            name="ck_games_status",
        ),
        CheckConstraint("season_type IN (1,2,3)", name="ck_games_season_type"),
        Index("uq_games_league_external", "league", "external_id", unique=True),
        Index("ix_games_week", "league", "season", "season_type", "week"),
        Index("ix_games_status_kickoff_at", "status", "kickoff_at"),  # the cron's lookups
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUID_PK)
    league: Mapped[str] = mapped_column(String)
    season: Mapped[int] = mapped_column(SmallInteger)
    season_type: Mapped[int] = mapped_column(SmallInteger)
    week: Mapped[int] = mapped_column(SmallInteger)
    external_id: Mapped[str] = mapped_column(String)
    home_name: Mapped[str] = mapped_column(String)
    home_abbr: Mapped[str] = mapped_column(String)
    away_name: Mapped[str] = mapped_column(String)
    away_abbr: Mapped[str] = mapped_column(String)
    home_logo: Mapped[str | None] = mapped_column(String)
    away_logo: Mapped[str | None] = mapped_column(String)
    home_team_id: Mapped[str | None] = mapped_column(String)  # ESPN's team id; null on rows from before 0011
    away_team_id: Mapped[str | None] = mapped_column(String)
    home_rank: Mapped[int | None] = mapped_column(SmallInteger)
    away_rank: Mapped[int | None] = mapped_column(SmallInteger)
    home_record: Mapped[str | None] = mapped_column(String)
    away_record: Mapped[str | None] = mapped_column(String)
    kickoff_at: Mapped[datetime] = mapped_column(TS)
    status: Mapped[str] = mapped_column(String)
    home_score: Mapped[int | None] = mapped_column(SmallInteger)
    away_score: Mapped[int | None] = mapped_column(SmallInteger)
    spread_text: Mapped[str | None] = mapped_column(String)
    result_pushed_at: Mapped[datetime | None] = mapped_column(TS)  # when friends were told the final score
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Pick(Base):
    __tablename__ = "picks"
    __table_args__ = (
        CheckConstraint("pred_home BETWEEN 0 AND 200", name="ck_picks_home_range"),
        CheckConstraint("pred_away BETWEEN 0 AND 200", name="ck_picks_away_range"),
        CheckConstraint("pred_home <> pred_away", name="ck_picks_no_tie"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    game_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("games.id", ondelete="CASCADE"), primary_key=True, index=True  # the key leads with user_id
    )
    pred_home: Mapped[int] = mapped_column(SmallInteger)
    pred_away: Mapped[int] = mapped_column(SmallInteger)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class LeagueState(Base):
    __tablename__ = "league_state"
    __table_args__ = (CheckConstraint("league IN ('nfl','cfb','pga')", name="ck_league_state_league"),)
    league: Mapped[str] = mapped_column(String, primary_key=True)
    season: Mapped[int] = mapped_column(SmallInteger)
    season_type: Mapped[int] = mapped_column(SmallInteger)
    week: Mapped[int] = mapped_column(SmallInteger)
    last_synced_at: Mapped[datetime | None] = mapped_column(TS)  # last successful fetch, any season type


class Tournament(Base):
    """One PGA Tour event; at most one per (season, ISO week)."""

    __tablename__ = "tournaments"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUID_PK)
    external_id: Mapped[str] = mapped_column(String, unique=True)
    season: Mapped[int] = mapped_column(SmallInteger)
    week: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str] = mapped_column(String)
    starts_at: Mapped[datetime] = mapped_column(TS)  # picks lock here
    status: Mapped[str] = mapped_column(String)
    winning_score: Mapped[int | None] = mapped_column(SmallInteger)  # to par; null until final
    result_pushed_at: Mapped[datetime | None] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class TournamentPlayer(Base):
    """A player in a tournament's field. Never removed once loaded."""

    __tablename__ = "tournament_players"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), **UUID_PK)
    tournament_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tournaments.id", ondelete="CASCADE"))
    external_id: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    score: Mapped[int | None] = mapped_column(SmallInteger)  # to par
    made_cut: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    position: Mapped[int | None] = mapped_column(SmallInteger)  # finishing place; null until final and for non-finishers
    withdrawn: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # left the field before the start


class GolfPick(Base):
    __tablename__ = "golf_picks"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tournament_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tournaments.id", ondelete="CASCADE"), primary_key=True)
    winner_player_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))  # one of the six: deferred FK in 0012
    winning_score: Mapped[int] = mapped_column(SmallInteger)
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class GolfPickPlayer(Base):
    __tablename__ = "golf_pick_players"
    __table_args__ = (
        ForeignKeyConstraint(["user_id", "tournament_id"], ["golf_picks.user_id", "golf_picks.tournament_id"], ondelete="CASCADE"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    tournament_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    slot: Mapped[int] = mapped_column(SmallInteger, primary_key=True)  # 1 to 6
    player_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tournament_players.id", ondelete="CASCADE"))
