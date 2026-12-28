#!/usr/bin/env node
// SessionStart hook: a session in the first tab of a space of the Herdr app becomes its coordinator
// (`init.py --session-start` of the herdr skill). It prints nothing and exits 0 on every path.
import { claimAtStart } from "./coordinator-start-run.mjs";

// A `claude -p` or SDK run inherits HC_TERMINAL_ID of the terminal that starts it. A subagent runs SubagentStart instead.
if (process.env.HC_TERMINAL_ID && !/^sdk-/.test(process.env.CLAUDE_CODE_ENTRYPOINT ?? "")) await claimAtStart();
process.exit(0);
