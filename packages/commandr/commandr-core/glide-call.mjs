// The child process of the GLiDE judge: one POST, then it ends. The pass is synchronous, so it waits for this process.
// Standard input: {url, body, timeoutMs}. The key comes only from the variable GLIDE_API_KEY.
// Standard output: {status, text} for the status 200, {status} for another status, {error} for no reply. It prints no key
// and no body of an error reply (the body can hold the question).
// A reply of the status 200 has at most MAX_REPLY_BYTES: the child stops the read of a larger one. In JSON on standard
// output a byte takes at most 6 bytes (`\u0000`), so the output stays below the bound of the parent (4 MiB).

const MAX_REPLY_BYTES = 512 * 1024;

let input = "";
process.stdin.setEncoding("utf8");
for await (const chunk of process.stdin) input += chunk;
const { url, body, timeoutMs } = JSON.parse(input);
let out;
try {
	const res = await fetch(url, {
		method: "POST",
		// The key and the question go to the named address only.
		redirect: "error",
		headers: { "content-type": "application/json", authorization: `Bearer ${process.env.GLIDE_API_KEY}` },
		body: JSON.stringify(body),
		signal: AbortSignal.timeout(timeoutMs),
	});
	if (res.status !== 200) out = { status: res.status };
	else {
		const parts = [];
		let size = 0;
		for await (const chunk of res.body) {
			size += chunk.length;
			if (size > MAX_REPLY_BYTES) break;
			parts.push(chunk);
		}
		out = size > MAX_REPLY_BYTES ? { error: "reply too large" } : { status: 200, text: new TextDecoder().decode(Buffer.concat(parts)) };
	}
} catch (err) {
	out = { error: err?.name === "TimeoutError" ? "timeout" : String(err?.cause?.code ?? err?.name ?? "error").slice(0, 40) };
}
process.stdout.write(JSON.stringify(out), () => process.exit(0));
