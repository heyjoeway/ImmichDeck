"""The few Immich calls the plugin needs, using only Python's standard library."""
import base64
import http.client
import json
import os
import ssl
import urllib.error
import urllib.request
import uuid
from pathlib import Path

PERMISSIONS = ["album.read", "albumAsset.create", "asset.read", "asset.upload", "user.read"]
TESTED_MAJOR = 3
CERTIFICATES = ["/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/cert.pem"]


class ImmichError(Exception):
    """Immich answered, but refused. The message is shown to the user."""


class KeyProblem(ImmichError):
    """The API key was rejected or can't do something it needs to."""


class Unreachable(Exception):
    """There was no usable answer, which says nothing about any item."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses redirects, so a password or key can't be passed on to another address."""
    def redirect_request(self, *args):
        return None


def trusted_certificates() -> ssl.SSLContext:
    context = ssl.create_default_context()
    # Decky's Python looks for certificates in a folder that Fedora and SteamOS don't have.
    if path := next(filter(os.path.exists, CERTIFICATES), None):
        context.load_verify_locations(path)
    return context


class Immich:
    def __init__(self, base: str, key: str | None = None):
        self.base = base
        self.auth = {"x-api-key": key} if key else {}
        self.https = urllib.request.HTTPSHandler(context=trusted_certificates())

    @classmethod
    def connect(cls, address: str) -> tuple["Immich", dict]:
        """Finds the server behind an address the user typed. Returns (client, version)."""
        address = address.strip().rstrip("/").removesuffix("/api")
        choices = [address] if "://" in address else [f"https://{address}", f"http://{address}"]
        problem = None
        for choice in choices:
            client = cls(f"{choice}/api")
            # Only this first call, which carries no secrets, follows redirects.
            try:
                response = client.open(urllib.request.Request(client.base + "/server/version"), 15, client.https)
                break
            except ValueError:
                raise ImmichError("That isn't a valid address.") from None
            except Unreachable as error:
                problem = problem or error
        else:
            raise problem
        client.base = response.url.removesuffix("/server/version")
        try:
            version = {k: json.loads(response.body)[k] for k in ("major", "minor", "patch")}
        except (ValueError, KeyError, TypeError):
            raise ImmichError("There's no Immich server at that address.") from None
        return client, version

    def open(self, request, timeout, *handlers):
        """Sends a request and returns the answer with its body, turning failures into ours."""
        try:
            with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
                response.body = response.read()
                return response
        except urllib.error.HTTPError as error:
            try:
                message = json.loads(error.read())["message"]
            except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException):
                message = error.reason
            message = ", ".join(map(str, message)) if isinstance(message, list) else str(message)
            if error.code in (502, 503, 504):
                raise Unreachable(f"Immich isn't running there ({message}).") from None
            if error.code in (401, 403):
                raise KeyProblem(message) from None
            raise ImmichError(f"{message} (error {error.code})") from None
        except urllib.error.URLError as error:
            if isinstance(error.reason, ssl.SSLCertVerificationError):
                raise Unreachable("The server's HTTPS certificate isn't trusted by this device.") from None
            raise Unreachable(f"Couldn't reach Immich: {error.reason}") from None
        except (OSError, http.client.HTTPException) as error:
            raise Unreachable(f"Lost the connection to Immich: {error or type(error).__name__}") from None

    def call(self, method: str, path: str, body=None, auth=None, data=None, headers=None, timeout=60):
        headers = {"Accept": "application/json", **(self.auth if auth is None else auth), **(headers or {})}
        if body is not None:
            data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
        request = urllib.request.Request(self.base + path, data, headers, method=method)
        answer = self.open(request, timeout, self.https, NoRedirect).body
        try:
            return json.loads(answer) if answer else None
        except ValueError:
            raise Unreachable("Something other than Immich answered.") from None

    # --- Signing in

    def create_key(self, email: str, password: str, name: str) -> str:
        """Swaps a password for a limited key. Neither the password nor the session is kept."""
        if not self.call("GET", "/server/features")["passwordLogin"]:
            raise ImmichError("This server has password sign-in turned off. Paste an API key instead.")
        try:
            login = self.call("POST", "/auth/login", {"email": email, "password": password}, auth={})
        except KeyProblem:
            raise ImmichError("Immich didn't accept that email and password.") from None
        session = {"Authorization": f"Bearer {login['accessToken']}"}
        try:
            return self.call("POST", "/api-keys", {"name": name, "permissions": PERMISSIONS}, auth=session)["secret"]
        finally:
            try:
                self.call("POST", "/auth/logout", auth=session)
            except (ImmichError, Unreachable):
                pass  # the session expires by itself, and the key may already exist

    def check_key(self):
        """Raises KeyProblem unless the key works and has every permission."""
        try:
            granted = self.call("GET", "/api-keys/me")["permissions"]
        except KeyProblem:
            raise KeyProblem("Immich rejected the API key. Sign in again.") from None
        missing = [p for p in PERMISSIONS if p not in granted and "all" not in granted]
        if missing:
            raise KeyProblem(f"The API key is missing permissions: {', '.join(missing)}")

    def user_id(self) -> str:
        return self.call("GET", "/users/me")["id"]

    # --- Finding

    def find(self, text: str, owner: str) -> dict[str, dict]:
        """{filename: {id, trashed, sha1}} for the owner's items, trash included."""
        found, page = {}, 1
        while page:
            result = self.call("POST", "/search/metadata", {
                "originalFileName": text, "withDeleted": True, "size": 1000, "page": int(page)})["assets"]
            for asset in result["items"]:
                name = asset["originalFileName"]
                # Immich also returns items from partners who share their timeline.
                if asset["ownerId"] != owner or not name.startswith(text):
                    continue
                # If a name exists twice, the copy that isn't in the trash counts.
                if name not in found or found[name]["trashed"]:
                    found[name] = {"id": asset["id"], "trashed": asset["isTrashed"],
                                   "sha1": base64.b64decode(asset["checksum"]).hex()}
            page = result["nextPage"]
        return found

    def find_files(self, checksums: list[str]) -> dict[str, dict]:
        """{sha1: {id, trashed}} for the files that Immich has, whatever they are called."""
        found, unique = {}, list(dict.fromkeys(checksums))
        for start in range(0, len(unique), 1000):
            batch = [{"id": sha1, "checksum": sha1} for sha1 in unique[start:start + 1000]]
            for result in self.call("POST", "/assets/bulk-upload-check", {"assets": batch})["results"]:
                if result.get("assetId"):
                    found[result["id"]] = {"id": result["assetId"], "trashed": result.get("isTrashed", False)}
        return found

    def albums(self, user: str) -> list[dict]:
        """The albums that the user can add to."""
        return sorted(({"id": a["id"], "name": a["albumName"], "count": a["assetCount"]}
                       for a in self.call("GET", "/albums")
                       if any(u["user"]["id"] == user and u["role"] != "viewer" for u in a["albumUsers"])),
                      key=lambda a: a["name"].lower())

    # --- Importing

    def upload(self, path: Path, filename: str, taken: str, sidecar: str, sha1: str, progress=lambda sent: None) -> dict:
        """Returns {id, status}, where status is "created" or "duplicate"."""
        boundary = uuid.uuid4().hex

        def part(name, content_type=None, file=None):
            head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
            head += f'; filename="{file}"\r\nContent-Type: {content_type}' if file else ""
            return (head + "\r\n\r\n").encode()

        # Immich applies its optional "filename" field to the sidecar too and then rejects it,
        # so the names go in each file's own header instead.
        before = b"".join([
            part("fileCreatedAt"), taken.encode(), b"\r\n",
            part("fileModifiedAt"), taken.encode(), b"\r\n",
            part("sidecarData", "application/xml", filename + ".xmp"), sidecar.encode(), b"\r\n",
            part("assetData", "application/octet-stream", filename)])
        after = f"\r\n--{boundary}--\r\n".encode()

        def body():
            yield before
            sent = 0
            with path.open("rb") as file:
                while block := file.read(1024 * 1024):
                    progress(sent)
                    yield block
                    sent += len(block)
            progress(sent)
            yield after

        return self.call("POST", "/assets", data=body(), timeout=300, headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(before) + path.stat().st_size + len(after)),
            "x-immich-checksum": sha1})

    def add_to_albums(self, asset: str, albums: list[str]):
        result = self.call("PUT", "/albums/assets", {"albumIds": albums, "assetIds": [asset]})
        if not result["success"] and result.get("error") != "duplicate":
            raise ImmichError(f"Immich couldn't add it to the album ({result.get('error')}).")
