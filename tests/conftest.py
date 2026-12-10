"""
pytest 전역 설정 및 운영 DB 오염 방지 가드 (P0-05).

- 모든 테스트 모듈 수집 전에 실행되어 DATABASE_URL을 임시 격리 SQLite로 선점합니다.
- 외부 환경 변수에 postgres/postgresql URL이 주입된 경우 즉시 테스트를 중단합니다.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse
import pytest

# 프로젝트 루트를 sys.path 최상단에 추가
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

# 외부 환경에 postgres URL이 명시적으로 들어온 경우 즉시 차단 (운영 DB 보호)
_existing_db_url = os.environ.get("DATABASE_URL", "").strip().lower()
if _existing_db_url.startswith(("postgres://", "postgresql://", "postgresql+")):
    _scheme = urlparse(_existing_db_url).scheme or "postgresql"
    pytest.exit(
        f"[SAFETY GUARD] 운영/원격 PostgreSQL DB(scheme={_scheme})에 "
        "대한 테스트 실행이 차단되었습니다. DATABASE_URL을 해제하거나 SQLite로 지정하세요.",
        returncode=2,
    )

# 격리된 임시 SQLite DB 디렉토리 생성 및 선점 (load_dotenv(override=False)보다 우선 적용됨)
_TEST_TMP_DIR = tempfile.mkdtemp(prefix="studyguide_pytest_")
_TEST_SQLITE_PATH = Path(_TEST_TMP_DIR) / "pytest_isolated.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_SQLITE_PATH.as_posix()}"


def pytest_configure(config):
    """엔진이 이미 초기화된 경우에도 반드시 SQLite인지 이중 검증합니다."""
    db_url = os.environ.get("DATABASE_URL", "").strip().lower()
    if db_url.startswith(("postgres://", "postgresql://", "postgresql+")):
        pytest.exit("[SAFETY GUARD] PostgreSQL DATABASE_URL 감지 — 테스트를 즉시 중단합니다.", returncode=2)

    if "backend.data.database" in sys.modules:
        db_mod = sys.modules["backend.data.database"]
        actual_url = str(getattr(db_mod.engine, "url", "")).lower()
        if not actual_url.startswith("sqlite"):
            pytest.exit(
                f"[SAFETY GUARD] SQLAlchemy engine이 SQLite가 아닙니다: {actual_url[:32]}",
                returncode=2,
            )


def pytest_unconfigure(config):
    """테스트 종료 시 DB 커넥션을 해제하고 임시 SQLite 디렉토리를 정리합니다."""
    try:
        if "backend.data.database" in sys.modules:
            sys.modules["backend.data.database"].engine.dispose()
    except Exception:
        pass
    try:
        if os.path.isdir(_TEST_TMP_DIR):
            shutil.rmtree(_TEST_TMP_DIR, ignore_errors=True)
    except Exception:
        pass
