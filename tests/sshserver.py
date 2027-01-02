"""A small real SSH server for tests, so they exercise the actual `ssh` and `scp` programs."""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

import paramiko

Reply = tuple[str, str, int]
Handler = Callable[[str], Reply]


def _default_handler(command: str) -> Reply:
    return f"ran: {command}\n", "", 0


class _Files(paramiko.SFTPServerInterface):
    """Serves one folder over SFTP, which is what `scp` uses."""

    root: Path

    def _local(self, path: str) -> Path:
        return self.root / self.canonicalize(path).lstrip("/")

    def canonicalize(self, path: str) -> str:
        return os.path.normpath("/" + path).replace("\\", "/").replace("//", "/")

    def stat(self, path: str):
        try:
            return paramiko.SFTPAttributes.from_stat(self._local(path).stat())
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)

    lstat = stat

    def chattr(self, path: str, attr) -> int:
        return paramiko.SFTP_OK

    def open(self, path: str, flags: int, attr):
        local = self._local(path)
        writing = flags & (os.O_WRONLY | os.O_RDWR)
        try:
            stream = local.open("wb" if writing else "rb")
        except OSError as error:
            return paramiko.SFTPServer.convert_errno(error.errno)
        handle = paramiko.SFTPHandle(flags)
        if writing:
            handle.writefile = stream
        else:
            handle.readfile = stream
        handle.stat = lambda: paramiko.SFTPAttributes.from_stat(local.stat())
        handle.chattr = lambda attr: paramiko.SFTP_OK
        return handle


class _SFTPServer(paramiko.SFTPServer):
    def finish_subsystem(self) -> None:
        # Real servers report success at the end, and `scp` fails without it.
        self.sock.send_exit_status(0)
        super().finish_subsystem()


class _Session(paramiko.ServerInterface):
    def __init__(self, server: SSHServer) -> None:
        self.server = server

    def get_allowed_auths(self, username: str) -> str:
        return "publickey,password"

    def check_auth_password(self, username: str, password: str) -> int:
        self.server.password_attempts.append(password)
        ok = username == self.server.username and password == self.server.password
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def check_auth_publickey(self, username: str, key: paramiko.PKey) -> int:
        ok = username == self.server.username and key in self.server.authorized_keys
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def check_channel_request(self, kind: str, chanid: int) -> int:
        return paramiko.OPEN_SUCCEEDED

    def check_channel_pty_request(self, *args) -> bool:
        return True

    def check_channel_shell_request(self, channel: paramiko.Channel) -> bool:
        return self._reply(channel, "<shell>")

    def check_channel_exec_request(self, channel: paramiko.Channel, command: bytes) -> bool:
        return self._reply(channel, command.decode())

    def _reply(self, channel: paramiko.Channel, command: str) -> bool:
        self.server.commands.append(command)

        def run() -> None:
            time.sleep(0.05)  # Let the "request accepted" reply go out first.
            out, err, code = self.server.handler(command)
            channel.sendall(out.encode())
            channel.sendall_stderr(err.encode())
            channel.send_exit_status(code)
            channel.close()

        threading.Thread(target=run, daemon=True).start()
        return True


class SSHServer:
    def __init__(self, files: Path, host_key: paramiko.PKey | None = None) -> None:
        self.username = "deploy"
        self.password = "correct horse"
        self.authorized_keys: list[paramiko.PKey] = []
        self.password_attempts: list[str] = []
        self.commands: list[str] = []
        self.handler: Handler = _default_handler
        self.host_key = host_key or paramiko.RSAKey.generate(2048)
        self._files = type("Files", (_Files,), {"root": files})
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._socket.getsockname()[1]
        # Look for close() often: Linux keeps accepting if a socket closes during accept().
        self._socket.settimeout(0.05)
        self._closing = threading.Event()
        self._transports: list[paramiko.Transport] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._closing.is_set():
            try:
                client, _ = self._socket.accept()
            except TimeoutError:
                continue
            client.setblocking(True)
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client: socket.socket) -> None:
        transport = paramiko.Transport(client)
        transport.add_server_key(self.host_key)
        transport.set_subsystem_handler("sftp", _SFTPServer, self._files)
        self._transports.append(transport)
        try:
            transport.start_server(server=_Session(self))
        except (paramiko.SSHException, EOFError, OSError):
            transport.close()

    def close(self) -> None:
        self._closing.set()
        self._thread.join()
        self._socket.close()
        for transport in self._transports:
            transport.close()
