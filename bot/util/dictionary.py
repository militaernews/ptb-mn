import re

REPLACEMENTS = {
    "Kyjiw": r"Kie[wv]",
    "Lemberg": r"L[wv][io][wv]",
    "Königsberg": r"Kaliningrad",
    "Selenskij": r"Zelensky",
    "Charkiw": r"Charkow",
    "Odesa": r"Odessa"
}


def replace_name(text: str) -> str:
    for replacement, pattern in REPLACEMENTS.items():
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)

    return text
