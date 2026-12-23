// Pi extension of the Travelr runner. The prompt cache of the model reuses repeated text only up to the end of a
// message. `travelr_runner.py` writes the repeated part of its prompt first, then a separator line, then the part
// of this one session. This extension sends the parts as separate user messages, and it removes the scratch folder
// from the system prompt, because its random name would make the start of each request different.
// A prompt without the separator line stays one message.
// It also names Travelr as the user agent. The LiteLLM gateway keeps daily token counts for each user agent, so its
// cache report can count these one-time calls apart from long sessions.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

/** Same value as PROMPT_SEPARATOR in travelr_runner.py. Compact JSON holds no line break, so no input can hold it. */
export const PROMPT_SEPARATOR = "\n=====travelr-part=====\n";

export const USER_AGENT = "travelr";

export default function (pi: ExtensionAPI) {
	pi.on("before_provider_headers", (event) => {
		for (const name of Object.keys(event.headers)) if (name.toLowerCase() === "user-agent") delete event.headers[name];
		event.headers["User-Agent"] = USER_AGENT;
	});
	pi.on("before_agent_start", (event) => ({ systemPrompt: event.systemPrompt.replace(/\s*<cwd>[^<]*<\/cwd>/, "") }));
	pi.on("context", (event) => {
		const messages = event.messages.flatMap((message): typeof event.messages => {
			if (message.role !== "user") return [message];
			const text = typeof message.content === "string" ? message.content
				: message.content.every((part) => part.type === "text") ? message.content.map((part) => part.type === "text" ? part.text : "").join("") : "";
			const parts = text.split(PROMPT_SEPARATOR);
			if (parts.length < 2) return [message];
			return parts.map((part) => ({ ...message, content: [{ type: "text" as const, text: part }] }));
		});
		return { messages };
	});
}
