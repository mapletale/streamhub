# Installing, updating and removing

A Python program is not a single `.exe`. It is a folder of code plus the libraries it needs, so
"installing" means putting those libraries somewhere and creating a command that uses them. The
question is only *where* they go.

Modern Linux distributions no longer let you install libraries into the system Python
(`pip install` fails with `externally-managed-environment` on Debian 12+, Ubuntu 23.04+ and
Fedora). That is deliberate: a broken system Python breaks the distribution itself. The answer
is to give every application its own private environment, and **pipx** does exactly that
without you having to think about it.

## Recommended: pipx

```bash
sudo apt install pipx            # Debian/Ubuntu; Fedora: sudo dnf install pipx
pipx ensurepath                  # puts ~/.local/bin on your PATH (log out and back in once)

pipx install streamhub-tv        # from PyPI
# or straight from a clone:
git clone https://github.com/mapletale/streamhub && cd streamhub && pipx install .
# or straight from GitHub, without cloning:
pipx install "git+https://github.com/mapletale/streamhub"
```

What that actually did: created a virtualenv in `~/.local/share/pipx/venvs/streamhub-tv`,
installed StreamHub and Textual into it, and dropped a `streamhub` launcher into
`~/.local/bin`. Nothing was written outside your home directory, no `sudo` was involved after
installing pipx itself, and no other program can be affected by it.

The two external tools stay separate, because they are not Python libraries of this project:

```bash
sudo apt install ffmpeg nodejs   # required / strongly recommended
pipx install yt-dlp              # distribution packages of yt-dlp are usually too old
```

## Updating

```bash
pipx upgrade streamhub-tv                  # installed from PyPI
cd streamhub && git pull && pipx install --force .   # installed from a clone
pipx upgrade-all                           # everything pipx manages, including yt-dlp
```

`--force` means "reinstall even though the version number did not change", which is what you
want after pulling new commits.

## Removing

```bash
pipx uninstall streamhub-tv
```

That deletes the private environment and the launcher. Your settings and recordings are not
touched — remove them yourself if you want a clean slate:

```bash
rm -rf ~/.config/streamhub          # settings, favourites, saved streams
rm -rf ~/.local/state/streamhub     # log file
rm -rf ~/.local/share/streamhub     # the virtualenv StreamHub may have made for itself
rm -rf ~/Videos/streamhub           # recordings, if you made any
```

`streamhub --paths` prints all of these, so you never have to guess.

## The three ways, and when to use which

| Method | Command | Use it when |
|--------|---------|-------------|
| **pipx** | `pipx install streamhub-tv` | You just want to run the program. |
| **venv + pip** | `python3 -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"` | You are changing the code: `-e` means edits take effect immediately. |
| **no install** | `python3 -m streamhub` inside the clone | Trying it out. If Textual is missing, StreamHub offers to put it in its own virtualenv and restarts itself. |

Avoid `sudo pip install` entirely. It writes into the system Python, upgrades libraries your
distribution depends on, and cannot be undone cleanly.

## Running it automatically

```bash
cp packaging/streamhub.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now streamhub    # headless: server only, no interface
journalctl --user -u streamhub -f
```

Set `autostart_restored` to `true` first if you want your saved streams to start by themselves.
On a machine where nobody logs in graphically, run `loginctl enable-linger $USER` so the service
starts at boot.

## Where everything lives

| Path | What it is | Survives uninstall |
|------|-----------|--------------------|
| `~/.local/bin/streamhub` | the launcher | no |
| `~/.local/share/pipx/venvs/streamhub-tv/` | the program and Textual | no |
| `~/.config/streamhub/` | settings, favourites, saved streams | yes |
| `~/.local/state/streamhub/streamhub.log` | rotating journal | yes |
| `~/.local/share/streamhub/venv/` | StreamHub's own copy of yt-dlp/Textual, if it made one | yes |
| `~/Videos/streamhub/` | recordings (`record_dir`) | yes |

## Moving to another machine

Copy `~/.config/streamhub/` across: settings, favourites and the queues come with it. Install
the program on the new machine with pipx as above.

## Upgrading from the single-file script

The old `streamhub.py` read and wrote the same files in `~/.config/streamhub/`, so after
installing the package your settings, favourites and queues are already there. New settings are
appended to `config.json` automatically. Two things change:

* the command is `streamhub` (or `python3 -m streamhub`) instead of `python3 streamhub-v6.py`;
* the interface is English by default — set `language` to `ru` in the settings (key **o**), or
  start it once with `--lang ru`.

Keep the old script around until you are happy; nothing stops them from using the same files,
as long as you do not run both at the same time (they would fight over the port).
