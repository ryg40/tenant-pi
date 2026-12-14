type Provider = "codex" | "claude";
export function meterState(provider: Provider, slot: string, home?: string): "default" | "enabled" | "disabled" | "invalid";
export function meterEnabled(provider: Provider, slot: string, home?: string): boolean;
export function codexMeterEnabled(provider: string, home?: string): boolean;
export function setMeter(provider: Provider, slot: string, enabled: boolean, home?: string): void;
