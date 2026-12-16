// Run the file-store tests as a non-Mac platform in this isolated test process and its children.
// A different HOME alone does not isolate Claude Code from the user's Keychain.
export const fileEnv: NodeJS.ProcessEnv = {};
if (process.platform === "darwin") {
	Object.defineProperty(process, "platform", { value: "freebsd" });
	fileEnv.NODE_OPTIONS = "--import=" + import.meta.url;
}
