{{- /* The "Your `gh` identity" instruction for one harness: (dict "harness" "<name>" "data" .). The login is the
       harness's entry in the GitHub App map workspace-ansible renders for this organisation (docs/vault.md). A
       harness without one is told so; it is never given another organisation's App. */ -}}
{{- $paths := .data.gh_app_token -}}
{{- $org := "" -}}
{{- if stat $paths.workspace_config -}}
{{-   $org = get (include $paths.workspace_config | fromYaml) "org" | default "" -}}
{{- end -}}
{{- /* The file the extension reads: the map, or, until workspace-ansible has rendered it, the config already in the
       home directory, which .chezmoiignore leaves alone until then. */ -}}
{{- $config := "" -}}
{{- $home := joinPath .data.chezmoi.destDir ".config" "gh-vault-agent-app-token" "config.yml" -}}
{{- if stat $paths.config -}}
{{-   $config = $paths.config -}}
{{- else if stat $home -}}
{{-   $config = $home -}}
{{- end -}}
{{- if not $config -}}
- You have no `gh` identity yet: `{{ $paths.config }}`, which workspace-ansible renders from its GitHub App map, is missing, so the `gh` shim cannot mint a token. Report it; do not log in another way.
{{- else -}}
{{-   $login := get ((include $config | fromYaml).harnesses | default dict) .harness | default "" -}}
{{-   if $login -}}
- Your `gh` identity is `{{ $login }}`: the `gh` shim mints a GitHub App installation token for it on every call. If `gh` fails to authenticate, report it; do not log in another way.
{{-   else -}}
- You have no `gh` identity: the GitHub App map has no App for the `{{ .harness }}` harness in the `{{ $org }}` organisation, so `gh` stops with an error instead of acting as another App. Report it; do not log in another way.
{{-   end -}}
{{- end -}}
