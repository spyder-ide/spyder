# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Utilities needed by the fallback completion engine.
"""

# Standard imports
import importlib
import os
import os.path as osp
import re

# Third-party imports
from pygments.lexer import words
from pygments.lexers import (get_lexer_for_filename, get_lexer_by_name,
                             TextLexer)

# Local imports
from spyder.utils.misc import memoize
from spyder.utils.qstringhelpers import qstring_length


# Extensions for which Pygments picks the wrong lexer, or none.
custom_extension_lexer_mapping = {
    '.ipynb': 'json',
    '.nt': 'bat',
    '.m': 'matlab',
    **dict.fromkeys(
        ('.properties', '.session', '.inf', '.reg', '.url', '.cfg', '.cnf',
         '.aut', '.iss'),
        'ini',
    ),
}

letter_regex = re.compile(r'\w')
empty_regex = re.compile(r'\s')

# CamelCase and snake_case regex:
# Get all valid tokens that start by a letter (Unicode) and are
# followed by a sequence of letters, numbers or underscores of length > 0
all_regex = re.compile(r'[^\W\d_]\w+')

# CamelCase, snake_case and kebab-case regex:
# Same as above, but it also considers words separated by "-"
kebab_regex = re.compile(r'[^\W\d_]\w+[-\w]*')

LANGUAGE_REGEX = {
    'css': kebab_regex,
    'scss': kebab_regex,
    'html': kebab_regex,
    'xml': kebab_regex
}

# Characters searched for words in one call. The search keeps the GIL.
WORDS_CHUNK_SIZE = 65536


def find_lexer_for_filename(filename):
    """Get a Pygments Lexer given a filename.
    """
    filename = filename or ''
    root, ext = os.path.splitext(filename)
    if ext in custom_extension_lexer_mapping:
        lexer = get_lexer_by_name(custom_extension_lexer_mapping[ext])
    else:
        try:
            lexer = get_lexer_for_filename(filename)
        except Exception:
            return TextLexer()
    return lexer


def get_keywords(lexer):
    """Get the keywords for a given lexer.
    """
    search_attrs = ('builtin', 'keyword', 'word')
    keywords = []
    for attr in dir(lexer):
        for search_attr in search_attrs:
            if attr.lower().startswith(search_attr):
                keywords += getattr(lexer, attr)

    if not hasattr(lexer, 'tokens'):
        return keywords
    if 'keywords' in lexer.tokens:
        try:
            return keywords + lexer.tokens['keywords'][0][0].words
        except Exception:
            pass
    for vals in lexer.tokens.values():
        for val in vals:
            try:
                if isinstance(val[0], words):
                    keywords.extend(val[0].words)
                else:
                    ini_val = val[0]
                    if ')\\b' in val[0] or ')(\\s+)' in val[0]:
                        val = re.sub(r'\\.', '', val[0])
                        val = re.sub(r'[^0-9a-zA-Z|]+', '', val)
                        if '|' in ini_val:
                            keywords.extend(val.split('|'))
                        else:
                            keywords.append(val)
            except Exception:
                continue
    return keywords


def get_words(text, exclude_offset=None, language=''):
    """
    Extract all words from a source code file to be used in code completion.

    Extract the list of words that contains the file in the editor,
    to carry out the inline completion similar to VSCode.
    """
    regex = LANGUAGE_REGEX.get(language.lower(), all_regex)
    if exclude_offset is not None:
        excluded = find_word_from(text, exclude_offset, regex)
        if excluded is not None and excluded.start() <= exclude_offset:
            return (
                find_all_words(text, 0, excluded.start(), regex)
                + find_all_words(text, excluded.end(), len(text), regex)
            )

    return find_all_words(text, 0, len(text), regex)


def find_all_words(text, start, end, regex):
    """Find the words of `text` between two offsets."""
    tokens = []
    while start < end:
        # A line break is never part of a word.
        chunk_end = text.find('\n', start + WORDS_CHUNK_SIZE, end)
        if chunk_end == -1:
            chunk_end = end
        tokens += regex.findall(text, start, chunk_end)
        start = chunk_end
    return tokens


def find_word_from(text, offset, regex):
    """Find the first word that ends at `offset` or after it."""
    line_start = text.rfind('\n', 0, offset) + 1
    for match in regex.finditer(text, line_start):
        if match.end() >= offset:
            return match
    return None


def is_prefix_valid(text, offset, language):
    """Check if current offset prefix is valid."""
    # Account for length differences in text when using characters
    # such as emojis in the editor.
    # Fixes spyder-ide/spyder#11862
    utf16_diff = qstring_length(text) - len(text)

    new_offset = offset - utf16_diff - 1
    if new_offset >= len(text) or new_offset < 0:
        return False

    current_pos_text = text[new_offset]

    empty_start = empty_regex.match(current_pos_text) is not None
    regex = LANGUAGE_REGEX.get(language.lower(), all_regex)
    match = find_word_from(text, offset, regex)
    if match is None:
        # There are no words after the offset.
        in_word = letter_regex.match(current_pos_text) is not None
    else:
        in_word = match.start() <= offset
    return in_word or empty_start


@memoize
def get_parent_until(path):
    """
    Given a file path, determine the full module path.

    e.g. '/usr/lib/python3.7/dist-packages/numpy/core/__init__.pyc' yields
    'numpy.core.__init__'
    """
    dirname = osp.dirname(path)
    mod = osp.basename(path)
    mod = osp.splitext(mod)[0]
    spec = importlib.machinery.PathFinder.find_spec(mod, [dirname])
    if not spec:
        return
    items = [mod]
    while spec:
        items.append(osp.basename(dirname))
        dirname = osp.dirname(dirname)
        spec = importlib.machinery.PathFinder.find_spec('__init__',
                                                        [dirname + os.sep])
    return '.'.join(reversed(items))
