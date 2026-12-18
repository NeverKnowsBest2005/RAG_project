"""``python -m retrieval_service`` 启动入口。"""

from __future__ import annotations

import logging

from .config import get_settings


def main() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("未安装 uvicorn，请执行 pip install -r requirements-retrieval.txt") from exc
    uvicorn.run(
        "retrieval_service.app:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=True,
    )


if __name__ == "__main__":
    main()
