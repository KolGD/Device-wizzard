import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core import device_scanner


class DeviceScannerTests(unittest.TestCase):
    def test_pci_scan_distinguishes_bound_unbound_and_unknown_driver(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            devices = root / "devices"
            bound = devices / "0000:00:17.0"
            bound.mkdir(parents=True)
            (devices / "0000:00:1f.0").mkdir()

            driver = root / "ahci"
            (driver / "module").mkdir(parents=True)
            (driver / "module" / "version").write_text("3.0\n")
            (bound / "driver").symlink_to(driver)

            with patch.object(device_scanner, "PCI_SYSFS_PATH", devices):
                read = device_scanner.read_pci_driver
                self.assertEqual(read("00:17.0", None), ("ahci", "3.0", "bound"))
                self.assertEqual(read("00:1f.0", None), (None, None, "unbound"))
                self.assertEqual(read("00:1f.1", None), (None, None, "unknown"))
                self.assertEqual(read("00:1f.1", "lpc_ich"), ("lpc_ich", None, "bound"))

    def test_usb_composite_device_reports_each_driver_and_its_optional_version(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            devices = root / "devices"
            device = devices / "1-2"
            device.mkdir(parents=True)
            (device / "busnum").write_text("1\n")
            (device / "devnum").write_text("9\n")
            (device / "idVendor").write_text("1234\n")
            (device / "idProduct").write_text("abcd\n")
            (device / "product").write_text("USB Camera\n")

            camera_driver = root / "uvcvideo"
            module = camera_driver / "module"
            module.mkdir(parents=True)
            (module / "version").write_text("1.1.1\n")
            audio_driver = root / "snd-usb-audio"
            audio_driver.mkdir()

            for index, driver in enumerate((camera_driver, camera_driver, audio_driver, None)):
                interface = device / f"1-2:1.{index}"
                interface.mkdir()
                if driver is not None:
                    (interface / "driver").symlink_to(driver)

            with patch.object(device_scanner, "USB_SYSFS_PATH", devices):
                result = device_scanner.read_usb_details()

        self.assertEqual(result, {("001", "009", "1234:abcd"): {
            "manufacturer": "",
            "name": "USB Camera",
            "driver_versions": {"snd-usb-audio": None, "uvcvideo": "1.1.1"},
            "driver_binding": "partial",
        }})

    def test_scans_return_output_and_force_stable_locale(self):
        for scan, command in (
            (device_scanner.scan_pci_devices, ["lspci", "-nn", "-k"]),
            (device_scanner.scan_usb_devices, ["lsusb"]),
        ):
            with self.subTest(command=command):
                result = subprocess.CompletedProcess(command, 0, stdout="device output\n", stderr="")
                with patch.object(device_scanner.subprocess, "run", return_value=result) as run:
                    self.assertEqual(scan(), "device output\n")

                args, kwargs = run.call_args
                self.assertEqual(args[0], command)
                self.assertEqual(kwargs["env"]["LC_ALL"], "C")
                self.assertGreater(kwargs["timeout"], 0)

    def test_nonzero_exit_surfaces_stderr_as_scan_error(self):
        result = subprocess.CompletedProcess(["lsusb"], 1, stdout="", stderr="unable to initialize libusb")
        with (
            patch.object(device_scanner.subprocess, "run", return_value=result),
            patch.object(device_scanner, "read_usb_details", return_value={}),
        ):
            with self.assertRaisesRegex(device_scanner.DeviceScanError, "libusb"):
                device_scanner.scan_usb_devices()

    def test_usb_scan_uses_kernel_listing_when_lsusb_is_unavailable(self):
        details = {
            ("002", "003", "1234:abcd"): {"name": ""},
            ("001", "002", "1234:abce"): {"name": "USB\nCamera"},
        }
        with (
            patch.object(device_scanner.subprocess, "run", side_effect=FileNotFoundError("lsusb")),
            patch.object(device_scanner, "read_usb_details", return_value=details),
        ):
            output = device_scanner.scan_usb_devices()

        self.assertEqual(output, (
            "Bus 001 Device 002: ID 1234:abce USB Camera\n"
            "Bus 002 Device 003: ID 1234:abcd\n"
        ))

    def test_missing_command_timeout_and_os_errors_are_scan_errors(self):
        for error in (
            FileNotFoundError("lspci"),
            subprocess.TimeoutExpired(["lspci"], 10),
            OSError("cannot execute command"),
        ):
            with self.subTest(error=type(error).__name__):
                with patch.object(device_scanner.subprocess, "run", side_effect=error):
                    with self.assertRaises(device_scanner.DeviceScanError):
                        device_scanner.scan_pci_devices()


if __name__ == "__main__":
    unittest.main()
