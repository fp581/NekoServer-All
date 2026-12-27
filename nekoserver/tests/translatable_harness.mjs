/* Runs the "words for people" block of a page script (dashboard/app.js or
   setup-gui/setup.js) by itself: a copy of the block with one export line added is imported
   as a module, from a private temporary folder, removed afterwards. argv[2]: the
   script, from the nekoserver folder; argv[3]: a JSON list of calls, [name, ...arguments];
   argv[4], when given: the writing direction to run it with, in place of the block's own (a right-to-left page, before there is one).
   A call's argument {"technical": v} or {"given": v} is passed as technical(v) or
   asGiven(v); showLanguage is given a stand-in root and answers its lang and dir. The
   answers are printed as a JSON list in the same order. */
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const START = '/* ---------- words for people ----------';
const END = '/* ---------- end of words for people ---------- */';
const [script, calls, direction] = process.argv.slice(2);
const source = readFileSync(new URL('../' + script, import.meta.url), 'utf8');
let block = source.slice(source.indexOf(START), source.indexOf(END));
if (direction) {
  block = block.replace("const DIRECTION = 'ltr';", 'const DIRECTION = ' + JSON.stringify(direction) + ';');
}
const folder = mkdtempSync(join(tmpdir(), 'neko-words-'));
let words;
try {
  const copy = join(folder, 'words.mjs');
  const offered = 'LOCALE, DIRECTION, showLanguage, technical, asGiven, filled, counted, listed';
  writeFileSync(copy, block + '\nexport { ' + offered + ' };\n', { mode: 0o600 });
  words = await import(pathToFileURL(copy).href);
} finally {
  rmSync(folder, { recursive: true, force: true });
}

function argument(value) {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    if ('technical' in value) return words.technical(value.technical);
    if ('given' in value) return words.asGiven(value.given);
    return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, argument(v)]));
  }
  return Array.isArray(value) ? value.map(argument) : value;
}

function answer([name, ...args]) {
  if (name === 'showLanguage') {
    const root = { lang: 'xx', dir: 'xx' };
    words.showLanguage(root);
    return root;
  }
  if (name === 'LOCALE' || name === 'DIRECTION') return words[name];
  return words[name](...args.map(argument));
}

process.stdout.write(JSON.stringify(JSON.parse(calls).map(answer)));
