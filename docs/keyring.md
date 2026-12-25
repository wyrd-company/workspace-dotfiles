# Keyring

[vault-keyring](https://wyrd.foo/docs/vault-keyring/) is the keyring of the workspace's session bus. Programs that use a Linux keyring, such as `gh`, keep their logins in OpenBao through it, so a rebuilt workspace still has them and none is in a file. An operator signs in to `gh` once, and every workspace with that operator's policy has the login.

## Policies

Each workspace has a private store, and each operator has a shared one. The keyring reads and writes both through the Wyrwood socket.

1. In Wyrwood, create a policy named `keyring`. Allow Menagerie to use it and mark it required there. Menagerie fills in `{{binding.keyring}}` with the workspace's name, which has to be `workspace` in the workspace's `/etc/workspace/config.yml`.

   ```hcl
   path "kv/data/keyrings/machines/{{binding.keyring}}/*" {
     capabilities = ["create", "read", "update"]
   }
   path "kv/metadata/keyrings/machines/{{binding.keyring}}/*" {
     capabilities = ["create", "update", "list"]
   }
   ```

2. Add the operator's shared store to the operator's own policy, `operator-<handle>`:

   ```hcl
   path "kv/data/keyrings/people/<handle>/*" {
     capabilities = ["create", "read", "update"]
   }
   path "kv/metadata/keyrings/people/<handle>/*" {
     capabilities = ["create", "update", "list"]
   }
   ```

**Everyone who works in a workspace with an operator's policy can use that operator's GitHub login there, agents included.**

A policy takes effect at the next `chezmoi apply`. Until the workspace has the `keyring` policy, an apply sets nothing up and says so.

## What an apply does

- `dot_config/vault-keyring/config.yml.tmpl` lists the workspace's store and every operator's. OpenBao decides which of them the workspace can use.
- `run_after_vault-keyring.sh.tmpl` registers the keyring with the session bus. It also adds the account of each operator whose store the workspace has to `~/.config/gh/hosts.yml`, because `gh` looks for a login only for the accounts it knows. It adds a name and no login, and keeps what is in the file.

An operator's GitHub user name is `github_login` in `.chezmoidata/operators.yml`, or the handle when that is not set. Spell it as GitHub does, because the keyring compares it exactly: `Iradesa`, not `iradesa`.

## Sign in to GitHub

In a terminal in any workspace with your operator policy:

```sh
gh auth login
```

Take the kind of login that `gh` offers by default. One made with `--no-expiring` stays in its workspace.

Where two operators share a workspace, `gh auth switch --user <name>` chooses whose account a terminal uses. In a T3 thread, `gh --as-user` uses the account of the operator the thread works for, whichever is active, and stops when that operator is not signed in.

`gh auth logout` signs out in every workspace. See [Share a GitHub login](https://wyrd.foo/docs/vault-keyring/share-a-github-login) for how to check that, and [Keep Docker logins](https://wyrd.foo/docs/vault-keyring/keep-docker-logins) to use the keyring with Docker, which needs a setting of its own.
