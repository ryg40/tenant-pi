#!/usr/bin/env python3
"""Run the downstream release trial in the dedicated core-test VM on an Apple silicon Mac."""

import argparse
from contextlib import ExitStack, contextmanager
from decimal import Decimal
import inspect
import ipaddress
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import sys
import time
import uuid


LOCK = Path("/tmp/tenant-pi-mac-heavy.lock")
GUEST_TIMEOUT = 30 * 60
HOSTS = ("pypi.org", "files.pythonhosted.org", "registry.npmjs.org",
         "index.crates.io", "static.crates.io", "openrouter.ai")
CREATE = ("--tools", "none", "--agents", "none", "--layers", "docker,desktop",
          "--network", "allowlist", "--ports", "none", "--no-devcontainer",
          "--cpus", "4", "--memory", "8", "--disk", "100")
TAGS = ("portable-v0.13.0", "portable-v0.9.0", "core/20261216-6f8096a")


class Refused(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


# This is the only program that receives the provider key. Send the program
# as code and the value separately as stdin. Never let a shell read the value.
def receive_key():
    import os
    from pathlib import Path
    import re
    import stat
    import sys

    path = Path.home() / "litellm/.env"
    if sys.platform != "linux" or path.resolve() != path:
        raise SystemExit(1)
    with os.fdopen(os.open(path, os.O_RDWR | os.O_NOFOLLOW), "r+b") as target:
        info = os.fstat(target.fileno())
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.getuid() or info.st_nlink != 1):
            raise SystemExit(1)
        old = target.read()
        key = sys.stdin.buffer.read()
        if (not re.fullmatch(rb"[A-Za-z0-9_-]{30,256}", key)
                or re.findall(rb"(?m)^OPENROUTER_API_KEY=(.*)$", old) != [b""]
                or old.count(b"OPENROUTER_API_KEY=\n") != 1):
            raise SystemExit(1)
        target.seek(0)
        target.write(old.replace(b"OPENROUTER_API_KEY=\n", b"OPENROUTER_API_KEY=" + key + b"\n"))


# The host sends this class to Python in the guest. Nothing uses the shared folder.
class Guest:
    # Only these labels and bounded values may cross the guest stderr boundary.
    checks = {
        "init.environment": "linux provider_present",
        "check_tag.release": "origin tag",
        "preflight.isolation": "mounts ext4 agent",
        "preflight.publisher": "present matches",
        "preflight.partial_install": "installed client",
        "gateway_up.recipients": "gateway other",
        "gateway_up.policy": "budget models",
        "viking.root_setting": "missing duplicate",
        "verify.installation": "present",
        "clients.export": "export",
        "clients.permissions": "private",
        "clients.provider_copy": "found",
        "clients.routes": "provider model memory gateway reference backend shared vector chat usage_off distinct",
        "turn.tool": "duplicate expected error",
        "turn.route": "provider model",
        "turn.stop": "reason",
        "turn.incomplete": "session evidence answer",
        "memory_check.previous": "evidence answer",
        "memory_check.remember": "memories_extracted timeout",
        "memory_check.find": "new_session evidence answer",
        "footer.display": "pilot openrouter",
    }

    @classmethod
    def fail(cls, check, *values):
        facts = zip(cls.checks[check].split(), values, strict=True)
        print("guest:", check, *(f"{key}={value}" for key, value in facts), file=sys.stderr)
        raise SystemExit(1)

    @classmethod
    def diagnostic(cls, line):
        parts = line.split()
        if len(parts) < 3 or parts[0] != "guest:" or parts[1] not in cls.checks:
            return False
        fields, facts = cls.checks[parts[1]].split(), parts[2:]
        return len(fields) == len(facts) and all(
            re.fullmatch(name + r"=(True|False|0|missing|length|error|aborted|other)", fact)
            for name, fact in zip(fields, facts))

    def __init__(self):
        if sys.platform != "linux" or "OPENROUTER_API_KEY" in os.environ:
            self.fail("init.environment", sys.platform == "linux", "OPENROUTER_API_KEY" in os.environ)
        self.home = Path.home()
        self.gateway = self.home / "litellm"
        self.ov = self.home / "openviking"
        self.core = self.home / "tenant-pi"
        self.profile = self.home / ".pi/profiles/main"
        self.client = self.home / ".core-test.env"
        self.installed = self.home / ".core-test.installed"
        self.sessions = self.home / ".core-test-turns"
        self.local = "http://127.0.0.1:4321"
        self.memory = "http://127.0.0.1:1933"
        os.chdir(self.home)
        os.environ["PATH"] = f"{self.home}/.local/bin:{self.home}/.npm-global/bin:" + os.environ["PATH"]
        os.umask(0o077)

    def shell(self, directory, script):
        subprocess.run(["bash", "-euo", "pipefail", "-c", script], cwd=directory,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True, timeout=1800)

    def clone(self, owner, repo, tag, directory):
        url = f"https://github.com/{owner}/{repo}.git"
        subprocess.run(["git", "clone", "--branch", tag, url, directory], check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, umask=0o022, timeout=600)
        self.check_tag(directory, tag, url)

    def check_tag(self, directory, tag, url):
        git = ["git", "-C", directory]
        origins = subprocess.check_output([*git, "remote", "get-url", "--all", "origin"], text=True, timeout=30)
        actual = subprocess.check_output([*git, "tag", "--points-at", "HEAD"], text=True, timeout=30)
        if origins.splitlines() != [url] or tag not in actual.splitlines():
            self.fail("check_tag.release", origins.splitlines() == [url], tag in actual.splitlines())

    def preflight(self, folder, owner, *tags):
        mounts = subprocess.check_output(["findmnt", "-rn", "-t", "virtiofs,9p", "-o", "TARGET"],
                                         text=True, timeout=30)
        mounts_ok = set(mounts.splitlines()) == {folder, "/mnt/devvm-tools"}
        ext4 = subprocess.check_output(["findmnt", "-n", "-o", "FSTYPE", "-T", self.home], timeout=30).strip() == b"ext4"
        if not mounts_ok or not ext4 or os.environ.get("SSH_AUTH_SOCK"):
            self.fail("preflight.isolation", mounts_ok, ext4, bool(os.environ.get("SSH_AUTH_SOCK")))
        dirs = (self.gateway, self.ov, self.core)
        if self.installed.is_file() and self.client.is_file():
            publisher = self.installed.read_text().strip()
            if not publisher or (owner and publisher != owner):
                self.fail("preflight.publisher", bool(publisher), publisher == owner)
            repos = ("litellm-gateway", "openviking", "tenant-pi-core")
            for directory, repo, tag in zip(dirs, repos, tags, strict=True):
                self.check_tag(directory, tag, f"https://github.com/{publisher}/{repo}.git")
            print("installed")
        elif not any(d.exists() for d in (*dirs, self.profile, self.client, self.installed)):
            print("fresh")
        else:
            self.fail("preflight.partial_install", self.installed.is_file(), self.client.is_file())

    def swap(self):
        # Reuse the file after a reboot. Do not change fstab or the Mac.
        self.shell(self.home, """
            file="$HOME/.core-test.swap"
            if ! test -e "$file"; then
                fallocate -l 4G "$file"
                chmod 600 "$file"
                mkswap "$file"
                sudo -n chown root:root "$file"
            fi
            test "$(stat -c '%u:%a:%s' "$file")" = '0:600:4294967296'
            swapon --noheadings --show=NAME | grep -Fxq "$file" || sudo -n swapon "$file"
        """)

    def prepare(self, owner, tag):
        self.swap()
        self.shell(self.home, """
            umask 022
            cd "$(mktemp -d)"
            base=https://nodejs.org/dist/v24.24.0
            file=node-v24.24.0-linux-arm64.tar.xz
            curl -fsS "$base/SHASUMS256.txt" -o sums
            curl -fsS "$base/$file" -o "$file"
            grep " $file$" sums | sha256sum -c -
            mkdir -p "$HOME/.local"
            tar xJf "$file" --strip-components 1 -C "$HOME/.local"
            file=betterleaks_1.9.0_linux_arm64.tar.gz
            curl -fsSL "https://github.com/betterleaks/betterleaks/releases/download/v1.9.0/$file" -o "$file"
            echo "1d39116e0a58dc94574715e2aa12a2dbd5062f193eee3fec011fef6ba06bd13b  $file" | sha256sum -c -
            tar zxf "$file" betterleaks
            install -m 0755 betterleaks "$HOME/.local/bin/betterleaks"
        """)
        self.clone(owner, "litellm-gateway", tag, self.gateway)
        self.shell(self.gateway, """
            umask 022
            sh scripts/check-prereqs.sh
            scripts/setup-remotes.sh
            python3 scripts/create-env.py
            scripts/build.sh
        """)
        config = json.loads((self.gateway / "config/gateway.example.yaml").read_text())
        config["general_settings"]["disable_spend_logs"] = False
        config["model_list"] = []
        for name, model, price_in, price_out in (
            ("pilot", "openrouter/openai/gpt-4.1-mini", .4, 1.6),
            ("archivist", "openrouter/google/gemini-2.5-flash-lite", .1, .4),
            ("vector", "openai/openai/text-embedding-3-small", .02, 0),
        ):
            params = {"model": model, "api_key": "os.environ/OPENROUTER_API_KEY"}
            if name == "vector":
                params["api_base"] = "https://openrouter.ai/api/v1"
            info = {"id": name, "mode": "embedding" if name == "vector" else "chat",
                    "input_cost_per_token": price_in / 1e6, "output_cost_per_token": price_out / 1e6}
            config["model_list"].append({"model_name": name, "model_info": info, "litellm_params": params})
        path = self.gateway / ".local/config/gateway.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config))
        path.chmod(0o644)  # read-only file mount for the non-root gateway; no key values
        with (self.gateway / ".env").open("a") as stream:
            stream.write("\nGATEWAY_CONFIG=./.local/config/gateway.yaml\n")
        self.shell(self.gateway, "python3 scripts/check-local-only-routes.py && docker compose build gateway")

    def post(self, url, headers, **body):
        import urllib.request
        request = urllib.request.Request(url, json.dumps(body).encode(),
                                         {"Content-Type": "application/json", **headers})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    def gateway_up(self):
        # Reject a changed Compose contract before it can give the key to another service.
        config = subprocess.check_output(["docker", "compose", "config", "--format", "json"],
                                         cwd=self.gateway, timeout=30)
        services = json.loads(config)["services"]
        recipients = {name for name, svc in services.items() if svc.get("environment", {}).get("OPENROUTER_API_KEY")}
        if recipients != {"gateway"}:
            self.fail("gateway_up.recipients", "gateway" in recipients, bool(recipients - {"gateway"}))
        self.shell(self.gateway, "docker compose up --wait --wait-timeout 180 -d --no-build")
        self.shell(self.gateway, "python3 scripts/verify.py")
        settings = dict(line.split("=", 1) for line in (self.gateway / ".env").read_text().splitlines()
                        if "=" in line and not line.startswith("#"))
        auth = {"Authorization": "Bearer " + settings["LITELLM_MASTER_KEY"]}
        for ident, models, cap in (("pi", ["pilot"], .28), ("ov", ["archivist", "vector"], .38)):
            result = self.post(self.local + "/key/generate", auth, models=models, key_alias="core-test-" + ident,
                               max_budget=cap)
            if result["max_budget"] != cap or sorted(result["models"]) != sorted(models):
                self.fail("gateway_up.policy", result["max_budget"] == cap, sorted(result["models"]) == sorted(models))
            with (self.home / (".core-" + ident)).open("x") as stream:
                stream.write(result["key"])

    def viking(self, owner, tag):
        import secrets
        self.clone(owner, "openviking", tag, self.ov)
        self.shell(self.ov, """
            sh scripts/setup-remotes.sh
            sh scripts/fetch-upstream.sh "$(awk '$1 == "tag" {print $2}' scripts/upstream-base)"
        """)
        root = secrets.token_hex(32)
        env, count = re.subn(r"(?m)^OPENVIKING_ROOT_API_KEY=.*$", "OPENVIKING_ROOT_API_KEY=" + root,
                             (self.ov / ".env.example").read_text())
        if count != 1:
            self.fail("viking.root_setting", not count, count > 1)
        (self.ov / ".env").write_text(env + "\nCOMPOSE_FILE=compose.yaml:.local/compose.host.yaml\n")
        override = self.ov / ".local/compose.host.yaml"
        override.parent.mkdir(exist_ok=True)
        bypass = "localhost,127.0.0.1,gateway"
        service = {"networks": ["default", "litellm_default"], "environment": {"NO_PROXY": bypass, "no_proxy": bypass}}
        override.write_text(json.dumps({"services": {"openviking": service},
                                        "networks": {"litellm_default": {"external": True}}}))
        config = json.loads((self.ov / "examples/ov.conf.quickstart").read_text())
        config["server"]["root_api_key"] = root
        api = {"api_base": "http://gateway:4000/v1", "api_key": (self.home / ".core-ov").read_text().strip()}
        config["embedding"]["dense"].update(api, model="vector", dimension=1536)
        config["vlm"].update(api, model="archivist")
        (self.ov / "data").mkdir(exist_ok=True)
        (self.ov / "data/ov.conf").write_text(json.dumps(config))
        self.shell(self.ov, """
            sh scripts/build.sh gateway
            docker compose config --quiet
            docker compose up --wait --wait-timeout 180 -d
            python3 scripts/verify.py http://127.0.0.1:1933
        """)
        accounts = self.memory + "/api/v1/admin/accounts"
        admin = self.post(accounts, {"X-API-Key": root}, account_id="demo", admin_user_id="manager")
        user = self.post(accounts + "/demo/users", {"X-API-Key": admin["result"]["user_key"]},
                         user_id="pilot", role="user")
        with (self.home / ".core-user").open("x") as stream:
            stream.write(user["result"]["user_key"])

    def install_core(self, owner, tag):
        import shlex
        self.clone(owner, "tenant-pi-core", tag, self.core)
        self.shell(self.core, """
            umask 022
            pin=$(python3 -c 'import json;print(json.load(open("config/manifest.json"))["runtime"]["piVersion"])')
            test -n "$pin"
            npm install --global --prefix "$HOME/.npm-global" -- "@earendil-works/pi-coding-agent@$pin"
            python3 scripts/check_runtime.py
            ./install.sh --new main --shell bash --runtime "$HOME/.npm-global/bin/pi" --with none --yes
            (cd packages/openviking-pi && npm ci --ignore-scripts)
            main install "$HOME/tenant-pi/packages/openviking-pi/index.ts"
        """)
        route = {"baseUrl": self.local + "/v1", "api": "openai-completions", "apiKey": "$TENANTEXT_LITELLM_API_KEY",
                 "models": [{"id": "pilot", "name": "Pilot", "contextWindow": 128000, "maxTokens": 4096,
                             "reasoning": False, "input": ["text"],
                             "cost": {"input": .4, "output": 1.6, "cacheRead": .1, "cacheWrite": 0}}]}
        (self.profile / "models.json").write_text(json.dumps({"providers": {"core-gateway": route}}))
        settings = self.profile / "settings.json"
        data = json.loads(settings.read_text())
        data.update(defaultProvider="core-gateway", defaultModel="pilot")
        settings.write_text(json.dumps(data))
        footer = self.profile / "ops-footer/settings.json"
        footer.parent.mkdir(exist_ok=True)
        data = json.loads(footer.read_text()) if footer.exists() else {}
        data["openrouterUsage"] = "off"
        footer.write_text(json.dumps(data))
        values = {"TENANTEXT_LITELLM_BASE_URL": self.local + "/v1", "OPENVIKING_URL": self.memory,
                  "TENANTEXT_LITELLM_API_KEY": (self.home / ".core-pi").read_text().strip(),
                  "OPENVIKING_API_KEY": (self.home / ".core-user").read_text().strip()}
        pending = self.client.with_suffix(".env.new")
        with pending.open("x") as stream:
            for name, value in values.items():
                stream.write(f"export {name}={shlex.quote(value)}\n")
        pending.replace(self.client)

    def verify(self, installing=None):
        if not installing and not (self.installed.is_file() and self.installed.read_text().strip()):
            self.fail("verify.installation", self.installed.is_file())
        self.shell(self.gateway, """
            curl -fsS --retry 60 --retry-all-errors --retry-delay 2 http://127.0.0.1:4321/health/liveliness
            python3 scripts/verify.py
        """)
        self.shell(self.ov, """
            curl -fsS --retry 60 --retry-all-errors --retry-delay 2 http://127.0.0.1:1933/health
            python3 scripts/verify.py http://127.0.0.1:1933
        """)
        self.clients()
        self.shell(self.home, "main --list-models pilot | grep core-gateway")
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        if installing:
            with self.installed.open("x") as stream:
                stream.write(installing)
        print(boot)

    def clients(self):
        import shlex
        for line in self.client.read_text().splitlines():
            export, setting = shlex.split(line)
            name, value = setting.split("=", 1)
            if export != "export" or name not in {"TENANTEXT_LITELLM_BASE_URL", "TENANTEXT_LITELLM_API_KEY",
                                                  "OPENVIKING_URL", "OPENVIKING_API_KEY"}:
                self.fail("clients.export", export == "export")
            os.environ[name] = value
        env = self.gateway / ".env"
        config = self.ov / "data/ov.conf"
        models = self.profile / "models.json"
        settings = self.profile / "settings.json"
        footer = self.profile / "ops-footer/settings.json"
        if any(p.stat().st_mode & 0o777 != 0o600 for p in (env, self.client, config, self.ov / ".env")):
            self.fail("clients.permissions", False)
        provider = re.search(r"(?m)^OPENROUTER_API_KEY=(.+)$", env.read_text())[1]
        if any(provider in p.read_text() for p in (self.client, config, self.ov / ".env", models, settings, footer)):
            self.fail("clients.provider_copy", True)
        ov = json.loads(config.read_text())
        vector, chat = ov["embedding"]["dense"], ov["vlm"]
        route = json.loads(models.read_text())["providers"]["core-gateway"]
        defaults = json.loads(settings.read_text())
        routes = (
            defaults["defaultProvider"] == "core-gateway",
            defaults["defaultModel"] == "pilot",
            os.environ["OPENVIKING_URL"] == self.memory,
            route["baseUrl"] == os.environ["TENANTEXT_LITELLM_BASE_URL"] == self.local + "/v1",
            route["apiKey"] == "$TENANTEXT_LITELLM_API_KEY",
            vector["api_base"] == chat["api_base"] == "http://gateway:4000/v1",
            vector["api_key"] == chat["api_key"],
            vector["model"] == "vector",
            chat["model"] == "archivist",
            json.loads(footer.read_text())["openrouterUsage"] == "off",
            len({provider, vector["api_key"], os.environ["TENANTEXT_LITELLM_API_KEY"],
                 os.environ["OPENVIKING_API_KEY"]}) == 4,
        )
        if not all(routes):
            self.fail("clients.routes", *routes)

    def gateway_checks(self):
        self.swap()
        self.shell(self.gateway, """
            umask 022
            sh scripts/check-prereqs.sh
            scripts/build.sh test
            docker pull zricethezav/gitleaks:v8.28.0@sha256:cdbb7c955abce02001a9f6c9f602fb195b7fadc1e812065883f695d1eeaba854
            scripts/scan.sh tree
            scripts/build.sh
            image=$(docker image ls litellm-gateway --format '{{.Repository}}:{{.Tag}}' | grep -E ':[0-9].*-p[0-9]')
            sh tests/test_image.sh "$image"
        """)

    def viking_checks(self):
        self.shell(self.ov, """
            umask 022
            sh tests/test_image.sh openviking:local
            OPENVIKING_IMAGE=openviking:local sh tests/test_compose.sh
            sh scripts/scan.sh tree
        """)

    def core_checks(self):
        self.shell(self.core, """
            umask 022
            python3 scripts/check_runtime.py
            python3 scripts/validate.py
            python3 scripts/doc_check.py
            python3 scripts/check.py --tier fast
            cd packages/tenantext
            npm ci --ignore-scripts
            scope=node_modules/@earendil-works
            pi="$HOME/.npm-global/lib/$scope/pi-coding-agent"
            mkdir -p "$scope"
            ln -sfn "$pi" "$scope/pi-coding-agent"
            for name in pi-ai pi-tui; do ln -sfn "$pi/$scope/$name" "$scope/$name"; done
            HOME="$(mktemp -d)" npm test
            npm run typecheck
        """)

    def turn(self, tool, prompt):
        result = subprocess.run(["main", "--mode", "json", "--session-dir", self.sessions,
                                 "--no-skills", "--no-prompt-templates",
                                 "--tools", tool, "--provider", "core-gateway", "--model", "pilot",
                                 "--thinking", "off", prompt], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                check=True, text=True, timeout=120)
        session = evidence = answer = None
        for line in result.stdout.splitlines():
            if not line.startswith("{"):
                continue
            event = json.loads(line)
            if event["type"] == "session":
                session = event["id"]
            elif event["type"] == "tool_execution_end":
                if evidence is not None or event["toolName"] != tool or event["isError"]:
                    self.fail("turn.tool", evidence is not None, event["toolName"] == tool, bool(event["isError"]))
                evidence = json.dumps(event["result"]["content"]).lower()
            elif event["type"] == "message_end" and event["message"]["role"] == "assistant":
                msg = event["message"]
                if (msg["provider"], msg["model"]) != ("core-gateway", "pilot"):
                    self.fail("turn.route", msg["provider"] == "core-gateway", msg["model"] == "pilot")
                answer = " ".join(c["text"] for c in msg["content"] if c["type"] == "text").lower()
                if msg["stopReason"] not in ("toolUse", "stop"):
                    reason = msg["stopReason"]
                    self.fail("turn.stop", reason if reason in ("length", "error", "aborted") else "other")
        if not (session and evidence and answer):
            self.fail("turn.incomplete", bool(session), bool(evidence), bool(answer))
        return session, evidence, answer

    def memory_check(self, previous, marker, run):
        self.clients()
        self.sessions /= run
        self.sessions.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ.update(OPENVIKING_PI_TOOLS="remember,find", OPENVIKING_RECALL_CONTEXT_TIMEOUT_MS="15000")
        question = ("Use openviking_find once with context_type memory and limit 5. "
                    "What is my preferred hiking map color and code? Give both or UNKNOWN.")
        if previous:
            _, evidence, answer = self.turn("openviking_find", question)
            if previous not in evidence or previous not in answer:
                self.fail("memory_check.previous", previous in evidence, previous in answer)
        prompt = ("Use openviking_remember once with wait true and timeout 30 to save this user message: "
                  f'I prefer vermilion with color code {marker} for all my hiking maps. '
                  "Remember this as my lasting map color preference. Reply saved or pending.")
        first, result, _ = self.turn("openviking_remember", prompt)
        # The server includes memory edits in memories_extracted. Zero means no change.
        if not re.search(r"memories_extracted=[1-9]", result):
            self.fail("memory_check.remember", 0 if "memories_extracted=0" in result else "missing",
                      "wait timed out" in result)
        second, evidence, answer = self.turn("openviking_find", question)
        if first == second or marker not in evidence or marker not in answer:
            self.fail("memory_check.find", first != second, marker in evidence, marker in answer)

    def footer(self):
        import fcntl
        import pty
        import select
        import signal
        import struct
        import termios
        self.clients()
        os.environ["TERM"] = "xterm-256color"
        pid, fd = pty.fork()
        if not pid:
            os.execlp("main", "main", "--no-skills", "--no-session")
        output = bytearray()
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 56, 170, 0, 0))
            end = time.monotonic() + 10
            while time.monotonic() < end:
                if select.select([fd], [], [], .25)[0]:
                    output.extend(os.read(fd, 32768))
        finally:
            os.close(fd)
            if not os.waitpid(pid, os.WNOHANG)[0]:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        text = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", output).lower()
        if b"core-gateway/pilot" not in text or b"openrouter" in text:
            self.fail("footer.display", b"core-gateway/pilot" in text, b"openrouter" in text)

    @staticmethod
    def session_record(line):
        entry = json.loads(line)
        if not isinstance(entry, dict):
            return {}
        record = {"type": entry.get("type"), "timestamp": entry.get("timestamp")}
        message = entry if record["type"] == "custom_message" else entry.get("message")
        if record["type"] not in ("message", "custom_message") or not isinstance(message, dict):
            return record
        for key in ("role", "stopReason", "toolName", "isError"):
            record[key] = message.get(key)
        content = message.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        if not isinstance(content, list):
            return record
        record["text_lengths"] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "toolCall":
                record["toolName"] = block.get("name")
            text = block.get("text")
            if block.get("type") != "text" or not isinstance(text, str):
                continue
            record["text_lengths"].append(len(text))
            if message.get("role") != "toolResult":
                continue
            # The remember tool returns prose, not a JSON object. Never copy it.
            fields = r"\b(memories_extracted|status|pending|error)=(\w{1,24})(?=[,)\s]|$)"
            for key, value in re.findall(fields, text):
                if key == "memories_extracted" and re.fullmatch(r"[0-9]{1,9}", value):
                    record[key] = int(value)
                elif key == "pending" and value in ("true", "false"):
                    record[key] = value == "true"
                elif key in ("status", "error"):
                    record[key] = value
            if "Memory extraction wait timed out" in text:
                record.update(status="timeout", pending=True)
            elif "Extraction runs in the background" in text:
                record["pending"] = True
            elif "Memory extraction completed without an extraction count" in text:
                record["status"] = "missing_count"
            elif "Nothing was committed for memory extraction" in text:
                record["status"] = "not_committed"
        return record

    @classmethod
    def server_record(cls, line):
        # portable-v0.9.0 CommonLogFormatter quotes the message as JSON.
        # Decode it first: field-like text inside it is not a typed field.
        header = re.match(
            r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z) (\w+) (\S+) "
            r"pid=\d+ request_id=\S+ trace_id=\S+ message=", line, re.ASCII)
        if header:
            stamp, level, logger = header.groups()
            message, end = json.JSONDecoder().raw_decode(line, header.end())
            if not isinstance(message, str) or (end < len(line) and line[end] != " "):
                return {}
            record = cls.server_event(logger, message)
            record.update(timestamp=stamp, message=message if message in cls.labels["message"] else "other")
            # The formatter allows no spaces in typed strings. Omit IDs and paths.
            fields = {"http_status_code": "status_code", "error_type": "error", "task_stage": "stage",
                      "task_status": "status", "degraded": "degraded", "total": "total",
                      "failed": "failed", "skipped": "skipped"}
            for field in line[end:].split():
                key, _, value = field.partition("=")
                if key in fields and value != "-":
                    record[fields[key]] = json.loads(value)
        else:
            legacy = re.fullmatch(
                r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} - (\S+) - (\w+) - "
                r"(?:\[request_id=[^]]*\] )?(.*)", line)
            if not legacy:
                return {}
            logger, level, message = legacy.groups()
            record = cls.server_event(logger, message)
        if not record or level not in cls.labels["level"]:
            return {}
        record.update(type="server", logger=logger, level=level)
        return record

    empty_result = "v3 memory extraction failed; returning empty result"

    @classmethod
    def server_event(cls, logger, message):
        record = {}
        if logger == "openviking.observability.http":
            http = re.fullmatch(r"HTTP request completed method=\S+ route=\S+ status=([1-5][0-9]{2}) duration_ms=\S+",
                                message)
            if http:
                record.update(event="request", status_code=int(http[1]))
        elif logger == "uvicorn.access":
            access = re.fullmatch(r'\S+ - "(?:GET|POST|DELETE) \S+ HTTP/[0-9.]+" ([1-5][0-9]{2})(?: [A-Za-z ]+)?',
                                  message)
            if access:
                record.update(event="request", status_code=int(access[1]))
        elif logger == "openviking.session.session":
            done = re.fullmatch(r"memory extraction completed total=([0-9]{1,9}) stage=(\S+)", message)
            failed = re.fullmatch(r"session (?:memory extraction failed session_hash=\S+|extraction step failed stage=(\S+))"
                                  r" error_type=(\S+)", message)
            if done:
                record.update(event="extracted", memories_extracted=int(done[1]), stage=done[2])
            elif failed:
                record.update(event="extraction_failed", stage=failed[1], error=failed[2])
            elif message.startswith("queue wait timed out; continuing phase2 completion timeout_seconds="):
                record["event"] = "queue_timeout"
            elif re.fullmatch(r"session memory extraction completed session_hash=\S+", message):
                record["event"] = "completed"
        elif logger == "openviking.session.compressor_v3" and message == cls.empty_result:
            record["event"] = "extraction_failed"
        return record

    # Both ends rebuild the JSON lines. A guest response cannot add fields or
    # put arbitrary text in a field the host recognizes.
    labels = {
        "type": ("session", "message", "model_change", "thinking_level_change", "usage", "compaction",
                 "branch_summary", "custom", "label", "session_info", "custom_message", "context_edit", "server"),
        "role": ("user", "assistant", "toolResult"),
        "toolName": ("openviking_find", "openviking_remember"),
        "stopReason": ("toolUse", "stop", "length", "error", "aborted"),
        "status": ("completed", "pending", "running", "failed", "cancelled", "cancelling", "timeout",
                   "missing_count", "not_committed"),
        "error": ("TimeoutError", "ValueError", "RuntimeError", "ConnectionError", "HTTPStatusError", "OSError"),
        "logger": ("openviking.observability.http", "uvicorn.access", "openviking.session.session",
                   "openviking.session.compressor_v3"),
        "level": ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"),
        "event": ("request", "extracted", "extraction_failed", "queue_timeout", "completed"),
        "stage": ("archive_summary", "long_term"),
        "message": (empty_result, "vikingFS unavailable, skipping v3 memory extraction", "other"),
    }

    @classmethod
    def filter_log(cls, text, parse=json.loads):
        unsafe = re.compile(r"(?i)authorization|api[_-]?key|bearer\s|password|secret|private key|"
                            r"(?:token|credential)['\"]?\s*[:=]|(?:sk-|ovk_|gh[pousr]_)[\w-]{8,}|[a-z0-9_-]{30,}")
        lines = []
        for line in text.splitlines():
            try:
                record = parse(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("type") not in cls.labels["type"]:
                continue
            clean = {key: record[key] for key, choices in cls.labels.items() if record.get(key) in choices}
            for key in ("stage", "error", "status", "toolName", "stopReason", "logger"):
                if record.get(key) is not None and key not in clean:
                    clean[key] = "other"
            stamp = record.get("timestamp")
            if isinstance(stamp, str) and re.fullmatch(
                    r"\d{4}(-\d\d){2}T\d\d(:\d\d){2}(\.\d{3})?Z", stamp, re.ASCII):
                clean["timestamp"] = stamp
            for key in ("isError", "pending", "degraded"):
                if type(record.get(key)) is bool:
                    clean[key] = record[key]
            code = record.get("status_code")
            if type(code) is int and 100 <= code < 600:
                clean["status_code"] = code
            for key in ("memories_extracted", "total", "failed", "skipped"):
                if type(record.get(key)) is int and 0 <= record[key] < 10**9:
                    clean[key] = record[key]
            lengths = record.get("text_lengths")
            if isinstance(lengths, list) and all(type(n) is int and 0 <= n < 10**9 for n in lengths):
                clean["text_lengths"] = lengths
            summary = json.dumps(clean)
            if not unsafe.search(summary):
                lines.append(summary + "\n")
        return "".join(lines)

    def checked_log(self, text, parse):
        # Scan the filtered copy in memory, before it leaves the guest. Use the
        # core release's scripts/scan.sh rules and the binary installed by prepare.
        rules = (self.core / "scripts/host-values.regex").read_text().splitlines()
        addresses = [re.compile(rule.split()[2]) for rule in rules if rule and not rule.startswith("#")]
        clean = self.filter_log(text, parse)
        clean = "".join(line for line in clean.splitlines(True) if not any(p.search(line) for p in addresses))
        if clean:
            result = subprocess.run(["betterleaks", "stdin", "--config", self.core / ".gitleaks.toml",
                                     "--ignore-gitleaks-allow", "--gitleaks-ignore-path", "/dev/null", "--redact"],
                                    input=clean.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=10)
            if result.returncode == 0:
                return clean
        return ""

    def evidence(self, run):
        logs = []
        try:
            tail = subprocess.check_output(["docker", "compose", "logs", "--no-color", "--no-log-prefix",
                                            "--tail", "200", "openviking"], cwd=self.ov,
                                           stderr=subprocess.STDOUT, timeout=10)
            logs.append(self.checked_log(tail.decode(errors="replace"), self.server_record))
        except (OSError, subprocess.SubprocessError):
            logs.append("")
        for path in sorted((self.sessions / run).glob("*.jsonl")):
            try:
                if path.resolve() == path and path.is_file() and path.stat().st_nlink == 1:
                    logs.append(self.checked_log(path.read_text(errors="replace"), self.session_record))
            except (OSError, subprocess.SubprocessError):
                logs.append("")
        print(json.dumps(logs))

    def spend(self):
        sql = 'select coalesce(sum(spend),0)::numeric(14,9) from "LiteLLM_SpendLogs"'
        result = subprocess.check_output(["docker", "compose", "exec", "-T", "database",
                                          "psql", "-U", "litellm", "-d", "litellm", "-Atc", sql],
                                         cwd=self.gateway, timeout=30)
        print(result.decode().strip())


# Host code. Keep child output private even when a command fails.
def host_env():
    return {name: os.environ[name] for name in ("HOME", "USER", "LOGNAME", "PATH", "TMPDIR") if name in os.environ}


def vm_config(row):
    # Ignore status and counters, but preserve JSON types (false is not 0).
    fields = ("name", "folder", "backend", "image", "tools", "links", "from", "net")
    return json.dumps({key: row[key] for key in fields if key in row}, sort_keys=True)


# Check again in the child, after changing directory by descriptor. Passing
# the path as Popen's cwd would reopen a possibly different directory.
ENTER_FOLDER = """
import os, sys
fd = int(sys.argv[1])
os.fchdir(fd)
os.close(fd)
if os.getcwd() != sys.argv[2] or not os.path.samefile(".", sys.argv[2]):
    sys.exit(1)
os.execvp(sys.argv[3], sys.argv[3:])
"""


class Trial:
    def __init__(self):
        self.folder = Path.home() / "vms/core-test"
        self.fd = self.awake = self.name = None
        self.verified_config = None
        self.names_before_create = None
        self.abort = False
        self.total = None
        self.peak = self.swap = 0
        self.free = 100

    def pin(self):
        require(self.folder.resolve(strict=True) == self.folder, "the trial folder must not use a symbolic link")
        self.fd = os.open(self.folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)

    def check_awake(self):
        if self.awake is not None and self.awake.poll() is not None:
            self.abort = True
            raise Refused("caffeinate stopped")

    @contextmanager
    def child(self, *args):
        self.check_awake()
        fds = ()
        guest = args[:2] == ("devvm", "limactl")
        diagnostics = guest and args[-3:] == ("python3", "-I", "-")
        if args[0] == "devvm" and args[1] != "ls":
            require(self.fd is not None, "missing trial folder")
        if args[0] == "devvm" and self.fd is not None:
            require(self.folder.resolve(strict=True) == self.folder and os.path.samefile(self.folder, self.fd),
                    "trial folder changed")
            fds = (self.fd,)
            args = (sys.executable, "-I", "-S", "-c", ENTER_FOLDER, str(self.fd), str(self.folder), *args)
        with subprocess.Popen(args, env=host_env(), pass_fds=fds, start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE if diagnostics else subprocess.DEVNULL) as proc:
            try:
                yield proc
            finally:
                if proc.returncode is None:
                    if guest:
                        self.abort = True  # A disconnected guest may still have work running.
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=5)

    def command(self, *args, data=b"", timeout=30, sample=False):
        with self.child(*args) as proc:
            deadline = time.monotonic() + timeout
            while True:
                self.check_awake()
                left = deadline - time.monotonic()
                if left <= 0:
                    self.abort = True
                    raise Refused(f"{args[0]} timed out")
                try:
                    output, errors = proc.communicate(data, timeout=min(5, left))
                    break
                except subprocess.TimeoutExpired:
                    data = None  # communicate resumes the same write
                    self.check_awake()
                    if sample and time.monotonic() < deadline:
                        self.sample()
        self.check_awake()
        if proc.returncode and errors:
            for line in reversed(errors.decode(errors="replace").splitlines()):
                if Guest.diagnostic(line):
                    print(" ".join(line.split()), file=sys.stderr)
                    break
        require(proc.returncode == 0, f"{args[0]} failed (exit {proc.returncode})")
        return output.decode().strip()

    @contextmanager
    def exclusive(self):
        try:
            LOCK.mkdir(mode=0o700)
        except FileExistsError:
            raise Refused("Mac heavy lock is busy") from None
        try:
            with self.child("caffeinate", "-i", "-t", "10800") as guard:
                self.awake = guard
                if self.folder.exists():
                    self.pin()
                try:
                    yield
                    self.check_awake()
                finally:
                    self.awake = None  # A failed sleep guard must not block an emergency stop.
                    if self.name or self.names_before_create is not None:
                        self.finish()
                require(guard.poll() is None, "caffeinate stopped")
        finally:
            if self.fd is not None:
                os.close(self.fd)
            LOCK.rmdir()

    def free_percent(self):
        value = self.command("memory_pressure", "-Q")
        match = re.search(r"free percentage:\s*(\d+)%", value)
        require(match, "missing Mac memory reading")
        free = int(match[1])
        self.free = min(self.free, free)
        return free

    def finish(self):
        # A lost sample or aborted guest can leave work running over SSH.
        # Stop only the verified VM, while we still own the lock and folder.
        low = True
        try:
            low = self.free_percent() < 25
        finally:
            if low or self.abort:
                if self.names_before_create is not None:
                    # A failed create can leave a running VM without the extra network rules.
                    _, candidate = self.inventory()
                    require(candidate and candidate["name"] not in self.names_before_create,
                            "cannot identify the new trial VM")
                    self.identify_vm(candidate)
                _, row = self.inventory()
                require(row and row["name"] == self.name, "cannot confirm the VM to stop")
                if row["status"] == "Running":
                    require(vm_config(row) == self.verified_config, "VM changed before stop")
                    self.here("stop", timeout=180)
                    _, row = self.inventory()
                    require(row and row["name"] == self.name and row["status"] == "Stopped",
                            "could not confirm the stopped VM")
        require(not low, "less than 25% free Mac memory; trial VM stopped")

    def precheck(self, vms, current):
        # Colima emits one JSON object per line. Never select a profile or a Docker context.
        for line in self.command("colima", "list", "--json").splitlines():
            profile = json.loads(line)
            require(profile["name"] != "default" or profile["status"].lower() == "stopped",
                    "Colima default is not stopped")
        require(all(row == current or row["status"] == "Stopped" for row in vms), "another devvm VM is active")
        running = current and current["status"] == "Running"
        free = self.free_percent()
        if running and free < 25:
            self.check_vm(current)  # Identify the target before the low-memory cleanup.
        require(free >= (25 if running else 50), "not enough free Mac memory")

    def inventory(self):
        require(self.folder.resolve() == self.folder, "the trial folder must not use a symbolic link")
        rows = json.loads(self.command("devvm", "ls", "--json"))["vms"]
        matches = [row for row in rows if row["folder"] == str(self.folder)]
        require(len(matches) <= 1, "ambiguous trial folder")
        if not matches:
            return rows, None
        row = matches[0]
        require(self.folder.is_dir() and row["folder_state"] == "there"
                and row["status"] in ("Running", "Stopped")
                and re.fullmatch(r"devvm-core-test-[0-9a-f]{14}", row["name"])
                and (not self.name or row["name"] == self.name),
                "cannot identify core-test")
        return rows, row

    def here(self, *args, timeout=30):
        return self.command("devvm", *args, "--here", "--no-input", timeout=timeout)

    def reset(self, yes):
        _, row = self.inventory()
        require(row is not None, "no VM belongs to the trial folder")
        if not yes:
            require(input("Type core-test to delete the VM and disk: ") == "core-test", "not confirmed")
        require(self.inventory()[1] == row, "VM changed before reset")
        if row["status"] == "Running":
            self.here("stop", timeout=180)
        _, stopped = self.inventory()
        require(stopped and stopped["name"] == row["name"] and stopped["status"] == "Stopped",
                "could not confirm the stopped VM")
        self.here("rm", "--force", "--no-export", timeout=180)

    def identify_vm(self, row):
        require(row and row["backend"] == "lima" and row["image"] == "docker+desktop"
                and not row["tools"] and not row["links"] and not row.get("from")
                and row["net"] == "allowlist", "unexpected VM configuration")
        size = json.loads(self.here("size", "--json"))
        require((size["cpus"], size["memory_gib"], size["disk_gib"]) == (4, 8, 100)
                and not size.get("pending") and json.loads(self.here("ports", "--json"))["ports"] == "none"
                and json.loads(self.here("ssh-agent", "--json"))["mode"] == "off",
                "unexpected size, ports or SSH agent")
        network = json.loads(self.here("network", "--json"))
        rules = {r for policy in network["allowlist"] if not policy.get("builtin") for r in policy["rules"]}
        allowed = {h + ":443" for h in HOSTS}
        require(network["policy"] == "allowlist" and rules <= allowed, "unexpected network rules")
        self.name = row["name"]
        self.verified_config = vm_config(row)
        return allowed - rules

    def check_vm(self, row, add=False):
        missing = self.identify_vm(row)
        if add and missing:
            self.here("network", "allow", *sorted(missing))
            return self.check_vm(row)
        require(not missing, "missing network rules")

    def remote(self, *args, data=b"", sample=False):
        # Use the exact VM name, not a possibly ambiguous SSH alias. Never let Lima start it.
        return self.command("devvm", "limactl", "shell", "--start=false", "--workdir", "/", self.name,
                            *args, data=data, sample=sample, timeout=GUEST_TIMEOUT if sample else 30)

    def sample(self):
        # devvm space counts all allocated blocks in the instance directory,
        # not the nominal size of a sparse disk. Leave 5 GiB between samples.
        instance = Path.home() / ".local/share/devvm/lima" / self.name
        require(instance.is_dir() and not instance.is_symlink(), "missing Lima instance directory")
        blocks = sum(p.lstat().st_blocks for p in instance.rglob("*"))
        if blocks * 512 >= 35 * 1024**3 or self.free_percent() < 25:
            self.abort = True
            raise Refused("trial reached the disk or memory limit")
        values = self.remote("awk", "/^(MemTotal|MemAvailable|SwapTotal|SwapFree):/ {print $2}", "/proc/meminfo")
        total, available, allocated, free = map(int, values.split())
        self.peak = max(self.peak, total - available)
        self.swap = max(self.swap, allocated - free)

    def guest(self, step, *args):
        print(f"  guest: {step}", flush=True)
        imports = "import json, os, re, subprocess, sys, time\nfrom pathlib import Path\n"
        program = imports + inspect.getsource(Guest) + f"\nGuest().{step}(*{args!r})\n"
        return self.remote("python3", "-I", "-", data=program.encode(), sample=True)

    def up(self, args):
        rows, row = self.inventory()
        self.precheck(rows, row)
        secret = os.environ.get("OPENROUTER_API_KEY", "")
        has_key = re.fullmatch(r"[A-Za-z0-9_-]{30,256}", secret)
        if row:
            self.check_vm(row, add=True)
        else:
            require(args.github_owner and has_key, "supply --github-owner and set OPENROUTER_API_KEY for a new VM")
            if self.fd is None:
                self.folder.mkdir(mode=0o700, parents=True)
                self.pin()
            require(not os.listdir(self.fd), "a new trial needs an empty folder")
            self.names_before_create = {vm["name"] for vm in rows}
        if not row or row["status"] == "Stopped":
            options = () if row else CREATE
            self.here(*options, timeout=1800)
            self.names_before_create = None
        _, active = self.inventory()
        require(active and active["status"] == "Running", "VM not running")
        self.check_vm(active, add=True)
        self.sample()
        state = self.guest("preflight", str(self.folder), args.github_owner, args.litellm, args.openviking, args.core)
        if state == "fresh":
            require(args.github_owner, "supply --github-owner for a new install")
            require(has_key, "set OPENROUTER_API_KEY in the caller")
            self.guest("prepare", args.github_owner, args.litellm)
            self.remote("python3", "-I", "-c", inspect.getsource(receive_key) + "\nreceive_key()", data=secret.encode())
            self.guest("gateway_up")
            self.guest("viking", args.github_owner, args.openviking)
            self.guest("install_core", args.github_owner, args.core)
        else:
            require(state == "installed", "unrecognized installation")
        self.guest("verify", args.github_owner if state == "fresh" else None)

    def events(self, home):
        events = json.loads(self.here("network", "log", "--json", "-n", "1000000"))["events"]
        for event in events:
            host = event["host"].lower().rstrip(".").strip("[]")
            try:
                local = not ipaddress.ip_address(host).is_global
            except ValueError:
                local = "." not in host or host.endswith(".local")
            require(not local and not any(host == h or host.endswith("." + h) for h in home),
                    "a proxy event names a home address")
        return events

    def proxy(self, home):
        baseline = self.events(home)
        start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.remote("curl", "-fsSI", "--max-time", "15", "-o", "/dev/null", "https://github.com/")
        events = self.events(home)
        require(events[:len(baseline)] == baseline and any(
            e["host"] == "github.com" and e["port"] == 443 and e["event"] == "tunnel" and e["time"] >= start
            for e in events[len(baseline):]), "missing fresh proxy event")

    def desktop(self):
        # The relay prints its password alongside the address. Keep both private.
        with self.child("devvm", "desktop", "--no-open", "--here", "--no-input") as proc:
            deadline = time.monotonic() + 60
            output = bytearray()
            while time.monotonic() < deadline:
                self.check_awake()
                if not select.select([proc.stdout], [], [], 1)[0]:
                    continue
                chunk = os.read(proc.stdout.fileno(), 4096)
                require(chunk, "desktop did not start")
                output.extend(chunk)
                address = re.search(rb"(?m)^vnc://127\.0\.0\.1:(\d{1,5})\r?\n", output)
                if address:
                    with socket.create_connection(("127.0.0.1", int(address[1])), timeout=5) as conn:
                        with conn.makefile("rb") as reader:
                            require(reader.read(12) == b"RFB 003.008\n", "invalid desktop answer")
                    proc.send_signal(signal.SIGINT)
                    proc.wait(timeout=5)
                    return
            raise Refused("desktop timed out")

    def test(self, args):
        home = {value.lower().strip(".") for value in args.home_host}
        require(home and all(re.fullmatch(r"[a-z0-9_.:-]+", h) for h in home),
                "supply --home-host for each home host or domain, without a URL")
        rows, row = self.inventory()
        self.precheck(rows, row)
        require(row and row["status"] == "Running", "run up first")
        self.check_vm(row)
        self.sample()
        run = uuid.uuid4().hex
        try:
            self.rounds(home, run)
        except Exception:
            if not self.abort:
                try:
                    self.save_logs(run)
                except (Refused, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired, RuntimeError):
                    print("core-test: could not collect guest logs", file=sys.stderr)
            raise

    def save_logs(self, run):
        _, row = self.inventory()
        require(row and row["status"] == "Running" and vm_config(row) == self.verified_config,
                "cannot confirm trial VM for log collection")
        self.sample()
        logs = json.loads(self.guest("evidence", run))
        require(isinstance(logs, list) and all(isinstance(log, str) for log in logs), "invalid guest logs")
        root = self.folder.with_name("core-test-logs")
        folder = root / (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + run[:8])
        # Keep each parent open. No mkdir or file open follows a replaced name.
        with ExitStack() as stack:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            parent = os.open(root.parent, flags)
            stack.callback(os.close, parent)
            for directory in (root, folder):
                try:
                    os.mkdir(directory.name, 0o700, dir_fd=parent)
                except FileExistsError:
                    if directory != root:
                        raise
                parent = os.open(directory.name, flags, dir_fd=parent)
                stack.callback(os.close, parent)
                info = os.fstat(parent)
                require(info.st_uid == os.getuid() and info.st_mode & 0o777 == 0o700, "unsafe log folder")
            for index, log in enumerate(logs):
                clean = Guest.filter_log(log)
                if clean:
                    name = f"turn-{index}.jsonl" if index else "openviking.log"
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                    with os.fdopen(os.open(name, flags, 0o600, dir_fd=parent), "w") as stream:
                        require(folder.resolve(strict=True) == folder and os.path.samefile(folder, parent),
                                "log folder changed")
                        stream.write(clean)
        print(f"core-test: filtered guest logs: {folder}", file=sys.stderr)
        if not logs or not all(logs):
            print("core-test: some guest logs were unavailable or failed filtering", file=sys.stderr)

    def rounds(self, home, run):
        previous = boot = ""
        for phase in ("before", "after"):
            print(f"{phase} restart:")
            if phase == "after":
                rows, row = self.inventory()
                require(row and row["status"] == "Running", "trial VM changed before restart")
                self.precheck(rows, row)
                self.here("restart", timeout=600)
                self.check_vm(self.inventory()[1])
            current = self.guest("verify")
            require(current and current != boot, "cannot confirm a new boot")
            boot = current
            self.desktop()
            for step in ("gateway_checks", "viking_checks", "core_checks"):
                self.guest(step)
            marker = uuid.uuid4().hex[:10]
            before = self.cost()
            require(Decimal(before) < 1, "USD 1 limit reached")
            try:
                self.guest("memory_check", previous, marker, run)
                previous = marker
                self.guest("footer")
            finally:
                self.total = None if self.abort else self.cost()
            require(Decimal(before) < Decimal(self.total) < 1, "missing spend or USD 1 limit reached")
            self.proxy(home)

    def summary(self):
        print(f"Summary: LiteLLM cumulative USD {self.total if self.total is not None else 'unavailable'}; "
              f"guest peak {self.peak // 1024} MiB, swap {self.swap // 1024} MiB; "
              f"Mac minimum free {self.free}%")

    def cost(self):
        amount = self.guest("spend")
        require(re.fullmatch(r"[0-9]+\.[0-9]{9}", amount), "invalid spend total")
        return amount


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("up", "test", "reset", "status"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--dry-run", action="store_true", help="print the plan only")
        if name == "up":
            sub.add_argument("--github-owner", help="trusted GitHub publisher of all three releases")
            for repo, tag in zip(("litellm", "openviking", "core"), TAGS):
                sub.add_argument("--" + repo, default=tag, help="release tag (default: %(default)s)")
        elif name == "test":
            sub.add_argument("--home-host", action="append", default=[], help="home host or domain; repeat as needed")
        elif name == "reset":
            sub.add_argument("--yes", action="store_true", help="skip typed confirmation")
    args = parser.parse_args(argv)
    try:
        print("Target: ~/vms/core-test only.")
        if args.action in ("up", "status"):
            tags = (args.litellm, args.openviking, args.core) if args.action == "up" else TAGS
            require(all(re.fullmatch(r"portable-v\d+\.\d+\.\d+", t) for t in tags[:2])
                    and re.fullmatch(r"core/\d{8}-[0-9a-f]{7}", tags[2]), "invalid release tag")
            print("up: start 4 CPUs, 8 GiB, 100 GiB sparse, docker+desktop, allowlist.")
            print("Add HTTPS:", ", ".join(HOSTS))
            print("LiteLLM, OpenViking, core:", *tags, "(Pi USD 0.28, memory USD 0.38)")
        if args.action in ("test", "status"):
            print("test: releases, verifiers, desktop, footer, Pi memory and proxy; restart and repeat; cost and peak RAM.")
            print("On test failure, save filtered guest logs under ~/vms/core-test-logs/ when safe.")
        if args.action in ("up", "test", "status"):
            print("Stop the verified trial VM below 25% free Mac memory.")
        if args.action in ("reset", "status"):
            print("Warning: reset deletes the VM, disk, keys and test data.")
        if args.dry_run:
            return 0
        if args.action == "status":
            trial = Trial()
            row = trial.inventory()[1] if trial.folder.exists() else None
            print("VM:", row["status"] if row else "absent")
            return 0
        if args.action == "up" and args.github_owner:
            require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", args.github_owner), "invalid GitHub owner")
        trial = Trial()
        try:
            with trial.exclusive():
                if args.action == "reset":
                    trial.reset(args.yes)
                elif args.action == "up":
                    trial.up(args)
                else:
                    trial.test(args)
        finally:
            if args.action == "test" and trial.name:
                trial.summary()
        print(f"{args.action}: passed")
        return 0
    except Refused as exc:
        print(f"core-test: {exc}", file=sys.stderr)
    except (OSError, EOFError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(f"core-test: {type(exc).__name__}; check the tools and their output formats", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
