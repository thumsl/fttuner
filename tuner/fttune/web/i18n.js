// fttune, part of the page
// The language the page is shown in: English, Spanish or Brazilian Portuguese. Everything is written in English and
// an English text is its own key: lang/es.json and lang/pt.json say each text of the page (and of the program behind
// it, which reads the same files) in the other two. The program says FT Manager's own names in the page's language
// itself: every request says which one (core.js).

export const LANGUAGES = [['en', 'English'], ['es', 'Español'], ['pt', 'Português']];

let current = 'en';
let words = {};

export const lang = () => current;

/** The language to show: the one chosen in the preferences, else the system's, else English. */
export function choose(chosen) {
  const known = (code) => LANGUAGES.some(([one]) => one === code);
  if (known(chosen)) return chosen;
  for (const tag of navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || 'en']) {
    const code = String(tag).toLowerCase().split('-')[0];
    if (known(code)) return code;
  }
  return 'en';
}

/** The system's language, for the preferences to say what "System" stands for. */
export const systemLanguage = () => choose(null);

/** A text of the page in its language; {name} in it is filled in from ``values``. */
export function t(text, values) {
  const said = Object.prototype.hasOwnProperty.call(words, text) ? words[text] : text;
  return values ? said.replace(/\{(\w+)\}/g, (whole, name) => (name in values ? String(values[name]) : whole)) : said;
}

// what index.html says itself: its texts and these attributes; not inside an element marked translate="no", nor keys
const SAID_IN = ['title', 'aria-label', 'placeholder'];
const LEFT_ALONE = 'kbd, script, style, [translate="no"]';

function sayFixed(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => (node.parentElement && node.parentElement.closest(LEFT_ALONE) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.nodeValue.trim();
    if (text && t(text) !== text) node.nodeValue = node.nodeValue.replace(text, t(text));
  }
  for (const element of root.querySelectorAll(SAID_IN.map((name) => `[${name}]`).join(','))) {
    if (element.closest(LEFT_ALONE)) continue;
    for (const name of SAID_IN) {
      const text = element.getAttribute(name);
      if (text && t(text.trim()) !== text.trim()) element.setAttribute(name, t(text.trim()));
    }
  }
}

/** Take a language on, before anything is drawn: its words, and the texts of index.html said in it. */
export async function useLanguage(code) {
  current = code;
  words = {};
  if (code !== 'en') {
    try {
      const reply = await fetch(`lang/${code}.json`, { cache: 'no-store' });
      if (reply.ok) words = await reply.json();
    } catch { /* not reachable: the page stays in English */ }
  }
  document.documentElement.lang = code === 'pt' ? 'pt-BR' : code;
  sayFixed(document.body);
}
