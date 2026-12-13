import os
import subprocess
from pathlib import Path


SCAN_TIMEOUT = 10
PCI_SYSFS_PATH = Path("/sys/bus/pci/devices")
USB_SYSFS_PATH = Path("/sys/bus/usb/devices")


class DeviceScanError(RuntimeError):
    """The device list could not be retrieved."""


def _run_scan(command):
    environment = os.environ.copy()
    environment["LC_ALL"] = "C"
    command_name = command[0]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=SCAN_TIMEOUT,
            env=environment,
        )
    except FileNotFoundError as error:
        raise DeviceScanError(
            f"Command {command_name} was not found. Install the "
            f"{'pciutils' if command_name == 'lspci' else 'usbutils'} package."
        ) from error
    except subprocess.TimeoutExpired as error:
        raise DeviceScanError(
            f"Command {command_name} did not finish within {SCAN_TIMEOUT} seconds."
        ) from error
    except OSError as error:
        raise DeviceScanError(
            f"Could not start command {command_name}: {error}"
        ) from error

    if result.returncode != 0:
        details = result.stderr.strip() or "No reason was provided."
        raise DeviceScanError(
            f"Command {command_name} exited with code "
            f"{result.returncode}: {details}"
        )

    return result.stdout


def scan_pci_devices():
    return _run_scan(["lspci", "-nn", "-k"])


def scan_usb_devices():
    try:
        return _run_scan(["lsusb"])
    except DeviceScanError:
        details = read_usb_details()
        if not details:
            raise

    lines = []
    for bus, device, identifier in sorted(details):
        product = " ".join(details[bus, device, identifier]["name"].split())
        line = f"Bus {bus} Device {device}: ID {identifier}"
        lines.append(f"{line} {product}" if product else line)
    return "\n".join(lines) + "\n"


def _read_module_version(driver_path):
    try:
        return (driver_path / "module" / "version").read_text().strip() or None
    except OSError:
        return None


def _read_driver_binding(device_path):
    try:
        return (device_path / "driver").readlink().name, "bound"
    except FileNotFoundError:
        try:
            if device_path.is_dir():
                return None, "unbound"
        except OSError:
            pass
    except OSError:
        pass
    return None, "unknown"


def read_pci_driver(address, reported_driver):
    """Return the bound PCI driver, module version and binding state."""
    if address.count(":") == 1:
        address = f"0000:{address}"

    device_path = PCI_SYSFS_PATH / address
    name, binding = _read_driver_binding(device_path)
    if name:
        return name, _read_module_version(device_path / "driver"), binding
    if binding == "unknown" and reported_driver:
        return reported_driver, None, "bound"
    return None, None, binding


def _read_usb_string(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def read_usb_details():
    """Read USB names and bound drivers for each bus, device number and ID."""
    details = {}
    try:
        entries = list(USB_SYSFS_PATH.iterdir())
    except OSError:
        return details

    for entry in entries:
        if ":" in entry.name:
            continue
        try:
            bus = (entry / "busnum").read_text().strip().zfill(3)
            device = (entry / "devnum").read_text().strip().zfill(3)
            vendor = (entry / "idVendor").read_text().strip().lower()
            product = (entry / "idProduct").read_text().strip().lower()
            children = list(entry.iterdir())
        except OSError:
            continue

        versions = {}
        interface_states = set()
        for child in children:
            if ":" not in child.name:
                continue
            name, binding = _read_driver_binding(child)
            interface_states.add(binding)
            if name and not versions.get(name):
                versions[name] = _read_module_version(child / "driver")

        if {"bound", "unbound"} <= interface_states:
            binding = "partial"
        elif interface_states == {"bound"}:
            binding = "bound"
        elif interface_states == {"unbound"}:
            binding = "unbound"
        elif versions:
            binding = "incomplete"
        else:
            binding = "unknown"

        details[bus, device, f"{vendor}:{product}"] = {
            "manufacturer": _read_usb_string(entry / "manufacturer"),
            "name": _read_usb_string(entry / "product"),
            "driver_versions": dict(sorted(versions.items())),
            "driver_binding": binding,
        }

    return details
