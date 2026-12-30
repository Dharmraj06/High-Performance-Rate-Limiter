"""python -m riskgate.service"""

import logging
import os
import sys

import uvicorn

from riskgate.service.app import Settings, create_app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    try:
        settings = Settings.from_environment()
        port = int(os.environ.get("RISK_PORT", "9100"))
    except ValueError as error:
        sys.exit(f"Configuration error: {error}")
    uvicorn.run(create_app(settings), host=os.environ.get("RISK_HOST", "127.0.0.1"), port=port,
                access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
