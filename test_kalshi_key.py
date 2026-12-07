"""kalshi_key.py: the key id travels with the key, and Ed25519 keys sign (Jack 2026-12-07: "rotate
Kalshi API key. i have new one saved ... make sure clean handover with no lost quoting time / breakage
on reporting" -- the new key is Ed25519, every bot signed RSA-PSS, and 22 bots fall back to the old
key id hardcoded in public source). Throwaway keys in a temp dir only: the box's key files, its HKCU
and the process env are never read."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
import base64
import importlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

import kalshi_key

OLD = "c0ffee00-0000-4000-8000-000000000001"
NEW = "5ca1ab1e-aaaa-4bbb-8ccc-dddddddddddd"
OTHER = "0badf00d-1111-4222-8333-444444444444"
ENV_DROP = ("KALSHI_PRIVATE_KEY", "KALSHI_PRIVATE_KEY_B64", "KALSHI_PRIVATE_KEY_PATH",
            "IMM_KALSHI_PRIVATE_KEY_PATH", "IMM_B_KALSHI_PRIVATE_KEY_PATH", "KALSHI_API_KEY_ID",
            "IMM_KALSHI_API_KEY_ID", "KALSHI_API_KEY")


def pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def with_id(key_id: str, key, crlf: bool = False) -> bytes:
    b = f"Kalshi-Key-Id: {key_id}\n".encode() + pem(key)
    return b.replace(b"\n", b"\r\n") if crlf else b


def load(blob: bytes):
    return serialization.load_pem_private_key(blob, password=None)


ED_A = ed25519.Ed25519PrivateKey.generate()
ED_B = ed25519.Ed25519PrivateKey.generate()
RSA_A = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="kalshikey_")
        self.addCleanup(shutil.rmtree, self.d, True)
        env = {k: v for k, v in os.environ.items() if k not in ENV_DROP}
        for p in (mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(kalshi_key, "HERE", self.d),
                  mock.patch.object(kalshi_key, "LOCAL_KEY_DEFAULT", os.path.join(self.d, "dl", "Lisa_Kalshi.txt")),
                  mock.patch.object(kalshi_key, "_user_env", lambda name: None)):
            p.start()
            self.addCleanup(p.stop)
        cwd = os.getcwd()
        os.chdir(self.d)
        self.addCleanup(os.chdir, cwd)
        kalshi_key._file_cache.clear()
        kalshi_key._pub_cache.clear()

    def write(self, name: str, blob: bytes) -> str:
        p = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(blob)
        return p


class NamedId(Base):
    def test_the_line_before_the_pem_names_the_id(self):
        self.assertEqual(kalshi_key.named_id(with_id(NEW.upper(), ED_A)), NEW)
        self.assertEqual(kalshi_key.named_id(with_id(NEW, ED_A, crlf=True)), NEW)
        self.assertIsNone(kalshi_key.named_id(pem(ED_A)))
        self.assertIsNone(kalshi_key.named_id(b""))
        self.assertIsNone(kalshi_key.named_id(None))
        # only before the block, and only a whole uuid
        self.assertIsNone(kalshi_key.named_id(pem(ED_A) + f"Kalshi-Key-Id: {NEW}\n".encode()))
        self.assertIsNone(kalshi_key.named_id(b"Kalshi-Key-Id: not-a-uuid\n" + pem(ED_A)))

    def test_a_named_file_still_loads_as_a_key(self):
        for k in (ED_A, RSA_A):
            self.assertEqual(kalshi_key.public_der(load(with_id(NEW, k))), kalshi_key.public_der(k))
            self.assertEqual(kalshi_key.public_der(load(with_id(NEW, k, crlf=True))), kalshi_key.public_der(k))


class KeyIdFor(Base):
    def test_the_key_files_own_id_wins_over_the_callers(self):
        path = self.write("keys/new.txt", with_id(NEW, ED_A))
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = path
        with open(path, "rb") as fh:
            key = load(fh.read())          # as every bot loads it
        self.assertEqual(kalshi_key.key_id_for(key, OLD), NEW)

    def test_a_file_that_names_no_id_keeps_the_callers(self):
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = self.write("keys/old.txt", pem(RSA_A))
        self.assertEqual(kalshi_key.key_id_for(RSA_A, OLD), OLD)

    def test_another_keys_id_is_never_lent(self):
        # the file names NEW for ED_A: a process holding ED_B keeps its own id
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = self.write("keys/new.txt", with_id(NEW, ED_A))
        self.assertEqual(kalshi_key.key_id_for(ED_B, OLD), OLD)

    def test_rsa_keys_can_name_their_id_too(self):
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = self.write("k.txt", with_id(OTHER, RSA_A))
        self.assertEqual(kalshi_key.key_id_for(RSA_A, OLD), OTHER)

    def test_a_key_in_the_env_as_pem_text_or_base64(self):
        os.environ["KALSHI_PRIVATE_KEY"] = with_id(NEW, ED_A).decode()
        self.assertEqual(kalshi_key.key_id_for(ED_A, OLD), NEW)
        os.environ["KALSHI_PRIVATE_KEY"] = base64.b64encode(with_id(NEW, ED_A)).decode()
        self.assertEqual(kalshi_key.key_id_for(ED_A, OLD), NEW)
        del os.environ["KALSHI_PRIVATE_KEY"]
        os.environ["KALSHI_PRIVATE_KEY_B64"] = base64.b64encode(with_id(OTHER, ED_B)).decode()
        self.assertEqual(kalshi_key.key_id_for(ED_B, OLD), OTHER)

    def test_the_github_workflows_files_in_the_working_directory(self):
        # "echo $KALSHI_PRIVATE_KEY > Lisa_Kalshi.txt" / "> kalshi_private_key.pem", no path env
        self.write("Lisa_Kalshi.txt", with_id(NEW, ED_A))
        self.assertEqual(kalshi_key.key_id_for(ED_A, OLD), NEW)
        self.write("kalshi_private_key.pem", with_id(OTHER, ED_B))
        self.assertEqual(kalshi_key.key_id_for(ED_B, OLD), OTHER)

    def test_the_box_default_and_the_imm_paths_and_hkcu(self):
        self.write("dl/Lisa_Kalshi.txt", with_id(NEW, ED_A))      # the Downloads copy
        self.assertEqual(kalshi_key.key_id_for(ED_A, OLD), NEW)
        os.environ["IMM_B_KALSHI_PRIVATE_KEY_PATH"] = self.write("b/key.txt", with_id(OTHER, ED_B))
        self.assertEqual(kalshi_key.key_id_for(ED_B, OLD), OTHER)
        del os.environ["IMM_B_KALSHI_PRIVATE_KEY_PATH"]
        kalshi_key._file_cache.clear()
        hk = {"IMM_KALSHI_PRIVATE_KEY_PATH": os.path.join(self.d, "b", "key.txt")}
        with mock.patch.object(kalshi_key, "_user_env", lambda name: hk.get(name)):
            self.assertEqual(kalshi_key.key_id_for(ED_B, OLD), OTHER)

    def test_a_swapped_file_is_read_again(self):
        path = self.write("k.txt", pem(ED_A))
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = path
        self.assertEqual(kalshi_key.key_id_for(ED_A, OLD), OLD)
        tmp = self.write("k.txt.tmp", with_id(NEW, ED_A))
        os.replace(tmp, path)
        st = os.stat(path)
        os.utime(path, (st.st_atime, st.st_mtime + 5))
        self.assertEqual(kalshi_key.key_id_for(ED_A, OLD), NEW)

    def test_not_a_key_reads_nothing(self):
        def boom(*a, **k):
            raise AssertionError("read a key source for a test double")
        with mock.patch.object(kalshi_key, "_named_blobs", boom):
            self.assertEqual(kalshi_key.key_id_for(mock.Mock(), OLD), OLD)
            self.assertEqual(kalshi_key.key_id_for(None, OLD), OLD)

    def test_never_raises(self):
        with mock.patch.object(kalshi_key, "_named_blobs", side_effect=OSError("disk")):
            self.assertEqual(kalshi_key.key_id_for(ED_A, OLD), OLD)


class Sign(Base):
    def test_ed25519_signs_the_message_as_it_is(self):
        sig = base64.b64decode(kalshi_key.sign(ED_A, "123GET/trade-api/v2/portfolio/balance"))
        ED_A.public_key().verify(sig, b"123GET/trade-api/v2/portfolio/balance")
        self.assertEqual(kalshi_key.key_type(ED_A), "ed25519")

    def test_rsa_signs_pss_sha256(self):
        sig = base64.b64decode(kalshi_key.sign(RSA_A, "x"))
        RSA_A.public_key().verify(sig, b"x", padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                                          salt_length=padding.PSS.DIGEST_LENGTH),
                                  hashes.SHA256())
        self.assertEqual((kalshi_key.key_type(RSA_A), kalshi_key.key_type(mock.Mock())), ("rsa", "other"))


class SharedClient(Base):
    def client(self, key, key_id=OLD):
        import KalshiClientsBaseV2ApiKey_FIXED as kc
        return kc.ExchangeClient(exchange_api_base="https://example.invalid/trade-api/v2",
                                 key_id=key_id, private_key=key)

    def test_a_new_key_signs_with_its_own_id_and_ed25519(self):
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = self.write("k.txt", with_id(NEW, ED_A))
        c = self.client(load(with_id(NEW, ED_A)))
        self.assertEqual(c.key_id, NEW)
        h = c.request_headers("GET", "/portfolio/balance?x=1")
        self.assertEqual(h["KALSHI-ACCESS-KEY"], NEW)
        ED_A.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]),
                                 (h["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/v2/portfolio/balance").encode())
        # the websocket handshake signs through the same method
        ED_A.public_key().verify(base64.b64decode(c.sign_pss_text("1GET/trade-api/ws/v2")), b"1GET/trade-api/ws/v2")

    def test_the_old_rsa_key_is_unchanged(self):
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = self.write("k.txt", pem(RSA_A))
        c = self.client(RSA_A)
        self.assertEqual(c.key_id, OLD)
        h = c.request_headers("DELETE", "/portfolio/orders/abc")
        RSA_A.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]),
                                  (h["KALSHI-ACCESS-TIMESTAMP"] + "DELETE/trade-api/v2/portfolio/orders/abc").encode(),
                                  padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                              salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())

    def test_a_test_double_key_keeps_the_callers_id(self):
        self.assertEqual(self.client(mock.Mock()).key_id, OLD)


class OwnSigners(Base):
    def test_the_insider_monitor(self):
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = self.write("kalshi_private_key.pem", with_id(NEW, ED_A))
        sys.modules.pop("kalshi_insider_monitor", None)
        im = importlib.import_module("kalshi_insider_monitor")
        c = im.KalshiClient()
        self.assertEqual(c.api_key, NEW)
        ED_A.public_key().verify(base64.b64decode(c._sign_request("GET", "/trade-api/v2/markets", "7")),
                                 b"7GET/trade-api/v2/markets")

    def test_the_temp_shadow_signer(self):
        os.environ["KALSHI_PRIVATE_KEY_PATH"] = self.write("k.txt", with_id(NEW, ED_A))
        if "temp_shadow_common" not in sys.modules:
            # its data root is read at import: never the live recording (test_temp_shadow_collector's sandbox)
            os.environ["TEMP_SHADOW_DATA"] = os.path.join(self.d, "shadow")
        import temp_shadow_collector as tsc
        s = tsc.Signer()
        h = s.headers("GET", "/trade-api/ws/v2")
        self.assertEqual(h["KALSHI-ACCESS-KEY"], NEW)
        ED_A.public_key().verify(base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"]),
                                 (h["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/ws/v2").encode())


if __name__ == "__main__":
    unittest.main()
