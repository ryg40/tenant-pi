export const KEY_ENV: "DECISION_API_KEY";
export function authorizeDecider(
	headers: Record<string, string>,
	apiKey?: string,
	env?: NodeJS.ProcessEnv,
	keyEnv?: string,
): boolean;
