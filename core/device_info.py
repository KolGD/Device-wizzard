PCI_DATABASE_PATHS = (
    "/usr/share/hwdata/pci.ids",
    "/usr/share/misc/pci.ids",
    "/var/lib/pciutils/pci.ids",
)

USB_DATABASE_PATHS = (
    "/usr/share/hwdata/usb.ids",
    "/usr/share/misc/usb.ids",
    "/var/lib/usbutils/usb.ids",
)


def _split_device_id(device_id):
    """Return normalized vendor/product IDs, or empty strings for invalid IDs."""
    if not isinstance(device_id, str):
        return "", ""

    parts = [part.strip().lower() for part in device_id.split(":")]
    if len(parts) != 2:
        return "", ""

    for part in parts:
        if len(part) != 4 or any(char not in "0123456789abcdef" for char in part):
            return "", ""

    return parts[0], parts[1]


def get_vendor_id(device_id):
    vendor_id, _ = _split_device_id(device_id)
    return vendor_id


def _read_database(database_paths):
    """Use the first readable local database; missing databases are optional."""
    for database_path in database_paths:
        try:
            with open(database_path, "r", encoding="utf-8", errors="replace") as file:
                return file.readlines()
        except OSError:
            continue

    return []


def _find_many_names(ids, database_paths):
    wanted = {(vendor, product) for vendor, product in ids if vendor}
    vendors_left = {vendor for vendor, _ in wanted}
    vendors = {}
    products = {}
    current_vendor = None
    if not vendors_left:
        return vendors, products

    for line in _read_database(database_paths):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if not line[0].isspace():
            if not vendors_left:
                break
            parts = stripped.split(None, 1)
            current_vendor = parts[0].lower()
            if current_vendor in vendors_left and len(parts) == 2:
                vendors[current_vendor] = parts[1]
                vendors_left.remove(current_vendor)
            else:
                current_vendor = None
        elif current_vendor and line.startswith("\t") and not line.startswith("\t\t"):
            parts = stripped.split(None, 1)
            key = current_vendor, parts[0].lower()
            if key in wanted and len(parts) == 2:
                products.setdefault(key, parts[1])

    return vendors, products


def _find_names(device_id, database_paths):
    key = _split_device_id(device_id)
    vendors, products = _find_many_names([key], database_paths)
    return vendors.get(key[0], "Unknown"), products.get(key, "Unknown")


def find_vendor_name(device_id, database_path):
    manufacturer, _ = _find_names(device_id, (database_path,))
    return manufacturer


def get_vendor_name(device_id):
    manufacturer, _ = _find_names(device_id, PCI_DATABASE_PATHS)
    return manufacturer


def get_usb_vendor_name(device_id):
    manufacturer, _ = _find_names(device_id, USB_DATABASE_PATHS)
    return manufacturer


def get_pci_device_name(device_id):
    _, name = _find_names(device_id, PCI_DATABASE_PATHS)
    return name


def get_usb_device_name(device_id):
    _, name = _find_names(device_id, USB_DATABASE_PATHS)
    return name


def get_device_info(device_id, device_type):
    return get_devices_info([device_id], device_type)[0]


def get_devices_info(device_ids, device_type):
    """Look up all requested devices in order using one read of the ID database."""
    if device_type == "PCI":
        database_paths = PCI_DATABASE_PATHS
    elif device_type == "USB":
        database_paths = USB_DATABASE_PATHS
    else:
        database_paths = ()

    device_ids = list(device_ids)
    keys = [_split_device_id(device_id) for device_id in device_ids]
    vendors, products = _find_many_names(keys, database_paths)
    return [
        {
            "id": device_id,
            "manufacturer": vendors.get(key[0], "Unknown"),
            "name": products.get(key, "Unknown"),
            "type": device_type,
        }
        for device_id, key in zip(device_ids, keys)
    ]
