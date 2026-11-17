"""One connection to an ECU: requests with their answers, and what the ECU sends on its own.

A background thread does all the reading. Answers to requests are handed to whoever asked;
packets the firmware sends unasked (live values, real-time state) go to whoever subscribed.
The framing and the USB link itself are the flasher's (ftflash.packet, ftflash.usb), which
are checked byte for byte against FuelTech's code there.
"""
import queue
import threading
import time

from . import _paths                                                # noqa: F401  (makes ftflash importable)
from ftflash import packet                                          # noqa: E402
from ftflash.transport import TransportError                        # noqa: E402

EP_OUT, EP_IN = 0x01, 0x81
WRITE_CHUNK = 128                       # FT Manager never writes more per USB transfer
ACK, NACK = 0x06, 0x15
ERROR_PARAMETER_NOT_FOUND = 3

# Device.CommandType
STATUS, REALTIME, BROADCAST, BROADCAST_CONFIG, ENABLE_BROADCAST, STARTUP = 0, 262, 267, 268, 271, 272
READ_RAM, READ_MEMORY = 512, 768
SEND_RAM_EEPROM, START_WRITE, END_WRITE = 514, 520, 521        # write one parameter to memory and flash; around a whole tune
SEND_RAM = 513                                                 # write one parameter to working memory alone
READ_HASH = 528                         # the SHA-224 hash of what each of a few parameters of one map slot holds (ReadParamsHash)
UNSOLICITED = {256, REALTIME, BROADCAST, 270, STARTUP, 1024, 1285}      # never the answer to a request

T_REPLY = 0.2                           # FT Manager's wait for an answer (TIMEOUTDATA)
T_WRITTEN = 1.0                         # the wait for the answer to a write, before it is sent a second time
T_HASH = 0.6                            # FT Manager's wait for the answer to a request for hashes (TIMEOUTHASH)


class Link:
    def __init__(self, transport, poll_ms=50):
        self.transport = transport
        self.poll_ms = poll_ms
        self.error = None               # text of the last link failure, None while the link works
        self._handlers = {}
        self._answers = queue.Queue()
        self._asking = threading.Lock()
        self._writing = threading.Lock()        # nothing is written while the connection is being reopened
        self._running = False
        self._thread = None
        self._sink = None               # while set: everything the unit sends goes there, and none of it is read as packets

    # ---- life cycle --------------------------------------------------------------------------

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._read_forever, name="fttune-link", daemon=True)
        self._thread.start()
        return self

    def close(self):
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        try:
            getattr(self.transport, "shutdown", self.transport.close)()
        except TransportError:
            pass

    # ---- what the unit sends on its own --------------------------------------------------------

    def on(self, command, handler):
        """Call ``handler(packet)`` on the reading thread for every unasked packet of this kind."""
        self._handlers[command] = handler

    def _read_forever(self):
        buffer = bytearray()
        while self._running:
            try:
                data = self.transport.read(EP_IN, self.poll_ms)
            except TransportError as exc:
                self.error = str(exc)
                buffer = bytearray()
                time.sleep(0.5)
                with self._writing:
                    try:
                        self.transport.recover()
                    except TransportError:
                        pass
                continue
            if not data:
                continue
            self.error = None
            sink = self._sink
            if sink is not None:                # a stream that is not packets (the oscilloscope's)
                try:
                    sink(bytes(buffer) + bytes(data))
                except Exception:               # whatever the taker makes of it, the reading goes on
                    pass
                del buffer[:]
                continue
            buffer += data
            for p in packet.extract(buffer):
                handler = self._handlers.get(p.command)
                if handler is not None:
                    handler(p)
                elif p.command not in UNSOLICITED:
                    self._answers.put(p)

    # ---- requests ------------------------------------------------------------------------------

    def send(self, raw):
        with self._writing:
            for offset in range(0, len(raw), WRITE_CHUNK):
                self.transport.write(EP_OUT, raw[offset:offset + WRITE_CHUNK], 1000)

    def request(self, raw, command, timeout_s=T_REPLY, attempts=3, taken=None, first_s=None):
        """Send one request; return the answering packet, or None after ``attempts`` tries without one.

        ``taken(packet)``: whether an answer of this command is this request's (an answer names what was asked
        for where the ECU's answers do: a parameter, an address). One that is not is an earlier request's, come
        late: it is dropped and the waiting goes on, so that the answers do not fall one behind the requests.
        ``first_s``: how long the first try waits, where that is to be longer than the others (a write, which is
        not to be sent twice because its answer took a moment)."""
        with self._asking:
            return self._ask(raw, command, timeout_s, attempts, taken, first_s)

    def _ask(self, raw, command, timeout_s, attempts, taken=None, first_s=None):
        for attempt in range(attempts):
            self._drop_waiting()                    # an answer nobody is waiting for any more
            try:
                self.send(raw)
            except TransportError as exc:
                self.error = str(exc)
                time.sleep(timeout_s)
                continue
            answer = self._wait(command, taken, first_s if attempt == 0 and first_s is not None else timeout_s)
            if answer is not None:
                if attempt and taken is None:
                    # Sent more than once, and the answers do not say which request they are for: the ECU may
                    # answer each. What is still on its way gets the time to arrive and is dropped here, and is
                    # not taken for the next request's answer.
                    self._wait(command, lambda late: False, min(timeout_s, T_REPLY))
                return answer
        return None

    def _drop_waiting(self):
        while True:
            try:
                self._answers.get_nowait()
            except queue.Empty:
                return

    def _wait(self, command, taken, seconds):
        """The first answer of this command that is this request's, within ``seconds``; None if none came."""
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                answer = self._answers.get(timeout=remaining)
            except queue.Empty:
                return None
            if answer.command == command and (taken is None or taken(answer)):
                return answer

    def stream(self, start, stop, command, seconds, sink):
        """Have the ECU send something that is not packets for a while: ``start`` is acknowledged, then all it
        sends goes to ``sink(bytes)`` for ``seconds``, then ``stop`` ends that and is acknowledged too. Nothing
        else is asked of the ECU meanwhile. Returns (the answer to start, the answer to stop), None where there
        was none; the stream is taken only if start was acknowledged.

        The waits are FT Manager's for its oscilloscope: one second for the start, five for the stop, which is
        asked for up to three times, because an ECU left in such a mode answers nothing else.
        """
        with self._asking:
            started = self._ask(start, command, 5 * T_REPLY, 1)
            if started is None or started.payload[:1] != bytes([ACK]):
                return started, None
            self._sink = sink
            try:
                time.sleep(seconds)
            finally:
                self._sink = None
                stopped = self._ask(stop, command, 25 * T_REPLY, 3)
            return started, stopped
