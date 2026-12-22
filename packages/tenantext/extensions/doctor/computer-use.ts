import { execFile } from "node:child_process";
import { accessSync, constants, existsSync, readFileSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { delimiter, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { piNpmSource } from "../resources/inventory.ts";
import type { Check } from "./checks.ts";

const PACKAGE = "@agent-sh/computer-use-linux";
const SPEC = /^npm:@agent-sh\/computer-use-linux(?:@(.+))?$/;

interface ComputerUseOptions {
	dir: string;
	env: NodeJS.ProcessEnv;
	/** The kit manifest. Defaults to `config/manifest.json` of the clone that holds this package. */
	manifest?: string;
	platform?: string;
	arch?: string;
	/** Runs `<binary> doctor` with the given environment and gives its standard output. Injected so tests start no binary. */
	runDoctor?: (binary: string, env: NodeJS.ProcessEnv) => Promise<string>;
}

const readJson = (path: string): unknown => { try { return JSON.parse(readFileSync(path, "utf8")); } catch { return undefined; } };
const record = (value: unknown): Record<string, unknown> => value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const executable = (path: string): boolean => { try { accessSync(path, constants.X_OK); return statSync(path).isFile(); } catch { return false; } };
const kitManifest = () => fileURLToPath(new URL("../../../../config/manifest.json", import.meta.url));

/** The variables that the binary gets: the display and session variables of the runtime environment of the package extension. */
const DOCTOR_ENV = ["PATH", "HOME", "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
	"XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "XDG_SESSION_DESKTOP", "XDG_DATA_DIRS", "DESKTOP_SESSION", "GDMSESSION",
	"HYPRLAND_INSTANCE_SIGNATURE", "I3SOCK", "SWAYSOCK", "YDOTOOL_SOCKET", "COMPUTER_USE_LINUX_BIN"];
const doctorEnvironment = (env: NodeJS.ProcessEnv): NodeJS.ProcessEnv =>
	Object.fromEntries(DOCTOR_ENV.flatMap(key => typeof env[key] === "string" ? [[key, env[key]]] : []));

const packageDoctor = (binary: string, env: NodeJS.ProcessEnv): Promise<string> => new Promise((resolve, reject) => {
	// A report with blockers can exit non-zero; its standard output still holds the report.
	execFile(binary, ["doctor"], { env, timeout: 20_000, maxBuffer: 4 * 1024 * 1024 }, (error, stdout) =>
		stdout.trim() || !error ? resolve(stdout) : reject(error));
});

/** The binary that the extension of the package starts, in its own order of lookup. */
function findBinary(root: string, env: NodeJS.ProcessEnv, platform: string, arch: string): { path: string; source: string } | undefined {
	const override = env.COMPUTER_USE_LINUX_BIN?.trim();
	if (override && isAbsolute(override) && executable(override)) return { path: override, source: "COMPUTER_USE_LINUX_BIN" };
	const bundled = join(root, "npm", "bin", `computer-use-linux-${platform}-${arch}`);
	if (executable(bundled)) return { path: bundled, source: "package" };
	for (const dir of (env.PATH ?? "").split(delimiter).filter(isAbsolute)) {
		const candidate = join(dir, "computer-use-linux");
		if (executable(candidate)) return { path: candidate, source: "PATH" };
	}
	return undefined;
}

const describe = (item: unknown): string => typeof item === "string" ? item : String(record(item).message ?? record(item).code ?? JSON.stringify(item));
const list = (items: unknown[]): string => items.slice(0, 5).map(describe).join("; ") + (items.length > 5 ? `; and ${items.length - 5} more` : "");

/**
 * Read-only checks of the computer-use module of a profile: version against the kit pin, binary, readiness.
 * The readiness comes from the `doctor` command of the package, which reads the desktop state and changes nothing.
 * These checks never run the setup tools of the package, so the desktop settings of the user stay as they are.
 */
export async function computerUseChecks(options: ComputerUseOptions): Promise<Check[]> {
	const { dir, env } = options;
	const settings = record(readJson(join(dir, "settings.json")));
	const sources = (Array.isArray(settings.packages) ? settings.packages : [])
		.map(entry => typeof entry === "string" ? entry : record(entry).source)
		.filter((source): source is string => typeof source === "string");
	const listed = sources.map(source => SPEC.exec(source.trim())).find(Boolean);
	if (!listed) return [];

	const checks: Check[] = [];
	const add = (id: string, status: Check["status"], message: string) => checks.push({ id, status, message });
	const platform = options.platform ?? process.platform;
	if (platform !== "linux") {
		add("computer-use", "warn", `The profile lists ${PACKAGE}, which supports Linux only. On macOS use the computer-use-macos module.`);
		return checks;
	}
	const manifestSpec = record(record(record(record(readJson(options.manifest ?? kitManifest())).components)["computer-use"]).source).spec;
	const pin = typeof manifestSpec === "string" ? manifestSpec.split("@").at(-1) : listed[1];
	const pinSource = typeof manifestSpec === "string" ? "the kit pin" : "the version of the profile line";
	const root = join(dir, "npm", "node_modules", ...PACKAGE.split("/"));
	const installed = record(readJson(join(root, "package.json"))).version;
	if (typeof installed !== "string") {
		add("computer-use-version", "fail", `The profile lists ${PACKAGE}, but ${root} has no installed package. Run the computer-use line of INSTALL.md again.`);
	} else if (!pin) {
		add("computer-use-version", "info", `${PACKAGE} ${installed} is installed; no pin to compare with was found.`);
	} else if (installed === pin) {
		add("computer-use-version", "ok", `${PACKAGE} ${installed} equals ${pinSource}.`);
	} else {
		add("computer-use-version", "warn", `${PACKAGE} ${installed} is installed, but ${pinSource} is ${pin}. See UPDATE.md for a pin move.`);
	}

	const binary = findBinary(root, env, platform, options.arch ?? process.arch);
	if (!binary) {
		add("computer-use-binary", "warn", "No computer-use-linux binary found: not in COMPUTER_USE_LINUX_BIN, not in the package, not on PATH. The desktop tools fail until one exists; see docs/guides/modules.md#computer-use.");
		return checks;
	}
	add("computer-use-binary", "ok", `computer-use-linux binary from ${binary.source}: ${binary.path}.`);

	const fallback = "Ask the agent to call computer_use_linux_doctor.";
	let output: string;
	try {
		output = await (options.runDoctor ?? packageDoctor)(binary.path, doctorEnvironment(env));
	} catch (error) {
		add("computer-use-readiness", "warn", `The doctor command of the package failed with no output: ${(error instanceof Error ? error.message : String(error)).split("\n")[0]}. ${fallback}`);
		return checks;
	}
	let readiness: Record<string, unknown>;
	try {
		readiness = record(record(JSON.parse(output)).readiness);
	} catch {
		readiness = {};
	}
	if (!Object.keys(readiness).length) {
		add("computer-use-readiness", "warn", `The output of the doctor command of the package is not a readable readiness report. ${fallback}`);
		return checks;
	}
	const blockers = Array.isArray(readiness.blockers) ? readiness.blockers : [];
	const warnings = Array.isArray(readiness.warnings) ? readiness.warnings : [];
	const setup = "The kit changes no desktop setting; the package names its setup steps.";
	if (blockers.length) add("computer-use-readiness", "warn", `Desktop control is not ready: ${blockers.length} blocker(s): ${list(blockers)}.${warnings.length ? ` Warnings: ${list(warnings)}.` : ""} ${setup}`);
	else if (warnings.length) add("computer-use-readiness", "info", `Desktop control is ready, with ${warnings.length} warning(s): ${list(warnings)}.`);
	else add("computer-use-readiness", "ok", "Desktop control is ready: the doctor of the package reports no blocker.");
	return checks;
}

const MACOS_PACKAGE = "@injaneity/pi-computer-use";
const LEGACY_MACOS_PACKAGE = "@amaster.ai/pi-computer-use";

// Follow src/platform/macos/helper-path.mjs without loading the extension or starting the helper.
function macosHelperPath(env: NodeJS.ProcessEnv, home: string, cwd: string): string {
	const override = env.PI_COMPUTER_USE_HELPER_APP_PATH?.trim();
	if (override) return resolve(cwd, override);
	const system = "/Applications/pi-computer-use.app";
	if (existsSync(system)) {
		try { accessSync("/Applications", constants.W_OK); return system; } catch { /* use the per-user app */ }
	}
	return join(home, "Applications", "pi-computer-use.app");
}

export function macosComputerUseChecks(options: Omit<ComputerUseOptions, "arch" | "runDoctor"> & { home?: string; cwd?: string }): Check[] {
	const { dir, env, cwd = process.cwd() } = options;
	const settings = record(readJson(join(dir, "settings.json")));
	const sources = (Array.isArray(settings.packages) ? settings.packages : [])
		.map(entry => typeof entry === "string" ? entry : record(entry).source)
		.filter((source): source is string => typeof source === "string")
		.map(piNpmSource);
	const listed = sources.find(source => source?.name === MACOS_PACKAGE);
	const checks: Check[] = [];
	const add = (id: string, status: Check["status"], message: string) => checks.push({ id, status, message });
	if (sources.some(source => source?.name === LEGACY_MACOS_PACKAGE)) {
		add("computer-use-macos-legacy", "warn", "The profile still lists the old macOS desktop package. See UPDATE.md before you replace it.");
	}
	if (!listed) return checks;
	if ((options.platform ?? process.platform) !== "darwin") {
		add("computer-use-macos", "warn", `The profile lists ${MACOS_PACKAGE}, which the kit offers on macOS only. On Linux use the computer-use module.`);
		return checks;
	}
	const manifestSpec = record(record(record(record(readJson(options.manifest ?? kitManifest())).components)["computer-use-macos"]).source).spec;
	const pin = typeof manifestSpec === "string" ? manifestSpec.split("@").at(-1) : listed.version;
	const pinSource = typeof manifestSpec === "string" ? "the kit pin" : "the version of the profile line";
	const modules = join(dir, "npm", "node_modules");
	const root = join(modules, ...MACOS_PACKAGE.split("/"));
	const installed = record(readJson(join(root, "package.json"))).version;
	if (typeof installed !== "string") {
		add("computer-use-macos-version", "fail", `The profile lists ${MACOS_PACKAGE}, but ${root} has no installed package. Run install.sh --with computer-use-macos again.`);
	} else if (!pin) {
		add("computer-use-macos-version", "info", `${MACOS_PACKAGE} ${installed} is installed; no pin to compare with was found.`);
	} else if (installed === pin) {
		add("computer-use-macos-version", "ok", `${MACOS_PACKAGE} ${installed} equals ${pinSource}.`);
	} else {
		add("computer-use-macos-version", "warn", `${MACOS_PACKAGE} ${installed} is installed, but ${pinSource} is ${pin}. See UPDATE.md for a pin move.`);
	}

	const home = options.home ?? env.HOME ?? homedir();
	const defaultSocket = join(home, "Library", "Caches", "pi-computer-use", "bridge.sock");
	const socket = env.PI_CU_SOCKET_PATH ?? defaultSocket;
	if (socket === "") {
		add("computer-use-macos-helper", "warn", "PI_CU_SOCKET_PATH is empty. Unset it to use the default helper socket.");
	} else if (socket !== defaultSocket) {
		add("computer-use-macos-helper", "info", "PI_CU_SOCKET_PATH selects an external socket. The doctor does not contact it.");
	} else {
		const app = macosHelperPath(env, home, cwd);
		if (executable(join(app, "Contents", "MacOS", "bridge"))) {
			add("computer-use-macos-helper", "ok", `The helper executable is present in ${app}.`);
		} else {
			add("computer-use-macos-helper", "warn", `No helper executable in ${app}. Pi can retry setup at startup in terminal UI and RPC modes or on a tool call.`);
		}
	}

	const config = record(readJson(join(dir, "extensions", "pi-computer-use.json")));
	const own = record(config.computer_use ?? config);
	const overrides = existsSync(join(cwd, ".pi", "computer-use.json"))
		|| [env.PI_COMPUTER_USE_BROWSER_USE, env.PI_COMPUTER_USE_HEADLESS]
			.some(value => /^(1|true|yes|on|enabled|0|false|no|off|disabled)$/i.test(value?.trim() ?? ""));
	if (own.browser_use !== false || own.headless !== true || overrides) {
		add("computer-use-macos-settings", "warn", "Check /computer-use. The profile differs from browser_use=false and headless=true, or a project file or environment variable can override it.");
	} else {
		add("computer-use-macos-settings", "ok", "The profile sets browser_use=false and headless=true. These settings do not disable managed browser tools.");
	}

	add("computer-use-macos-readiness", "info", "The doctor checks no grants. Pi can request Accessibility and Screen Recording for pi-computer-use.app at startup in terminal UI and RPC modes.");
	return checks;
}
