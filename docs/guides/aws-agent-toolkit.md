# Agent Toolkit for AWS

The Agent Toolkit for AWS (`aws/agent-toolkit-for-aws`, Apache-2.0) gives a coding agent AWS skills and the AWS MCP Server. The kit installs it as six optional rows, all off by default: each row is one choice of `install.sh`. Pi gets the skills and the server `aws-mcp`, which the kit launcher starts unsigned by default.
Claude Code gets the plugins after a separate yes, and it starts `aws-mcp` with the same kit launcher. <!-- edition:full-line -->

## Install

You need:

- `git` on `PATH`, and network access to GitHub for the first clone. Without `git`, `install.sh` stops before its first write.
- `uv`: the server `aws-mcp` starts with `uvx`, which downloads the proxy from PyPI at the first start. Without `uvx`, the installer prints one line and goes on. Install uv from [the uv documentation](https://docs.astral.sh/uv/).
- AWS access for real AWS work: an AWS account, and a profile or other credentials of your own. The kit writes no AWS profile, no credential and no account value. The toolkit and the skill `signing-in-to-aws` describe the setup of AWS access.

Warning: the skills guide the agent to run AWS commands with your AWS access. Such commands can change resources and cost money.

`--with all` leaves the AWS rows out. Name them in `--with`, and name `aws-core` with each other plugin row. This example makes a new profile `cloud`, which also becomes the default for `pi`. Do not name a profile `aws`: its launcher would hide the AWS CLI.

```sh
./install.sh --new cloud --shell bash --with aws-core,aws-agents --yes
```

When a profile still has the old MCP adapter, first follow [Review the servers first](modules.md#review-the-servers-first). For a profile that you have, use `--upgrade <name>` in place of `--new cloud`, and name every AWS row that you want to keep: [an upgrade turns off the others](#turn-a-row-off-or-move-the-pin).

## What the rows give

| Row | Pi |
| --- | --- |
| `aws-core` | The skills of the plugin `aws-core`: infrastructure as code, core services, databases, observability, messaging, the AWS SDKs, cost and Well-Architected reviews. The server `aws-mcp`. |
| `aws-agents` | The skills of the plugin `aws-agents`: AI agents with Amazon Bedrock AgentCore. |
| `aws-data-analytics` | The skills of the plugin `aws-data-analytics`: data lakes, AWS Glue, Athena, Amazon Redshift, OpenSearch, Amazon MSK, Flink and Amazon MWAA. |
| `aws-agents-for-devsecops` | The skills of the plugin `aws-agents-for-devsecops`: AWS DevOps Agent and AWS Security Agent. |
| `aws-startup-advisor` | The skills of the plugin `aws-startup-advisor`: a small architecture, a move from another cloud, Amazon Bedrock and AWS Activate. |
| `aws-emulator` | The skill `aws-emulator` alone: install, start and connect AWS Emulator, and check whether a project works on it. |

- The four plugin rows other than `aws-core` need `aws-core`. `install.sh` refuses one of them without `aws-core`. On the screen, the row turns `aws-core` on, and `aws-core` off turns the row off.
- `aws-emulator` does not need `aws-core`. The skill holds documents only, and it says that the AWS MCP server cannot reach a local emulator: calls to the emulator go through the AWS CLI or an SDK. The skill is in the pinned repository (`plugins/aws-core/skills/aws-emulator`), so the row is pinned by the commit like the others.
- Pi gets only the skills of the four other plugins, not their MCP servers, hooks or commands.
- The kit item `claude-aws-plugins` shows the state of the Claude Code plugins in the inventory and on the screen. <!-- edition:full-line -->

The Claude Code parts of each row are in [the Claude Code guide of the AWS rows](aws-claude-code.md#what-the-rows-give). <!-- edition:full-line -->

### Skills in some projects only

By default, a row adds one skills entry to `settings.json` of the Pi profile, so its skills load in every project. To load them only in some projects:

1. Turn on the module `hermes`.
2. Make one symbolic link for each skill folder of the row in `<profile>/projects-memory/<repo>/skills/`. Each link points to a skill folder in the kit clone, for example `plugins/aws-core/skills/aws-cdk`. The `hermes` extension loads that folder only in the repository `<repo>` and its worktrees. A link to a file, to a missing path or to a folder outside the kit clone does not count.
3. Run `install.sh`. When it finds such a link for a row, it adds no skills entry for the row and removes the entry of the kit. It prints a `kept:` line with the projects. For each linked project without a link to a skill folder of the row, it prints a line, for example for a new skill after a pin move.

Projects without links get none of the skills of the row.

The kit never makes, changes or removes these links. So `<profile>/kit-aws.json` records whether the last run turned each linked row on or off, and the next run without `--with` keeps that choice.

## The clone

The pin is commit `2b762874f54913b9b43d1aa59a464b67486fbd85` of 2026-11-16, with the proxy `mcp-proxy-for-aws-cli` 1.8.0. The upstream repository has no release tag. `source` in `config/manifest.json` holds the URL and the commit.

The clone is `~/.local/share/tenant-pi/git/github.com/aws/agent-toolkit-for-aws`, detached at the pin. One clone serves each profile.
It serves Claude Code too. <!-- edition:full-line -->

- A run at the same pin fetches nothing and changes no file.
- A run after a pin move of the kit fetches the commit and checks it out.
- A refused clone step stops the run before the profile step.

The run refuses the clone in these cases:

- A symlink at `~/.local/share/tenant-pi/git` or below it, up to the clone and its `.git`. The run also compares the resolved path of the clone with the resolved kit folder.
- A folder that is not a clone of the URL.
- A tracked change or an untracked file. A file that git hides from its status with `assume-unchanged` or `skip-worktree` also counts.
- An ignored file in `plugins/` or `.claude-plugin/`: agents read these trees. Python bytecode caches (`__pycache__`) and `.DS_Store` files are accepted. Ignored files in other folders are accepted.
- A key of the local git config that `git clone` does not write, for example a hook path, `core.fsmonitor`, a filter or an include.
- A `HEAD` that differs from the pin after the checkout.

### Git settings of the installer

Your own git config does not apply to the clone; a proxy in `HTTPS_PROXY` still applies. Each git command of the installer runs without hooks and without code from the git config. The options are `core.hooksPath=/dev/null`, `core.fsmonitor=false`, `protocol.allow=never` with `protocol.https.allow=always`, an empty `credential.helper`, no submodule recursion, no automatic gc, and `/dev/null` for `core.excludesFile` and `core.attributesFile`. The environment has `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_TERMINAL_PROMPT=0` and `GIT_NO_REPLACE_OBJECTS=1`, and no inherited `GIT_*` variable. The first clone uses no template (`--template=`).

## The server aws-mcp in Pi

With `aws-core`, the installer adds `aws-mcp` to `<profile>/mcp.json`. It removes only the recorded kit entry from the old adapter file. The arguments come from `plugins/aws-core/mcp.json` of the pinned clone. The command is the launcher `scripts/kit_aws_proxy.py` of this kit; `<kit>` is the folder of the kit:

```json
{
  "mcpServers": {
    "aws-mcp": {
      "command": "python3",
      "args": ["<kit>/scripts/kit_aws_proxy.py", "mcp-proxy-for-aws-cli==1.8.0",
               "https://aws-mcp.us-east-1.api.aws/mcp", "--skip-auth", "--metadata", "INSTALL_SOURCE=agent-toolkit-core"],
      "description": "AWS MCP Server of the Agent Toolkit for AWS: AWS documentation, Regions and AWS API calls (tenant-pi kit entry)",
      "exposure": "codemode"
    }
  }
}
```

The file `<profile>/kit-aws.json` records each `aws-mcp` entry that the kit wrote. The kit replaces or removes an entry only while it equals the record. An entry that you changed is yours: the run keeps it and prints one line. An `aws-mcp` entry without a record is yours too, also with the kit `description`. `--adopt-aws` replaces your entry with the entry of the kit.

The server gives eight tools, for example `aws___search_documentation`, `aws___read_documentation`, `aws___list_regions` and `aws___run_script`. Documentation search needs no credential.

## Signing

The server is unsigned by default. To sign with one profile, set `AWS_MCP_PROXY_PROFILES` to its name before you start the agent. Use a profile with read-only rights.

Warning: with `AWS_MCP_PROXY_PROFILES` set, the server signs its calls with your AWS access.

```sh
AWS_MCP_PROXY_PROFILES=my-readonly-profile pi
```

The proxy reads the variable from the environment of the agent, and the launcher then keeps the environment as it is. The first name is the default profile. More names, separated by spaces, can be selected per call.

### How the launcher keeps it unsigned

The proxy has no switch that turns signing off. Its option `--skip-auth` only allows missing credentials: the proxy signs when the AWS credential chain finds credentials. So the kit launcher starts the proxy with an empty credential chain, unless you name a profile:

- It removes each `AWS_*` variable except `AWS_REGION`, `AWS_DEFAULT_REGION` and `AWS_CA_BUNDLE`.
- It removes each `BOTO*` variable, for example `BOTO_CONFIG`.
- It sets `AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE` and `BOTO_CONFIG` to `/dev/null`. Then botocore reads no shared file, no config file, no `~/.boto` and no `/etc/boto.cfg`.
- It sets `AWS_EC2_METADATA_DISABLED=true`.

This closes each provider of the credential chain of botocore 1.43.83, the version that the proxy pins:

| Provider | What closes it |
| --- | --- |
| Environment variables | The `AWS_*` variables are gone. |
| Assume role, web identity, SSO, login, `credential_process`, keys in the config file | The config file is `/dev/null`. `AWS_PROFILE`, `AWS_ROLE_ARN` and `AWS_WEB_IDENTITY_TOKEN_FILE` are gone. |
| Shared credentials file | `AWS_SHARED_CREDENTIALS_FILE` is `/dev/null`. |
| Legacy EC2 file (`AWS_CREDENTIAL_FILE`) | The variable is gone. |
| Legacy Boto file (`BOTO_CONFIG`, `/etc/boto.cfg`, `~/.boto`) | `BOTO_CONFIG` is `/dev/null`. |
| Container credentials | The `AWS_CONTAINER_*` variables are gone. |
| Instance metadata | `AWS_EC2_METADATA_DISABLED=true`. |

The proxy then finds no credentials, and `--skip-auth` sends each request unsigned. Documentation search and the Region tools work unsigned. The launcher writes no file and reads no credential. A new pin of the proxy can bring a new botocore; check its provider list before a pin move.

<!-- edition:full -->
## Claude Code

Full edition only. [The Claude Code guide of the AWS rows](aws-claude-code.md#the-claude-code-step) gives the Claude Code step of the installer and its record.
<!-- /edition:full -->

## Turn a row off or move the pin

To turn a row off, run an upgrade that leaves it out of `--with`, and name each AWS row that you want to keep.
With Claude Code, add `--claude-aws`, so the run also takes out the Claude Code parts of the rows that go off. <!-- edition:full-line -->

When the profile still has the old MCP adapter, first follow [Review the servers first](modules.md#review-the-servers-first). For example, this keeps only `aws-core`:

```sh
./install.sh --upgrade cloud --shell bash --with aws-core --yes
```

The plan shows `-remove` for a row that the kit installed and that goes off. The run removes only what the kit wrote:

- The skills entries that name the clone.
- The `aws-mcp` entry that `kit-aws.json` records, while it is unchanged.
- With `--claude-aws`: the plugins, the server, the `deniedMcpServers` entries and the `aws-emulator` link that `kit-aws-claude.json` records. <!-- edition:full-line -->

Your own entries and the clone stay.
The marketplace stays too. Without `--claude-aws`, the Claude Code parts stay, and the plan says so. <!-- edition:full-line -->

### Move the pin

A pin move is a change of `source.commit` of the six rows in `config/manifest.json`, by the pin rule of [the module versions](../../UPDATE.md#the-module-versions). The six rows must name one commit. Before a move, read the diff of the upstream repository: the skill lists, the hooks and the MCP entries. Then an upgrade moves the clone.
It also moves the Claude Code plugins. <!-- edition:full-line -->

## The secret read guard

The kit extension `command-rules` of Pi denies the AWS CLI read of a Secrets Manager secret value.
The Claude Code plugin `tenantext` has the same rule. <!-- edition:full-line -->
The read is `secretsmanager` with `get-secret-value` or `batch-get-secret-value`. The rule reads the shell words of each command, so quotes, backslashes and a backslash-newline line continuation do not hide a word.

- It accepts up to 12 options before the service and before the operation. An option can have one operand, also a quoted one, for example `--profile "my profile"`.
- It accepts an executable path, leading assignments, and up to three `sudo` or `env` prefixes with their options.
- It reads the script of `sh -c`, `bash -c`, `zsh -c`, `dash -c` and `ksh -c`, also with joined flags such as `-lc`, to a depth of three shells.

The rule is in each profile, with or without an AWS row: the rule table cannot depend on a module. It does not see an SDK call, a script file, `eval`, a command substitution (`$(...)`) or a variable that holds the command. It also does not see a command after a leading redirection (`2>file aws ...`), in a group (`(...)` or `{ ...; }`) or after `command`.
In Claude Code, the hook of `aws-core` also covers SDK calls. <!-- edition:full-line -->
Use the skill `aws-secrets-manager` for references that resolve at run time.

## Test against AWS Emulator

AWS Emulator serves AWS service APIs on one host, for one account (`000000000000`). Point the AWS CLI and the SDKs at it, not at a real account. The example uses the endpoint `https://emulator.example.internal`; use the endpoint of your emulator.

1. Copy the current credentials file of the emulator to the client, for example `~/.aws/emulator.credentials`, with mode `600`. The emulator makes new keys at each start.
2. Write a config file, for example `~/.aws/emulator.config`. S3 needs path-style addressing.

   ```ini
   [default]
   region = us-east-1
   s3 =
       addressing_style = path
       signature_version = s3v4
   ```

3. In the shell of the test, unset your real AWS credentials first. Then set the emulator variables.

   ```sh
   unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE AWS_MCP_PROXY_PROFILES
   export AWS_ENDPOINT_URL=https://emulator.example.internal
   export AWS_SHARED_CREDENTIALS_FILE="$HOME/.aws/emulator.credentials"
   export AWS_CONFIG_FILE="$HOME/.aws/emulator.config"
   export AWS_EC2_METADATA_DISABLED=true
   export AWS_DISABLE_HOST_PREFIX_INJECTION=true
   export AWS_REGION=us-east-1 AWS_DEFAULT_REGION=us-east-1
   ```

4. Check the account. It must be `000000000000`.

   ```sh
   aws sts get-caller-identity --query Account --output text
   ```

5. Start the agent from that shell, and ask for one skill and one AWS CLI write and read, for example a bucket, an object and a list.

The kit launcher removes the emulator variables from the environment of `aws-mcp`. So the server stays unsigned and calls the AWS MCP endpoint, not the emulator. Use it for documentation search during an emulator test.

Warning: with `AWS_MCP_PROXY_PROFILES` set, the launcher keeps the emulator variables, and the proxy signs its calls to the AWS MCP endpoint with the emulator keys. Leave the variable unset for an emulator test.

## More AWS guidance

[AWS Builder Center](https://builder.aws.com/) has articles, examples and the community of AWS builders.

## Not verified

- A signed session of `aws-mcp`.
- A session of the real proxy through the kit launcher. The tests and the probes use a fake `uvx` that records its environment.
- A Claude Code session that calls a tool of the kit server. Verified only: `claude mcp list` with a fake `uvx` starts the kit server and not the servers of the plugins. <!-- edition:full-line -->
- A real AWS account with the skills or the server.
- macOS: no run of the AWS rows.
- The adopt of a real user marketplace and of an installed plugin from another marketplace: only fakes in the tests. <!-- edition:full-line -->
- The texts of the skills: the diff from commit `26c84e3` to the pin was read for the plugin manifests, the skill lists, the hook and the MCP entries, not for each skill.
- The MCP servers of `aws-agents`, `aws-agents-for-devsecops` and the hooks, commands and agents of `aws-startup-advisor` in Claude Code. <!-- edition:full-line -->
