"""
Emparejar dos variantes de la misma pista cuando los nombres no son idénticos (pair_keys), y qué
nombres traduce «Traducir nombres» (solo los que tienen escritura CJK).
"""
import pytest

from core.pipeline import renames
from core.pipeline.registry import TOOLS, Artifact, Context, pair_keys

SUFFIX = "_cum sounds included"


def test_exact_keys_pair_first():
    assert pair_keys(["01", "02"], ["02", "01"]) == {"01": "01", "02": "02"}


def test_a_key_pairs_with_the_one_it_starts_with():
    videos = ["0_prologue", "1_batigire ntr (creampie)" + SUFFIX, "2_likelike" + SUFFIX]
    subs = ["0_prologue", "1_batigire ntr (creampie)", "2_likelike"]
    assert pair_keys(videos, subs) == {
        "0_prologue": "0_prologue",
        "1_batigire ntr (creampie)" + SUFFIX: "1_batigire ntr (creampie)",
        "2_likelike" + SUFFIX: "2_likelike",
    }


def test_it_also_works_the_other_way_round():
    assert pair_keys(["01"], ["01 (no se)"]) == {"01": "01 (no se)"}


def test_a_prefix_needs_a_separator_after_it():
    assert pair_keys(["10_intro"], ["1"]) == {}


def test_the_longest_match_wins():
    assert pair_keys(["1_a_b_x"], ["1", "1_a", "1_a_b"]) == {"1_a_b_x": "1_a_b"}


def test_ambiguous_matches_stay_unpaired():
    # Dos principales quieren la misma: ninguna se empareja.
    assert pair_keys(["1_a_x", "1_a_y"], ["1_a"]) == {}
    # Un exacto se lleva su pareja y la otra no puede reutilizarla.
    assert pair_keys(["1_a", "1_a_x"], ["1_a"]) == {"1_a": "1_a"}


def test_embed_builds_pairs_with_prefix_matching():
    desc = TOOLS["embed_subtitles"]
    inputs = {
        "video": [Artifact("v/1_a_cum.mp4", "video", "1_a_cum"), Artifact("v/9.mp4", "video", "9")],
        "subtitle": [Artifact("s/1_a.srt", "subtitle", "1_a")],
    }
    opts = desc.build(inputs, {"language": "eng"}, Context(base_folder="C:/b"))
    assert opts["pairs"] == [{"video": "v/1_a_cum.mp4", "subtitle": "s/1_a.srt"}]


@pytest.mark.parametrize("stem,expected", [
    ("トラック一", True), ("慈愛の膝枕", True), ("ｱｲｳ", True), ("한국어", True), ("中文", True),
    ("0_Prologue", False), ("1_Batigire NTR (Creampie Emergency Avoidance)", False),
    ("5_Punishment Kiss Mark Handjob", False), ("4_Endurance→Forced", False), ("Café déjà vu", False),
])
def test_only_cjk_names_are_translated(stem, expected):
    assert renames.needs_translation(stem) is expected
