#!/usr/bin/env node
// The report of the gate trial (see `src/gate-report.mjs` and the README, part "The gate trial"):
//   node packages/memory-chain/scripts/gate-report.mjs [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--sessions <folder>]...
import { main } from "../src/gate-report.mjs";

const code = main(process.argv.slice(2));
// Wait for standard output to drain before the exit.
process.stdout.write("", () => process.exit(code));
