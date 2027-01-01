#!/usr/bin/env python3
"""Manage this application through aaPanel's native Python-project API."""
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path("/www/supermind-portal")
NAME = "Supermindlkf"
APP = ROOT / "repository/CyptoApplication"
PYTHON = ROOT / "venv/bin/python"
ENV = ROOT / "shared/.env"


def main():
    action = sys.argv[1]
    if action not in {"create", "exists", "status", "start", "stop", "restart"}:
        raise SystemExit("Unsupported project action")
    os.chdir("/www/server/panel")
    for path in ("/www/server/panel", "/www/server/panel/class", "/www/server/panel/class_v2"):
        sys.path.insert(0, path)
    import public
    from projectModelV2.pythonModel import main as PythonProject
    from mod.project.python.pyenv_tool import EnvironmentManager

    # CI installs the pinned requirements before registration. Do not ask the
    # panel's generic preparation task to install five unrelated ASGI/WSGI servers.
    class PreparedProject(PythonProject):
        def run_simple_prep_env(self, project_id, project_conf):
            return True, ""

    model = PreparedProject()
    existing = public.M("sites").where("name=? AND project_type=?", (NAME, "Python")).find()
    if action == "exists":
        raise SystemExit(0 if existing else 1)
    if action == "create":
        if existing:
            print("aaPanel Python project already registered")
            return
        error = EnvironmentManager.add_python_env("venv", str(ROOT / "venv"))
        if error:
            raise RuntimeError(error)
        args = public.to_dict_obj({
            "pjname": NAME, "port": "8000", "stype": "command",
            "path": str(APP), "python_bin": str(PYTHON), "user": "www",
            "env_file": str(ENV), "framework": "fastapi", "xsgi": "asgi",
            "auto_run": True,
            "project_cmd": str(PYTHON) + " -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips=127.0.0.1",
        })
        result = model.CreateProject(args)
    elif action == "status":
        pids = model.get_project_run_state(NAME) if existing else []
        print(json.dumps({"project": NAME, "running": bool(pids), "pids": pids}))
        raise SystemExit(0 if pids else 1)
    else:
        if not existing:
            raise RuntimeError("aaPanel project is not registered")
        for _ in range(60):
            if model.prep_status(json.loads(existing["project_config"])) != "running":
                break
            time.sleep(2)
        args = public.to_dict_obj({"name": NAME})
        result = {"start": model.StartProject, "stop": model.StopProject,
                  "restart": model.RestartProject}[action](args)
    status = result.get("status")
    success = status is True or (isinstance(status, int) and not isinstance(status, bool) and status == 0)
    if not success:
        raise RuntimeError(str(result.get("message", result)))
    print(json.dumps({"project": NAME, "action": action, "success": True}))


if __name__ == "__main__":
    main()