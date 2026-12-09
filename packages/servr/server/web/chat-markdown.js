// Safe Markdown as HTML, used by Configuratr explanations and (in the full edition, when present) the Chatr thread page. It uses the vendored
// marked of servr with stricter rules than the Markdown view of an artifact, because the thread page is no sandboxed
// frame: it runs on the server origin.
//
// - Raw HTML in the text (a block or an inline tag) goes out as escaped text: it never becomes an element.
// - A link keeps its address only with http, https or mailto, or as a link inside the page (#...). Each other link
//   is its text alone. A link to another page opens in a new tab. marked keeps the character references of an
//   address as written: the check reads the address with its numeric references and the five of XML decoded, and
//   the output escapes that address one time. Each other named reference stays as written, so it is text.
// - An image is a link to its address with its alt text, so the page loads nothing (the page policy has no
//   image source). An image with an unsafe address is its alt text alone.
// - Each other part is the output of marked, which escapes the text and the code.
//
// A pure function with no DOM: a Node test runs it with the vendored marked.

const SAFE = /^(?:https?:|mailto:)/i;

const escapeHtml = (text) =>
  String(text).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

const NAMED = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };

// The address of a link or an image with its references decoded, or null. A code point that is not valid becomes
// U+FFFD, as in Markdown.
const address = (href) => (typeof href !== "string" ? null : href.replace(
  /&(?:#([0-9]{1,7})|#[xX]([0-9a-fA-F]{1,6})|(amp|lt|gt|quot|apos));/g, (_, dec, hex, name) => {
    if (name) return NAMED[name];
    const code = dec ? Number(dec) : parseInt(hex, 16);
    return code === 0 || code > 0x10ffff || (code >= 0xd800 && code <= 0xdfff) ? "\uFFFD" : String.fromCodePoint(code);
  }).trim());

const safe = (href) => href !== null && (SAFE.test(href) || href.startsWith("#"));

const anchor = (href, inner) => (href.startsWith("#") ? `<a href="${escapeHtml(href)}">${inner}</a>`
  : `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${inner}</a>`);

const RENDERER = {
  html(token) {
    const text = escapeHtml(token.text);
    return token.block ? `<p class="raw">${text}</p>\n` : text;
  },
  link(token) {
    const inner = this.parser.parseInline(token.tokens);
    const href = address(token.href);
    return safe(href) ? anchor(href, inner) : inner;
  },
  image(token) {
    const href = address(token.href);
    const inner = escapeHtml(token.text || href || "");
    return safe(href) ? anchor(href, inner) : inner;
  },
};

// One instance for each copy of marked: marked.use() would change the shared defaults.
const instances = new WeakMap();

// The HTML of `text` (Markdown), or null when `marked` is not a usable copy of marked.
export const markdownHtml = (marked, text) => {
  if (!marked || typeof marked.Marked !== "function") return null;
  let instance = instances.get(marked);
  if (!instance) {
    instance = new marked.Marked({ gfm: true, renderer: RENDERER });
    instances.set(marked, instance);
  }
  return instance.parse(typeof text === "string" ? text : "");
};
