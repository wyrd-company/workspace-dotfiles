# Kynes

[Kynes](https://wyrd.foo/docs/kynes/) lets an operator sign authority for an agent to act on. Homebrew installs the `kynes` CLI from the [tool manifest](tools.md). `kynes skill` is the guide agents follow.

## Client configuration

`run_after_kynes-client.sh.tmpl` sets two settings in `~/.config/kynes/client.yml` on every `chezmoi apply`, from `.chezmoidata/kynes.yml`. Any other setting there, such as `pinned-keys`, stays.

- `service_url`: the Kynes service, `https://kynes.internal`. The devcontainer also exports it as `KYNES_SERVICE_URL`, which wins over the file.
- `ssh_identity`: the SSH identity that signs requests, `cert:comment:kynes-client`. It is a short-lived certificate that the Wyrwood SSH agent (`SSH_AUTH_SOCK`) offers. The service trusts the CA that issues it, and shows requests under the certificate's principal, which is the workspace's name.

`kynes request`, `kynes request-template`, `kynes request-voucher`, `kynes collect` and `kynes templates` sign what they send with that identity. `kynes verify` and `kynes attenuate` need none. There is no shared secret: kynes 0.3.0 ignores `credentials.yml` and `KYNES_CREDENTIALS`.

A fork that runs its own Kynes sets both in `.chezmoidata/zz-fork/kynes.yml` (see [Fork overlay](fork-overlay.md)), and `KYNES_SERVICE_URL` in its workspace-template's `devcontainer.json`, because that variable wins.

Only the default path is supported. Where `KYNES_CONFIG` or `XDG_CONFIG_HOME` is set, kynes reads another file, which this script does not write. The workspace sets neither.

## Upgrade first, configure second

A kynes older than 0.3.0 refuses a `client.yml` that holds `ssh-identity`. Every command that reads the file then fails, even `kynes verify`, which `git` runs for a thread that a token registered. So each apply works in this order:

1. `run_onchange_after_brew-minimum-versions.sh.tmpl` upgrades kynes to the `minimum_version` in the tool manifest. When it cannot, the apply stops here and the old kynes keeps working without the file.
2. `run_after_kynes-client.sh.tmpl` has the installed kynes validate that exact file, and only then puts it in place.

chezmoi runs these scripts by name, after it has written its files. That is why `client.yml` is not a chezmoi file, and why the second script's name must sort after the first's.

To go back to an older kynes, remove `ssh-identity` from `~/.config/kynes/client.yml` first.

## Checking

```bash
kynes --version                        # 0.3.0 or later
kynes config validate --mode client    # exits 0
kynes templates                        # one signed request to the service
```

`kynes templates` exits non-zero with a reason when the agent offers no such certificate (`ssh-add -L | grep kynes-client`) or the service refuses it.

Tests: `python3 -m unittest tests.test_kynes`.
