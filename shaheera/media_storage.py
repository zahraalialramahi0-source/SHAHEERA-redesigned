"""Local and ImageKit-backed storage for uploaded product media."""
from pathlib import Path
from urllib.parse import urlsplit


class LocalMediaStorage:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def save(self, data, file_name):
        path = self.folder / file_name
        path.write_bytes(data)
        return file_name, None

    def delete(self, reference, storage_id=None):
        path = self.folder / reference
        if path.name == reference:
            path.unlink(missing_ok=True)


class ImageKitMediaStorage:
    def __init__(self, private_key, url_endpoint):
        from imagekitio import ImageKit

        self.client = ImageKit(private_key=private_key)
        endpoint = urlsplit(url_endpoint)
        if endpoint.scheme != "https" or not endpoint.netloc:
            raise ValueError("IMAGEKIT_URL_ENDPOINT must be an HTTPS URL")
        self.url_endpoint = url_endpoint.rstrip("/")

    def save(self, data, file_name):
        uploaded = self.client.files.upload(
            file=data,
            file_name=file_name,
            folder="/shaheera/products",
            use_unique_file_name=True,
        )
        reference = uploaded.url
        if not reference or not reference.startswith(self.url_endpoint + "/"):
            raise RuntimeError("ImageKit returned an unexpected media URL")
        return reference, uploaded.file_id

    def delete(self, reference, storage_id=None):
        if storage_id:
            self.client.files.delete(storage_id)


def create_media_storage(folder, private_key=None, url_endpoint=None):
    if private_key or url_endpoint:
        if not private_key or not url_endpoint:
            raise ValueError("Set both IMAGEKIT_PRIVATE_KEY and IMAGEKIT_URL_ENDPOINT")
        return ImageKitMediaStorage(private_key, url_endpoint)
    return LocalMediaStorage(folder)
