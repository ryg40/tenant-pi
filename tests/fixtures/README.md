# Test fixtures

## chat-stream-v1.jsonl

`chat-stream-v1.jsonl` holds 60 lines of the chat stream of the Herdr chat bridge, version 1 (`"v": 1` in the `hello` line). These are the lines that servr sends to a thread page of the section Chatr. [The chat WebSocket](../../packages/servr/docs/chat-websocket.md) describes how servr passes them.

The data is synthetic. The lines are the output of the real bridge program, but of no real session. A script ran the bridge against a fake terminal core and made-up session files. Each text is made up, and so are the model name `demo-model-1` and each path under `/work/demo`. The script is not part of this repository or of the public repository of the Herdr app.

The file itself holds no comment, because a JSON Lines file takes none. The Herdr app keeps the same file.
