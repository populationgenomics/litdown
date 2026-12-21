"""`formula_statuses` reports each formula a document's Markdown writes, failed when it holds a kept character."""

from litdown import FormulaStatus, TokenChar, convert, formula_statuses

_OPEN = b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>'
_CLOSE = b'</body></article>'
_REGISTERED_OVER_P = (
    b'<mml:math><mml:mover accent="true"><mml:mi>p</mml:mi><mml:mo>&#xAE;</mml:mo></mml:mover></mml:math>'
)
_X_AT_MOST_2 = b'<mml:math><mml:mi>x</mml:mi><mml:mo>&#x2264;</mml:mo><mml:mn>2</mml:mn></mml:math>'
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
    assert status.status == 'failed'
    assert status.kept_as_printed == (TokenChar('®', 'math/mover[1]/mo[2]'),)
    assert status.reason == (
        'holds a character with no LaTeX mapping, kept as printed, that may not compile: '
        'U+00AE ® at math/mover[1]/mo[2]'
    )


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
