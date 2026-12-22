"""The palette of Análisis por Componente meets the criteria of requirement 22, for any number of age ranges."""

import itertools

import pytest

from dashboard.components import component_palette as p


def test_condition_tokens_are_the_suggested_ones_and_distinct():
    assert (p.ANORMAL, p.ALERTA, p.NORMAL) == ("#B42318", "#E0A21B", "#1B7F3B")
    assert (p.ALERTA_INK, p.ALERTA_TINT) == ("#8A4B00", "#FFF4D6")
    assert len({p.ANORMAL, p.ALERTA, p.NORMAL, p.STALE}) == 4


def test_the_age_progression_is_the_suggested_one_for_four_ranges():
    assert p.age_fills(4) == ["#2E7D4F", "#9CB83C", "#E8A317", "#C2410C"]
    assert p.STALE_HATCH == "#9A330A"


def test_no_age_color_is_a_condition_color():
    """Orange meant three things before: the age bar must not reuse the Alerta / Marginal amber."""
    for n in (2, 3, 4, 5, 7):
        assert not set(p.age_fills(n)) & {p.ANORMAL, p.ALERTA, p.NORMAL}
        assert p.age_fills(n)[-1] == p.STALE and len(p.age_fills(n)) == n


@pytest.mark.parametrize("n", [2, 3, 4, 5, 6])
def test_segment_text_has_at_least_4_5_to_1_contrast(n):
    for fill in p.age_fills(n):
        assert p.contrast_ratio(fill, p.ink_on(fill)) >= 4.5, fill


@pytest.mark.parametrize("n", [3, 4, 5])
def test_adjacent_segments_are_told_apart_by_contrast_or_by_the_white_gap(n):
    """Contrast of 3:1, or a white gap of 1-2 px (the bar always draws one) plus a clearly different color,
    also for a person with deuteranopia."""
    fills = p.age_fills(n)
    assert 1 <= p.SEGMENT_GAP_PX <= 2
    for a, b in zip(fills, fills[1:]):
        by_contrast = p.contrast_ratio(a, b) >= 3
        seen_a, seen_b = p.simulate_deuteranopia(a), p.simulate_deuteranopia(b)
        assert by_contrast or p.SEGMENT_GAP_PX >= 1
        assert p.color_distance(seen_a, seen_b) >= 10, (a, b)


def test_green_and_red_condition_colors_stay_apart_for_deuteranopia():
    seen = {k: p.simulate_deuteranopia(v) for k, v in {"Anormal": p.ANORMAL, "Normal": p.NORMAL, "Alerta": p.ALERTA}.items()}
    for a, b in itertools.combinations(seen, 2):
        assert p.color_distance(seen[a], seen[b]) >= 15, (a, b)


def test_chips_and_tiles_text_is_legible_on_its_tint():
    for estado, token in p.CONDITION.items():
        assert p.contrast_ratio(token["ink"], token["tint"]) >= 4.5, estado
    assert p.contrast_ratio(p.STALE_INK, p.STALE_TINT) >= 4.5
    assert p.contrast_ratio(p.LIGHT_INK, p.ANORMAL) >= 4.5            # the solid Anormal pill's white text
    assert p.contrast_ratio(p.ANORMAL, "#FFFFFF") >= 4.5 and p.contrast_ratio(p.NORMAL, "#FFFFFF") >= 4.5


def test_the_stale_range_is_not_confusable_with_anormal_without_the_hatch_and_clock():
    """It is a warm color like Anormal, so the hatch + clock carry the difference: they exist and differ in tone."""
    assert p.STALE != p.ANORMAL and p.STALE_HATCH != p.STALE
    assert p.color_distance(p.STALE, p.STALE_HATCH) > 5
