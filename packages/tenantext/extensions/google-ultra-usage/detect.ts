export const PROVIDER = "google-ai-ultra";

export function hasGoogleLogin(value: unknown): boolean {
	return !!value && typeof value === "object" && "type" in value && value.type === "oauth";
}
