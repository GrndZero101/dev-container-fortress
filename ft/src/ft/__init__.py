"""CLI entrypoint package for the ft installer."""


def main() -> None:
    """Run the Typer application."""
    # Imported here so that importing one ft module does not load the whole CLI.
    from ft.cli import app

    app()
