import re

from core.device_info import get_devices_info
from core.device_scanner import DeviceScanError, read_pci_driver, read_usb_details


PCI_ADDRESS = r"(?:[0-9a-f]{4}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]"
PCI_DEVICE_PREFIX = re.compile(rf"^{PCI_ADDRESS}(?:\s|$)", re.IGNORECASE)
PCI_DEVICE_PATTERN = re.compile(
    rf"^(?P<address>{PCI_ADDRESS})"
    r"\s+(?P<class_name>.+?)\s+\[(?P<class_id>[0-9a-f]{4})\]:\s*"
    r"(?P<name>.*?)\s*"
    r"\[(?P<id>[0-9a-f]{4}:[0-9a-f]{4})\]",
    re.IGNORECASE,
)

PCI_SUBSYSTEM_PATTERN = re.compile(
    r"^Subsystem:\s*(?P<name>.*?)\s*\[(?P<id>[0-9a-f]{4}:[0-9a-f]{4})\]$",
    re.IGNORECASE,
)

USB_BUS_PREFIX = r"Bus\s+(?P<bus>[0-9]+)"
USB_DEVICE_PREFIX = re.compile(rf"^{USB_BUS_PREFIX}(?:\s|$)", re.IGNORECASE)
USB_DEVICE_PATTERN = re.compile(
    rf"^{USB_BUS_PREFIX}\s+Device\s+(?P<device>[0-9]+):\s+"
    r"ID\s+(?P<id>[0-9a-f]{4}:[0-9a-f]{4})(?:\s+(?P<name>.*))?$",
    re.IGNORECASE,
)


def parse_pci_devices(raw_output, *, strict=False):
    devices = []
    current_device = None

    for line_number, line in enumerate(raw_output.splitlines(), start=1):
        if not line.strip():
            continue

        if not line[0].isspace():
            current_device = None
            match = PCI_DEVICE_PATTERN.match(line)
            if match is None:
                if strict and PCI_DEVICE_PREFIX.match(line):
                    raise DeviceScanError(f"Could not read the PCI device on line {line_number}.")
                continue

            current_device = {
                "address": match["address"].lower(),
                "name": match["name"].strip() or "Unknown",
                "id": match["id"].lower(),
                "driver": None,
                "class_name": match["class_name"].strip(),
                "class_id": match["class_id"].lower(),
            }
            devices.append(current_device)

        elif current_device is not None:
            details = line.strip()
            if details.startswith("Kernel driver in use:"):
                current_device["driver"] = details.split(":", 1)[1].strip() or None
            elif subsystem := PCI_SUBSYSTEM_PATTERN.fullmatch(details):
                current_device["subsystem_name"] = subsystem["name"].strip()
                current_device["subsystem_id"] = subsystem["id"].lower()

    return devices


def parse_usb_devices(raw_output, *, strict=False):
    devices = []

    for line_number, line in enumerate(raw_output.splitlines(), start=1):
        line = line.strip()
        match = USB_DEVICE_PATTERN.fullmatch(line)
        if match is None:
            if strict and USB_DEVICE_PREFIX.match(line):
                raise DeviceScanError(f"Could not read the USB device on line {line_number}.")
            continue

        devices.append({
            "bus": match["bus"],
            "device": match["device"],
            "id": match["id"].lower(),
            "name": (match["name"] or "").strip() or "Unknown",
        })

    return devices


def enrich_devices(devices, device_type):
    usb_details = read_usb_details() if device_type == "USB" and devices else {}
    database_info = get_devices_info((device["id"] for device in devices), device_type)
    for device, info in zip(devices, database_info):
        device["manufacturer"] = info["manufacturer"] or "Unknown"
        device["type"] = info["type"]

        has_database_name = info["name"] not in (None, "", "Unknown")
        if has_database_name:
            device["name"] = info["name"]
        elif not device.get("name"):
            device["name"] = "Unknown"

        if device_type == "USB":
            bus = device.get("bus", "").zfill(3)
            number = device.get("device", "").zfill(3)
            details = usb_details.get((bus, number, device["id"]), {})
            versions = details.get("driver_versions", {})
            device["driver"] = ", ".join(versions) or None
            device["driver_versions"] = versions
            device["driver_binding"] = details.get("driver_binding", "unknown")

            manufacturer = details.get("manufacturer", "")
            if device["manufacturer"] == "Unknown" and manufacturer:
                device["manufacturer"] = manufacturer

            if not has_database_name:
                missing_names = {
                    "unknown", manufacturer.casefold(), device["manufacturer"].casefold()
                }
                if device["name"].casefold() in missing_names and details.get("name"):
                    device["name"] = details["name"]
        elif device_type == "PCI" and device.get("address"):
            driver, version, binding = read_pci_driver(device["address"], device.get("driver"))
            device["driver"] = driver
            device["driver_version"] = version
            device["driver_binding"] = binding

        if device_type == "PCI" and device.get("class_name"):
            manufacturer = device["manufacturer"].casefold()
            generic_names = {"unknown", "device", f"{manufacturer} device"}
            if device["name"].casefold() in generic_names:
                device["name"] = device["class_name"]

    return devices


def collect_devices(device_type, scan, parse):
    """Scan and enrich devices, distinguishing unreadable output from an empty list."""
    raw_output = scan()
    devices = parse(raw_output, strict=True)
    if raw_output.strip() and not devices:
        raise DeviceScanError("Could not read the device list from the command output.")
    return enrich_devices(devices, device_type)
