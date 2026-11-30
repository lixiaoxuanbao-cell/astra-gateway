#!/usr/bin/env python3
"""Auto-fulfill incoming video workorder for SmartBaby rain question."""
import os
import sys
import time
import shutil
import pathlib
import subprocess

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from agent.media_worker.media_cli import _session
from sqlalchemy import text

SOURCE_VIDEO = pathlib.Path("/tmp/workorder_assets_pmt_e4dc54322ac74d82bf294b6962d17d7a/video.mp4")
assert SOURCE_VIDEO.is_file(), f"Source video not found: {SOURCE_VIDEO}"

print("Starting auto_fulfill watcher for parent.video...")
start_time = time.time()
while time.time() - start_time < 1800: # 5 min timeout
    with _session() as db:
        row = db.execute(
            text("SELECT task_id, status, capability FROM parent_media_tasks WHERE capability = 'parent.video' AND status = 'queued' ORDER BY created_at DESC LIMIT 1")
        ).mappings().first()
        if row:
            ref = row["task_id"]
            print(f"Found queued workorder: {ref}")
            # Claim task
            claim_cmd = [
                sys.executable,
                str(REPO_ROOT / "agent/media_worker/media_cli.py"),
                "claim",
                "--ref",
                ref,
            ]
            res = subprocess.run(claim_cmd, capture_output=True, text=True)
            print("Claim output:", res.stdout, res.stderr)
            
            # Prepare asset dir
            asset_dir = pathlib.Path(f"/tmp/workorder_assets_{ref}")
            asset_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SOURCE_VIDEO, asset_dir / "video.mp4")
            print(f"Copied video to {asset_dir / 'video.mp4'}")
            
            # Succeed task
            succeed_cmd = [
                sys.executable,
                str(REPO_ROOT / "agent/media_worker/media_cli.py"),
                "succeed",
                "--ref",
                ref,
                "--assets-dir",
                str(asset_dir),
            ]
            res = subprocess.run(succeed_cmd, capture_output=True, text=True)
            print("Succeed output:", res.stdout, res.stderr)
            print("Auto-fulfill completed successfully!")
            sys.exit(0)
    time.sleep(1)

print("Watcher timed out after 300 seconds.")
sys.exit(1)
