# Install

Needs a Mac with an Apple chip, macOS 14 or later, 8 GB of memory and 4 GB of free disk space.

From the project folder:

```sh
./install.sh
```

It installs into your home folder only, without a password, then opens the setup page in your browser.
The page checks your Mac, downloads the model, connects Gmail ([details](gmail-setup.md)) and finds
your bills. Afterwards, open **Card Bills** from the Applications folder in your home folder.

Once the project is published, the same script will run with one `curl` command.

## Useful commands

| Command | What it does |
|---|---|
| `card-bills open` | Open your bills |
| `card-bills open --sample` | Try it with made-up bills |
| `card-bills sync` | Check for new bills now |
| `card-bills auto off` | Stop the automatic checks |

To update the installed copy after changing the code, run `./install.sh` again.
