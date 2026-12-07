"""Issue one ephemeral LAN server key. Only the local CA persists in WSL."""
import base64
import fcntl
import ipaddress
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


STATE = Path.home() / ".local/state/photo-mission-wifi/tls"
LAN_RANGES = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
PEM = serialization.Encoding.PEM


def private_pem(key):
    return key.private_bytes(PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def builder(name, key, issuer, expiry):
    now = datetime.now(timezone.utc)
    return (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(issuer).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(expiry)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False))


def create_ca():
    name = "Photo Mission WiFi Test CA"
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    certificate = (builder(name, key, issuer, datetime.now(timezone.utc) + timedelta(days=365))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                   .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                   .sign(key, hashes.SHA256()))
    return certificate, key


def load_ca():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = STATE / "authority.pem"
    with (STATE / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_file():
            pem = path.read_bytes()
            cert = x509.load_pem_x509_certificate(pem)
            key = serialization.load_pem_private_key(pem, password=None)
            if cert.not_valid_after_utc > datetime.now(timezone.utc) + timedelta(days=1):
                return cert, key
        cert, key = create_ca()
        with NamedTemporaryFile(dir=STATE, delete=False) as tmp:
            tmp.write(cert.public_bytes(PEM) + private_pem(key))
        os.replace(tmp.name, path)
        return cert, key


def issue(address):
    ip = ipaddress.IPv4Address(address)
    if not any(ip in network for network in LAN_RANGES):
        raise ValueError("A private LAN IPv4 address is required")
    ca, ca_key = load_ca()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    expiry = min(ca.not_valid_after_utc, datetime.now(timezone.utc) + timedelta(days=30))
    leaf = (builder(str(ip), key, ca.subject, expiry)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(True, False, True, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    return {
        "ca": base64.b64encode(ca.public_bytes(serialization.Encoding.DER)).decode("ascii"),
        "cert": leaf.public_bytes(PEM).decode("ascii"),
        "key": private_pem(key).decode("ascii"),
    }


if __name__ == "__main__":
    os.umask(0o077)
    if sys.stdout.isatty():
        sys.exit("This helper is for the Wi-Fi HTTPS launcher.")
    print(json.dumps(issue(sys.argv[1])))
