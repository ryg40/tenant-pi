export interface HarnessTools {
	read: string;
	pathKey: string;
	removed: string[];
}
export type Harness = "claude" | "pi" | "agy";
export const IMAGE_EXTENSIONS: string[];
export const HARNESS_TOOLS: Record<Harness, HarnessTools>;
export function isImagePath(path: unknown): boolean;
export function refusal(harness: Harness, toolName: string, input: unknown): string | undefined;
export function agyStateDir(env?: Record<string, string | undefined>, home?: string): string;
export function scriptsDir(env?: Record<string, string | undefined>, home?: string): string;
export function scriptRule(dir?: string): string;
export function validSessionId(id: unknown): boolean;
export function statePath(dir: string, id: unknown): string | undefined;
export function isOn(dir: string, id: unknown): boolean;
export function setOn(dir: string, id: string, on: boolean, now?: Date): string;
export function statusText(harness: Harness, on: boolean, id: string): string;
