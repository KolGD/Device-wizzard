import gi

gi.require_version("Adw", "1")

from gi.repository import Adw

from ui.main_window import MainWindow


class DeviceWizardApplication(Adw.Application):
    def __init__(self):
        super().__init__(application_id="io.github.devicewizard")
        self.set_accels_for_action("win.scan", ["F5", "<Control>r"])
        self.set_accels_for_action("win.search", ["<Control>f"])

    def do_activate(self):
        window = self.props.active_window

        if window is None:
            window = MainWindow(application=self)

        window.present()


def main():
    app = DeviceWizardApplication()
    return app.run(None)


if __name__ == "__main__":
    main()
