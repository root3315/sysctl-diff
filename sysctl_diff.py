#!/usr/bin/env python3
"""Compare current sysctl settings against defaults to find real changes."""

import subprocess
import sys
import os
import argparse
from pathlib import Path


DEFAULT_CONF_DIR = "/etc/sysctl.d"
COMMON_CONF_FILES = [
    "/etc/sysctl.conf",
    "/usr/lib/sysctl.d/50-default.conf",
    "/run/sysctl.d/*.conf",
]


def get_current_sysctl_values():
    """Get all current sysctl values from the running kernel."""
    result = subprocess.run(
        ["sysctl", "-a"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        print(f"Error running sysctl -a: {result.stderr}", file=sys.stderr)
        sys.exit(1)

    values = {}
    for line in result.stdout.strip().splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        values[key] = value
    return values


def parse_sysctl_conf_file(filepath):
    """Parse a sysctl.conf-style file and return key-value pairs."""
    values = {}
    path = Path(filepath)

    if not path.exists():
        return values

    try:
        content = path.read_text()
    except PermissionError:
        print(f"Warning: cannot read {filepath}, skipping", file=sys.stderr)
        return values

    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        values[key] = value
    return values


def get_default_values():
    """
    Build a dict of default values from distribution-provided config files.
    These represent the baseline before any admin customization.
    """
    defaults = {}

    distro_defaults = [
        "/usr/lib/sysctl.d/50-default.conf",
        "/usr/lib/sysctl.d/00-system.conf",
        "/lib/sysctl.d/50-default.conf",
        "/lib/sysctl.d/00-system.conf",
    ]

    for conf_path in distro_defaults:
        if os.path.exists(conf_path):
            parsed = parse_sysctl_conf_file(conf_path)
            defaults.update(parsed)

    return defaults


def get_admin_overrides():
    """
    Collect admin-settled values from /etc/sysctl.d/ and /etc/sysctl.conf.
    These are the intentional changes made by the system administrator.
    """
    admin_values = {}

    if os.path.exists("/etc/sysctl.conf"):
        admin_values.update(parse_sysctl_conf_file("/etc/sysctl.conf"))

    if os.path.isdir(DEFAULT_CONF_DIR):
        for entry in sorted(Path(DEFAULT_CONF_DIR).glob("*.conf")):
            parsed = parse_sysctl_conf_file(str(entry))
            admin_values.update(parsed)

    return admin_values


def compute_diff(current_values, default_values, admin_values):
    """
    Compute three-way diff: current vs defaults vs admin overrides.
    Returns categorized changes.
    """
    changed_from_default = {}
    admin_set = {}
    runtime_only = {}

    all_keys = set(current_values.keys()) | set(default_values.keys())

    for key in sorted(all_keys):
        current = current_values.get(key)
        default = default_values.get(key)
        admin = admin_values.get(key)

        if admin is not None and current is not None and current != default:
            admin_set[key] = {
                "default": default,
                "admin": admin,
                "current": current,
                "matches_admin": current == admin,
            }
        elif current is not None and default is not None and current != default:
            changed_from_default[key] = {
                "default": default,
                "current": current,
            }
        elif current is not None and default is None:
            runtime_only[key] = {
                "current": current,
            }

    return changed_from_default, admin_set, runtime_only


def format_value(value):
    """Format a sysctl value for display, handling binary-ish values."""
    if value is None:
        return "<not set>"
    if len(value) > 60:
        return value[:57] + "..."
    return value


def print_report(changed_from_default, admin_set, runtime_only, show_all=False):
    """Print a human-readable report of sysctl differences."""
    divider = "=" * 72

    if admin_set:
        print(divider)
        print("ADMIN-OVERRIDE CHANGES (set in config, differ from default)")
        print(divider)
        for key in sorted(admin_set.keys()):
            info = admin_set[key]
            status = "APPLIED" if info["matches_admin"] else "OVERRIDDEN"
            print(f"\n  {key}  [{status}]")
            print(f"    default: {format_value(info['default'])}")
            print(f"    admin:   {format_value(info['admin'])}")
            print(f"    current: {format_value(info['current'])}")
        print()

    if changed_from_default:
        print(divider)
        print("RUNTIME CHANGES (differ from default, no admin config found)")
        print(divider)
        for key in sorted(changed_from_default.keys()):
            info = changed_from_default[key]
            print(f"\n  {key}")
            print(f"    default: {format_value(info['default'])}")
            print(f"    current: {format_value(info['current'])}")
        print()

    if runtime_only:
        print(divider)
        print("RUNTIME-ONLY KEYS (exist in kernel but not in defaults)")
        print(divider)
        for key in sorted(runtime_only.keys()):
            print(f"  {key} = {format_value(runtime_only[key]['current'])}")
        print()

    if not admin_set and not changed_from_default and not runtime_only:
        print("No differences found. All sysctl values match defaults.")
        return

    total = len(admin_set) + len(changed_from_default) + len(runtime_only)
    print(divider)
    print(f"Summary: {total} difference(s) found")
    print(f"  Admin overrides:  {len(admin_set)}")
    print(f"  Runtime changes:  {len(changed_from_default)}")
    print(f"  Runtime-only keys: {len(runtime_only)}")
    print(divider)


def print_json_output(changed_from_default, admin_set, runtime_only):
    """Print machine-readable JSON output."""
    import json

    output = {
        "admin_overrides": {
            k: v for k, v in sorted(admin_set.items())
        },
        "runtime_changes": {
            k: v for k, v in sorted(changed_from_default.items())
        },
        "runtime_only_keys": {
            k: v for k, v in sorted(runtime_only.items())
        },
    }
    print(json.dumps(output, indent=2))


def main():
    parser = argparse.ArgumentParser(
        description="Compare sysctl configs to find what actually changed from defaults"
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output in JSON format instead of human-readable",
    )
    parser.add_argument(
        "--conf-file",
        type=str,
        default=None,
        help="Compare against a specific sysctl.conf file instead of defaults",
    )
    parser.add_argument(
        "--key",
        type=str,
        default=None,
        help="Only show diff for this specific key",
    )
    args = parser.parse_args()

    current_values = get_current_sysctl_values()

    if args.conf_file:
        if not os.path.exists(args.conf_file):
            print(f"Error: file not found: {args.conf_file}", file=sys.stderr)
            sys.exit(1)
        default_values = parse_sysctl_conf_file(args.conf_file)
        admin_values = {}
    else:
        default_values = get_default_values()
        admin_values = get_admin_overrides()

    if args.key:
        filtered_current = {
            k: v for k, v in current_values.items() if k == args.key
        }
        filtered_defaults = {
            k: v for k, v in default_values.items() if k == args.key
        }
        filtered_admin = {
            k: v for k, v in admin_values.items() if k == args.key
        }
        if not filtered_current and not filtered_defaults:
            print(f"Key '{args.key}' not found in current or default values.")
            sys.exit(0)
        current_values = filtered_current
        default_values = filtered_defaults
        admin_values = filtered_admin

    changed_from_default, admin_set, runtime_only = compute_diff(
        current_values, default_values, admin_values
    )

    if args.json:
        print_json_output(changed_from_default, admin_set, runtime_only)
    else:
        print_report(changed_from_default, admin_set, runtime_only)


if __name__ == "__main__":
    main()
