import re

# Keep the same whitespace set and UTF-16 length as the editor's replace(/\s/g, '').length.
_WHITESPACE = re.compile(r"[\t-\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")


def manuscript_word_count(content: str) -> int:
    return len(_WHITESPACE.sub("", content).encode("utf-16-le")) // 2
