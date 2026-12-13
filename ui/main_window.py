from threading import Thread

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango

from core.device_parser import collect_devices, parse_pci_devices, parse_usb_devices
from core.device_scanner import DeviceScanError, scan_pci_devices, scan_usb_devices


DRIVER_BINDING_LABELS = {
    "bound": "Bound",
    "unbound": "No kernel driver bound",
    "partial": "Bound for some USB interfaces",
    "incomplete": "Driver found, but some USB interfaces could not be checked",
    "unknown": "Could not determine",
}


def label(text="", style=None):
    widget = Gtk.Label(label=text, xalign=0)
    if style:
        widget.add_css_class(style)
    return widget


def device_key(device):
    if device is None:
        return None
    if device["type"] == "PCI":
        return "PCI", device["id"], device["address"]
    return "USB", device["id"], device["bus"], device["device"]


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_title("Device Wizard")
        self.set_default_size(1140, 760)
        self.set_size_request(320, 360)

        self.devices = []
        self.last_scan = {}
        self.scan_errors = {}
        self.filter_type = "All"
        self.selected_device = None

        self.scan_action = Gio.SimpleAction.new("scan", None)
        self.scan_action.connect("activate", self.start_scan)
        self.add_action(self.scan_action)
        search_action = Gio.SimpleAction.new("search", None)
        search_action.connect("activate", self.focus_search)
        self.add_action(search_action)

        self.split_view = Adw.NavigationSplitView(
            vexpand=True, sidebar_width_fraction=0.55, min_sidebar_width=280, max_sidebar_width=700
        )
        self.split_view.set_sidebar(self.make_page("Device Wizard", self.build_device_list(), scan=True))
        self.split_view.set_content(self.make_page("Device details", self.build_inspector()))
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 700sp"))
        breakpoint.add_setter(self.split_view, "collapsed", GObject.Value(bool, True))
        self.add_breakpoint(breakpoint)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.append(self.split_view)
        root.append(Gtk.Separator())
        root.append(self.build_status_bar())
        self.set_content(root)
        self.start_scan()

    def build_status_bar(self):
        footer = Gtk.Box(spacing=8)
        footer.set_margin_start(16)
        footer.set_margin_end(16)
        footer.set_margin_top(8)
        footer.set_margin_bottom(8)

        self.scan_spinner = Gtk.Spinner(visible=False)
        footer.append(self.scan_spinner)
        self.status = label("Preparing scan…", "dim-label")
        self.status.set_wrap(True)
        self.status.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        footer.append(self.status)
        return footer

    def make_page(self, title, content, *, scan=False):
        header = Adw.HeaderBar()
        if scan:
            self.scan_button = Gtk.Button(label="Scan Devices", action_name="win.scan")
            self.scan_button.set_tooltip_text("Scan devices (F5)")
            header.pack_start(self.scan_button)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(content)
        return Adw.NavigationPage.new(toolbar, title)

    def build_device_list(self):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, hexpand=True)
        panel.set_margin_top(12)
        panel.set_margin_bottom(12)
        panel.set_margin_start(16)
        panel.set_margin_end(16)

        self.search = Gtk.SearchEntry(placeholder_text="Search devices")
        self.search.set_tooltip_text("Search by name, ID, or driver (Ctrl+F)")
        self.search.connect("search-changed", self.refresh_list)
        self.search.connect("activate", self.open_selected_device)
        panel.append(self.search)

        filters = Gtk.Box(halign=Gtk.Align.START)
        filters.add_css_class("linked")
        previous = None
        for name in ("All", "PCI", "USB"):
            button = Gtk.ToggleButton(label=name)
            if previous is not None:
                button.set_group(previous)
            button.set_active(name == "All")
            button.connect("toggled", self.on_filter_changed, name)
            filters.append(button)
            previous = button
        panel.append(filters)

        self.device_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.device_list.add_css_class("boxed-list")
        self.device_list.connect("row-selected", self.on_device_selected)
        self.device_list.connect("row-activated", self.open_device)

        self.empty_list = label("Run a scan to find devices.", "dim-label")
        self.empty_list.set_wrap(True)
        self.empty_list.set_justify(Gtk.Justification.CENTER)
        self.empty_list.set_xalign(0.5)
        self.empty_list.set_margin_top(32)
        self.device_list.set_placeholder(self.empty_list)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(self.device_list)
        panel.append(scroll)
        return panel

    def build_inspector(self):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        panel.set_margin_top(16)
        panel.set_margin_bottom(12)
        panel.set_margin_start(16)
        panel.set_margin_end(16)

        self.detail_title = label("No device selected", "title-3")
        self.detail_title.set_width_chars(1)
        self.detail_title.set_wrap(True)
        self.detail_title.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.detail_title.set_selectable(True)
        panel.append(self.detail_title)

        self.detail_hint = label("Select a device to see its information.", "dim-label")
        self.detail_hint.set_wrap(True)
        panel.append(self.detail_hint)

        self.detail_values = self.detail_rows()
        self.detail_values.set_visible(False)
        panel.append(self.detail_values)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_child(panel)
        return scroll

    def detail_rows(self):
        fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.detail_fields = {}
        self.optional_detail_rows = {}
        for key, title in (
            ("type", "Connection"),
            ("manufacturer", "Manufacturer"),
            ("id", "Device ID"),
            ("location", "Location"),
            ("driver", "Driver"),
            ("driver_binding", "Driver binding"),
            ("driver_version", "Driver version"),
            ("class_name", "PCI device class"),
            ("subsystem_id", "PCI subsystem"),
        ):
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            row.append(label(title, "dim-label"))
            value = label("—")
            value.set_selectable(True)
            value.set_width_chars(1)
            value.set_wrap(True)
            value.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            row.append(value)
            fields.append(row)
            self.detail_fields[key] = value
            if key in ("driver_version", "class_name", "subsystem_id"):
                self.optional_detail_rows[key] = row
                row.set_visible(False)
        return fields

    def start_scan(self, *_):
        if not self.scan_action.get_enabled():
            return
        self.scan_action.set_enabled(False)
        self.scan_spinner.set_visible(True)
        self.scan_spinner.start()
        self.status.set_text("Scanning PCI and USB devices…")
        self.update_empty_list()
        Thread(target=self.scan_devices, daemon=True).start()

    def scan_devices(self):
        scanned = {}
        errors = {}
        for kind, scan, parse in (
            ("PCI", scan_pci_devices, parse_pci_devices),
            ("USB", scan_usb_devices, parse_usb_devices),
        ):
            try:
                scanned[kind] = collect_devices(kind, scan, parse)
            except DeviceScanError as error:
                errors[kind] = str(error)
        GLib.idle_add(self.show_scan_result, scanned, errors)

    def show_scan_result(self, scanned, errors):
        changes = []
        has_full_baseline = "PCI" in self.last_scan and "USB" in self.last_scan
        for kind, devices in scanned.items():
            if kind in self.last_scan:
                previous = {device_key(device) for device in self.last_scan[kind]}
                current = {device_key(device) for device in devices}
                added = len(current - previous)
                removed = len(previous - current)
                if added or removed:
                    changes.append(f"{kind}: {added} added, {removed} removed")
            self.last_scan[kind] = devices

        pci = self.last_scan.get("PCI", [])
        usb = self.last_scan.get("USB", [])
        self.devices = pci + usb

        lines = []
        if not errors:
            lines.append(f"{len(self.devices)} devices  ·  {len(pci)} PCI  ·  {len(usb)} USB")
        if changes:
            lines.append("  ·  ".join(changes))
        elif has_full_baseline and not errors:
            lines[0] += "  ·  No changes"

        for kind, error in errors.items():
            message = f"{kind} scan failed: {error}"
            if kind in self.last_scan:
                message += f" Showing previous {kind} results."
            lines.append(message)

        self.status.set_text("\n".join(lines))
        self.scan_errors = errors
        self.scan_spinner.stop()
        self.scan_spinner.set_visible(False)
        self.scan_action.set_enabled(True)
        self.refresh_list()

    def focus_search(self, *_):
        if self.split_view.get_collapsed():
            self.split_view.set_show_content(False)
        self.search.grab_focus()

    def open_selected_device(self, _search):
        row = self.device_list.get_selected_row()
        if row is not None:
            self.open_device(self.device_list, row)

    def open_device(self, device_list, row):
        device_list.select_row(row)
        if self.split_view.get_collapsed():
            self.split_view.set_show_content(True)

    def on_filter_changed(self, button, kind):
        if button.get_active():
            self.filter_type = kind
            self.refresh_list()

    def refresh_list(self, *_):
        selected_key = device_key(self.selected_device)
        while (row := self.device_list.get_row_at_index(0)) is not None:
            self.device_list.remove(row)

        query = self.search.get_text().strip().casefold()
        first_row = matching_row = None
        for device in self.devices:
            if self.filter_type != "All" and device["type"] != self.filter_type:
                continue
            searchable = " ".join(value for value in device.values() if isinstance(value, str))
            if query not in searchable.casefold():
                continue

            row = self.make_device_row(device)
            self.device_list.append(row)
            if first_row is None:
                first_row = row
            if device_key(device) == selected_key:
                matching_row = row

        if first_row is None:
            self.update_empty_list()
        if selected_key and matching_row is None and self.split_view.get_collapsed():
            self.split_view.set_show_content(False)
        self.device_list.select_row(matching_row or first_row)

    def update_empty_list(self):
        kind = self.filter_type
        if not self.scan_action.get_enabled():
            message = "Scanning for devices…"
        elif kind in self.scan_errors and kind not in self.last_scan:
            message = f"{kind} scan failed. Try scanning again."
        elif not self.last_scan and self.scan_errors:
            message = "Device scan failed. Try scanning again."
        elif self.search.get_text().strip():
            message = "No devices match your search."
        elif kind != "All":
            message = f"No {kind} devices found."
        else:
            message = "No devices found."
        self.empty_list.set_text(message)

    def make_device_row(self, device):
        row = Gtk.ListBoxRow()
        row.device = device
        item = Gtk.Box(spacing=10)
        item.set_margin_top(8)
        item.set_margin_bottom(8)
        item.set_margin_start(12)
        item.set_margin_end(12)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, hexpand=True)
        name = label(device["name"], "heading")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        info.append(name)
        info.append(label(f"{device['type']}  ·  {device['id']}", "dim-label"))
        item.append(info)
        row.set_child(item)
        return row

    def on_device_selected(self, _list, row):
        self.selected_device = row.device if row else None
        self.detail_hint.set_visible(row is None)
        self.detail_values.set_visible(row is not None)
        device = self.selected_device or {}
        self.optional_detail_rows["driver_version"].set_visible(row is not None)
        self.optional_detail_rows["class_name"].set_visible(bool(device.get("class_id")))
        self.optional_detail_rows["subsystem_id"].set_visible(bool(device.get("subsystem_id")))
        if row is None:
            self.detail_title.set_text("No device selected")
            for value in self.detail_fields.values():
                value.set_text("—")
            return

        self.detail_title.set_text(device["name"])
        is_usb = device["type"] == "USB"
        location = (
            f"Bus {device['bus']} · Device {device['device']}" if is_usb else device["address"]
        )
        for key in ("type", "manufacturer", "id"):
            self.detail_fields[key].set_text(device[key])
        self.detail_fields["location"].set_text(location)
        self.detail_fields["driver"].set_text(device.get("driver") or "Not reported")
        binding = device.get("driver_binding", "unknown")
        self.detail_fields["driver_binding"].set_text(DRIVER_BINDING_LABELS[binding])
        version = device.get("driver_version")
        if is_usb:
            versions = device.get("driver_versions", {})
            if len(versions) > 1:
                version = "\n".join(
                    f"{driver}: {value or 'Not reported'}" for driver, value in versions.items()
                )
            elif versions:
                version = next(iter(versions.values()))
        self.detail_fields["driver_version"].set_text(version or "Not reported")
        if device.get("class_id"):
            device_class = f"{device['class_name']} [{device['class_id']}]"
            self.detail_fields["class_name"].set_text(device_class)
        if device.get("subsystem_id"):
            name = device.get("subsystem_name")
            identifier = device["subsystem_id"]
            subsystem = f"{name} [{identifier}]" if name else identifier
            self.detail_fields["subsystem_id"].set_text(subsystem)
