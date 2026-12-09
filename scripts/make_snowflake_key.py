"""Generate an RSA key pair for unattended Snowflake login.
Writes snowflake_zoho.p8 (PRIVATE - never commit) and prints the ALTER USER statement for Snowsight."""
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import base64
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
open("snowflake_zoho.p8", "wb").write(key.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
pub = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
print("Run this in Snowsight:\n")
print(f"ALTER USER KALASH.SHAH SET RSA_PUBLIC_KEY='{base64.b64encode(pub).decode()}';")
