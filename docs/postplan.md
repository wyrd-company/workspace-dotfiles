# Postplan

[Postplan](https://postplan.dev) uploads static HTML. The CLI is installed from `dot_npm-packages`. See
[npm-packages.md](npm-packages.md).

## API key

chezmoi writes `~/.postplan/credentials.json` from `private_dot_postplan/private_credentials.json.tmpl`. The file is
mode 0600, in a mode 0700 `~/.postplan`. It has one field, `apiKey`, read from OpenBao when chezmoi applies:

| Path | Field |
| ---- | ----- |
| `kv/workspace/postplan` | `api_key` |

The path is namespace-relative, as in [vault.md](vault.md). The key is not in this repository. Postplan reads
`apiKey` from that file. When `POSTPLAN_API_KEY` is set, Postplan uses the variable and does not read the file.

chezmoi manages only `credentials.json`. Draft bindings under `~/.postplan/drafts/` stay as Postplan wrote them.
`postplan auth login` and `postplan auth set` rewrite `credentials.json`; the next `chezmoi apply` writes the vault
value again.

A denied read, or a missing or empty `api_key`, stops `chezmoi apply` before it writes the file. A denied read of
this path stops the whole apply, including files that do not use the key. Every workspace binding needs this grant
before the template reaches it:

```hcl
path "kv/data/workspace/postplan" {
  capabilities = ["read"]
}
```

KV v2 ACL paths include `data/`. The `bao kv` path and the chezmoi path do not.

Store or rotate the key on the OpenBao server, in the `wyrwood` namespace:

```bash
# Prompts without echo, so the key stays out of shell history; printf adds no newline (api_key=- keeps one)
read -rsp 'Postplan API key: ' key; echo
printf %s "$key" | bao kv put -namespace=wyrwood kv/workspace/postplan api_key=-
unset key
```

## Checking

```bash
postplan whoami
```

`whoami` prints the account and the key's name. It does not print the key. Before the grant above is on the
binding, `chezmoi apply` fails with a permission error for `kv/workspace/postplan`.

Tests: `python3 -m unittest tests.test_postplan`.
