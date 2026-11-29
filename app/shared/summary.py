"""The line of a summary that names what it is based on."""

import re

SOURCE_LABELS = {"speech": "По речи", "description": "По описанию", "both": "По речи и описанию"}
# SEARCH_EXPR in the models repeats this pattern in SQL.
LABEL_PATTERN = "^(По речи и описанию|По речи|По описанию): "


def without_label(summary: str) -> str:
    return re.sub(LABEL_PATTERN, "", summary)
