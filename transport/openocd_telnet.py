import socket
import time
from dataclasses import dataclass
from typing import Optional


class OpenOcdError(RuntimeError):
    pass


@dataclass
class OpenOcdTelnet:
    host: str = "127.0.0.1"
    port: int = 4444
    timeout_s: float = 2.5
    persistent: bool = True

    _sock: Optional[socket.socket] = None

    def connect(self) -> None:
        if self._sock is not None:
            return
        try:
            s = socket.create_connection((self.host, self.port), timeout=self.timeout_s)
            s.settimeout(self.timeout_s)
            self._sock = s
            # OpenOCD telnet sometimes sends a banner. Drain quickly.
            self._drain_initial()
        except OSError as e:
            raise OpenOcdError(f"Failed to connect to OpenOCD at {self.host}:{self.port}: {e}") from e

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def _ensure(self) -> None:
        if self._sock is None:
            self.connect()

    def _drain_initial(self) -> None:
        if self._sock is None:
            return
        end = time.time() + 0.2
        data = b""
        while time.time() < end:
            try:
                chunk = self._sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            except socket.timeout:
                break

    def cmd(self, command: str) -> str:
        """
        Send one command and return the response text.
        Uses an explicit marker so we know when output is complete.
        """
        if not command.strip():
            return ""

        self._ensure()
        assert self._sock is not None

        marker = "__PY_DONE__"
        payload = f"{command.strip()}\n" f"echo {marker}\n"
        try:
            self._sock.sendall(payload.encode("utf-8"))
        except OSError as e:
            self.close()
            raise OpenOcdError(f"Send failed (connection dropped?): {e}") from e

        data = b""
        try:
            while True:
                chunk = self._sock.recv(4096)
                if not chunk:
                    # Connection closed
                    self.close()
                    raise OpenOcdError("OpenOCD closed the connection unexpectedly.")
                data += chunk
                if marker.encode("utf-8") in data:
                    break
        except socket.timeout as e:
            raise OpenOcdError(f"Timed out waiting for OpenOCD response to: {command}") from e

        text = data.decode("utf-8", errors="replace")
        # Strip marker line and any trailing prompt-ish content
        text = text.replace(marker, "").strip()

        return text

    # Convenience wrappers (these map directly to OpenOCD commands)
    def scan_chain(self) -> str:
        return self.cmd("scan_chain")

    def targets(self) -> str:
        return self.cmd("targets")

    def adapter_khz(self, khz: int) -> str:
        return self.cmd(f"adapter speed {khz}")

    def shutdown(self) -> str:
        # Note: this shuts down OpenOCD itself.
        return self.cmd("shutdown")
