# Ona places on Linux

Settings → Ona → **Account** shows what Qoqpit found. **Ona configuration** lists the Ona
CLI configurations kept for Qoqpit: `configuration.yaml` in the plugin's data folder,
`~/.local/state/*/configuration.yaml` and `~/.*/ona.yaml`, each only when it holds contexts
and is not your own `~/.ona` or `~/.gitpod` sign-in. **Ona context** lists the contexts of the
chosen configuration, its active one first; Qoqpit reads only their names. **Kernel's Ona
environment** names the environment Qoqpit runs in, found by itself from
`ONA_ENVIRONMENT_ID` or `GITPOD_ENVIRONMENT_ID`, and lists the account's environments by
name. **Check** says in plain words whether Ona answers and as whom. A path, context or
environment ID not listed is typed after **Other…** in the same list. A change takes
effect at once: the
plugin is set up again, with no restart. The settings are `ona-place.config`,
`ona-place.context` and `ona-place.kernelMachineId`; `ona-place.check` is the check.
`kernel.places.providers` identifies the account and organization Qoqpit uses. The provider
learns the account's running and total limits from Ona's quota refusals.

`kernel.terminals.list` includes the lifecycle phase and its timestamp for each
managed place. `kernel.places.phase` returns the phase without opening SSH.
Subscribe to `kernel.places.phase.changed` for newly discovered machines and phase
changes. Use `kernel.places.create` with provider `ona-place`, a name and optional
`source` (HTTPS URL or Ona project ID) and `classId` inside `options`. The ID
returned by create is the place to use for sessions. Start, stop and delete use
`kernel.places.start`, `kernel.places.stop` and `kernel.places.delete`.
A stop keeps session records and conversations. Once the machine runs again, the
kernel resumes the sessions whose agents ran when it stopped, each once, after
waiting up to a minute for SSH, while `kernel.sessions.autoResume` is on. Resume
the others explicitly with `kernel.sessions.resume` once SSH is reachable.
Deleting a machine with active sessions requires `endSessions: true`.

On the page, **New place** → **Ona** asks for the same name, source and class. A place's
page offers Start, Stop and Delete; Delete is offered only for machines Qoqpit made, never
for the kernel's own machine, and names the sessions that would end before it asks Ona.
`kernel.places.list` lists every place with its kind and state, and
`kernel.places.changed` tells when one appears, changes or goes.

An agent on an Ona machine sends messages with `qoqpit-message` and moves the person's page
with `qoqpit-page`, as on Qoqpit's own computer: both leave their requests in the session's
outbox, which Qoqpit reads through its own connection to the place. When that connection
does not answer, `qoqpit-page` says so in one line beginning `this place cannot carry
qoqpit-page`; the move is not kept for later.

## Keeping machines awake

Ona stops a machine it sees as unused, and an agent working in a terminal is not use to it.
While `ona-place.keepAwake` is on, the plugin keeps a place's machine awake while one of its
sessions starts, works or waits for the person, or runs idle with a message waiting for its
agent, and lets it go `ona-place.letGoAfter` minutes after the last of them, so an unused
machine still stops. While `ona-place.keepKernelAwake` is on and Qoqpit runs on an Ona
machine whose ID it knows, that machine is kept awake while any session anywhere is used so,
and let go after the same time. Both are on at first; the switch's description in Settings
says whether Qoqpit runs on an Ona machine. Each machine kept awake has one
`ona environment keep-alive --environment-id <id> -q -- sleep <seconds>` of the dedicated
configuration, in a process group of its own that ends when the machine is let go, stops or
leaves the places; the sleep ends it by itself should Qoqpit not. A keep-alive that fails,
such as for an ended sign-in or a refusal, is a warning by Settings on the Ona page naming
the machine and why, and is tried again five minutes later. A machine that stops all the
same shows on its page as stopped with the time, with the sessions it interrupted and Start.

## Manual check with one disposable environment

Use an Ona Linux machine with the provisioned `ONA_DASHBOARD_TOKEN`. Obtain
the expected Ona server, account ID and organization ID from the coordinator.
Bootstrap the dedicated context under a private directory outside the checkout.
The CLI receives the token in the environment of just the login subprocess.
[Ona PAT documentation](https://ona.com/docs/ona/integrations/personal-access-token)

```sh
qoqpit_profile="$HOME/.local/state/qoqpit-disposable-check"
qoqpit_org='<authorized organization UUID>'
qoqpit_ona_host='<authorized Ona HTTPS origin>'
python3 - "$qoqpit_profile" "$qoqpit_org" "$qoqpit_ona_host" <<'PY'
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

os.umask(0o077)
profile, organization, host = Path(sys.argv[1]), str(UUID(sys.argv[2])), sys.argv[3]
private_home = profile / "home"
private_home.mkdir(mode=0o700, parents=True, exist_ok=True)
if any(path.is_symlink() or path.stat().st_mode & 0o077 for path in (profile, private_home)):
    raise SystemExit("Use a private profile directory with owner-only access.")
config = profile / "configuration.yaml"
if config.is_symlink():
    raise SystemExit("Use a regular dedicated config file.")
if not config.exists():
    token = os.environ.get("ONA_DASHBOARD_TOKEN")
    if not token:
        raise SystemExit("The provisioned Ona token is unavailable.")
    environment = {key: os.environ[key] for key in ("PATH", "LANG", "SSL_CERT_FILE")
                   if key in os.environ}
    environment.update(HOME=str(private_home), ONA_TOKEN=token)
    login = subprocess.run(
        ["ona", "--config", str(config), "login", "--context-name",
         "qoqpit-task23", "--host", host, "--org", organization, "--non-interactive"],
        env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=60, check=False,
    )
    if login.returncode:
        raise SystemExit("Ona could not initialize the dedicated context.")
if config.stat().st_mode & 0o077:
    raise SystemExit("The dedicated Ona config requires owner-only access.")
PY
```

Confirm all Qoqpit allocations with the coordinator, including parked machines
and the machine running the check. Confirm the account's limit of 10 active
environments and its total limit. Use a blank Ona environment with no source
checkout when organization policy permits. Its Linux image needs Python 3.11+
and tmux. If blank environments are restricted, agree on an isolated disposable
project with the coordinator and use its ID or HTTPS repository URL with
`--source`.

Run this command with `--preflight` to verify identity, allocations and counts
by reading Ona. Remove `--preflight` only after the coordinator confirms
capacity on the account and releases one of the three Qoqpit allocations for
the check. Pass each current allocation separately.

```sh
HOME="$qoqpit_profile/home" uv run --locked python scripts/check_ona_place.py \
  --config "$qoqpit_profile/configuration.yaml" --context qoqpit-task23 \
  --account-id '<authorized account ID>' --organization-id "$qoqpit_org" \
  --kernel-id '<kernel environment ID>' \
  --allocated '<kernel environment ID>' --allocated '<other allocated Qoqpit ID>' \
  --running-limit 10 --total-limit '<Ona total limit>' --from-scratch --preflight
```

The check creates one uniquely named machine. It measures the time from the
create request to the returned ID, to running and to usable SSH separately.
It writes a marker over the shared SSH place, stops the machine, tries a read
while stopped, starts it explicitly, times running and usable SSH again, and
checks that the marker survived. The session and conversation resume scenario
runs in the local test suite with a stand-in harness.

Automatic cleanup requires the full ID returned by create, matching the name
in a fresh inventory for the same account and absent from the initial
inventory. If create returns no confirmed ID, the check only reads inventory
and reports matches for reconciliation. Verify the provider's create response
before taking any action on a reported match. Take the timings and verified
deletion from the output into the pull request.

Set `--diagnostics-dir` to an existing owner-only directory outside the
checkout to keep the private report from an unrecognized create refusal.
The report keeps the provider code and a short allowlisted trace when available.

For an approved disposable that needs host preparation, use
`uv run --locked python -m tests.ona_prepared_smoke` with the same options.
After the environment is running, the check verifies the returned ID and uses
a separate native SSH process with `--start=false` to prepare Python 3.11+ and
tmux. It reports native SSH, package preparation, and Qoqpit worker timings
separately. The terminal runs a synthetic agent and checks explicit resumption
of its conversation. A preparation refusal ends the check with normal cleanup.
