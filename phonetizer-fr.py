import sqlite3
from typing import List, Set, Tuple, Dict, Optional
import sys
import os
import click


_ponct = set(",.;:-_()?!,–★⁂—¶")

_sampa_dict = {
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
    "S": "S",  # ch in French
    "Z": "Z",  # j in French
    "m": "m",
    "n": "n",
    "N": "N",  # ng in French
    "j": "j",  # ill- in French
    "J": "J",  # gn- in French
    "l": "l",
    "R": "R",  # French r
    "w": "w",
    "H": "H",  # comme le j de juin ???
    "i": "i",
    "e": "e", # é
    "E": "E", # è
    "a": "a", # a
    "A": "A", # â
    "o": "o", # o
    "O": "O", # ô
    "u": "u", # ou
    "y": "y", # u
    "2": "2", # eu
    "9": "9", # oeu
    "@": "@", # schwa
    "e~": "ẽ", # in
    "a~": "ã", # an
    "o~": "õ", # on
    "9~": "ũ", # un
    "E/": "Ë", # è or é
    "A/": "Ä", # â or a
    "&/": "&", # eu or oeu
    "O/": "Ö", # ô or o
    "U/": "Ü", # in ou un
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

def translate_POS(tag: str)->str:
    res = _TAG.get(tag[0:3], "???")
    if res == "???":
        print("TAG NOT FOUND:", tag )
    return res


def read_tokens( filename: str )->List[Tuple[str,str]]:
    result = []
    with open(filename) as f:
        next(f) #skip header
        for line in f:
            elts = line.split()
            token = elts[0].lower().replace("`", "'").replace("’", "'")
            pos = translate_POS(elts[2])
            if pos != "punctuation" and elts[0] in _ponct:
                pos = "punctuation"
            result.append( (token,pos) )
    return result

def read_dict( filename: str )->Dict[str,str]:
    result = {}
    with open(filename) as f:
        for row in f:
            elts = row.rstrip().split()
            if elts[1] == "-":
                result[elts[0]] = ""
            else:
                result[elts[0]] = elts[1] 
    return result


def clean_phon(phon: str) -> str:
    elts = phon.split()
    result = ""
    for elt in elts:
        if elt in _sampa_dict:
            result += _sampa_dict[elt]
        else:
            raise ValueError(f"Unknown SAMPA symbol: {elt}")
    return result



# --- Optional G2P backoff ----------------------------------------------------
# When a token is not found in the DB lexicon, you can enable a backoff
# grapheme-to-phoneme conversion. By default we try to use `phonemizer`
# (Mathieu Bernard & Hadrien Titeux, JOSS 2021) with the espeak-mbrola backend,
# which can output SAMPA phones for French.
#
# Note: this backoff is deliberately conservative: if the backend is not
# available, or if it outputs phones that cannot be mapped to this project's
# SAMPA inventory, we simply return None and keep the token in the "not found"
# list.

def _init_g2p_backend(backend: str = "espeak-mbrola",
                      language: str = "mb-fr1"):
    """Return a callable g2p(word)->Optional[str] (1-letter SAMPA) or None."""
    try:
        from phonemizer import phonemize  # type: ignore
    except Exception:
        return None

    def g2p(word: str) -> Optional[str]:
        try:
            # We request space-separated phones so we can map them with clean_phon().
            out = phonemize(
                word,
                language=language,
                backend=backend,
                strip=True,
                preserve_punctuation=False,
                with_stress=False,
                njobs=1,
                separator=" ",
            )
        except TypeError:
            # Older phonemizer versions have a slightly different API.
            try:
                out = phonemize(word, language=language, backend=backend, strip=True, njobs=1)
            except Exception:
                return None
        except Exception:
            return None

        if not out:
            return None

        # Depending on phonemizer versions, `phonemize()` may return a list or a string.
        if isinstance(out, list):
            out = out[0] if out else ""

        out = str(out).strip()
        if not out:
            return None

        phones = [p for p in out.split() if p]
        if not phones:
            return None

        try:
            return clean_phon(" ".join(phones))
        except Exception:
            return None

    return g2p
REQUEST = "select l.content, i.content, category, i.phonetic1, i.phonetic2 from lemma l join inflection i on l.lemmaID = i.lemmaID where i.content = ?;"

def find_best_phonetic( rows: List[Tuple[str,str,str,str,str]], pos: Optional[str] )->Optional[str]:
    if len(rows) == 0:
        return None
    # Just one answer
    if len(rows) == 1 and rows[0][3] is not None and len(rows[0][3]) > 0:
        return rows[0][3]
    # Just one pron
    prons = { row[3] for row in rows if row[3] is not None and len(row[3]) > 0 }
    if len(prons) == 0:
        return None
    if len(prons) == 1:
        return list(prons)[0]
    # Try to find the one corresponding to the POS
    if pos is not None and pos != "X":
        print(pos, rows)
        kept = [ row for row in rows if row[2] == pos ]
        return find_best_phonetic( kept, None )
    # No success, just pick one
    return list(prons)[0]

def clean_result( tokens: List[Tuple[str,str,str]], nosp: bool )->List[str]:
    fons = [tok[2] for tok in tokens]
    print("FONS:",fons)
    result: List[str] = []
    last = fons[0]
    for next in fons[1:]:
        if len(last) >= 3 and last[-2] == '_':
            before = last[:-2]
            result.append(before)
            after = last[-1]
            last = after + next
        else:
            result.append(last)
            last = next
    result.append(last)
    if nosp:
        result = "".join(result).split(" ")
    return result

_consonants = set("bcdfghklmnpqrstwxz")
_vowel_phonems = set("ieEaAoOuy20@ẽãõũËÄ&ÖÜjHw")
_consonant_liaison = {
    "s": "z",
    "x": "z",
    "z": "z",
    "n": "n", #CHECK
    "t": "t",
    "p": "p",
    "r": "R",  # liaison /R/ (e.g., aller_à)
    "d": "t",
    "m": "", #CHECK
    "g": "g", #CHECK
    "c": "k",  # liaison /k/ when applicable
    "l": "", #CHECK
}

# Liaison control
# We keep liaison conservative by default ("mandatory"):
# - determiners + pronouns (and a couple clitic-like tokens)
# "common" adds frequent optional liaisons that are typical in formal writing.
_LIAISON_MODE_CHOICES = ("mandatory", "common")

# Words that can legitimately realize an /n/ liaison when spelled with final n/m and
# the lexicon pronunciation ends in a nasal vowel (e.g., un ami, bien aimable).
# This whitelist prevents wrong liaisons for items like "en".
_N_LIAISON_WORDS = {
    "un", "aucun", "certain", "quelqu'un",
    "mon", "ton", "son",
    "bon", "bien",
    "ancien", "plein",
}

_PREP_LIAISON_WORDS_COMMON = {"sans", "chez", "sous", "entre", "vers"}
_ADV_LIAISON_WORDS_COMMON = {"très", "bien", "plus", "moins"}

def _liaison_allowed(word1: str, pos1: str, word2: str, pos2: str, liaison_mode: str) -> bool:
    """Return True if we want to allow liaison in this morphosyntactic context."""
    if word2 in {"-y", "-en"}:
        return True

    # Default: only the most robust categories (conservative).
    if liaison_mode == "mandatory":
        return pos1 in {"determiner", "pronoun"}

    # "common": add frequent optional cases (formal register).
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

    # Unknown mode: stay conservative.
    return pos1 in {"determiner", "pronoun"}


_aspirated_words = {'haha', 'huitaine', 'havresac', 'hiérocratisme', 'haricot', 'hanse', 'havrais', 'hammerless', 'houe', 'hic', 'huée', 'hugolâtre', 'hertz', 'hermitique', 'huis-clos', 'hachereau', 'hiératiquement', 'hollywoodien', 'haver', 'hache-fourrage', 'hachis', 'hongroyage', 'hideur', 'hobereau', 'havage', 'highlander', 'haillonneux', 'harengère', 'hongroyer', 'halètement', 'huronien', 'hollandé', 'hasard', 'hune', 'hongre', 'hilbert', 'harcèlement', 'havre-sac', 'haïr', 'hérisson', 'hague', 'haquet', 'haïe', 'humeux', 'hauturier', 'haïssable', 'huro-iroquois', 'hâtelet', 'haranguer', 'hanter', 'haut-le-pied', 'hourd', 'hache-viande', 'hollando-belge', 'hâter', 'houppette', 'hum', 'hilaire', 'hoyau', 'hotteur', 'humer', 'hardware', 'hognement', 'héros', 'hile', 'horde', 'hi han', 'haquebutier', 'hauteur', 'happelourde', 'heaumier', 'hâte', 'hideux', 'huchier', 'hiérocrate', 'hareng', 'hem', 'homarderie', 'holà', 'hongroyeur', 'harpailler', 'houret', 'hiéroglyphite', 'happement', 'hussite', 'hautes-contre', 'hiéroscopie', 'homespun', 'hotte', 'houssine', 'hé bien!', 'hache-sarment', 'hollandais', 'harka', 'haschich', 'hongrois', 'hargneusement', 'harpie', 'hiéromancie', 'hand', 'hamal', 'hallstatien', 'havane', 'hors-la-loi', 'halot', 'haquenée', 'herscher', 'hiérogrammate', 'hadal', 'hisser', 'hennisseur', 'hoqueter', 'hoffmannien', 'hobereautaille', 'hall', 'hand-ball', 'hauts-fonds', 'hidalgo', 'hé', 'hachich', 'hérisseur', 'hiérarchique', 'hornblende', 'hancher', 'havanais', 'hit', 'hêtraie', 'haleter', 'hormis', 'houillère', 'han', 'hennissant', 'hongreur', 'hardiesse', 'hâtiveau', 'hiéromoine', 'hollandaisement', 'harfang', 'haut', 'hahé', 'hildegarde', 'huitième', 'hachage', 'hosannière', 'harnois', 'hentaï', 'haricoter', 'hugo', 'heurter', 'hip', 'hot-dog', 'hip-hop', 'haquebute', 'haut-relief', 'hauban', 'hennir', 'horst', 'haro', 'houhou', 'herse', 'houle', 'huttier', 'hochepot', 'héleur', 'humement', 'houille', 'hoquètement', 'harissa', 'hiéroglyphique', 'hélas', 'hardiment', 'hérisser', 'hublot', 'huppe', 'hiéroscopique', 'hosanna', 'houlier', 'harasser', 'harangue', 'heux', 'hollando-norvégien', 'handicap', 'hambourg', 'haie', 'halbran', 'horse-guards', 'hocco', 'hautement', 'hâbleureuse', 'houque', 'herniaire', 'hurlade', 'haubanner', 'hasarder', 'hiérogrammatisme', 'hunter', 'hercheur', 'hôler', 'hameau', 'hein', 'heulandite', 'herscheur', 'hache-sarments', 'hara-kiri', 'hi-fi', 'hoberelle', 'hiéroglyphé', 'hors-bords', 'hiératisant', 'humoter', 'hugolien', 'houblon', 'hugues', 'havenet', 'havre-sacs', 'hutter', 'hourdage', 'honteux', 'hittite', 'hérissonner', 'houraillis', 'hollandiser', 'hâve', 'houiller', 'hobart', 'harnacheur', 'hululation', 'haloir', 'honte', 'hanséatique', 'hugotique', 'hou', 'hiement', 'hâtivement', 'horse-guard', 'halle', 'hugotisme', 'harlou', 'hutinet', 'hanche', 'houilleux', 'happening', 'horseguards', 'hiatus', 'hoche', "hors-d'œuvre", 'hulk', 'hotdog', 'hache', 'houssage', 'hache-écorces', 'harpiste', 'hargne', 'ho', 'harpon', 'hippy', 'houler', 'hodja', 'huitain', 'hache-paille', 'haler', 'halage', 'hamada', 'honteusement', 'hockeyeur', 'hennissement', 'hucher', 'herschage', 'horseguard', 'henry', 'halecret', 'hutin', 'horsain', 'hurlement', 'honnissement', 'houspillement', 'haute-forme', 'hello :', 'hauts-de-chausses', 'herser', 'hagard', 'hammam', 'hochequeue', 'henri', 'haubergeon', 'hautbois', 'harki', 'hululer', 'hautesse', 'hoche-queue', 'hiérarchisation', 'hiatal', 'hure', 'hausseur', 'huque', 'hold-up', 'hacheur', 'horion', 'houseau', 'hâtier', 'héraut', 'hit-parade', 'hauts-reliefs', 'houblonner', 'hors-série', 'houppe', 'hâle', 'harper', 'hurler', 'heurteur', 'hentai', 'habanera', 'hercher', 'hot-dogs', 'huchée', 'harnais', 'ha', 'houx', 'hussard', 'hâler', 'highlandais', 'hourdis', 'hautain', 'hors-jeu', 'huron', 'hertzien', 'hallier', 'high-life', 'hachure', 'hâtif', 'haineux', 'horse-pox', 'hâtelette', 'hondurien', 'harponner', 'hibou', 'honduras', 'harem', 'heu', 'houri', 'huitante', 'hausser', 'hocher', 'hernie', 'harle', 'heurtequin', 'oulque', 'havre', 'hoqueton', 'hachette', 'hollande', 'haveneau', 'houssoir', 'houspilleur', 'hollando-saxon', 'hanneton', 'hongreline', 'hiératique', 'héronnier', 'handicaper', 'hollywoodesque', 'hindî', 'hiératisé', 'hampe', 'hadj', 'hoquet', 'héler', 'haine', 'hiéroglyphiquement', 'hantise', 'hausse', 'hiéroglyphisme', 'hamburger', 'hâloir', 'harceler', 'haguais', 'home', 'hep', 'hâblerie', 'hourvari', 'happy-end', 'hi-han', 'houppelande', 'huer', 'happer', 'hourdi', 'hacquebute', 'haret', 'hammal', 'huard', 'haddock', 'hochement', 'havresacs', 'hargneux', 'hiérogamique', 'haubert', 'hase', 'huchet', 'houlque', 'hadîth', 'hobby', 'heimatlos', 'hallebardier', 'hardes', 'hier', 'houleux', 'hacquebutier', 'hissage', 'houka', 'hasardeusement', 'hollywood', 'hochet', 'hie', 'hiéroglyphe', 'hasardeux', 'harnacher', 'hulotte', 'houlette', 'hutte', 'halo', 'hongrer', 'haineusement', 'hisseur', 'harassant', 'haussement', 'housse', 'hiéracocéphale', 'hèlement', 'hiératisme', 'harde', 'haras', 'hacher', 'hors-castes', 'ouque', 'houblonneur', 'hast', 'hunier', 'harassement', 'hutteau', 'hop', 'harponnage', 'heaume', 'hache-légumes', 'hache-maïs', 'hiérochromie', 'hors-bord', 'hurleur', 'honnir', 'houppier', 'hourder', 'huit', 'hideusement', 'hauts-de-forme', 'hottentot', 'haste', 'hadji', 'huppé', 'hardi', 'houston', 'hausse-col', 'harangueur', 'hiérophanie', 'hors', 'houdan', 'homardier', 'harder', 'héron', 'haridelle', 'haut-de-forme', 'hiéroglyphié', "hors d'œuvre", 'hugolâtrie', 'hiérarchiser', 'harponneur', 'hocko', 'herchage', 'hayon', 'havir', 'homard', 'huis clos', 'hache-écorce', 'haut-le-cœur', 'hiérarchie', 'hiérogamie', 'hussitisme', 'heurtoir', 'hissement', 'hochequeues', 'hachisch', 'haubanneur', 'hautin', 'hue', 'haveur', 'hon', 'halte', 'huche', 'hiérodrame', 'happe', 'hollando-français', 'hi', 'hausseusement', 'hoca', 'handball', 'harceleur', 'hère', 'haut-fond', 'heurt', 'hastaire', 'hiérogramme', 'hack', 'hogner', 'haut-de-chausses', 'hurricane', 'haillon', 'hamac', 'hit-parades', 'hors-caste', 'husky', 'haut-parleurs', 'hêtre', 'huerta', 'hérissement', 'hoffmannesque', 'houleusement', 'highlifeur', 'hors-texte', 'henné', 'hâbler', 'hemlock', 'haïk', 'hamster', 'harnachement', 'hiéroglyphie', 'hanchement', 'hallebarde', 'highlifer', 'halophile', 'hernieux', 'hongrie', 'hotdogs', 'houp', 'houspiller', 'hemloc', 'handballeur', 'houblonnière', 'hippie', 'hindi', 'hoche-queues', 'happy end', 'highlands', 'harpe', 'holding', 'haussier', 'hautes-formes', 'hockey', 'huguenot', 'haut-parleur', 'hottée', 'hannetonner', 'hachoir', 'hangar', 'hotter', 'hanap', 'humage', 'hickory', 'hart', 'hurlée', 'hiérographe', 'haut-le-corps', 'hiérarchiquement', 'housser', 'haute-contre', 'hoc', 'hourque', 'houssaie', 'hausse-pied', 'heurtement', 'huehau'}

_ASP_REQ = "select i.content, l.content  from inflection i JOIN lemma l ON i.lemmaID = l.lemmaID where i.content = ?;"

def aspiratedH( word: str, db: sqlite3.Connection )->bool:
    if word in _aspirated_words:
        return True
    cursor = db.cursor()
    rows = cursor.execute(_ASP_REQ, (word,)).fetchall()
    res = {(r[1] in _aspirated_words)  for r in rows }
    if any(res):
        return True
    return False


def find_liaison(
    tok_pos_phon_1: Tuple[str, str, str],
    tok_pos_phon_2: Tuple[str, str, str],
    db: sqlite3.Connection,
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

    # Basic phonotactic gating:
    # - last letter must be a consonant letter (often silent in French)
    # - word 1 ends phonetically in a vowel (so the consonant is indeed silent)
    # - word 2 begins phonetically with a vowel or glide (vowel-like onset for liaison)
    # - handle aspirated h
    if not (
        last_letter_1 in _consonants
        and last_phonem_1 in _vowel_phonems
        and first_phonem_2 in _vowel_phonems
        and (first_letter_2 != "h" or not aspiratedH(word_2, db))
    ):
        return None

    # Context gating (conservative by default; see _liaison_allowed)
    if not _liaison_allowed(word_1, pos_1, word_2, pos_2, liaison_mode):
        return None

    # Prevent wrong /n/ liaisons (e.g., "en ..."): only allow for a small whitelist.
    if last_letter_1 in {"n", "m"} and word_1 not in _N_LIAISON_WORDS:
        return None

    return _consonant_liaison.get(last_letter_1)

#TODO: elan insensé vs. elans insensés
def addLiaison(tokens: List[Tuple[str,str,str]], db: sqlite3.Connection, liaison_mode: str = "mandatory") -> List[Tuple[str,str,str]]:
    result = []
    last = tokens[0]
    for current in tokens[1:]:
        liaison = find_liaison(last, current, db, liaison_mode=liaison_mode)
        if liaison:
            new_tuple = (last[0], last[1], last[2] + "_" + liaison) 
            print("LIAISON", new_tuple, current)
            result.append( new_tuple )
        else:
            result.append(last)
        last = current
    result.append(last)
    return result



def phonetize_tokens( tokens: List[Tuple[str,str]], db: sqlite3.Connection, manual_dict: Dict[str,str], nosp: bool, liaison: bool, liaison_mode: str = "mandatory", g2p_backoff: bool = False, g2p_backend: str = "espeak-mbrola", g2p_language: str = "mb-fr1") -> Tuple[List[str], List[str]]:
    not_found = []
    tokensPhon = []
    g2p_fn = _init_g2p_backend(g2p_backend, g2p_language) if g2p_backoff else None
    for tok_pos in tokens:
        token = tok_pos[0]
        pos = tok_pos[1]
        if pos == "punctuation":
            if nosp: # and token == "¶":
                tokensPhon.append( (token,pos," ") )
            else:
                tokensPhon.append( (token,pos,"") )
        elif token in manual_dict:
            phon = manual_dict[token]
            if phon != "":
                tokensPhon.append( (token,pos,phon) )
            else:
                print("IGNORING:", token)
        else:
            cursor = db.cursor()
            cursor.execute(REQUEST, (token,))
            rows = cursor.fetchall()
            best_phon = find_best_phonetic(rows,pos)
            if best_phon:
                tok_pos_phon = ( token, pos, clean_phon(best_phon) )
                tokensPhon.append( tok_pos_phon )
            else:
                # Optional G2P backoff: try to generate a pronunciation for OOV tokens.
                if g2p_fn is not None:
                    backoff = g2p_fn(token)
                    if backoff is not None and backoff != "":
                        tokensPhon.append((token, pos, backoff))
                        continue
                print(f"NOT FOUND: {token} {token} {pos}")
                not_found.append(token)
    if liaison:
        tokensPhon = addLiaison(tokensPhon, db, liaison_mode=liaison_mode)
    result = clean_result(tokensPhon, nosp)
    return result, not_found

def output_filename( input_file: str, ext_expected: str, ext_new: str )-> str:
    elts = input_file.split(".")
    if elts[-1] == ext_expected:
        elts[-1] = ext_new
    else:
        elts.append(ext_new)
    return ".".join(elts)

def write_phonetic( output_file:str, words: List[str] )->None:
    with open(output_file, "w") as f:
        for w in words:
            w = w.strip()
            if w == '':
                continue
            f.write(w)
            f.write(" ")

def write_not_found( not_found_file: str, not_found: List[str] )->None:
    with open( not_found_file, "a" ) as f:
        for w in not_found:
            f.write(w)
            f.write("\n")



@click.command()
@click.option('--no-space', 'nosp', is_flag=True, help="remove spaces")
@click.option('--liaison', is_flag=True, help="add liaisons (EXPERIMENTAL)")
@click.option('--liaison-mode', default='mandatory', show_default=True, type=click.Choice(['mandatory','common']), help="liaison rule set: 'mandatory' (conservative) or 'common' (adds frequent optional cases)")
@click.option('--g2p-backoff', is_flag=True, help="use a G2P backoff (phonemizer) for OOV tokens")
@click.option('--g2p-backend', default='espeak-mbrola', show_default=True, type=str, help="phonemizer backend for G2P backoff")
@click.option('--g2p-language', default='mb-fr1', show_default=True, type=str, help="phonemizer language/voice for G2P backoff")
@click.option('--dictionary', 'manual_dict_file', required=True, type=str, help="custom dictionary")
@click.argument('input_file', type=str)
def phonetize(nosp: bool, liaison: bool, liaison_mode: str, g2p_backoff: bool, g2p_backend: str, g2p_language: str, manual_dict_file: str, input_file: str)->None:
    """
Transcribe INPUT_FILE in phonetic 1-letter Sampa format.

    INPUT_FILE should be the result of the PIE extended tokenizer.
    """
    output_file=output_filename(input_file, "pie", "fon")
    not_found_file=output_filename(output_file, "fon", "notfound")
    manual_dict = read_dict(manual_dict_file)
    print( f"Converting {input_file} to {output_file}" )
    db_path=os.environ["DB_PATH"]
    tokens = read_tokens(input_file)
    print(f"Read {len(tokens)} tokens from file {input_file}. Transcribing...")
    db = sqlite3.connect(db_path)
    words, not_found = phonetize_tokens(tokens, db, manual_dict, nosp, liaison, liaison_mode, g2p_backoff, g2p_backend, g2p_language)
    print( f"Phonetized tokens. Writing...")
    write_phonetic( output_file, words ) 
    print( f"Wrote {len(words)} phonetic words to file {output_file}" )
    write_not_found(not_found_file,not_found)
    print( f"Appended {len(not_found)} not found tokens to file {not_found_file}" )

if __name__ == "__main__":
    phonetize() # pyright: ignore 
