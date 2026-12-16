import assert from "node:assert/strict";
import test, { type TestContext } from "node:test";
import { stripVTControlCharacters as strip } from "node:util";
import { getMarkdownTheme, initTheme, type ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { getCapabilities, Markdown, setCapabilities } from "@earendil-works/pi-tui";
import reportColors from "../extensions/report-colors/index.ts";

initTheme("dark");
const draw = (text: string, width = 100) => new Markdown(text, 0, 0, getMarkdownTheme()).render(width);
const targets = (lines: readonly string[]) =>
  Array.from(lines.join("\n").matchAll(/\x1b\]8;;([^\x1b\x07]+)(?:\x1b\\|\x07)/g), match => match[1]);

function load(t: TestContext) {
  const theme = { appearance: "dark", getColorMode: () => "truecolor" };
  reportColors({
    on(event: string, handler: (...args: unknown[]) => void) {
      if (event === "session_start") handler({}, { mode: "tui", ui: { theme } });
      if (event === "session_shutdown") t.after(() => handler());
    },
  } as unknown as ExtensionAPI);
}

test("Pi aligns and colors each wrapped context line from the first word through the final link", t => {
  const caps = getCapabilities();
  setCapabilities({ ...caps, hyperlinks: true });
  t.after(() => setCapabilities(caps));
  const url = "https://example.org/check";
  const words = `**E2** is the second test of the editor. Run \`npm\` again and read the [guide](${url}).`.split(" ");
  const rows = ["- **[A]** Decide: Run.", "- **[AA]** Hello there.", "- **[a]** Agent: Run."];
  const cases = rows.flatMap(row => [32, 100].map(width => {
    const frames = words.map((_, i) => {
      const text = row + "\n    - " + words.slice(0, i + 1).join(" ");
      return { text, native: draw(text, width) };
    });
    return { width, frames };
  }));

  load(t);
  for (const { width, frames } of cases) {
    const reply = new Markdown("", 0, 0, getMarkdownTheme());
    for (const { text, native } of frames) {
      reply.setText(text);
      const lines = reply.render(width);
      const [row, bullet, ...rest] = lines.map(strip);
      const column = row.indexOf("] ") + 2;
      assert.equal(bullet.indexOf("- "), column);
      for (const line of rest) assert.equal(line.search(/\S/), column + 2);
      const grey = lines[1].match(/\x1b\[38;2;[\d;]+m/g)?.find(color => !native[1].includes(color));
      assert.ok(grey);
      for (const line of lines.slice(1)) assert.ok(line.includes(grey));
      assert.deepEqual(lines.map(strip).join(" ").trim().split(/\s+/), native.map(strip).join(" ").trim().split(/\s+/));
      assert.deepEqual(targets(lines), targets(native));
    }
    assert.deepEqual(targets(reply.render(width)), [url]);
    if (width === 32) assert.ok(reply.render(width).length > 2);
  }
});

const action = "- **[A]** Do: Read.\n    - More detail.";

test("Pi keeps its own drawing for other lists, fences, quotes and styled messages", t => {
  const examples = () => [
    draw("- Notes\n    - A nested list."),
    draw("- **[A]** Do: Read.\n    1. Ordered."),
    draw("~~~markdown\n" + action + "\n~~~"),
    draw(action.replace(/^/gm, "> ")),
    new Markdown(action, 0, 0, getMarkdownTheme(), { italic: true }).render(100),
  ];
  const native = examples();
  load(t);
  assert.deepEqual(examples(), native);
});

test("a second load leaves the context at the same column", t => {
  load(t);
  const once = draw(action);
  load(t);
  assert.deepEqual(draw(action), once);
});
