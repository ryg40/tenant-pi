import type { ExtensionAPI, ExtensionUIContext } from "@earendil-works/pi-coding-agent";
import { foregroundAnsi, Markdown, parseColor } from "@earendil-works/pi-tui";
import { ACTION, AGENT_ACTION, OWNER_ACTION } from "../next-prompt/report.ts";

// Pi's nearest dark palette entry (102) falls below 4.5:1 on #21252b. Use readable greys instead.
const colors = {
  truecolor: { dark: parseColor("#868c98"), light: parseColor("#677176") },
  "256color": { dark: parseColor(246), light: parseColor(242) },
};

const ORIGINAL = Symbol.for("tenantext.report-colors.renderList");
type List = { items: { raw: string; tokens: { type: string; ordered?: boolean }[] }[] };
type Style = {
  applyText(text: string): string;
  stylePrefix: string;
};
type RenderList = ((this: { defaultTextStyle?: unknown }, token: List, depth: number, width: number, style?: Style) => string[])
  & { [ORIGINAL]?: RenderList };

function withContext(original: RenderList, ui: ExtensionUIContext): RenderList {
  const columns = new WeakMap<object, number>();
  const render: RenderList = function (token, depth, width, style) {
    try {
      if (depth === 0 && !style && !this.defaultTextStyle) {
        for (const item of token.items) {
          const row = item.raw.split("\n", 1)[0];
          const label = (ACTION.exec(row) ?? OWNER_ACTION.exec(row) ?? AGENT_ACTION.exec(row))?.[1];
          if (!label) continue;
          for (const child of item.tokens) {
            if (child.type === "list" && !child.ordered) columns.set(child, `- [${label}] `.length);
          }
        }
      }
      const column = depth === 1 ? columns.get(token) : undefined;
      if (column !== undefined && width >= column + 2 + 20) {
        const shift = column - 4; // Pi indents a child list by four columns.
        const { theme } = ui;
        const mode = theme.getColorMode();
        const grey = foregroundAnsi(colors[mode][theme.appearance], mode);
        const lines = original.call(this, token, depth, width - shift, {
          applyText: text => grey + text + "\x1b[39m", stylePrefix: grey,
        });
        const pad = " ".repeat(shift);
        return lines.map(line => pad + line);
      }
    } catch { /* Use Pi's own drawing below. */ }
    return original.call(this, token, depth, width, style);
  };
  render[ORIGINAL] = original;
  return render;
}

export default function reportColors(pi: ExtensionAPI): void {
  // Pi has no list layout hook. Wrap its drawing method, not the Markdown. Versions without it keep Pi's own look.
  const proto = Markdown.prototype as unknown as { renderList: RenderList };
  let own: RenderList | undefined;
  pi.on("session_start", (_event, ctx) => {
    const current = proto.renderList;
    if (ctx.mode !== "tui" || typeof current !== "function" || current.length !== 4) return;
    own = withContext(current[ORIGINAL] ?? current, ctx.ui);
    proto.renderList = own;
  });
  pi.on("session_shutdown", () => {
    if (own?.[ORIGINAL] && proto.renderList === own) proto.renderList = own[ORIGINAL];
  });
}
