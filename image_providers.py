#!/usr/bin/env python3
"""Image provider interface — Ashes of the Chosen (Phase B, Brief 008).

Each provider exposes generate(prompt, width, height, reference_paths,
out_path) -> saved path. No provider prints or logs credentials.
"""

import logging
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import try_cloudflare_image as cf

logger = logging.getLogger("image_providers")


def ensure_png(path):
    """Convert a JPEG saved under a .png name into a real PNG, in place.

    assemble_video.py expects .png scene files. The model (and FakeProvider)
    may return JPEG bytes; writing those under a .png name works only because
    ffmpeg sniffs content. Convert from the decoded frame to rgb24 PNG so the
    file name and the bytes agree. Returns True when a conversion happened.
    """
    path = Path(path)
    if path.suffix.lower() != ".png" or not path.exists():
        return False
    with open(path, "rb") as f:
        magic = f.read(3)
    if magic != b"\xff\xd8\xff":
        return False
    tmp = path.with_name(path.name + ".converted.png")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(path),
           "-c:v", "png", "-pix_fmt", "rgb24", "-f", "image2", str(tmp)]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True)
    if res.returncode != 0 or not tmp.exists():
        raise ProviderError("Could not convert JPEG response to PNG: "
                            + "\n".join((res.stderr or "").strip().splitlines()[-4:]))
    tmp.replace(path)
    logger.info(f"Converted JPEG bytes to real PNG: {path.name}")
    return True


class QuotaError(Exception):
    """Raised when the provider reports HTTP 429 or an explicit quota error."""


class ProviderError(Exception):
    """Any other provider failure. Retried by generate_images.py."""


class BaseProvider:
    name = "base"

    def generate(self, prompt, width, height, reference_paths, out_path):
        raise NotImplementedError


class CloudflareProvider(BaseProvider):
    """
    Calls Cloudflare Workers AI via try_cloudflare_image's own functions.

    Reference preparation and the request/retry loop are reused, not copied.
    The token is read by try_cloudflare_image.read_credentials() and is never
    returned, logged or included in an exception message.
    """
    name = "cloudflare"

    def __init__(self, repo_root=None):
        self.repo_root = Path(repo_root) if repo_root else cf.REPO_ROOT
        self.last_status = None

    def generate(self, prompt, width, height, reference_paths, out_path):
        account_id, token, missing = cf.read_credentials()
        if missing:
            raise ProviderError(
                f"Missing credentials in .env: {', '.join(missing)}"
            )

        out_path = Path(out_path)
        out_dir = out_path.parent
        prepared = []
        if reference_paths:
            try:
                prepared = cf.prepare_references(reference_paths, out_dir)
            except RuntimeError as e:
                raise ProviderError(str(e))

        endpoint = cf.build_endpoint(account_id)
        status, payload, attempts = cf.request_with_retries(
            endpoint, token, prompt, width, height, references=prepared
        )
        self.last_status = status

        if status == 429:
            raise QuotaError(
                "Cloudflare returned HTTP 429 (daily allowance may be used up)."
            )
        if status is None:
            raise ProviderError("No response from Cloudflare.")
        if status != 200:
            raise ProviderError(
                f"Cloudflare returned HTTP {status}: {cf.cloudflare_error_message(payload)}"
            )

        image_bytes, problem = cf.extract_image_bytes(payload)
        if image_bytes is None:
            raise ProviderError(f"Could not read an image from the response: {problem}")
        ext = cf.detect_image_format(image_bytes)
        if ext is None:
            raise ProviderError("Response bytes are neither PNG nor JPEG.")

        out_dir.mkdir(parents=True, exist_ok=True)
        # Keep the exact name assemble_video.py expects. If the model returned
        # JPEG bytes under a .png name, convert to a real PNG in place.
        out_path.write_bytes(image_bytes)
        ensure_png(out_path)
        logger.info(f"Saved {out_path.name} ({len(image_bytes)} bytes, {attempts} attempt(s))")
        return out_path


class FakeProvider(BaseProvider):
    """Offline test provider: a solid-colour JPG via ffmpeg. No network, no credentials.

    Each call advances a counter so consecutive images get different colours.
    The counter is also derived from an existing file's name, so a resumed run
    keeps varying colours.
    """
    name = "fake"
    COLOURS = ("0x203050", "0x503020", "0x305030", "0x503050",
               "0x305050", "0x504020", "0x403050")

    def __init__(self):
        self._index = 0

    def generate(self, prompt, width, height, reference_paths, out_path):
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        colour = self.COLOURS[self._index % len(self.COLOURS)]
        self._index += 1
        cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i",
               f"color=c={colour}:s={width}x{height}:d=1",
               "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "3",
               "-f", "image2", str(out_path)]
        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
        except Exception as e:
            raise ProviderError(f"ffmpeg could not start: {type(e).__name__}")
        if res.returncode != 0 or not out_path.exists():
            raise ProviderError("ffmpeg failed to make a test image: "
                                + "\n".join((res.stderr or "").strip().splitlines()[-4:]))
        ensure_png(out_path)
        logger.info(f"FakeProvider: wrote {out_path.name} ({width}x{height}, {colour})")
        return out_path


class GeminiProvider(BaseProvider):
    name = "gemini"

    def generate(self, prompt, width, height, reference_paths, out_path):
        raise NotImplementedError(
            "GeminiProvider is not built yet. Use --provider cloudflare."
        )


PROVIDERS = {
    CloudflareProvider.name: CloudflareProvider,
    GeminiProvider.name: GeminiProvider,
    FakeProvider.name: FakeProvider,
}


def get_provider(name, **kwargs):
    """Looks a provider up by name. Raises ValueError with the valid names."""
    key = (name or "").strip().lower()
    if key not in PROVIDERS:
        raise ValueError(
            f"Unknown provider '{name}'. Available: {', '.join(sorted(PROVIDERS))}"
        )
    return PROVIDERS[key](**kwargs)


def register_provider(name, cls):
    """Registers a provider class by name (used by the fake provider in Brief 010)."""
    PROVIDERS[name.strip().lower()] = cls
