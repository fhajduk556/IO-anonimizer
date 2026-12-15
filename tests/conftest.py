import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="anon-test-"))
os.environ["ANON_DATA_DIR"] = str(_tmp / "data")
os.environ["ANON_WORK_DIR"] = str(_tmp / "work")
os.environ["ANON_HTTPS"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.config import settings  # noqa: E402

settings.ensure_dirs()


@pytest.fixture(scope="session")
def db():
    from app.db import init_db
    init_db()
    return True
