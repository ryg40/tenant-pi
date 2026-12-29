# Provider guide: GitHub Copilot, Google AI Ultra, Codex, llama-swap and vLLM

This guide adds model providers to one Pi profile of the kit. Pi connects to each provider directly, with no LiteLLM gateway. Choose your provider in the table, do its steps, then [verify it](#verify).

| Provider | What it is | How Pi reaches it |
| --- | --- | --- |
| [GitHub Copilot](#github-copilot) | The models of a GitHub Copilot plan, from several model makers. | A provider that Pi includes (`github-copilot`). You log in inside Pi. |
| [Google AI Ultra](#google-ai-ultra) | The Gemini models of a Google AI Ultra plan. | A provider that Pi includes (`google-ai-ultra`). You log in inside Pi. |
| [Codex](#codex) | The hosted Codex models of a ChatGPT plan. | A provider that Pi includes (`openai-codex`). You log in inside Pi. |
| [llama-swap](#llama-swap) | A local proxy that starts and stops model servers. It serves an OpenAI-compatible API. | A provider that you register in `models.json` of the profile. |
| [vLLM](#vllm) | A local or LAN inference server. It serves an OpenAI-compatible API. | A provider that you register in `models.json` of the profile. |

The kit runs none of these steps and writes no credential. `install.sh` writes a `models.json` with no provider. You do each step by hand, or an agent does it after you say yes.

## Words in this guide

- `<target>`: the profile directory of `PI_CODING_AGENT_DIR`. The examples use `"$HOME/.pi/profiles/main"`.
- `"$HOME/.local/bin/main"` in a command: the launcher of `main`. For another profile, use its launcher `~/.local/bin/<name>`. Plain `pi` starts the default profile, and a kit launcher overrides `PI_CODING_AGENT_DIR`. For a profile of `--shell none`, use the command of [start without a launcher](../../INSTALL.md#start-without-a-launcher) in place of the launcher path.
- `<pin>`: `runtime.piVersion` in `config/manifest.json`.
- Model alias: the name that the server uses for one model in its API. It is the `id` value in `GET /v1/models`.

## Rules

1. Work in `<target>` only. Do not edit `~/.pi/agent` or another profile.
2. Write no secret into a file. Name a credential by its environment variable.
3. Copy no `auth.json` and no login state between profiles.
4. Keep the real endpoint, the real model alias and the variable name in `<target>`. Do not put them into the clone. The examples here are synthetic.
5. Ask the user for each endpoint and each model. Use no default endpoint and no default model.

## GitHub Copilot

### What Pi includes

Pi 1.12.0 includes the provider `github-copilot`. It gives the models of your Copilot plan: models of Anthropic (Claude), Google (Gemini), OpenAI (GPT), xAI (Grok), Moonshot AI (Kimi) and Microsoft (MAI). It also works with GitHub Enterprise. Pi reads the token of the login from `<target>/auth.json`, or from the variable `COPILOT_GITHUB_TOKEN` when you set it.

The quota meter of the kit is on in a new profile. From the login on, it reads the token and sends it to GitHub, read-only. See [the quota meter of the kit](#the-quota-meter-of-the-kit) before you log in.

### Log in

1. Start the profile with the start line of [the first start](../../INSTALL.md#first-start).
2. Run this inside Pi:

   ```text
   /login github-copilot
   ```

   `/login` with no provider name shows a list. Choose **Sign in with an account**, then **GitHub Copilot**.
3. Pi asks for a GitHub Enterprise domain. Leave it empty for `github.com`.
4. Pi shows a code and an address on GitHub. Open the address in a browser on any machine, sign in to the GitHub account that has the Copilot plan, and enter the code.
5. Pi reads the models of your plan. When a model of the Pi catalog has no policy in your plan yet, Pi turns it on and shows "Enabling models...". Pi stores the result in `<target>/auth.json`. The installer of the kit does not read, write or copy that file. The file holds one entry for each provider login. The `github-copilot` entry is read by the quota meter `copilot-usage` and by `/tenantext-doctor`; the components of other providers read their own entries ([component reads](privacy.md#component-reads-requests-and-writes)). Only Pi writes the file.

Print mode cannot log in. Log in one time in an interactive session. `/logout` removes the login from this profile only.

### Select the model

Ask the user which model they want. Read the list from Pi after the login, because Pi shows a model only when its provider has a credential:

```sh
"$HOME/.local/bin/main" --list-models github-copilot
```

Inside Pi, `/model` shows the same list, with the tag `[github-copilot]`. Press `Ctrl+S` on a model to save it as the default of the profile. For one command, add `--model 'github-copilot/<model>'` to the start line.

Observed in the catalog of Pi 1.12.0 for `github-copilot`: `claude-opus-5.6`, `claude-sonnet-5.6`, `claude-haiku-5.5`, `claude-fable-5.2`, `gemini-helium`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-hydrogen`, `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-luna`, `gpt-5.3-codex`, `grok-4.7`, `kimi-k3.1-pro` and `mai-code-2`, with older versions of some of them. After the login, the list follows what your plan includes. Not tested: which of these models a plan gives.

Do not register a Copilot model in `models.json`. Pi has the model metadata.

### The quota meter of the kit

The `copilot-usage` component of `packages/tenantext` reads the quota of your plan. It is on in a new profile. It sends no request until the profile has a Copilot provider: the Pi login, `COPILOT_GITHUB_TOKEN`, or `github-copilot` as `defaultProvider` or in an `enabledModels` entry of the settings of the profile.

- `/copilot-usage` in Pi asks GitHub and shows the reading: the plan, each limited window (`premium` on a paid plan, `chat` and `compl` on the free plan), the reset time and the source of the token. `/copilot-usage refresh` also updates the footer.
- With `ops-footer` on, the footer shows a chip such as `Copilot premium 83%`. The chip turns amber at 25% or less and red at 10% or less.
- The meter sends the GitHub token of the login to the usage endpoint of GitHub, read-only. Switch the component off with `/resources` when you do not agree to that.

See [Copilot usage](../../packages/tenantext/docs/copilot-usage.md) for the request, the credential sources and the settings. Not tested: a reading of a real plan.

### A role set of the herdr skill with Copilot models

The herdr skill of `packages/tenantext` starts agents in Herdr panes. A role set gives each role one model. A role set key `copilot/<id>` starts a Pi pane with the model `github-copilot/<id>`. The keys come from the live list of Pi on the machine of the space. The skill leaves the older Astra versions `gpt-6-astra` and `gpt-6.2-astra` out of the keys.
In the full edition, it also leaves the `claude-` models of Copilot out of the keys. <!-- edition:full-line -->

1. List the keys and their thinking levels on the machine of the space. The command starts no pane and writes no file:

   ```sh
   herdr-role-set --models
   ```

2. Write the role set. This example uses models of the catalog above. Use the keys that step 1 printed:

   ```json
   {
     "version": 1,
     "space": "<space>",
     "roles": {
       "coordinator": { "model": "copilot/gpt-6.2-sol", "thinking": "high" },
       "researcher": { "model": "copilot/gemini-4-neon", "thinking": "medium" },
       "worker": { "model": "copilot/gpt-6.1-sol", "thinking": "high" },
       "reviewer": { "model": "copilot/gpt-6.1-terra", "thinking": "high" }
     }
   }
   ```

3. Preview the start, then start it. The Start button of the window "Role models" in the Herdr app runs the same command:

   ```sh
   herdr-role-set --set '<the JSON of step 2>' --dry-run
   herdr-role-set --set '<the JSON of step 2>'
   ```

A key that is not in the list of step 1 refuses the whole set before anything starts. A coordinator can also start one pane with a Copilot model: `python3 $S/spawn.py --harness pi --role worker --model github-copilot/gpt-6.1-sol --thinking high`, with `$S` the `scripts` folder of the skill. See [the role set](../../packages/tenantext/docs/role-set.md) for the window and the other keys. Not tested: a role set with Copilot keys on a machine with a Copilot login.

## Google AI Ultra

Pi 1.12.0 includes the provider `google-ai-ultra` for the Gemini models of a Google AI Ultra plan.

Warning: requests on the plan follow the terms of Google for unpaid services. Google can log and review prompts, code context, tool calls and replies, and use them to improve and develop its products and models. Google says not to send confidential or regulated company code on this plan. Use a paid Gemini API key for that.

What Google says about the plan in other apps ([page of Google](https://aistudio.google.com/docs/google-ai-plan-in-other-apps), read on 28 December 2026):

- Pi is one of the apps that Google names. This is a fixed 30-day pilot through January 9, 2027. Google can change the apps, models, quotas, eligible plans and the length of the pilot.
- You need a personal Google account (`@gmail.com`) that pays for the plan itself. Shared family members, Google AI Pro and Plus, Google Workspace and Education accounts, and Google AI Ultra for Business cannot use it.
- Pi and the other named apps share one monthly allowance. It does not count against your limits in the Gemini app and other Google apps.
- When the allowance is used up, or after the pilot, connect a Gemini API key to continue in Pi. The plan keeps working in the apps of Google.
- Use the plan only in the named apps. Use in another app, an unofficial plugin or a proxy can end your access to this feature for good.

A fork of Pi, or another app built on its packages, needs its own Google client: the client in Pi is approved for Pi only (README of Pi 1.12.0, "Forks and the Google AI Ultra plan sign-in").

The usage display `google-ultra-usage` of the kit is on by default. After your first login in a profile, it starts at the next start of Pi or after `/reload`. From then on, it sends the access token of the plan to the usage endpoint of Google, read-only. Google lets the named apps show the usage, but does not say whether a display like this one counts as an unofficial plugin. To keep it off from the start, write `{"enabled": false}` into `<target>/google-ultra-usage/settings.json` before the login. When Pi runs already, write the file and run `/reload` in each open session of that profile.

1. Run `/login google-ai-ultra` inside Pi, or `/login`, **Sign in with an account**, **Google AI Ultra plan**.
2. In the browser, continue with the Google account that has the plan, and allow the access.
3. Pi shows "Google AI Ultra plan connected". Select a model with `/model`.

The models of Pi 1.12.0: `gemini-helium` (the default of Pi for this provider), `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-hydrogen` and `gemini-3.5-flash-lite`. The five models share one monthly allowance of the plan. When it is used up, Pi stops and shows the message of Google. Google ends the login after 7 days; then run `/login` again.

When it runs, the `google-ultra-usage` component shows the rest of the monthly allowance in the footer and with `/usage`. See [Google AI Ultra usage](../../packages/tenantext/docs/google-ultra-usage.md). The role set key `google/neon` of the herdr skill uses this provider with `gemini-4-neon`.

## Codex

### What Pi includes

Pi 1.12.0 has two providers for a ChatGPT plan:

| Provider name in Pi | Method in `/login` | Note |
| --- | --- | --- |
| `openai-codex` | Sign in with an account | The Codex models through ChatGPT, with the Codex limits of the plan. The Tenantext components of the kit use this name. |
| `openai` | Sign in with ChatGPT | The OpenAI API models on the plan. The same provider also accepts an API key. |

Ask the user which provider to use. Recommend `openai-codex` when the profile uses a Tenantext component that names it. Not verified: which models the `openai` sign-in gives with a plan.

### Log in

1. Start the profile with the start line of [the first start](../../INSTALL.md#first-start).
2. Run this inside Pi:

   ```text
   /login openai-codex
   ```

3. Choose **Sign in with an account**. Pi opens a browser sign-in. On a remote machine, paste the final redirect address or the authorization code into Pi when Pi asks for it.
4. Pi stores the result in `<target>/auth.json`. The installer of the kit does not read, write or copy that file. The `openai-codex` entries are read by the component `codex-accounts`, by `/tenantext-doctor` and by the command `tenant-pi account` ([component reads](privacy.md#component-reads-requests-and-writes)). Only the code of Pi writes the file: the interactive `/login` in a Pi session, and `tenant-pi account login`, which runs the sign-in of Pi in a terminal and saves the result through the file store of Pi.

Print mode cannot log in. Log in one time in an interactive session.

### Select the model

Ask the user which model they want. Read the list from Pi after the login, because Pi shows a model only when its provider has a credential:

```sh
"$HOME/.local/bin/main" --list-models openai-codex
```

Inside Pi, `/model` shows the same list. Press `Ctrl+S` on a model to save it as the default of the profile.

Observed in the catalog of Pi 1.12.0 for `openai-codex`: `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-sol`, `gpt-6-luna`, `gpt-6-astra`, `gpt-5.6-sol`, `gpt-5.6-terra` and `gpt-5.6-luna`. Pi can replace this catalog with a newer one. Not verified: which of these models your plan gives.

Do not register a Codex model in `models.json`. Pi has the model metadata.

### Codex login and the gateway are separate

A Codex login belongs to Pi and to one profile. The optional Tenantext gateway uses another credential: a gateway key in `TENANTEXT_LITELLM_API_KEY`. One does not replace the other. A profile can use the native login with no gateway. See [the first start](../../INSTALL.md#first-start) for the gateway key.

### More than one Codex account

The interactive `/login openai-codex` in a Pi session signs in the one login of the profile. The command [`tenant-pi account`](../../packages/tenantext/docs/accounts.md) runs in a terminal outside Pi: use it to sign in to separate slots and select the default for new Pi sessions.

Core Pi gives one login for each provider name. A second direct account needs the `codex-accounts` component of `packages/tenantext`. It registers the provider `openai-codex-2` with its own login. The component registers it without the gateway settings: only the gateway provider `litellm-codex` needs `TENANTEXT_LITELLM_BASE_URL` and `TENANTEXT_LITELLM_API_KEY`. See [the module guide](modules.md) for the component and `packages/tenantext/docs/codex-routing.md` for the routes. Without that component, do not offer a second account.

## Local providers: llama-swap and vLLM

### The registration file

Pi reads custom providers from one file in the profile directory:

```text
<target>/models.json
```

This is the registration mechanism for a server that speaks an API that Pi supports. Pi 1.0.4 names the OpenAI chat completions API `openai-completions`. llama-swap and vLLM both serve it.

The file has one `providers` object. Each key is a provider name that you choose. These are the fields of one provider that this guide uses:

| Field | Needed | Meaning |
| --- | --- | --- |
| `baseUrl` | Yes, when the provider defines models | The API base address. See [the base path](#the-base-path). |
| `api` | Yes | `openai-completions` for llama-swap and vLLM. |
| `apiKey` | Yes, in practice | A reference to the key, or a placeholder. See [authentication](#authentication). |
| `models` | Yes | A list. Each entry needs `id`, the exact model alias of the server. |

Pi stops the load of the file with an error text when `api` or `baseUrl` is missing, and when a field has the wrong type.

### The base path

Pi adds `/chat/completions` to `baseUrl`. So `baseUrl` is the address up to and including the prefix under which the server serves `chat/completions`.

- The documentation of llama-swap and of vLLM puts the OpenAI API under `/v1`. Then `baseUrl` ends in `/v1`. Not verified in this kit: the request below is the proof for your server.
- Do not add `/v1` when a reverse proxy in front of the server already removes or changes the prefix. Use the prefix that the proxy serves.
- Do not put `/chat/completions` into `baseUrl`.

Prove the base path before you write it. This request must return the model list. Replace the address with yours:

```sh
curl -fsS http://127.0.0.1:8080/v1/models
```

When the server needs a key, add the header from a variable, and do not type the key into the command:

```sh
curl -fsS -H "Authorization: Bearer $LLAMA_SWAP_API_KEY" http://127.0.0.1:8080/v1/models
```

Each `id` in the reply is one model alias. Use the exact text of the one you want.

### Local HTTP, LAN addresses and other ports

A direct provider in `models.json` accepts the address that you give: `http` or `https`, a loopback address, a LAN address, and each port. Pi does not restrict it.

This is not the gateway rule. The `codex-accounts` extension of `packages/tenantext` accepts a gateway address with HTTPS, or with plain HTTP on a loopback address only, and with no user information, query or fragment.

Warning: plain HTTP sends the prompt, the reply and the key without encryption. Use it on the loopback address or on a network that you trust.

### Authentication

Ask the user: "Does the server need a key?"

- No key: Pi lists a custom model only when the provider has a key value. Give a placeholder such as `"apiKey": "none"`. The server ignores it.
- With a key: write a reference, `"apiKey": "$LLAMA_SWAP_API_KEY"`. Pi reads the variable from the environment of the process that starts Pi. The file then holds a name and no secret. Export the variable in the shell that starts Pi. See [the first start](../../INSTALL.md#first-start) for shells that do not inherit your variables.

Observed with Pi 1.0.4: a model whose key variable is not set is not in the output of `pi --list-models`. A provider with no `apiKey` field is not listed.

The variable name is your choice. Do not write the key value into `models.json`, a note or a command line.

### Model metadata

Pi needs only `id` for a model. Pi 1.0.4 accepts these optional fields, with these defaults when you leave a field out:

| Field | Meaning | Pi default |
| --- | --- | --- |
| `name` | The label in the model list. | The `id` |
| `contextWindow` | The context size in tokens. | `128000` |
| `maxTokens` | The largest reply in tokens. | `16384` |
| `reasoning` | The model has a thinking mode. | `false` |
| `input` | `["text"]` or `["text", "image"]`. | `["text"]` |
| `cost` | Prices for the cost display. | All zero |

The defaults are fixed numbers of Pi. They are not facts about your model. Rules:

1. Take each value from the server or from the configuration of the server. Do not take it from memory, and do not guess it.
2. Set `contextWindow` when the server reports it or when you set it in the server configuration. Pi uses it to decide when to compact a session. With a wrong large value, the server can refuse a long request.
3. Leave `reasoning` and `input` out when you do not know them. The defaults are the safe choice: no thinking mode, text only.
4. Record in the install log which fields you set, and from which source.

Pi 1.0.4 accepts more fields, for example `compat`, `headers`, `thinkingLevelMap` and `samplingParams`. Use one only when the Pi documentation and a test with your server show that it is needed.

### llama-swap

Ask the user:

1. "What is the base address of your llama-swap server?" There is no default.
2. "Which model alias do you want in Pi?" It is one `id` of `GET /v1/models`: a model name of the llama-swap configuration, or one of its aliases.
3. "Does the server need a key?" When yes: "Which variable name holds it?"

llama-swap is not the llama.cpp router. Pi has a built-in `llama.cpp` provider with the `/llama` command, which uses the management interface of the llama.cpp router. Not verified: that interface on a llama-swap server. Do not use `/login llama.cpp` or `/llama` for llama-swap. Register it in `models.json` as below.

A synthetic example:

```json
{
  "providers": {
    "llama-swap": {
      "baseUrl": "http://127.0.0.1:8080/v1",
      "api": "openai-completions",
      "apiKey": "$LLAMA_SWAP_API_KEY",
      "models": [
        { "id": "local-chat" }
      ]
    }
  }
}
```

From the llama-swap documentation, not verified in this kit: llama-swap loads a model at the first request for it, so the first reply can take the load time of the model. Not verified: whether `GET /v1/models` of your llama-swap version reports a context size. When it does not, read the context size from the server command of that model in the llama-swap configuration.

### vLLM

Ask the user:

1. "What is the base address of your vLLM server?" There is no default.
2. "Which served model name do you want in Pi?" It is one `id` of `GET /v1/models`.
3. "Does the server need a key?" When yes: "Which variable name holds it?"

The served model name is not always the download name. From the vLLM documentation, not verified in this kit: vLLM serves a model under the name that its start command gives with the served-model-name option. Without that option, the name is the model argument of the start command: a repository name such as `example-org/example-model`, or a filesystem path. Pi needs the served name, exactly as `GET /v1/models` shows it. Do not use the repository name or the path unless the model list shows that text. A slash in the name is valid.

A synthetic example with metadata from the server:

```json
{
  "providers": {
    "vllm": {
      "baseUrl": "http://192.0.2.10:8000/v1",
      "api": "openai-completions",
      "apiKey": "none",
      "models": [
        { "id": "served-model", "contextWindow": 32768, "maxTokens": 4096 }
      ]
    }
  }
}
```

The two numbers are examples, not values for your model. Not verified in this kit: the vLLM documentation says that `GET /v1/models` reports the context size of a model as `max_model_len`. Use that number for `contextWindow` when your server reports it. Set `maxTokens` to a number below it.

### Write the file

Pi reads `models.json` from `<target>` only. `install.sh` writes it with no provider when it is absent.

1. Read the file that exists. Do not replace it without a read:

   ```sh
   cat "$HOME/.pi/profiles/main/models.json"
   ```

2. Add your provider key to its `providers` object and keep each other provider. One provider name can occur one time. The subshell keeps the `umask` of your shell unchanged:

   ```sh
   (umask 077 && "${EDITOR:-vi}" "$HOME/.pi/profiles/main/models.json")
   ```

Both providers of this guide can be in one file, as two keys of `providers`. A provider name of your own does not replace a provider that Pi includes. Do not use the name of a provider that Pi includes, such as `openai`, unless you want to change that provider.

Pi reads the file again when you open `/model`. A restart is not necessary.

## Select a registered model

Three ways give the same result. Each uses the provider name and the model alias as two separate values.

- For one command: add `--model 'llama-swap/local-chat'` to the start line.
- Inside Pi: open `/model`, select the model, and press `Ctrl+S` to save it as the default. Pi writes the default into `<target>/settings.json`.
- In `<target>/settings.json`: set `defaultProvider` and `defaultModel` yourself.

Use thinking `off` for a model without a thinking mode.

## Verify

Ask before each step. The first step sends no model request. The second step sends one small prompt to the provider.

1. The model is visible. Run this in the shell that has the key variable, when a key is in use:

   ```sh
   "$HOME/.local/bin/main" --list-models local-chat
   ```

   Passed: one line with your provider name and your model alias, for example `llama-swap  local-chat`. Read the `context` and `max-out` columns: they show the metadata that Pi uses. `No models matching` means that the file did not load, the alias is different, or the key variable is not set. A text that starts with `Warning: errors loading models.json` names the wrong field.

2. The model replies. A model reply of Copilot counts against the premium requests of the plan. Send this fixed prompt and name the model:

   ```sh
   "$HOME/.local/bin/main" --no-approve --model 'llama-swap/local-chat' -p 'What is 17 plus 26? Reply with the number only.'; echo "exit status: $?"
   ```

   Passed: exit status 0, and the reply holds `43`. Record "Model replied" and "Reply matched".

3. The other providers are still there. Run the command of step 1 again without the search word `local-chat`. Each provider that had a credential before is still in the list.

For a provider that you log in to, run step 1 after the login with its provider name as the search word (`github-copilot`, `google-ai-ultra` or `openai-codex`), and step 2 with `--model '<provider>/<model>'`.

Record each step in your notes as passed, failed or not run, with the provider name and the model alias. Never record the key or the address of a private server in a file inside the clone. A step that did not run is "not run": write that the provider is unverified, never that it works.

## Problems

| Sign | Cause | What to do |
| --- | --- | --- |
| `No models matching` | The key variable is not set in this shell, the `apiKey` field is missing, or the alias is different. | Check the variable with `test -n "${LLAMA_SWAP_API_KEY:-}" && echo set`. Compare the `id` with `GET /v1/models`. |
| `Warning: errors loading models.json` | The file is not valid JSON, or a field has the wrong type. | Read the field path in the text. Correct the file. |
| An HTTP 404 error on the prompt | `baseUrl` has the wrong prefix. | Run the `curl` line of [the base path](#the-base-path). |
| An HTTP 401 or 403 error on the prompt | The key is wrong, or the server needs a key and the file has a placeholder. | Set the reference and export the variable. |
| A model-not-found error from the server | The `id` is not the served name. | Use the exact `id` of `GET /v1/models`. |
| The Copilot, Google AI Ultra or Codex model is not in the list | No login in this profile, or the plan does not include the model. | Run `/login` in this profile. A login of another profile does not count. |
| `Copilot ✗ error` in the footer | The profile has a Copilot provider, but GitHub refused each token of the meter. | Run `/copilot-usage` for the source and `/tenantext-doctor` for the setup. |

Not verified: the exact error text of each server.

## Where the facts come from

The kit pin is `<pin>` (`runtime.piVersion` in `config/manifest.json`). Read the Pi documentation of your installed version when a fact matters.

- GitHub Copilot, Google AI Ultra and the login of Codex: read from the documentation and the source of Pi 1.12.0, the pin of this release. The Copilot model list comes from `pi --list-models` on Pi 1.12.0 in an empty profile directory with a placeholder in `COPILOT_GITHUB_TOKEN`. No login and no model request ran.
- The local providers: read from the documentation and the source of Pi 1.0.4, and checked with `pi --list-models` on Pi 1.0.4 in an empty profile directory with no network and no provider key. These facts were not read again on the pin.

Not tested: a real Copilot login, the replies of its models and the reading of its quota meter, a Google AI Ultra login, a Codex login, a model reply of any provider of this guide, and each server behaviour.

## Related guides

- [INSTALL.md](../../INSTALL.md): the install and the first start.
- [Module guide](modules.md): `codex-accounts`, `copilot-usage`, `google-ultra-usage` and the gateway.
- [POST_INSTALL.md](../../POST_INSTALL.md): the changes after the install.
- [Secret handling](../secret-handling.md): how the kit treats a credential.
