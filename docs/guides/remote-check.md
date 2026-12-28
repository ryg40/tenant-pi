# Full check on another machine

`scripts/remote_check.py` runs the full check of one commit on another Linux machine, so that your own computer stays free. The other machine needs no login, no key and no access to your repository: the commit goes there as a Git bundle over ssh. The history of the commit goes there too, so that machine must be allowed to have the whole repository.

## Use

```sh
python3 -B scripts/remote_check.py            # HEAD; the checkout must be clean
python3 -B scripts/remote_check.py <commit>
```

The program for the other side, `scripts/remote_check_host.py`, comes from HEAD of the checkout that runs the command. A change that is not committed never goes there.

The output comes back while the check runs. The exit code gives the result:

| Exit code | Meaning |
| --- | --- |
| 0 | The full check passed there. A remote stamp is written here. |
| 2 | Bad input, no local file, or no program for the other side in HEAD. Nothing ran. |
| 3 | No result: the connection broke, the time ran out here, the check ran into its limit there, the other machine refused, or nothing proves that this run checked this commit. Run the check here with `scripts/worktree_check.py`. |
| Another code | The check failed there with this code. |

`python3 -B scripts/worktree_check.py --stamp-status` names a remote stamp of the current commit on its own line. A stamp that is empty, broken or from another commit or tree does not count. The exit code counts only the local stamp.

## The local file

`~/.config/herdr-skill/remote-check.json` holds the way to the other machine (`$XDG_CONFIG_HOME` replaces `~/.config` when it is set). It never goes into the repository. Give it mode 600; the command refuses a file that other users can read.

`command` is the list of words that opens a login `bash` on the other machine. That `bash` must read its commands from the input:

```json
{"command": ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "<host>", "bash -l"]}
```

For a Linux in WSL behind a second ssh host, the last two words are:

```json
["<first host>", "ssh -o BatchMode=yes <Windows host> wsl.exe -d kit-check -u check -e bash -l"]
```

Remove the file to turn the remote check off.

## Set up the Linux

These steps make a small Fedora in WSL 2 on a Windows machine. On another Linux machine, start with step 3 and use a user of its own without `sudo`.

1. Download the WSL image of Fedora and its checksum file from the Fedora download server. Check the signature and the checksum. Use a release with the Python version of your own computer.
2. Import the image into a folder on a drive with 10 GB of free space:

   ```powershell
   wsl --import kit-check D:\wsl\kit-check <image file> --version 2
   ```

   Then write `/etc/wsl.conf` in the new Linux. It keeps the Windows drives and the Windows programs out:

   ```ini
   [automount]
   enabled=false
   mountFsTab=false
   [interop]
   enabled=false
   appendWindowsPath=false
   [user]
   default=check
   ```

3. As root, install the packages and make the user. All Linuxes of one Windows share `/mnt/wsl`, and a container machine can keep a socket there that belongs to user ID 1000. So give this user another ID:

   ```sh
   dnf -y install python3 git-core zsh procps-ng diffutils findutils which tar gzip xz gawk hostname openssl jq
   useradd -u 48370 -U -m -s /bin/bash check
   ```

4. Run `wsl --terminate kit-check` on Windows, so that the settings count. Then, as `check`, look for a socket of another Linux that this user can write to. The command must print nothing:

   ```sh
   for file in $(find /mnt/wsl 2>/dev/null); do [ -S "$file" ] && [ -w "$file" ] && echo "$file"; done
   ```

5. As `check`, install Node 24, Betterleaks and Pi below `~/.local`, at the versions of `.github/workflows/checks.yml` and `config/manifest.json`. Put their folders on `PATH` in `~/.bash_profile`.
6. Bring the repository to `~/tenant-pi`, for example as a bundle. For a shallow clone, copy its `.git/shallow` first. Check out the commit.
7. Install the test packages there: the setup step in [the package tests](../packages.md#tests), with the Pi links.
8. Write the local file on your own computer and run the check of a commit that passed here.

Repeat steps 6 and 7 when a `package-lock.json` changes, and step 5 when the Pi or Betterleaks version changes. Until then the check there stops with `no installed dependencies match`, or it tests with the old version. The command reports that stop as a failed check, so read the output.

## Way back

Remove the local file. Then, on Windows:

Warning: this command deletes that Linux and everything in it.

```powershell
wsl --unregister kit-check
```

Remove the empty folder `D:\wsl\kit-check` after that.

## Limits

- Never use a remote check for a release, for a check with a secret, for macOS, or for a test with a live `hc`. The publisher does not accept a remote stamp: the machine, the Python version and the tools can differ from yours.
- The check runs the code of the commit as the user `check`. A Linux in WSL is no strong wall: it shares the network and `/mnt/wsl` with the other Linuxes of that Windows. Put no key, login or token into it.
- The other machine refuses below 4 GB of available memory. It takes its own lock for heavy jobs, `~/.cache/heavy-jobs/heavy.lock`; your computer takes none.
- The command gives up after 60 minutes, and that is "no result". The time includes each wait for a lock there. `--timeout <seconds>` changes it.
- Only one remote check runs there at a time. A second one waits for its end and then starts. Each run has its own repository, worktree and stamp in a folder in `~/.cache/remote-check` that only the user `check` can open.
- When the connection breaks, the other machine stops the check and each process of it, at the latest after about 90 seconds.
- When the program on the other side is itself killed, its check can go on there, and the command here can wait until its time runs out. The next remote check ends it before it starts: each process of a check has the variable `REMOTE_CHECK_RUN` with the folder of its run in its environment, and that folder is still in `~/.cache/remote-check`. A process that a test started with an empty environment has no such mark; end it by hand.
- After such a kill or a sudden restart of that machine, files can stay there: folders in `~/.cache/remote-check`, `/var/tmp/wt-*` and a bundle `/var/tmp/tmp*`. Remove them when no check runs, and only after the next remote check: without the folder of its run, that check does not end a process that was left.
