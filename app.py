import subprocess
import sys
from pathlib import Path


project_root = Path(__file__).resolve().parent
venv_python = project_root / ".venv" / "Scripts" / "python.exe"

if (
    venv_python.is_file()
    and Path(sys.executable).resolve() != venv_python.resolve()
):
    result = subprocess.run(
        [str(venv_python), str(Path(__file__).resolve()), *sys.argv[1:]],
        cwd=str(project_root),
        check=False,
    )
    raise SystemExit(result.returncode)

from app import create_web_app

app = create_web_app()

if __name__ == "__main__":
    app.run(debug=True)
