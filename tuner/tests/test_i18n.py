"""The page in Spanish and Portuguese: every text of ours has its translations, and the program answers the page in
its language (FT Manager's own words included) while everything else is still answered in English."""
import ast
import glob
import html.parser
import json
import os
import re
import tempfile
import unittest
import urllib.request

from fttune import catalog, i18n, screens
from fttune.prefs import Prefs
from fttune.server import serve
from fttune.session import Session

from tests.test_session import SAMPLE

PACKAGE = os.path.dirname(os.path.abspath(i18n.__file__))
WEB = os.path.join(PACKAGE, "web")
THERE = os.path.exists(SAMPLE) and screens.data() is not None and os.path.exists(i18n.FUELTECH)
JS_TEXT = re.compile(r"""\bt\(\s*('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\$]|\\.|\$(?!\{))*`)""")
PRINTF = re.compile(r"%(?:\([^)]*\))?[#0\- +]*\d*(?:\.\d+)?[sdifgeExXroc]")
NAMED = re.compile(r"\{(\w+)\}")


def ours(lang):
    with open(os.path.join(i18n.OURS, lang + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


def js_literal(quoted):
    """A JavaScript string literal as the program reads it."""
    body = quoted[1:-1]
    body = re.sub(r"\\u\{([0-9a-fA-F]+)\}", lambda m: chr(int(m.group(1), 16)), body)
    body = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), body)
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)


def python_texts():
    """{text: where} of every tr("...") in the program, and every string the program has (for what is still used)."""
    asked, every = {}, set()
    for path in glob.glob(os.path.join(PACKAGE, "*.py")):
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                every.add(node.value)
            if isinstance(node, ast.Call) and node.args and (getattr(node.func, "id", None) == "tr" or getattr(node.func, "attr", None) == "tr"):
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    asked[first.value] = "%s:%d" % (os.path.basename(path), node.lineno)
    return asked, every


def page_texts():
    """{text: where} of every t('...') of the page's code, and every string literal it has."""
    asked, every = {}, set()
    for path in glob.glob(os.path.join(WEB, "*.js")):
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        for number, line in enumerate(source.split("\n"), 1):
            for found in JS_TEXT.finditer(line):
                asked[js_literal(found.group(1))] = "%s:%d" % (os.path.basename(path), number)
        for quoted in re.findall(r"""'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`""", source):
            every.add(js_literal(quoted))
    return asked, every


class FixedTexts(html.parser.HTMLParser):
    """The texts of index.html the page says in its language (i18n.js sayFixed): text and three attributes in the body,
    not inside kbd, script, style or an element marked translate="no"."""
    VOID = {"input", "meta", "link", "br", "img", "hr", "source", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.body, self.found = [], False, {}

    def _alone(self):
        return any(tag in ("kbd", "script", "style") or attrs.get("translate") == "no" for tag, attrs in self.stack)

    def _attributes(self, tag, attrs):
        if tag == "body":
            self.body = True
        if self.body and not self._alone() and dict(attrs).get("translate") != "no":
            for name, value in attrs:
                if name in ("title", "aria-label", "placeholder") and value and _worded(value):
                    self.found[value.strip()] = "index.html:%d" % self.getpos()[0]

    def handle_starttag(self, tag, attrs):
        self._attributes(tag, attrs)
        if tag not in self.VOID:
            self.stack.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self._attributes(tag, attrs)

    def handle_endtag(self, tag):
        while self.stack:
            if self.stack.pop()[0] == tag:
                break

    def handle_data(self, data):
        if self.body and data.strip() and not self._alone() and _worded(data):
            self.found[data.strip()] = "index.html:%d" % self.getpos()[0]


def _worded(text):
    return sum(1 for char in text if char.isalpha()) >= 2


def fixed_texts():
    parser = FixedTexts()
    with open(os.path.join(WEB, "index.html"), encoding="utf-8") as fh:
        parser.feed(fh.read())
    return parser.found


class DictionaryTest(unittest.TestCase):
    """lang/es.json and lang/pt.json: one translation for every text of ours, keeping its placeholders."""

    @classmethod
    def setUpClass(cls):
        cls.words = {lang: ours(lang) for lang in ("es", "pt")}
        cls.python, cls.python_every = python_texts()
        cls.page, cls.page_every = page_texts()
        cls.fixed = fixed_texts()

    def test_both_languages_have_the_same_texts_and_every_one_is_a_translation(self):
        self.assertEqual(sorted(set(self.words["es"]) ^ set(self.words["pt"])), [])
        for lang, words in self.words.items():
            empty = [key for key, value in words.items() if not isinstance(value, str) or not value.strip()]
            self.assertEqual(empty, [], lang)

    def test_every_text_of_the_program_and_of_the_page_has_its_translations(self):
        for asked in (self.python, self.page, self.fixed):
            for lang, words in self.words.items():
                missing = ["%s %r" % (where, text) for text, where in sorted(asked.items(), key=lambda pair: pair[1]) if text not in words]
                self.assertEqual(missing, [], "%s: texts without a translation" % lang)

    def test_a_translation_keeps_the_placeholders_of_its_text(self):
        for lang, words in self.words.items():
            wrong = [key for key, value in words.items()
                     if sorted(NAMED.findall(key)) != sorted(NAMED.findall(value)) or PRINTF.findall(key) != PRINTF.findall(value)]
            self.assertEqual(wrong, [], lang)

    def test_no_translation_is_left_over_from_a_text_that_is_gone(self):
        if not os.path.exists(os.path.join(catalog.DATA, "names.json")):
            self.skipTest("the names read out of FT Manager are not here")
        used = self.python_every | self.page_every | set(self.page) | set(self.fixed)    # (a t() inside a `${...}` is no literal of its own)
        used |= {catalog._group_title(group["name"]) for group in catalog.fueltech_names()["groups"]}  # its menus, "menu" left out
        gone = sorted(key for key in self.words["es"] if key not in used)
        self.assertEqual(gone, [])


@unittest.skipUnless(THERE, "FT Manager's sample maps or the data read out of it (screens.json, texts.json) are not here")
class LanguageOverHttpTest(unittest.TestCase):
    """The page says its language; the program answers it in that language, and anything else in English."""

    def setUp(self):
        self.session = Session(prefs=Prefs(os.path.join(tempfile.mkdtemp(), "prefs.json")))
        self.addCleanup(self.session.close)
        self.session.open_file(SAMPLE)
        server = serve(self.session, port=0)
        self.addCleanup(server.shutdown)
        self.base = "http://127.0.0.1:%d" % server.server_address[1]

    def get(self, path, lang=None):
        request = urllib.request.Request(self.base + path, headers={"X-Language": lang} if lang else {})
        with urllib.request.urlopen(request, timeout=10) as reply:
            return json.loads(reply.read())

    def test_the_list_tables_and_channels_come_in_the_language_asked_for(self):
        english, portuguese = self.get("/api/state"), self.get("/api/state", "pt")
        self.assertEqual((english["menu"][0]["id"], english["menu"][0]["name"]), ("Main", "Main"))
        self.assertEqual((portuguese["menu"][0]["id"], portuguese["menu"][0]["name"]), ("Main", "Principal"))
        titles = lambda state: {table["parameter"]: table["title"] for table in state["tables"]}
        self.assertEqual((titles(english)[42], titles(portuguese)[42]),
                         ("Main fuel table A (by MAP)", "Tabela principal de injeção A (por MAP)"))
        channels = lambda lang: {channel["key"]: channel["label"] for channel in self.get("/api/channels", lang)}
        # FT Manager's name for a channel, and its own Spanish; the engine's temperature is spelled out here as FT
        # Manager spells out the air's, in words FT Manager has itself
        self.assertEqual((channels(None)["AirTempIndex"], channels(None)["EngineTempIndex"]), ("Air temperature", "Engine temperature"))
        self.assertEqual(channels("es")["EngineTempIndex"], i18n.fueltech("es")["Engine temperature"])
        self.assertEqual((channels("pt")["EngineTempIndex"], channels("pt")["AirTempIndex"]), ("Temperatura do motor", "Temperatura do ar"))
        # what is off says why in the language asked for, and English to anything that does not ask
        why = lambda state: next(table["why"] for table in state["tables"] if table["parameter"] == 47)
        self.assertEqual(why(english), "Not in use with this tune: Main map load is MAP.")
        self.assertEqual(why(portuguese), "Não está em uso neste mapa (Carga do mapa principal: MAP).")
        self.assertEqual(why(self.get("/api/state")), why(english))

    def test_a_page_says_fueltechs_own_words_and_help_in_the_language_asked_for(self):
        fueltech = i18n.words("pt")
        english, portuguese = self.get("/api/page?entry=nodeFuncIdle"), self.get("/api/page?entry=nodeFuncIdle", "pt")
        self.assertEqual(english["name"], "Idle speed control")
        self.assertEqual(portuguese["name"], fueltech["Idle speed control"])
        with open(os.path.join(catalog.DATA, "help_pt.json"), encoding="utf-8") as fh:
            help_pt = json.load(fh)["features"]
        item = screens.data()["items"]["nodeFuncIdle"]
        self.assertEqual(portuguese["help"], help_pt[item]["text"])
        self.assertNotEqual(portuguese["help"], english["help"])
        labels = lambda page: [row["label"] for block in page["blocks"] for row in block["rows"]]
        self.assertEqual(len(labels(english)), len(labels(portuguese)))
        self.assertTrue(any(fueltech.get(label) in labels(portuguese) for label in labels(english)))

    def test_a_language_not_known_here_is_answered_in_english(self):
        self.assertEqual(self.get("/api/state", "de")["menu"][0]["name"], "Main")


if __name__ == "__main__":
    unittest.main()
