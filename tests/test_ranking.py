"""Tests for ranking parsing and aggregate (average position) calculation."""

from backend.council import parse_ranking_from_text, calculate_aggregate_rankings


# --- parse_ranking_from_text ---

def test_parse_numbered_list():
    text = """Response A is fine. Response B is weak. Response C is best.

FINAL RANKING:
1. Response C
2. Response A
3. Response B"""
    assert parse_ranking_from_text(text) == ["C", "A", "B"]


def test_parse_numbered_list_ignores_text_before_section():
    # Evaluation mentions labels in another order before the ranking
    text = "Response B, Response A, Response C discussed.\n\nFINAL RANKING:\n1. Response A\n2. Response C\n3. Response B"
    assert parse_ranking_from_text(text) == ["A", "C", "B"]


def test_parse_plain_list_in_section():
    text = "Some evaluation.\n\nFINAL RANKING:\nResponse B\nResponse C\nResponse A"
    assert parse_ranking_from_text(text) == ["B", "C", "A"]


def test_parse_no_final_ranking_section_falls_back_to_regex():
    text = "I think Response B is best, then Response A."
    assert parse_ranking_from_text(text) == ["B", "A"]


def test_parse_fallback_keeps_first_occurrence_only():
    text = "Response B beats Response A, but Response B has typos."
    assert parse_ranking_from_text(text) == ["B", "A"]


def test_parse_garbage_returns_empty():
    assert parse_ranking_from_text("no ranking here at all") == []
    assert parse_ranking_from_text("") == []
    assert parse_ranking_from_text(None) == []


def test_parse_returns_bare_letters():
    result = parse_ranking_from_text("FINAL RANKING:\n1. Response D\n2. Response A")
    assert result == ["D", "A"]
    assert all(len(label) == 1 for label in result)


def test_parse_word_boundary_in_section_plain_list():
    # "Response Also" must not count as a vote for A
    text = "FINAL RANKING:\nResponse B\nResponse Also worth noting\nResponse C"
    assert parse_ranking_from_text(text) == ["B", "C"]


def test_parse_word_boundary_in_numbered_list():
    text = "FINAL RANKING:\n1. Response Content is weak\n2. Response B\n3. Response A"
    assert parse_ranking_from_text(text) == ["B", "A"]


def test_parse_word_boundary_in_fallback():
    text = "Response Overall, Response C wins over Response A. Responses Bad."
    assert parse_ranking_from_text(text) == ["C", "A"]


def test_parse_label_followed_by_punctuation():
    text = "FINAL RANKING:\n1. Response C.\n2. Response A,\n3. Response B:"
    assert parse_ranking_from_text(text) == ["C", "A", "B"]


# --- calculate_aggregate_rankings ---

def _ranking(member_id, parsed):
    return {"member_id": member_id, "content": "...", "parsed_ranking": parsed, "error": None}


def test_aggregate_normal_case():
    label_to_member = {"A": "m1", "B": "m2", "C": "m3"}
    stage2 = [
        _ranking("m1", ["C", "A", "B"]),
        _ranking("m2", ["C", "B", "A"]),
        _ranking("m3", ["A", "C", "B"]),
    ]
    result = calculate_aggregate_rankings(stage2, label_to_member)
    assert result == [
        {"member_id": "m3", "avg_position": 1.33, "votes": 3},
        {"member_id": "m1", "avg_position": 2.0, "votes": 3},
        {"member_id": "m2", "avg_position": 2.67, "votes": 3},
    ]


def test_aggregate_missing_votes_and_failed_rankers():
    label_to_member = {"A": "m1", "B": "m2"}
    stage2 = [
        _ranking("m1", ["A"]),  # B not ranked by m1
        _ranking("m2", ["B", "A"]),
        {"member_id": "m3", "content": None, "parsed_ranking": [], "error": "Timeout"},
    ]
    result = calculate_aggregate_rankings(stage2, label_to_member)
    assert result == [
        {"member_id": "m2", "avg_position": 1.0, "votes": 1},
        {"member_id": "m1", "avg_position": 1.5, "votes": 2},
    ]


def test_aggregate_unknown_labels_ignored():
    label_to_member = {"A": "m1", "B": "m2"}
    stage2 = [_ranking("m1", ["Z", "B", "A"])]
    result = calculate_aggregate_rankings(stage2, label_to_member)
    # Position is still counted from the parsed list
    assert result == [
        {"member_id": "m2", "avg_position": 2.0, "votes": 1},
        {"member_id": "m1", "avg_position": 3.0, "votes": 1},
    ]
    assert all(entry["member_id"] in ("m1", "m2") for entry in result)


def test_aggregate_same_model_members_stay_separate():
    # m1 and m2 run the same model, but are different members
    label_to_member = {"A": "m1", "B": "m2"}
    stage2 = [_ranking("m1", ["A", "B"]), _ranking("m2", ["B", "A"])]
    result = calculate_aggregate_rankings(stage2, label_to_member)
    assert {entry["member_id"] for entry in result} == {"m1", "m2"}
    assert all(entry["votes"] == 2 for entry in result)


def test_aggregate_rounding_and_sort_order():
    label_to_member = {"A": "m1", "B": "m2", "C": "m3"}
    stage2 = [
        _ranking("m1", ["B", "C", "A"]),
        _ranking("m2", ["B", "A", "C"]),
        _ranking("m3", ["C", "B", "A"]),
    ]
    result = calculate_aggregate_rankings(stage2, label_to_member)
    positions = [entry["avg_position"] for entry in result]
    assert positions == sorted(positions)
    assert result[0] == {"member_id": "m2", "avg_position": 1.33, "votes": 3}
    assert result[1] == {"member_id": "m3", "avg_position": 2.0, "votes": 3}
    assert result[2] == {"member_id": "m1", "avg_position": 2.67, "votes": 3}


def test_aggregate_empty():
    assert calculate_aggregate_rankings([], {}) == []
