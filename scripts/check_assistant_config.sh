#!/usr/bin/env bash
# check_assistant_config.sh: the assistant overlay over the base stack keeps its networks, its limits and its access as the
# assistant's README describes them. renders only, needs no docker daemon and no .env
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
# env_file paths are read next to the compose files, so the render runs on copies beside an empty .env
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$root/compose.yaml" "$root/compose.assistant.yaml" "$work/"
: > "$work/.env"
export POSTGRES_DB=storefront POSTGRES_USER=storefront POSTGRES_PASSWORD=check

base=$(cd "$work" && docker compose -p check -f compose.yaml --profile provision config --format json 2>/dev/null)
full=$(cd "$work" && docker compose -p check -f compose.yaml -f compose.assistant.yaml --profile provision config --format json 2>/dev/null)

BASE="$base" FULL="$full" python3 - <<'CHECK'
import json, os

ADDED = {
    "egress_assistant": {"assistant", "assistant-worker"},
    "assistant_edge": {"frontend", "assistant"},
    "assistant_internal": {"backend", "assistant", "assistant-worker"},
    "assistant_mcp": {"assistant", "mcp"},
    "assistant_data": {"assistant-db", "assistant-db-provision", "assistant-migrate", "assistant", "assistant-worker"},
    "assistant_limiter": {"assistant-redis", "assistant", "assistant-worker"},
}
JOINED = {"storefront": {"mcp"}, "cache": {"mcp"}}
OURS = set().union(*ADDED.values()) - {"frontend", "backend"}
NNP = {"no-new-privileges", "no-new-privileges:true", "no-new-privileges=true"}
base, full = json.loads(os.environ["BASE"]), json.loads(os.environ["FULL"])
services = full["services"]
failed = []


def members(render):
    found = {}
    for name, spec in render["services"].items():
        if not str(spec.get("network_mode") or ""):
            for network in spec.get("networks") or {"default": None}:
                found.setdefault(network, set()).add(name)
    return found


model = members(base)
for network, names in {**ADDED, **JOINED}.items():
    model[network] = model.get(network, set()) | names
actual = members(full)
for network in sorted(set(model) | set(actual)):
    if model.get(network, set()) != actual.get(network, set()):
        failed.append(f"{network}: {sorted(actual.get(network, set()))}, the model has {sorted(model.get(network, set()))}")
for network in ADDED:
    routed = not (full["networks"].get(network) or {}).get("internal")
    if routed != (network == "egress_assistant"):
        failed.append(f"{network} is {'routed out' if routed else 'internal'} against the model")

for name in sorted(OURS):
    spec = services.get(name) or {}
    env = spec.get("environment") or {}
    if spec.get("ports"):
        failed.append(f"{name} publishes a port")
    if name != "assistant-db":
        if (spec.get("read_only") is not True or spec.get("cap_drop") != ["ALL"] or spec.get("cap_add")
                or not NNP & set(spec.get("security_opt") or []) or not spec.get("mem_limit") or not spec.get("pids_limit")):
            failed.append(f"{name} is not hardened")
    mounts = {v.get("target"): v.get("read_only") for v in spec.get("volumes") or []}
    keyed = name in ("assistant", "assistant-worker")
    if ("/run/assistant" in mounts) != keyed or (keyed and mounts["/run/assistant"] is not True):
        failed.append(f"{name}: the key of the provider is mounted against the model")
    # the storefront's database opens to its own code alone, and with the role that owns no tables
    if name != "mcp" and "@db:" in json.dumps(env):
        failed.append(f"{name} is given the storefront's database")

roles = {"assistant": "assistant_runtime", "assistant-worker": "assistant_ingest", "assistant-migrate": "assistant_migrator"}
for name, role in roles.items():
    if f"//{role}:" not in str(services[name]["environment"].get("ASSISTANT_DATABASE_URL")):
        failed.append(f"{name} does not connect as {role}")
if "//storefront_runtime:" not in str(services["mcp"]["environment"].get("DATABASE_URL")):
    failed.append("mcp does not connect as storefront_runtime")
# the spending of a day lives in this store: evicted or lost on a restart, it would be spent again
command = " ".join(services["assistant-redis"].get("command") or [])
if "--maxmemory-policy noeviction" not in command or "--appendonly yes" not in command:
    failed.append("the counters of the model's limits can be evicted or lost on a restart")

if failed:
    print("FAIL: assistant overlay: " + "; ".join(failed))
    raise SystemExit(1)
print("assistant overlay: ok")
CHECK
