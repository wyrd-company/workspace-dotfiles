# Conversations

`conversations` searches the conversations between people, agents and models of all workspaces, by words and by meaning, and opens the conversation behind a result.

```sh
conversations search "why did we move the seedlings to the north field?"
conversations search "frost warning script fails" --workspace garden --since 2026-06-01
conversations open 'xolotl/devcontainer/garden/codex/0123' --at 41
```

A result has the time, the harness, the workspace, the role, an excerpt and the command that opens the conversation at that message. The same text is one result, with the number of other places where it stands and the command that lists them. An opened conversation shows where text may be missing. `conversations --help` gives the exit codes, and the `--help` of each of its commands the options and filters.

A question is checked for secrets first. When this check fails, the question is sent nowhere: the command stops and says how to try again. When the question holds a secret, when the store could not check it for withdrawn secrets, or when the embedding service gives no answer, the question is not embedded: the command answers from keywords alone and says why.

## What a workspace needs

| | Where it comes from | Without it |
|---|---|---|
| Read access to the command's repository, for the GitHub App or person that applies the dotfiles | the App's installation, or the person's `gh` login | the command is not installed, the apply says so, and `workspace-tools` does not list it |
| The SSH identity `clickhouse-read` | the workspace's Wyrwood binding | the command fails and names the identity |
| `/usr/local/bin/xolotl-api-key`, which prints the workspace's own Xolotl key | workspace-ansible, for a workspace with an `xolotl_key` | keywords alone, and the answer says that the key could not be read |
| The model `vercel/google/gemini-embedding-2` for that key | the key's policy in Xolotl | keywords alone, and the answer gives the status of the service |

To check a workspace, search for something. An answer without a `Note:` line used both words and meaning.

## Updating it

The command is the `uv_project` named `conversations` in the [tool manifest](tools.md#python-projects-in-a-repository). To update it, set `commit` to a commit on the default branch of its repository. The check for secrets comes with the command, so raise the commit whenever that repository changes the check.
