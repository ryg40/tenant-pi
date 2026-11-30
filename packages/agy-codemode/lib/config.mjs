// The two input files of the server.
//
// The list file (one per host; scripts/kit_agy.py writes the defaults when it is absent):
//   {"version": 1, "servers": ["okknow", ...], "readOnly": {"okknow": ["search", ...], ...}}
// `servers` names the servers of <profile>/mcp.json that a script can reach. `readOnly` names, per server, the exact
// tool names that codemode_read runs; there is no pattern, so a new tool of a server is never read-only.
//
// <profile>/mcp.json of the Pi profile holds the server entries, in the shape that Pi reads. The server reads only
// the entries that the list names.
import { readFileSync } from "node:fs";
import { validateMcpServerConfig } from "@earendil-works/pi-mcp";

export class ConfigError extends Error {}

function readJson(path, what) {
	let text;
	try {
		text = readFileSync(path, "utf8");
	} catch (error) {
		throw new ConfigError(`cannot read the ${what} ${path}: ${error.code ?? error.message}`);
	}
	try {
		return JSON.parse(text.replace(/^﻿/, ""));
	} catch (error) {
		throw new ConfigError(`the ${what} ${path} is not valid JSON: ${error.message}`);
	}
}

const isRecord = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const isNameList = (value) => Array.isArray(value) && value.every((item) => typeof item === "string" && item !== "");

/** The list file: { servers: string[], readOnly: Map<server, Set<tool>> }. Throws ConfigError on a bad file. */
export function loadList(path) {
	const data = readJson(path, "list file");
	if (!isRecord(data) || data.version !== 1) throw new ConfigError(`the list file ${path} is not of version 1`);
	if (!isNameList(data.servers)) throw new ConfigError(`servers in the list file ${path} must be a list of names`);
	const readOnly = data.readOnly ?? {};
	if (!isRecord(readOnly) || !Object.values(readOnly).every(isNameList)) {
		throw new ConfigError(`readOnly in the list file ${path} must map server names to lists of tool names`);
	}
	return {
		servers: [...new Set(data.servers)],
		readOnly: new Map(Object.entries(readOnly).map(([server, tools]) => [server, new Set(tools)])),
	};
}

/** The exposure of one tool as Pi computes it: an exact toolExposure key, then the first `*` pattern, then the server. */
export function toolExposure(config, tool) {
	const map = isRecord(config.toolExposure) ? config.toolExposure : {};
	if (typeof map[tool] === "string") return map[tool];
	for (const [pattern, exposure] of Object.entries(map)) {
		if (!pattern.includes("*") || typeof exposure !== "string") continue;
		const regex = new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`);
		if (regex.test(tool)) return exposure;
	}
	return typeof config.exposure === "string" ? config.exposure : "codemode";
}

/**
 * The entries of <profile>/mcp.json for the servers of the list: { servers: [{ name, kind, config }], problems }.
 * A listed server that is absent, invalid, disabled or hidden in Pi gets a problem line and no connection.
 */
export function loadServers(mcpPath, list) {
	const data = readJson(mcpPath, "MCP file");
	if (!isRecord(data) || (data.mcpServers !== undefined && !isRecord(data.mcpServers))) {
		throw new ConfigError(`the MCP file ${mcpPath} has no mcpServers object`);
	}
	const entries = data.mcpServers ?? {};
	const servers = [];
	const problems = [];
	for (const name of list.servers) {
		if (!Object.hasOwn(entries, name)) {
			problems.push(`The server ${name} of the list is not in ${mcpPath}.`);
			continue;
		}
		const checked = validateMcpServerConfig(name, entries[name]);
		if (checked.kind === "invalid") {
			problems.push(`The server ${name} has an invalid entry in ${mcpPath}: ${checked.error}`);
		} else if (checked.config.enabled === false) {
			problems.push(`The server ${name} is disabled in ${mcpPath}.`);
		} else if (checked.config.exposure === "hidden" && !isRecord(checked.config.toolExposure)) {
			problems.push(`The server ${name} has hidden exposure in ${mcpPath}.`);
		} else {
			servers.push({ name, kind: checked.kind, config: checked.config });
		}
	}
	return { servers, problems };
}
