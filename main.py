"""Entry point: `python main.py` starts the backend using host/port/reload
settings from .env. Kept at the project root (not inside app/) specifically
so it can be run as a plain script - `python app/main.py` would fail to
import the `app` package, since running a script sets sys.path[0] to its
own directory, not the parent that contains `app/`.
"""

import uvicorn

from app.config import get_settings

if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.ENVIRONMENT == "development",
    )
