#!/usr/bin/env node
// The usage ledger (see `src/usage-report.mjs` and the README, part "The usage ledger"):
//   node packages/memory-chain/scripts/usage-report.mjs [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--store <folder>] [--out <file>] ...
import { main } from "../src/usage-report.mjs";

const code = await main(process.argv.slice(2));
// Wait for standard output to drain before the exit.
process.stdout.write("", () => process.exit(code));
