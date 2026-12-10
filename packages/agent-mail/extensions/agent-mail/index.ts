// Pi extension of the kit module agent-mail. Before each agent run (the first prompt of a session and each later
// prompt) it runs `agent_mail.py check --one-line` through mail-line.mjs, with the 5-minute cache of the command, and
// adds one context message only when agent mail waits. A failed check adds nothing and never stops the prompt.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { mailLine } from "../../claude-code/scripts/mail-line.mjs";

export default function agentMail(pi: ExtensionAPI) {
	pi.on("before_agent_start", async (_event, ctx) => {
		const cwd = typeof ctx?.cwd === "string" && ctx.cwd ? ctx.cwd : process.cwd();
		const line = await mailLine({ env: process.env, cwd }).catch(() => null);
		if (!line) return;
		return { message: { customType: "agent-mail", content: line, display: true } };
	});
}
