# sysctl-diff

Compare sysctl configs to find what actually changed from defaults.

## Why

You tweak `sysctl.conf`, reboot, and wonder: did my settings actually stick? Or maybe you inherited a box and want to know what's different from stock without reading every conf file by hand. This tool does that.

## What it does

- Reads current kernel sysctl values via `sysctl -a`
- Pulls default values from distro-provided configs (`/usr/lib/sysctl.d/`)
- Reads admin overrides from `/etc/sysctl.d/` and `/etc/sysctl.conf`
- Categorizes differences into three buckets:
  - **Admin overrides** — you set it in a config file and it's active
  - **Runtime changes** — differs from default but no config file entry (maybe set by a service at boot)
  - **Runtime-only keys** — exist in the kernel but have no default config entry

## Usage

```bash
# Basic usage — show all differences
sudo python3 sysctl_diff.py

# Tree view — grouped by namespace hierarchy
sudo python3 sysctl_diff.py --nested

# JSON output for scripting
sudo python3 sysctl_diff.py --json

# Nested JSON output
sudo python3 sysctl_diff.py --json --nested

# Check a specific key
sudo python3 sysctl_diff.py --key net.ipv4.ip_forward

# Compare against a specific conf file
sudo python3 sysctl_diff.py --conf-file /path/to/some.conf
```

Needs root because `sysctl -a` reads some keys that are restricted.

## Files

- `sysctl_diff.py` — main script
- `requirements.txt` — empty, stdlib only
- `README.md` — this file

## Dependencies

None. Uses Python 3.6+ stdlib (`subprocess`, `argparse`, `json`, `pathlib`).

## Notes

- Default values come from distro config files under `/usr/lib/sysctl.d/`. If your distro puts them somewhere else, you might get fewer baseline values. The script checks the common locations.
- Runtime-only keys aren't necessarily wrong — some kernel params don't have default config entries.
- The `[APPLIED]` / `[OVERRIDDEN]` status on admin overrides tells you if the running value actually matches what's in your config. If it says `[OVERRIDDEN]`, something else changed it after sysctl.d was applied.
