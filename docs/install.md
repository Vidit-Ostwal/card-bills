# Install

Needs a Mac with an Apple chip, macOS 14 or later, 8 GB of memory and 4 GB of free disk space.

```sh
curl -LsSf https://raw.githubusercontent.com/Vidit-Ostwal/card-bills/main/install.sh | sh
```

This works once the GitHub project is public. From a copy of the project folder, run `./install.sh`.

It installs into your home folder only, without a password, then opens the setup page in your browser.
The page checks your Mac, downloads the model, connects Gmail ([details](gmail-setup.md)) and finds
your bills. Afterwards, open **Card Bills** from the Applications folder in your home folder.

## Useful commands

| Command | What it does |
|---|---|
| `card-bills open` | Open your bills |
| `card-bills open --sample` | Try it with made-up bills |
| `card-bills sync` | Check for new bills now |
| `card-bills auto off` | Stop the automatic checks |
| `card-bills doctor` | Find problems. It prints nothing private, so you can share the result |
| `card-bills update` | Install the newest version |
| `card-bills uninstall` | Remove the app and its data. Add `--keep-data` to keep your bills |

After changing the code in a project folder, run `./install.sh` again.
