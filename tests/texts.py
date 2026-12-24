"""Finds the texts that the pages and scripts ask to have translated: _('...'), _html('...') and t('...')."""
import ast
import re
from pathlib import Path

STRING = r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*\""""
CALL = re.compile(rf"(?<![\w.$])(?:_|_html|t|say)\(\s*((?:{STRING})(?:\s*(?:{STRING}))*)")


def used_texts() -> set:
    files = [*Path("app/templates").glob("*.html"), *Path("app/static").glob("*.js"), Path("app/services/alerts.py")]
    found = set()
    for file in files:
        if file.name.startswith(("lang-", "i18n")):
            continue
        source = file.read_text(encoding="utf-8")
        for literals in CALL.findall(source):
            found.add("".join(ast.literal_eval(part) for part in re.findall(STRING, literals)))
    return {text for text in found if re.search(r"[A-Za-z.]", text)}
