# Installed environment architecture

This page and the interactive page `docs/architecture.html` show what a selected Pi profile uses after the installation: the process, the files and the possible recipients of your data. They are a runtime map, not a scan of your machine.

## Open the interactive page

Git does not track the page. Build it from the root of the clone, then open `docs/architecture.html` from disk in a browser:

```sh
python3 scripts/architecture_build.py
```

The page needs no server, network, font download or other file. A repository web view can show the HTML source instead of the page.

The build follows the edition of the clone (the marker files that `packages/servr/server/edition.py` reads). It leaves out each module of a harness that the edition does not have, with its links and each sentence about that harness.

## Runtime map

You interact with Pi in a terminal, optionally inside a Herdr workspace. The start line selects a profile through `PI_CODING_AGENT_DIR` and starts the `pi` command from your shell. Pi reads the settings of that profile and loads its enabled extensions and skills. Core Pi does not require any optional module.

| Scope | What lives there |
| --- | --- |
| Selected profile | Settings, native login in `auth.json`, sessions, installed npm modules, caches and optional Hermes memory. |
| Clone | The in-tree runtime modules. The profile settings refer to absolute paths inside the clone. |
| Account or project | The LLM Wiki vault, OpenViking client state, the OS keyring and working project files. Their exact scopes differ. |
| Service endpoint | A chosen model provider, direct inference server, optional gateway, remote memory store or tool service. |

### What a profile separates

- A profile is a configuration directory, not an operating-system sandbox. Pi tools keep the file and shell permissions of your account.
- Trusted project settings can override profile settings.
- A second profile gets no copied authentication, sessions or profile-local memory. The start line can still inherit provider keys from its shell, independently of a native login.
- Profiles can share account state outside their directories. Switching profiles does not roll that data back.

### Where your data can go

- **Model:** it receives the prompt context, including recalled memory and tool results in the conversation. A local memory store does not guarantee that recalled content stays on your machine.
- **Model route:** native provider login, direct inference and an optional gateway are alternatives. Only the gateway route forwards through that gateway to its upstream provider.
- **Optional services:** they receive data only through their enabled, configured clients and the relevant operation. Some modules make automatic calls, not only explicit tool calls:
  - OpenViking can capture turns.
  - AgentCore sends each typed prompt to AWS as a recall query and has no capture path. Its propose tool sends a text to AWS only after the person confirms it.
  - Usage modules can send account tokens to provider usage endpoints.
  - Wiki embeddings need their own settings.

The node details of the interactive page link to the source documents for these conditions.

## Read the interactive page

The page has one tab for each view, from the installed environment to a catalog of each manifest component. Each view opens with its summary. The catalog shows what is available, not what you selected.

| Term | Meaning on this page |
| --- | --- |
| Core | Required for a Pi session. |
| Optional | Available only when selected and supplied with its prerequisites. The page does not imply installation. |
| Configured | Settings, references and credentials have been supplied. This does not prove a successful connection. |
| Verified | A recorded check proves a stated behavior for a stated version. This page performs no live verification. |
| Manifest status | The repository's status for a component, not a health result for your machine. |

Placeholders such as `$HOME/tenant-pi` and `$HOME/.pi/profiles/main`, and the example endpoints, do not identify a detected installation.

To move around:

- **View:** select a tab, or press its number key.
- **Node:** click it to read its summary, conditions, files and connections. Double-click it, or press `Enter` on a selected node, to open its context and files.
- **Search:** press `/` to search all views. Choose a result with the arrow keys and `Enter`.
- **Path:** select Path and two nodes to see how they are related. The page marks each step against the direction of an arrow.
- **Tour:** select Tour for the runtime walkthrough and use the arrow keys. A change of tab ends the tour.
- **Move:** drag to pan, scroll to zoom, or press `f` to fit. Press `Esc` to leave a selection, path or opened node.

To read the diagram:

- An arrow points in the direction of the operation, and its label names the operation. The node details describe returned data. Colors distinguish interaction, loading, model requests, local writes and optional memory or service calls.
- Secondary relationships and catalog dependencies have no arrow; the connection panel lists them. An opened node shows context columns and the same panel, not the routes of the parent view.
- On narrow screens, the details and buttons for the nodes are below the diagram.
- A shortened card label ends with an ellipsis. The tooltip and the details have the complete text.
- A link to a repository file works when the page stays in the `docs/` directory of the clone.
- The address keeps the view and the node, for example `architecture.html#view=components&node=mcp`.

## Change the page

Edit the model `docs/architecture/model.json` or the renderer, then build again. Run all commands of this page from the root of the clone. Do not edit only the generated HTML. The builder uses the Python standard library and reads the model and `config/manifest.json`.

```sh
python3 scripts/architecture_build.py
python3 scripts/architecture_build.py --check
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_architecture_build -q
python3 scripts/doc_check.py
python3 scripts/publish_check.py
python3 scripts/publish_check.py --public
```

`--check` writes nothing and fails when the bytes on disk differ from the build. `python3 scripts/architecture_build.py --help` lists the options. The tests check determinism, manifest coverage, file references, public-content rules and connector routes.

### Browser checks

These checks are optional. They need an existing Python Playwright installation with its Chromium browser, and they install nothing. When you ask for them and the browser is missing, the check fails.

They open the generated files directly, block network requests, render both available editions at desktop and narrow sizes, inspect the actual text geometry and test navigation. To keep the screenshots, first set `ARCHITECTURE_SCREENSHOT_DIR` to an existing directory outside the clone.

```sh
ARCHITECTURE_BROWSER_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_architecture_build -q
```

### Local edition

The local edition shows recorded values of one host, for development only, and can add a Local records view. The builder does not scan the host or discover recorded plans.

Warning: the local edition holds host values. Never publish it. Put host values only into `docs/architecture/local-values.json`, never into the public model. Keep that file and `docs/architecture-local.html` untracked: `.gitignore` names both, and the publish check excludes them.

1. If you have no `docs/architecture/local-values.json` yet, create it with this start:

   ```json
   {"values": {}, "planned": [], "views": {}, "tour": []}
   ```

2. Add what you need:
   - `values`: the replacements of placeholders. A new placeholder must be used in the added views or tour. The public model must use every public placeholder, and an unknown name fails the build.
   - `planned`: the names of placeholders that hold a plan. A node that uses one gets the tag `planned value, not a record`.
   - `views`: additions to a view. For a separate tab, add a complete view with its own `id`, `label`, `summary`, `groups`, `nodes` and `edges`.
   - `tour`: extra steps.
3. Build and check the page. The build writes `docs/architecture-local.html` and does not change the values file:

   ```sh
   python3 scripts/architecture_build.py --local
   python3 scripts/architecture_build.py --local --check
   ```

### Model and geometry

| Field | Contract |
| --- | --- |
| Group `x`, `y`, `cols`, `nodeW`, `gapY` | Position and grid dimensions. Groups must not overlap. |
| View `boundaries` | Optional outer scope frames with explicit dimensions. These describe scope, not sandbox enforcement. |
| Node `id`, `group`, `kind` | Unique identity, containing group and legend color. |
| Node `label`, `sub`, `summary`, `tags` | Card text and detailed explanation. |
| Node `files`, `doc`, `script` | Evidence paths. Public repository paths must exist in the publish set. |
| Node `drill` | Related view offered in the details panel. |
| Node `component` | Manifest ID. Exactly one catalog node represents each manifest component. |
| Edge `from`, `to`, `label`, `style` | Endpoints, operation and line style. |
| Edge `points`, `labelAt` | Orthogonal route coordinates and label baseline. Required for a visible connection. |
| Edge `detailOnly` | Keep a secondary relationship in details, search context and path finding without drawing it. |

- A visible connector uses its own lane, not a curve through unrelated cards. It can cross the frame of its source or destination at right angles. It must not run along a frame border or pass through another card, frame title or label.
- Labels must clear cards, all frame borders and other labels.
- The browser checks use the actual SVG text bounds. A collision check of the component cards alone does not satisfy this contract.

A refused model gives one `rule: field` line on standard error and exit code 2, and the builder writes nothing.
