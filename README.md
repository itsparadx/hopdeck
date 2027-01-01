# Hopdeck

[![CI](https://github.com/itsparadx/hopdeck/actions/workflows/ci.yml/badge.svg)](https://github.com/itsparadx/hopdeck/actions/workflows/ci.yml)

All your SSH servers on one deck. See how they are doing, connect with one word, and run a command on many of them at once.

![The Hopdeck dashboard: six servers with load, memory, disk and uptime, and the output of one command from two of them](https://raw.githubusercontent.com/itsparadx/hopdeck/main/docs/dashboard.svg)

- **Live dashboard** with load, memory, disk and uptime. Nothing to install on your servers.
- **One-word connect:** `hop web`
- **Many servers at once:** `hop run @prod uptime`
- **Uses your own `ssh`,** so your SSH config, keys, agent and jump hosts already work
- **Passwords stay in your system keychain,** never in a file or a command line
- Linux, macOS and Windows

Hopdeck used to be called Nexa. [Bring your servers over](#coming-from-nexa).

## Install

You need Python 3.10 or newer, the OpenSSH client and [pipx](https://pipx.pypa.io/stable/installation/).

```bash
pipx install git+https://github.com/itsparadx/hopdeck
```

## Start

Add a server, then connect to it:

```bash
hop add web deploy@203.0.113.10
hop web
```

Or bring in every host from your SSH config:

```bash
hop import
```

Then run `hop` on its own to open the dashboard.

| Key | What it does |
| :-- | :-- |
| <kbd>Enter</kbd> | Connect to the highlighted server |
| <kbd>Space</kbd> | Mark servers, to run a command on several |
| <kbd>x</kbd> | Run a command |
| <kbd>/</kbd> | Filter by name, address or @tag |
| <kbd>r</kbd> | Refresh now (it also refreshes every 30 seconds) |
| <kbd>Esc</kbd> | Close the output, or clear marks and the filter |
| <kbd>q</kbd> | Quit |

## Commands

| Command | What it does |
| :-- | :-- |
| `hop` | Open the dashboard |
| `hop web` | Connect to `web` |
| `hop add web deploy@203.0.113.10 -p 2222 -t prod` | Add a server with a port and a tag |
| `hop edit web --name www` | Change a server |
| `hop rm web` | Remove a server and its saved password |
| `hop ls` | List your servers |
| `hop status` | Show load, memory, disk and uptime |
| `hop run @prod -- df -h` | Run a command on every server tagged `prod` |
| `hop cp backup.sql db:/tmp/` | Copy a file to a server |
| `hop cp web:/var/log/app.log .` | Copy a file from a server |
| `hop trust all` | Check the keys of new servers |
| `hop password web` | Save a password in the keychain |

Choose servers by name (`web,db`), by tag (`@prod`) or with `all`. Every command has `--help`.

### In scripts

`ls`, `status` and `run` accept `--json`. The exit code is 0 only if every server succeeded. For a single server, `hop run` passes on the exit code of your command.

```bash
hop status --json | jq -r '.[] | select(.disk > 0.9) | .host'
```

## Signing in

SSH keys work with no setup. To use a certain key, add `--key ~/.ssh/id_ed25519`.

If a server only accepts a password, add `--password`. Hopdeck keeps it in Windows Credential Manager, macOS Keychain or your Linux desktop's keyring, and gives it to `ssh` only when that server asks for it.

If your key has a passphrase, load it with `ssh-add` first. The dashboard cannot ask you for it.

## Security

- The first time you connect, you check the server's fingerprint. A server you have not accepted never receives a password.
- If a server's key changes, Hopdeck refuses to connect and tells you.
- A saved password is never offered to a jump host in front of the server. Jump hosts need a key.
- Your list of servers holds no passwords. It is in `hosts.json`, in your user config folder.

## Coming from Nexa

Run this in your old Nexa folder. It brings your servers and saved passwords over, and changes nothing in Nexa.

```bash
hop import systems.json
```

The first time you use each server, check its key with `hop trust all`. Nexa accepted any key without asking.

## Settings

| Variable | What it changes |
| :-- | :-- |
| `HOPDECK_HOME` | Folder for `hosts.json` |
| `HOPDECK_SSH_CONFIG` | SSH config file to use instead of the usual one |

## Development

```bash
git clone https://github.com/itsparadx/hopdeck
cd hopdeck
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e . --group dev
pytest -n auto
```

The tests run the real `ssh` and `scp` against a small SSH server on your computer. They never touch your own servers, SSH config or keychain.

## License

[MIT](LICENSE)
