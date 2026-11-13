import os
import subprocess


SCAN_TIMEOUT = 10


class DeviceScanError(RuntimeError):
    """The device list could not be retrieved with a system command."""


def _run_scan(command):
    environment = os.environ.copy()
    environment["LC_ALL"] = "C"
    command_name = command[0]

    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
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
    return _run_scan(["lsusb"])
