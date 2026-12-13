import unittest
from unittest.mock import patch

from core import device_parser
from core.device_scanner import DeviceScanError


class DeviceParserTests(unittest.TestCase):
    def test_pci_keeps_device_id_separate_from_class_and_revision(self):
        output = (
            "0000:00:02.0 VGA compatible controller [0300]: "
            "Intel Corporation Graphics [8086:1234] (rev 04)\n"
            "\tSubsystem: Lenovo Device [17AA:3D06]\n"
            "\tKernel driver in use: i915\n"
            "\tKernel modules: i915\n"
        )

        devices = device_parser.parse_pci_devices(output)

        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["address"], "0000:00:02.0")
        self.assertEqual(devices[0]["id"], "8086:1234")
        self.assertEqual(devices[0]["name"], "Intel Corporation Graphics")
        self.assertEqual(devices[0]["driver"], "i915")
        self.assertEqual(devices[0]["class_name"], "VGA compatible controller")
        self.assertEqual(devices[0]["class_id"], "0300")
        self.assertEqual(devices[0]["subsystem_name"], "Lenovo Device")
        self.assertEqual(devices[0]["subsystem_id"], "17aa:3d06")

    def test_malformed_pci_header_does_not_attach_its_driver_to_previous_device(self):
        output = (
            "00:02.0 VGA compatible controller [0300]: Graphics [8086:1234]\n"
            "unrecognized output\n"
            "\tKernel driver in use: wrong_driver\n"
            "00:14.0 USB controller [0c03]: USB controller [8086:5678]\n"
            "\tKernel driver in use: xhci_hcd\n"
        )

        devices = device_parser.parse_pci_devices(output)

        self.assertEqual(len(devices), 2)
        self.assertIsNone(devices[0]["driver"])
        self.assertEqual(devices[1]["driver"], "xhci_hcd")

    def test_usb_accepts_variable_whitespace_and_missing_name(self):
        output = (
            "Bus  001\tDevice 002:  ID 046d:c534 Logitech USB Receiver\n"
            "Bus 002 Device 003: ID 1234:abcd\n"
            "\ninvalid output\n"
            "Bus 002 Device 004: ID invalid Bad device\n"
        )

        devices = device_parser.parse_usb_devices(output)

        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0]["bus"], "001")
        self.assertEqual(devices[0]["device"], "002")
        self.assertEqual(devices[0]["id"], "046d:c534")
        self.assertEqual(devices[0]["name"], "Logitech USB Receiver")
        self.assertEqual(devices[1]["name"], "Unknown")

    def test_empty_scanner_output_is_safe(self):
        self.assertEqual(device_parser.parse_pci_devices("\n \n"), [])
        self.assertEqual(device_parser.parse_usb_devices("\n \n"), [])

    def test_scan_rejects_an_incomplete_device_list_but_ignores_diagnostics(self):
        for bus, parse, valid, broken in (
            (
                "PCI", device_parser.parse_pci_devices,
                "00:02.0 VGA compatible controller [0300]: Graphics [8086:1234]",
                "00:14.0 USB controller [0c03]: Missing device ID",
            ),
            (
                "USB", device_parser.parse_usb_devices,
                "Bus 001 Device 002: ID 046d:c534 USB Receiver",
                "Bus 001 Device 003: ID invalid",
            ),
        ):
            with self.subTest(bus=bus):
                output = f"{valid}\nA diagnostic line\n"
                devices = device_parser.collect_devices(bus, lambda: output, parse)
                self.assertEqual(len(devices), 1)

                output += f"{broken}\n"
                with self.assertRaisesRegex(DeviceScanError, f"{bus} device on line 3"):
                    device_parser.collect_devices(bus, lambda: output, parse)

    def test_enrichment_preserves_original_name_when_lookup_has_no_name(self):
        for missing_name in ("Unknown", "", None):
            with self.subTest(name=missing_name):
                devices = [{"id": "046d:c534", "name": "Logitech USB Receiver"}]
                info = {
                    "id": "046d:c534",
                    "name": missing_name,
                    "manufacturer": "Logitech, Inc.",
                    "type": "USB",
                }
                with patch.object(device_parser, "get_devices_info", return_value=[info]):
                    result = device_parser.enrich_devices(devices, "USB")

                self.assertEqual(result[0]["name"], "Logitech USB Receiver")
                self.assertEqual(result[0]["manufacturer"], "Logitech, Inc.")
                self.assertEqual(result[0]["type"], "USB")

    def test_enrichment_uses_known_database_name(self):
        devices = [{"id": "8086:1234", "name": "Intel Corporation Device"}]
        info = {
            "id": "8086:1234",
            "name": "Example graphics controller",
            "manufacturer": "Intel Corporation",
            "type": "PCI",
        }
        with patch.object(device_parser, "get_devices_info", return_value=[info]):
            result = device_parser.enrich_devices(devices, "PCI")

        self.assertEqual(result[0]["name"], "Example graphics controller")

    def test_enrichment_fills_missing_usb_names_for_matching_device_only(self):
        devices = device_parser.parse_usb_devices(
            "Bus 001 Device 009: ID 1234:abcd Example Vendor\n"
            "Bus 001 Device 010: ID 1234:abce\n"
        )
        info = {"name": "Unknown", "manufacturer": "Unknown", "type": "USB"}
        details = {("001", "009", "1234:abcd"): {
            "name": "USB Camera",
            "manufacturer": "Example Vendor",
            "driver_versions": {"uvcvideo": "1.1.1"},
        }, ("001", "010", "1234:ffff"): {
            "name": "Other device",
            "manufacturer": "Other vendor",
            "driver_versions": {"usbhid": None},
        }}
        with (
            patch.object(device_parser, "get_devices_info", return_value=[info, info]),
            patch.object(device_parser, "read_usb_details", return_value=details),
        ):
            first, second = device_parser.enrich_devices(devices, "USB")

        self.assertEqual(first["name"], "USB Camera")
        self.assertEqual(first["manufacturer"], "Example Vendor")
        self.assertEqual(first["driver"], "uvcvideo")
        self.assertEqual(second["name"], "Unknown")
        self.assertEqual(second["manufacturer"], "Unknown")
        self.assertIsNone(second["driver"])

    def test_enrichment_uses_pci_class_when_no_model_is_known(self):
        output = "00:00.0 Host bridge [0600]: Intel Corporation Device [8086:462b]"
        devices = device_parser.parse_pci_devices(output)
        info = {"name": "Unknown", "manufacturer": "Intel Corporation", "type": "PCI"}
        with patch.object(device_parser, "get_devices_info", return_value=[info]):
            result = device_parser.enrich_devices(devices, "PCI")

        self.assertEqual(result[0]["name"], "Host bridge")


if __name__ == "__main__":
    unittest.main()
