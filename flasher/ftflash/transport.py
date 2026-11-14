"""What the command layer needs from a USB link.

Endpoints: 0x01/0x81 carry normal traffic, 0x02/0x82 talk to the USB bridge chip itself
(boot pins, bridge status).
"""


class TransportError(Exception):
    """The USB link failed (device unplugged, pipe error, ...)."""


class Transport:
    def write(self, endpoint, data, timeout_ms=1000):
        """Send one bulk OUT transfer. Raises TransportError if it does not go through."""
        raise NotImplementedError

    def read(self, endpoint, timeout_ms):
        """Receive one bulk IN transfer; b'' if nothing arrives within the timeout."""
        raise NotImplementedError

    def reopen(self):
        """Drop and re-establish the connection (the device may have re-enumerated)."""
        raise NotImplementedError

    def recover(self):
        """After a failed transfer: try briefly to get the connection back. May raise TransportError."""
        self.reopen()

    def reset_device(self):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError
