"""A small web page to upload PDFs, for example from a phone.

    python upload_page.py

It saves the files in the folder "papers" on this computer or Codespace.
Nothing is sent anywhere else. Stop it with Ctrl+C.
"""
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import NamedTemporaryFile
from urllib.parse import unquote

from pdf_reader import MAX_FILE_MB

FOLDER = "papers"
PORT = 8000
CHUNK = 1024 * 1024
LONGEST_NAME = 200  # bytes

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Upload research papers</title>
<style>
body { font: 17px/1.5 system-ui, sans-serif; max-width: 36rem; margin: 2rem auto;
       padding: 0 1rem; color: #1d2733; background: #fff; }
label { display: block; padding: 1.5rem 1rem; border: 2px dashed #5b7083;
        border-radius: 8px; }
input { display: block; margin-top: .75rem; font-size: 16px; max-width: 100%; }
li { overflow-wrap: anywhere; margin: .4rem 0; }
</style></head><body>
<h1>Upload research papers</h1>
<label>Choose one or more PDF files
<input type="file" id="files" accept="application/pdf,.pdf" multiple></label>
<ul id="list" aria-live="polite"></ul>
<p>When the files are saved, stop this page with Ctrl+C in the terminal and run
<code>python read_papers.py</code></p>
<script>
document.getElementById("files").addEventListener("change", async (event) => {
  const files = [...event.target.files];
  for (const file of files) {
    const item = document.createElement("li");
    item.textContent = file.name + ": uploading...";
    document.getElementById("list").append(item);
    try {
      const reply = await fetch("upload", { method: "POST", body: file,
        headers: { "X-File-Name": encodeURIComponent(file.name) } });
      item.textContent = file.name + ": " + (await reply.json()).message;
    } catch (error) {
      item.textContent = file.name + ": the upload failed. Please try again.";
    }
  }
  event.target.value = "";
});
</script></body></html>"""


def check_name(name):
    """Accept a plain file name only, so a file cannot land in another folder."""
    name = name.strip()
    if (not name or name.startswith(".") or any(c in name for c in '/\\:')
            or not name.isprintable() or len(name.encode()) > LONGEST_NAME):
        return None, "this file name cannot be used. Please rename the file"
    if not name.lower().endswith(".pdf"):
        return None, "not saved, because this is not a PDF"
    return name, None


def same_content(path_a, path_b):
    digests = []
    for path in (path_a, path_b):
        with open(path, "rb") as file:
            digests.append(hashlib.file_digest(file, "sha256").digest())
    return digests[0] == digests[1]


def save_upload(name, stream, length, folder):
    """Save one upload. Returns a web code and a message for the person."""
    name, problem = check_name(name)
    if problem:
        return 400, problem
    if length <= 0:
        return 400, "not saved, because the file is empty"
    if length > MAX_FILE_MB * 1024 * 1024:
        return 413, f"not saved, because it is larger than {MAX_FILE_MB} MB"

    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, name)
    # Save under a temporary name first, so a broken upload leaves nothing behind.
    with NamedTemporaryFile(dir=folder, prefix=".upload-", delete=False) as temporary:
        start, left = b"", length
        while left and (part := stream.read(min(CHUNK, left))):
            start = start or part[:1024]
            temporary.write(part)
            left -= len(part)
    try:
        if left:
            return 400, "the upload stopped too early. Please try again"
        if b"%PDF-" not in start:
            return 400, "not saved, because the content is not a PDF"
        try:
            os.link(temporary.name, target)  # this never replaces another file
        except FileExistsError:
            if same_content(temporary.name, target):
                return 200, "already saved earlier"
            return 409, "a different file with this name exists. Please rename yours"
        return 200, "saved"
    finally:
        os.unlink(temporary.name)


class UploadHandler(BaseHTTPRequestHandler):
    folder = FOLDER
    timeout = 120

    def reply(self, code, body, kind):
        body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == "/":
            self.reply(200, PAGE, "text/html")
        else:
            self.reply(404, "Not found", "text/plain")

    def do_POST(self):
        # Other websites cannot send this header, so they cannot upload files here.
        name = self.headers.get("X-File-Name")
        length = self.headers.get("Content-Length", "")
        self.close_connection = True
        if self.path != "/upload" or name is None or not length.isdigit():
            code, message = 400, "this request was not understood"
        else:
            try:
                code, message = save_upload(unquote(name), self.rfile, int(length), self.folder)
            except OSError as error:
                code, message = 500, f"could not be saved ({type(error).__name__})"
        self.reply(code, json.dumps({"message": message}), "application/json")


def main():
    # 127.0.0.1 means: only this computer, or your own private Codespace link.
    server = ThreadingHTTPServer(("127.0.0.1", PORT), UploadHandler)
    print(f"Open http://127.0.0.1:{PORT} to upload PDFs. Stop with Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
