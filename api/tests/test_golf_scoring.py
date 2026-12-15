from app.golf_scoring import golf_points


def pts(*a):
    p = golf_points(*a)
    return (p.cut, p.place, p.score, p.total)


def test_perfect_pick():
    assert pts([True] * 6, 1, -16, -16, True) == (6, 5, 3, 14)


def test_second_and_third():
    assert pts([True] * 6, 2, 0, -16, True)[1] == 2
    assert pts([True] * 6, 3, 0, -16, True)[1] == 1


def test_fourth_scores_nothing():
    assert pts([True] * 6, 4, 0, -16, True)[1] == 0


def test_winner_without_a_place():
    assert pts([False] * 6, None, 0, -16, True) == (0, 0, 0, 0)


def test_score_is_exact_only():
    assert pts([], None, -15, -16, True)[2] == 0


def test_before_final_only_cut_points_count():
    assert pts([True, True, False, True, False, False], 1, -16, -16, False) == (3, 0, 0, 3)


def test_even_par_guess():
    assert pts([], None, 0, 0, True)[2] == 3


def test_final_without_a_winning_score_gives_no_score_points():
    assert pts([], None, 0, None, True)[2] == 0
