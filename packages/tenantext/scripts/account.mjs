// The profile launcher supplies its Pi executable, name and PI_CODING_AGENT_DIR. Never load a project's extensions.
import { spawnSync } from "node:child_process";
import { existsSync, readFileSync, readdirSync, realpathSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import * as claude from "../shared/claude-accounts.mjs";
import { meterEnabled, setMeter } from "../shared/quota-meters.mjs";
import { assertUniqueAccountIdentity } from "../extensions/codex-accounts/identity.ts";
import { DEFAULT_CODEX_ACCOUNTS as accounts, PRIMARY_CODEX_PROVIDER, validateCodexAccounts } from "../extensions/codex-accounts/settings.ts";
import { codexAccountsSettingsPath } from "../extensions/codex-accounts/config.ts";
import { agyCommand, antigravityReadingPath, antigravitySignInMtime, refreshAntigravity } from "../extensions/ops-footer/antigravity.ts";
import { loadLocalSettings, settingsPath } from "../extensions/ops-footer/settings.ts";
import { hasHarness } from "../src/edition.ts";

const [runtime, name, ...args] = process.argv.slice(2);
const [verb = "status", family, slot, option] = args;
const profile = process.env.PI_CODING_AGENT_DIR;
const command = `${name} account`;
// The Claude and Antigravity accounts are in a kit edition with the harness claude or agy only (src/edition.ts). The
// core edition manages Codex accounts: it reads no Claude Code login and runs no agy.
const withClaude = hasHarness("claude"), withAgy = hasHarness("agy");
const help = withClaude || withAgy ? `Usage: ${command} [status]
       ${command} login <claude|codex> <1|2|3> [--no-browser]
       ${command} login antigravity [--no-browser]
       ${command} use <claude|codex> <1|2|3>
       ${command} adopt claude <1|2|3>
       ${command} help

Only the owner runs login, use and adopt. Changes apply on this host only.
Use --no-browser with Codex or Antigravity. Sign in to Codex 1 first.
Antigravity has one login per host. Sign in at a terminal to refresh the quota rail.
The use command selects the account for new sessions, enables its meter and updates Herdr Role models.` : `Usage: ${command} [status]
       ${command} login codex <1|2|3> [--no-browser]
       ${command} use codex <1|2|3>
       ${command} help

Only the owner runs login and use. Changes apply on this host only. Sign in to Codex 1 first.
The use command selects the account for new sessions, enables its meter and updates Herdr Role models.`;
const { AccountError, SLOTS } = claude;
const account = accounts[Number(slot) - 1];
const providerSlot = provider => SLOTS.find(n => accounts[Number(n) - 1].provider === provider);

function table(...args) {
	const path = join(import.meta.dirname, "../skills/herdr/scripts/model_table.py");
	const result = spawnSync("python3", ["-B", path, ...args], { encoding: "utf8" });
	if (result.status !== 0) throw new AccountError("Check the Herdr model table and its accounts with model_table.py active.");
	return result.stdout.trim();
}

// Read only the Claude folder setting of the owner's Claude processes. Never report the environment.
function checkSessions() {
	if (!existsSync("/proc")) return;
	const busy = [];
	for (const pid of readdirSync("/proc")) {
		if (!/^\d+$/.test(pid)) continue;
		const dir = `/proc/${pid}`;
		try {
			if (statSync(dir).uid !== process.getuid() || readFileSync(`${dir}/comm`, "utf8").trim() !== "claude") continue;
			const folder = /(?:^|\0)CLAUDE_CONFIG_DIR=([^\0]+)/.exec(readFileSync(`${dir}/environ`, "utf8"))?.[1];
			if (!folder) continue;
			const path = isAbsolute(folder) ? folder : resolve(realpathSync(`${dir}/cwd`), folder);
			if (claude.slotOfDir(path, claude.accountsRoot()) === slot) busy.push(pid);
		} catch (error) {
			if (!["ENOENT", "ESRCH"].includes(error.code)) throw new AccountError(`Cannot check process ${pid}.`);
		}
	}
	if (busy.length) throw new AccountError(`Close the Claude sessions in slot ${slot} first. Processes: ${busy.join(", ")}.`);
}

// Resolve Pi's dist/bundle/cli.js (or dist/cli.js) through the selected runtime, not the kit's development dependencies.
function pi(file) {
	const dir = dirname(realpathSync(runtime));
	const path = join(basename(dir) === "bundle" ? dirname(dir) : dir, file);
	if (!existsSync(path)) throw new AccountError("Pass the program of the Pi package, not a wrapper script. The account command reads the modules beside it.");
	return import(pathToFileURL(path));
}

async function codexReader() {
	const { readStoredCredential } = await pi("core/auth-storage.js");
	return provider => {
		const saved = readStoredCredential(provider, join(profile, "auth.json"));
		return saved?.type === "oauth" && saved.accountId && saved.access && saved.refresh ? saved : undefined;
	};
}

async function settingsManager() {
	const { SettingsManager } = await pi("core/settings-manager.js");
	const settings = SettingsManager.create(profile, profile, { projectTrusted: false });
	if (settings.drainErrors().length) throw new AccountError("Check the profile settings.json.");
	return settings;
}

async function loginCodex() {
	const read = await codexReader();
	if (slot !== "1" && !read(PRIMARY_CODEX_PROVIDER)) throw new AccountError(`First run: ${command} login codex 1`);
	const { ModelRuntime } = await pi("core/model-runtime.js");
	const { runAuthLogin } = await pi("cli/auth-login.js");
	const { createProcessLoginTerminal } = await pi("cli/auth-terminal.js");
	const { applyHttpProxySettings, configureHttpDispatcher } = await pi("core/http-dispatcher.js");
	const controller = new AbortController();
	const interrupt = () => controller.abort();
	const terminal = createProcessLoginTerminal(interrupt);
	if (!terminal.interactive) throw new AccountError("Run login in an interactive terminal.");
	const settings = await settingsManager();
	applyHttpProxySettings(settings.getGlobalSettings().httpProxy);
	configureHttpDispatcher(settings.getHttpIdleTimeoutMs());
	process.env.PI_OFFLINE = "1"; // runAuthLogin refreshes the catalog after sign-in. Keep that refresh local.
	// Pi's file store creates auth.json even on read. Open it only for the write after a successful sign-in.
	const { AuthStorage } = await pi("core/auth-storage.js");
	let store = AuthStorage.inMemory();
	const credentials = {
		read: (...args) => store.read(...args),
		list: (...args) => store.list(...args),
		async modify(provider, change, options) {
			if (provider !== account.provider) throw new AccountError("Unexpected provider.");
			store = AuthStorage.create(join(profile, "auth.json"));
			const saved = await store.modify(provider, change, options);
			pending = "the local Pi sign-in";
			return saved;
		},
	};
	const modelRuntime = await ModelRuntime.create({ modelsPath: null, credentials, allowModelNetwork: false });
	const base = modelRuntime.getProvider(PRIMARY_CODEX_PROVIDER);
	const oauth = base.auth.oauth;
	let refusal;
	// ModelRuntime writes only after this provider returns. Check all three slots, even ones hidden in settings.
	modelRuntime.registerNativeProvider({ ...base, id: account.provider, name: account.label,
		getModels: () => [], getAllModels: () => [], refreshModels: undefined, refreshModelsAuth: undefined,
		auth: { oauth: { ...oauth, async login(interaction, options) {
			const credential = await oauth.login(interaction, options);
			try { assertUniqueAccountIdentity(credential.accountId, account, accounts, read); }
			catch (error) { refusal = error.message; throw error; }
			return credential;
		} } },
	});
	process.on("SIGINT", interrupt);
	process.on("SIGTERM", interrupt);
	try {
		const code = await runAuthLogin([account.provider, ...args.slice(3)], {
			modelRuntime, agentDir: profile, cwd: profile, signal: controller.signal,
			getDeviceId: () => settings.getGlobalSettings().deviceId,
			terminal: { ...terminal, error() {}, // Never pass through upstream error bodies.
				write: line => terminal.write(line.replace(`pi auth login ${account.provider} --no-browser`, `${command} login codex ${slot} --no-browser`)) },
		});
		if (code) throw new AccountError(refusal ?? (pending ? "Pi saved the login but could not finish." : "Codex sign-in failed or was cancelled."));
	} finally {
		process.off("SIGINT", interrupt);
		process.off("SIGTERM", interrupt);
		await modelRuntime.settleCredentialWrites();
	}
}

function registerCodex() {
	pending = "codex-accounts/settings.json";
	const path = codexAccountsSettingsPath(profile);
	if (!existsSync(path)) return;
	const raw = JSON.parse(readFileSync(path, "utf8"));
	validateCodexAccounts(raw);
	if (raw.accounts.some(row => row.provider === account.provider)) return;
	raw.accounts.push(account);
	claude.writeAtomic(realpathSync(path), raw);
}

function agyStatus(agy) {
	return spawnSync(agy, ["login", "--status"], { stdio: "ignore", timeout: 15_000, killSignal: "SIGKILL" }).status;
}

function antigravityStatus() {
	const agy = agyCommand();
	const code = agy && agyStatus(agy);
	const state = !agy ? "agy not on PATH" : code === null ? "status unavailable" : code === 0 ? "signed in" : "no login";
	let at;
	try { at = JSON.parse(readFileSync(antigravityReadingPath(), "utf8"))?.at; } catch { /* No usable reading. */ }
	const age = Number.isFinite(at) && at > 0 ? Date.now() - at : -1;
	const reading = age < 0 ? "no reading" : `last reading ${Math.floor(age / 1000)}s ago`;
	console.log(`Antigravity: ${state}, ${reading}`);
}

function quotaResult(result) {
	if (result.kind === "reading") {
		const percent = result.reading.windows[0]?.percent;
		return percent === undefined ? "agy reported no Gemini 7-day quota." : `Gemini 7d: ${Math.round(percent)}% left.`;
	}
	if (result.reason === "back-off") return `Quota checks back off until ${new Date(result.until).toISOString()}.`;
	if (result.reason === "api-key") return "An API key has no account quota.";
	if (result.reason === "no-agy") return "Cannot read quota without agy on PATH.";
	return "agy returned no usable quota reading.";
}

async function loginAntigravity() {
	if (!process.stdin.isTTY || !process.stdout.isTTY) throw new AccountError("Run login in an interactive terminal.");
	const agy = agyCommand();
	if (!agy) throw new AccountError("Cannot find agy on PATH.");
	const login = spawnSync(agy, ["login", ...args.slice(2)], { stdio: "inherit" });
	if (login.status !== 0) throw new AccountError("Antigravity sign-in failed or was cancelled.");
	if (agyStatus(agy) !== 0) throw new AccountError("agy could not confirm the Antigravity sign-in.");
	try {
		console.log(`Signed in. ${quotaResult(await refreshAntigravity())}`);
	} catch {
		console.error(`Signed in. Cannot save the quota reading to ${antigravityReadingPath()}.`);
		process.exitCode = 3;
	}
	if (antigravitySignInMtime(homedir()) === undefined && (await loadLocalSettings()).antigravityUsage === "auto") {
		console.log(`Without a sign-in file, the footer reads Antigravity only with "antigravityUsage": "on" in ${settingsPath()}.`);
	}
}

async function status() {
	const active = JSON.parse(table("active", "--check"));
	const report = withClaude ? claude.status() : undefined;
	if (report?.recovery) console.log(report.recovery);
	const read = await codexReader();
	const path = join(profile, "settings.json");
	const provider = existsSync(path) && JSON.parse(readFileSync(path, "utf8").replace(/^\uFEFF/, "")).defaultProvider;
	const current = providerSlot(provider);
	for (const family of withClaude ? ["claude", "codex"] : ["codex"]) {
		const isClaude = family === "claude", label = isClaude ? "Claude" : "Codex";
		const local = isClaude ? report.slots.find(s => s.active)?.slot : current;
		const selected = active?.[family];
		for (const n of SLOTS) {
			const signedIn = isClaude ? report.slots.find(s => s.slot === n).login : read(accounts[Number(n) - 1].provider);
			const states = [signedIn ? "signed in" : "no login"];
			if (n === local) states.push(isClaude ? "live" : "new Pi sessions");
			if (n === selected) states.push("Role models");
			if (!meterEnabled(family, n)) states.push("meter off");
			console.log(`${label} ${n}: ${states.join(", ")}`);
		}
		if (local && selected && local !== selected) console.log(`${label} accounts differ. To use ${local} in both places: ${command} use ${family} ${local}`);
	}
	if (withAgy) antigravityStatus();
	if (report && !report.recovery && !report.liveSaved) console.log(`Save the live Claude login first: ${command} adopt claude <slot>`);
	if (!current) console.log("New Pi sessions do not default to direct Codex.");
	if (!active) console.log("This host has no Herdr model table.");
}

let pending;
async function main() {
	if (["help", "--help"].includes(verb) && args.length === 1) return console.log(help);
	if (!profile || !isAbsolute(profile)) throw new AccountError("Run this command from the profile launcher.");
	if (verb === "status" && args.length <= 1) return status();
	if ((family === "claude" && !withClaude) || (family === "antigravity" && !withAgy)) {
		throw new AccountError(`${family === "claude" ? "Claude" : "Antigravity"} accounts are not part of this kit edition. It manages Codex accounts only.\n${help}`);
	}
	if (family === "antigravity") {
		if (verb !== "login" || args.length !== (slot === "--no-browser" ? 3 : 2)) {
			throw new AccountError(`Antigravity has one login per host and no slots. Run: ${command} login antigravity [--no-browser]`);
		}
		return loginAntigravity();
	}
	const browserOption = verb === "login" && family === "codex" && option === "--no-browser";
	if (!SLOTS.includes(slot) || !["claude", "codex"].includes(family) || args.length !== (browserOption ? 4 : 3)) throw new AccountError(help);
	if (verb === "adopt" && family === "claude") {
		claude.adopt(slot);
		return console.log(`Claude ${slot} holds the live login. To update Role models: ${command} use claude ${slot}`);
	}
	if (verb === "login") {
		if (family === "codex") {
			await loginCodex();
			registerCodex();
		} else if (claude.login(slot).status !== 0) throw new AccountError("Claude sign-in failed or was cancelled.");
		pending = "registration in the Herdr model table";
		if (JSON.parse(table("active", "--check"))) {
			const skipped = table("add", family, slot);
			if (skipped) console.log(skipped);
		}
		return console.log(`Signed in. Next: ${command} use ${family} ${slot}`);
	}
	if (verb !== "use") throw new AccountError(help);
	const hasTable = JSON.parse(table("use", "--check", family, slot));
	if (family === "claude") {
		checkSessions();
		claude.use(slot);
		console.log(`Claude ${slot} is live. Running sessions may switch logins. This is not verified.`);
	} else {
		const read = await codexReader();
		if (!read(account.provider)) throw new AccountError(`No login. Run: ${command} login codex ${slot}`);
		const settings = await settingsManager();
		registerCodex();
		const { defaultProvider, defaultModel, enabledModels } = settings.getGlobalSettings();
		if (providerSlot(defaultProvider)) {
			const model = `${account.provider}/${defaultModel}`;
			pending = "the Pi profile settings";
			if (defaultModel && Array.isArray(enabledModels) && !enabledModels.includes(model)) settings.setEnabledModels([...enabledModels, model]);
			settings.setDefaultProvider(account.provider);
			await settings.flush();
			if (settings.drainErrors().length) throw new AccountError("Pi could not save the profile settings.");
			console.log(`${account.label} is the default for new Pi sessions.`);
		} else console.log("The profile does not default to direct Codex. Its default stays unchanged.");
		console.log("Running Pi sessions keep their provider.");
	}
	pending = "the meter preference";
	setMeter(family, slot, true);
	if (!hasTable) return console.log("This host has no Herdr model table.");
	pending = "registration and selection in the Herdr model table";
	const skipped = table("use", family, slot);
	if (skipped) console.log(skipped);
	console.log(`Role models now uses ${family} ${slot}. Reopen the window to see the change.`);
}

try { await main(); }
catch (error) {
	if (pending) console.error(`The login is saved. Check ${pending}, then run: ${command} use ${family} ${slot}`);
	else console.error(error instanceof AccountError ? error.message.replace(/claude-account (login|adopt|use)/g, `${command} $1 claude`) : "Check the local account files.");
	process.exitCode = pending || error.partial ? 3 : 2;
}
