# OpenPower

OpenPower is a single-player grand strategy game. This repository contains
the original game in `modules/base`, its world data and assets, and the
`energy_crisis` example module. The engine and desktop client live in
[OpenPower-Core](https://github.com/Tymofii-Lytvynenko/OpenPower-Core).

## Run the original game on Windows

Install Git and [uv](https://docs.astral.sh/uv/). From a directory where
you want to keep the two projects, run the following in PowerShell.

```powershell
git clone https://github.com/Tymofii-Lytvynenko/OpenPower.git
git clone https://github.com/Tymofii-Lytvynenko/OpenPower-Core.git
Set-Location OpenPower-Core
uv sync --locked --python 3.14 --no-dev
```

In the engine folder, set `mods.json` to the following configuration.
Save a copy of an existing custom configuration before changing it.

```json
{
  "module_dirs": ["../OpenPower/modules"],
  "active_mods": ["base"]
}
```

Launch the game from the engine folder.

```powershell
& .\.venv\Scripts\python.exe .\main.py
```

Keep the two directories next to each other. The engine resolves the module
path relative to its own directory. If you downloaded the sources as ZIPs,
rename the extracted directories to `OpenPower` and `OpenPower-Core`.

## Development checks

The Base and Core repositories evolve independently. The
[Base compatibility workflow](.github/workflows/base-tests.yml) checks out an
explicit Core revision alongside Base and installs Core's locked development
environment. When adopting a new Core revision, update
`OPENPOWER_CORE_REVISION` in that workflow in the same Base pull request as
any corresponding compatibility changes. The workflow validates the Energy
Crisis scenario and the Base test suite without requiring an installation of
SuperPower 2 or the game's music assets.

To run the same tests locally, keep the repositories in sibling directories
as above, check out the workflow's Core revision, and enable development dependencies:

```powershell
Set-Location OpenPower-Core
uv sync --locked --python 3.14 --no-dev --extra dev
Set-Location ../OpenPower
& ..\OpenPower-Core\.venv\Scripts\python.exe -m pytest -q
```

On Linux, run the final command using
`xvfb-run -a ../OpenPower-Core/.venv/bin/python -m pytest -q` so native UI
tests have a virtual display.

## Project layout

- [Game manifest](modules/base/mod.toml) declares the original game module.
- [Historical data notes](modules/base/data/sources/2001/README.md) describe
  the observations and supporting data.
- [Energy Crisis](modules/energy_crisis/README.md) is an example module.
- [OpenPower-SP2](https://github.com/Tymofii-Lytvynenko/OpenPower-SP2) is
  a separate module with its own installation requirements.

## License and credits

The original project license is preserved in [LICENSE.md](LICENSE.md).
See [font notices](modules/base/assets/fonts/OFL.txt) and the historical
data notes for third-party materials.
