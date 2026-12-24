"""Shows the app in the farmer's language.

The code is written in English. app/static/lang-ur.js maps each English text to Urdu and is shared
with the browser, where app/static/i18n.js follows the same rules. A text without a translation is
shown in English.

A key may hold places to fill, as in "Rain expected {when}, about {amount}". Sentences that were put
together elsewhere, or saved in the database, are recognised by such keys too. A place called n, n2
and so on only takes a number.
"""
import json
import re
from functools import lru_cache
from pathlib import Path

LANGUAGES = {"en": "English", "ur": "اردو"}
RIGHT_TO_LEFT = ("ur",)
PLACE = re.compile(r"\{(\w+)\}")
MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sept?|Oct|Nov|Dec"
DATE = re.compile(rf"(?:(Mon|Tue|Wed|Thu|Fri|Sat|Sun) )?(?:(\d{{1,2}}) )?({MONTHS})(?: (\d{{4}}))?")


# Marks that keep "9°C", "5:17 PM" and "-0.12" in one piece, because right-to-left text would turn them around.
NUMBER = re.compile(r"(?<![\w.\u2066-])(?:[-−+]?[0-9][0-9.,:]*(?:°[CF]?| [AP]M)|[-−+][0-9][0-9.]*|°[CF])(?!\w)")


@lru_cache
def _texts(language: str) -> dict:
    source = Path(f"app/static/lang-{language}.js").read_text(encoding="utf-8")
    return json.loads(source[source.index("{"):source.rindex("}") + 1])


@lru_cache
def _patterns(language: str) -> list:
    """The keys with places, the most specific first."""
    def compiled(key):
        parts = PLACE.split(key)
        return re.compile("".join(re.escape(part) if i % 2 == 0 else
                                  rf"(?P<{part}>{'-?[0-9][0-9.,:]*' if re.fullmatch(r'n[0-9]*', part) else '.+?'})"
                                  for i, part in enumerate(parts)), re.S)
    keys = sorted((key for key in _texts(language) if PLACE.search(key)), key=lambda key: -len(PLACE.sub("", key)))
    return [(compiled(key), key) for key in keys]


def fill(text: str, values: dict) -> str:
    return PLACE.sub(lambda m: str(values.get(m[1], m[0])), text)


def keep_numbers(text: str, language: str) -> str:
    return NUMBER.sub("\u2066\\g<0>\u2069", text) if language in RIGHT_TO_LEFT else text


def translate(text, language: str, **values) -> str:
    """`values` are filled in as they are. Translate them first if they are words and not names."""
    if text is None or language not in LANGUAGES or language == "en":
        return fill(text, values) if values else text
    return keep_numbers(_translate(text, language, values), language)


def _translate(text, language: str, values: dict) -> str:
    texts = _texts(language)
    if values:
        return fill(texts.get(text, text), values)
    text = str(text)
    if text in texts:
        return texts[text]
    date = DATE.fullmatch(text)
    if date:
        weekday, day, month, year = date.groups()
        return " ".join(filter(None, [weekday and texts[weekday] + "،", day, texts[month[:3]], year]))
    for pattern, key in _patterns(language):
        found = pattern.fullmatch(text)
        if found:
            return fill(texts[key], {name: _translate(part, language, {}) for name, part in found.groupdict().items()})
    return text
