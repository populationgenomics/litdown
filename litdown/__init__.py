"""litdown — convert scholarly full-text XML to Markdown.

Ships two dialects behind a single :func:`convert` entry point, which
sniffs the document root and dispatches:

* **JATS** — a journal ``<article>`` (PMC / NLM full text) or a BITS
  ``<book-part-wrapper>`` (one NCBI Bookshelf chapter, as Europe PMC serves
  it), via :mod:`litdown.jats`.
* **Elsevier** (``<full-text-retrieval-response>``) — the ScienceDirect
  Article Retrieval API's ``xocs``/``ja``/``ce`` schema, via
  :mod:`litdown.elsevier`.

The :mod:`litdown.mathml` MathML→LaTeX converter and the dialect-neutral
leaves in :mod:`litdown.common` are shared across both dialects.
"""

from __future__ import annotations

import importlib.metadata
import io
import pathlib
import xml.etree.ElementTree as ET
from typing import IO

import defusedxml.ElementTree

from litdown import common, elsevier, jats

# Re-exported as the package's public API (see __all__): callers use
# `from litdown import mml_to_tex, render_mathml`.
from litdown.mathml import FormulaStatus, TokenChar, kept_as_printed, mml_to_tex, render_mathml, unaccounted_tokens

try:
    __version__ = importlib.metadata.version('litdown')
except importlib.metadata.PackageNotFoundError:
    # Package metadata not available — e.g. running directly from the
    # source tree without an editable install.
    __version__ = '0.0.0+unknown'

__all__ = [
    'FormulaStatus',
    'TokenChar',
    '__version__',
    'convert',
    'formula_statuses',
    'kept_as_printed',
    'mml_to_tex',
    'render_mathml',
    'unaccounted_tokens',
]


def convert(source: str | pathlib.Path | bytes | IO[bytes]) -> str:
    """Convert scholarly full-text XML to Markdown.

    ``source`` is a filesystem path (``str`` / ``pathlib.Path``), the XML
    ``bytes`` already in hand, or an open binary stream — a caller that has
    fetched the document need not spill it to a temp file first.

    Sniffs the root element's local name (a single cheap parse) and
    dispatches to the matching dialect. An unrecognised root raises
    rather than returning ``''`` — a silent empty string would mask
    "wrong bytes" bugs in the caller, the exact failure mode the Elsevier
    dialect was added to fix.
    """
    root = _parse_root(source)
    if root is None:
        return ''

    name = common.get_tag(root)
    if name == 'article':
        return jats.render(root)
    if name == 'book-part-wrapper':
        return jats.render_book_part_wrapper(root)
    if name == 'full-text-retrieval-response':
        return elsevier.render(root)
    raise ValueError(f'unrecognized root element: {root.tag}')


def formula_statuses(source: str | pathlib.Path | bytes | IO[bytes]) -> list[FormulaStatus]:
    """List each formula :func:`convert` writes as LaTeX for ``source``, with its status.

    ``source`` is what :func:`convert` takes. A formula is failed when its
    LaTeX holds a character with no LaTeX mapping, kept as printed, which may
    not compile; every other formula is ok. Formulas come in XML document
    order, each with its index in the list, its id attribute where the XML
    has one, and the LaTeX written. No model, no LaTeX run: the result
    depends only on ``source``.

    Raises:
        ValueError: On a root :func:`convert` rejects.
    """
    root = _parse_root(source)
    if root is None:
        raise ValueError('document has no root element')
    name = common.get_tag(root)
    if name in ('article', 'book-part-wrapper'):
        return jats.formula_statuses(root)
    if name == 'full-text-retrieval-response':
        return elsevier.formula_statuses(root)
    raise ValueError(f'unrecognized root element: {root.tag}')


def _parse_root(source: str | pathlib.Path | bytes | IO[bytes]) -> ET.Element | None:
    parseable = io.BytesIO(source) if isinstance(source, bytes) else source
    return defusedxml.ElementTree.parse(parseable).getroot()
