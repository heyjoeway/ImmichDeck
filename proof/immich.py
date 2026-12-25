"""The few Immich calls the plugin needs, using only Python's standard library."""
import json
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PERMISSIONS = ["album.read", "asset.read", "asset.upload", "albumAsset.create"]


class ImmichError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"{message} (HTTP {status})")
        self.status = status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses redirects, so a password or key can't be passed on to another address."""
    def redirect_request(self, *args):
        return None


class Immich:
    def __init__(self, address: str):
        address = address.strip().rstrip("/").removesuffix("/api")
        if "://" not in address:
            address = "https://" + address
        # Only this first call, which carries no secrets, follows redirects.
        with urllib.request.urlopen(f"{address}/api/server/version", timeout=15) as response:
            self.version = json.load(response)
            self.base = response.url.removesuffix("/server/version")
        self.opener = urllib.request.build_opener(NoRedirect)
        self.auth = {}

    @property
    def encrypted(self) -> bool:
        return self.base.startswith("https://")

    def request(self, method: str, path: str, data=None, headers=None, auth=None, timeout=60):
        request = urllib.request.Request(self.base + path, data, {
            "Accept": "application/json", **(self.auth if auth is None else auth), **(headers or {})}, method=method)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as error:
            try:
                message = json.loads(error.read()).get("message", error.reason)
            except (ValueError, AttributeError):
                message = error.reason
            raise ImmichError(error.code, str(message)) from None
        return json.loads(body) if body else None

    def json(self, method: str, path: str, body=None, **options):
        data = None if body is None else json.dumps(body).encode()
        return self.request(method, path, data, {"Content-Type": "application/json"} if data else None, **options)

    def find(self, text: str, owner: str) -> dict[str, dict]:
        """{filename: asset} for the owner's items, trash included."""
        found, page = {}, 1
        while page:
            result = self.json("POST", "/search/metadata", {
                "originalFileName": text, "withDeleted": True, "size": 1000, "page": int(page)})["assets"]
            for asset in result["items"]:
                # Immich also returns items from partners who share their timeline.
                if asset["ownerId"] == owner and text in asset["originalFileName"]:
                    found[asset["originalFileName"]] = asset
            page = result["nextPage"]
        return found

    def upload(self, path: Path, filename: str, taken: str, sidecar: str, sha1: str) -> dict:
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
            with path.open("rb") as file:
                while block := file.read(1024 * 1024):
                    yield block
            yield after

        return self.request("POST", "/assets", body(), {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(before) + path.stat().st_size + len(after)),
            "x-immich-checksum": sha1}, timeout=600)
