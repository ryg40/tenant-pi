# Test fixtures

## chat-stream-v1.jsonl

Full edition only.

`chat-stream-v1.jsonl` holds 60 lines of the chat stream of the Herdr chat bridge, version 1 (`"v": 1` in the `hello` line). These are the lines that servr sends to a thread page of the section Chatr. `packages/servr/docs/chat-websocket.md` describes how servr passes them.

The data is synthetic. The lines are the output of the real bridge program, but of no real session. A script ran the bridge against a fake terminal core and made-up session files. Each text is made up, and so are the model name `demo-model-1` and each path under `/work/demo`. The script is not part of this repository or of the public repository of the Herdr app.

The file itself holds no comment, because a JSON Lines file takes none. The Herdr app keeps the same file.

## walkr-app/200.html

`walkr-app/200.html` is the fallback page of one build of the Walkr app page (`walkr build`, source hash `19e2428998394818`), unchanged. `tests/test_servr_walkr.py` reads the build files that it names, so the test needs no Node and no build. A new build changes the hashed names but not the form of the paths, so the file needs a new copy only when the build puts its files under another path.

## chat-api/

Full edition only.

`chat-api/list.json` and `chat-api/hello.json` hold synthetic example answers of `GET /chat/api/list` and `GET /chat/api/hello` (contract version 1) for native clients such as `tenant-herdr`. All names, paths, and request IDs are made up.
