"""The language the page is shown in: English, Spanish or Brazilian Portuguese.

Everything here is written in English, and an English text is its own key. Its Spanish and Portuguese are
in two places: FT Manager's own words (data/texts.json, made from its program by a generator kept in a private
lab, out of this repository) and this project's words (web/lang/es.json and pt.json, written here; the page reads
the same files). This project's word counts over FT Manager's where both have one.

A request from the page says which language it is shown in (the X-Language header); the server takes that
over for the request with ``use``. Everything else (the agent tools, curl, a background thread) is answered
in English.

A text that outlives the request it was made in (what went wrong with the connection, why the ECU's settings
are not known, what came of the sending of a tune, what a capture of the oscilloscope shows) is made in English:
a background thread is in English anyway, and the text may be read later by a page in another language, or by
an agent, which is always answered in English. ``later`` makes one out of a function that makes the text with
tr; it is a str like any other, in English, until ``said`` makes it again in the language of the request at
hand. What is written to files (the journal) is made in English with ``english``.
"""
import json
import os
import threading

LANGUAGES = ("en", "es", "pt")
HERE = os.path.dirname(os.path.abspath(__file__))
OURS = os.path.join(HERE, "web", "lang")
FUELTECH = os.path.join(HERE, "data", "texts.json")
_now = threading.local()
_words = {}
_lock = threading.Lock()


def use(lang):
    """Answer in this language from here on, in this thread (one request); English for a language not known here."""
    _now.lang = lang if lang in LANGUAGES else "en"


def lang():
    return getattr(_now, "lang", "en")


def words(lang):
    """{English text: the same in ``lang``}: FT Manager's words, then this project's over them."""
    if lang in _words:
        return _words[lang]
    with _lock:
        if lang not in _words:
            found = {}
            for path, part in ((FUELTECH, lang), (os.path.join(OURS, lang + ".json"), None)):
                try:
                    with open(path, encoding="utf-8") as fh:
                        data = json.load(fh)
                except (OSError, ValueError):
                    continue                    # FT Manager's words were not made on this computer: its texts stay English
                found.update(data.get(part, {}) if part else data)
            _words[lang] = found
        return _words[lang]


_theirs = {}


def fueltech(lang):
    """{English text: the same in ``lang``} in FT Manager's own words alone, without this project's over them: what a
    thing is still found by (a search, a formula) where this project says it otherwise."""
    if lang not in _theirs:
        try:
            with open(FUELTECH, encoding="utf-8") as fh:
                _theirs[lang] = json.load(fh).get(lang, {})
        except (OSError, ValueError):
            _theirs[lang] = {}                  # FT Manager's words were not made on this computer
    return _theirs[lang]


def tr(text):
    """A text in the language of this request; the text as it is where there is no translation."""
    if not text or not isinstance(text, str):
        return text
    current = lang()
    if current == "en":
        return text
    return words(current).get(text, text)


def english(make):
    """``make()``, made in English whatever the language of this request."""
    was = lang()
    use("en")
    try:
        return make()
    finally:
        use(was)


class Later(str):
    """A text in English that can be said again in another language: ``make()`` makes it in the language of the moment."""

    def __new__(cls, make):
        text = super().__new__(cls, english(make))
        text.make = make
        return text


def later(make):
    """A text kept for later: ``make()`` in English now, made again in the language of a later request by ``said``."""
    return Later(make)


def reason(error):
    """What an exception says: kept for later if it was made so, else as it says it."""
    told = error.args[0] if len(error.args) == 1 else None
    return told if isinstance(told, Later) else str(error)


def said(value):
    """``value`` in the language of this request: a text kept for later is made again, and so are those in a dict or
    a list (which are made anew) and what an exception says. Anything else is as it is."""
    if isinstance(value, Later):
        made = value.make()
        return said(made) if isinstance(made, Later) else made
    if isinstance(value, BaseException):
        return said(reason(value))
    if isinstance(value, dict):
        return {key: said(item) for key, item in value.items()}
    if isinstance(value, list):
        return [said(item) for item in value]
    return value
