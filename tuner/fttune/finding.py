"""Finding things by some words: how the search of the page and the agent's search tool choose and rank.

A thing is found when every word asked for is in it, and how well it fits is where each word is found: in its
name counts most (a word whole, then the start of a word, then inside one), then in FT Manager's own names for it
("nodeInjFastDecayPulse", "Config/FastInjDeltaMaxTps_0", "TPSIndex": whole, by the words they are made of, or by
a piece of them), then in where it is (its page, its block, the heading over it), then in what it holds (a page's
settings and tables, a table's axes), and least in FT Manager's help text. One of FT Manager's names asked for
whole puts what has it first. A word found nowhere is taken for a slip of the keyboard: what has a word one letter
from it (two, for a long word) is found in its place, and counts less.

Of what is found the best come first, a few of each kind before the rest so that one kind does not crowd out the
others, and what is left is counted. Asked from one of the page's views, what that view shows comes first (the tables
view: pages, tables and settings; live data: live values; logs: log files), then a few of what the others show. A
page found only by what is on it, when a setting or a table of it is found as itself, is left out: that would say
the same twice.
"""
import re
import unicodedata

from .i18n import tr

# where a word can be found in a thing, and what it counts there: (a word whole, the start of a word, inside a
# word, a word one or two letters from it)
NAME, PART, KEY, PLACE, HAS, TEXT = range(6)
WORTH = {NAME: (100, 80, 50, 40), PART: (90, 72, 45, 36), KEY: (50, 40, 45, 0), PLACE: (40, 35, 20, 15),
         HAS: (35, 30, 18, 12), TEXT: (12, 10, 6, 0)}
KINDS = ("page", "table", "setting", "channel", "log")      # the order of things that fit equally well
# what the tune is made of comes before what it shows of the engine when it fits as well, or nearly
KIND_WORTH = {"page": 30, "table": 20, "setting": 10}
SAID = {"page": "page", "table": "table", "setting": "setting", "channel": "live value", "log": "log"}
LIMIT = 12                          # how many are told unless more are asked for
FIRST_OF_A_KIND = 4                 # how many of each kind come before the best of the rest
ELSEWHERE = 3                       # asked from a view: how many of what other views show are told after its own

_LETTERS = re.compile(r"[a-z0-9]+")
_PIECES = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
# what begins so many of FT Manager's names that it tells nothing of one: left out of them and of a word asked for
_ROOT = re.compile(r"^(?:node(?=[A-Z0-9_])|SEC_ITEM_|Config/)")
_ROOT_ASKED = re.compile(r"^(?:node|secitem|config)(?=[a-z0-9]{4})")
_KEYLIKE = re.compile(r"[a-z][A-Z]|[A-Z]{2}[a-z]|[A-Za-z0-9][_/][A-Za-z0-9]")


def plain(text):
    """A text in lower case without accents."""
    text = text.lower()
    if text.isascii():
        return text
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def words(text):
    """The words of a text the way they are looked for: 'Fan #1 PWM' -> ['fan', '1', 'pwm']."""
    return _LETTERS.findall(plain(text))


def bare(key):
    """One of FT Manager's names without what begins most of them: 'nodeInjFastDecayPulse' -> 'InjFastDecayPulse'."""
    return _ROOT.sub("", key)


def pieces(key):
    """The words one of FT Manager's names is made of: 'Config/FastInjDeltaMaxTps_0' -> fast inj delta max tps 0."""
    return [piece.lower() for piece in _PIECES.findall(bare(key))]


def run_together(text):
    """A text's letters and digits run together: 'Inj_FastPulse' -> 'injfastpulse'."""
    return "".join(words(text))


def _near(a, b, most):
    """Whether two words are at most ``most`` slips apart: a letter changed, added or left out, or two swapped."""
    if abs(len(a) - len(b)) > most:
        return False
    before, last = None, list(range(len(b) + 1))
    for i, letter in enumerate(a, 1):
        row = [i] + [0] * len(b)
        for j, other in enumerate(b, 1):
            row[j] = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (letter != other))
            if i > 1 and j > 1 and letter == b[j - 2] and a[i - 2] == other:
                row[j] = min(row[j], before[j - 2] + 1)
        if min(row) > most:
            return False
        before, last = last, row
    return last[-1] <= most


class Thing:
    """Something that can be found, and what is told of it when it is: {"kind", "title", "detail", "go", "off"}.

    It is found by its title and ``names`` (both shown in its title), ``parts`` (the names of what a page puts
    together), ``keys`` (FT Manager's names for it), ``place`` (where it is), ``has`` (what is on it) and ``text``
    (FT Manager's help). ``aside`` holds texts of these kinds, {NAME...: [texts]}, that it is found by only when
    what is off is found too. ``hidden``: it is found only then, but not marked off. ``page`` is the page a setting
    or a table is on. ``worth`` is added to what it scores (less for a live value FT Manager does not show)."""

    __slots__ = ("result", "page", "aside", "fields", "spare", "title", "named", "worth", "every")

    def __init__(self, kind, title, detail, go, off=False, names=(), parts=(), keys=(), place=(), has=(), text=(),
                 page=None, hidden=False, aside=None, worth=0):
        self.result = {"kind": kind, "title": title, "detail": detail, "go": go, "off": bool(off)}
        self.page = page
        self.aside = bool(off or hidden)
        self.title = " ".join(words(title))
        self.named = {" ".join(words(part)) for part in parts}
        self.worth = worth + KIND_WORTH.get(kind, 0)
        self.fields = _fields(((NAME, (title,) + tuple(names)), (PART, parts), (KEY, keys),
                               (PLACE, tuple(place) + (SAID.get(kind, kind), tr(SAID.get(kind, kind))) +
                                (("off", tr("off")) if off else ())),          # (found by these words in English and as shown)
                               (HAS, has), (TEXT, text)))
        self.spare = _fields(sorted((aside or {}).items()))
        # everything it can be found by, in one: what it has not got in here, it is not looked through for
        self.every = " ".join(said + " ".join(runs) for _, _, said, runs in self.fields + self.spare)


def _fields(given):
    """(where, texts, their words as " a b c ", their letters run together) for each kind of text given."""
    fields = []
    for field, texts in given:
        texts = [text for text in texts if text]
        if not texts:
            continue
        if field == KEY:
            said = " %s " % " ".join(piece for text in texts for piece in pieces(text))
            runs = tuple(run_together(bare(text)) for text in texts)
        else:
            said = " %s " % " ".join(word for text in texts for word in words(text))
            runs = tuple(run_together(text) for text in texts) if field != TEXT else ()
        fields.append((field, texts, said, runs))
    return fields


def _fit(word, said, runs, near=()):
    """How a word fits one kind of text: 0 a word whole, 1 the start of a word, 2 inside one, 3 near a word;
    None if it does not."""
    if " %s " % word in said or word in runs:
        return 0
    if " " + word in said:
        return 1
    if len(word) >= 3 and (word in said or any(word in run for run in runs)):
        return 2
    if near and any(" %s " % other in said for other in near):
        return 3
    return None


class Index:
    """Things to be found, with every word they have (for the slips of the keyboard)."""

    def __init__(self, things):
        self.things = things
        self._known = {word for thing in things for field, _, said, _ in thing.fields + thing.spare
                       if field not in (KEY, TEXT) for word in said.split()}
        self._all = " ".join(thing.every for thing in things)

    def _slipped(self, word):
        """The words a word asked for may have been meant as, if it is found nowhere as it is (else none)."""
        if len(word) < 5 or word in self._all:
            return frozenset()
        most = 1 if len(word) < 8 else 2
        return frozenset(other for other in self._known if other[0] == word[0] and _near(word, other, most))

    def rank(self, query, limit=LIMIT, off_too=False, more=(), here=()):
        """What fits the words of ``query``, the best first: {"results": [result, with its "score"], "more": how
        many more were found than told, "off": how many found were left out for being off}. ``more`` are things
        looked through too (the log files), with no part in the slips. ``here``: the kinds of thing the view it is
        asked from shows, which come first (then the answer says them again, as "here")."""
        asked = {word: _ROOT_ASKED.sub("", word) for word in words(query)}     # each with how it is looked for in a key
        if not asked:
            return {"results": [], "more": 0, "off": 0}
        slips = {word: self._slipped(word) for word in asked}
        whole = _ROOT_ASKED.sub("", run_together(query)) if _keylike(query) else None
        found, off = [], 0
        for thing in list(self.things) + list(more):
            score = _score(thing, asked, whole, slips, off_too)
            if score is None:
                continue
            if thing.aside and not off_too:
                off += 1
            else:
                found.append((thing, score))
        # a page found by what is on it says the same as a setting or a table of it found as itself
        shown = {thing.page for thing, score in found if thing.page is not None and score[2] == "strong"}
        found = [(thing, score) for thing, score in found
                 if not (thing.result["kind"] == "page" and score[2] != "strong" and thing.result["go"] in shown)]
        found.sort(key=_order)
        here = tuple(here)
        first = _first(found, min(limit, LIMIT), here)
        # asked for more than the first: those stay as they were told, and the rest follow, the best first (what the
        # view asked from shows before the rest)
        chosen = {id(pair[0]) for pair in first}
        rest = sorted((pair for pair in found if id(pair[0]) not in chosen), key=lambda pair: pair[0].result["kind"] not in here)
        taken = first + rest[:max(0, limit - len(first))]
        phrase = list(asked)
        answer = {"results": [dict(thing.result, detail=_told(thing, score[1], phrase), score=score[0]) for thing, score in taken],
                  "more": len(found) - len(taken), "off": off}
        if here:
            answer["here"] = list(here)
        return answer


def _first(found, limit, here=()):
    """The first to be told of what was found (the best first): the best few of each kind, then the best of the
    rest, in the order of how well they fit. Asked from a view (``here``: the kinds of thing it shows), what it
    shows comes first, as many as there is room for beside the best few (ELSEWHERE) of what the others show."""
    if here:
        own = [pair for pair in found if pair[0].result["kind"] in here]
        others = [pair for pair in found if pair[0].result["kind"] not in here]
        mine = _first(own, limit - min(len(others), ELSEWHERE, limit // 4))
        return mine + _first(others, limit - len(mine))
    taken, of_kind = [], {}
    for pair in found:
        kind = pair[0].result["kind"]
        if len(taken) < limit and pair[1][2] == "strong" and of_kind.get(kind, 0) < FIRST_OF_A_KIND:
            of_kind[kind] = of_kind.get(kind, 0) + 1
            taken.append(pair)
    chosen = {id(pair[0]) for pair in taken}
    taken += [pair for pair in found if id(pair[0]) not in chosen][:limit - len(taken)]
    return sorted(taken, key=_order)


def _keylike(query):
    """Whether what is asked looks like one of FT Manager's names: one word, written the way they are
    (InjFastDecayPulse, TPSIndex, Config/IdleIgnMin)."""
    query = query.strip()
    return bool(query) and " " not in query and _KEYLIKE.search(query) is not None


def _order(pair):
    thing, score = pair
    kind = thing.result["kind"]
    return (-score[0], KINDS.index(kind) if kind in KINDS else len(KINDS), len(thing.result["title"]),
            thing.result["title"].lower())


def _score(thing, asked, whole, slips, off_too):
    """(what a thing scores, how each word was found: [(where, those texts, how, the word)], "strong", "fair" or
    "weak"), or None if some word is not in it."""
    fields = thing.fields + thing.spare if off_too else thing.fields
    if whole and len(whole) >= 4 and whole in thing.every:          # one of FT Manager's names, whole
        for field, texts, _, runs in fields:
            if field == KEY and whole in runs:
                return 300 + len(asked), [(KEY, [texts[runs.index(whole)]], 0, None)], "strong"
    if not all(word in thing.every or keyed in thing.every or any(other in thing.every for other in slips[word])
               for word, keyed in asked.items()):
        return None
    score, how = 0, []
    for word, keyed in asked.items():
        best = None
        for field, texts, said, runs in fields:
            fit = _fit(keyed if field == KEY else word, said, runs, slips[word])
            if fit is not None and WORTH[field][fit] and (best is None or WORTH[field][fit] > best[0]):
                best = (WORTH[field][fit], field, texts, fit)
        if best is None:
            return None
        score += best[0]
        how.append((best[1], best[2], best[3], word))
    phrase = " ".join(asked)
    score += thing.worth
    if thing.title == phrase:
        score += 60
    elif phrase in thing.named:                     # the name of one of the things a page puts together
        score += 50
    elif thing.title.startswith(phrase):
        score += 40
    elif len(asked) > 1 and " " + phrase in " " + thing.title:
        score += 30
    elif len(asked) > 1 and any(" %s " % phrase in said for field, _, said, _ in fields if field != KEY):
        score += 15 * len(asked)                    # the words together as they were asked come before them scattered
    if whole and len(whole) >= 6 and any(field == KEY and any(whole in run for run in runs) for field, _, _, runs in fields):
        score += 60                                 # a piece of one of FT Manager's names, as it is written
    tier = ("strong" if all(field in (NAME, PART) and fit < 3 for field, _, fit, _ in how)
            else "weak" if any(field == TEXT or fit == 3 for field, _, fit, _ in how) else "fair")
    return score, how, tier


def _told(thing, how, asked):
    """A thing's line of context, and what it was found by where that is not its name or where it is: a piece of
    FT Manager's help (where the words asked for are together, if they are), what is on a page, or FT Manager's
    name for it."""
    detail = thing.result["detail"]
    for field, texts, _, word in how:
        if field == TEXT:
            together = " %s " % " ".join(asked)
            text = (next((text for text in texts if together in " %s " % " ".join(words(text))), None) or
                    next((text for text in texts if _fit(word, " %s " % " ".join(words(text)), ()) is not None), texts[0]))
            return _around(text, asked if together in " %s " % " ".join(words(text)) else [word])
    for field, texts, _, word in how:
        if field in (PART, HAS):
            said = next((text for text in texts if _fit(word, " %s " % " ".join(words(text)), (run_together(text),)) is not None), None)
            if said:
                return tr("%s \u00b7 has %s") % (detail, said)
    for field, texts, _, word in how:
        if field == KEY:
            if word is not None and any(_fit(word, said, runs) is not None for where, _, said, runs in thing.fields
                                        if where in (NAME, PLACE)):
                continue                            # it is in its name or where it is as well: nothing to add
            keyed = _ROOT_ASKED.sub("", word) if word is not None else None
            key = next((text for text in texts if keyed is None or
                        _fit(keyed, " %s " % " ".join(pieces(text)), (run_together(bare(text)),)) is not None), texts[0])
            return "%s \u00b7 %s" % (detail, key)
    return detail


def _around(text, asked):
    """A piece of a long text around where some words are, one after the other."""
    found = re.search("[^a-z0-9]+".join(re.escape(word) for word in asked), text, re.IGNORECASE)
    at = found.start() if found else 0
    start = max(0, at - 60)
    return ("\u2026" if start else "") + text[start:at + 120].replace("\n", " ") + ("\u2026" if at + 120 < len(text) else "")
