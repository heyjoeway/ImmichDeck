"""A stand-in Immich 3 server. Behaves the way a real 3.4.3 server did in the proof."""
import base64
import email
import email.policy
import hashlib
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NEEDS = {
    ("GET", "/albums"): "album.read", ("PUT", "/albums/assets"): "albumAsset.create",
    ("POST", "/search/metadata"): "asset.read", ("POST", "/assets"): "asset.upload",
    ("POST", "/assets/bulk-upload-check"): "asset.upload", ("GET", "/users/me"): "user.read",
}


class FakeImmich:
    def __init__(self):
        self.version = {"major": 3, "minor": 4, "patch": 3}
        self.password_login = True
        self.users = {"me@example.com": ("secret password", "user-1"), "other@example.com": ("other password", "user-2")}
        self.keys: dict[str, dict] = {}  # {secret: {name, permissions, user}}
        self.sessions: dict[str, str] = {}
        self.assets: dict[str, dict] = {}
        self.album_list: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.fail: dict[tuple[str, str], int] = {}  # answer these calls with an error
        self.drop: set[tuple[str, str]] = set()  # do the work, then hang up without answering
        self.page_size = 1000
        self.on_upload = lambda: None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        self.base = self.address + "/api"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # --- Set-up for tests

    def key(self, user="user-1", permissions=("album.read", "albumAsset.create", "asset.read", "asset.upload", "user.read")):
        secret = uuid.uuid4().hex
        self.keys[secret] = {"name": "test", "permissions": list(permissions), "user": user}
        return secret

    def album(self, name, role="owner", user="user-1") -> dict:
        album = {"id": str(uuid.uuid4()), "name": name}
        self.album_list[album["id"]] = {"name": name, "users": {user: role}, "assets": []}
        return album

    def add(self, filename, content=b"", owner="user-1", trashed=False) -> str:
        asset = str(uuid.uuid4())
        self.assets[asset] = {"filename": filename, "sha1": hashlib.sha1(content or filename.encode()).hexdigest(),
                              "owner": owner, "trashed": trashed, "content": content}
        return asset

    def named(self, filename) -> dict:
        found = [{"id": k, **a} for k, a in self.assets.items() if a["filename"] == filename]
        assert len(found) == 1, f"{len(found)} copies of {filename}"
        return found[0]

    def uploads(self) -> int:
        return self.calls.count(("POST", "/assets"))

    # --- The API

    def answer(self, method, path, headers, body):
        """Returns (status, answer)."""
        json_body = json.loads(body) if body and headers.get_content_type() == "application/json" else {}
        if (method, path) == ("GET", "/server/version"):
            return 200, self.version
        if (method, path) == ("GET", "/server/features"):
            return 200, {"passwordLogin": self.password_login}
        if (method, path) == ("POST", "/auth/login"):
            password, user = self.users.get(json_body["email"], (None, None))
            if password != json_body["password"]:
                return 401, {"message": "Incorrect email or password"}
            token = uuid.uuid4().hex
            self.sessions[token] = user
            return 201, {"accessToken": token, "userId": user}

        token = headers.get("Authorization", "").removeprefix("Bearer ")
        if token in self.sessions:
            user = self.sessions[token]
            if (method, path) == ("POST", "/api-keys"):
                secret = uuid.uuid4().hex
                self.keys[secret] = {**json_body, "user": user}
                return 201, {"secret": secret, "apiKey": {"id": "key-1"}}
            if (method, path) == ("POST", "/auth/logout"):
                del self.sessions[token]
                return 200, {"successful": True}
        key = self.keys.get(headers.get("x-api-key"))
        if not key:
            return 401, {"message": "Invalid API key"}
        user, needed = key["user"], NEEDS.get((method, path))
        if needed and needed not in key["permissions"]:
            return 403, {"message": f"Missing required permission: {needed}"}
        if (method, path) == ("GET", "/api-keys/me"):
            return 200, {"permissions": key["permissions"]}
        if (method, path) == ("GET", "/users/me"):
            return 200, {"id": user}
        if (method, path) == ("GET", "/albums"):
            return 200, [{"id": k, "albumName": a["name"], "assetCount": len(a["assets"]),
                          "albumUsers": [{"user": {"id": u}, "role": r} for u, r in a["users"].items()]}
                         for k, a in self.album_list.items() if user in a["users"]]
        if (method, path) == ("PUT", "/albums/assets"):
            return self.add_to_albums(json_body)
        if (method, path) == ("POST", "/search/metadata"):
            return self.search(json_body)
        if (method, path) == ("POST", "/assets/bulk-upload-check"):
            return 200, {"results": [self.check(user, a) for a in json_body["assets"]]}
        if (method, path) == ("POST", "/assets"):
            return self.upload(user, headers, body)
        return 404, {"message": f"Cannot {method} {path}"}

    def search(self, query):
        # Partners' items are included, as on a real server.
        found = [(k, a) for k, a in self.assets.items()
                 if query["originalFileName"].replace("_", "") in a["filename"].replace("_", "")
                 and (query.get("withDeleted") or not a["trashed"])]
        size = min(query["size"], self.page_size)
        page = found[(query["page"] - 1) * size:query["page"] * size]
        return 200, {"assets": {"nextPage": str(query["page"] + 1) if query["page"] * size < len(found) else None, "items": [
            {"id": k, "originalFileName": a["filename"], "ownerId": a["owner"], "isTrashed": a["trashed"],
             "checksum": base64.b64encode(bytes.fromhex(a["sha1"])).decode()} for k, a in page]}}

    def by_checksum(self, user, sha1):
        return next((k for k, a in self.assets.items() if a["owner"] == user and a["sha1"] == sha1), None)

    def check(self, user, item):
        asset = self.by_checksum(user, item["checksum"])
        if not asset:
            return {"id": item["id"], "action": "accept"}
        return {"id": item["id"], "action": "reject", "reason": "duplicate", "assetId": asset,
                "isTrashed": self.assets[asset]["trashed"]}

    def upload(self, user, headers, body):
        if asset := self.by_checksum(user, headers.get("x-immich-checksum")):
            return 200, {"id": asset, "status": "duplicate"}
        message = email.message_from_bytes(b"Content-Type: " + headers["Content-Type"].encode() + b"\r\n\r\n" + body,
                                           policy=email.policy.HTTP)
        parts = {p.get_param("name", header="content-disposition"): p for p in message.iter_parts()}
        if set(parts) != {"fileCreatedAt", "fileModifiedAt", "sidecarData", "assetData"}:
            return 400, {"message": ["unexpected fields"]}
        content = parts["assetData"].get_payload(decode=True)
        asset = self.add(parts["assetData"].get_filename(), content, user)
        self.assets[asset]["sidecar"] = parts["sidecarData"].get_payload(decode=True).decode()
        self.assets[asset]["taken"] = parts["fileCreatedAt"].get_payload(decode=True).decode()
        self.on_upload()
        return 201, {"id": asset, "status": "created"}

    def add_to_albums(self, body):
        new = [(a, i) for a in body["albumIds"] for i in body["assetIds"] if i not in self.album_list[a]["assets"]]
        for album, asset in new:
            self.album_list[album]["assets"].append(asset)
        return 200, {"success": bool(new)} if new else {"success": False, "error": "duplicate"}

    def handler(fake):
        class Handler(BaseHTTPRequestHandler):
            def handle_request(self):
                call = self.command, self.path.removeprefix("/api")
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fake.calls.append(call)
                status = fake.fail.get(call)
                status, answer = (status, {"message": "Failed on purpose"}) if status \
                    else fake.answer(*call, self.headers, body)
                if call in fake.drop:
                    self.close_connection = True
                    return
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = handle_request

            def log_message(self, *args):
                pass
        return Handler
