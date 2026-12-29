"""WSGI entry point for PythonAnywhere and other WSGI hosts."""

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_application, load_env

load_env()
application = create_application()
