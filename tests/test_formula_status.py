"""`formula_statuses` reports each formula a document's Markdown writes, failed when it holds a kept character."""

import re
from pathlib import Path

import pytest

from litdown import FormulaStatus, TokenChar, convert, formula_statuses, mathml

_FIXTURES_DIR = Path(__file__).parent / 'fixtures'
# The committed Elsevier documents, and the latest version of each PMC article fetched into its own directory.
_FIXTURE_DOCUMENTS = sorted((_FIXTURES_DIR / 'elsevier').glob('*.xml')) + [
    versions[-1] for d in sorted(_FIXTURES_DIR.glob('PMC*')) if (versions := sorted(d.glob(f'{d.name}.*.xml')))
]

_OPEN = b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>'
_CLOSE = b'</body></article>'
_REGISTERED_OVER_P = (
    b'<mml:math><mml:mover accent="true"><mml:mi>p</mml:mi><mml:mo>&#xAE;</mml:mo></mml:mover></mml:math>'
)
_X_AT_MOST_2 = b'<mml:math><mml:mi>x</mml:mi><mml:mo>&#x2264;</mml:mo><mml:mn>2</mml:mn></mml:math>'
_MULTIMAP = b'<mml:math><mml:mi>&#x22B8;</mml:mi></mml:math>'
_TWO_FORMULAS = (
    _OPEN
    + b'<p>Let <inline-formula id="i1">'
    + _X_AT_MOST_2
    + b'</inline-formula>.</p><disp-formula id="e1">'
    + _REGISTERED_OVER_P
    + b'</disp-formula>'
    + _CLOSE
)


def test_formula_with_a_kept_character_is_failed_with_the_character_and_its_place() -> None:
    doc = _OPEN + b'<disp-formula id="e1">' + _REGISTERED_OVER_P + b'</disp-formula>' + _CLOSE
    [status] = formula_statuses(doc)
    assert (status.status, status.kept_as_printed) == ('failed', (TokenChar('®', 'math/mover[1]/mo[2]'),))


def test_fully_mapped_formula_is_ok() -> None:
    doc = _OPEN + b'<disp-formula id="e1">' + _X_AT_MOST_2 + b'</disp-formula>' + _CLOSE
    assert formula_statuses(doc) == [FormulaStatus(0, 'e1', 'mathml', r'x\leq2', ())]


def test_formula_written_from_author_tex_is_ok_though_its_mathml_holds_a_kept_character() -> None:
    doc = (
        _OPEN
        + b'<disp-formula id="e1"><alternatives><tex-math>\\textregistered p</tex-math>'
        + _REGISTERED_OVER_P
        + b'</alternatives></disp-formula>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'e1', 'tex-math', r'\textregistered p', ())]


def test_document_lists_each_formula_in_order_with_its_status() -> None:
    statuses = formula_statuses(_TWO_FORMULAS)
    assert [(s.index, s.id, s.latex, s.status) for s in statuses] == [
        (0, 'i1', r'x\leq2', 'ok'),
        (1, 'e1', r'\overset{\text{®}}{p}', 'failed'),
    ]


def test_markdown_writes_a_failed_formula_as_printed_with_no_marker() -> None:
    assert convert(_TWO_FORMULAS) == 'Let $x\\leq2$.\n\n<a id="e1"></a>\n$$\n\\overset{\\text{®}}{p}\n$$'


def test_formula_in_a_table_cell_has_a_status() -> None:
    doc = (
        _OPEN
        + b'<table-wrap id="t1"><table><tbody><tr><td><inline-formula id="i1">'
        + _MULTIMAP
        + b'</inline-formula></td></tr></tbody></table></table-wrap>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),))]


def test_formula_in_the_article_title_has_a_status() -> None:
    doc = (
        b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><front><article-meta><title-group>'
        b'<article-title>On <inline-formula id="i0">'
        + _MULTIMAP
        + b'</inline-formula> maps</article-title></title-group></article-meta></front><body><p>x</p></body></article>'
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'i0', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),))]


def test_formula_the_markdown_does_not_write_has_no_status() -> None:
    doc = (
        b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><front><article-meta><kwd-group><kwd>'
        b'<inline-formula>'
        + _MULTIMAP
        + b'</inline-formula></kwd></kwd-group></article-meta></front><body><p>x</p></body></article>'
    )
    assert formula_statuses(doc) == []


def test_elsevier_document_lists_its_inline_and_display_formulas_in_order() -> None:
    doc = (
        b'<full-text-retrieval-response xmlns:mml="http://www.w3.org/1998/Math/MathML"><originalText><article>'
        b'<body><sections><section><section-title>S</section-title><para>Let <inline-formula id="fo1">'
        + _X_AT_MOST_2
        + b'</inline-formula>.</para><formula id="fo2">'
        + _MULTIMAP
        + b'</formula></section></sections></body></article></originalText></full-text-retrieval-response>'
    )
    assert formula_statuses(doc) == [
        FormulaStatus(0, 'fo1', 'mathml', r'x\leq2', ()),
        FormulaStatus(1, 'fo2', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),)),
    ]


_NS_OPEN = b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML" xmlns:xlink="http://www.w3.org/1999/xlink"><body>'
_X = b'<inline-formula><mml:math><mml:mi>x</mml:mi></mml:math></inline-formula>'
_CAPTION_LETTERS = 'w' * 112
# The alt text is cut at 120 characters, inside the caption's formula.
_GRAPHIC_TABLE_WITH_A_FORMULA_IN_ITS_CAPTION = (
    _NS_OPEN
    + b'<table-wrap id="t1"><label>T1</label><caption><p>'
    + _CAPTION_LETTERS.encode()
    + b'<inline-formula><mml:math><mml:mi>x</mml:mi><mml:mo>+</mml:mo><mml:mi>y</mml:mi></mml:math></inline-formula>'
    + b'</p></caption><graphic xlink:href="a.png"/></table-wrap>'
    + _CLOSE
)
_SEC_AND_REF_LIST_TITLED_ALIKE = (
    _NS_OPEN
    + b'<sec><title>Refs '
    + _X
    + b'</title><ref-list><title>Refs '
    + _X
    + b'</title><ref id="r1"><mixed-citation>A.</mixed-citation></ref></ref-list></sec>'
    + _CLOSE
)
_TWO_HEADER_ROWS_ALIKE = (
    _NS_OPEN
    + b'<table-wrap id="t1"><table><thead><tr><th>'
    + _X
    + b'</th></tr><tr><th>'
    + _X
    + b'</th></tr></thead><tbody><tr><td>1</td></tr></tbody></table></table-wrap>'
    + _CLOSE
)


def test_alt_text_cut_inside_a_formula_is_written_as_before() -> None:
    assert convert(_GRAPHIC_TABLE_WITH_A_FORMULA_IN_ITS_CAPTION) == (
        f'<a id="t1"></a>\n\n**T1** {_CAPTION_LETTERS}$x+y$\n\n![T1: {_CAPTION_LETTERS}$x+y](a.png)'
    )


def test_formula_cut_short_in_alt_text_has_no_status_of_its_own() -> None:
    assert formula_statuses(_GRAPHIC_TABLE_WITH_A_FORMULA_IN_ITS_CAPTION) == [
        FormulaStatus(0, None, 'mathml', 'x+y', ())
    ]


def test_document_carrying_noncharacters_converts() -> None:
    doc = (
        _OPEN
        + '<p>a ﷐ b <inline-formula><mml:math><mml:mtext>a﷑</mml:mtext></mml:math></inline-formula></p>'.encode()
        + _CLOSE
    )
    assert convert(doc) == 'a ﷐ b $\\text{a﷑}$'


def test_ref_list_titled_as_its_section_writes_one_heading() -> None:
    assert convert(_SEC_AND_REF_LIST_TITLED_ALIKE) == '## Refs $x$\n\n<a id="r1"></a>\nA.'


def test_heading_written_once_has_one_status() -> None:
    assert formula_statuses(_SEC_AND_REF_LIST_TITLED_ALIKE) == [FormulaStatus(0, None, 'mathml', 'x', ())]


def test_header_rows_holding_the_same_formula_are_merged_into_one() -> None:
    assert convert(_TWO_HEADER_ROWS_ALIKE) == '<a id="t1"></a>\n\n**** \n\n| $x$ |\n| --- |\n| 1 |'


def test_merged_header_formula_has_one_status() -> None:
    assert formula_statuses(_TWO_HEADER_ROWS_ALIKE) == [FormulaStatus(0, None, 'mathml', 'x', ())]


def test_status_of_an_inline_formula_is_its_latex_on_one_line_as_written() -> None:
    doc = (
        _OPEN
        + b'<p>So <inline-formula id="i1"><mml:math><mml:mtable>'
        + b'<mml:mtr><mml:mtd><mml:mi>a</mml:mi></mml:mtd></mml:mtr>'
        + b'<mml:mtr><mml:mtd><mml:mi>b</mml:mi></mml:mtd></mml:mtr>'
        + b'</mml:mtable></mml:math></inline-formula>.</p>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'mathml', r'\begin{array}{c} a \\ b \end{array}', ())]


def test_status_of_an_inline_author_tex_formula_is_its_tex_on_one_line_as_written() -> None:
    doc = _OPEN + b'<p>So <inline-formula id="i1"><tex-math>a\n+b</tex-math></inline-formula>.</p>' + _CLOSE
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'tex-math', 'a +b', ())]


def test_header_row_merged_away_leaves_each_later_formula_its_status() -> None:
    doc = (
        _NS_OPEN
        + b'<table-wrap id="t1"><table><thead><tr><th>'
        + _X
        + b'</th></tr><tr><th>'
        + _X
        + b'</th></tr></thead><tbody><tr><td><inline-formula><mml:math><mml:mi>y</mml:mi></mml:math></inline-formula>'
        + b'</td><td>'
        + _X
        + b'</td></tr></tbody></table></table-wrap>'
        + _CLOSE
    )
    assert [(s.index, s.latex) for s in formula_statuses(doc)] == [(0, 'x'), (1, 'y'), (2, 'x')]


def test_formula_written_twice_from_one_rendering_raises() -> None:
    # A graphic-only table's caption is written as its caption and again, within 120 characters, as the image's alt.
    doc = (
        _NS_OPEN
        + b'<table-wrap id="t1"><label>T1</label><caption><p>Rates '
        + _X
        + b'</p></caption><graphic xlink:href="a.png"/></table-wrap>'
        + _CLOSE
    )
    with pytest.raises(ValueError, match=r"formula '\$x\$' at offset \d+ of the Markdown has no status"):
        formula_statuses(doc)


def test_dollar_signs_in_the_prose_are_not_formulas() -> None:
    doc = (
        _OPEN
        + b'<p>It cost US$5 and $10, or R$2 (R$3), for <inline-formula>'
        + _X_AT_MOST_2
        + b'</inline-formula>.</p>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, None, 'mathml', r'x\leq2', ())]


def test_display_formula_in_a_block_quote_has_a_status() -> None:
    doc = _OPEN + b'<disp-quote><p>So</p><disp-formula id="e1">' + _MULTIMAP + b'</disp-formula></disp-quote>' + _CLOSE
    assert formula_statuses(doc) == [FormulaStatus(0, 'e1', 'mathml', r'\text{⊸}', (TokenChar('⊸', 'math/mi[1]'),))]


def test_display_formula_in_a_list_item_has_a_status() -> None:
    doc = (
        _OPEN
        + b'<list><list-item><p>So</p><disp-formula id="e1">'
        + _X_AT_MOST_2
        + b'</disp-formula></list-item></list>'
        + _CLOSE
    )
    assert formula_statuses(doc) == [FormulaStatus(0, 'e1', 'mathml', r'x\leq2', ())]


def _in_a_cell(content: bytes) -> bytes:
    return (
        _OPEN
        + b'<table-wrap id="t1"><table><tbody><tr><td>'
        + content
        + b'</td></tr></tbody></table></table-wrap>'
        + _CLOSE
    )


def test_display_formula_in_a_table_cell_has_a_status() -> None:
    doc = _in_a_cell(b'<disp-formula id="e1">' + _X_AT_MOST_2 + b'</disp-formula>')
    assert formula_statuses(doc) == [FormulaStatus(0, 'e1', 'mathml', r'x\leq2', ())]


_BARRED_MULTIMAP = b'<mml:math><mml:mo>|</mml:mo><mml:mi>&#x22B8;</mml:mi><mml:mo>|</mml:mo></mml:math>'
_BARRED_X = b'<mml:math><mml:mo>|</mml:mo><mml:mi>x</mml:mi><mml:mo>|</mml:mo></mml:math>'
_NORM_X = b'<mml:math><mml:mo>&#x2016;</mml:mo><mml:mi>x</mml:mi><mml:mo>&#x2016;</mml:mo></mml:math>'


def test_formula_with_a_kept_character_and_bars_in_a_table_cell_is_failed() -> None:
    doc = _in_a_cell(b'<inline-formula id="i1">' + _BARRED_MULTIMAP + b'</inline-formula>')
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'mathml', r'|\text{⊸}|', (TokenChar('⊸', 'math/mi[2]'),))]


def test_single_bar_in_a_table_cell_formula_is_written_as_vert() -> None:
    doc = _in_a_cell(b'<inline-formula>' + _BARRED_X + b'</inline-formula>')
    assert convert(doc).endswith('| $\\vert x\\vert$ |')


def test_single_bars_in_a_table_cell_formula_are_reported_as_written() -> None:
    doc = _in_a_cell(b'<inline-formula id="i1">' + _BARRED_X + b'</inline-formula>')
    assert formula_statuses(doc) == [FormulaStatus(0, 'i1', 'mathml', '|x|', ())]


def test_double_bar_in_a_table_cell_formula_is_written_as_capital_vert() -> None:
    doc = _in_a_cell(b'<inline-formula>' + _NORM_X + b'</inline-formula>')
    assert convert(doc).endswith('| $\\Vert x\\Vert$ |')


def test_bar_in_the_column_specification_of_a_table_cell_formula_is_escaped() -> None:
    doc = _in_a_cell(
        b'<inline-formula><tex-math>\\begin{array}{c|c} a &amp; b \\end{array}</tex-math></inline-formula>'
    )
    assert convert(doc).endswith('| $\\begin{array}{c\\|c} a & b \\end{array}$ |')


def test_bar_in_table_cell_text_is_escaped() -> None:
    assert convert(_in_a_cell(b'a|b')).endswith('| a\\|b |')


def test_tex_math_opened_by_template_braces_is_written_as_its_formula() -> None:
    tex = b'\\documentclass[12pt]{minimal}\\begin{document}\n}{}$x^2$\\end{document}'
    doc = _OPEN + b'<p>So <inline-formula><tex-math>' + tex + b'</tex-math></inline-formula>.</p>' + _CLOSE
    assert convert(doc) == 'So $x^2$.'


def test_fixture_documents_are_found() -> None:
    assert _FIXTURE_DOCUMENTS


@pytest.mark.parametrize('xml_path', _FIXTURE_DOCUMENTS, ids=lambda p: p.name)
def test_markdown_is_the_same_while_formulas_are_recorded(xml_path: Path) -> None:
    assert mathml.record_formulas(lambda: convert(xml_path))[0] == convert(xml_path)


# Where a later step may put a line break and the block-quote markers or indentation after it, or collapse whitespace.
_GAP = r'(?:[ \t]|(?:\n|<br>)[ \t>]*)*'
# How a bar a formula writer wrote stands in a table cell.
_BAR_IN_THE_MARKDOWN = {'|': r'(?:\||\\vert|\\\|)', r'\|': r'\\(?:\||Vert)'}


def _as_written(latex: str) -> str:
    """A pattern for ``latex`` as it stands in the Markdown after a table cell, block quote or list item."""
    tokens = [m.group(0) for m in re.finditer(r'\\\||\\[A-Za-z]+|\\.|\S', latex)]
    return _GAP.join(_BAR_IN_THE_MARKDOWN.get(token, re.escape(token)) for token in tokens)


@pytest.mark.parametrize('xml_path', _FIXTURE_DOCUMENTS, ids=lambda p: p.name)
def test_statuses_are_the_formulas_the_markdown_writes_in_order(xml_path: Path) -> None:
    md = convert(xml_path)
    outside: list[str] = []
    pos = 0
    for status in formula_statuses(xml_path):
        latex = _as_written(status.latex)
        written = re.compile(rf'\$\${_GAP}{latex}{_GAP}\$\$|\${latex}\$')
        found = written.search(md, pos)
        assert found is not None, f'formula {status.index} {status.latex!r} is not written after offset {pos}'
        outside.append(md[pos : found.start()])
        pos = found.end()
    outside.append(md[pos:])
    # A `$` outside the statuses' formulas opens a formula with no status; one before a digit is a price in the prose.
    assert [text for text in outside if re.search(r'(?<!\\)\$(?!\d)', text)] == []
