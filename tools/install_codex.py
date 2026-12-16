"""Stage a personal marketplace without copying workspaces or global credentials."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from inkstage.fs import publish_dir, write_json
from inkstage.projects import library


def stage(folder):
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    # Never replace a different checkout. Publish updates as versioned snapshots.
    import hashlib
    paths = [ROOT / x for x in ("inkstage.py", "plugin.json", "mcp.json", "LICENSE")]
    for tree in ("src/inkstage", "skills/inkstage"):
        paths.extend(p for p in sorted((ROOT / tree).rglob("*")) if p.is_file() and
                     p.suffix in {".py", ".pyw", ".css", ".js", ".html", ".md", ".cs", ".svg"})
    code = hashlib.sha256(Path(__file__).read_bytes())
    code.update(sys.executable.encode())
    for p in paths:
        code.update(str(p.relative_to(ROOT)).encode())
        code.update(p.read_bytes())
    dest = folder / "plugins" / ("inkstage-" + code.hexdigest()[:12])
    if not dest.exists():
        with publish_dir(dest) as draft:
            # Codex CLI 0.177 uses the compatibility layout and does not expand
            # PLUGIN_ROOT in a local server's cwd. Resolve it on this computer only.
            overlay = manifest["extensions"]["com.openai"]
            write_json(draft / ".codex-plugin/plugin.json", {
                **{k: manifest[k] for k in ("name", "version", "description")}, **overlay,
                "skills": "./skills/", "mcpServers": "./.mcp.json",
            })
            server = json.loads((ROOT / "mcp.json").read_text())["mcpServers"]["inkstage"]
            server.pop("type")
            server.update(command=sys.executable, cwd=str(dest),
                          args=[s.replace("${PLUGIN_ROOT}", str(dest)) for s in server["args"]])
            write_json(draft / ".mcp.json", {"mcpServers": {"inkstage": server}})
            for src in paths:
                if src.name in ("plugin.json", "mcp.json"):
                    continue
                dst = draft / src.relative_to(ROOT)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
    write_json(folder / ".agents/plugins/marketplace.json", {
        "name": "inkstage-local", "interface": {"displayName": "Inkstage"},
        "plugins": [{"name": manifest["name"], "category": "Productivity",
                     "source": {"source": "local", "path": "./plugins/" + dest.name},
                     "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}}]})
    return dest


if __name__ == "__main__":
    cli = shutil.which("codex.cmd") or shutil.which("codex")
    if not cli:
        raise SystemExit("未找到 Codex CLI。")
    market = library() / "Codex"
    stage(market)
    subprocess.run([cli, "plugin", "marketplace", "add", str(market), "--json"], check=True)
    subprocess.run([cli, "plugin", "add", "inkstage@inkstage-local", "--json"], check=True)
