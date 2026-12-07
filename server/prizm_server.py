"""Local Colopl Prizm room server.

:7888  plain relay -> :7889 TLS terminator (self-signed cert for 10.0.2.2)

Wire format (confirmed from il2cpp disassembly):
  Handshake frame:
      [TcpPacketType=1:1][OpCode:1][PayloadLength:int32 LE][payload]
  Single frame (2 = untracked, 3 = tracked):
      [TcpPacketType:1][seq:int16 LE][ack:int16 LE]
      [OpCode:1][PayloadLength:int32 LE][payload]

  OpReliableHelloRequest (2) payload:
      proto:1  reconnect:1  lastReceived:int16  bodyLen:int16  body(JWT)
  OpReliableHelloResponse (3) payload:
      status:1  tokenLen:int16  token(JSON)  messageLen:int16  message
  OpUserMessage (7) / OpFallbackUserMessage (10) payload:
      serviceId:int16  payloadSize:int32  payload(msgpack)
  OpPing (1) payload:
      length:int32(=8)  time(8 bytes, echoed back for RTT)
"""
import base64
import json
import os
import socket
import ssl
import struct
import threading
import time
import uuid
import custom_battle
import network_config as net

try:
    import msgpack
    HAVE_MSGPACK = True
except Exception:  # pragma: no cover - msgpack ships with the mock server
    HAVE_MSGPACK = False

PUBLIC_PORT = net.PRIZM_TCP_PORT
TLS_PORT = 7889
HERE = os.path.dirname(os.path.abspath(__file__))
# Frames above this are refused before buffering, so a peer on the LAN cannot
# make the reader grow without bound.  Real Prizm messages are far smaller.
MAX_PAYLOAD = 1 << 22
# Same limits as lobby/lan_room_server.TLSListener: a stalled handshake or a
# silent client must not pin a thread.  Clients send Prizm pings (op 1) while
# connected, and the LAN lobby already runs real sessions with this timeout.
HANDSHAKE_TIMEOUT = 10
SESSION_TIMEOUT = 30
RELAY_TIMEOUT = 60

CERT = os.path.join(HERE, "certs", "prizm.crt")
KEY = os.path.join(HERE, "certs", "prizm.key")

PLAYER_ID = 1000001

# RPC envelope (verified from RpcClient.OnReceiveCommand / Request.Success):
#   data = [cmd:int16 LE][status:int16 LE][requestId:int16 LE][msgpack body]
# status 1 = OK (Request.Success), anything else = RpcError.
RPC_STATUS_OK = 1
RPC_STATUS_ERROR = 2

_log_lock = threading.Lock()


def b64url_decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def decode_jwt(token):
    """Return the JWT payload dict (no signature verification)."""
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return {}
        return json.loads(b64url_decode(parts[1]))
    except Exception:
        return {}


def log(msg):
    stamp = time.strftime("%H:%M:%S")
    with _log_lock:
        print(f"[prizm {stamp}] {msg}", flush=True)


def hexdump(data, limit=512):
    data = data[:limit]
    for off in range(0, len(data), 16):
        chunk = data[off:off + 16]
        hexs = " ".join(f"{b:02x}" for b in chunk)
        text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        print(f"    {off:04x}  {hexs:<47}  {text}", flush=True)
    if len(data) == limit:
        print(f"    ... (truncated at {limit})", flush=True)


OP_NAMES = {
    0: "Unknown", 1: "Ping", 2: "ReliableHelloRequest",
    3: "ReliableHelloResponse", 4: "UnreliableHelloRequest",
    5: "UnreliableHelloResponse", 6: "Alert", 7: "UserMessage",
    8: "ProtocolFallbackRequest", 9: "ProtocolFallbackResponse",
    10: "FallbackUserMessage", 11: "SessionClose",
}


class FrameReader:
    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()

    def _need(self, n):
        while len(self.buf) < n:
            d = self.sock.recv(65536)
            if not d:
                raise EOFError
            self.buf += d

    def read_frame(self):
        self._need(1)
        t = self.buf[0]
        if t == 1:
            self._need(6)
            op = self.buf[1]
            ln = struct.unpack_from("<i", self.buf, 2)[0]
            hdr, seq, ack = 6, None, None
        elif t in (2, 3):
            self._need(10)
            seq, ack = struct.unpack_from("<hh", self.buf, 1)
            op = self.buf[5]
            ln = struct.unpack_from("<i", self.buf, 6)[0]
            hdr = 10
        else:
            raise ValueError(f"unknown TcpPacketType {t} (stream: {bytes(self.buf[:16]).hex()})")
        if ln < 0 or ln > MAX_PAYLOAD:
            raise ValueError(f"bad payload length {ln}")
        self._need(hdr + ln)
        payload = bytes(self.buf[hdr:hdr + ln])
        del self.buf[:hdr + ln]
        return t, op, seq, ack, payload


def build_frame(t, op, payload, seq=0, ack=0):
    if t == 1:
        return bytes([1, op]) + struct.pack("<i", len(payload)) + payload
    return (bytes([t]) + struct.pack("<hh", seq, ack) +
            bytes([op]) + struct.pack("<i", len(payload)) + payload)


class PrizmSession:
    def __init__(self, sock, addr):
        self.sock = sock
        self.addr = addr
        self.session_id = uuid.uuid4().hex
        self.send_seq = 0
        self.last_client_seq = 0
        self.authed = False
        self.user_id = ""
        self.room_props = {}
        self.custom_match_id = ""
        self.match_rule_id = 0
        self.is_leader = False
        self.is_battle_ready = False
        self.matching_sequence_started = False

    def send(self, t, op, payload, ack=None):
        if t == 3:
            seq = self.send_seq & 0x7FFF
            self.send_seq += 1
        else:
            seq = 0
        a = self.last_client_seq if ack is None else ack
        data = build_frame(t, op, payload, seq, a & 0x7FFF)
        self.sock.sendall(data)
        log(f"TX {len(data)}B type={t} op={OP_NAMES.get(op, op)} seq={seq} ack={a & 0x7FFF}")

    # ---- handlers -------------------------------------------------
    def on_handshake(self, payload):
        if len(payload) < 6:
            log(f"short hello payload {payload.hex()}")
            return
        proto, reconnect = payload[0], payload[1]
        last_recv = struct.unpack_from("<h", payload, 2)[0]
        body_len = struct.unpack_from("<H", payload, 4)[0]
        body = payload[6:6 + body_len]
        log(f"HELLO proto={proto} reconnect={reconnect} lastReceived={last_recv} jwt={len(body)}B")
        jwt = decode_jwt(body.decode("utf-8", "replace"))
        log(f"HELLO jwt sid={jwt.get('sid')} room={jwt.get('room')}")
        props = {}
        if jwt.get("props"):
            try:
                props = json.loads(b64url_decode(jwt["props"]))
            except Exception as e:
                log(f"HELLO props decode failed: {e!r}")
        if props:
            self.room_props = props
            self.user_id = props.get("userId") or ""
            self.custom_match_id = props.get("customMatchId") or ""
            self.is_leader = bool(props.get("isLeader"))
            rule = props.get("matchRuleId")
            if isinstance(rule, int):
                self.match_rule_id = rule
            log("HELLO props " + json.dumps(props, ensure_ascii=False))
        token = {
            "session_id": self.session_id,
            "player_id": PLAYER_ID,
            "encryption": False,
            "mac_key": "",
            "aes_key": "",
            "iv": "",
            "fallback": 0,
            "last_received": -1,
        }
        tok = json.dumps(token, separators=(",", ":")).encode()
        payload_out = bytes([0]) + struct.pack("<H", len(tok)) + tok + struct.pack("<H", 0)
        self.send(1, 3, payload_out)
        self.authed = True
        log(f"HELLO OK session={self.session_id} player={PLAYER_ID}")

    def on_ping(self, t, payload, seq, ack):
        # echo the payload back; TimeAt lets the client compute the RTT
        self.send(t, 1, payload)

    def on_fallback_request(self, t, payload):
        # The client asks to open the unreliable (UDP) side channel.  We do
        # not run a UDP endpoint yet, so hand back a token but let the UDP
        # handshake itself fail; the client then falls back to TCP.
        length = struct.unpack_from("<h", payload, 0)[0] if len(payload) >= 2 else 0
        log(f"FALLBACK request body={length}B -> OK (unreliable token)")
        token = {"session_id": self.session_id, "player_id": PLAYER_ID}
        tok = json.dumps(token, separators=(",", ":")).encode()
        out = bytes([0]) + struct.pack("<H", len(tok)) + tok + struct.pack("<H", 0)
        self.send(t, 9, out)

    def send_rpc(self, t, op, service_id, cmd, request_id, status, body=b""):
        data = struct.pack("<HHH", cmd & 0xFFFF, status & 0xFFFF,
                           request_id & 0xFFFF) + body
        payload = struct.pack("<hi", service_id, len(data)) + data
        self.send(t, op, payload)

    def send_notification(self, service_id, cmd, body):
        data = struct.pack("<H", cmd) + body
        self.send(3, 7, struct.pack("<hi", service_id, len(data)) + data)

    # ---- custom match (Prizm service 401) --------------------------
    def _self_player_entry(self):
        # CustomMatchPlayerInfo {1: PlayerInfo, 2: Team, 3: IsBattleReady,
        # 4: IsVotedForRematch}; PlayerInfo {1: PlayerId raw int32,
        # 2: UserId string}
        player_info = {1: PLAYER_ID, 2: self.user_id}
        return {1: player_info, 2: 0, 3: self.is_battle_ready, 4: False}

    def on_custom_match_rpc(self, t, op, cmd, request_id, body):
        if cmd == 4001:  # JoinCustomMatchAfterCreate
            try:
                rules = custom_battle.available_room_rules()
                if not rules:
                    raise ValueError("no playable local custom rules")
                rule = rules[0]
            except (OSError, ValueError) as e:
                log(f"RPC JoinCustomMatchAfterCreate req={request_id}: {e}")
                self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK,
                              msgpack.packb({1: [], 2: {1: False}, 3: 1, 4: False},
                                            use_bin_type=True))
                return
            self.match_rule_id = rule
            # JoinCustomMatchAfterCreateResponse {1: Players[],
            # 2: OptionalInt64 MatchRuleId, 3: Error, 4: IsPlayerInfoOpen}
            response = {
                1: [self._self_player_entry()],
                2: {1: True, 2: rule},
                3: 0,
                4: True,
            }
            packed = msgpack.packb(response, use_bin_type=True) if HAVE_MSGPACK else b"\x80"
            log(f"RPC JoinCustomMatchAfterCreate req={request_id} -> OK "
                f"rule={rule} user={self.user_id} body={packed.hex()}")
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, packed)
            return
        if cmd == 4035:  # ChangeCustomMatchMatchRule
            error = 6 if not self.is_leader else 0
            if error == 0:
                try:
                    request = msgpack.unpackb(body, raw=False, strict_map_key=False)
                    rule = request[1]
                    if type(rule) is not int or not self.match_rule_id:
                        raise ValueError("invalid rule or room is not joined")
                    custom_battle.room_rule(rule)
                    if rule != self.match_rule_id:
                        custom_battle.clear_room_start(self.session_id)
                    self.match_rule_id = rule
                except (OSError, ValueError, KeyError, TypeError, msgpack.UnpackException) as e:
                    log(f"RPC ChangeCustomMatchMatchRule req={request_id}: {e}")
                    error = 1
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK,
                          msgpack.packb({1: error}, use_bin_type=True))
            if error == 0:
                self.send_notification(401, 4036, msgpack.packb({1: rule}, use_bin_type=True))
                log(f"RPC ChangeCustomMatchMatchRule req={request_id} rule={rule} -> OK")
            return
        if cmd == 4051:  # StartMatchingSequenceForCustomMatch
            if not HAVE_MSGPACK:
                log("RPC StartMatchingSequenceForCustomMatch: msgpack unavailable")
                return
            try:
                request = msgpack.unpackb(body, raw=False, strict_map_key=False)
                rule = request[1]
                teams = [request[key] for key in (2, 3, 4)]
                if (not isinstance(rule, int) or isinstance(rule, bool) or
                        any(not isinstance(team, list) for team in teams)):
                    raise ValueError("invalid rule or team lists")
            except (ValueError, KeyError, TypeError, msgpack.UnpackException) as e:
                log(f"RPC StartMatchingSequenceForCustomMatch: invalid request: {e}")
                return
            error = 0 if self.is_leader and self.is_battle_ready else (6 if not self.is_leader else 9)
            if error == 0:
                try:
                    custom_battle.room_rule(rule)
                    if rule != self.match_rule_id:
                        error = 10  # MatchRuleSwitched
                    elif not custom_battle.publish_room_start(self.session_id, rule):
                        error = 12  # Another local session is starting a battle.
                except (OSError, ValueError, KeyError) as e:
                    log(f"RPC StartMatchingSequenceForCustomMatch req={request_id}: {e}")
                    error = 1
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK,
                          msgpack.packb({1: error}, use_bin_type=True))
            if error == 0:
                self.matching_sequence_started = True
                self.send_notification(401, 4052, msgpack.packb({1: rule}, use_bin_type=True))
            log(f"RPC StartMatchingSequenceForCustomMatch req={request_id} rule={rule} error={error}")
            return
        if cmd == 4053:  # StartMatchingForCustomMatch
            if not HAVE_MSGPACK:
                log("RPC StartMatchingForCustomMatch: msgpack unavailable")
                return
            try:
                request = msgpack.unpackb(body, raw=False, strict_map_key=False)
                if not isinstance(request, dict):
                    raise ValueError("expected a map")
            except (ValueError, TypeError, msgpack.UnpackException) as e:
                log(f"RPC StartMatchingForCustomMatch: invalid request: {e}")
                return
            # Do not claim a match has started without a battle server.
            # Return the game's API error instead of leaving the request hanging.
            error = 1
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK,
                          msgpack.packb({1: error}, use_bin_type=True))
            log(f"RPC StartMatchingForCustomMatch req={request_id}: battle backend unavailable")
            return
        if cmd == 4043:  # VoteRematchForCustomMatch
            if not HAVE_MSGPACK:
                log("RPC VoteRematchForCustomMatch: msgpack unavailable")
                return
            try:
                request = msgpack.unpackb(body, raw=False, strict_map_key=False)
                vote = request[1]
                if not isinstance(vote, int) or isinstance(vote, bool):
                    raise ValueError("VoteType must be an integer")
            except (ValueError, KeyError, TypeError, msgpack.UnpackException) as e:
                log(f"RPC VoteRematchForCustomMatch: invalid request: {e}")
                return
            # Single local player: accept the vote and report no error.
            # VoteRematchForCustomMatchResponse {1: Error, 2: ErrorMessage}
            packed = msgpack.packb({1: 0}, use_bin_type=True)
            log(f"RPC VoteRematchForCustomMatch req={request_id} type={vote}")
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, packed)
            return
        if cmd == 4011:  # LeaveCustomMatch
            # LeaveCustomMatchRequest {1: PlayerName}
            # LeaveCustomMatchResponse {1: Error}
            custom_battle.clear_room_start(self.session_id)
            self.match_rule_id = 0
            self.is_battle_ready = False
            packed = msgpack.packb({1: 0}, use_bin_type=True)
            log(f"RPC LeaveCustomMatch req={request_id} body={body.hex()}")
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, packed)
            return
        if cmd == 4041:  # ChangeBattleReadyForCustomMatch
            if not HAVE_MSGPACK:
                log("RPC ChangeBattleReadyForCustomMatch: msgpack unavailable")
                return
            try:
                request = msgpack.unpackb(body, raw=False, strict_map_key=False)
                ready = request[1]
                if not isinstance(ready, bool):
                    raise ValueError("IsBattleReady must be a boolean")
            except (ValueError, KeyError, TypeError, msgpack.UnpackException) as e:
                log(f"RPC ChangeBattleReadyForCustomMatch: invalid request: {e}")
                return
            self.is_battle_ready = ready
            packed = msgpack.packb({1: 0}, use_bin_type=True)
            log(f"RPC ChangeBattleReadyForCustomMatch req={request_id} ready={ready}")
            self.send_rpc(t, op, 401, cmd, request_id, RPC_STATUS_OK, packed)
            return
        log(f"RPC service=401 cmd={cmd} req={request_id} body={body.hex()} (no handler)")

    def on_user_message(self, t, op, payload):
        if len(payload) < 6:
            log(f"short user message {payload.hex()}")
            return
        service_id = struct.unpack_from("<h", payload, 0)[0]
        size = struct.unpack_from("<i", payload, 2)[0]
        data = payload[6:6 + size]
        log(f"USER type={t} op={OP_NAMES.get(op, op)} service={service_id} size={size}")
        hexdump(data, 512)
        if len(data) < 4:
            return
        cmd, request_id = struct.unpack_from("<HH", data, 0)
        body = data[4:]
        log(f"RPC cmd={cmd} requestId={request_id} bodyLen={len(body)}")
        try:
            if service_id == 401:
                self.on_custom_match_rpc(t, op, cmd, request_id, body)
        except Exception as e:
            log(f"RPC handler error service={service_id} cmd={cmd}: {e!r}")

    def run(self):
        reader = FrameReader(self.sock)
        try:
            while True:
                t, op, seq, ack, payload = reader.read_frame()
                if seq is not None:
                    self.last_client_seq = seq
                log(f"RX type={t} op={OP_NAMES.get(op, op)} seq={seq} ack={ack} len={len(payload)}")
                if op == 2:
                    self.on_handshake(payload)
                elif op == 1:
                    self.on_ping(t, payload, seq, ack)
                elif op == 8:
                    self.on_fallback_request(t, payload)
                elif op in (7, 10):
                    self.on_user_message(t, op, payload)
                else:
                    hexdump(payload, 256)
        except EOFError:
            log(f"client closed {self.addr}")
        except Exception as e:
            log(f"session error {self.addr}: {e!r}")
        finally:
            try:
                custom_battle.clear_room_start(self.session_id)
            except (OSError, ValueError, KeyError) as e:
                log(f"custom room cleanup failed: {e}")
            try:
                self.sock.close()
            except Exception:
                pass


def tls_handle(conn, addr):
    try:
        conn.settimeout(HANDSHAKE_TIMEOUT)
        tls = tls_context().wrap_socket(conn, server_side=True)
    except Exception as e:
        log(f"TLS handshake failed: {e!r}")
        try:
            conn.close()
        except Exception:
            pass
        return
    log(f"TLS ok {tls.version()} {tls.cipher()[0]} snid={tls.server_hostname}")
    tls.settimeout(SESSION_TIMEOUT)
    PrizmSession(tls, addr).run()


def relay_handle(client, addr):
    tag = f"{addr[0]}:{addr[1]}"
    try:
        upstream = socket.create_connection(("127.0.0.1", TLS_PORT), timeout=5)
        upstream.settimeout(RELAY_TIMEOUT)
        client.settimeout(RELAY_TIMEOUT)
    except Exception as e:
        log(f"relay {tag} upstream connect failed: {e!r}")
        client.close()
        return

    def pump(src, dst, name):
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except Exception:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except Exception:
                pass

    t1 = threading.Thread(target=pump, args=(client, upstream, "C->S"), daemon=True)
    t2 = threading.Thread(target=pump, args=(upstream, client, "S->C"), daemon=True)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    for s in (client, upstream):
        try:
            s.close()
        except Exception:
            pass


def _sni(sock, name, context):
    log(f"SNI {name!r}")
    return None


_CONTEXT = None


def tls_context():
    """Server TLS context, built on first use so importing needs no certificate."""
    global _CONTEXT
    if _CONTEXT is None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(CERT, KEY)
        context.sni_callback = _sni
        _CONTEXT = context
    return _CONTEXT


def serve(host, port, handler):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(16)
    log(f"listening {host}:{port} ({handler.__name__})")
    while True:
        conn, addr = srv.accept()
        threading.Thread(target=handler, args=(conn, addr), daemon=True).start()


def main():
    custom_battle.clear_room_start()
    threading.Thread(target=serve, args=("127.0.0.1", TLS_PORT, tls_handle), daemon=True).start()
    serve(net.BIND_HOST, PUBLIC_PORT, relay_handle)


if __name__ == "__main__":
    main()
