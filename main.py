"""Entry point — launches the Textual game app."""

from ui.app import GameApp


def main() -> None:
    app = GameApp()
    app.run()


if __name__ == "__main__":
    main()
