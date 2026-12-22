#!/usr/bin/env node
// UserPromptSubmit and PostToolUse (AskUserQuestion) hook: each text that comes in at the prompt of a coordinator,
// and each answer in a question dialog, becomes a note in the duty book of the space (duty.py word).
// It prints nothing on standard output, so it adds no context and blocks nothing. Each fault is one line on standard
// error with exit 0. This hook also runs for agent messages and scheduled prompts: duty.py leaves them out.
import { handOver } from "./duty-word-run.mjs";

// A `claude -p` or SDK run inherits HC_TERMINAL_ID of the coordinator that starts it.
if (process.env.HC_TERMINAL_ID && !/^sdk-/.test(process.env.CLAUDE_CODE_ENTRYPOINT ?? "")) await handOver("claude");
process.exit(0);
