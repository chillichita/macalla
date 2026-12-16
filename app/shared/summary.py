"""The line of a summary that names what it is based on."""

import re

SOURCES = ("speech", "description", "both")
SOURCE_LABELS = {
    "ru": dict(zip(SOURCES, ("По речи", "По описанию", "По речи и описанию"))),
    "uk": dict(zip(SOURCES, ("За мовленням", "За описом", "За мовленням і описом"))),
    "en": dict(zip(SOURCES, ("Based on speech", "Based on the description", "Based on speech and description"))),
}
# SEARCH_VECTOR in the models repeats this pattern in SQL.
LABEL_PATTERN = "^(По речи и описанию|По речи|По описанию|За мовленням і описом|За мовленням|За описом|Based on speech and description|Based on speech|Based on the description): "


def without_label(summary: str) -> str:
    return re.sub(LABEL_PATTERN, "", summary)
