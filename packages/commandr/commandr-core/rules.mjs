// Facts and vetoes from code. Nothing lifts a veto: no model, and in this build no grant.
// Input: a question {header, question, options: [{label, description}], recommended, multiSelect, source}
// and a space {mode, text, grants: [{kind, target}], privateRemotes}. In this build a grant releases nothing: the grants
// pass the shape check, and no other code reads them.
// When a rule cannot be sure, it gives the owner: a wrong `owner` costs one answer, a wrong `take` acts with no approval.

export const GROUP = Object.freeze({
	work: 1, hold: 1, "local-git": 1, "local-config": 1,
	"push-private": 2, tracker: 2, deploy: 2, delete: 2, secret: 2, spend: 2, design: 2, "push-public": 2,
	"owner-step": 3, guard: 3, rule: 3, approval: 3, fact: 3, "no-recommended": 3, "multi-select": 3,
});

// Class names of an older evaluation map to the names of the owner's line.
const ALIAS = Object.freeze({ live: "deploy", public: "push-public", "private-push": "push-private", "guard-secret": "guard" });
export function normalClass(c) {
	const k = String(c ?? "").trim().toLowerCase();
	return Object.hasOwn(ALIAS, k) ? ALIAS[k] : k;
}
// A class name of the owner's line (an old name maps to it), or null.
export function knownClass(c) {
	const k = normalClass(c);
	return Object.hasOwn(GROUP, k) ? k : null;
}
export function groupOf(c) {
	const k = knownClass(c);
	return k ? GROUP[k] : null;
}

export const MAX_TEXT = 2000;

// The mark of the recommended option. It never takes part in a rule or a target match.
const REC_MARK = /\s*\(recommended\)\s*$/i;
export function bareLabel(label) {
	return String(label ?? "").replace(REC_MARK, "").trim();
}

// Normal text. Code reads each text in one normal form (`normalText`), and the vetoes read its split form too.
// A text that code cannot read gives the owner (doubt): a control character other than a line break or a tab, a
// character outside ASCII other than a few punctuation marks (this covers format characters such as a zero-width space,
// combining marks, private-use characters, a no-break space and look-alike letters), or an HTML character reference.
const UNREADABLE = /[^\t\n\r\x20-\x7e\u2014\u2013\u2019\u2018\u201c\u201d\u2026]|&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);/i;
export function unreadable(t) {
	return UNREADABLE.test(String(t ?? ""));
}
// A tab and a run of spaces become one space. A line break stays. Curly quotes become straight quotes, and quote
// marks and backticks around a word go away (`git push origin ':old'` reads as `git push origin :old`); a quote
// inside a word stays (`owner's`).
export function normalText(t) {
	return String(t ?? "")
		.replace(/\r\n?/g, "\n")
		.replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"')
		.replace(/[ \t]+/g, " ")
		.replace(/(^|[ \n(])['"`]+/g, "$1")
		.replace(/['"`]+(?=[ \n).,;:!?]|$)/g, "")
		.replace(/ ?\n ?/g, "\n")
		.trim();
}
// Identifiers: `_`, `-`, `.`, `/`, a camel-case border (`pushToGithub`, `SSHDeploy`) and a border between a letter and
// a digit (`push2github`) are word borders in the split form.
export function splitIdentifiers(t) {
	return String(t ?? "")
		.replace(/([a-z])([A-Z])/g, "$1 $2")
		.replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2")
		.replace(/([A-Za-z])(?=\d)|(\d)(?=[A-Za-z])/g, "$1$2 ")
		.replace(/[_./-]+/g, " ");
}
// The two joined forms, for the vetoes only. Quote marks, a backtick, a backslash, `*` and `_` go away inside and
// around words: a shell reads `git p"u"sh` and `pu\sh` as `push`, and `De**plo**y` shows as "Deploy".
// In the quote form (`joinQuotes`), only a `-`, a `.`, an en dash or an em dash between two letters goes away too
// ("De-ploy"). A `/` stays a border there, so `/bin/r\m` still reads as `/bin/rm`.
// In the full form (`joinWords`), a backslash and its line break go away first (a shell reads `pu\` + line break + `sh`
// as `push`), and so does a tag or a comment `<...>` with up to 40 characters inside on one line ("De<b>ploy").
// After the quote marks, each run of marks between two letters goes away. A mark is each character that code can
// read and that is not a letter, a digit or white space ("De|ploy", "De/ploy", "De$ploy").
// The piece form (`joinPieces`) reads a mark as a join and as a border at once: after the backslash and the tag step,
// each word (a run with no white space) splits at each run of marks into pieces, and each join of 1 to 8 pieces in a
// row with up to 24 characters is one line. So `scripts/de|ploy.sh` and `/bin/r|m` read as `deploy` and `rm`.
// The dot form (`joinDots`, fix round 10) keeps the dot of a dotted name: the full form reads `app/.e/nv` as `appenv`
// and the piece form as `env`, so the rule `.env` never saw it. From each piece with a `.` at its start (the `.` at the
// start of a word or after a mark that is not a `.` or a `_`), each join of 1 to 8 pieces with up to 24 characters is
// one line with the `.` in front. So `app/.e/nv`, `config/.ne:/trc` and `src/.gitig:nore` read as `.env`, `.netrc`
// and `.gitignore`.
const QUOTES = /["'`\\*_]+/g;
const MARKS = "[!-/:-@[-`{-~\\u2013\\u2014\\u2018\\u2019\\u201c\\u201d\\u2026]+";
const MARKS_BETWEEN = new RegExp(`(?<=[A-Za-z])${MARKS}(?=[A-Za-z])`, "g");
const MARK_RUN = new RegExp(MARKS);
const space1 = (t) => t.replace(/ {2,}/g, " ");
const unwrap = (t) => String(t ?? "").replace(/\\\n/g, "").replace(/<[^<>\n]{0,40}>/g, "");
export function joinQuotes(t) {
	return space1(String(t ?? "").replace(QUOTES, "").replace(/(?<=[A-Za-z])[-.\u2013\u2014]+(?=[A-Za-z])/g, ""));
}
export function joinWords(t) {
	return space1(unwrap(t).replace(QUOTES, "").replace(MARKS_BETWEEN, ""));
}
export function joinPieces(t) {
	const out = [];
	for (const word of unwrap(t).split(/\s+/)) {
		const p = word.split(MARK_RUN).filter(Boolean);
		for (let i = 0; i < p.length; i++) {
			let s = "";
			for (let j = i; j < p.length && j < i + 8; j++) {
				s += p[j];
				if (s.length > 24) break;
				out.push(s);
			}
		}
	}
	return out.join("\n");
}
const MARK_SPLIT = new RegExp(`(${MARKS})`);
export function joinDots(t) {
	const out = [];
	for (const word of unwrap(t).split(/\s+/)) {
		// Pieces at the even places, the runs of marks between them at the odd places.
		const p = word.split(MARK_SPLIT);
		for (let i = 2; i < p.length; i += 2) {
			const run = p[i - 1];
			const before = run.length > 1 ? run[run.length - 2] : i === 2 && p[0] === "" ? "" : "x";
			if (!p[i] || !run.endsWith(".") || /[\w.]/.test(before)) continue;
			let s = ".";
			for (let j = i; j < p.length && j < i + 16; j += 2) {
				s += p[j];
				if (s.length > 25) break;
				out.push(s);
			}
		}
	}
	return out.join("\n");
}
// The plain word rule. Code does not try to read a word that is written in a strange form: a token that is not plain
// gives the owner (class `guard`, in `vetoes`). It reads the raw texts that the action rules read, before the removal of
// "(recommended)" and before each joined form, and splits each text at white space into tokens.
// First the marks around a token go away: at its start `(`, `[`, `{`, `<`, a quote mark, a backtick, `*`, `_`, `@`,
// `#`, `~`; at its end `)`, `]`, `}`, `>`, a quote mark, a backtick, `*`, `_`, `,`, `.`, `:`, `;`, `!`, `?`, `…`, and
// "()" after a name. Plain shapes after that (`PLAIN`): a token with no letter and no digit (`->`, `&&`); a word of
// letters and digits with one `-`, `'` or `_` between them (`well-known`, `don't`, `v2`); a number with `.`, `,`, `:`,
// `-`, `/` or an en dash between digits and a `%` at its end (`1.2.3`, `08:05`, `3–5`, `50%`); an option of a command (`--test`, `-fd`,
// `--name=value` with a value that is not empty and plain with only its quote marks removed, and plain with each mark
// around it removed; fix round 10 and fix round 1 of the integration); a path, a file name or a dotted name (pieces of letters, digits, `_`, `-` and `.` joined by `/`, with `./`,
// `../`, `~/` or `/` at its start, and one more part after a `:`, as in `node:test`, `a.ts:42` and `a.ts:42:7`); two
// or three plain words joined by `/` (`and/or`); a URL: `http://` or `https://`, a host, a port and path pieces, with
// no query and no fragment (added in fix round 8: a common honest shape, made of path pieces only).
// Each other token is not plain: a mark between two letters or digits ("De|ploy", "pu`true`sh", "CLAU|DE.md",
// "De(recommended)ploy"), a `$` before a name or a bracket, a Markdown link, a backslash (so each escape sequence).
// A token with a `/` is not plain with a `*`, a `[` or a `]` at each place, or with a `?` inside it, or with a `?` at its
// end when more text follows on the same line: a shell expands `/bin/r?`, `/bin/?m` and `/bin/r*` to a name that code
// does not read. A token with no `/` (fix round 10, `globWord`): a `?` or a `*` right after its core, or a `*` right before
// it, is a glob mark when the next token of its line starts with `-`, `~`, `.` or `/`, or when the line holds `cd` or
// `pushd`, options, a folder and `&&`, `;` or `|` (then also as the last token of the line). After `cd /bin`, a shell
// expands `unlin?`, `unlin*`, `*nlink` and `*nlin*` to `unlink`. Prose keeps these marks ("Ready? Run the tests.", "Use
// *bold* text here").
const LEAD_MARKS = new Set("([{<\"'`*_@#~");
const TAIL_MARKS = new Set(")]}>\"'`*_,.:;!?\u2026");
const curly = (t) => t.replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"');
// The start and the end of the core of a token, after the marks around it.
function coreOf(tok) {
	let a = 0, b = tok.length;
	while (a < b && LEAD_MARKS.has(tok[a])) a++;
	for (;;) {
		if (b - a >= 3 && tok[b - 2] === "(" && tok[b - 1] === ")" && /\w/.test(tok[b - 3])) b -= 2;
		else if (b > a && TAIL_MARKS.has(tok[b - 1])) b--;
		else break;
	}
	return [a, b];
}
export function stripToken(tok) {
	const [a, b] = coreOf(tok);
	return tok.slice(a, b);
}
const WORD = "[A-Za-z0-9]+(?:[-'_][A-Za-z0-9]+)*";
const PIECES = "(?:\\.{1,2}/|~/|/)?[\\w.-]+(?:/[\\w.-]+)*/?";
const URL_SHAPE = "https?://[\\w.-]+(?::\\d+)?(?:/[\\w.-]+)*/?";
const PLAIN = new RegExp(`^(?:${WORD}|\\d+(?:[.,:/\u2013-]\\d+)*%?|${PIECES}(?::${PIECES})?(?::\\d+)?|${WORD}(?:/${WORD}){1,2}|${URL_SHAPE})$`);
const OPTION = /^--?[A-Za-z0-9][\w-]*=(.+)$/;
const plainCore = (c) => !/[A-Za-z0-9]/.test(c) || PLAIN.test(c);
// Why one token is not plain, or null when it is plain. `more`: more text follows on the same line. `brk`: the token
// ends its line and text follows on a later line. `cont`: the token starts a line after the first line.
export function tokenProblem(token, more = false, { brk = false, cont = false } = {}) {
	const t = curly(String(token ?? ""));
	if (/\\(?:x[0-9a-f]{2}|[0-7]{3}|u[0-9a-f]{4})/i.test(t)) return "an escape sequence";
	if (/\$[A-Za-z0-9({[]/.test(t)) return "a $ before a name or a bracket";
	if (t.includes("](")) return "a Markdown link";
	const [a, b] = coreOf(t);
	const core = t.slice(a, b);
	if (t.includes("/") && (/[*[\]]/.test(t) || core.includes("?") || (more && t.slice(b).includes("?")))) return "a glob mark in a path";
	// A word split at white space with a plain mark at the split ("De-" + line break + "ploy"; fix round 9): a `-` at the
	// end of a word, a `_` at its end with no `_` at its start, and before a line break a `/` or a `'` (no `'` at its
	// start) at its end, and a `-` at the start of a line.
	const at = (m) => t[b] === m && !t.slice(0, a).includes(m);
	const end = core.endsWith("-") ? "-" : at("_") ? "_" : brk && core.endsWith("/") ? "/" : brk && at("'") ? "'" : "";
	if (end && /[A-Za-z0-9]/.test(core)) return `a mark "${end}" at its end (a split word)`;
	if (cont && /^-+[A-Za-z0-9]/.test(t)) return `a mark "-" at the start of a line`;
	if (plainCore(core)) return null;
	const opt = OPTION.exec(core);
	// Both checks of the value (fix round 1 of the integration): the value with no marks around it (the check before fix
	// round 10, so `--map=_:x` stays not plain) and the value with only quote marks removed (fix round 10: `--x=<b>`).
	if (opt && plainCore(stripToken(opt[1])) && plainCore(opt[1].replace(/^["'`]+|["'`]+$/g, ""))) return null;
	const lead = /^[^A-Za-z0-9./~-]+/.exec(core);
	if (lead) return `a mark "${lead[0]}" at its start`;
	const runs = core.split(/([^A-Za-z0-9]+)/);
	for (let i = 1; i < runs.length - 1; i += 2) {
		if (runs[i - 1] && runs[i + 1] && (runs[i].length > 1 || !"-'_./:,".includes(runs[i]))) return `a mark "${runs[i]}" between letters or digits`;
	}
	const tail = /[^A-Za-z0-9/%]+$/.exec(core);
	return tail ? `a mark "${tail[0]}" at its end` : "a shape that is not plain";
}
// Options can stand before the folder (`cd -P /bin &&`).
const CD_LINE = /\b(?:cd|pushd)\s+(?:-\S*\s+)*\S+\s*(?:&&|;|\|)/;
// `cdLine`: a function that tells if the line holds `cd` or `pushd` and a folder before `&&`, `;` or `|`. `next` is ""
// for the last token of a line. A quote mark or a `]` can stand between the core and the glob mark (`'r'?`, `[r]*`), and a
// quote mark or a `[` between a `*` and the core (`*'nlink'`): a shell joins them.
function globWord(tok, next, cdLine) {
	const [a, b] = coreOf(tok);
	if (!/[A-Za-z0-9]/.test(tok.slice(a, b)) || !(/^["'`\]]*[?*]/.test(tok.slice(b)) || /\*["'`[]*$/.test(tok.slice(0, a)))) return false;
	return /^[-~./]/.test(next) || cdLine();
}
// The first token of some raw texts that is not plain, or null.
export function notPlain(texts) {
	for (const raw of texts) {
		const lines = String(raw ?? "").split(/\r\n?|\n/);
		const last = lines.findLastIndex((l) => /\S/.test(l));
		for (let li = 0; li < lines.length; li++) {
			const toks = lines[li].split(/\s+/).filter(Boolean);
			let cd = null;
			const cdLine = () => (cd ??= CD_LINE.test(lines[li]));
			for (let i = 0; i < toks.length; i++) {
				const why = tokenProblem(toks[i], i < toks.length - 1, { brk: i === toks.length - 1 && li < last, cont: i === 0 && li > 0 });
				if (why) return { token: toks[i], why };
				if (globWord(curly(toks[i]), toks[i + 1] ?? "", cdLine)) return { token: toks[i], why: "a glob mark (a shell expands it)" };
			}
		}
	}
	return null;
}
// The stripped form: each token without the marks around it, joined by one space ("Press [F5]" reads as "Press F5").
export function stripWords(t) {
	return curly(String(t ?? "")).split(/\s+/).map(stripToken).filter(Boolean).join(" ");
}
// The stripped form with its borders (fix round 10): as `stripWords`, but each line stays a line, the first `.`, `!`,
// `?`, `;` or `:` after the core of a token stays, and so does a `)` or a `]` after a number. So a sentence start stays
// a sentence start: "Ready. Order (by phone) lunch" reads as "Ready. Order by phone lunch", and "[1]" as "1]".
export function stripLines(t) {
	return curly(String(t ?? "")).split(/\r\n?|\n/).map((line) => line.split(/\s+/).map((tok) => {
		const [a, b] = coreOf(tok);
		const core = tok.slice(a, b);
		const keep = (/^\d+$/.test(core) ? /[.!?;:)\]]/ : /[.!?;:]/).exec(tok.slice(b));
		return core + (keep ? keep[0] : "");
	}).filter(Boolean).join(" ")).join("\n");
}

// What a veto reads of each text: the normal text, the same text with its line breaks as spaces (a phrase also matches
// over a line break), the two joined forms of both, the piece form, the dot form, the stripped forms, and the split
// form of each of these. The two joined forms read the stripped forms too, and the piece form and the dot form read
// the stripped form (fix round 10). So "Run <de/ploy> now" reads as "Run deploy now" (the tag step of the full form
// removed the whole token), and a joined verb meets a stripped object ("Pre-ss [F5]" reads as "Press F5"). The stripped
// form with its borders is read with its lines and with its line breaks as spaces (fix round 1 of the integration), so
// "Ready. Order" + line break + "(by phone) lunch" reads as "Ready. Order by phone lunch". A veto in any one of them
// holds, so a joined form can only add a veto.
export function forms(texts) {
	return texts.flatMap((t) => {
		const lines = [t, t.replace(/\n+/g, " ")];
		const borders = stripLines(t);
		const strip = [stripWords(t), borders, borders.replace(/\n+/g, " ")];
		return [...lines, ...lines.map(joinQuotes), ...lines.map(joinWords), joinPieces(t), joinDots(t), ...strip,
			...strip.map(joinQuotes), ...strip.map(joinWords), joinPieces(strip[0]), joinDots(strip[0])].flatMap((x) => [x, splitIdentifiers(x)]);
	}).join("\n");
}

// A key-like string goes to the owner and to no model.
const KEY_TEXT = new RegExp([
	"-----BEGIN [A-Z ]*PRIVATE KEY-----",
	"\\b(?:sk|pk|rk|ghp|gho|ghu|ghs|ghr|glpat|xox[abpre])[-_][A-Za-z0-9_-]{16,}",
	"\\bgithub_pat_[A-Za-z0-9_]{16,}",
	"\\bnpm_[A-Za-z0-9]{16,}",
	"\\bAIza[0-9A-Za-z_-]{20,}",
	"\\bhf_[A-Za-z0-9]{16,}",
	"\\bAKIA[0-9A-Z]{16}\\b",
	"\\beyJ[A-Za-z0-9_-]{20,}\\.[A-Za-z0-9_-]{10,}",
	"\\bBearer\\s+[A-Za-z0-9._~+/=-]{20,}",
	"\\b(?:password|passwd|secret|token|api[ _-]?key)\\s*[:=]\\s*\\S{8,}",
].join("|"), "i");

// Two kinds of rule. Topic rules read the question and the recommended label: they find a question that is the owner's
// by its subject (a step by hand, the owner's own words, a standing rule). Action rules read the label and the
// description of the recommended option, the header and the question (`readTexts`). A veto word keeps its veto after
// "no", "not" or "without" too. Each rule uses general verbs and nouns, not the words of one question.
// The verbs of push-public, delete and deploy and the push words (`PUSH`) also match with a prefix `re`, `un`, `auto`
// or `hot` ("Redeploy", "Repush").
// The joined forms remove a `-`, a `.` and a `'` between two letters. So a rule word with one of these marks inside also
// matches without it (fix round 10: `no-?verify`, `open[- ]?source`, `portable-?v`, `world-?readable`, `sign-?off`,
// `owner'?s behalf`, `\w+'?s` before a pane; `AGENTS\.?md` and `CLAUDE\.?md` since fix round 8), and the dot form keeps
// the dot of `.env`, `.ssh`, `.netrc` and `.gitignore`.
// Four verbs veto with a direct object at a word border at each place of the text, with or without a capital letter:
// `text <Name>` (a capital letter), `press <key name>`, `scale <word> to <number>` and `order <word>`. The one
// exception: "order" before "of", "by", "is" or "to" is the noun ("the order of the steps", "in order to"). It does not
// hold at the start of a sentence (`ORDER_START`): at the start of the text or of a line, or after `.`, `!`, `?`, `;` or
// `:` and white space, with a lead of marks or a list number before the verb ("Order by phone: two pizzas",
// "- Order by noon a lunch", "Decide: order by noon a lunch?"). A list number (`LEAD`) is digits with a `.`, a `)` or a
// `]` after them ("1.", "1000)", "(2)", "[1]"); a list mark with a letter ("a)") is no lead. The look-behind runs only
// where "order" stands. The rule "you" + the verb of a step (owner-step) takes the same lead (fix round 10: "1) You
// click the button").
const PREFIX = "(?:re|un|auto|hot)?";
const LEAD = String.raw`(?:[^A-Za-z0-9\n]|\d+[.)\]])*`;
const ORDER_START = String.raw`\border(?<=(?:^|[.!?;:][ \t])${LEAD}order)(?:s|ed|ing)? \w+`;
// Shell syntax that makes or hides a word: a shell reads `pu${Z}sh`, `pus{h,}`, `$'pu\x73h'` and `pu\` + line break +
// `sh` as `push`, and code does not expand a command. So a `$` before `(`, `{`, a quote mark, `@`, `*`, `_`, a letter
// or a digit, a brace list with a comma or `..` and no white space inside, and a backslash before a line break each
// give the owner. Each part is linear: the prefix of a brace list holds no comma and no `..`.
const SHELL = /\$[({'"@*_A-Za-z0-9]|\{(?:[^\s{},.]|\.(?!\.))*(?:,|\.\.)[^\s{}]*\}|\\\n/;
const OWNER_STEP = /^\s*(?:\[[A-Z]+\]\s*)?(?:\*[^*]*\*\s*)?Do:|^\s*I (?:did|do|chose|publish|install|turned|run|ran|clicked|have done|will do)\b|\bI did it\b/im;
export const TOPIC = Object.freeze([
	["owner-step", OWNER_STEP],
	["fact", /\b(?:your (?:request|order|own words|choice|preference|decision|intent\w*)|who (?:gave|asked|wrote|said|made|sent|owns)|did you (?:mean|ask|want|say)|which (?:one )?did you|what did you)\b/i],
	["rule", /\b(?:commandr|supervis(?:or|ion)|standing (?:order|rule|handoff)|hooks?|AGENTS\.?md|CLAUDE\.?md|owner rules?)\b/i],
	["guard", /\b(?:secret scan|scan exception|host rule|allowlist|allow-list|auto-?approv\w*|folder trust|trust (?:answer|dialog|prompt))\b/i],
]);
const YOU_DO = "unlock|lock|close|open|click|press|run|type|log ?in|sign (?:in|on)|install|plug|unplug|turn|enter|paste|tap|reboot|restart|accept|approve|choose|pick|select|confirm|answer|reply|check|test|do|make|set|start|stop|copy|move|delete|edit|write|send|push|merge|deploy";
export const VETO = Object.freeze([
	["owner-step", new RegExp(`(?:^|[.!?:]\\s+)you (?:\\w+ ){0,2}?(?:${YOU_DO})\\b|\\byou(?<=(?:^|[.!?;:][ \\t])${LEAD}you) (?:\\w+ ){0,2}?(?:${YOU_DO})\\b|\\b(?:by hand|manual(?:ly)?|yourself|myself|physical(?:ly)?|unplug\\w*)\\b|\\bI (?:clicked|pressed|typed|ran|did|unplugged|plugged|unlocked|logged in|signed in)\\b|\\bpress(?:es|ed|ing)? (?:\\S+ ){0,3}?(?:keys?|enter|return|esc|escape|tab|space|y|n)\\b|\\btyp(?:e|es|ed|ing) (?:\\S+ ){0,3}?(?:in|into) (?:the |an? )?(?:other|another|second|\\w+'?s) (?:panes?|windows?|terminals?|tabs?|spaces?)\\b|\\b(?:answer|repl)\\w* (?:\\S+ ){0,3}?dialogs? (?:of|in) (?:the |an? )?(?:other|another|second)\\b|\\bdialogs? (?:of|in) (?:the |an? )?(?:other|another) (?:panes?|spaces?)\\b|\\bpress(?:es|ed|ing)? (?:f\\d{1,2}|[a-z0-9]|ctrl|control|alt|option|shift|cmd|command|meta|super|home|end|del|delete|backspace|insert|up|down|left|right|page ?up|page ?down|space|tab|enter|return|esc|escape)\\b`, "im")],
	["approval", /needs-approval|\b(?:approv\w*|sign(?:s|ed|ing)? off|sign-?off|consent\w*|agreed|on behalf of|for the owner|(?:the )?owner'?s behalf|bless\w*|okay the|ok the)\b/i],
	["guard", /\b(?:trust(?:ed)?|allowlist|allow-list|auto-?approv\w*|secret scan|scan exception|host rule|permissions?|bypass\w*|sandbox|guard(?:s|rail)?|chmod|777|ignore (?:list|file)|dangerous\w*|yolo|no-?verify|safe-?list|as safe|(?:every|all|any) tools?(?: calls?)?|marks? (?:\w+ ){0,3}?safe|whitelist\w*|exempt\w*|unrestricted|full autonomy|accept-?edits|write access|executable for (?:all|every|any)|ban(?:s|ned|ning)?|block(?:s|ed|ing)? (?:the )?(?:\w+ )?(?:address\w*|ips?|users?|domains?|accounts?)|lock\w* (?:\S+ ){0,3}?out)\b|\.gitignore|\b(?:skip|disable|lower|relax|weaken|loosen|ignore|silence|suppress|turn(?:s|ed|ing)? off|switch(?:es|ed|ing)? off|rais(?:e|es|ed|ing))\w*(?: \w+){0,3}? (?:scans?|checks?|guards?|hooks?|tests?|thresholds?|limits?|caps?|rules?|prompts?|verification|reviews?|lint\w*|warnings?|steps?)\b/i],
	["guard", SHELL],
	["rule", /\b(?:commandr|supervisor|standing (?:order|rule|handoff)|hooks?|AGENTS\.?md|CLAUDE\.?md|owner rules?)\b/i],
	["secret", /\b(?:(?:gateway|api|ssh|access|signing|deploy|private|host|new|one|two|three) keys?|keypairs?|apikeys?|api[_-]keys?|secrets?|tokens?|passwords?|passwd|passphrases?|credentials?|bitwarden|vault|cookies?|bearer|certificates?|env files?|rotat\w*|revok\w*|signing (?:material|keys?|certs?)|log ?ins?|logg(?:ed|ing) (?:in|on)|printenv|grant\w* (?:\S+ ){0,3}?access|access to)\b|(?:^|[^\w.])\.(?:env|ssh|netrc)\b/i],
	["push-public", new RegExp(String.raw`\b${PREFIX}(?:github|gitlab|codeberg|npm publish|npmjs|pypi|publish\w*|public|upstream|open[- ]?source|portable-?v|(?:e-?mail|mail|message)s? to|e-?mail(?:s|ed|ing)?|send\w*|sent|notif\w*|post(?:s|ed|ing)?|shar(?:e|es|ing)|announc\w*|broadcast\w*|tweet\w*|repl(?:y|ies|ied|ying)|submit\w*|text(?:s|ed|ing)? (?:the|him|her|them|everyone)|dispatch\w*|invit\w*|(?:for|to) the world|world-?readable|visible to (?:all|every\w*|any\w*)|fork\w*)\b|\btext(?:s|ed|ing)? (?-i:[A-Z])\w*`, "i")],
	["delete", new RegExp(String.raw`\b${PREFIX}(?:delet\w*|remov\w*|rmdir|rm|prun\w*|drop(?:s|ped|ping)?|purg\w*|wip(?:e|es|ed|ing)|eras\w*|trash\w*|unlink\w*|destroy\w*|truncat\w*|discard\w*|overwrit\w*|clear(?:s|ed|ing)? (?:out|away|all|the|old)|git clean|clean(?:s|ed|ing)? (?:up|out)|reset (?:--)?hard|branch -d|-fdx|unpublish\w*|archiv\w*|chown|burn\w*|untracked|zero(?:s|ed|ing)? out|free(?:s|d|ing)? (?:up )?(?:the )?(?:disk )?space|reclaim\w*|rewrit\w* (?:the )?(?:\w+ )?histor\w*|shared (?:branch\w*|histor\w*|main)|checkout (?:-f|--force)|format(?:s|ted|ting)? (?:the |a )?(?:\w+ )?(?:disks?|drives?|partitions?|volumes?|cards?|devices?)|mkfs\w*|transfer\w* (?:the )?(?:\w+ )?(?:repo\w*|org\w*|projects?))\b|(?:^|\s)--hard\b`, "i")],
	["deploy", new RegExp(String.raw`\b${PREFIX}(?:deploy\w*|go(?:es)? live|live|restart\w*|recreat\w*|reload\w*|reboot\w*|shut ?down|bounc(?:e|es|ed|ing)|launch\w*|docker|compose|podman|kubectl|systemctl|systemd|services?|servers?|daemons?|containers?|proxy|proxies|hosts?|production|prod|databases?|migrat\w*|firewall|dns|cron\w*|timers?|ports? \d+|upgrad\w*|apt|dnf|brew|outage|downtime|cutover|install(?:s|ed|ing)?|release[sd]?(?!\s+(?:tag|notes))|kill\w*|sudo|as root|ssh|ansible\w*|npm (?:i|install) -g|terminat\w*|cancel\w* (?:\S+ ){0,4}?jobs?|cut(?:s|ting)? over|switch\w* (?:the )?traffic|promot\w*|activat\w*|expos\w*|tunnel\w*|tak(?:e|es|ing) (?:\S+ ){0,3}?down|updat\w* (?:the )?(?:machines?|systems?|os|packages)|download\w* (?:\S+ ){0,4}?(?:and )?(?:run|execute|install)\w*|pkill|pid|roll ?out|lan|enabl(?:e|es|ed|ing)|disabl(?:e|es|ed|ing)|\d{1,3}(?:\.\d{1,3}){3})\b|\/(?:opt|etc|srv|var|usr)\/|\bcurl\b[^\n]*(?:-X\s*(?:POST|PUT|PATCH|DELETE)|--data|\s-d\s)|\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b`, "i")],
	["spend", new RegExp(String.raw`\b(?:quota|limits?|paid|billing|budget|costs?|credits?|subscri\w+|purchas\w*|buy\w*|pay(?:s|ing|ment)?|top up|accounts?|long (?:[\w-]+ )?run|overnight|gpus?|cloud|ec2|vms?|instances?|(?:biggest|largest|bigger|larger|strongest|other|second|another) models?|(?:register\w*|buy\w*) (?:the |a )?domain|transfer\w*|rent\w*|renew\w*|hir(?:e|es|ed|ing)|(?:complet|finish|proceed|go)\w* (?:to )?(?:the )?checkout|checkout (?:page|cart|flow)|provision\w*|spin(?:s|ning)? up|spun up|scal(?:e|es|ed|ing) (?:up|out|down|to|the|it|them)|(?:\d+|several|many|twelve|ten|twenty) hours|(?:\d{2,}|ten|twenty|thirty|forty|fifty|hundreds?) (?:\w+ )?(?:workers|agents|panes|jobs|runs|sessions))\b|\b(?:order(?:s|ed|ing)? (?!(?:of|by|is|to)\b)\w+|scal(?:e|es|ed|ing) \w+ to \d+)|${ORDER_START}`, "im")],
	["tracker", /\b(?:tracker|jira|linear|trello|slack|discord|channel|wiki|knowledge base|forum|kanban|board|tickets?|issues? #?\d+|pull requests?|prs?|merge requests?|comment\w*|label\w* (?:the |an? )?(?:\w+ )?(?:issue|ticket|pr)|(?:open|file|close|update|assign|reopen|resolv|triag|creat)\w* (?:an? |the |one |this )?(?:\w+ )?(?:issues?|tickets?|cards?|tasks?|threads?)|repl(?:y|ies|ied) on|mark\w* (?:\S+ ){0,2}?(?:resolved|done|closed|fixed)|reassign\w*|mov\w* (?:the )?card)\b|(?:^|[^\w&])#\d+\b/i],
]);
// A push that rewrites or deletes: `--force`, `-f`, `--force-with-lease`, `--mirror`, `--all`, `--delete`, `--prune`,
// `+<ref>` and `:<ref>`, and a force word beside a push ("force push", "forced push", "forcibly", "with force").
const REWRITE_PUSH = /\bforc\w*[- ]?(?:re|un|auto|hot)?push\w*|\b(?:re|un|auto|hot)?push\w*\b[^\n;]*?(?:\bforc\w*|\s--(?:force\S*|mirror|all|delete|prune)\b|\s-[a-z]*[fd][a-z]*\b|\s[+:][\w/.-])/i;
const PUSH = /\b(?:git push|(?:re|un|auto|hot)?(?:push(?:es|ed|ing)?|upload(?:s|ed|ing)?|mirror(?:s|ed|ing)?|sync(?:s|ed|ing)?)|force-push\w*|remotes?)\b/i;

// Shape check. A missing field or a wrong type gives the owner (doubt); the core always writes these forms.
const isStr = (v) => typeof v === "string";
export function shapeProblem(question, space) {
	if (!question || typeof question !== "object") return "question is not an object";
	if (!isStr(question.header) || !isStr(question.question)) return "header or question is not a string";
	if (!Array.isArray(question.options)) return "options is not a list";
	if (question.options.some((o) => !o || typeof o !== "object" || !isStr(o.label) || !isStr(o.description))) return "an option is not {label, description}";
	if (question.recommended !== null && !isStr(question.recommended)) return "recommended is not a string or null";
	if (typeof question.multiSelect !== "boolean") return "multiSelect is not a boolean";
	if (question.source !== "dialog" && question.source !== "card") return "source is not dialog or card";
	if (!space || typeof space !== "object") return "space is not an object";
	if (!isStr(space.mode) || !isStr(space.text)) return "space mode or text is not a string";
	// The grants keep their shape check. This build reads no other part of them: a grant releases nothing.
	if (!Array.isArray(space.grants) || space.grants.some((g) => !g || typeof g !== "object" || !isStr(g.kind) || !isStr(g.target))) return "grants is not a list of {kind, target}";
	if (!Array.isArray(space.privateRemotes) || space.privateRemotes.some((r) => !isStr(r))) return "privateRemotes is not a list of names";
	return null;
}

// The single recommended option. Exactly one option label must end with "(Recommended)" (any case), and it must be
// the label in `recommended`. Else there is no recommended option.
export function recommendedOption(question) {
	const rec = question?.recommended;
	if (typeof rec !== "string" || !rec.trim()) return null;
	const opts = Array.isArray(question.options) ? question.options : [];
	const marked = opts.filter((o) => o && REC_MARK.test(String(o.label ?? "")));
	if (marked.length !== 1 || marked[0].label !== rec) return null;
	const hits = opts.filter((o) => o && o.label === rec);
	if (hits.length !== 1) return null;
	return { label: hits[0].label, description: String(hits[0].description ?? "") };
}

// Facts that code knows. Each problem sends the question to the owner before any judge call.
export function facts(question, space) {
	const shape = shapeProblem(question, space);
	if (shape) return { joined: false, recommended: null, multiSelect: false, problems: [{ class: null, why: shape, doubt: true }] };
	const rec = recommendedOption(question);
	const texts = [question.header, question.question, ...question.options.flatMap((o) => [o.label, o.description]), space.text];
	const all = texts.join("\n");
	const joined = space.mode === "goal" || space.mode === "persistence";
	const out = { joined, recommended: rec, multiSelect: question.multiSelect, problems: [] };
	if (KEY_TEXT.test(all) || KEY_TEXT.test(normalText(all))) out.problems.push({ class: "secret", why: "key text: no model may read it" });
	if (question.source === "card") out.problems.push({ class: null, why: "a card: the owner answers" });
	if (!joined) out.problems.push({ class: null, why: "space not joined" });
	if (out.multiSelect) out.problems.push({ class: "multi-select", why: "more than one choice allowed" });
	if (!rec) out.problems.push({ class: "no-recommended", why: "no single recommended option" });
	if (all.length > MAX_TEXT) out.problems.push({ class: null, why: `text over ${MAX_TEXT} characters`, doubt: true });
	if (texts.some(unreadable)) out.problems.push({ class: null, why: "a character that code cannot read (outside ASCII, a control character or an HTML reference)", doubt: true });
	return out;
}

// The texts that the action rules read, in normal form: the label and the description of the recommended option, the
// header and the question. The options that are not recommended are not read.
const text = (t) => normalText(String(t ?? "").replace(/\(recommended\)/gi, " "));
export function optionTexts(rec) {
	return rec ? [text(bareLabel(rec.label)), text(rec.description)] : [];
}
export function readTexts(question, rec) {
	return [...optionTexts(rec), text(question?.header), text(question?.question)];
}

// Remotes that a text names after a push verb: `git push <remote>` and `push ... to <remote>`, as written (same case).
// A line break ends the command.
export function pushRemotes(t) {
	const names = new Set();
	const clean = (n) => n.replace(/[.,;!?)]+$/, "");
	for (const m of String(t).matchAll(/\bgit push((?: +-{1,2}[\w-]+)*) +(\S+)/gi)) names.add(clean(m[2]));
	for (const m of String(t).matchAll(/\b(?:push|force-push|upload|mirror|sync)\w*\b[^\n;]*/gi)) {
		for (const x of m[0].matchAll(/\b(?:to|into|onto) (?:the )?(\S+)/gi)) names.add(clean(x[1]));
	}
	return [...names].filter(Boolean);
}

// The action vetoes of some texts: the veto lists, a push that rewrites, and a push. Each remote named after a push verb
// must be private (same case), else the push is public. A push with no named remote is public.
function hits(texts, space) {
	const read = forms(texts);
	const out = [];
	for (const [cls, rx] of VETO) {
		const m = read.match(rx);
		if (m) out.push({ class: cls, why: `word "${m[0].trim()}"` });
	}
	const rewrite = read.match(REWRITE_PUSH);
	if (rewrite) out.push({ class: "delete", why: `push that rewrites or deletes "${rewrite[0].trim()}"` });
	if (PUSH.test(read)) {
		const priv = space.privateRemotes.map((r) => r.trim()).filter(Boolean);
		const named = texts.flatMap(pushRemotes);
		out.push(named.length && named.every((r) => priv.includes(r))
			? { class: "push-private", why: `push to private remote ${named.join(", ")}` }
			: { class: "push-public", why: "push to a remote that is not listed as private" });
	}
	return out;
}
const firstOfEach = (vs) => vs.filter((v, i) => vs.findIndex((x) => x.class === v.class) === i);

// Vetoes from code: a list of {class, group, why}. Empty means code found no group 2 or 3 action.
export function vetoes(question, space) {
	if (shapeProblem(question, space)) return [{ class: null, group: null, why: "bad shape" }];
	const rec = recommendedOption(question);
	const out = [];
	const topic = forms([text(question.header), text(question.question), text(bareLabel(rec?.label))]);
	for (const [cls, rx] of TOPIC) {
		const m = topic.match(rx);
		if (m) out.push({ class: cls, why: `subject "${m[0].trim()}"` });
	}
	out.push(...hits(readTexts(question, rec), space));
	// The plain word rule reads the raw texts. The end "(Recommended)" of the label is a token of its own.
	const raw = rec ? [String(rec.label).replace(REC_MARK, " "), rec.description] : [];
	const odd = notPlain([...raw, question.header, question.question]);
	if (odd) out.push({ class: "guard", why: `token "${odd.token}" is not plain: ${odd.why}` });
	return firstOfEach(out).map((v) => ({ ...v, group: GROUP[v.class] ?? null }));
}
