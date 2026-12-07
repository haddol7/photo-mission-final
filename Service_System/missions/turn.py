import base64
import hmac
import time


def relay_server(url, secret, user_id):
    """Issue one coturn REST credential covering a single capture and ICE gathering."""
    username = f"{int(time.time()) + 600}:{user_id}"
    signature = hmac.digest(secret.encode(), username.encode(), "sha1")
    return {"urls": url, "username": username, "credential": base64.b64encode(signature).decode()}
