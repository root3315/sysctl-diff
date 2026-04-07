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


def build_nested_dict(flat_dict):
    """
    Convert a flat dict with dotted keys into a nested dict structure.
    E.g. {'net.ipv4.ip_forward': '1'} -> {'net': {'ipv4': {'ip_forward': '1'}}}
    E.g. {'net.ipv4.ip_forward': {'default': '0', 'current': '1'}} ->
         {'net': {'ipv4': {'ip_forward': {'default': '0', 'current': '1'}}}}
    """
    result = {}
    for key, value in flat_dict.items():
        parts = key.split(".")
        current = result
        for part in parts[:-1]:
            if part not in current:
                current[part] = {}
            elif not isinstance(current[part], dict):
                current[part] = {"_value": current[part]}
            current = current[part]
        last = parts[-1]
        if isinstance(value, dict):
            current[last] = value
        elif last in current and isinstance(current[last], dict):
            current[last]["_value"] = value
        else:
            current[last] = value
    return result


def flatten_nested_dict(nested, prefix=""):
    """
    Convert a nested dict back to flat dict with dotted keys.
    Only leaf values (non-dict or dicts without nested structure) are included.
    E.g. {'net': {'ipv4': {'ip_forward': '1'}}} -> {'net.ipv4.ip_forward': '1'}
    """
    result = {}
    for key, value in nested.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            # Check if this dict represents a leaf (has non-dict values or _value)
            if "_value" in value:
                result[full_key] = value["_value"]
            elif any(not isinstance(v, dict) for v in value.values()):
                # This is a leaf info dict (e.g. {default: '0', current: '1'})
                result[full_key] = value
            else:
                # Recurse into nested structure
                flattened = flatten_nested_dict(value, full_key)
                result.update(flattened)
        else:
            result[full_key] = value
    return result


def get_nested_keys(nested, prefix=""):
    """Get all keys from a nested dict, including intermediate namespace keys."""
    keys = set()
    for key, value in nested.items():
        full_key = f"{prefix}.{key}" if prefix else key
        keys.add(full_key)
        if isinstance(value, dict):
            keys.update(get_nested_keys(value, full_key))
    return keys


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


def compute_nested_diff(current_values, default_values, admin_values):
    """
    Compute three-way diff with nested key support.
    Returns categorized changes as nested dict structures.
    """
    changed_from_default, admin_set, runtime_only = compute_diff(
        current_values, default_values, admin_values
    )

    nested_admin = build_nested_dict(admin_set)
    nested_changed = build_nested_dict(changed_from_default)
    nested_runtime = build_nested_dict(runtime_only)

    return nested_changed, nested_admin, nested_runtime


def format_value(value):
    """Format a sysctl value for display, handling binary-ish values."""
    if value is None:
        return "<not set>"
    if len(value) > 60:
        return value[:57] + "..."
    return value


def print_nested_tree(nested, indent=0):
    """Print a nested dict as a tree structure."""
    lines = []
    for key in sorted(nested.keys()):
        value = nested[key]
        if isinstance(value, dict):
            if "_value" in value:
                lines.append(f"{'  ' * indent}{key} = {value['_value']}")
            elif any(not isinstance(v, dict) for v in value.values()):
                # This is a leaf info dict — print key = current value
                if "current" in value:
                    lines.append(f"{'  ' * indent}{key} = {value['current']}")
                elif "_value" in value:
                    lines.append(f"{'  ' * indent}{key} = {value['_value']}")
                else:
                    lines.append(f"{'  ' * indent}{key}")
            else:
                lines.append(f"{'  ' * indent}{key}")
                lines.extend(print_nested_tree(value, indent + 1))
        else:
            lines.append(f"{'  ' * indent}{key} = {value}")
    return lines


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


def print_nested_report(nested_changed, nested_admin, nested_runtime):
    """Print a human-readable report with nested key hierarchy."""
    divider = "=" * 72

    if nested_admin:
        print(divider)
        print("ADMIN-OVERRIDE CHANGES (set in config, differ from default)")
        print(divider)
        for line in print_nested_tree(nested_admin):
            print(f"  {line}")
        print()

    if nested_changed:
        print(divider)
        print("RUNTIME CHANGES (differ from default, no admin config found)")
        print(divider)
        for line in print_nested_tree(nested_changed):
            print(f"  {line}")
        print()

    if nested_runtime:
        print(divider)
        print("RUNTIME-ONLY KEYS (exist in kernel but not in defaults)")
        print(divider)
        for line in print_nested_tree(nested_runtime):
            print(f"  {line}")
        print()

    if not nested_admin and not nested_changed and not nested_runtime:
        print("No differences found. All sysctl values match defaults.")
        return

    flat_admin = flatten_nested_dict(nested_admin)
    flat_changed = flatten_nested_dict(nested_changed)
    flat_runtime = flatten_nested_dict(nested_runtime)
    total = len(flat_admin) + len(flat_changed) + len(flat_runtime)
    print(divider)
    print(f"Summary: {total} difference(s) found")
    print(f"  Admin overrides:  {len(flat_admin)}")
    print(f"  Runtime changes:  {len(flat_changed)}")
    print(f"  Runtime-only keys: {len(flat_runtime)}")
    print(divider)


def print_json_output(changed_from_default, admin_set, runtime_only,
                      nested_changed=None, nested_admin=None, nested_runtime=None):
    """Print machine-readable JSON output."""
    import json

    if nested_changed is not None:
        output = {
            "admin_overrides": nested_admin,
            "runtime_changes": nested_changed,
            "runtime_only_keys": nested_runtime,
        }
    else:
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
        "--nested",
        action="store_true",
        help="Show output with nested key hierarchy (tree view)",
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
        if args.nested:
            nested_changed, nested_admin, nested_runtime = compute_nested_diff(
                current_values, default_values, admin_values
            )
            print_json_output(
                changed_from_default, admin_set, runtime_only,
                nested_changed, nested_admin, nested_runtime
            )
        else:
            print_json_output(changed_from_default, admin_set, runtime_only)
    else:
        if args.nested:
            nested_changed, nested_admin, nested_runtime = compute_nested_diff(
                current_values, default_values, admin_values
            )
            print_nested_report(nested_changed, nested_admin, nested_runtime)
        else:
            print_report(changed_from_default, admin_set, runtime_only)


if __name__ == "__main__":
    main()
