"""MathML → LaTeX converter.

Public API:
    mml_to_tex(elem)                — convert a MathML Element to a LaTeX string
    render_mathml(elem, ...)        — wrap in $…$ or $$…$$
    kept_as_printed(elem)           — the characters with no LaTeX mapping, written as printed
    unaccounted_tokens(elem, latex) — the token characters a LaTeX string does not account for
    FormulaStatus                   — a document formula's LaTeX, and failed when it holds a kept character
    record_formulas(render)         — a rendering's Markdown and the status of each formula it writes
    write_formula / write_mathml    — how a renderer writes a formula, so record_formulas records it
"""

from __future__ import annotations

import collections
import contextvars
import dataclasses
import re as _re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from typing import Literal, NamedTuple

from litdown import common

# ---------------------------------------------------------------------------
# Lookup tables
# ---------------------------------------------------------------------------

# Unicode operators → LaTeX commands.  mo element text is looked up here.
_MO = {
    # Arithmetic / algebra
    '+': '+',
    '-': '-',
    '−': '-',
    '±': r'\pm',
    '∓': r'\mp',
    '×': r'\times',
    '÷': r'\div',
    '·': r'\cdot',
    '∘': r'\circ',
    '=': '=',
    '≠': r'\neq',
    '<': '<',
    '>': '>',
    '≤': r'\leq',
    '≥': r'\geq',
    '≪': r'\ll',
    '≫': r'\gg',
    '≈': r'\approx',
    '≡': r'\equiv',
    '∼': r'\sim',
    '∗': '*',  # ASTERISK OPERATOR: the math-mode asterisk
    '\u204e': '*',  # LOW ASTERISK
    '⋅': r'\cdot',  # DOT OPERATOR
    '⋄': r'\diamond',
    '△': r'\triangle',
    '⩽': r'\leqslant',
    '⩾': r'\geqslant',
    '≢': r'\not\equiv',
    '≁': r'\nsim',
    '≜': r'\triangleq',
    '∣': r'\mid',
    '∖': r'\setminus',
    '∀': r'\forall',
    '⋃': r'\bigcup',
    '⋂': r'\bigcap',
    '↗': r'\nearrow',
    '↘': r'\searrow',
    '⇀': r'\rightharpoonup',
    '↛': r'\nrightarrow',
    '≃': r'\simeq',
    '∝': r'\propto',
    '\u2010': '-',  # HYPHEN: a minus between operands
    '\u2013': r'\text{--}',  # EN DASH
    '\u2014': r'\text{---}',  # EM DASH
    '\u2206': r'\Delta',  # INCREMENT
    '\u220a': r'\in',  # SMALL ELEMENT OF
    '\u2203': r'\exists',
    '\u2215': '/',  # DIVISION SLASH
    '\u2219': r'\bullet',  # BULLET OPERATOR
    '\u2022': r'\bullet',
    '\u2245': r'\cong',
    '\u2273': r'\gtrsim',
    '\u2299': r'\odot',  # CIRCLED DOT OPERATOR
    '\u22c6': r'\star',  # STAR OPERATOR
    '\u2606': r'\star',  # WHITE STAR
    '\u2322': r'\frown',
    '\u266f': r'\sharp',
    '\u2a01': r'\bigoplus',  # N-ARY CIRCLED PLUS SIGN
    '\u21c9': r'\rightrightarrows',  # RIGHTWARDS PAIRED ARROWS
    '\u21cc': r'\rightleftharpoons',
    '\u27f6': r'\longrightarrow',
    '\u2081': r'{}_{1}',  # SUBSCRIPT ONE
    '\u2082': r'{}_{2}',  # SUBSCRIPT TWO
    '\uff1c': '<',  # FULLWIDTH LESS-THAN SIGN
    '\uff1e': '>',  # FULLWIDTH GREATER-THAN SIGN
    '\u3008': r'\langle',  # LEFT ANGLE BRACKET
    '\u3009': r'\rangle',
    # Set / logic
    '∈': r'\in',
    '∉': r'\notin',
    '∋': r'\ni',
    '⊂': r'\subset',
    '⊃': r'\supset',
    '⊆': r'\subseteq',
    '⊇': r'\supseteq',
    '∪': r'\cup',
    '∩': r'\cap',
    '∅': r'\emptyset',
    '∧': r'\wedge',
    '∨': r'\vee',
    '¬': r'\neg',
    # Calculus / analysis
    '∑': r'\sum',
    '∏': r'\prod',
    '∫': r'\int',
    '∬': r'\iint',
    '∭': r'\iiint',
    '∮': r'\oint',
    '∂': r'\partial',
    '∇': r'\nabla',
    '∞': r'\infty',
    '′': r"'",
    '″': r"''",
    # Arrows
    '→': r'\rightarrow',
    '←': r'\leftarrow',
    '↔': r'\leftrightarrow',
    '⇒': r'\Rightarrow',
    '⇐': r'\Leftarrow',
    '⇔': r'\Leftrightarrow',
    '↑': r'\uparrow',
    '↓': r'\downarrow',
    '↦': r'\mapsto',
    # Dots
    '…': r'\ldots',
    '⋯': r'\cdots',
    '⋮': r'\vdots',
    '⋱': r'\ddots',
    # Misc
    '_': r'\_',  # LOW LINE — visible underscore in math mode
    '$': r'\$',  # DOLLAR SIGN — literal currency symbol
    '#': r'\#',  # NUMBER SIGN — literal hash
    '%': r'\%',  # PERCENT SIGN — literal percent
    '&': r'\&',
    '\\': r'\backslash',  # a raw backslash would join the next one into \\, a line break
    '~': r'\sim',  # a raw tilde is a space
    '|': r'|',
    '‖': r'\|',
    '⊥': r'\perp',
    '∥': r'\parallel',
    '⊕': r'\oplus',
    '⊗': r'\otimes',
    '√': r'\sqrt',
    # Arrows (extended)
    '↕': r'\updownarrow',
    '⇑': r'\Uparrow',
    '⇓': r'\Downarrow',
    '⇕': r'\Updownarrow',
    # Brackets (when used as mo rather than mfenced).
    # Use plain chars here — \left/\right require pairing; mfenced handles sizing.
    '(': '(',
    ')': ')',
    '[': '[',
    ']': ']',
    '{': r'\{',
    '}': r'\}',  # literal braces (not TeX groups)
    '⟨': r'\langle',
    '⟩': r'\rangle',
    '\u2329': r'\langle',
    '\u232a': r'\rangle',  # CJK angle brackets (common alias)
    '⌈': r'\lceil',
    '⌉': r'\rceil',
    '⌊': r'\lfloor',
    '⌋': r'\rfloor',
    # Invisible operators — produce no output in static rendering
    '\u2061': '',  # FUNCTION APPLICATION
    '\u2062': '',  # INVISIBLE TIMES
    '\u2063': '',  # INVISIBLE SEPARATOR
    '\u2064': '',  # INVISIBLE PLUS
    # Unicode spaces — map to LaTeX spacing commands
    '\u00a0': r'\ ',  # NO-BREAK SPACE
    '\u2002': r'\;',  # EN SPACE
    '\u2003': r'\quad',  # EM SPACE
    '\u2004': r'\;',  # THREE-PER-EM SPACE
    '\u2005': r'\;',  # FOUR-PER-EM SPACE
    '\u2009': r'\,',  # THIN SPACE
    '\u200a': r'\,',  # HAIR SPACE
    '\u205f': r'\:',  # MEDIUM MATHEMATICAL SPACE
    # Misc symbols
    '\u0332': r'\_',  # COMBINING LOW LINE → visible underscore
    '\u200b': '',  # ZERO WIDTH SPACE → discard
}

# Greek and other special letters used in mi / mo.
_LETTERS = {
    'α': r'\alpha',
    'β': r'\beta',
    'γ': r'\gamma',
    'δ': r'\delta',
    'ε': r'\epsilon',
    'ζ': r'\zeta',
    'η': r'\eta',
    'θ': r'\theta',
    'ι': r'\iota',
    'κ': r'\kappa',
    'λ': r'\lambda',
    'μ': r'\mu',
    'ν': r'\nu',
    'ξ': r'\xi',
    'π': r'\pi',
    'ρ': r'\rho',
    'σ': r'\sigma',
    'τ': r'\tau',
    'υ': r'\upsilon',
    'φ': r'\phi',
    'χ': r'\chi',
    'ψ': r'\psi',
    'ω': r'\omega',
    'ο': 'o',  # GREEK SMALL LETTER OMICRON: LaTeX has no command; it is drawn as a Latin o
    'µ': r'\mu',  # MICRO SIGN
    'ϖ': r'\varpi',  # GREEK PI SYMBOL
    'ϒ': r'\Upsilon',  # GREEK UPSILON WITH HOOK SYMBOL
    'ħ': r'\hbar',
    'Ī': r'\bar{I}',
    'Γ': r'\Gamma',
    'Δ': r'\Delta',
    'Θ': r'\Theta',
    'Λ': r'\Lambda',
    'Ξ': r'\Xi',
    'Π': r'\Pi',
    'Σ': r'\Sigma',
    'Υ': r'\Upsilon',
    'Φ': r'\Phi',
    'Ψ': r'\Psi',
    'Ω': r'\Omega',
    # Variants
    'ϵ': r'\varepsilon',
    'ϑ': r'\vartheta',
    'ϕ': r'\varphi',
    'ϱ': r'\varrho',
    'ς': r'\varsigma',
    # Misc letter-like
    '∞': r'\infty',
    'ℓ': r'\ell',
    'ℏ': r'\hbar',
    'ℜ': r'\Re',
    'ℑ': r'\Im',
    '℘': r'\wp',
    '†': r'\dagger',
    '‡': r'\ddagger',
    '′': r"'",
    '″': r"''",
    '‴': r"'''",  # primes (also in _MO)
    # Double-struck (blackboard bold) — requires amssymb
    'ℕ': r'\mathbb{N}',
    'ℤ': r'\mathbb{Z}',
    'ℚ': r'\mathbb{Q}',
    'ℝ': r'\mathbb{R}',
    'ℂ': r'\mathbb{C}',
    'ℙ': r'\mathbb{P}',
    '𝔽': r'\mathbb{F}',
    # Mathematical italic / double-struck letters (U+2100 block)
    'ⅆ': r'\mathrm{d}',  # differential d
    'ⅇ': r'\mathrm{e}',  # Euler's number
    'ⅈ': r'\mathrm{i}',  # imaginary unit
    'ⅉ': r'\mathrm{j}',  # imaginary unit (engineering)
    # Script letters
    '\u212c': r'\mathcal{B}',
    '\u2130': r'\mathcal{E}',
    '\u2131': r'\mathcal{F}',
    '\u210b': r'\mathcal{H}',
    '\u2110': r'\mathcal{I}',
    '\u2112': r'\mathcal{L}',
    '\u2133': r'\mathcal{M}',
    '\u211b': r'\mathcal{R}',
    # Superscript digits / ordinal indicators
    '\u00b2': '2',
    '\u00b3': '3',
    '\u00b9': '1',
    '\u00aa': r'\mathrm{a}',  # FEMININE ORDINAL INDICATOR
    '\u00ba': r'\mathrm{o}',  # MASCULINE ORDINAL INDICATOR
    '\u00b0': r'\circ',  # DEGREE SIGN
    '\u00b4': r"'",  # ACUTE ACCENT → prime approximation
    '\u02d9': r'\cdot',  # DOT ABOVE (modifier letter)
    '\u2145': r'\mathbb{D}',  # DOUBLE-STRUCK ITALIC CAPITAL D
    # U+2146 DOUBLE-STRUCK ITALIC SMALL D is already mapped via the literal
    # '\u2146' entry above ("differential d").
    '\u212b': r'\text{\AA}',  # ANGSTROM SIGN
    '\u00c5': r'\text{\AA}',  # LATIN CAPITAL LETTER A WITH RING ABOVE, the usual spelling of the angstrom
    # Standard math function names — map to LaTeX operator commands so they
    # render upright with correct spacing (e.g. <mi>ln</mi> → \ln).
    'arccos': r'\arccos',
    'arcsin': r'\arcsin',
    'arctan': r'\arctan',
    'arg': r'\arg',
    'cos': r'\cos',
    'cosh': r'\cosh',
    'cot': r'\cot',
    'coth': r'\coth',
    'csc': r'\csc',
    'deg': r'\deg',
    'det': r'\det',
    'dim': r'\dim',
    'exp': r'\exp',
    'gcd': r'\gcd',
    'hom': r'\hom',
    'inf': r'\inf',
    'ker': r'\ker',
    'lg': r'\lg',
    'lim': r'\lim',
    'liminf': r'\liminf',
    'limsup': r'\limsup',
    'ln': r'\ln',
    'log': r'\log',
    'max': r'\max',
    'min': r'\min',
    'Pr': r'\Pr',
    'sec': r'\sec',
    'sin': r'\sin',
    'sinh': r'\sinh',
    'sup': r'\sup',
    'tan': r'\tan',
    'tanh': r'\tanh',
}


# Extend _LETTERS with Mathematical Alphanumeric Symbols (U+1D400 block).
# Generated programmatically to avoid non-ASCII source characters.
def _add_math_alphanumeric() -> None:  # noqa: C901
    up = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
    lo = 'abcdefghijklmnopqrstuvwxyz'
    # Mathematical bold:  capital U+1D400, small U+1D41A
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D400 + _i)] = r'\mathbf{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D41A + _i)] = r'\mathbf{' + _c + '}'
    # Mathematical italic: capital U+1D434, small U+1D44E (default italic = plain)
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D434 + _i)] = _c
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D44E + _i)] = _c
    # Mathematical bold-italic: capital U+1D468, small U+1D482
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D468 + _i)] = r'\boldsymbol{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D482 + _i)] = r'\boldsymbol{' + _c + '}'
    # Mathematical script (calligraphic): capital U+1D49C, small U+1D4B6
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D49C + _i)] = r'\mathcal{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D4B6 + _i)] = r'\mathcal{' + _c + '}'
    # Mathematical fraktur: capital U+1D504, small U+1D51E
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D504 + _i)] = r'\mathfrak{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D51E + _i)] = r'\mathfrak{' + _c + '}'
    # Mathematical double-struck: capital U+1D538, small U+1D552
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D538 + _i)] = r'\mathbb{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D552 + _i)] = r'\mathbb{' + _c + '}'
    # Mathematical bold script: capital U+1D4D0, small U+1D4EA
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D4D0 + _i)] = r'\mathcal{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D4EA + _i)] = r'\mathcal{' + _c + '}'
    # Mathematical bold fraktur: capital U+1D56C, small U+1D586
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D56C + _i)] = r'\mathfrak{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D586 + _i)] = r'\mathfrak{' + _c + '}'
    # Mathematical sans-serif: capital U+1D5A0, small U+1D5BA
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D5A0 + _i)] = r'\mathsf{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D5BA + _i)] = r'\mathsf{' + _c + '}'
    # Mathematical monospace: capital U+1D670, small U+1D68A
    for _i, _c in enumerate(up):
        _LETTERS[chr(0x1D670 + _i)] = r'\mathtt{' + _c + '}'
    for _i, _c in enumerate(lo):
        _LETTERS[chr(0x1D68A + _i)] = r'\mathtt{' + _c + '}'


_add_math_alphanumeric()

# Operators whose under/over scripts should use _/^ (limit position).
_LIMIT_OPS = {
    r'\sum',
    r'\prod',
    r'\coprod',
    r'\int',
    r'\iint',
    r'\iiint',
    r'\oint',
    r'\bigcup',
    r'\bigcap',
    r'\bigvee',
    r'\bigwedge',
    r'\bigoplus',
    r'\bigotimes',
    r'\lim',
    r'\limsup',
    r'\liminf',
    r'\sup',
    r'\inf',
    r'\max',
    r'\min',
    r'\det',
    r'\gcd',
}

# mover accents: the over-element text → LaTeX accent command.
_ACCENTS = {
    '^': r'\hat',
    'ˆ': r'\hat',
    '~': r'\tilde',
    '˜': r'\tilde',
    '‾': r'\overline',
    '¯': r'\overline',
    '→': r'\vec',
    '\u20e1': r'\overleftrightarrow',  # COMBINING LEFT RIGHT ARROW ABOVE
    '˙': r'\dot',
    '⋅': r'\dot',
    '¨': r'\ddot',
    '˘': r'\breve',
    '˚': r'\mathring',
    'ˇ': r'\check',
    '\u23de': r'\overbrace',  # TOP CURLY BRACKET
}

# munder marks: the under-element text → LaTeX command applied to the base.
_UNDER_MARKS = {
    '\u23df': r'\underbrace',  # BOTTOM CURLY BRACKET
    '\ufe38': r'\underbrace',  # PRESENTATION FORM FOR VERTICAL RIGHT CURLY BRACKET, set under a base
    '_': r'\underline',
    '\u0332': r'\underline',  # COMBINING LOW LINE
}

# Extensible arrows: base LaTeX command → \x...arrow (amsmath).
# When an arrow is the base of mover/munder/munderover, use the extensible
# form so the label stretches the arrow rather than sitting above a fixed glyph.
_XARROWS = {
    r'\rightarrow': r'\xrightarrow',
    r'\leftarrow': r'\xleftarrow',
}

# Fence characters → the TeX delimiter written after \left or \right. A character
# may stand on either side (|x⟩, ]a, b[), so one table serves both.
_DELIMITERS = {
    '(': '(',
    ')': ')',
    '[': '[',
    ']': ']',
    '{': r'\{',
    '}': r'\}',
    '<': '<',
    '>': '>',
    '/': '/',
    '|': '|',
    '∣': '|',  # DIVIDES, used as a vertical bar
    '‖': r'\|',
    '∥': r'\|',  # PARALLEL TO, used as a norm bar
    '⟨': r'\langle',
    '⟩': r'\rangle',
    '\u2329': r'\langle',  # LEFT-POINTING ANGLE BRACKET
    '\u232a': r'\rangle',
    '\u3008': r'\langle',  # LEFT ANGLE BRACKET (CJK)
    '\u3009': r'\rangle',
    '⌈': r'\lceil',
    '⌉': r'\rceil',
    '⌊': r'\lfloor',
    '⌋': r'\rfloor',
}

# mfenced + single mtable → named amsmath matrix environment.
# Keys are (open_char, close_char) pairs.
_MATRIX_ENV = {
    ('(', ')'): 'pmatrix',
    ('[', ']'): 'bmatrix',
    ('{', '}'): 'Bmatrix',
    ('|', '|'): 'vmatrix',
    ('‖', '‖'): 'Vmatrix',
}

# Unambiguous stretchy fence chars for mo elements.
# | and ‖ are excluded: they open and close alike, so the mo handler cannot
# tell which side it is on without parent context.
_MO_STRETCHY_OPEN = frozenset('([{⟨⌈⌊')
_MO_STRETCHY_CLOSE = frozenset(')]}⟩⌉⌋')

# mathvariant attribute → LaTeX font command (None = default/no-op).
_MATHVARIANT = {
    'normal': r'\mathrm',
    'bold': r'\mathbf',
    'italic': None,  # default for mi; no-op
    'bold-italic': r'\boldsymbol',
    'script': r'\mathcal',
    'bold-script': r'\mathcal',
    'fraktur': r'\mathfrak',
    'bold-fraktur': r'\mathfrak',
    'double-struck': r'\mathbb',
    'sans-serif': r'\mathsf',
    'bold-sans-serif': r'\mathbf',
    'sans-serif-italic': r'\mathsf',
    'sans-serif-bold-italic': r'\mathbf',
    'monospace': r'\mathtt',
}

_BOLD_SYMBOL_COMMANDS = (r'\mathbf', r'\boldsymbol')
_FONT_COMMAND_PREFIXES = (r'\math', r'\bold', r'\text')


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _retarget_array(inner: str, env: str) -> str:
    r"""Rewrite ``\begin{array}{…}…\end{array}`` blocks to use ``env`` instead."""
    return _re.sub(
        r'\\begin\{array\}\{[^}]*\}(.*?)\\end\{array\}',
        lambda m: r'\begin{' + env + r'}' + m.group(1) + r'\end{' + env + r'}',
        inner,
        flags=_re.DOTALL,
    )


def _mml_tag(elem: ET.Element) -> str:
    tag = elem.tag
    return tag.split('}', 1)[1] if '}' in tag else tag


_CTRL_WORD_END = _re.compile(r'\\[A-Za-z]+$')


def _join(parts: Iterable[str]) -> str:
    r"""Concatenate LaTeX fragments, inserting '{}' between control words.

    Prevents a control word from absorbing the first letter of the next
    fragment. E.g. ['\in', 'S'] → '\in{}S', not '\inS'.
    """
    result = ''
    for part in parts:
        if result and _CTRL_WORD_END.search(result) and part and part[0].isalpha():
            result += '{}'
        result += part
    return result


def _is_single_brace_group(s: str) -> bool:
    r"""Return True if s is exactly one {…} group whose braces balance at the end.

    Needed because a string like '{}_{T}^{H}Y' starts with '{' and ends with '}'
    (from \mathrm{Y}) but is NOT a single group — misidentifying it causes
    double-script errors in nested mmultiscripts.
    """
    if not (s.startswith('{') and s.endswith('}')):
        return False
    depth = 0
    for i, ch in enumerate(s):
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return i == len(s) - 1
    return False


def _brace(s: str) -> str:
    r"""Wrap s in LaTeX braces for use as a script argument (^, _).

    Only bare single ASCII characters are left unbraced (x^2, x_i).
    Everything else — multi-char strings, LaTeX commands — gets braces so that
    adjacent letters can't accidentally extend the command name (e.g. ^\inftyf
    would tokenise as the undefined \inftyf).
    """
    if not s:
        return '{}'
    if _is_single_brace_group(s):
        return s
    if len(s) == 1 and (s.isalnum() or s in '+-=<>|'):
        return s
    return '{' + s + '}'


def _brace_arg(s: str) -> str:
    r"""Always wrap in braces — for \frac, \sqrt, \binom, etc. arguments."""
    if not s:
        return '{}'
    if _is_single_brace_group(s):
        return s
    return '{' + s + '}'


def _has_bare(s: str, char: str) -> bool:
    """Return True if s contains `char` at brace-depth 0."""
    depth = 0
    for ch in s:
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
        elif ch == char and depth == 0:
            return True
    return False


def _script_base(s: str, script_char: str) -> str:
    """Wrap base in braces to avoid a double-script error.

    Only when adding `script_char` would create one (e.g. x_i + _j →
    {x_i}_j, but x_i + ^2 is fine).
    """
    if _has_bare(s, script_char):
        return '{' + s + '}'
    return s


def _children(elem: ET.Element) -> list[ET.Element]:
    """Direct child elements, skipping any non-MathML nodes."""
    return list(elem)


# Characters that need special treatment when they appear inside \text{}.
# Maps a char → its LaTeX equivalent (emitted outside the \text{} group).
_TEXT_ESCAPES_MATH = {
    # These are emitted as math-mode commands, not inside \text{}
    '\u2003': r'\quad',
    '\u2002': r'\;',
    '\u2004': r'\;',
    '\u2005': r'\;',
    '\u2009': r'\,',
    '\u200a': r'\,',
    '\u205f': r'\:',
    '\u00a0': r'\ ',
    '\u2195': r'\updownarrow',
    '\u21d1': r'\Uparrow',
    '\u21d3': r'\Downarrow',
    '\u21d5': r'\Updownarrow',
    '\u0332': r'\_',
    '\u2032': r"'",
    '\u2033': r"''",
    '\u23df': r'\underbrace{}',
    '\u23de': r'\overbrace{}',
    '\u200b': '',  # ZERO WIDTH SPACE — discard
    '\u212b': r'\text{\AA}',  # ANGSTROM SIGN
    '\u2329': r'\langle',  # CJK LEFT ANGLE BRACKET
    '\u232a': r'\rangle',  # CJK RIGHT ANGLE BRACKET
    # Typographic quotation marks — approximate as standard LaTeX punctuation
    '\u2018': r"'",
    '\u2019': r"'",  # LEFT/RIGHT SINGLE QUOTATION MARK
    '\u201a': r',',
    '\u201b': r"'",  # SINGLE LOW-9 / HIGH-REVERSED-9
    '\u201c': r'``',
    '\u201d': r"''",  # LEFT/RIGHT DOUBLE QUOTATION MARK
    '\u201e': r',,',
    '\u201f': r"''",  # DOUBLE LOW-9 / HIGH-REVERSED-9
    '\u00b4': r"'",  # ACUTE ACCENT → prime
}


# TeX specials: char → its escaped form inside \text{}.
_TEXT_SPECIALS = {
    '\\': r'\textbackslash{}',
    '{': r'\{',
    '}': r'\}',
    '_': r'\_',
    '^': r'\^{}',
    '#': r'\#',
    '$': r'\$',
    '%': r'\%',
    '&': r'\&',
    '~': r'\textasciitilde{}',
}


_TEXT_DASHES = {'\u2013': '--', '\u2014': '---'}


def _build_text(raw: str, *, prose: bool = False) -> str:
    r"""Convert a raw string into safe LaTeX for use inside a math expression.

    A char the tables map is written as its LaTeX, outside any text group.
    With ``prose`` (an mtext), a hyphen (ASCII or U+2010) with a letter on both
    sides stays in the text as ``-``, and an en or em dash stays there as
    ``--`` or ``---``.
    Everything else is enclosed in \text{…}: a TeX special of :data:`_TEXT_SPECIALS`
    escaped there, other ASCII as it is, and a non-ASCII char with no mapping as
    printed (:func:`kept_as_printed` names it), never dropped.
    """
    parts: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            parts.append(r'\text{' + ''.join(buf) + '}')
            buf.clear()

    for i, ch in enumerate(raw):
        if prose and ch in _TEXT_DASHES:
            buf.append(_TEXT_DASHES[ch])
        elif prose and ch in '-\u2010' and 0 < i < len(raw) - 1 and raw[i - 1].isalpha() and raw[i + 1].isalpha():
            buf.append('-')
        elif ch in _TEXT_SPECIALS:
            buf.append(_TEXT_SPECIALS[ch])
        elif ch in _TEXT_ESCAPES_MATH:
            flush()
            parts.append(_TEXT_ESCAPES_MATH[ch])
        elif ch in _LETTERS:
            flush()
            parts.append(_LETTERS[ch])
        elif ch in _MO:
            flush()
            parts.append(_MO[ch])
        else:
            buf.append(ch)

    flush()
    return _join(parts) if parts else r'\text{}'


def _mapped_char(ch: str) -> str | None:
    """The LaTeX the tables give one character, None when no table maps it."""
    for table in (_TEXT_ESCAPES_MATH, _LETTERS, _MO):
        if ch in table:
            return table[ch]
    return None


# The ASCII characters TeX math reads as syntax, as an mi or mn writes them.
_MATH_SPECIALS = {'#': r'\#', '$': r'\$', '%': r'\%', '&': r'\&', '_': r'\_', '{': r'\{', '}': r'\}'}


def _escape_math(text: str) -> str:
    """ASCII token ``text`` with each character of :data:`_MATH_SPECIALS` escaped."""
    return ''.join(_MATH_SPECIALS.get(ch, ch) for ch in text)


def _in_font(cmd: str, text: str) -> str:
    r"""ASCII ``text`` in a math font command, TeX specials escaped and each space explicit (math drops spaces)."""
    return cmd + '{' + _escape_math(text).replace(' ', r'\ ') + '}'


def _mapped_token(val: str, cmd: str | None) -> str | None:
    r"""The LaTeX of an mi's or mn's text when the tables map it whole, under the font command ``cmd``; else None.

    The tables map a letter or function name (``α``, ``sin``), and one non-ASCII
    character or a percent sign (``∇``, ``%``). Where that LaTeX is a command
    (``\alpha``, ``\sin``, ``\nabla``, ``\%``), a bold variant wraps it in
    ``\boldsymbol``, since ``\mathbf`` leaves a command unbolded; any other
    variant leaves it as it is, as it leaves a command that already sets a font
    or text (``\mathbb{R}``, ``\text{\AA}``). Where it is plain (a math italic
    letter's ``A``), a letter takes the variant's font command.
    """
    if val in _LETTERS:
        tex = _LETTERS[val]
    elif len(val) == 1 and (not val.isascii() or val == '%'):
        tex = _mapped_char(val)
        if tex is None:
            return None
    else:
        return None
    if tex.startswith('\\'):
        if cmd in _BOLD_SYMBOL_COMMANDS and not tex.startswith(_FONT_COMMAND_PREFIXES):
            return r'\boldsymbol{' + tex + '}'
        return tex
    if cmd and tex and val in _LETTERS:
        return _in_font(cmd, tex)
    return tex


def _operator_tex(val: str) -> str:
    """An operator's text as LaTeX: the tables' LaTeX for it whole, else itself, non-ASCII via :func:`_build_text`."""
    tex = _MO.get(val, _LETTERS.get(val, val))
    if not tex.isascii() and not tex.startswith('\\'):
        return _build_text(tex)
    return tex


def _mfenced_separators(elem: ET.Element, count: int) -> list[str]:
    """The separator characters an mfenced with ``count`` children writes between them, in order.

    The separators attribute is a sequence of chars (whitespace ignored); gap i
    takes sep[i], the last repeated once they run out.
    """
    seps = [c for c in elem.get('separators', ',') if not c.isspace()] or [',']
    return [seps[min(i, len(seps) - 1)] for i in range(count - 1)]


def _join_kids(kids: list) -> str:
    r"""Convert and join child elements, with one special case.

    When a FUNCTION APPLICATION operator (U+2061) follows a sibling whose
    LaTeX is plain undecorated ASCII text, promote that text to
    \operatorname{} so it renders upright with correct operator spacing.
    Known function names (already mapped to \ln etc.) are left alone.
    """
    parts: list[str] = []
    for child in kids:
        tex = _to_tex(child)
        if _mml_tag(child) == 'mo' and ''.join(child.itertext()).strip() == '\u2061' and parts:
            prev = parts[-1]
            # Only promote multi-char plain text — single chars are variables,
            # and anything starting with \ is already a proper command.
            if len(prev) > 1 and prev.isalpha() and not prev.startswith('\\'):
                parts[-1] = r'\operatorname{' + prev + '}'
                # \operatorname{...} already ends with }, no extra separator needed.
            elif prev.startswith('\\') and prev[-1].isalpha():
                # LaTeX command ending with a letter (e.g. \ln, \sin): append
                # {} so the next token doesn't merge into the command name.
                parts.append('{}')
        else:
            parts.append(tex)
    return _join(parts)


# ---------------------------------------------------------------------------
# Main converter
# ---------------------------------------------------------------------------


def _to_tex(elem: ET.Element) -> str:  # noqa: C901, PLR0911, PLR0912, PLR0915
    """Recursively convert a MathML element to a LaTeX string."""
    tag = _mml_tag(elem)
    kids = _children(elem)

    # ------------------------------------------------------------------ tokens
    if tag == 'mglyph':
        # Image glyph: use alt text as a text-mode approximation.
        alt = elem.get('alt', '')
        return _build_text(alt) if alt else ''

    if tag == 'mi':
        val = ''.join(elem.itertext()).strip()
        # If mi contains child elements (e.g. mglyph) with no text content,
        # delegate to child converters instead of returning empty string.
        if not val and kids:
            return _join(_to_tex(c) for c in kids)
        cmd = _MATHVARIANT.get(elem.get('mathvariant', ''))
        mapped = _mapped_token(val, cmd)
        if mapped is not None:
            return mapped
        if cmd and val:
            # Content with LaTeX special chars or non-ASCII → text mode.
            if any(c in val for c in '_^{}\\') or not val.isascii():
                return _build_text(val)
            return _in_font(cmd, val)
        if not val.isascii() or ' ' in val:
            # Plain mi with spaces (no mathvariant): wrap in \text{} so spaces render.
            return _build_text(val)
        return _escape_math(val)

    if tag == 'mn':
        val = ''.join(elem.itertext()).strip()
        if not val and kids:
            return _join(_to_tex(c) for c in kids)
        cmd = _MATHVARIANT.get(elem.get('mathvariant', ''))
        mapped = _mapped_token(val, cmd)
        if mapped is not None:
            return mapped
        if cmd and val:
            return _in_font(cmd, val)
        if not val.isascii():
            return _build_text(val)
        return _escape_math(val)

    if tag == 'mo':
        val = ''.join(elem.itertext()).strip()
        # Bracket characters are stretchy by default per the MathML operator
        # dictionary.  Emit \left/\right unless stretchy="false" explicitly
        # suppresses it.  | and ‖ are ambiguous (same char open and close) so
        # they fall through to the plain _MO lookup.
        if elem.get('stretchy', '') != 'false':
            if val in _MO_STRETCHY_OPEN:
                return r'\left' + _DELIMITERS[val]
            if val in _MO_STRETCHY_CLOSE:
                return r'\right' + _DELIMITERS[val]
        return _operator_tex(val)

    if tag == 'mtext':
        return _build_text(''.join(elem.itertext()), prose=True)

    if tag == 'mspace':
        if elem.get('linebreak') in ('newline', 'indentingnewline'):
            return r'\\'
        width = elem.get('width', '')
        if 'em' in width:
            try:
                w = float(width.replace('em', ''))
                if w <= 0.17:
                    return r'\,'
                if w <= 0.22:
                    return r'\:'
                if w <= 0.28:
                    return r'\;'
                return r'\quad' if w <= 1.0 else r'\qquad'
            except ValueError:
                pass
        return r'\,'

    if tag == 'ms':
        val = ''.join(elem.itertext())
        lq = elem.get('lquote', '"')
        rq = elem.get('rquote', '"')
        return _build_text(lq + val + rq)

    # --------------------------------------------------------------- grouping
    if tag in ('mrow', 'math', 'mstyle', 'merror', 'mpadded', 'mtd'):
        # Detect mo_open + mtable + mo_close subsequences and emit named
        # matrix environments (pmatrix, bmatrix, etc.) rather than
        # \left..\begin{array}..\end{array}..\right.
        non_ws = [c for c in kids if _mml_tag(c) is not None]
        if any(_mml_tag(c) == 'mtable' for c in non_ws):
            parts: list[str] = []
            i = 0
            while i < len(non_ws):
                c = non_ws[i]
                if (
                    i + 2 < len(non_ws)
                    and _mml_tag(c) == 'mo'
                    and _mml_tag(non_ws[i + 1]) == 'mtable'
                    and _mml_tag(non_ws[i + 2]) == 'mo'
                ):
                    open_ch = ''.join(c.itertext()).strip()
                    close_ch = ''.join(non_ws[i + 2].itertext()).strip()
                    env = _MATRIX_ENV.get((open_ch, close_ch))
                    if env is not None:
                        inner = _to_tex(non_ws[i + 1])
                        inner = _retarget_array(inner, env)
                        parts.append(inner)
                        i += 3
                        continue
                parts.append(_to_tex(c))
                i += 1
            if len(parts) != len(non_ws):
                # At least one substitution happened
                result = _join(p for p in parts)
                if tag == 'math' and not result:
                    return '{}'
                return result
        result = _join_kids(kids)
        # An empty top-level math element must still produce valid LaTeX;
        # $$ (two bare dollar signs) opens display math and never closes.
        if tag == 'math' and not result:
            return '{}'
        return result

    if tag == 'semantics':
        # First child is the Presentation MathML; the rest are annotations.
        # Skip <annotation> and <annotation-xml> children entirely.
        pres = [c for c in kids if _mml_tag(c) not in ('annotation', 'annotation-xml')]
        return _join(_to_tex(c) for c in pres) if pres else _join(_to_tex(c) for c in kids[:1])

    if tag == 'mphantom':
        return r'\phantom{' + _join(_to_tex(c) for c in kids) + '}'

    if tag == 'menclose':
        inner = _join(_to_tex(c) for c in kids)
        notation = elem.get('notation', 'longdiv')
        # A single element can have multiple space-separated notations; apply
        # them inside-out.
        applied = inner
        for note in reversed(notation.split()):
            if note in ('box', 'roundedbox'):
                applied = r'\boxed{' + applied + '}'
            elif note in ('top', 'overline'):
                applied = r'\overline{' + applied + '}'
            elif note in ('bottom', 'underline'):
                applied = r'\underline{' + applied + '}'
            elif note == 'radical':
                applied = r'\sqrt{' + applied + '}'
            elif note in ('updiagonalstrike', 'downdiagonalstrike', 'verticalstrike', 'horizontalstrike', 'longdiv'):
                applied = r'\cancel{' + applied + '}'  # needs cancel pkg
            elif note == 'actuarial':
                applied = r'\overline{' + applied + '}'
            elif note == 'circle' and not applied.startswith(r'\boxed{'):
                # No standard single-command encircle in LaTeX; \boxed is the
                # closest approximation that still draws a visible border.
                # Skip when "box" is also present to avoid double-boxing.
                applied = r'\boxed{' + applied + '}'
            # unknown notations: pass through unchanged
        return applied

    if tag == 'maction':
        # Static rendering: use the first (selected) child.
        return _to_tex(kids[0]) if kids else ''

    # --------------------------------------------------------- fractions/roots
    if tag == 'mfrac':
        if len(kids) != 2:
            return _join(_to_tex(c) for c in kids)
        num = _brace_arg(_to_tex(kids[0]))
        den = _brace_arg(_to_tex(kids[1]))
        # linethickness="0": stacked without a fraction bar or delimiters.
        # Use \genfrac with empty delimiters rather than \binom, which adds
        # parentheses.  If this mfrac is inside mfenced with ( ), those
        # delimiters come from the mfenced handler and produce the same result.
        if elem.get('linethickness') == '0':
            return r'\genfrac{}{}{0pt}{}' + num + den
        # bevelled="true" → slanted fraction  a/b
        if elem.get('bevelled') == 'true':
            return _to_tex(kids[0]) + '/' + _to_tex(kids[1])
        return r'\frac' + num + den

    if tag == 'msqrt':
        return r'\sqrt{' + _join(_to_tex(c) for c in kids) + '}'

    if tag == 'mroot':
        if len(kids) != 2:
            return r'\sqrt{' + _join(_to_tex(c) for c in kids) + '}'
        base = _to_tex(kids[0])
        index = _to_tex(kids[1])
        return r'\sqrt[' + index + ']{' + base + '}'

    # ---------------------------------------------------- scripts / limits
    if tag == 'msup':
        if len(kids) != 2:
            return _join(_to_tex(c) for c in kids)
        base = _script_base(_to_tex(kids[0]), '^')
        exp = _brace(_to_tex(kids[1]))
        return base + '^' + exp

    if tag == 'msub':
        if len(kids) != 2:
            return _join(_to_tex(c) for c in kids)
        base = _script_base(_to_tex(kids[0]), '_')
        sub = _brace(_to_tex(kids[1]))
        return base + '_' + sub

    if tag == 'msubsup':
        if len(kids) != 3:
            return _join(_to_tex(c) for c in kids)
        # msubsup adds both; wrap if either would collide.
        raw_base = _to_tex(kids[0])
        base = _script_base(_script_base(raw_base, '_'), '^')
        sub = _brace(_to_tex(kids[1]))
        sup = _brace(_to_tex(kids[2]))
        return base + '_' + sub + '^' + sup

    if tag == 'munder':
        if len(kids) != 2:
            return _join(_to_tex(c) for c in kids)
        base_tex = _to_tex(kids[0])
        under_unicode = ''.join(kids[1].itertext()).strip()
        under_tex = _to_tex(kids[1])
        mark = _UNDER_MARKS.get(under_unicode)
        if mark:
            return mark + '{' + base_tex + '}'
        if base_tex in _LIMIT_OPS:
            return base_tex + '_' + _brace(under_tex)
        xarrow = _XARROWS.get(base_tex)
        if xarrow:
            return xarrow + '[' + under_tex + ']{}'
        return r'\underset' + _brace_arg(under_tex) + _brace_arg(base_tex)

    if tag == 'mover':
        if len(kids) != 2:
            return _join(_to_tex(c) for c in kids)
        base_tex = _to_tex(kids[0])
        # Check the raw Unicode text first (before operator substitution),
        # then the converted form, so that e.g. → matches \vec via either path.
        over_unicode = ''.join(kids[1].itertext()).strip()
        over_tex = _to_tex(kids[1])
        acc = _ACCENTS.get(over_unicode) or _ACCENTS.get(over_tex)
        if acc:
            return acc + '{' + base_tex + '}'
        if base_tex in _LIMIT_OPS:
            return base_tex + '^' + _brace(over_tex)
        xarrow = _XARROWS.get(base_tex)
        if xarrow:
            return xarrow + '{' + over_tex + '}'
        return r'\overset' + _brace_arg(over_tex) + _brace_arg(base_tex)

    if tag == 'munderover':
        if len(kids) != 3:
            return _join(_to_tex(c) for c in kids)
        raw_base = _to_tex(kids[0])
        under_tex = _to_tex(kids[1])
        over_tex = _to_tex(kids[2])
        if raw_base in _LIMIT_OPS:
            base = _script_base(_script_base(raw_base, '_'), '^')
            return base + '_' + _brace(under_tex) + '^' + _brace(over_tex)
        xarrow = _XARROWS.get(raw_base)
        if xarrow:
            return xarrow + '[' + under_tex + ']{' + over_tex + '}'
        # Non-limit base: use \overset/\underset so over/under stack directly
        # above/below regardless of display mode.
        return (
            r'\overset' + _brace_arg(over_tex) + _brace_arg(r'\underset' + _brace_arg(under_tex) + _brace_arg(raw_base))
        )

    if tag == 'mmultiscripts':
        # Structure: base (sub sup)* <mprescripts/> (presub presup)*
        # Prescripts are rendered as {}_{sub}^{sup} placed before the base —
        # the empty-group idiom works in pdflatex, MathJax, and KaTeX without
        # any extra packages.
        if not kids:
            return ''
        base = _to_tex(kids[0])
        post: list[str] = []  # post-scripts  (attach to base on the right)
        pre: list[str] = []  # pre-scripts   (attach to {} on the left)
        prescripts = False
        i = 1
        while i < len(kids):
            if _mml_tag(kids[i]) == 'mprescripts':
                prescripts = True
                i += 1
                continue
            sub_tex = _to_tex(kids[i])
            sup_tex = _to_tex(kids[i + 1]) if i + 1 < len(kids) else ''
            none_sub = not sub_tex or sub_tex == 'none'
            none_sup = not sup_tex or sup_tex == 'none'
            if not prescripts:
                # Each additional (sub, sup) pair must go on a fresh {} atom;
                # multiple _/^ on the same atom give "Double subscript" errors.
                has_script = not none_sub or not none_sup
                if has_script and post:
                    post.append('{}')
                if not none_sub:
                    post.append('_' + _brace(sub_tex))
                if not none_sup:
                    post.append('^' + _brace(sup_tex))
            else:
                # Build {}_{sub}^{sup} prefix, omitting absent scripts.
                pre_part = '{}'
                if not none_sub:
                    pre_part += '_' + _brace(sub_tex)
                if not none_sup:
                    pre_part += '^' + _brace(sup_tex)
                pre.append(pre_part)
            i += 2
        return ''.join(pre) + base + ''.join(post)

    # --------------------------------------------------------- fenced / table
    if tag == 'mfenced':
        open_ch = elem.get('open', '(')
        close_ch = elem.get('close', ')')

        # When the single child is an mtable (possibly wrapped in mrow), use a
        # named amsmath matrix environment instead of \left..\right.
        non_whitespace_kids = [c for c in kids if _mml_tag(c) is not None]
        _sole = non_whitespace_kids[0] if len(non_whitespace_kids) == 1 else None
        # Unwrap a single-child mrow
        if _sole is not None and _mml_tag(_sole) == 'mrow':
            _mrow_kids = [c for c in _sole if _mml_tag(c) is not None]
            if len(_mrow_kids) == 1:
                _sole = _mrow_kids[0]
        if _sole is not None and _mml_tag(_sole) == 'mtable':
            env = _MATRIX_ENV.get((open_ch, close_ch))
            if env is not None:
                inner = _to_tex(_sole)
                # Strip the \begin{array}{...} wrapper; replace with named env.
                inner = _re.sub(
                    r'\\begin\{array\}\{[^}]*\}(.*?)\\end\{array\}',
                    lambda m: r'\begin{' + env + r'}' + m.group(1) + r'\end{' + env + r'}',
                    inner,
                    flags=_re.DOTALL,
                )
                if r'\begin{' + env + r'}' in inner:
                    return inner

        if open_ch in _DELIMITERS or close_ch in _DELIMITERS:
            # \left and \right take only a TeX delimiter, and must be paired: a side
            # empty or with no TeX delimiter is the null delimiter, its character outside.
            left = r'\left' + _DELIMITERS[open_ch] if open_ch in _DELIMITERS else _operator_tex(open_ch) + r'\left.'
            right = (
                r'\right' + _DELIMITERS[close_ch] if close_ch in _DELIMITERS else r'\right.' + _operator_tex(close_ch)
            )
        else:
            left, right = _operator_tex(open_ch), _operator_tex(close_ch)
        separators = _mfenced_separators(elem, len(kids))
        parts = [left]
        for i, child in enumerate(kids):
            if i > 0:
                parts.append(_operator_tex(separators[i - 1]) + ' ')
            parts.append(_to_tex(child))
        parts.append(right)
        return _join(parts)

    if tag == 'mlabeledtr':
        # First child is the equation label (displayed outside the table);
        # remaining children are the data cells — treat them like mtr cells.
        data_cells = [c for c in kids if _mml_tag(c) == 'mtd'][1:]
        return ' & '.join(_to_tex(td) for td in data_cells)

    if tag == 'mtable':
        rows = []
        for tr in kids:
            tr_tag = _mml_tag(tr)
            if tr_tag == 'mtr':
                cells = [_to_tex(td) for td in tr if _mml_tag(td) == 'mtd']
                rows.append(cells)
            elif tr_tag == 'mlabeledtr':
                rows.append(_to_tex(tr).split(' & '))

        ncols = max((len(r) for r in rows), default=1)
        # Pad each row to ncols so \begin{array} columns stay aligned
        padded = [' & '.join(r + [''] * (ncols - len(r))) for r in rows]

        # Build column spec from columnalign attribute (space-separated words).
        # Map "left"/"right"/"center" to "l"/"r"/"c"; default is "c".
        align_map = {'left': 'l', 'right': 'r', 'center': 'c'}
        calign = elem.get('columnalign', '')
        align_words = calign.split() if calign else []
        col_spec = (
            ''.join(align_map.get(align_words[i] if i < len(align_words) else '', 'c') for i in range(ncols))
            or 'c' * ncols
        )

        body = ' \\\\\n'.join(padded)
        return r'\begin{array}{' + col_spec + '}\n' + body + '\n' + r'\end{array}'

    # ---------------------------------------------------------------- fallback
    # Unknown element (e.g. Content MathML): concatenate all descendant text,
    # collapsing whitespace so blank lines don't break out of $…$ math mode.
    return _re.sub(r'\s+', ' ', ''.join(elem.itertext())).strip()


def mml_to_tex(elem: ET.Element) -> str:
    r"""Convert a MathML element to a LaTeX string in which every ``\left`` has its ``\right``.

    A fence character with a TeX delimiter is written sized; one with none is
    written unsized, as its operator. A sized fence with no partner in its
    brace group or alignment cell is paired with the null delimiter: ``\right.``
    at the end of that group or cell, ``\left.`` at its start. An mfenced
    pairs its own sides, a null delimiter standing for an empty side or a side
    with no TeX delimiter.
    """
    return _pair_fences(_to_tex(elem))


_TEX_TOKEN = _re.compile(r'\\(?:[A-Za-z]+|.)|[{}&]|[^\\{}&]+', _re.DOTALL)


def _pair_fences(tex: str) -> str:
    r"""``tex`` with each unpaired ``\left`` or ``\right`` paired with a null delimiter in its group or cell.

    A brace group and a ``\begin``…``\end`` environment nest; ``&`` and ``\\``
    end a cell. A ``}`` with no group open is kept as an ordinary token.
    """
    # Each open group: its finished cells' text, and the tokens of its current cell.
    finished: list[list[str]] = [[]]
    cells: list[list[str]] = [[]]

    def close_cell() -> str:
        depth = unmatched = 0
        for part in cells[-1]:
            if part == r'\left':
                depth += 1
            elif part == r'\right':
                if depth:
                    depth -= 1
                else:
                    unmatched += 1
        text = r'\left.' * unmatched + ''.join(cells[-1]) + r'\right.' * depth
        cells[-1] = []
        return text

    def close_group() -> str:
        text = ''.join(finished.pop()) + close_cell()
        cells.pop()
        return text

    for part in _TEX_TOKEN.findall(tex):
        if part in ('{', r'\begin'):
            cells[-1].append(part)
            finished.append([])
            cells.append([])
        elif part in ('}', r'\end') and len(cells) > 1:
            body = close_group()
            cells[-1][-1] += body + part
        elif part in ('&', r'\\'):
            finished[-1].append(close_cell() + part)
        else:
            cells[-1].append(part)
    while len(cells) > 1:
        body = close_group()
        cells[-1][-1] += body
    return ''.join(finished[0]) + close_cell()


def render_mathml(elem: ET.Element, display: bool = False) -> str:
    """Convert a MathML root element to a Markdown-embeddable LaTeX string."""
    return _delimit(mml_to_tex(elem).strip(), display)


def _delimit(latex: str, display: bool) -> str:
    """``latex`` between Markdown math delimiters; empty for empty LaTeX."""
    if not latex:
        return ''
    return '$$\n' + latex + '\n$$' if display else '$' + latex + '$'


# ---------------------------------------------------------------------------
# Characters kept as printed, and the token check
# ---------------------------------------------------------------------------


class TokenChar(NamedTuple):
    """One character of a MathML token element (mi, mn, mo, mtext, ms), or of an attribute written into the LaTeX.

    ``path`` locates the token from the ``<math>`` root: each step is an
    element's local name and its 1-based position among its parent's element
    children, so ``math/mover[1]/mo[2]`` is the over-script of the first child.
    A character an attribute carries ends its element's path with ``@`` and
    the attribute's name: ``math/mfenced[1]@open``.
    """

    char: str
    path: str


# Elements mml_to_tex renders through their children; any other non-token
# element falls through to its raw text.
_CONTAINER_TAGS = frozenset({
    'math', 'mrow', 'mstyle', 'merror', 'mpadded', 'mtd', 'mtr', 'semantics', 'mphantom', 'menclose',
    'maction', 'mfrac', 'msqrt', 'mroot', 'msup', 'msub', 'msubsup', 'munder', 'mover', 'munderover',
    'mmultiscripts', 'mfenced', 'mlabeledtr', 'mtable',
})  # fmt: skip
_SILENT_TAGS = frozenset({'mglyph', 'mspace', 'mprescripts', 'none'})


def _rendered_children(elem: ET.Element, tag: str) -> list[tuple[int, ET.Element]]:
    """The 1-based positions and children of ``elem`` that mml_to_tex renders."""
    kids = list(enumerate(elem, 1))
    if tag == 'semantics':
        pres = [(i, c) for i, c in kids if _mml_tag(c) not in ('annotation', 'annotation-xml')]
        return pres or kids[:1]
    if tag == 'maction':
        return kids[:1]
    if tag == 'mlabeledtr':
        return [(i, c) for i, c in kids if _mml_tag(c) == 'mtd'][1:]
    if tag == 'mtable':
        return [(i, c) for i, c in kids if _mml_tag(c) in ('mtr', 'mlabeledtr')]
    if tag == 'mtr':
        return [(i, c) for i, c in kids if _mml_tag(c) == 'mtd']
    return kids


def _is_mark(elem: ET.Element, tag: str) -> bool:
    """Whether an mover/munder's script is drawn as an accent or brace command over its base."""
    kids = list(elem)
    if len(kids) != 2:
        return False
    script = ''.join(kids[1].itertext()).strip()
    if tag == 'munder':
        return script in _UNDER_MARKS
    return script in _ACCENTS or _to_tex(kids[1]) in _ACCENTS


def _token_runs(elem: ET.Element, path: str, mark: bool = False) -> Iterator[tuple[str, str, str]]:
    """Yield ``(path, text, how)`` for each run of token text mml_to_tex renders, in document order.

    ``how`` is ``'token'`` for a token element's text (looked up in the
    tables), ``'mark'`` for a script drawn as an accent command, and ``'raw'``
    for the text of an element mml_to_tex writes out unconverted. The
    characters an attribute carries into the LaTeX (an mfenced's fences and
    separators, an ms's quotes) are runs of their own, at the element's path
    with ``@`` and the attribute's name.
    """
    tag = _mml_tag(elem)
    if tag == 'ms':
        how = 'mark' if mark else 'token'
        for suffix, text in (
            ('@lquote', elem.get('lquote', '"')),
            ('', ''.join(elem.itertext())),
            ('@rquote', elem.get('rquote', '"')),
        ):
            if text:
                yield path + suffix, text, how
        return
    if tag == 'mfenced':
        yield from _mfenced_runs(elem, path, mark)
        return
    if tag in ('mi', 'mn', 'mo', 'mtext'):
        text = ''.join(elem.itertext())
        if tag in ('mi', 'mn', 'mo'):
            text = text.strip()
        if text:
            yield path, text, 'mark' if mark else 'token'
            return
    elif tag in _SILENT_TAGS:
        return
    elif tag not in _CONTAINER_TAGS:
        yield path, ''.join(elem.itertext()), 'raw'
        return
    script_is_mark = tag in ('mover', 'munder') and _is_mark(elem, tag)
    for i, child in _rendered_children(elem, tag):
        child_path = f'{path}/{_mml_tag(child)}[{i}]'
        yield from _token_runs(child, child_path, mark or (script_is_mark and i == 2))


def _mfenced_runs(elem: ET.Element, path: str, mark: bool) -> Iterator[tuple[str, str, str]]:
    """:func:`_token_runs` of an mfenced: its open fence, each child with the separator before it, its close fence."""
    how = 'mark' if mark else 'token'
    if open_ch := elem.get('open', '('):
        yield f'{path}@open', open_ch, how
    kids = list(elem)
    separators = _mfenced_separators(elem, len(kids))
    for i, child in enumerate(kids, 1):
        if i > 1:
            yield f'{path}@separators', separators[i - 2], how
        yield from _token_runs(child, f'{path}/{_mml_tag(child)}[{i}]', mark)
    if close_ch := elem.get('close', ')'):
        yield f'{path}@close', close_ch, how


def _is_mapped(ch: str) -> bool:
    return ch in _TEXT_ESCAPES_MATH or ch in _LETTERS or ch in _MO


def kept_as_printed(math: ET.Element) -> list[TokenChar]:
    r"""List the characters mml_to_tex writes as printed because no table maps them.

    Each is a non-ASCII character of a token element that the converter's
    tables have no LaTeX for; mml_to_tex writes it into the LaTeX as itself
    (inside ``\text{}`` in math), in document order. An empty list means every
    non-ASCII character was mapped. The result depends only on ``math`` and the
    tables, so a caller can store it beside the formula and recompute it.
    """
    kept: list[TokenChar] = []
    for path, text, how in _token_runs(math, _mml_tag(math)):
        if how == 'mark' or (how == 'token' and (text in _MO or text in _LETTERS)):
            continue
        kept.extend(TokenChar(ch, path) for ch in text if ord(ch) > 127 and (how == 'raw' or not _is_mapped(ch)))
    return kept


# Commands that wrap or size a symbol without being one.
_WRAPPER_COMMANDS = frozenset({r'\text', r'\operatorname', r'\left', r'\right'}) | {
    cmd for cmd in _MATHVARIANT.values() if cmd
}
_MATRIX_FENCES = {env: fences for fences, env in _MATRIX_ENV.items()}
_LATEX_TOKEN = _re.compile(
    r'\\begin\{array\}\{[^}]*\}|\\(begin|end)\{(\w+)\}|\\genfrac\{\}\{\}\{[^}]*\}\{\}|\\[A-Za-z]+|\\.|\s|[{}]|.',
    _re.DOTALL,
)


def _symbols(latex: str) -> list[str]:
    r"""The symbol tokens of a LaTeX string: commands, escapes and characters, without grouping or wrappers.

    A matrix environment's ``\begin`` and ``\end`` stand for its fences.
    """
    symbols: list[str] = []
    for m in _LATEX_TOKEN.finditer(latex):
        piece = m.group(0)
        if m.group(1):
            fences = _MATRIX_FENCES.get(m.group(2))
            if fences:
                fence = fences[0] if m.group(1) == 'begin' else fences[1]
                symbols.extend(_symbols(_MO.get(fence, fence)))
        elif (
            piece.isspace()
            or piece in ('{', '}')
            or piece in _WRAPPER_COMMANDS
            or piece.startswith((r'\begin', r'\genfrac'))
        ):
            continue
        else:
            symbols.append(piece)
    return symbols


def _renderings(ch: str) -> list[collections.Counter[str]]:
    """The symbol counts each accepted form of ``ch`` takes: its table LaTeX, then ``ch`` as printed."""
    forms = [
        table[ch]
        for table in (_MO, _LETTERS, _TEXT_ESCAPES_MATH, _ACCENTS, _UNDER_MARKS, _TEXT_SPECIALS, _DELIMITERS)
        if ch in table
    ]
    forms.extend(_XARROWS[form] for form in list(forms) if form in _XARROWS)
    forms.append(ch)
    out: list[collections.Counter[str]] = []
    for form in forms:
        symbols = _symbols(form)
        # A form with no symbols accounts for ch only when a table maps ch to nothing (U+2061).
        if (symbols or form == '') and collections.Counter(symbols) not in out:
            out.append(collections.Counter(symbols))
    return out


@dataclasses.dataclass(frozen=True)
class FormulaStatus:
    """One formula a document's Markdown writes, and whether its LaTeX holds a character kept as printed.

    ``index`` is the formula's 0-based position among the formulas the
    Markdown writes, in the order it writes them; ``id`` its formula's id
    attribute in the XML (None when it has none); ``source`` what its LaTeX is
    written from: MathML, the author's ``<tex-math>``, or a formula element's
    bare text; and ``latex`` that LaTeX without ``$``, as the formula writer
    wrote it, before a table cell, block quote or list item it stands in
    rewrites it (:func:`record_formulas`). ``kept_as_printed`` is
    :func:`kept_as_printed` of its MathML; empty for author TeX; for bare
    text, each non-ASCII character, at the formula element's name.
    """

    index: int
    id: str | None
    source: Literal['mathml', 'tex-math', 'text']
    latex: str
    kept_as_printed: tuple[TokenChar, ...]

    @property
    def status(self) -> Literal['ok', 'failed']:
        """``'failed'`` when the LaTeX holds a character kept as printed; else ``'ok'``.

        The converter has no LaTeX mapping for a kept character, so it cannot
        say a formula holding one compiles.
        """
        return 'failed' if self.kept_as_printed else 'ok'

    @property
    def reason(self) -> str | None:
        """Why the status is failed, naming each kept character and its place; None when it is ok."""
        if not self.kept_as_printed:
            return None
        chars = ', '.join(f'U+{ord(tc.char):04X} {tc.char} at {tc.path}' for tc in self.kept_as_printed)
        return f'holds a character with no LaTeX mapping, kept as printed, so it cannot be said to compile: {chars}'


class _Written(NamedTuple):
    """A formula written while :func:`record_formulas` runs: its Markdown and its status's fields but the index."""

    md: str
    id: str | None
    source: Literal['mathml', 'tex-math', 'text']
    latex: str
    kept_as_printed: tuple[TokenChar, ...]


# The formulas written while :func:`record_formulas` runs; None outside one.
_RECORDING: contextvars.ContextVar[list[_Written] | None] = contextvars.ContextVar(
    'litdown_formula_recording', default=None
)


def write_formula(
    md: str,
    formula_id: str | None,
    source: Literal['mathml', 'tex-math', 'text'],
    latex: str,
    kept: tuple[TokenChar, ...],
) -> str:
    """Return ``md``, the Markdown that writes a formula, recording the formula while :func:`record_formulas` runs.

    Each renderer writes every formula through this (or :func:`write_mathml`).
    ``md`` is returned unchanged whether or not a recording runs. ``latex`` is
    the LaTeX ``md`` writes, as written: an inline formula's whitespace is
    collapsed before it is passed. The other arguments are the
    :class:`FormulaStatus` fields but the index; a formula with empty
    ``latex`` is not recorded.

    Raises:
        ValueError: If ``md`` does not hold ``latex``.
    """
    if latex not in md:
        raise ValueError(f'formula Markdown {md!r} does not hold its LaTeX {latex!r}')
    recording = _RECORDING.get()
    if recording is not None and latex:
        recording.append(_Written(md, formula_id, source, latex, kept))
    return md


def write_mathml(math: ET.Element, formula_id: str | None, display: bool) -> str:
    """:func:`render_mathml` of ``math`` through :func:`write_formula`, an inline formula's whitespace collapsed."""
    latex = mml_to_tex(math).strip()
    if not display:
        latex = common.norm_ws(latex)
    return write_formula(_delimit(latex, display), formula_id, 'mathml', latex, tuple(kept_as_printed(math)))


def record_formulas(render: Callable[[], str]) -> tuple[str, list[FormulaStatus]]:
    r"""Run ``render``; return the Markdown it writes and the status of each formula in that Markdown, in order.

    While ``render`` runs, each formula written through :func:`write_formula`
    is recorded, in the order it is written; nothing is added to the Markdown.
    Afterwards the formulas of the Markdown are found by the delimiter rule of
    :func:`common.formula_spans`, and the records are paired with them: the
    longest pairing that keeps both orders and pairs a record only with a
    formula whose text equals the record's LaTeX under a normal form. The
    normal form undoes what a step after the formula writer does to a formula:
    it removes each line break (a newline, or the ``<br>`` a
    table cell joins lines with) together with the spaces, tabs and ``>``
    after it (a block quote's ``> ``, a list item's indentation); it reads
    every spelling of a vertical bar (``|``, ``\|``, ``\vert``, ``\Vert``) as
    one, since a table cell spells a bar without a ``|``
    (:func:`common.md_escape_cell`); and it removes ASCII whitespace, which a
    table cell collapses. It is taken of both sides, so a record and a formula
    that differ only in these are alike. Each paired record gives a status,
    whose ``latex`` is the LaTeX as the formula writer wrote it, before any
    later step.

    A record left unpaired was rendered and not written, which the walk
    accepts only when a paired record has the same normal form: a table
    header row merged into the one above, a reference-list title equal to its
    section's title. Of two records alike under the normal form, the earlier
    is paired, and the status carries its id. A formula of the Markdown
    unlike every record (a price in the prose, ``$5 and US$``) was not
    written as a formula and has no status.

    Raises:
        ValueError: If a formula of the Markdown is left without a status
            though it is like a record (written more often than rendered, or
            out of rendering order), or a record is left unpaired with no
            paired record like it (a formula rewritten past the normal form,
            or one the delimiter rule does not find).
    """
    recording: list[_Written] = []
    token = _RECORDING.set(recording)
    try:
        md = render()
    finally:
        _RECORDING.reset(token)
    spans = list(common.formula_spans(md))
    span_forms = [_normal_form(span.latex(md)) for span in spans]
    record_forms = [_normal_form(written.latex) for written in recording]
    pairs = _pair_in_order(record_forms, span_forms)
    paired_forms = {record_forms[r] for r in pairs}
    for r, written in enumerate(recording):
        if r not in pairs and record_forms[r] not in paired_forms:
            raise ValueError(
                f'formula {written.md!r} is rendered and not found in the Markdown, and no formula like it is: '
                'a later step rewrites it past the normal form, or the delimiter rule does not find it'
            )
    record_form_set = set(record_forms)
    paired_spans = set(pairs.values())
    for s, span in enumerate(spans):
        if s not in paired_spans and span_forms[s] in record_form_set:
            raise ValueError(
                f'formula {md[span.start : span.end]!r} at offset {span.start} of the Markdown has no status: the '
                'Markdown writes it more often than it was rendered, or out of the order it was rendered in'
            )
    statuses = [
        FormulaStatus(i, written.id, written.source, written.latex, written.kept_as_printed)
        for i, written in enumerate(written for r, written in enumerate(recording) if r in pairs)
    ]
    return md, statuses


def _pair_in_order(left: list[str], right: list[str]) -> dict[int, int]:
    """A longest pairing of equal items of ``left`` and ``right`` that keeps both orders, as left index → right index.

    Of two pairings alike in length, the one pairing an earlier ``left`` item
    with an earlier ``right`` item is taken.
    """
    pairs: dict[int, int] = {}
    head = 0
    while head < min(len(left), len(right)) and left[head] == right[head]:
        pairs[head] = head
        head += 1
    a, b = left[head:], right[head:]
    # longest[i][j] is the length of a longest pairing of a[i:] and b[j:].
    longest = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            if a[i] == b[j]:
                longest[i][j] = longest[i + 1][j + 1] + 1
            else:
                longest[i][j] = max(longest[i + 1][j], longest[i][j + 1])
    i = j = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j] and longest[i][j] == longest[i + 1][j + 1] + 1:
            pairs[head + i] = head + j
            i, j = i + 1, j + 1
        elif longest[i + 1][j] >= longest[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


# A line break, as a step joins or splits lines, and the block-quote markers and indentation that open the next line.
_LINE_BREAK_AND_PREFIX = _re.compile(r'(?:<br>|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029])[ \t>]*')
_BAR_SPELLING = _re.compile(r'(\\[vV]ert(?![A-Za-z])|\\\||\|)|\\.', _re.DOTALL)
_ASCII_WS_RUN = _re.compile(r'[ \t\n\r\f\v]+')


def _normal_form(latex: str) -> str:
    """``latex`` under the normal form :func:`record_formulas` pairs records and formulas by."""
    joined = _LINE_BREAK_AND_PREFIX.sub(' ', latex)
    bars = _BAR_SPELLING.sub(lambda m: '|' if m.group(1) else m.group(0), joined)
    return _ASCII_WS_RUN.sub('', bars)


def unaccounted_tokens(math: ET.Element, latex: str) -> list[TokenChar]:
    r"""Check that ``latex`` accounts for every token character of ``math``.

    Each non-whitespace character of a rendered mi, mn, mo, mtext or ms is
    accounted for by one symbol of ``latex`` (the bare LaTeX, no ``$``): the
    LaTeX the converter's tables give it, or the character as printed. A
    token the tables map whole (``sin`` → ``\sin``) may be accounted for
    whole. Symbols are matched as a multiset, each used once, characters with
    fewer accepted forms first; position, order and font are not checked.
    No model, no network: the result depends only on the two inputs and the
    tables.

    Args:
        math: The MathML ``<math>`` element (or any subtree of one).
        latex: The candidate LaTeX for it.

    Returns:
        The characters no symbol accounts for, in document order; empty when
        every one is accounted for.
    """
    units: list[tuple[list[TokenChar], list[collections.Counter[str]]]] = []
    for path, text, _ in _token_runs(math, _mml_tag(math)):
        if len(text) > 1 and text in _LETTERS:
            whole = collections.Counter(_symbols(_LETTERS[text]))
            units.append(([TokenChar(ch, path) for ch in text], [whole, collections.Counter(text)]))
            continue
        units.extend(([TokenChar(ch, path)], _renderings(ch)) for ch in text if not ch.isspace())
    available = collections.Counter(_symbols(latex))
    missing: set[int] = set()
    for i in sorted(range(len(units)), key=lambda i: len(units[i][1])):
        form = next((f for f in units[i][1] if f <= available), None)
        if form is None:
            missing.add(i)
        else:
            available -= form
    return [tc for i, (chars, _) in enumerate(units) if i in missing for tc in chars]
