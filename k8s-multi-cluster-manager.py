#!/usr/bin/env python3
"""
☸  Kubernetes Multi-Cluster Management Tool
─────────────────────────────────────────────────────────────────────────
A terminal-based CLI to manage multiple Kubernetes clusters without
memorizing kubectl flags — switch contexts, browse resources, compare
environments, and run diagnostics from one menu-driven tool.

SETUP:
  1. Install Python 3.8+ and ensure `kubectl` is on your PATH.
  2. Edit the CLUSTERS dict below — replace each "kubeconfig" path with
     the path to YOUR kubeconfig file(s). See README.md for how to
     obtain a kubeconfig on EKS / GKE / AKS / on-prem / local setups.
  3. Run:  python k8s_manager.py

No external pip packages required — uses only the Python standard library.
─────────────────────────────────────────────────────────────────────────
"""

import subprocess
import os
import sys
import re
import io
import base64
import json
import time
from datetime import datetime

# ─────────────────────────────────────────────────────────
#  ANSI COLORS
# ─────────────────────────────────────────────────────────
class C:
    RESET   = "\033[0m"
    BOLD    = "\033[1m"
    RED     = "\033[91m"
    GREEN   = "\033[92m"
    YELLOW  = "\033[93m"
    BLUE    = "\033[94m"
    CYAN    = "\033[96m"
    WHITE   = "\033[97m"
    GRAY    = "\033[90m"
    MAGENTA = "\033[95m"

def col(text, *styles):
    return "".join(styles) + str(text) + C.RESET

# ─────────────────────────────────────────────────────────
#  CLUSTER CONFIG
#  >>> REPLACE the "kubeconfig" paths below with YOUR OWN <<<
#  >>> kubeconfig file paths. See README.md for how to get one. <<<
# ─────────────────────────────────────────────────────────
CLUSTERS = {
    "1": {"name": "Cluster 1 - Prod",      "env": "prod",     "kubeconfig": r"/path/to/your/cluster1-prod.yaml"},
    "2": {"name": "Cluster 2 - Prod DR",   "env": "prod",     "kubeconfig": r"/path/to/your/cluster2-proddr.yaml"},
    "3": {"name": "Cluster 3 - UAT",       "env": "non-prod", "kubeconfig": r"/path/to/your/cluster3-uat.yaml"},
    "4": {"name": "Cluster 4 - SIT",       "env": "non-prod", "kubeconfig": r"/path/to/your/cluster4-sit.yaml"},
    # Add or remove cluster entries as needed. "env" must be "prod" or
    # "non-prod" — clusters tagged "prod" require typing CONFIRM before
    # any destructive action (delete, restart, edit).
}

# ─────────────────────────────────────────────────────────
#  OUTPUT DIRECTORY  — saved files go in a "reports" folder
#  right next to this script, regardless of where it's run from.
# ─────────────────────────────────────────────────────────
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(SCRIPT_DIR, "reports")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ─────────────────────────────────────────────────────────
#  STATE
# ─────────────────────────────────────────────────────────
current_cluster    = None
current_kubeconfig = None
current_namespace  = None

# ─────────────────────────────────────────────────────────
#  AUDIT LOG
# ─────────────────────────────────────────────────────────
AUDIT_LOG = os.path.join(OUTPUT_DIR, ".k8s_manager_audit.log")

def audit(action):
    ts      = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cluster = current_cluster["name"] if current_cluster else "?"
    ns      = current_namespace or "?"
    try:
        with open(AUDIT_LOG, "a") as f:
            f.write(f"[{ts}] cluster={cluster} ns={ns}  {action}\n")
    except Exception:
        pass

# ─────────────────────────────────────────────────────────
#  CORE HELPERS
# ─────────────────────────────────────────────────────────
def clear():
    os.system("cls" if os.name == "nt" else "clear")

def pause(msg="\n  Press Enter to continue..."):
    input(col(msg, C.GRAY))

def header(subtitle=None):
    clear()
    print(col("═" * 90, C.BLUE))
    title = "  ☸  Kubernetes Multi-Cluster Management Tool"
    if subtitle:
        title += col(f"  ›  {subtitle}", C.GRAY)
    print(col(title, C.BOLD + C.CYAN))
    print(col("═" * 90, C.BLUE))
    if current_cluster:
        env = current_cluster.get("env", "")
        ec  = C.RED if env == "prod" else C.GREEN
        badge = col(f" {env.upper()} ", ec + C.BOLD)
        print(col("  Cluster   : ", C.GRAY) + col(current_cluster["name"], C.WHITE + C.BOLD) + f"  [{badge}]")
    if current_namespace:
        print(col("  Namespace : ", C.GRAY) + col(current_namespace, C.YELLOW + C.BOLD))
    print(col("─" * 90, C.BLUE))
    print()

def run_kubectl(args, stream=False, timeout=90):
    """Execute kubectl against the currently selected cluster; returns (success, stdout, stderr)."""
    env = {**os.environ, "KUBECONFIG": current_kubeconfig} if current_kubeconfig else os.environ
    cmd = ["kubectl"] + args
    try:
        if stream:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            buf = []
            for line in proc.stdout:
                print(line, end="")
                buf.append(line)
            proc.wait()
            return proc.returncode == 0, "".join(buf).strip(), proc.stderr.read().strip()
        else:
            r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
            return r.returncode == 0, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return False, "", "kubectl not found — is it installed and on PATH?"
    except subprocess.TimeoutExpired:
        return False, "", f"kubectl timed out after {timeout}s"
    except Exception as e:
        return False, "", str(e)

def run_kubectl_interactive(args):
    """Run kubectl in fully interactive mode (exec, edit, etc.) on current cluster."""
    env = {**os.environ, "KUBECONFIG": current_kubeconfig} if current_kubeconfig else os.environ
    subprocess.run(["kubectl"] + args, env=env)

def show(out, err, success):
    if out:
        print(f"\n{out}\n")
    if not success and err:
        print(col(f"\n  ✗  {err}\n", C.RED))

def confirm(prompt):
    val = input(col(f"  {prompt} [y/N]: ", C.YELLOW)).strip().lower()
    return val == "y"

def prod_guard(action):
    if current_cluster and current_cluster.get("env") == "prod":
        print(col(f"\n  ⚠  PRODUCTION CLUSTER — you are about to: {action}", C.RED + C.BOLD))
        v = input(col("  Type CONFIRM to proceed: ", C.RED)).strip()
        return v == "CONFIRM"
    return True

# ─────────────────────────────────────────────────────────
#  TABLE RENDERING
# ─────────────────────────────────────────────────────────
STATUS_GREEN  = ("running","active","bound","true","ready","completed","healthy")
STATUS_YELLOW = ("pending","terminating","unknown","containercreating","init:")
STATUS_RED    = ("error","crashloopbackoff","imagepullbackoff","false","evicted",
                 "oomkilled","backoff","failed","notready")

def row_color(line):
    ll = line.lower()
    if any(k in ll for k in STATUS_RED):    return C.RED
    if any(k in ll for k in STATUS_YELLOW): return C.YELLOW
    if any(k in ll for k in STATUS_GREEN):  return C.GREEN
    return C.WHITE

def print_table(header_line, data_lines):
    if header_line:
        print(col(f"  {'#':>4}  {header_line}", C.BOLD + C.WHITE))
        print(col("  " + "─" * 86, C.GRAY))
    for i, line in enumerate(data_lines, 1):
        print(col(f"  {str(i).rjust(4)}", C.GRAY) + "  " + col(line, row_color(line)))
    print()

def parse_table(out):
    lines = [l for l in out.splitlines() if l.strip()]
    if not lines:
        return "", [], []
    return lines[0], lines[1:], [l.split()[0] for l in lines[1:] if l.strip()]

# ─────────────────────────────────────────────────────────
#  SORTING HELPERS
# ─────────────────────────────────────────────────────────
def age_sort_key(line):
    parts = line.split()
    age_str = parts[-1] if parts else "0s"
    total = 0
    for num, unit in re.findall(r"(\d+)([dhms])", age_str):
        total += int(num) * {"d": 86400, "h": 3600, "m": 60, "s": 1}.get(unit, 0)
    return total

def numeric_col_key(col_idx):
    def key(line):
        parts = line.split()
        if col_idx is None or col_idx >= len(parts):
            return 0
        raw = re.sub(r"[^\d.]", "", parts[col_idx])
        try:
            return float(raw)
        except ValueError:
            return 0
    return key

def sort_menu(data_lines, names, options):
    print(col("\n  Sort by:", C.BOLD))
    for i, (label, _) in enumerate(options, 1):
        print(f"    {col(str(i), C.CYAN)}. {label}")
    print(f"    {col('Enter', C.GRAY)}  Keep current order")
    v = input(col("  Sort choice: ", C.WHITE)).strip()
    if not v:
        return data_lines, names
    try:
        fn = options[int(v) - 1][1]
        paired = sorted(zip(data_lines, names), key=lambda x: fn(x[0]))
        return [p[0] for p in paired], [p[1] for p in paired]
    except (IndexError, ValueError):
        return data_lines, names

# ─────────────────────────────────────────────────────────
#  UNIVERSAL SEARCH  ('/' prefix or direct number/name)
# ─────────────────────────────────────────────────────────
def universal_search(data_lines, names, header_line=None):
    """
    Called after a full table is shown.
    User types '/' to filter, a number to pick directly, or Enter to
    proceed to the regular name/number prompt.
    Returns (filtered_data, filtered_names, pre_selected_name_or_None).
    """
    print(col("  Type  /search  to filter  |  number to pick directly  |  Enter to pick from list",
              C.GRAY))
    val = input(col("  › ", C.CYAN)).strip()

    if val.isdigit():
        idx = int(val) - 1
        if 0 <= idx < len(names):
            return data_lines, names, names[idx]
        print(col("  Number out of range.", C.RED))
        return data_lines, names, None

    if val.startswith("/"):
        term = val[1:].strip().lower()
        if not term:
            return data_lines, names, None
        filtered_data  = [l for l in data_lines if term in l.lower()]
        filtered_names = [l.split()[0] for l in filtered_data if l.strip()]
        if not filtered_names:
            print(col(f"  No rows match '/{term}'. Showing full list.\n", C.YELLOW))
            return data_lines, names, None
        print()
        print_table(header_line, filtered_data)
        if len(filtered_names) == 1:
            print(col(f"  Auto-selected: {filtered_names[0]}", C.GREEN))
            return filtered_data, filtered_names, filtered_names[0]
        return filtered_data, filtered_names, None

    return data_lines, names, None

def pick(items, prompt="Select by # or name"):
    val = input(col(f"\n  {prompt}: ", C.WHITE)).strip()
    if not val:
        return None
    try:
        idx = int(val) - 1
        if 0 <= idx < len(items):
            return items[idx]
        print(col("  Number out of range.", C.RED))
        return None
    except ValueError:
        pass
    if val in items:
        return val
    matches = [i for i in items if val.lower() in i.lower()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        print(col(f"\n  {len(matches)} matches — narrow down:\n", C.YELLOW))
        for i, m in enumerate(matches, 1):
            print(f"  {col(str(i).rjust(4), C.GRAY)}  {col(m, C.CYAN)}")
        return pick(matches, prompt)
    print(col(f"  No match for '{val}'.", C.RED))
    return None

# ─────────────────────────────────────────────────────────
#  RESOURCE FLOW  (fetch → show all → sort → / search → pick)
# ─────────────────────────────────────────────────────────
def resource_flow(res, ns_args, sort_options=None, wide=False):
    header(res.capitalize())
    extra = ["-o", "wide"] if wide else []
    print(col(f"  Fetching {res}{'  [wide]' if wide else ''}…\n", C.GRAY))
    success, out, err = run_kubectl(["get", res] + ns_args + extra)
    if not success:
        print(col(f"  ✗  {err}", C.RED))
        pause(); return None

    hdr, data, names = parse_table(out)
    if not names:
        print(col(f"  No {res} found.", C.YELLOW))
        pause(); return None

    print(col(f"  {res.capitalize()}  ({len(names)} items)  — use /filter or number to pick\n", C.BOLD))
    print_table(hdr, data)

    if sort_options:
        data, names = sort_menu(data, names, sort_options)
        print()
        print_table(hdr, data)

    data, names, pre = universal_search(data, names, hdr)
    if pre:
        return pre
    if not names:
        return None
    if len(names) == 1:
        print(col(f"  Auto-selected: {names[0]}", C.GREEN))
        return names[0]
    return pick(names)

# ─────────────────────────────────────────────────────────
#  -O WIDE TOGGLE
# ─────────────────────────────────────────────────────────
WIDE_RESOURCES = {"pods", "nodes", "deployments", "services", "statefulsets", "daemonsets"}

def ask_wide(res):
    if res not in WIDE_RESOURCES:
        return False
    v = input(col("  Show extended info (-o wide)? [y/N]: ", C.GRAY)).strip().lower()
    return v == "y"

# ─────────────────────────────────────────────────────────
#  AUTO-REFRESH PODS
# ─────────────────────────────────────────────────────────
def auto_refresh_pods(interval=5):
    wide = ask_wide("pods")
    ns_args = ["-n", current_namespace]
    extra   = ["-o", "wide"] if wide else []
    print(col(f"\n  Auto-refreshing pods every {interval}s  —  Ctrl+C to stop\n", C.YELLOW))
    try:
        while True:
            success, out, err = run_kubectl(["get", "pods"] + ns_args + extra)
            clear()
            header("Pods — Auto Refresh")
            ts = datetime.now().strftime("%H:%M:%S")
            print(col(f"  Last updated: {ts}  (refreshing every {interval}s)  Ctrl+C to stop\n", C.GRAY))
            if success:
                hdr, data, _ = parse_table(out)
                running = sum(1 for l in data if "running" in l.lower())
                err_ct  = sum(1 for l in data if any(k in l.lower() for k in STATUS_RED))
                print(col(f"  Total: {len(data)}  ", C.WHITE) +
                      col(f"Running: {running}  ", C.GREEN) +
                      col(f"Errors: {err_ct}\n", C.RED if err_ct else C.GRAY))
                print_table(hdr, data)
            else:
                print(col(f"  ✗  {err}", C.RED))
            time.sleep(interval)
    except KeyboardInterrupt:
        print(col("\n\n  Auto-refresh stopped.", C.YELLOW))
        pause()

# ─────────────────────────────────────────────────────────
#  NAMESPACE CLI SHELL
# ─────────────────────────────────────────────────────────
def namespace_shell():
    """
    Interactive kubectl shell scoped to current cluster + namespace.
    Pre-fills the kubectl --kubeconfig <cfg> -n <ns> prefix; you type
    the rest. Supports shell pipes/redirects (| findstr, | grep, > file)
    because commands run via the OS shell. Output stays on screen and
    the prompt re-appears after each command. Type 'exit' or 'q' to leave.
    """
    clear()
    print(col("═" * 90, C.BLUE))
    print(col("  ☸  Namespace Shell", C.BOLD + C.CYAN))
    print(col("═" * 90, C.BLUE))
    if current_cluster:
        print(col("  Cluster   : ", C.GRAY) + col(current_cluster["name"], C.WHITE + C.BOLD))
    print(col("  Namespace : ", C.GRAY) + col(current_namespace, C.YELLOW + C.BOLD))
    print(col("─" * 90, C.BLUE))
    print(col("\n  Type kubectl subcommands below. The prefix is pre-filled.", C.GRAY))
    print(col("  Examples:  get po   |   get po -o wide   |   get po | findstr myapp", C.GRAY))
    print(col("  Type  'exit'  or  'q'  to return to menu.\n", C.GRAY))

    kubeconfig_short = os.path.basename(current_kubeconfig) if current_kubeconfig else "default"
    prefix_display   = col(f"  kubectl --kubeconfig {kubeconfig_short} -n {current_namespace} ", C.CYAN + C.BOLD)

    env = {**os.environ, "KUBECONFIG": current_kubeconfig} if current_kubeconfig else os.environ

    while True:
        try:
            user_input = input(prefix_display).strip()
        except (KeyboardInterrupt, EOFError):
            print(col("\n\n  Exiting shell.", C.YELLOW))
            break

        if not user_input or user_input.lower() in ("exit", "q", "quit"):
            break

        # Build as a single string so the OS shell handles pipes/redirects (| findstr, | grep, >, etc.)
        cmd_str = f'kubectl --kubeconfig "{current_kubeconfig}" -n {current_namespace} {user_input}'

        print()
        try:
            proc = subprocess.Popen(
                cmd_str,
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env=env
            )
            for line in proc.stdout:
                print(line, end="")
            proc.wait()
        except Exception as e:
            print(col(f"  Error: {e}", C.RED))

        print()

# ─────────────────────────────────────────────────────────
#  OP: PODS
# ─────────────────────────────────────────────────────────
def op_pods(name):
    while True:
        header("Pods")
        print(col(f"  Pod › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1',  C.CYAN)}. Describe")
        print(f"  {col('2',  C.CYAN)}. Logs — last N lines")
        print(f"  {col('3',  C.CYAN)}. Logs — follow (live tail)  Ctrl+C to stop")
        print(f"  {col('4',  C.CYAN)}. Logs — choose container")
        print(f"  {col('5',  C.CYAN)}. Logs — save to file")
        print(f"  {col('6',  C.CYAN)}. Previous container logs (--previous)")
        print(f"  {col('7',  C.CYAN)}. Exec into shell")
        print(f"  {col('8',  C.CYAN)}. Top (CPU/memory) — containers")
        print(f"  {col('9',  C.CYAN)}. Environment variables dump")
        print(f"  {col('10', C.CYAN)}. Delete pod")
        print(f"  {col('b',  C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["describe", "pod", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "2":
            lines = input(col("  Tail lines [100]: ", C.GRAY)).strip() or "100"
            success, out, err = run_kubectl(["logs", name, "-n", current_namespace, f"--tail={lines}"])
            show(out, err, success); pause()
        elif a == "3":
            print(col("\n  Streaming logs — Ctrl+C to stop\n", C.YELLOW))
            try:
                run_kubectl(["logs", "-f", name, "-n", current_namespace], stream=True)
            except KeyboardInterrupt:
                print(col("\n\n  Stream stopped.", C.YELLOW))
            pause()
        elif a == "4":
            success, out, _ = run_kubectl([
                "get", "pod", name, "-n", current_namespace,
                "-o", "jsonpath={.spec.containers[*].name}"
            ])
            containers = out.split() if success and out else []
            if not containers:
                print(col("  No containers found.", C.RED)); pause(); continue
            print(col("\n  Containers:\n", C.BOLD))
            for i, c in enumerate(containers, 1):
                print(f"  {col(str(i).rjust(3), C.GRAY)}.  {col(c, C.CYAN)}")
            chosen = pick(containers, "Select container")
            if chosen:
                lines = input(col("  Tail lines [100]: ", C.GRAY)).strip() or "100"
                success, out, err = run_kubectl([
                    "logs", name, "-c", chosen, "-n", current_namespace, f"--tail={lines}"
                ])
                show(out, err, success)
            pause()
        elif a == "5":
            success, out, err = run_kubectl(["logs", name, "-n", current_namespace])
            if success and out:
                ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
                path = os.path.join(OUTPUT_DIR, f"logs_{name}_{ts}.txt")
                with open(path, "w") as f:
                    f.write(out)
                print(col(f"\n  ✓ Saved to: {path}", C.GREEN))
                audit(f"SAVE_LOGS pod/{name} → {path}")
            else:
                show(out, err, success)
            pause()
        elif a == "6":
            success, out, err = run_kubectl([
                "logs", name, "-n", current_namespace, "--previous", "--tail=100"
            ])
            show(out, err, success); pause()
        elif a == "7":
            shell = input(col("  Shell [/bin/sh]: ", C.GRAY)).strip() or "/bin/sh"
            print(col(f"\n  Opening shell in {name} — type 'exit' to leave\n", C.YELLOW))
            audit(f"EXEC pod/{name} shell={shell}")
            run_kubectl_interactive(["exec", "-it", name, "-n", current_namespace, "--", shell])
            pause()
        elif a == "8":
            success, out, err = run_kubectl(["top", "pod", name, "-n", current_namespace, "--containers"])
            show(out, err, success); pause()
        elif a == "9":
            print(col("\n  Fetching environment variables…\n", C.GRAY))
            success, out, err = run_kubectl(["exec", name, "-n", current_namespace, "--", "env"])
            if success and out:
                for line in sorted(out.splitlines()):
                    k, _, v = line.partition("=")
                    print(f"  {col(k, C.CYAN)}={col(v, C.WHITE)}")
                print()
            else:
                show(out, err, success)
            pause()
        elif a == "10":
            if prod_guard(f"delete pod '{name}'") and confirm(f"Delete pod {name}?"):
                audit(f"DELETE pod/{name}")
                success, out, err = run_kubectl(["delete", "pod", name, "-n", current_namespace])
                show(out or "  Pod deleted.", err, success)
                pause(); break
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: DEPLOYMENTS
# ─────────────────────────────────────────────────────────
def op_deployments(name):
    while True:
        header("Deployments")
        print(col(f"  Deployment › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. Describe")
        print(f"  {col('2', C.CYAN)}. View YAML")
        print(f"  {col('3', C.CYAN)}. Rollout history")
        print(f"  {col('4', C.CYAN)}. Restart  (rollout restart)")
        print(f"  {col('5', C.CYAN)}. Edit")
        print(f"  {col('6', C.CYAN)}. Show pods of this deployment")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["describe", "deployment", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "deployment", name, "-n", current_namespace, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            success, out, err = run_kubectl(["rollout", "history", f"deployment/{name}", "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "4":
            if prod_guard(f"restart deployment '{name}'") and confirm(f"Restart deployment {name}?"):
                audit(f"RESTART deployment/{name}")
                success, out, err = run_kubectl(["rollout", "restart", f"deployment/{name}", "-n", current_namespace])
                show(out or "  Restart triggered.", err, success)
            pause()
        elif a == "5":
            if prod_guard(f"edit deployment '{name}'") and confirm(f"Edit deployment {name}?"):
                audit(f"EDIT deployment/{name}")
                run_kubectl_interactive(["edit", "deployment", name, "-n", current_namespace])
            pause()
        elif a == "6":
            success, out, _ = run_kubectl([
                "get", "deployment", name, "-n", current_namespace,
                "-o", "jsonpath={.spec.selector.matchLabels}"
            ])
            if success and out:
                try:
                    labels   = json.loads(out.replace("'", '"'))
                    selector = ",".join(f"{k}={v}" for k, v in labels.items())
                    success2, out2, err2 = run_kubectl(["get", "pods", "-n", current_namespace, "-l", selector, "-o", "wide"])
                    show(out2, err2, success2)
                except Exception:
                    print(col("  Could not parse labels.", C.RED))
            else:
                print(col("  Could not fetch selector.", C.RED))
            pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: STATEFULSETS
# ─────────────────────────────────────────────────────────
def op_statefulsets(name):
    while True:
        header("StatefulSets")
        print(col(f"  StatefulSet › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. Describe")
        print(f"  {col('2', C.CYAN)}. View YAML")
        print(f"  {col('3', C.CYAN)}. Rollout history")
        print(f"  {col('4', C.CYAN)}. Restart")
        print(f"  {col('5', C.CYAN)}. Edit")
        print(f"  {col('6', C.CYAN)}. Show pods of this StatefulSet")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["describe", "statefulset", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "statefulset", name, "-n", current_namespace, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            success, out, err = run_kubectl(["rollout", "history", f"statefulset/{name}", "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "4":
            if prod_guard(f"restart statefulset '{name}'") and confirm(f"Restart statefulset {name}?"):
                audit(f"RESTART statefulset/{name}")
                success, out, err = run_kubectl(["rollout", "restart", f"statefulset/{name}", "-n", current_namespace])
                show(out or "  Restart triggered.", err, success)
            pause()
        elif a == "5":
            if prod_guard(f"edit statefulset '{name}'") and confirm(f"Edit statefulset {name}?"):
                audit(f"EDIT statefulset/{name}")
                run_kubectl_interactive(["edit", "statefulset", name, "-n", current_namespace])
            pause()
        elif a == "6":
            success, out, _ = run_kubectl([
                "get", "statefulset", name, "-n", current_namespace,
                "-o", "jsonpath={.spec.selector.matchLabels}"
            ])
            if success and out:
                try:
                    labels   = json.loads(out.replace("'", '"'))
                    selector = ",".join(f"{k}={v}" for k, v in labels.items())
                    success2, out2, err2 = run_kubectl(["get", "pods", "-n", current_namespace, "-l", selector, "-o", "wide"])
                    show(out2, err2, success2)
                except Exception:
                    print(col("  Could not parse labels.", C.RED))
            else:
                print(col("  Could not fetch selector.", C.RED))
            pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: DAEMONSETS
# ─────────────────────────────────────────────────────────
def op_daemonsets(name):
    while True:
        header("DaemonSets")
        print(col(f"  DaemonSet › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. Describe")
        print(f"  {col('2', C.CYAN)}. View YAML")
        print(f"  {col('3', C.CYAN)}. Restart")
        print(f"  {col('4', C.CYAN)}. Edit")
        print(f"  {col('5', C.CYAN)}. Show pods of this DaemonSet")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["describe", "daemonset", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "daemonset", name, "-n", current_namespace, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            if prod_guard(f"restart daemonset '{name}'") and confirm(f"Restart daemonset {name}?"):
                audit(f"RESTART daemonset/{name}")
                success, out, err = run_kubectl(["rollout", "restart", f"daemonset/{name}", "-n", current_namespace])
                show(out or "  Restart triggered.", err, success)
            pause()
        elif a == "4":
            if prod_guard(f"edit daemonset '{name}'") and confirm(f"Edit daemonset {name}?"):
                audit(f"EDIT daemonset/{name}")
                run_kubectl_interactive(["edit", "daemonset", name, "-n", current_namespace])
            pause()
        elif a == "5":
            success, out, _ = run_kubectl([
                "get", "daemonset", name, "-n", current_namespace,
                "-o", "jsonpath={.spec.selector.matchLabels}"
            ])
            if success and out:
                try:
                    labels   = json.loads(out.replace("'", '"'))
                    selector = ",".join(f"{k}={v}" for k, v in labels.items())
                    success2, out2, err2 = run_kubectl(["get", "pods", "-n", current_namespace, "-l", selector, "-o", "wide"])
                    show(out2, err2, success2)
                except Exception:
                    print(col("  Could not parse labels.", C.RED))
            else:
                print(col("  Could not fetch selector.", C.RED))
            pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: SECRETS
# ─────────────────────────────────────────────────────────
def op_secrets(name):
    while True:
        header("Secrets")
        print(col(f"  Secret › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. View decoded values")
        print(f"  {col('2', C.CYAN)}. View YAML  (base64)")
        print(f"  {col('3', C.CYAN)}. Describe")
        print(f"  {col('4', C.CYAN)}. Edit")
        print(f"  {col('5', C.CYAN)}. Export decoded values to file")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a in ("1", "5"):
            success, out, err = run_kubectl(["get", "secret", name, "-n", current_namespace, "-o", "json"])
            if success:
                try:
                    kv = json.loads(out).get("data", {})
                    lines_out = []
                    print(col(f"\n  ╔══  Secret: {name} — Decoded  ══╗\n", C.BOLD + C.CYAN))
                    for k, v in kv.items():
                        try:
                            decoded = base64.b64decode(v).decode("utf-8", errors="replace")
                        except Exception:
                            decoded = "[decode failed]"
                        print(f"  {col(k.ljust(40), C.CYAN)}: {col(decoded, C.WHITE)}")
                        lines_out.append(f"{k}: {decoded}")
                    print()
                    if a == "5":
                        ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
                        path = os.path.join(OUTPUT_DIR, f"secret_{name}_{ts}.txt")
                        with open(path, "w") as f:
                            f.write("\n".join(lines_out))
                        print(col(f"  ✓ Saved to: {path}", C.GREEN))
                        audit(f"EXPORT_SECRET secret/{name} → {path}")
                except json.JSONDecodeError:
                    print(col("  Could not parse secret JSON.", C.RED))
            else:
                show("", err, False)
            pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "secret", name, "-n", current_namespace, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            success, out, err = run_kubectl(["describe", "secret", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "4":
            if prod_guard(f"edit secret '{name}'") and confirm(f"Edit secret {name}?"):
                audit(f"EDIT secret/{name}")
                run_kubectl_interactive(["edit", "secret", name, "-n", current_namespace])
            pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: HPA
# ─────────────────────────────────────────────────────────
def op_hpa(name):
    while True:
        header("HPA")
        print(col(f"  HPA › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. Describe")
        print(f"  {col('2', C.CYAN)}. View YAML")
        print(f"  {col('3', C.CYAN)}. Edit")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["describe", "hpa", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "hpa", name, "-n", current_namespace, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            if prod_guard(f"edit HPA '{name}'") and confirm(f"Edit HPA {name}?"):
                audit(f"EDIT hpa/{name}")
                run_kubectl_interactive(["edit", "hpa", name, "-n", current_namespace])
            pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: NODES
# ─────────────────────────────────────────────────────────
def op_nodes(name):
    while True:
        header("Nodes")
        print(col(f"  Node › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. Describe")
        print(f"  {col('2', C.CYAN)}. View YAML")
        print(f"  {col('3', C.CYAN)}. Top  (CPU/memory)")
        print(f"  {col('4', C.CYAN)}. List pods on this node")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["describe", "node", name])
            show(out, err, success); pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "node", name, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            success, out, err = run_kubectl(["top", "node", name])
            show(out, err, success); pause()
        elif a == "4":
            success, out, err = run_kubectl([
                "get", "pods", "--all-namespaces", "-o", "wide",
                f"--field-selector=spec.nodeName={name}"
            ])
            show(out, err, success); pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: SERVICES
# ─────────────────────────────────────────────────────────
def op_services(name):
    while True:
        header("Services")
        print(col(f"  Service › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. Describe")
        print(f"  {col('2', C.CYAN)}. View YAML")
        print(f"  {col('3', C.CYAN)}. Edit")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["describe", "service", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "service", name, "-n", current_namespace, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            if prod_guard(f"edit service '{name}'") and confirm(f"Edit service {name}?"):
                audit(f"EDIT service/{name}")
                run_kubectl_interactive(["edit", "service", name, "-n", current_namespace])
            pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  OP: CONFIGMAPS
# ─────────────────────────────────────────────────────────
def op_configmaps(name):
    while True:
        header("ConfigMaps")
        print(col(f"  ConfigMap › {name}\n", C.CYAN + C.BOLD))
        print(f"  {col('1', C.CYAN)}. View data  (pretty)")
        print(f"  {col('2', C.CYAN)}. View YAML")
        print(f"  {col('3', C.CYAN)}. Describe")
        print(f"  {col('4', C.CYAN)}. Edit")
        print(f"  {col('b', C.GRAY)}. Back")
        a = input(col("\n  Action: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["get", "configmap", name, "-n", current_namespace, "-o", "json"])
            if success:
                try:
                    data = json.loads(out).get("data", {})
                    print(col(f"\n  ╔══  ConfigMap: {name}  ══╗\n", C.BOLD + C.CYAN))
                    for k, v in data.items():
                        print(col(f"  ── {k} ──", C.YELLOW))
                        print(f"  {v}\n")
                except Exception:
                    show(out, err, success)
            else:
                show("", err, False)
            pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "configmap", name, "-n", current_namespace, "-o", "yaml"])
            show(out, err, success); pause()
        elif a == "3":
            success, out, err = run_kubectl(["describe", "configmap", name, "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "4":
            if prod_guard(f"edit configmap '{name}'") and confirm(f"Edit configmap {name}?"):
                audit(f"EDIT configmap/{name}")
                run_kubectl_interactive(["edit", "configmap", name, "-n", current_namespace])
            pause()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  DEPLOYMENT → SECRET / CONFIGMAP MAPPER
# ─────────────────────────────────────────────────────────
def deployment_dependency_map():
    header("Deployment → Secret / ConfigMap Map")
    print(col("  Fetching deployments…\n", C.GRAY))

    success, out, err = run_kubectl(["get", "deployments", "-n", current_namespace, "-o", "json"])
    if not success:
        print(col(f"  ✗  {err}", C.RED)); pause(); return

    try:
        items = json.loads(out).get("items", [])
    except json.JSONDecodeError:
        print(col("  Could not parse deployment JSON.", C.RED)); pause(); return

    if not items:
        print(col("  No deployments found.", C.YELLOW)); pause(); return

    dep_map = []
    for dep in items:
        dep_name   = dep.get("metadata", {}).get("name", "unknown")
        secrets    = set()
        configmaps = set()
        containers = (
            dep.get("spec", {}).get("template", {}).get("spec", {}).get("containers", []) +
            dep.get("spec", {}).get("template", {}).get("spec", {}).get("initContainers", [])
        )
        for container in containers:
            for env_var in container.get("env", []):
                vf = env_var.get("valueFrom", {})
                if "secretKeyRef"    in vf: secrets.add(vf["secretKeyRef"]["name"])
                if "configMapKeyRef" in vf: configmaps.add(vf["configMapKeyRef"]["name"])
            for ef in container.get("envFrom", []):
                if "secretRef"    in ef: secrets.add(ef["secretRef"]["name"])
                if "configMapRef" in ef: configmaps.add(ef["configMapRef"]["name"])
        dep_map.append((dep_name, secrets, configmaps))

    def render(entries):
        for dep_name, secrets, configmaps in entries:
            print(col(f"\n  ┌── Deployment: {dep_name}", C.CYAN + C.BOLD))
            if secrets:
                for s in sorted(secrets):
                    print(col(f"  │   🔒 Secret    : {s}", C.YELLOW))
            else:
                print(col("  │   🔒 Secrets   : none", C.GRAY))
            if configmaps:
                for c in sorted(configmaps):
                    print(col(f"  │   📄 ConfigMap : {c}", C.MAGENTA))
            else:
                print(col("  │   📄 ConfigMaps: none", C.GRAY))
            print(col("  └" + "─" * 50, C.GRAY))
        print()

    render(dep_map)

    print(col("  Use /search to filter by deployment, secret, or configmap name  |  Enter to exit", C.GRAY))
    while True:
        val = input(col("  › ", C.CYAN)).strip()
        if not val:
            break
        if val.startswith("/"):
            term = val[1:].strip().lower()
            if not term:
                render(dep_map); continue
            filtered = [
                (d, s, c) for d, s, c in dep_map
                if term in d.lower()
                or any(term in x.lower() for x in s)
                or any(term in x.lower() for x in c)
            ]
            if not filtered:
                print(col(f"  No results for '/{term}'.\n", C.YELLOW))
            else:
                print(col(f"\n  {len(filtered)} result(s) matching '{term}':\n", C.GREEN))
                render(filtered)
        else:
            print(col("  Use /term to search, or Enter to exit.", C.GRAY))

    pause()

# ─────────────────────────────────────────────────────────
#  CLUSTER COMPARE  (read-only — compares two clusters)
# ─────────────────────────────────────────────────────────
def _kubectl_for(kubeconfig, args, timeout=90):
    env = {**os.environ, "KUBECONFIG": kubeconfig}
    try:
        r = subprocess.run(["kubectl"] + args, capture_output=True, text=True, env=env, timeout=timeout)
        return r.returncode == 0, r.stdout.strip(), r.stderr.strip()
    except Exception as e:
        return False, "", str(e)

def _get_json(kubeconfig, res, ns=None):
    args = ["get", res, "-o", "json"]
    if ns == "__ALL__":
        args.insert(2, "--all-namespaces")
    elif ns:
        args += ["-n", ns]
    success, out, err = _kubectl_for(kubeconfig, args)
    if not success:
        return [], err
    try:
        return json.loads(out).get("items", []), None
    except json.JSONDecodeError:
        return [], "JSON parse error"

def _get_namespaces(kubeconfig):
    success, out, _ = _kubectl_for(kubeconfig, ["get", "ns", "-o", "name"])
    if not success:
        return []
    return [l.split("/")[-1] for l in out.splitlines() if l.strip()]

def _decode_secret_data(item):
    raw = item.get("data", {}) or {}
    decoded = {}
    for k, v in raw.items():
        try:
            decoded[k] = base64.b64decode(v).decode("utf-8", errors="replace")
        except Exception:
            decoded[k] = "[decode failed]"
    return decoded

def _compare_keyvalue_resource(items_a, items_b, label_a, label_b, kind_label, decode=False):
    map_a = {i["metadata"]["name"]: i for i in items_a}
    map_b = {i["metadata"]["name"]: i for i in items_b}
    all_names = sorted(set(map_a) | set(map_b))

    blocks, compared, in_sync = [], 0, 0
    for name in all_names:
        in_a, in_b = name in map_a, name in map_b
        if in_a and not in_b:
            blocks.append(f"[{kind_label}] {name}\n  Missing in {label_b}"); continue
        if in_b and not in_a:
            blocks.append(f"[{kind_label}] {name}\n  Missing in {label_a}"); continue

        compared += 1
        item_a, item_b = map_a[name], map_b[name]
        if decode:
            data_a = _decode_secret_data(item_a)
            data_b = _decode_secret_data(item_b)
        else:
            data_a = item_a.get("data", {}) or {}
            data_b = item_b.get("data", {}) or {}

        keys_a, keys_b = set(data_a), set(data_b)
        missing_in_b = keys_a - keys_b
        missing_in_a = keys_b - keys_a
        common       = keys_a & keys_b
        differs      = {k: (data_a[k], data_b[k]) for k in common if data_a[k] != data_b[k]}

        if not missing_in_b and not missing_in_a and not differs:
            in_sync += 1; continue

        lines = [f"[{kind_label}] {name}"]
        if missing_in_b:
            lines.append(f"  Missing in {label_b}: " + ", ".join(sorted(missing_in_b)))
        if missing_in_a:
            lines.append(f"  Missing in {label_a}: " + ", ".join(sorted(missing_in_a)))
        for k, (va, vb) in sorted(differs.items()):
            lines.append(f"  Value differs: {k}")
            lines.append(f"      {label_a}: {va}")
            lines.append(f"      {label_b}: {vb}")
        blocks.append("\n".join(lines))

    return blocks, compared, in_sync

def _compare_hpa(items_a, items_b, label_a, label_b):
    map_a = {i["metadata"]["name"]: i for i in items_a}
    map_b = {i["metadata"]["name"]: i for i in items_b}
    all_names = sorted(set(map_a) | set(map_b))

    blocks, compared, in_sync = [], 0, 0
    for name in all_names:
        in_a, in_b = name in map_a, name in map_b
        if in_a and not in_b:
            blocks.append(f"[HPA] {name}\n  Missing in {label_b}"); continue
        if in_b and not in_a:
            blocks.append(f"[HPA] {name}\n  Missing in {label_a}"); continue

        compared += 1
        sa, sb = map_a[name].get("spec", {}), map_b[name].get("spec", {})
        cpu_a = sa.get("targetCPUUtilizationPercentage")
        cpu_b = sb.get("targetCPUUtilizationPercentage")
        if cpu_a is None and "metrics" in sa:
            for m in sa.get("metrics", []):
                if m.get("resource", {}).get("name") == "cpu":
                    cpu_a = m.get("resource", {}).get("target", {}).get("averageUtilization")
        if cpu_b is None and "metrics" in sb:
            for m in sb.get("metrics", []):
                if m.get("resource", {}).get("name") == "cpu":
                    cpu_b = m.get("resource", {}).get("target", {}).get("averageUtilization")

        fields = {
            "minReplicas": (sa.get("minReplicas"), sb.get("minReplicas")),
            "maxReplicas": (sa.get("maxReplicas"), sb.get("maxReplicas")),
            "targetCPU%":  (cpu_a, cpu_b),
        }
        diffs = {k: v for k, v in fields.items() if v[0] != v[1]}
        if not diffs:
            in_sync += 1; continue

        lines = [f"[HPA] {name}"]
        for k, (va, vb) in diffs.items():
            lines.append(f"  {k} differs: {label_a}={va}  {label_b}={vb}")
        blocks.append("\n".join(lines))

    return blocks, compared, in_sync

def _extract_probe(probe):
    if not probe:
        return None
    out = {
        "initialDelaySeconds": probe.get("initialDelaySeconds"),
        "periodSeconds":       probe.get("periodSeconds"),
        "timeoutSeconds":      probe.get("timeoutSeconds"),
        "failureThreshold":    probe.get("failureThreshold"),
        "successThreshold":    probe.get("successThreshold"),
    }
    if "httpGet" in probe:
        out["path"] = probe["httpGet"].get("path")
        out["port"] = probe["httpGet"].get("port")
    elif "tcpSocket" in probe:
        out["port"] = probe["tcpSocket"].get("port")
    elif "exec" in probe:
        out["command"] = probe["exec"].get("command")
    return out

def _format_probe(p):
    if p is None:
        return "(none)"
    parts = []
    if "path" in p:    parts.append(f"path={p['path']}")
    if "port" in p:    parts.append(f"port={p['port']}")
    if "command" in p: parts.append(f"cmd={p['command']}")
    parts.append(f"initialDelaySeconds={p.get('initialDelaySeconds')}")
    parts.append(f"periodSeconds={p.get('periodSeconds')}")
    parts.append(f"timeoutSeconds={p.get('timeoutSeconds')}")
    parts.append(f"failureThreshold={p.get('failureThreshold')}")
    return ", ".join(parts)

def _extract_resources(container):
    res = container.get("resources", {})
    req = res.get("requests", {})
    lim = res.get("limits", {})
    return {
        "cpu_req": req.get("cpu"), "cpu_lim": lim.get("cpu"),
        "mem_req": req.get("memory"), "mem_lim": lim.get("memory"),
    }

def _format_resources(r):
    return f"cpu={r.get('cpu_req') or '-'}/{r.get('cpu_lim') or '-'}, mem={r.get('mem_req') or '-'}/{r.get('mem_lim') or '-'}"

def _compare_deployments(items_a, items_b, label_a, label_b):
    """
    Compares deployment health/safety configuration between two clusters.
    NOTE: Replicas and container image tags are intentionally NOT compared
    — these are expected to differ across environments by design.
    """
    map_a = {i["metadata"]["name"]: i for i in items_a}
    map_b = {i["metadata"]["name"]: i for i in items_b}
    all_names = sorted(set(map_a) | set(map_b))

    blocks, compared, in_sync = [], 0, 0
    for name in all_names:
        in_a, in_b = name in map_a, name in map_b
        if in_a and not in_b:
            blocks.append(f"[Deployment] {name}\n  Missing in {label_b}"); continue
        if in_b and not in_a:
            blocks.append(f"[Deployment] {name}\n  Missing in {label_a}"); continue

        compared += 1
        spec_a = map_a[name].get("spec", {})
        spec_b = map_b[name].get("spec", {})

        diffs = []

        containers_a = spec_a.get("template", {}).get("spec", {}).get("containers", [])
        containers_b = spec_b.get("template", {}).get("spec", {}).get("containers", [])

        # Rolling update strategy
        strat_a, strat_b = spec_a.get("strategy", {}), spec_b.get("strategy", {})
        ru_a, ru_b = strat_a.get("rollingUpdate", {}), strat_b.get("rollingUpdate", {})
        type_a, type_b = strat_a.get("type"), strat_b.get("type")
        surge_a, surge_b = ru_a.get("maxSurge"), ru_b.get("maxSurge")
        unavail_a, unavail_b = ru_a.get("maxUnavailable"), ru_b.get("maxUnavailable")
        if type_a != type_b or surge_a != surge_b or unavail_a != unavail_b:
            diffs.append("  Rolling strategy differs:")
            diffs.append(f"      {label_a}: type={type_a}, maxSurge={surge_a}, maxUnavailable={unavail_a}")
            diffs.append(f"      {label_b}: type={type_b}, maxSurge={surge_b}, maxUnavailable={unavail_b}")

        # Probes + Resources per matching container
        cmap_a = {c.get("name"): c for c in containers_a}
        cmap_b = {c.get("name"): c for c in containers_b}
        common_containers = sorted(set(cmap_a) & set(cmap_b))

        for cname in common_containers:
            ca, cb = cmap_a[cname], cmap_b[cname]
            prefix = f" [{cname}]" if len(common_containers) > 1 else ""

            live_a, live_b = _extract_probe(ca.get("livenessProbe")), _extract_probe(cb.get("livenessProbe"))
            if live_a != live_b:
                diffs.append(f"  Liveness probe differs{prefix}:")
                diffs.append(f"      {label_a}: {_format_probe(live_a)}")
                diffs.append(f"      {label_b}: {_format_probe(live_b)}")

            ready_a, ready_b = _extract_probe(ca.get("readinessProbe")), _extract_probe(cb.get("readinessProbe"))
            if ready_a != ready_b:
                diffs.append(f"  Readiness probe differs{prefix}:")
                diffs.append(f"      {label_a}: {_format_probe(ready_a)}")
                diffs.append(f"      {label_b}: {_format_probe(ready_b)}")

            start_a, start_b = _extract_probe(ca.get("startupProbe")), _extract_probe(cb.get("startupProbe"))
            if start_a != start_b:
                diffs.append(f"  Startup probe differs{prefix}:")
                diffs.append(f"      {label_a}: {_format_probe(start_a)}")
                diffs.append(f"      {label_b}: {_format_probe(start_b)}")

            res_a, res_b = _extract_resources(ca), _extract_resources(cb)
            if res_a != res_b:
                diffs.append(f"  Resource limits differ{prefix}:")
                diffs.append(f"      {label_a}: {_format_resources(res_a)}")
                diffs.append(f"      {label_b}: {_format_resources(res_b)}")

        only_a_containers = sorted(set(cmap_a) - set(cmap_b))
        only_b_containers = sorted(set(cmap_b) - set(cmap_a))
        if only_a_containers:
            diffs.append(f"  Container(s) only in {label_a}: {', '.join(only_a_containers)}")
        if only_b_containers:
            diffs.append(f"  Container(s) only in {label_b}: {', '.join(only_b_containers)}")

        if not diffs:
            in_sync += 1; continue

        blocks.append(f"[Deployment] {name}\n" + "\n".join(diffs))

    return blocks, compared, in_sync

def _compare_services(items_a, items_b, label_a, label_b):
    map_a = {i["metadata"]["name"]: i for i in items_a}
    map_b = {i["metadata"]["name"]: i for i in items_b}
    all_names = sorted(set(map_a) | set(map_b))

    blocks, compared, in_sync = [], 0, 0
    for name in all_names:
        in_a, in_b = name in map_a, name in map_b
        if in_a and not in_b:
            blocks.append(f"[Service] {name}\n  Missing in {label_b}"); continue
        if in_b and not in_a:
            blocks.append(f"[Service] {name}\n  Missing in {label_a}"); continue

        compared += 1
        spec_a, spec_b = map_a[name].get("spec", {}), map_b[name].get("spec", {})
        type_a, type_b = spec_a.get("type"), spec_b.get("type")
        ports_a = sorted((p.get("port"), p.get("targetPort")) for p in spec_a.get("ports", []))
        ports_b = sorted((p.get("port"), p.get("targetPort")) for p in spec_b.get("ports", []))

        diffs = []
        if type_a != type_b:
            diffs.append(f"  Type differs: {label_a}={type_a}  {label_b}={type_b}")
        if ports_a != ports_b:
            diffs.append("  Ports differ:")
            diffs.append(f"      {label_a}: {ports_a}")
            diffs.append(f"      {label_b}: {ports_b}")

        if not diffs:
            in_sync += 1; continue

        blocks.append(f"[Service] {name}\n" + "\n".join(diffs))

    return blocks, compared, in_sync


COMPARE_FUNCS = {
    "secrets":     lambda a, b, la, lb: _compare_keyvalue_resource(a, b, la, lb, "Secret", decode=True),
    "configmaps":  lambda a, b, la, lb: _compare_keyvalue_resource(a, b, la, lb, "ConfigMap", decode=False),
    "hpa":         _compare_hpa,
    "deployments": _compare_deployments,
    "services":    _compare_services,
}
RES_LABELS = {
    "secrets": "Secrets", "configmaps": "ConfigMaps", "hpa": "HPA",
    "deployments": "Deployments", "services": "Services",
}

def _run_compare_for_namespace(kc_a, kc_b, label_a, label_b, ns, resources, out):
    """Run comparison for one namespace across chosen resource kinds. Writes output to `out` buffer."""
    for res in resources:
        items_a, err_a = _get_json(kc_a, res, ns)
        items_b, err_b = _get_json(kc_b, res, ns)
        if err_a or err_b:
            out.write(f"  [ERROR] Could not fetch {RES_LABELS[res]} in ns '{ns}': {err_a or err_b}\n")
            continue

        blocks, compared, in_sync = COMPARE_FUNCS[res](items_a, items_b, label_a, label_b)
        if blocks:
            out.write(f"\n  -- {RES_LABELS[res]}  (ns: {ns}) --\n")
            for b in blocks:
                out.write(f"\n{b}\n")
        out.write(f"\n  Summary [{RES_LABELS[res]} / {ns}]: "
                  f"{compared} compared, {in_sync} in sync, {len(blocks)} differ\n")

def cluster_compare():
    """
    Compare resources between two selected clusters.
    Fully read-only — uses 'kubectl get' only, never modifies anything.
    Scope: single namespace / all namespaces.
    Resources: secrets / hpa / deployments / services / configmaps / all.
    Output is written to a text report in OUTPUT_DIR.
    """
    header("Cluster Compare")
    print(col("  Select two clusters to compare\n", C.BOLD))
    for k, v in CLUSTERS.items():
        ec    = C.RED if v.get("env") == "prod" else C.GREEN
        badge = col(f"[{v.get('env','?').upper()}]", ec)
        print(f"  {col(k.rjust(3), C.GRAY)}.  {col(v['name'], C.WHITE)}  {badge}")

    a_key = input(col("\n  Cluster A #: ", C.WHITE)).strip()
    b_key = input(col("  Cluster B #: ", C.WHITE)).strip()
    if a_key not in CLUSTERS or b_key not in CLUSTERS or a_key == b_key:
        print(col("  Invalid cluster selection.", C.RED)); pause(); return

    cluster_a, cluster_b = CLUSTERS[a_key], CLUSTERS[b_key]
    kc_a, kc_b = cluster_a["kubeconfig"], cluster_b["kubeconfig"]
    label_a, label_b = cluster_a["name"], cluster_b["name"]

    print(col(f"\n  Comparing: {label_a}  vs  {label_b}\n", C.CYAN + C.BOLD))

    print(col("  Scope:", C.BOLD))
    print(f"    {col('1', C.CYAN)}. Single namespace")
    print(f"    {col('2', C.CYAN)}. All namespaces")
    scope = input(col("  Choice: ", C.WHITE)).strip()

    namespaces_to_check = []
    only_a, only_b = [], []

    if scope == "1":
        ns = input(col("  Namespace name: ", C.WHITE)).strip()
        if not ns:
            print(col("  Namespace required.", C.RED)); pause(); return
        namespaces_to_check = [ns]
    elif scope == "2":
        ns_a = set(_get_namespaces(kc_a))
        ns_b = set(_get_namespaces(kc_b))
        only_a = sorted(ns_a - ns_b)
        only_b = sorted(ns_b - ns_a)
        namespaces_to_check = sorted(ns_a & ns_b)
        print(col(f"\n  {len(namespaces_to_check)} common namespace(s) will be compared.", C.GRAY))
    else:
        print(col("  Invalid scope.", C.RED)); pause(); return

    print(col("\n  Compare:", C.BOLD))
    print(f"    {col('1', C.CYAN)}. Secrets")
    print(f"    {col('2', C.CYAN)}. HPA")
    print(f"    {col('3', C.CYAN)}. Deployments")
    print(f"    {col('4', C.CYAN)}. Services")
    print(f"    {col('5', C.CYAN)}. ConfigMaps")
    print(f"    {col('6', C.CYAN)}. All of the above")
    res_choice = input(col("  Choice (comma-separated for multiple): ", C.WHITE)).strip()

    res_map = {"1": "secrets", "2": "hpa", "3": "deployments", "4": "services", "5": "configmaps"}
    if res_choice == "6":
        resources = ["secrets", "hpa", "deployments", "services", "configmaps"]
    else:
        resources = [res_map[c.strip()] for c in res_choice.split(",") if c.strip() in res_map]

    if not resources:
        print(col("  No valid resource selected.", C.RED)); pause(); return

    header("Cluster Compare — Generating Report")
    print(col(f"  Comparing {label_a}  vs  {label_b} …\n", C.GRAY))

    buf = io.StringIO()
    buf.write(f"Cluster Compare: {label_a} vs {label_b}\n")
    buf.write(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    buf.write("=" * 90 + "\n")
    buf.write(f"Resources compared: {', '.join(resources)}\n")
    buf.write(f"Scope: {'single namespace' if scope == '1' else 'all common namespaces'}\n")

    if only_a:
        buf.write(f"\nNamespaces missing in {label_b}: {', '.join(only_a)}\n")
    if only_b:
        buf.write(f"Namespaces missing in {label_a}: {', '.join(only_b)}\n")

    buf.write("\n")

    if not namespaces_to_check:
        buf.write("No namespaces to compare.\n")
    for ns in namespaces_to_check:
        buf.write(f"\n=== Namespace: {ns} ===\n")
        _run_compare_for_namespace(kc_a, kc_b, label_a, label_b, ns, resources, out=buf)

    ts     = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_a = re.sub(r"\W+", "_", label_a)
    safe_b = re.sub(r"\W+", "_", label_b)
    filename = f"cluster_compare_{safe_a}_vs_{safe_b}_{ts}.txt"
    path     = os.path.join(OUTPUT_DIR, filename)

    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(buf.getvalue())
        print(col(f"  ✓ Report generated: {filename}", C.GREEN))
        print(col(f"  Path: {path}", C.GRAY))
        audit(f"CLUSTER_COMPARE {label_a} vs {label_b}  resources={resources}  scope={scope}  saved={path}")
    except Exception as e:
        print(col(f"  ✗ Could not save file: {e}", C.RED))

    pause()

# ─────────────────────────────────────────────────────────
#  NAMESPACE QUICK ACTIONS
# ─────────────────────────────────────────────────────────
def namespace_quick_actions():
    while True:
        header("Namespace Actions")
        print(col(f"  Quick actions in: {current_namespace}\n", C.BOLD))
        print(f"  {col('1',  C.CYAN)}. Top pods  (CPU / memory)")
        print(f"  {col('2',  C.CYAN)}. List Ingresses")
        print(f"  {col('3',  C.CYAN)}. Describe Ingress")
        print(f"  {col('4',  C.CYAN)}. Recent Events  (warnings highlighted)")
        print(f"  {col('5',  C.CYAN)}. Resource Quota & Limits")
        print(f"  {col('6',  C.CYAN)}. PersistentVolumeClaims")
        print(f"  {col('7',  C.CYAN)}. Network Policies")
        print(f"  {col('8',  C.CYAN)}. CronJobs")
        print(f"  {col('9',  C.CYAN)}. Jobs")
        print(f"  {col('10', C.CYAN)}. Deployment → Secret / ConfigMap map")
        print(f"  {col('b',  C.GRAY)}. Back")
        a = input(col("\n  Choice: ", C.WHITE)).strip().lower()

        if a == "b":
            break
        elif a == "1":
            success, out, err = run_kubectl(["top", "pods", "-n", current_namespace, "--sort-by=cpu"])
            show(out, err, success); pause()
        elif a == "2":
            success, out, err = run_kubectl(["get", "ingress", "-n", current_namespace, "-o", "wide"])
            show(out, err, success); pause()
        elif a == "3":
            success, out, err = run_kubectl(["get", "ingress", "-n", current_namespace])
            if not success or not out.strip():
                print(col("  No ingresses found.", C.YELLOW)); pause(); continue
            hdr, data, names = parse_table(out)
            print_table(hdr, data)
            name = pick(names, "Select ingress")
            if name:
                success, out, err = run_kubectl(["describe", "ingress", name, "-n", current_namespace])
                show(out, err, success)
            pause()
        elif a == "4":
            success, out, err = run_kubectl(["get", "events", "-n", current_namespace, "--sort-by=.lastTimestamp"])
            if success and out:
                lines    = out.splitlines()
                hdr_e    = lines[0] if lines else ""
                warn     = [l for l in lines[1:] if "warning" in l.lower()]
                normal   = [l for l in lines[1:] if "warning" not in l.lower()]
                print(col(f"\n  {hdr_e}", C.BOLD))
                if warn:
                    print(col(f"\n  ── Warnings ({len(warn)}) ──", C.RED + C.BOLD))
                    for l in warn[-20:]:
                        print(col(f"  {l}", C.RED))
                print(col(f"\n  ── Normal events (last 20) ──", C.GRAY))
                for l in normal[-20:]:
                    print(f"  {l}")
                print()
            else:
                show(out, err, success)
            pause()
        elif a == "5":
            success, out, err = run_kubectl(["describe", "resourcequota", "-n", current_namespace])
            show(out, err, success)
            success2, out2, err2 = run_kubectl(["describe", "limitrange", "-n", current_namespace])
            show(out2, err2, success2)
            pause()
        elif a == "6":
            success, out, err = run_kubectl(["get", "pvc", "-n", current_namespace, "-o", "wide"])
            show(out, err, success); pause()
        elif a == "7":
            success, out, err = run_kubectl(["get", "networkpolicies", "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "8":
            success, out, err = run_kubectl(["get", "cronjobs", "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "9":
            success, out, err = run_kubectl(["get", "jobs", "-n", current_namespace])
            show(out, err, success); pause()
        elif a == "10":
            deployment_dependency_map()
        else:
            print(col("  Invalid option.", C.RED))

# ─────────────────────────────────────────────────────────
#  RESOURCE MENU
# ─────────────────────────────────────────────────────────
RES_MAP = {
    "1": "nodes",
    "2": "pods",
    "3": "deployments",
    "4": "secrets",
    "5": "hpa",
    "6": "configmaps",
    "7": "services",
    "8": "statefulsets",
    "9": "daemonsets",
}

def resource_menu():
    global current_namespace
    while True:
        header("Resources")
        print(col(f"  Namespace: {current_namespace}\n", C.YELLOW + C.BOLD))
        print(f"  {col('1', C.CYAN)}. Nodes          {col('2', C.CYAN)}. Pods           {col('3', C.CYAN)}. Deployments")
        print(f"  {col('4', C.CYAN)}. Secrets        {col('5', C.CYAN)}. HPA            {col('6', C.CYAN)}. ConfigMaps")
        print(f"  {col('7', C.CYAN)}. Services       {col('8', C.CYAN)}. StatefulSets   {col('9', C.CYAN)}. DaemonSets")
        print()
        print(f"  {col('r',  C.YELLOW)}. Auto-refresh pods")
        print(f"  {col('q',  C.MAGENTA)}. Namespace quick actions  (top, ingress, events, dep-map…)")
        print(f"  {col('$',  C.GREEN)}. Namespace shell  (kubectl CLI)")
        print(col("\n  b. Back to namespace select   0. Main menu", C.GRAY))

        op = input(col("\n  Choice: ", C.WHITE)).strip().lower()

        if op == "0":
            return "main"
        if op == "b":
            current_namespace = None
            return "back"
        if op == "q":
            namespace_quick_actions(); continue
        if op == "r":
            auto_refresh_pods(); continue
        if op == "$":
            namespace_shell(); continue
        if op not in RES_MAP:
            print(col("  Invalid option.", C.RED))
            pause(""); continue

        res     = RES_MAP[op]
        ns_args = ["-n", current_namespace] if res != "nodes" else []
        wide    = ask_wide(res)

        sort_opts = None
        if op == "2":    # pods
            sort_opts = [
                ("Age (oldest first)",  age_sort_key),
                ("Age (newest first)",  lambda l: -age_sort_key(l)),
                ("Name A→Z",            lambda l: l.split()[0].lower()),
                ("Status",              lambda l: l.split()[2].lower() if len(l.split()) > 2 else ""),
            ]
        elif op == "3":  # deployments
            sort_opts = [
                ("Age (oldest first)",  age_sort_key),
                ("Age (newest first)",  lambda l: -age_sort_key(l)),
                ("Name A→Z",            lambda l: l.split()[0].lower()),
                ("Ready (ascending)",   lambda l: l.split()[1] if len(l.split()) > 1 else ""),
            ]
        elif op == "5":  # hpa
            sort_opts = [
                ("Age (oldest first)",  age_sort_key),
                ("Age (newest first)",  lambda l: -age_sort_key(l)),
                ("Name A→Z",            lambda l: l.split()[0].lower()),
                ("Min replicas",        numeric_col_key(2)),
                ("Max replicas",        numeric_col_key(3)),
                ("Current replicas",    numeric_col_key(4)),
            ]
        elif op == "1":  # nodes
            sort_opts = [
                ("Name A→Z",  lambda l: l.split()[0].lower()),
                ("Status",    lambda l: l.split()[1].lower() if len(l.split()) > 1 else ""),
                ("Age",       age_sort_key),
            ]
        elif op in ("8", "9"):  # statefulsets / daemonsets
            sort_opts = [
                ("Age (oldest first)",  age_sort_key),
                ("Age (newest first)",  lambda l: -age_sort_key(l)),
                ("Name A→Z",            lambda l: l.split()[0].lower()),
            ]

        name = resource_flow(res, ns_args, sort_options=sort_opts, wide=wide)
        if not name:
            continue

        header(res.capitalize())
        if   op == "1": op_nodes(name)
        elif op == "2": op_pods(name)
        elif op == "3": op_deployments(name)
        elif op == "4": op_secrets(name)
        elif op == "5": op_hpa(name)
        elif op == "6": op_configmaps(name)
        elif op == "7": op_services(name)
        elif op == "8": op_statefulsets(name)
        elif op == "9": op_daemonsets(name)

# ─────────────────────────────────────────────────────────
#  CLUSTER HEALTH DASHBOARD
# ─────────────────────────────────────────────────────────
def cluster_health():
    header("Cluster Health")
    print(col("  Running health checks…\n", C.GRAY))

    success, out, _ = run_kubectl(["get", "nodes", "-o", "wide"])
    hdr, data, names = parse_table(out) if success else ("", [], [])
    not_ready  = [l for l in data if "notready" in l.lower() or " false " in l.lower()]
    node_status = col("✓ All Ready", C.GREEN) if not not_ready else col(f"✗ {len(not_ready)} NotReady", C.RED)
    print(f"  {'Nodes':<25}: {node_status}  ({len(names)} total)")

    success2, out2, _ = run_kubectl(["get", "pods", "-n", "kube-system"])
    _, data2, names2  = parse_table(out2) if success2 else ("", [], [])
    failed2    = [l for l in data2 if any(k in l.lower() for k in STATUS_RED)]
    sp_status  = col("✓ Healthy", C.GREEN) if not failed2 else col(f"✗ {len(failed2)} unhealthy", C.RED)
    print(f"  {'kube-system Pods':<25}: {sp_status}  ({len(names2)} total)")

    if current_namespace:
        success3, out3, _ = run_kubectl(["get", "pods", "-n", current_namespace])
        _, data3, names3  = parse_table(out3) if success3 else ("", [], [])
        running   = sum(1 for l in data3 if "running" in l.lower())
        bad       = [l for l in data3 if any(k in l.lower() for k in STATUS_RED)]
        ns_status = col("✓ OK", C.GREEN) if not bad else col(f"✗ {len(bad)} errors", C.RED)
        print(f"  {f'NS: {current_namespace}':<25}: {ns_status}  ({running}/{len(names3)} running)")

    success4, out4, _ = run_kubectl([
        "get", "events", "--all-namespaces",
        "--field-selector=type=Warning", "--sort-by=.lastTimestamp"
    ])
    _, data4, _ = parse_table(out4) if success4 else ("", [], [])
    w_status    = col("✓ None", C.GREEN) if not data4 else col(f"⚠ {len(data4)} warnings", C.YELLOW)
    print(f"  {'Cluster Warnings':<25}: {w_status}")

    print()
    if data:
        print(col("  Node Detail:\n", C.BOLD))
        print_table(hdr, data)

    pause()

# ─────────────────────────────────────────────────────────
#  AUDIT LOG VIEWER
# ─────────────────────────────────────────────────────────
def view_audit_log():
    header("Audit Log")
    if not os.path.exists(AUDIT_LOG):
        print(col("  No audit log yet.", C.GRAY)); pause(); return
    with open(AUDIT_LOG) as f:
        lines = f.readlines()
    if not lines:
        print(col("  Audit log is empty.", C.GRAY)); pause(); return

    print(col(f"  {AUDIT_LOG}  ({len(lines)} entries)\n", C.GRAY))
    for line in lines[-50:]:
        line = line.rstrip()
        if any(k in line for k in ("DELETE","RESTART","EDIT","EXEC")):
            print(col(f"  {line}", C.YELLOW))
        else:
            print(f"  {line}")
    print()

    val = input(col("  /search to filter, Enter to exit: ", C.CYAN)).strip()
    if val.startswith("/"):
        term = val[1:].lower()
        matches = [l.rstrip() for l in lines if term in l.lower()]
        print(col(f"\n  {len(matches)} matches for '{term}':\n", C.GREEN))
        for l in matches:
            print(col(f"  {l}", C.YELLOW) if any(k in l for k in ("DELETE","RESTART","EDIT","EXEC")) else f"  {l}")
        print()
    pause()

# ─────────────────────────────────────────────────────────
#  NAMESPACE SELECTOR
# ─────────────────────────────────────────────────────────
def select_namespace():
    global current_namespace
    header("Select Namespace")
    print(col("  Fetching namespaces…\n", C.GRAY))
    success, out, err = run_kubectl(["get", "ns", "-o", "name"])
    if not success:
        print(col(f"  ✗  {err}", C.RED)); pause(); return

    ns_list = [l.split("/")[-1] for l in out.splitlines() if l.strip()]
    if not ns_list:
        print(col("  No namespaces found.", C.RED)); pause(); return

    print(col(f"  Namespaces  ({len(ns_list)})\n", C.BOLD))
    for i, ns in enumerate(ns_list, 1):
        print(f"  {col(str(i).rjust(4), C.GRAY)}.  {col(ns, C.YELLOW)}")

    print()
    print(col("  /search to filter  |  number or name to pick", C.GRAY))
    _, ns_list, pre = universal_search(ns_list, ns_list, header_line=None)
    if pre:
        current_namespace = pre
    else:
        ns = pick(ns_list, "Select namespace")
        if ns:
            current_namespace = ns

    if current_namespace:
        print(col(f"\n  ✓ Namespace → {current_namespace}", C.GREEN))
    pause("")

# ─────────────────────────────────────────────────────────
#  CLUSTER SELECTOR
# ─────────────────────────────────────────────────────────
def select_cluster():
    global current_cluster, current_kubeconfig, current_namespace
    header("Select Cluster")
    print(col("  Available Clusters\n", C.BOLD))
    for k, v in CLUSTERS.items():
        ec    = C.RED if v.get("env") == "prod" else C.GREEN
        badge = col(f"[{v.get('env','?').upper()}]", ec + C.BOLD)
        print(f"  {col(k.rjust(3), C.GRAY)}.  {col(v['name'], C.WHITE)}  {badge}")
    c = input(col("\n  Select cluster #: ", C.WHITE)).strip()
    if c in CLUSTERS:
        current_cluster    = CLUSTERS[c]
        current_kubeconfig = current_cluster["kubeconfig"]
        current_namespace  = None
        print(col(f"\n  ✓ Switched to {current_cluster['name']}", C.GREEN))
    else:
        print(col("  Invalid selection.", C.RED))
    pause("")

# ─────────────────────────────────────────────────────────
#  MAIN LOOP
# ─────────────────────────────────────────────────────────
def main():
    while True:
        header()
        print(col("  Main Menu\n", C.BOLD))
        print(f"  {col('1', C.CYAN)}. Select Cluster")
        if current_cluster:
            print(f"  {col('2', C.CYAN)}. Select Namespace")
            print(f"  {col('h', C.CYAN)}. Cluster Health Dashboard")
        if current_namespace:
            print(f"  {col('3', C.CYAN)}. Resource Operations")
            print(f"  {col('q', C.MAGENTA)}. Namespace Quick Actions  (top, ingress, events, dep-map…)")
            print(f"  {col('$', C.GREEN)}. Namespace Shell  (kubectl CLI)")
        print(f"  {col('c', C.MAGENTA)}. Cluster Compare  (compare two clusters — read-only)")
        print(f"  {col('a', C.GRAY)}. View Audit Log")
        print(col("\n  0. Exit", C.GRAY))

        choice = input(col("\n  Enter choice: ", C.WHITE)).strip().lower()

        if choice == "1":
            select_cluster()
        elif choice == "2" and current_cluster:
            select_namespace()
        elif choice == "h" and current_cluster:
            cluster_health()
        elif choice == "3" and current_namespace:
            resource_menu()
        elif choice == "q" and current_namespace:
            namespace_quick_actions()
        elif choice == "$" and current_namespace:
            namespace_shell()
        elif choice == "c":
            cluster_compare()
        elif choice == "a":
            view_audit_log()
        elif choice == "0":
            print(col("\n  Goodbye! ☸\n", C.CYAN))
            sys.exit(0)
        else:
            print(col("  Invalid option.", C.RED))
            pause("")

if __name__ == "__main__":
    main()