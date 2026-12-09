import os from "node:os";
// Remote mode reads the key `remote` of the servr config file under XDG_CONFIG_HOME (src/compare-remote.js). No
// test reads the config file or Walkr runtime environment of the outer user: XDG_CONFIG_HOME names a directory that
// does not exist, and outer Walkr runtime variables are cleared before tests run. Each test file that starts the CLI
// or the server imports this module first, so the rule holds also in a single-file run (`node --test test/compare.test.js`);
// the `npm test` preload (no-sheprd-link.js) imports it too. compare-remote.test.js and sheprd-link.test.js set their
// own values for their children.
process.env.XDG_CONFIG_HOME = `${os.tmpdir()}/walkr-test-no-config-${process.pid}-${Date.now()}`;
for (const name of [
  "HUMAN_REVIEW_COMPARE_ROOT",
  "HUMAN_REVIEW_FEEDBACK_ROOT",
  "HUMAN_REVIEW_STATE_DIR",
  "HUMAN_REVIEW_HOSTED",
  "HUMAN_REVIEW_PORT",
  "HUMAN_REVIEW_BIND",
  "HUMAN_REVIEW_ALLOWED_HOSTS",
  "HUMAN_REVIEW_IDLE_MS",
  "HUMAN_REVIEW_SWEEP_MS",
  "HUMAN_REVIEW_APP",
  "SERVR_SSH_COMMAND",
  "WALKR_SHEPRD_CONNECT",
  "HC_TERMINAL_ID",
  "HERDR_ENV",
  "HERDR_PANE_ID",
  "HERDR_WORKSPACE_ID",
]) {
  delete process.env[name];
}
