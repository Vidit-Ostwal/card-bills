# Install (for now, by hand)

Needs an Apple Silicon Mac, [uv](https://docs.astral.sh/uv/) and llama.cpp (`brew install llama.cpp`).
A one-command installer is planned.

```sh
# in the project folder
uv tool install --python 3.13 .
mkdir -p ~/Library/Application\ Support/card-bills/models
cp -c models/Qwen3.5-4B-Q4_K_M.gguf ~/Library/Application\ Support/card-bills/models/

card-bills gmail-check    # see gmail-setup.md if this fails
card-bills auto on        # check every 15 minutes, and notify about new bills
card-bills open           # see your bills
```

- After changing the code, run `uv tool install --python 3.13 --reinstall .` to update the installed copy.
- `card-bills auto off` stops the automatic checks.
- The app must be installed outside Desktop, Documents and Downloads, because macOS stops background
  jobs from reading those folders.
