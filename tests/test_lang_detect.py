import pytest

from core.lang_detect import detect_language, untranslated_reason


def test_detect_language_basic():
    assert detect_language("") is None
    assert detect_language("   ") is None
    assert detect_language("こんにちは、元気ですか") == "ja"


@pytest.mark.parametrize(
    "text",
    [
        "",                                                    # vacío: se considera ok
        "Hello there, how are you doing today my friend?",     # inglés normal
        "Stop it.",                                            # corto en inglés: no debe marcarse
        "Hurry",                                               # una sola palabra: ambigua, pasa
    ],
)
def test_untranslated_reason_accepts(text):
    assert untranslated_reason(text) is None


def test_cjk_is_always_untranslated():
    assert "kanji" in untranslated_reason("こんにちは")
    assert "kanji" in untranslated_reason("Hello 你好")


def test_short_romaji_is_flagged_by_phonetic_heuristic():
    assert "romaji" in untranslated_reason("Konnichiwa minna")


def test_long_romaji_is_flagged_by_low_english_confidence():
    reason = untranslated_reason("Watashi wa gakusei desu kara kyou mo benkyou shimasu yo")
    assert reason is not None and "ingles" in reason


@pytest.mark.parametrize(
    "text",
    [
        # Inglés corto con todas las palabras terminadas en vocal o "n" (antes se marcaban).
        "Hello everyone",
        "Welcome home.",
        "Welcome home, Boku-kun.",
        "I see.",
        "Come on.",
        "Here you go.",
        "See you.",
        "Go on~",
        "Go go go",
        "No, no~",
        "No~no~",
        "Me too~",
        "So intense~",
        "One more time~",
        "Zero zero zero~",
        "Inside me.",
        "There there~",
        # Lo que el prompt manda conservar: honoríficos, tratamientos y sonidos.
        "Onee-chan~",
        "Onee-san",
        "Mama, Mama~",
        "Haa... haa...",
        "Ahaha, ahaha",
        "Hehe~ hehe",
        "Fufu, fufu~",
        "Chu~ chu~ chu~",
        "Nn~ nn~",
    ],
)
def test_short_english_and_kept_terms_are_not_flagged(text):
    assert untranslated_reason(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Konnichiwa minna",
        "Daijoubu desu",
        "Kimochi ii",
        "Sugoi, sugoi",
        "Chotto matte",
        "Yamete kudasai",
        "Iku iku~",
        "Dame dame",
        "Yosshi yosshi",
        "Nee, nee~",
        "Hai, hai",
        "Boku no chinpo",
        "Onee-chan, sugoi",
    ],
)
def test_short_romaji_stays_flagged(text):
    assert "romaji" in untranslated_reason(text)
