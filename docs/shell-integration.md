# Adding shell integration

Add a file to `dot_config/shell/rc.d/`, named `<tool>.sh`. `~/.config/shell/rc.sh` sources every `rc.d/*.sh` into
interactive bash and zsh, so the file must work in both: functions, aliases, completions and variables for
interactive use. Anything scripts and agents need belongs on `PATH` instead, in `dot_local/bin/`, because
non-interactive shells read no rc file.
