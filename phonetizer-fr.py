import sqlite3
from typing import List, Tuple, Dict, Optional, Callable, Set
import os
import click

# -----------------------------
# Globals / inventories
# -----------------------------

_ponct = set(",.;:-_()?!,–★⁂—¶")

# Map from (lexicon) SAMPA-ish symbols to your internal 1-char-ish alphabet.
_sampa_dict: Dict[str, str] = {
    "p": "p",
    "b": "b",
    "t": "t",
    "d": "d",
    "k": "k",
    "g": "g",
    "f": "f",
    "v": "v",
    "s": "s",
    "z": "z",
    "S": "S",  # /ʃ/
    "Z": "Z",  # /ʒ/
    "m": "m",
    "n": "n",
    "N": "N",  # /ŋ/
    "j": "j",  # /j/
    "J": "J",  # /ɲ/
    "l": "l",
    "R": "R",  # /ʁ/
    "w": "w",
    "H": "H",  # /ɥ/
    "i": "i",
    "e": "e",  # /e/
    "E": "E",  # /ɛ/
    "a": "a",
    "A": "A",  # /ɑ/
    "o": "o",
    "O": "O",  # /ɔ/
    "u": "u",  # /u/
    "y": "y",  # /y/
    "2": "2",  # /ø/
    "9": "9",  # /œ/
    "@": "@",  # /ə/
    "e~": "ẽ",  # /ɛ̃/
    "a~": "ã",  # /ɑ̃/
    "o~": "õ",  # /ɔ̃/
    "9~": "ũ",  # /œ̃/
    "E/": "Ë",
    "A/": "Ä",
    "&/": "&",
    "O/": "Ö",
    "U/": "Ü",
}

_TAG = {
    "VER": "verb",
    "DET": "determiner",
    "NOM": "commonNoun",
    "ADV": "adverb",
    "PRO": "pronoun",
    "PRE": "preposition",
    "CON": "conjunction",
    "ADJ": "adjective",
    "INJ": "interjection",
    "PON": "punctuation",
}

def translate_POS(tag: str) -> str:
    res = _TAG.get(tag[0:3], "???")
    if res == "???":
        print("TAG NOT FOUND:", tag)
    return res

# -----------------------------
# IO helpers
# -----------------------------

def read_tokens(filename: str) -> List[Tuple[str, str]]:
    """
    Read a PIE-tokenizer-like file (header + whitespace columns),
    return list of (token_lower, coarse_pos).
    """
    result: List[Tuple[str, str]] = []
    with open(filename) as f:
        next(f)  # skip header
        for line in f:
            elts = line.split()
            if not elts:
                continue
            token_raw = elts[0]
            token = token_raw.lower().replace("`", "'").replace("’", "'")
            pos = translate_POS(elts[2]) if len(elts) >= 3 else "???"
            if pos != "punctuation" and token_raw in _ponct:
                pos = "punctuation"
            result.append((token, pos))
    return result

def read_dict(filename: str) -> Dict[str, str]:
    """
    Read a custom dictionary:
      token  phon
    If phon is '-' => ignore token.
    Ignores empty lines and lines starting with '#'.
    """
    result: Dict[str, str] = {}
    with open(filename) as f:
        for row in f:
            row = row.strip()
            if not row or row.startswith("#"):
                continue
            elts = row.split()
            if len(elts) < 2:
                # Silently ignore malformed lines
                continue
            token, phon = elts[0], elts[1]
            result[token] = "" if phon == "-" else phon
    return result

def load_wordlist(path: str) -> Set[str]:
    """
    Load one word per line (UTF-8), ignoring empty lines and comments.
    Returned words are lowercased, and apostrophes normalized to ASCII "'".
    """
    words: Set[str] = set()
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            w = line.lower().replace("’", "'").replace("`", "'")
            words.add(w)
    return words

# -----------------------------
# Lexicon phon cleaning
# -----------------------------

def clean_phon(phon: str) -> str:
    """
    Convert a lexicon phon string made of space-separated SAMPA symbols
    into your internal representation via _sampa_dict.
    """
    elts = phon.split()
    result = ""
    for elt in elts:
        if elt in _sampa_dict:
            result += _sampa_dict[elt]
        else:
            raise ValueError(f"Unknown SAMPA symbol: {elt}")
    return result

# -----------------------------
# G2P backoff
# -----------------------------

# Minimal IPA -> internal mapping for French (common phones).
# We deliberately ignore stress/length marks and keep a conservative scope.
_IPA_SINGLE = {
    "p": "p", "b": "b", "t": "t", "d": "d", "k": "k", "g": "g",
    "f": "f", "v": "v", "s": "s", "z": "z",
    "ʃ": "S", "ʒ": "Z",
    "m": "m", "n": "n", "ŋ": "N",
    "l": "l",
    "ʁ": "R",
    "j": "j", "w": "w", "ɥ": "H",
    "i": "i", "e": "e", "ɛ": "E",
    "a": "a", "ɑ": "A",
    "o": "o", "ɔ": "O",
    "u": "u", "y": "y",
    "ø": "2", "œ": "9",
    "ə": "@",
    # ignore these (will be stripped): length, stress, syllable markers, etc.
    "ː": "", "ˈ": "", "ˌ": "", ".": "", "‿": "", " ": "",
}

# Nasalization is often encoded as a combining tilde U+0303 after the vowel.
_COMBINING_TILDE = "\u0303"
_NASAL_MAP = {
    ("ɛ", _COMBINING_TILDE): "ẽ",
    ("ɑ", _COMBINING_TILDE): "ã",
    ("ɔ", _COMBINING_TILDE): "õ",
    ("œ", _COMBINING_TILDE): "ũ",
}

def ipa_to_internal(ipa: str) -> Optional[str]:
    """
    Convert an IPA string (possibly space-separated phones) to your internal string.
    Returns None if an unknown symbol appears (conservative failure).
    """
    ipa = ipa.strip()
    if not ipa:
        return None

    # If phonemizer gives space-separated phones, use that.
    if " " in ipa:
        tokens = [t for t in ipa.split() if t]
        out = ""
        for t in tokens:
            converted = ipa_to_internal(t)
            if converted is None:
                return None
            out += converted
        return out

    out = ""
    i = 0
    while i < len(ipa):
        ch = ipa[i]

        # Handle nasal vowels encoded as V + combining tilde.
        if i + 1 < len(ipa) and ipa[i + 1] == _COMBINING_TILDE:
            key = (ch, _COMBINING_TILDE)
            if key in _NASAL_MAP:
                out += _NASAL_MAP[key]
                i += 2
                continue
            return None

        if ch in _IPA_SINGLE:
            out += _IPA_SINGLE[ch]
            i += 1
            continue

        # Sometimes nasal vowels are provided as precomposed letters (rare),
        # or with other diacritics; we stay conservative.
        return None

    return out

def _init_g2p_backend(backend: str = "espeak",
                      language: str = "fr-fr") -> Optional[Callable[[str], Optional[str]]]:
    """
    Return a callable g2p(word)->Optional[str] producing *internal* phon strings,
    or None if phonemizer is unavailable.

    This is now aligned with your pipeline: it maps IPA -> your internal inventory.
    """
    try:
        from phonemizer import phonemize  # type: ignore
    except Exception:
        return None

    # Try to import Separator for reliable phone separation.
    Separator = None
    try:
        from phonemizer.separator import Separator as _Separator  # type: ignore
        Separator = _Separator
    except Exception:
        Separator = None

    def g2p(word: str) -> Optional[str]:
        try:
            if Separator is not None:
                sep = Separator(phone=" ", word=" ", syllable="")
                out = phonemize(
                    word,
                    language=language,
                    backend=backend,
                    strip=True,
                    preserve_punctuation=False,
                    with_stress=False,
                    njobs=1,
                    separator=sep,
                )
            else:
                # Fallback: no guaranteed phone separation; still try.
                out = phonemize(
                    word,
                    language=language,
                    backend=backend,
                    strip=True,
                    preserve_punctuation=False,
                    with_stress=False,
                    njobs=1,
                )
        except Exception:
            return None

        if not out:
            return None
        if isinstance(out, list):
            out = out[0] if out else ""
        ipa = str(out).strip()
        if not ipa:
            return None

        # Convert IPA -> internal; if unknown symbols appear, fail.
        return ipa_to_internal(ipa)

    return g2p

# -----------------------------
# DB queries / selection
# -----------------------------

REQUEST = """
select l.content, i.content, category, i.phonetic1, i.phonetic2
from lemma l
join inflection i on l.lemmaID = i.lemmaID
where i.content = ?;
"""

def find_best_phonetic(rows: List[Tuple[str, str, str, str, str]],
                       pos: Optional[str]) -> Optional[str]:
    if len(rows) == 0:
        return None

    if len(rows) == 1 and rows[0][3] is not None and len(rows[0][3]) > 0:
        return rows[0][3]

    prons = {row[3] for row in rows if row[3] is not None and len(row[3]) > 0}
    if len(prons) == 0:
        return None
    if len(prons) == 1:
        return list(prons)[0]

    if pos is not None and pos != "X":
        kept = [row for row in rows if row[2] == pos]
        return find_best_phonetic(kept, None)

    return list(prons)[0]

# -----------------------------
# Liaison logic
# -----------------------------

_consonants = set("bcdfgklmnpqrstvxz")  # dropped 'h', 'w', 'x' (stays via mapping anyway if I am correct)
_vowel_phonems = set("ieEaAoOuy20@ẽãõũËÄ&ÖÜjHw")

_consonant_liaison: Dict[str, Optional[str]] = {
    "s": "z",
    "x": "z",
    "z": "z",
    "n": "n",
    "t": "t",
    "p": "p",
    "r": "R",
    "d": "t",
    "m": None,
    "g": "g",
    "c": "k",
    "l": None,
}

_LIAISON_MODE_CHOICES = ("mandatory", "common")

_N_LIAISON_WORDS = {
    "un", "aucun", "certain", "quelqu'un",
    "mon", "ton", "son",
    "bon", "bien",
    "ancien", "plein",
}

_PREP_LIAISON_WORDS_COMMON = {"sans", "chez", "sous", "entre", "vers"}
_ADV_LIAISON_WORDS_COMMON = {"très", "bien", "plus", "moins"}

def _liaison_allowed(word1: str, pos1: str, word2: str, pos2: str, liaison_mode: str) -> bool:
    if word2 in {"-y", "-en"}:
        return True

    if liaison_mode == "mandatory":
        return pos1 in {"determiner", "pronoun"}

    if liaison_mode == "common":
        if pos1 in {"determiner", "pronoun"}:
            return True
        if pos1 == "adjective" and pos2 == "commonNoun":
            return True
        if pos1 == "preposition" and word1 in _PREP_LIAISON_WORDS_COMMON:
            return True
        if pos1 == "adverb" and word1 in _ADV_LIAISON_WORDS_COMMON:
            return True
        return False

    return pos1 in {"determiner", "pronoun"}

# Aspirated-H list is now external (as requested).
_ASP_REQ = """
select i.content, l.content
from inflection i
JOIN lemma l ON i.lemmaID = l.lemmaID
where i.content = ?;
"""

def aspiratedH(word: str, db: sqlite3.Connection, aspirated_words: Set[str]) -> bool:
    """
    Check whether WORD is aspirated-h, using:
      - surface form list
      - lemma lookup as backoff
    """
    if not aspirated_words:
        return False

    if word in aspirated_words:
        return True

    cursor = db.cursor()
    rows = cursor.execute(_ASP_REQ, (word,)).fetchall()
    return any((r[1] in aspirated_words) for r in rows)

def find_liaison(
    tok_pos_phon_1: Tuple[str, str, str],
    tok_pos_phon_2: Tuple[str, str, str],
    db: sqlite3.Connection,
    aspirated_words: Set[str],
    liaison_mode: str = "mandatory",
) -> Optional[str]:
    if tok_pos_phon_1[1] == "punctuation" or tok_pos_phon_2[1] == "punctuation":
        return None

    word_1, pos_1, phon_1 = tok_pos_phon_1
    word_2, pos_2, phon_2 = tok_pos_phon_2

    if not phon_1 or not phon_2:
        return None

    last_letter_1 = word_1[-1]
    last_phonem_1 = phon_1[-1]
    first_phonem_2 = phon_2[0]
    first_letter_2 = word_2[0]

    if not (
        last_letter_1 in _consonants
        and last_phonem_1 in _vowel_phonems
        and first_phonem_2 in _vowel_phonems
        and (first_letter_2 != "h" or not aspiratedH(word_2, db, aspirated_words))
    ):
        return None

    if not _liaison_allowed(word_1, pos_1, word_2, pos_2, liaison_mode):
        return None

    if last_letter_1 in {"n", "m"} and word_1 not in _N_LIAISON_WORDS:
        return None

    return _consonant_liaison.get(last_letter_1)

def addLiaison(
    tokens: List[Tuple[str, str, str]],
    db: sqlite3.Connection,
    aspirated_words: Set[str],
    liaison_mode: str = "mandatory",
    verbose: bool = False,
) -> List[Tuple[str, str, str]]:
    if not tokens:
        return []

    result: List[Tuple[str, str, str]] = []
    last = tokens[0]
    for current in tokens[1:]:
        liaison = find_liaison(last, current, db, aspirated_words, liaison_mode=liaison_mode)
        if liaison:
            new_tuple = (last[0], last[1], last[2] + "_" + liaison)
            if verbose:
                click.echo(f"LIAISON {new_tuple} {current}", err=True)
            result.append(new_tuple)
        else:
            result.append(last)
        last = current
    result.append(last)
    return result

# -----------------------------
# Final assembly
# -----------------------------

def clean_result(tokens: List[Tuple[str, str, str]], nosp: bool, verbose: bool = False) -> List[str]:
    """
    Merge liaison markers: a token ending with '_C' pushes C onto the next token.
    Robust to empty inputs.
    """
    if not tokens:
        return []

    fons = [tok[2] for tok in tokens]
    if verbose:
        click.echo(f"FONS: {fons}", err=True)

    result: List[str] = []
    last = fons[0]
    for nxt in fons[1:]:
        if len(last) >= 3 and last[-2] == "_":
            before = last[:-2]
            result.append(before)
            after = last[-1]
            last = after + nxt
        else:
            result.append(last)
            last = nxt
    result.append(last)

    if nosp:
        result = "".join(result).split(" ")
    return result

# -----------------------------
# Main phonetization
# -----------------------------

def phonetize_tokens(
    tokens: List[Tuple[str, str]],
    db: sqlite3.Connection,
    manual_dict: Dict[str, str],
    aspirated_words: Set[str],
    nosp: bool,
    liaison: bool,
    liaison_mode: str = "mandatory",
    g2p_backoff: bool = False,
    g2p_backend: str = "espeak",
    g2p_language: str = "fr-fr",
    verbose: bool = False,
) -> Tuple[List[str], List[str]]:
    """
    Pipeline:
      - punctuation => separators
      - manual dict overrides (or ignores token)
      - else DB lookup => phonetic1 => clean_phon
      - else optional G2P backoff (IPA -> internal)
      - optional liaison (conservative gating)
      - merge liaison markers
    """
    not_found: List[str] = []
    tokensPhon: List[Tuple[str, str, str]] = []

    g2p_fn = _init_g2p_backend(g2p_backend, g2p_language) if g2p_backoff else None

    for token, pos in tokens:
        if pos == "punctuation":
            tokensPhon.append((token, pos, " " if nosp else ""))
            continue

        if token in manual_dict:
            phon = manual_dict[token]
            if phon != "":
                tokensPhon.append((token, pos, phon))
            else:
                if verbose:
                    click.echo(f"IGNORING: {token}", err=True)
            continue

        cursor = db.cursor()
        cursor.execute(REQUEST, (token,))
        rows = cursor.fetchall()
        best_phon = find_best_phonetic(rows, pos)

        if best_phon:
            try:
                tokensPhon.append((token, pos, clean_phon(best_phon)))
            except ValueError as e:
                # Lexicon contains symbols outside your inventory
                if verbose:
                    click.echo(f"LEXICON PHON ERROR for {token}: {e}", err=True)
                not_found.append(token)
            continue

        if g2p_fn is not None:
            backoff = g2p_fn(token)
            if backoff:
                tokensPhon.append((token, pos, backoff))
                continue

        if verbose:
            click.echo(f"NOT FOUND: {token} {pos}", err=True)
        not_found.append(token)

    if liaison:
        tokensPhon = addLiaison(tokensPhon, db, aspirated_words, liaison_mode=liaison_mode, verbose=verbose)

    result = clean_result(tokensPhon, nosp, verbose=verbose)
    return result, not_found

def output_filename(input_file: str, ext_expected: str, ext_new: str) -> str:
    elts = input_file.split(".")
    if elts[-1] == ext_expected:
        elts[-1] = ext_new
    else:
        elts.append(ext_new)
    return ".".join(elts)

def write_phonetic(output_file: str, words: List[str]) -> None:
    with open(output_file, "w") as f:
        for w in words:
            w = w.strip()
            if w:
                f.write(w)
                f.write(" ")

def write_not_found(not_found_file: str, not_found: List[str]) -> None:
    with open(not_found_file, "a") as f:
        for w in not_found:
            f.write(w)
            f.write("\n")

# -----------------------------
# CLI
# -----------------------------

@click.command()
@click.option("--no-space", "nosp", is_flag=True, help="remove spaces")
@click.option("--liaison", is_flag=True, help="add liaisons (EXPERIMENTAL)")
@click.option(
    "--liaison-mode",
    default="mandatory",
    show_default=True,
    type=click.Choice(["mandatory", "common"]),
    help="liaison rule set: 'mandatory' (conservative) or 'common' (adds frequent optional cases)",
)
@click.option("--g2p-backoff", is_flag=True, help="use a G2P backoff (phonemizer) for OOV tokens")
@click.option("--g2p-backend", default="espeak", show_default=True, type=str, help="phonemizer backend for G2P backoff")
@click.option("--g2p-language", default="fr-fr", show_default=True, type=str, help="phonemizer language for G2P backoff")
@click.option("--dictionary", "manual_dict_file", required=True, type=str, help="custom dictionary")
@click.option(
    "--aspirated-h-file",
    default=None,
    show_default=False,
    type=str,
    help="path to a wordlist of aspirated-h words (one per line). If omitted, no aspirated-h blocking is applied.",
)
@click.option("--verbose", is_flag=True, help="print debug information")
@click.argument("input_file", type=str)
def phonetize(
    nosp: bool,
    liaison: bool,
    liaison_mode: str,
    g2p_backoff: bool,
    g2p_backend: str,
    g2p_language: str,
    manual_dict_file: str,
    aspirated_h_file: Optional[str],
    verbose: bool,
    input_file: str,
) -> None:
    """
    Transcribe INPUT_FILE in your internal phonetic alphabet.

    INPUT_FILE should be the result of the PIE extended tokenizer.
    Requires DB_PATH env var for the sqlite lexicon.
    """
    output_file = output_filename(input_file, "pie", "fon")
    not_found_file = output_filename(output_file, "fon", "notfound")

    manual_dict = read_dict(manual_dict_file)
    aspirated_words: Set[str] = set()
    if aspirated_h_file:
        aspirated_words = load_wordlist(aspirated_h_file)

    if verbose:
        click.echo(f"Converting {input_file} -> {output_file}", err=True)

    db_path = os.environ["DB_PATH"]
    tokens = read_tokens(input_file)
    if verbose:
        click.echo(f"Read {len(tokens)} tokens. Transcribing...", err=True)

    with sqlite3.connect(db_path) as db:
        words, not_found = phonetize_tokens(
            tokens=tokens,
            db=db,
            manual_dict=manual_dict,
            aspirated_words=aspirated_words,
            nosp=nosp,
            liaison=liaison,
            liaison_mode=liaison_mode,
            g2p_backoff=g2p_backoff,
            g2p_backend=g2p_backend,
            g2p_language=g2p_language,
            verbose=verbose,
        )

    write_phonetic(output_file, words)
    write_not_found(not_found_file, not_found)

    if verbose:
        click.echo(f"Wrote {len(words)} phonetic words to {output_file}", err=True)
        click.echo(f"Appended {len(not_found)} OOV tokens to {not_found_file}", err=True)

if __name__ == "__main__":
    phonetize()
