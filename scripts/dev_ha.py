#!/usr/bin/env python3
"""Start an isolated real HA instance using this checkout; no PSN credentials needed."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--port", type=int, default=18123)
args = parser.parse_args()
if not 1 <= args.port <= 65535:
    parser.error("Port must be between 1 and 65535")
root = Path(__file__).resolve().parents[1]
config = Path(tempfile.mkdtemp(prefix="psn-wake-ha-"))
(config / "custom_components").symlink_to(root / "custom_components", target_is_directory=True)
(config / "configuration.yaml").write_text(
    "homeassistant:\n  name: PSN Wake Test\n"
    "http:\n  server_host: 127.0.0.1\n"
    f"  server_port: {args.port}\n"
    "api:\nconfig:\nfrontend:\nlovelace:\nonboarding:\nwebsocket_api:\n"
)
print(f"Test configuration: {config}", flush=True)
print(f"Local URL: http://127.0.0.1:{args.port}", flush=True)
os.execv(
    sys.executable, [sys.executable, "-m", "homeassistant", "--config", str(config), "--skip-pip"]
)
