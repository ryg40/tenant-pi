# Google AI Ultra usage

The `Google` row shows the remaining monthly allowance and the time until reset.
This allowance is separate from the weekly Antigravity pool. Both meters share one footer row. <!-- edition:full-line -->

Warning: The meter is on by default. After the login, it sends the access token of the plan to Google's usage endpoint, read-only. Google does not say whether a display like this one counts as an unofficial plugin, which can end the access to the plan in other apps. To keep the meter off from the start, write `{"enabled": false}` into `<profile>/google-ultra-usage/settings.json` before step 1.

The provider guide says what Google does with prompts and code on this plan: see [Google AI Ultra](../../../docs/guides/providers.md#google-ai-ultra).

Do steps 2 and 3 only when you leave the meter on. Without the meter, Pi has no `/usage` command of this kit.

1. Run `/login google-ai-ultra` in Pi.
2. Run `/reload` to load the meter with that login.
3. Run `/usage` to see the remaining and used percentages, the local reset time and the share of usage by model.

A model with a 100% share accounts for all usage so far. It has not necessarily used the whole allowance.

## Requests

With a login, the operations footer requests a reading at startup and on its health polls.
Sessions with the same login on this host share one automatic request every five minutes, including failed requests.
If the cache is unavailable, each session applies the same limit separately.
`/usage` requests a new reading and updates the footer. Concurrent requests in one session share one call.
The meter stops waiting after ten seconds. It does not retry or follow redirects.
A failed request or a missing allowance or reset time shows `unknown`. Missing or invalid model shares do not hide the allowance. The footer shows the age after five minutes and drops the number at reset.

Pi supplies the login header through `getProviderAuth`. Only Pi can refresh the login under its credential lock.
The meter sends the access token to Google's [usage endpoint](https://generativelanguage.googleapis.com/v1alpha:getUsagePerUserQuota) in a GET request.
It saves the check time, remaining percentage, reset time and model shares in `$XDG_CACHE_HOME/claude-pi-footer/google-ultra-<login>.json` (mode `0600`).
The cache root defaults to `~/.cache`. The file name uses a hash of the login's public key, not the token.
If Pi supplies no public key, the meter uses a hash of the profile path instead.
The doctor checks for a login without contacting Google.
A footer reads the file only at that path: a symbolic link or a file that is not regular gives no reading.
The Claude Code status line shows the same row from this file only when the saved login has both coordinates of its public key (`dpopKey.x` and `dpopKey.y`). <!-- edition:full-line -->
It reads only these two values of the login. It never uses the hash of the profile path, and it never contacts Google. <!-- edition:full-line -->

To turn the meter off later, set `"enabled": false` in `<profile>/google-ultra-usage/settings.json` and run `/reload`.
