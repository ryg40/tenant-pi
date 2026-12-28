#!/usr/bin/env node
// The hourly check of failed and waiting OpenViking extractions (see `src/extraction-alarm.mjs` and the README, part "The extraction alarm"):
//   node packages/memory-chain/scripts/extraction-alarm.mjs --store <folder>
import { main } from "../src/extraction-alarm.mjs";

process.exitCode = main(process.argv.slice(2));
