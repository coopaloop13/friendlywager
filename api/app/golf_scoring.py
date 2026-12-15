"""Golf points: the only place the rules live. Each player scores alone; nothing depends on the friend's pick."""
from dataclasses import dataclass

PLACE = {1: 5, 2: 2, 3: 1}  # the winner pick's finishing place -> points
EXACT = 3  # the winning score, exactly right


@dataclass(frozen=True)
class GolfPoints:
    cut: int
    place: int
    score: int

    @property
    def total(self) -> int:
        return self.cut + self.place + self.score


def golf_points(
    made_cut: list[bool], winner_position: int | None, guess: int, winning_score: int | None, final: bool
) -> GolfPoints:
    """1 per picked player who made the weekend; place and winning-score points only once the tournament is final."""
    cut = sum(made_cut)
    if not final:
        return GolfPoints(cut, 0, 0)
    return GolfPoints(cut, PLACE.get(winner_position, 0), EXACT if guess == winning_score else 0)
