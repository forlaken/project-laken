"""Google sign-in: verify Google ID tokens and keep the signed-in user in a signed session cookie."""

from collections.abc import Callable

from pydantic import BaseModel


class User(BaseModel):
    id: str
    email: str | None = None
    name: str | None = None


LOCAL_USER = User(id="local", name="Local user")

TokenVerifier = Callable[[str], User]


def google_verifier(client_id: str) -> TokenVerifier:
    from google.auth.transport import requests
    from google.oauth2 import id_token

    transport = requests.Request()

    def verify(credential: str) -> User:
        info = id_token.verify_oauth2_token(credential, transport, client_id)
        return User(id=f"google:{info['sub']}", email=info.get("email"), name=info.get("name"))

    return verify
