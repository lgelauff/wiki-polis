"""Statement families in the final report (#729)."""

from services.statement_families import build_families


def _counts(agree, disagree, pass_=0):
    return {'n_agree': agree, 'n_disagree': disagree, 'n_pass': pass_,
            'n_voters': agree + disagree + pass_}


def _row(text, seed=False):
    return {'txt': text, 'is_seed': seed}


def test_families_go_largest_first_and_hang_edits_under_their_parent():
    published = {1: _row('One', seed=True), 2: _row('Two'), 3: _row('Three'),
                 4: _row('Four'), 5: _row('Five'), 6: _row('Six')}
    # 3 and 4 are edits of 1, 5 an edit of 3; 6 an edit of 2.
    parents = {3: 1, 4: 1, 5: 3, 6: 2}

    data = build_families(published, parents, {}, {})

    assert data['statements'] == 6
    assert data['families'] == 2
    assert [[(w['number'], w['depth']) for w in family['wordings']] for family in data['list']] == [
        [(1, 0), (3, 1), (5, 2), (4, 1)],
        [(2, 0), (6, 1)],
    ]
    assert data['list'][0]['wordings'][0]['seed'] is True
    assert data['edits'] == [
        {'start': 'organizers', 'edits': 3, 'more': 0, 'less': 0},
        {'start': 'participants', 'edits': 1, 'more': 0, 'less': 0},
    ]


def test_single_wordings_are_counted_but_not_listed_and_ties_go_by_number():
    published = {tid: _row(str(tid)) for tid in (1, 2, 3, 4, 5)}
    data = build_families(published, {4: 2, 5: 1}, {}, {})

    assert data['families'] == 3
    assert [family['wordings'][0]['number'] for family in data['list']] == [1, 2]


def test_an_edit_of_an_unpublished_statement_hangs_under_the_nearest_published_one():
    published = {1: _row('One'), 3: _row('Three'), 4: _row('Four')}
    # 2 was hidden: 3 is based on it, and it on 1. 4 is based on 9, never published.
    data = build_families(published, {2: 1, 3: 2, 4: 9}, {}, {})

    assert [[w['number'] for w in family['wordings']] for family in data['list']] == [[1, 3]]
    assert data['families'] == 2


def test_a_cycle_of_links_starts_from_its_lowest_number():
    published = {1: _row('One'), 2: _row('Two'), 3: _row('Three')}
    data = build_families(published, {1: 3, 2: 1, 3: 2}, {}, {})

    assert [[w['number'] for w in family['wordings']] for family in data['list']] == [[1, 2, 3]]


def test_agree_is_withheld_below_the_floor():
    published = {1: _row('One'), 2: _row('Two')}
    data = build_families(published, {2: 1}, {1: _counts(6, 3, 1), 2: _counts(5, 4)}, {})

    assert [w['agree'] for w in data['list'][0]['wordings']] == [60, None]


def test_an_edit_is_marked_when_agree_changed_by_ten_points_among_enough_people():
    published = {1: _row('One', seed=True), 2: _row('Two'), 3: _row('Three'), 4: _row('Four')}
    parents = {2: 1, 3: 1, 4: 1}
    pairs = {
        # 12 people answered 1 and 2: 11 moved from disagree to agree, 1 kept agree.
        (1, 2): {(1, -1): 11, (-1, -1): 1},
        # 12 people answered 1 and 3: 11 moved from agree to disagree.
        (1, 3): {(-1, 1): 11, (1, 1): 1},
        # Only 9 people answered 1 and 4: no mark, however one-sided.
        (1, 4): {(1, -1): 9},
    }

    data = build_families(published, parents, {}, pairs)

    assert [w['change'] for w in data['list'][0]['wordings']] == [None, 'up', 'down', None]
    assert data['edits'][0] == {'start': 'organizers', 'edits': 3, 'more': 1, 'less': 1}


def test_the_pair_is_turned_when_the_edit_has_the_lower_number():
    # An edit with a lower tid than its parent: the pair key is (edit, parent).
    published = {1: _row('Edit'), 2: _row('Original')}
    pairs = {(1, 2): {(-1, 1): 11, (-1, -1): 1}}

    data = build_families(published, {1: 2}, {}, pairs)

    assert [(w['number'], w['change']) for w in data['list'][0]['wordings']] == [(2, None), (1, 'up')]


def test_unreadable_counts_leave_percentages_and_marks_out():
    data = build_families({1: _row('One'), 2: _row('Two')}, {2: 1}, None, None)

    assert [(w['agree'], w['change']) for w in data['list'][0]['wordings']] == [(None, None), (None, None)]
