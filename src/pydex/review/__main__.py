"""Module entrypoint for the native PyDex review runtime."""

from __future__ import annotations

from pydex.review.app import app


def main() -> None:
    """Run the review command surface as a standalone module."""

    app()


if __name__ == "__main__":
    main()
