"""Run the operator's Edge for a PythonAnywhere photo-mission session."""
import os
from pathlib import Path
import sys

key = Path.home() / ".config/photo-mission/cloud-edge.key"
if not key.is_file() or key.stat().st_mode & 0o077:
    sys.exit("클라우드 분석 키를 WSL의 ~/.config/photo-mission/cloud-edge.key에 권한 600으로 설정해 주세요.")
project = Path(__file__).resolve().parents[1]
os.environ.update(
    EDGE_API_KEY=key.read_text().strip(),
    MISSION_API_URL="https://daejinha.pythonanywhere.com/api/v1/",
    EDGE_STATE_DIR=str(Path.home() / ".local/state/photo-mission-cloud"),
)
os.chdir(project / "Edge_System")
os.execv(sys.executable, [sys.executable, "-u", "main.py"])
