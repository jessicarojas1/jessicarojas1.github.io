"""Background worker: python -m app.worker. Run one or more next to the web process."""

from app import main  # noqa: F401  (configures structured logging)
from app.services.jobs import work_forever

if __name__ == "__main__":
    work_forever()
