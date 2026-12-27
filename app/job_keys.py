"""Creates the key pair for job tokens: `python -m app.job_keys PRIVATE_FILE PUBLIC_FILE`.

The backend signs with the private key. Nodes and training services receive the public key only.
Running it again keeps an existing key.
"""

import argparse
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("private_file", type=Path)
    parser.add_argument("public_file", type=Path)
    options = parser.parse_args()
    if not options.private_file.exists():
        options.private_file.touch(mode=0o600)
        options.private_file.write_bytes(
            Ed25519PrivateKey.generate().private_bytes(
                Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
            )
        )
    key = load_pem_private_key(options.private_file.read_bytes(), password=None)
    options.public_file.write_bytes(
        key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    )


if __name__ == "__main__":
    main()
